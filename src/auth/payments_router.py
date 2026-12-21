"""
ALGO - Payments router (N13 P2).

Mounted under /api/v1/auth.  Every handler is tenant-scoped by the org of the
token and guarded by ``require_payments_access`` (owner always; admin only when
the owner switched ``admin_can_manage`` on; teacher never).  The settings
endpoints are the owner's alone.  Money is returned by nothing else - that
includes the amount hint (``quote``), the receipt and the cheque files (N13 P2.2).

ROADMAP #105 - the price of a group and the individual price of a student live here too (``pricing.py``): the same
guard, so a teacher never sees a price and an admin sees it only when the owner allowed money.
"""
from datetime import date
import logging
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BeforeValidator, Field
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile as StarletteUploadFile

from src.core import algo_message
from src.core.config import get_settings
from src.core.database import get_db
from src.core.overload import ARRIVED_KEY

from . import issued_check, payments_group_prices, payments_index, pricing
from .dependencies import require_payments_access, require_payments_settings
from .payments_files import MAX_BODY_BYTES, MAX_FILE_BYTES, file_headers
from .logica_router import router as logica_router
from .openings_router import router as openings_router
from .payments_income_router import router as income_router
from .payments_pay2_router import router as pay2_router
from .payments_schemas import (
    MAX_MONEY,
    GroupPriceChanged,
    GroupPriceList,
    GroupPricesCancelOut,
    GroupPricesOut,
    GroupPriceUpdate,
    MembershipPaymentRow,
    MembershipPriceOut,
    PaymentCreate,
    PaymentCreated,
    PaymentFileOut,
    PaymentOut,
    PaymentQuote,
    PaymentReplace,
    PaymentSettings,
    PaymentSettingsChanged,
    PaymentSettingsUpdate,
    PaymentsSummary,
    PaymentStatusPage,
    PaymentRestore,
    PaymentVoid,
    PaymentVoided,
    PriceOverrideChanged,
    PriceOverrideUpdate,
    ReceiptOut,
    ScheduledPriceCancel,
)
from . import payment_status as ps
from .payments_service import PaymentError, PaymentService

from . import money_effects  # noqa: E402
from . import payments_texts as tx  # noqa: E402


def _memberships_of_payment_student(db, org_id, payment_id) -> list:
    """Every membership of the student of a payment (for the effects of its cancellation / correction): the money may have gone with him to another group on a transfer, and the saved sheets of
    the teachers of THOSE groups move too (Р-3, the same set as ``PaymentService._moved_by_correction`` looks at).  An unknown payment: no ids - the action itself answers 404."""
    from src.models.auth import StudentGroup, StudentPayment

    student = (db.query(StudentGroup.student_id).join(StudentPayment, StudentPayment.membership_id == StudentGroup.id)
               .filter(StudentPayment.id == payment_id, StudentPayment.org_id == org_id).scalar_subquery())
    return [r[0] for r in db.query(StudentGroup.id).filter(StudentGroup.student_id == student).all()]

def _watch(db, user: dict, request, membership_ids, what: str, source: dict) -> issued_check.IssuedWatch:
    """LEDGER-FREEZE Б1: the check of the money handed out for a payment path (the road is the money right's: ``require_payments_access``)."""
    return issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, memberships=membership_ids, actor_role=user["org_role"], confirm=request.confirmDebts, what=what, source=source)


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Payments"])
router.include_router(pay2_router)  # PAY-2: preview, write-off, refund, statement, receipts report, balances
router.include_router(income_router)  # INCOME-2: income overview + month collection, payments journal (+ Excel)
router.include_router(logica_router)  # LOGIC-A: opening balance, pause, leave with money, lesson type
router.include_router(openings_router)  # OPENING-BULK: the table of openings, batch preview / apply, state, Excel


def _http(exc: PaymentError | pricing.PriceError) -> HTTPException:
    return HTTPException(exc.status_code, exc.detail)


def _blank_to_none(value):
    """A form that leaves a field empty sends ``?valid_to=``: that is "not given", not an invalid date."""
    return None if isinstance(value, str) and not value.strip() else value


# ---- settings (owner) -------------------------------------------------------


@router.get("/org/settings/payments", response_model=PaymentSettings)
def get_payment_settings(user: dict = Depends(require_payments_settings), db: Session = Depends(get_db)):
    """Режим периода оплаты, пороги «скоро», право администратора."""
    service = PaymentService(db)
    settings = service.get_settings(user["org_id"])
    settings.pay_due_example = service.pay_due_example(user["org_id"], settings.pay_due_days, settings.pay_due_lessons)
    settings.accounting_start_bounds = service.accounting_start_bounds(user["org_id"])          # LEDGER-FREEZE Б4: the span the start may move inside, with the words of the refusal
    return settings


@router.put("/org/settings/payments", response_model=PaymentSettingsChanged)
def update_payment_settings(
    request: PaymentSettingsUpdate,
    dry_run: bool = Query(False, description="1 — ничего не записывать, вернуть последствия (impact) новой даты начала учёта"),
    user: dict = Depends(require_payments_settings),
    db: Session = Depends(get_db),
):
    """Изменить настройки оплат (поля, которых нет в теле, не меняются). PAY-2: ``accounting_start_date`` — начало
    учёта оплат (только владелец); ``?dry_run=1`` — сколько членств получат новый долг и на какую сумму."""
    try:
        service = PaymentService(db)
        if request.accounting_start_date is None:
            out = service.update_settings(user["org_id"], user["user_id"], request, dry_run=dry_run)
        else:          # LEDGER-FREEZE Б1: a new start of the accounting changes the charges of the past: the memberships that hold money handed out are watched
            watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, memberships=_memberships_with_outflows(db, user["org_id"]), actor_role=user["org_role"],
                                             confirm=request.confirmDebts, what="начало учёта оплат изменено", source={"kind": "accounting_start"})
            out, block = issued_check.run(db, watch, lambda dry: service.update_settings(user["org_id"], user["user_id"], request, dry_run=dry), dry_run=dry_run)
            out.issued = block
        out.accounting_start_bounds = service.accounting_start_bounds(user["org_id"])
        return out
    except PaymentError as exc:
        raise _http(exc)


def _memberships_with_outflows(db, org_id) -> list:
    """Every membership of the centre that holds money handed out (a live refund, a live transfer out): the scope of the check of a change that moves the charges of the whole centre."""
    from src.models.auth import MembershipTransfer, StudentRefund

    refunded = db.query(StudentRefund.membership_id).filter(StudentRefund.org_id == org_id, StudentRefund.voided_at.is_(None))
    moved = db.query(MembershipTransfer.from_membership_id).filter(MembershipTransfer.org_id == org_id, MembershipTransfer.voided_at.is_(None))
    return list({m for (m,) in refunded.all()} | {m for (m,) in moved.all()})


@router.get("/org/settings/payments/history")
def payment_settings_history(limit: int = Query(50, ge=1, le=200), user: dict = Depends(require_payments_settings), db: Session = Depends(get_db)):
    """Money-1 B9: журнал смены способа оплаты, дня общего месяца, размера пакета, перерасчёта за уроки, отменённые центром, и начала учёта: кто, когда, что и сколько это дало ученикам
    (``items[].text`` — готовая фраза, ``details`` — числа). Только владелец (как сами настройки)."""
    return PaymentService(db).settings_history(user["org_id"], limit=limit)


# ---- status -----------------------------------------------------------------


def _use_shared_calculation(db: Session) -> bool:
    """ALGO-79, the flag ``PAYMENTS_INDEX``: ``True`` = the two heavy reads below take the shared calculation of the centre (``payments_index``: the readers who came before it started share one, and its result
    is kept while nothing is written).  A reader waits for it without a transaction of his own (the connection goes back to the pool): the session is rolled back first - but only when it holds nothing unsaved."""
    if not get_settings().payments_index:
        return False
    if not (db.new or db.dirty or db.deleted):
        db.rollback()
    return True


def _arrived_at(request: Request) -> Optional[float]:
    """When the request came to the application (``core/overload`` writes it BEFORE the queues): the wait of the shared calculation is counted from there."""
    state = request.scope.get("state")
    return state.get(ARRIVED_KEY) if isinstance(state, dict) else None


def _busy() -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": payments_index.BUSY_TEXT, "code": payments_index.BUSY_CODE}, headers=algo_message.with_mark({"Retry-After": payments_index.RETRY_AFTER}, payments_index.BUSY_TEXT))


@router.get("/org/payments/summary", response_model=PaymentsSummary)
def payments_summary(
    request: Request,
    fresh: bool = Query(False, description="ALGO-79: 1 — запрос сразу после СВОЕЙ записи: без готового результата, расчёт начат после прихода запроса"),
    user: dict = Depends(require_payments_access), db: Session = Depends(get_db),
):
    """Счётчики для меню и баннера."""
    try:
        return PaymentService(db).summary(user["org_id"], use_cache=True, use_index=_use_shared_calculation(db), fresh=fresh, arrived_at=_arrived_at(request))
    except payments_index.PaymentsBusy:
        return _busy()


@router.get("/org/payments/status", response_model=PaymentStatusPage)
def payments_status(
    request: Request,
    bucket: Literal["debtors", "debt", "to_pay", "expiring", "active", "paused", "advance", "left_open", "all", "none"] = "all",
    group_id: Optional[UUID] = None,
    teacher_id: Optional[UUID] = None,
    search: Optional[str] = Query(None, max_length=100),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    sort: Optional[Literal["debt"]] = Query(None, description="debt — по убыванию долга (PAY-2)"),
    age: Optional[Literal["to_30", "31_60", "61_90", "over_90"]] = Query(None, description="Деньги-2 Т18: корзина возраста долга в днях (до 30 / 31–60 / 61–90 / старше 90)"),
    left_only: bool = Query(False, description="PAY-TAILS: вкладка advance — только закрытые участия (ушли, архив)"),
    fresh: bool = Query(False, description="ALGO-79: 1 — запрос сразу после СВОЕЙ записи: без готового результата, расчёт начат после прихода запроса"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Членства со статусом оплаты (по вкладкам), с точным ``total`` (строки). PAY-DUE: вкладки ``debtors`` Должники (есть ``debt_amount``; ``debt`` — старое имя) / ``to_pay`` К оплате (есть ``due_amount``,
    в том числе у должников) / ``expiring`` Заканчивается оплата / ``active`` Без долга / ``paused`` На паузе; обе вкладки неоплаты читают и закрытые участия. ``students`` — число разных учеников фильтра,
    ``amount_total`` — сумма части вкладки по всем строкам фильтра. ``sort=debt`` — по убыванию ``debt_amount`` (``to_pay`` — по ближайшему сроку).
    PAY-TAILS: ``advance`` — все участия центра с авансом (открытые, ушедшие, из архива), закрытые первыми; ``left_only=true`` — только закрытые; ``left_students`` — сколько разных учеников с авансом на закрытом участии.
    ``left_open`` (с ``group_id``) — закрытые участия группы с любым остатком (долг, «к оплате», аванс), ``left_count`` — их число.
    ALGO-79: ``fresh=1`` — чтение сразу после своей записи (экран шлёт его): готовый результат не берётся, расчёт начат после прихода запроса.  ``tab_counts`` — ``{вкладка: {students, rows}}`` шести вкладок для фильтра «группа» / «преподаватель» из того же расчёта (поиск, ``age``, ``left_only`` на них не влияют); без такого фильтра — ``null``."""
    try:
        return PaymentService(db).status_page(
            user["org_id"], bucket=bucket, group_id=group_id, teacher_id=teacher_id,
            search=search, limit=limit, offset=offset, sort=sort, age=age, left_only=left_only,
            use_index=_use_shared_calculation(db), fresh=fresh, arrived_at=_arrived_at(request),
        )
    except payments_index.PaymentsBusy:
        return _busy()


@router.get("/org/students/{student_id}/memberships", response_model=list[MembershipPaymentRow])
def student_memberships(
    student_id: UUID, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)
):
    """Группы ученика с ценой (``price``) и статусом оплаты."""
    try:
        return PaymentService(db).student_memberships(user["org_id"], student_id)
    except PaymentError as exc:
        raise _http(exc)


FEE_GONE = {
    "code": "FEE_ENDPOINT_GONE",
    "message": (
        "«Цена в месяц» ученика больше не задаётся. Цена задаётся у группы: "
        "PUT /api/v1/auth/org/groups/{group_id}/price. Индивидуальная цена ученика — "
        "PUT /api/v1/auth/org/memberships/{membership_id}/price-override"
    ),
}


@router.put("/org/memberships/{membership_id}/fee", status_code=410, include_in_schema=False)
def set_membership_fee_gone(membership_id: UUID, user: dict = Depends(require_payments_access)):
    """Снято (ROADMAP #105): 410 с указанием новых путей. Права проверяются, как у всех денежных ручек."""
    raise HTTPException(410, FEE_GONE)


# ---- group price and individual price (ROADMAP #105) ------------------------------------------------


def _refuse_if_a_closed_month_moves(db, write) -> None:
    """ALGO-72 А8 (+ В6): the window of a price that the write refuses with payments: does the same write move a saved sheet of a CLOSED month?  Yes - ``PERIOD_CLOSED`` (the real text, ``month``, ``can_reopen``) is
    the answer of the window, the person reopens the month first; no (a teacher whose pay does not depend on this price, an open sheet) or the measure cannot be made - nothing is raised here, the old refusal stands.
    Nothing is written (the write runs to its last line inside a transaction that is rolled back); the real write keeps its own order."""
    try:
        with money_effects.writes_rolled_back(db):
            write(False, True, True, True)
    except Exception as exc:                                    # noqa: BLE001
        if getattr(exc, "code", None) == "PERIOD_CLOSED":
            raise
        logger.warning("the closed month of a refused backdated price could not be measured: %s", type(exc).__name__)


def _price_with_effects(db, user: dict, membership_ids, write, confirmed: bool, dry_run: bool, watch: issued_check.IssuedWatch):
    """Money-1 V9: a price write with the block of what it does to the saved sheets of the teachers (``money_effects``).  The window (``dry_run``) keeps its own answer (the impact and the
    ``warnings`` of an unusual sum) and measures the effect with a real write inside a transaction that is rolled back (the sum was asked about separately, so it is confirmed there);
    a failure of the measurement is ``unavailable``, never an error of the price.  The real write is not measured again.  LEDGER-FREEZE Б1: the same real write inside a rolled-back transaction measures the
    money handed out (``watch``: the block ``issued``), the write itself runs inside the check - an unconfirmed debt is a 409.  Returns ``(answer, effects, issued)``."""
    owner = user.get("org_role") == "owner"
    if not dry_run:
        return watch.around(lambda: write(False, confirmed))(), None, watch.block      # the write itself runs once and in its own order (the lock of the group first: MN-39); the effects are the business of the window before it
    try:
        out = write(True, confirmed)
    except pricing.PriceConflict as refused:
        if refused.code == "PRICE_BACKDATE_WITH_PAYMENTS":      # ALGO-72 А8: «the month is closed» is told before «there are payments» - by the EXACT measure (the real write inside a rolled-back transaction, the refusal skipped), not by a range
            _refuse_if_a_closed_month_moves(db, write)
        raise
    preview = None
    try:
        preview, effects = money_effects.run_with_effects(db, user["org_id"], membership_ids, owner, watch.around(lambda: write(False, True, True)), dry_run=True)
    except Exception as exc:
        if getattr(exc, "code", None) == "PERIOD_CLOSED":          # LEDGER-FREEZE Д: the real write of the window moved a saved sheet of a closed month - that is the answer of the window (409), not «недоступно»
            raise
        logger.exception("the effects of a price on the sheets could not be measured org=%s", user.get("org_id"))      # R3 К7: not silent; the answer says «недоступно»
        effects = money_effects.unavailable(False)
    if not watch.measured:          # the pass of the effects failed before the money handed out was read (its failure is only «недоступно»): the block is never guessed - it is measured on its own, errors out
        with money_effects.writes_rolled_back(db):
            preview = watch.around(lambda: write(False, True, True))()
    if preview is not None:          # the sheets the window names are the ones the REAL write of the preview moved (``SheetFreeze``): the same write, rolled back
        for key in ("stale_payroll_sheets", "stale_sheets"):
            out["impact"][key] = preview["impact"][key]
    else:                            # ALGO-72 А7: the pass of the measure fell - «not measured» is not «no sheets»: null in the window (the write keeps the number); the screen says it in words
        out["impact"]["stale_payroll_sheets"] = None
        out["impact"]["stale_sheets"] = None          # Д-3 VI-7 (А7): «not measured» is null in BOTH fields (an empty list would say «measured, no sheets»)
    watch.refuse_without_right()
    return out, effects, watch.block


@router.get("/org/group-prices", response_model=GroupPriceList)
def group_price_list(user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Страница «Оплаты → Цены групп»: все НЕ архивные группы центра (архивные не показываются) — название, учитель,
    тип занятий (``kind``), цена на сегодня (``current``, null — не задана), ближайшая запланированная
    (``scheduled`` с ``row_id`` для отмены; ``scheduled_count`` — сколько их всего) и сколько активных учеников с
    индивидуальной ценой на сегодня. Четыре запроса на любое число групп. Только денежные роли."""
    return payments_group_prices.list_group_prices(db, user["org_id"])


@router.get("/org/groups/{group_id}/prices", response_model=GroupPricesOut)
def group_prices(
    group_id: UUID, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)
):
    """Цена группы на сегодня (``current``, null — не задана) и история изменений, новые сверху.

    След изменений (аудит денег) — в ``history[].changes``: все записи ЭТОЙ даты ``valid_from``, новые сверху:
    ``at``, ``actor_name``, ``old_amount`` (что действовало в этот день до записи; null — ничего), ``new_amount``,
    ``note``. Первая — запись, создавшая строку, остальные — её исправления. Только денежные роли."""
    try:
        return pricing.PricingService(db).group_prices(user["org_id"], group_id)
    except pricing.PriceError as exc:
        raise _http(exc)


@router.put("/org/groups/{group_id}/price", response_model=GroupPriceChanged)
def set_group_price(
    group_id: UUID,
    request: GroupPriceUpdate,
    dry_run: bool = Query(False, description="1 — только последствия (impact), ничего не записывать"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Задать цену группы: сумма + «действует с» (по умолчанию сегодня; прошлая дата разрешена) + примечание.

    В ответе — новая история и ``impact``: сколько учеников возьмут цену (``students_following``), у скольких
    индивидуальная (``students_with_override``) и сколько сохранённых ведомостей зарплаты станут «данные изменились»
    (``stale_payroll_sheets``; их список ``stale_sheets`` — только владельцу). ``?dry_run=1`` — только ``impact``.
    LOGIC-A: ``impact.money`` - что изменится у денег (долг / аванс / «оплачено до»); цена задним числом, которая меняет начисление
    уже начавшегося периода у ученика с оплатами, - 409 ``PRICE_BACKDATE_WITH_PAYMENTS``.

    Каждая запись (новая, исправление той же даты) оставляет строку аудита (``group_audit``, ``group_price_set``) в той
    же транзакции — она видна в ``history[].changes``. Тот же запрос ещё раз (двойной клик: сумма, примечание и
    ``valid_from`` те же) ничего не меняет и вторую строку аудита не пишет."""
    # LEDGER-FREEZE Д: the sheets are MEASURED by the write itself (before / after, one transaction; the window ``dry_run`` is the same write rolled back): a write that changes the fingerprint of a saved sheet of a CLOSED
    # month is a 409 ``PERIOD_CLOSED`` (``month``, ``can_reopen``) with or without a correction (``pricing.set_group_price``, ``sheet_freeze``).  A comment, not the docstring: the docstring is the frozen contract.
    try:
        service = pricing.PricingService(db)
        ids = service._money_ids(user["org_id"], group_id=group_id)
        def write(dry: bool, confirmed: bool, measure: bool = False, skip_backdate: bool = False):
            return service.set_group_price(
                user["org_id"], group_id, user["user_id"], amount=request.amount, valid_from=request.valid_from,
                note=request.note, dry_run=dry, owner_view=user.get("org_role") == "owner",
                confirm_unusual=confirmed, correction=request.correction, correction_reason=request.correction_reason or ("замер" if measure else None), lock=not measure, skip_backdate_refusal=skip_backdate)

        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, groups=[group_id], actor_role=user["org_role"], confirm=request.confirmDebts,
                                         what="цена группы исправлена" if request.correction else "цена группы изменена", source={"kind": "group_price", "groupId": str(group_id)}, guard=pricing.write_guard)
        out, effects, out["issued"] = _price_with_effects(db, user, ids, write, request.confirm_unusual, dry_run, watch)
        out["money_effects"] = effects
        impact = out.get("impact") or {}
        out["teacher_share"] = {"text": money_effects.group_price_share_text(db, user["org_id"], students=int(impact.get("students_following") or 0) + int(impact.get("students_with_override") or 0),
                                                                              with_override=int(impact.get("students_with_override") or 0))}      # ALGO-64 С6 (was Money-1 V9 ЗПД-7): the rule of the centre, no sums
        return out
    except (PaymentError, pricing.PriceError) as exc:
        raise _http(exc)


@router.delete("/org/groups/{group_id}/prices/{row_id}", response_model=GroupPricesCancelOut)
def cancel_group_price(
    group_id: UUID,
    row_id: UUID,
    request: Optional[ScheduledPriceCancel] = Body(None),
    dry_run: bool = Query(False, description="1 — только последствия (``issued``), ничего не удалять"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Отменить ЗАПЛАНИРОВАННУЮ цену группы (``valid_from`` позже сегодняшнего дня): строка удаляется, в аудит
    (``group_audit``, ``group_price_cancelled``) пишется снимок удалённой строки — в той же транзакции. Ответ — как у GET
    ``/prices`` (отмена видна в ``cancelled``). Цена, которая уже действует: 409; чужая или неизвестная строка: 404."""
    try:
        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, groups=[group_id], actor_role=user["org_role"], confirm=request.confirmDebts if request else None,
                                         what="запланированная цена группы отменена", source={"kind": "group_price_cancel", "groupId": str(group_id), "rowId": str(row_id)}, guard=pricing.write_guard)
        out, block = issued_check.probe(db, watch, lambda: pricing.PricingService(db).cancel_group_price(user["org_id"], group_id, row_id, user["user_id"]), dry_run=dry_run)
        return {**out, "issued": block, "dry_run": dry_run}
    except pricing.PriceError as exc:
        raise _http(exc)


@router.get("/org/memberships/{membership_id}/price-override", response_model=MembershipPriceOut)
def get_price_override(
    membership_id: UUID, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)
):
    """Действующая цена членства сегодня и история индивидуальных цен.

    След изменений — в ``history[].changes`` (записи этой даты ``valid_from``, новые сверху): ``at``, ``actor_name``,
    ``old_amount`` + ``old_source`` (действующая цена ученика в этот день до записи и откуда она: ``group`` /
    ``override`` / ``none``), ``new_amount`` (null — «вернули цену группы»), ``reason``. Только денежные роли."""
    try:
        return pricing.PricingService(db).override_history(user["org_id"], membership_id)
    except pricing.PriceError as exc:
        raise _http(exc)


@router.put("/org/memberships/{membership_id}/price-override", response_model=PriceOverrideChanged)
def set_price_override(
    membership_id: UUID,
    request: PriceOverrideUpdate,
    dry_run: bool = Query(False, description="1 — только последствия (money), ничего не записывать"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """«Индивидуальная цена» (``amount`` + причина обязательна) или «Вернуть цену группы» (``amount`` null) — с даты
    ``valid_from`` (по умолчанию сегодня). Ответ — история и обновлённая строка членства (``row``).

    Каждая запись, включая «вернуть цену группы», оставляет строку аудита (``group_audit``, ``membership_price_set``) в
    той же транзакции — она видна в ``history[].changes``. Повтор того же запроса (сумма, причина, ``valid_from``)
    ничего не меняет и аудит не дублирует."""
    try:
        def write(dry: bool, confirmed: bool, measure: bool = False, skip_backdate: bool = False):
            return pricing.PricingService(db).set_override(
                user["org_id"], membership_id, user["user_id"], amount=request.amount,
                valid_from=request.valid_from, reason=request.reason, dry_run=dry,
                owner_view=user.get("org_role") == "owner",
                confirm_unusual=confirmed, correction=request.correction, correction_reason=request.correction_reason or ("замер" if measure else None), lock=not measure, skip_backdate_refusal=skip_backdate)

        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, memberships=[membership_id], actor_role=user["org_role"], confirm=request.confirmDebts,
                                         what="индивидуальная цена исправлена" if request.correction else "индивидуальная цена изменена", source={"kind": "membership_price", "membershipId": str(membership_id)}, guard=pricing.write_guard)
        out, effects, out["issued"] = _price_with_effects(db, user, [membership_id], write, request.confirm_unusual, dry_run, watch)
        out["money_effects"] = effects
        from src.models.auth import StudentGroup
        out["teacher_share"] = {"text": money_effects.teacher_share_text(db, user["org_id"], db.query(StudentGroup.group_id).filter(StudentGroup.id == membership_id).scalar())}      # ALGO-64 С6 (was Money-1 V9 ДП-03): the rule of the centre, no sums
        out["row"] = PaymentService(db)._row(user["org_id"], membership_id)
        return out
    except (PaymentError, pricing.PriceError) as exc:
        raise _http(exc)


@router.delete("/org/memberships/{membership_id}/price-override/{row_id}", response_model=PriceOverrideChanged)
def cancel_price_override(
    membership_id: UUID,
    row_id: UUID,
    request: Optional[ScheduledPriceCancel] = Body(None),
    dry_run: bool = Query(False, description="1 — только последствия (``issued``), ничего не удалять"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Отменить ЗАПЛАНИРОВАННУЮ индивидуальную цену (``valid_from`` позже сегодняшнего дня): строка удаляется, в аудит
    (``membership_price_cancelled``) пишется снимок — в той же транзакции. Ответ — как у PUT: история, ``cancelled`` и
    обновлённая строка членства (``row``). Уже действующая: 409; чужая или неизвестная строка: 404."""
    try:
        def cancel() -> dict:
            out = pricing.PricingService(db).cancel_override(user["org_id"], membership_id, row_id, user["user_id"])
            out["row"] = PaymentService(db)._row(user["org_id"], membership_id)          # read inside the check: a probe answers the row as the cancel would leave it
            return out

        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, memberships=[membership_id], actor_role=user["org_role"], confirm=request.confirmDebts if request else None,
                                         what="запланированная индивидуальная цена отменена", source={"kind": "membership_price_cancel", "membershipId": str(membership_id), "rowId": str(row_id)}, guard=pricing.write_guard)
        out, block = issued_check.probe(db, watch, cancel, dry_run=dry_run)
        return {**out, "issued": block, "dry_run": dry_run}
    except (PaymentError, pricing.PriceError) as exc:
        raise _http(exc)


# ---- payments ---------------------------------------------------------------


@router.get("/org/memberships/{membership_id}/payments", response_model=list[PaymentOut])
def list_payments(
    membership_id: UUID,
    include_voided: bool = True,
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """История оплат членства, новые сверху."""
    try:
        return PaymentService(db).list_payments(user["org_id"], membership_id, include_voided, actor_role=user["org_role"])
    except PaymentError as exc:
        raise _http(exc)


@router.get("/org/memberships/{membership_id}/payments/quote", response_model=PaymentQuote)
def payment_quote(
    membership_id: UUID,
    paid_on: date,
    valid_from: Annotated[Optional[date], BeforeValidator(_blank_to_none)] = None,
    valid_to: Annotated[Optional[date], BeforeValidator(_blank_to_none)] = None,
    lessons_count: Annotated[Optional[Annotated[int, Field(ge=1, le=120)]], BeforeValidator(_blank_to_none)] = None,
    monthly_fee: Annotated[Optional[Annotated[int, Field(ge=0, le=MAX_MONEY)]], BeforeValidator(_blank_to_none)] = None,
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Подсказка периода и суммы для формы оплаты; ничего не записывает.

    Даты по умолчанию считаются тем же кодом, что при внесении оплаты; ошибки — те же 422.
    База — действующая цена ученика (цена группы или индивидуальная) на первый день оплачиваемого периода
    (``price`` в ответе). ``monthly_fee`` (необязательно) заменяет её только для этого расчёта, ничего не сохраняя;
    в ответе ``monthly_fee`` — та сумма, по которой считали."""
    try:
        return PaymentService(db).quote(
            user["org_id"], membership_id, paid_on=paid_on, valid_from=valid_from,
            valid_to=valid_to, lessons_count=lessons_count, monthly_fee=monthly_fee,
        )
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/memberships/{membership_id}/payments", response_model=PaymentCreated, status_code=201, responses=money_effects.probe_responses(PaymentCreated))
def create_payment(
    response: Response,
    membership_id: UUID,
    request: PaymentCreate,
    idempotency_key: Optional[UUID] = Header(None, alias="Idempotency-Key"),
    dry_run: bool = Query(False, description="только последствия для денег (ничего не записывается); ответ — как после оплаты, ``dry_run: true``"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Внести оплату. PAY-2: только сумма, дата, способ, примечание — период и распределение считает система
    (``allocation`` в ответе). ``Idempotency-Key`` защищает от двойного клика.  ``dry_run`` — окно подтверждения: что изменится в ведомостях (R3 #15)."""
    try:
        watch = _watch(db, user, request, [membership_id], "оплата внесена", {"kind": "payment", "membershipId": str(membership_id)})
        out, effects = money_effects.run_with_effects(
            db, user["org_id"], [membership_id], user.get("org_role") == "owner",
            lambda: PaymentService(db).create_payment(user["org_id"], membership_id, user["user_id"], request, idempotency_key, actor_role=user["org_role"]), dry_run=dry_run, watch=watch)
        out.issued = watch.block
        out.money_effects, out.dry_run = effects, dry_run                   # A3: a late payment moves the saved sheets - ALL the months it touches (R3 #17)
        money_effects.answer_probe(response, dry_run)
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/payments/{payment_id}/replace", response_model=PaymentCreated, status_code=201, responses=money_effects.probe_responses(PaymentCreated))
def replace_payment(
    response: Response,
    payment_id: UUID,
    request: PaymentReplace,
    idempotency_key: Optional[UUID] = Header(None, alias="Idempotency-Key"),
    dry_run: bool = Query(False, description="только последствия для денег (ничего не записывается)"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Исправить оплату: старая отменяется, новая создаётся — одной транзакцией."""
    try:
        watch = _watch(db, user, request, _memberships_of_payment_student(db, user["org_id"], payment_id), "оплата исправлена", {"kind": "payment_replace", "paymentId": str(payment_id)})
        out, effects = money_effects.run_with_effects(
            db, user["org_id"], _memberships_of_payment_student(db, user["org_id"], payment_id), user.get("org_role") == "owner",
            lambda texts: PaymentService(db).replace_payment(user["org_id"], payment_id, user["user_id"], request, request.reason, idempotency_key, actor_role=user["org_role"], consequence=texts), dry_run=dry_run, journal=True, watch=watch)
        out.money_effects, out.dry_run = money_effects.with_sentence(effects, tx.new_debts_text(out.new_debts, done=not dry_run, advance_drops=out.advance_drops)), dry_run
        out.issued = watch.block
        money_effects.answer_probe(response, dry_run)
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/payments/{payment_id}/restore", response_model=PaymentCreated, status_code=201, responses=money_effects.probe_responses(PaymentCreated))
def restore_payment(
    response: Response,
    payment_id: UUID,
    request: PaymentRestore,
    dry_run: bool = Query(False, description="только последствия для денег (ничего не записывается)"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Money-2 T7: восстановить отменённую оплату — новая оплата той же суммы, даты и способа; причина 3..500; один раз."""
    try:
        watch = _watch(db, user, request, _memberships_of_payment_student(db, user["org_id"], payment_id), "оплата восстановлена", {"kind": "payment_restore", "paymentId": str(payment_id)})
        out, effects = money_effects.run_with_effects(
            db, user["org_id"], _memberships_of_payment_student(db, user["org_id"], payment_id), user.get("org_role") == "owner",
            lambda texts: PaymentService(db).restore_payment(user["org_id"], payment_id, user["user_id"], request.reason, actor_role=user["org_role"], consequence=texts), dry_run=dry_run, journal=True, watch=watch)
        out.money_effects, out.dry_run = money_effects.with_sentence(effects, tx.other_gains_text(out.other_gains, done=not dry_run)), dry_run
        out.issued = watch.block
        money_effects.answer_probe(response, dry_run)
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/payments/{payment_id}/void", response_model=PaymentVoided)
def void_payment(
    payment_id: UUID,
    request: PaymentVoid,
    dry_run: bool = Query(False, description="только последствия для денег (ничего не записывается)"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Отменить оплату (удаления нет); причина 3..500 символов."""
    try:
        watch = _watch(db, user, request, _memberships_of_payment_student(db, user["org_id"], payment_id), "оплата отменена", {"kind": "payment_void", "paymentId": str(payment_id)})
        out, effects = money_effects.run_with_effects(
            db, user["org_id"], _memberships_of_payment_student(db, user["org_id"], payment_id), user.get("org_role") == "owner",
            lambda texts: PaymentService(db).void_payment(user["org_id"], payment_id, user["user_id"], request.reason, actor_role=user["org_role"], consequence=texts), dry_run=dry_run, journal=True, watch=watch)
        out.money_effects, out.dry_run = money_effects.with_sentence(effects, tx.new_debts_text(out.new_debts, done=not dry_run, advance_drops=out.advance_drops)), dry_run
        out.issued = watch.block
        return out
    except PaymentError as exc:
        raise _http(exc)


# ---- receipt and cheques (N13 P2.2) -------------------------------------------


@router.get("/org/payments/{payment_id}/receipt", response_model=ReceiptOut)
def payment_receipt(
    payment_id: UUID, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)
):
    """Данные квитанции (у переноса оплаты квитанции нет — 409)."""
    try:
        return PaymentService(db).receipt(user["org_id"], payment_id)
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/payments/{payment_id}/receipt/print", response_model=ReceiptOut)
def print_payment_receipt(
    payment_id: UUID, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)
):
    """Печать квитанции (Money-1 V5): первая печать — оригинал, каждая следующая — «копия» (`is_copy`); двойной клик за несколько секунд — одна печать. Чтение (GET) печатью не считается."""
    try:
        return PaymentService(db).print_receipt(user["org_id"], payment_id)
    except PaymentError as exc:
        raise _http(exc)


@router.post(
    "/org/payments/{payment_id}/files",
    response_model=PaymentFileOut,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {"file": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def upload_payment_file(
    payment_id: UUID,
    request: Request,
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Приложить фото или скан чека (JPEG/PNG/PDF до 2 МБ, не более 3 файлов; не к аннулированной оплате)."""
    # ``file: UploadFile`` would make FastAPI buffer the whole body before this handler runs; the size
    # is checked here first (the access check above has already run as a dependency).
    try:
        declared = int(request.headers.get("content-length", ""))
    except ValueError:
        raise HTTPException(411, "Не указан размер файла")
    if declared > MAX_BODY_BYTES:
        raise HTTPException(413, "Файл слишком большой (макс. 2 МБ)")
    service = PaymentService(db)
    try:
        # A payment that cannot take a cheque (unknown, voided, a carry-over, already three) is refused
        # BEFORE the multipart body is parsed.  Blocking DB work runs in the thread pool.
        await run_in_threadpool(service.precheck_file_upload, user["org_id"], payment_id)
    except PaymentError as exc:
        raise _http(exc)
    await run_in_threadpool(db.rollback)  # AUTH-GATE: the connection goes back to the pool before the body is read (a slow client must not hold one)
    form = await request.form()
    try:
        upload = form.get("file")
        if not isinstance(upload, StarletteUploadFile):
            raise HTTPException(422, "Передайте файл в поле file")
        # Never read more than one byte past the limit into memory.
        data = await upload.read(MAX_FILE_BYTES + 1)
        filename = upload.filename
    finally:
        await form.close()
    try:
        # The authoritative check (under the row lock) is in add_file.
        return await run_in_threadpool(
            service.add_file, user["org_id"], payment_id, user["user_id"], data, filename
        )
    except PaymentError as exc:
        raise _http(exc)


@router.get("/org/payments/{payment_id}/files/{file_id}")
def download_payment_file(
    payment_id: UUID,
    file_id: UUID,
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Отдать чек (inline, без угадывания типа)."""
    try:
        stored = PaymentService(db).get_file(user["org_id"], payment_id, file_id)
    except PaymentError as exc:
        raise _http(exc)
    return Response(content=stored.data, media_type=stored.content_type, headers=file_headers(stored.filename))


@router.delete("/org/payments/{payment_id}/files/{file_id}")
def delete_payment_file(
    payment_id: UUID,
    file_id: UUID,
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Удалить чек: владелец или тот, кто его загрузил."""
    try:
        PaymentService(db).delete_file(
            user["org_id"], payment_id, file_id, user["user_id"], is_owner=user.get("org_role") == "owner"
        )
    except PaymentError as exc:
        raise _http(exc)
    return {"ok": True}

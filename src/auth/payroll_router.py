"""
ALGO - Payroll router (N13 P3).

Mounted under /api/v1/auth.  Every handler is tenant-scoped by the org of the token and guarded by
``require_payroll_owner``: the owner only.  An administrator is refused (403) even when the owner gave
the administrator the right to payments, a teacher too; a sheet of another centre is a 404.
"""
from datetime import date
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.models.auth import Organization

from .dependencies import MONEY_RIGHT_REQUIRED_TEXT, money_rights_flag, require_org_admin, require_payroll_owner
from .lesson_remarks import LessonRemarkMonthSignal, LessonRemarkOwnerList, LessonRemarkOwnerOut, LessonRemarkResolveBody, LessonRemarks, remark_months
from .ops_rules import forbidden
from . import centre_policy, money_effects, payment_status, xlsx_style
from .payroll_price_base import PriceBaseService
from .payroll_export import UNSAVED_NOTE, XLSX_MIME, build_workbook, export_filename
from .payroll_schemas import (
    CalculateRequest,
    CalculateResponse,
    ChangedMonths,
    MonthOverview,
    PayoutCreate,
    PayoutCreated,
    PayrollPriceBase,
    PriceBasePreview,
    PriceBaseUpdate,
    PayoutError,
    PayoutOut,
    PayoutVoidRequest,
    PayoutVoided,
    PayrollBasis,
    PayrollBasisUpdate,
    PayrollSettings,
    PayrollSettingsUpdate,
    RateHistoryRow,
    RatePut,
    RatesResponse,
    RevisionOut,
    SheetBrief,
    SheetCreate,
    SheetDiff,
    SheetOut,
    SheetPatch,
    TeacherRates,
)
from .payroll_rates_service import RatesService
from .payroll_payouts import PayoutError as PayoutError_
from .payroll_payouts import PayrollPayoutService as PrPayoutService
from .payroll_service import PayrollError, PayrollService, parse_month

def _month_start_or_none(value) -> Optional[date]:
    try:
        return date.fromisoformat(str(value)[:7] + "-01")
    except ValueError:
        return None


def ps_today() -> date:
    return payment_status.business_today()


router = APIRouter(prefix="/auth", tags=["Payroll"])


def _http(exc: PayrollError) -> HTTPException:
    return HTTPException(exc.status_code, exc.detail)


def require_basis_chosen(user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)) -> dict:
    """PAYROLL-MONTH B1 (Б3): the owner's payroll works only after the centre chose what it pays for - without it 409 ``PAYROLL_BASIS_REQUIRED`` BEFORE anything is read, saved or paid (a sheet or a payout cannot
    exist without a basis; the first choice acts for all the months, so the current month tells).  The settings, the rates and the basis itself stay open: they are how the owner gets out of it."""
    try:
        PayrollService(db).require_basis(user["org_id"], ps_today().replace(day=1))
    except PayrollError as exc:
        raise _http(exc)
    return user


def _xlsx(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type=XLSX_MIME,
        headers=xlsx_style.attachment_headers(
            filename, **{"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}),
    )


# ---- settings ---------------------------------------------------------------------


@router.get("/org/payroll/settings", response_model=PayrollSettings)
def get_payroll_settings(user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """Делитель зарплаты (по умолчанию 12)."""
    return PayrollService(db).get_settings(user["org_id"])


@router.put("/org/payroll/settings", response_model=PayrollSettings)
def update_payroll_settings(
    request: PayrollSettingsUpdate,
    user: dict = Depends(require_payroll_owner),
    db: Session = Depends(get_db),
):
    try:
        first = _month_start_or_none(request.valid_from or ps_today().strftime("%Y-%m"))
        probe = money_effects.teacher_probe(db, user["org_id"], first, True) if first else None   # A3: the saved sheets from that month, measured BEFORE the divisor changes
        out = PayrollService(db).update_settings(user["org_id"], user["user_id"], request.divisor, request.valid_from)
        out.money_effects = money_effects.lesson_block(db, user["org_id"], students=[], probe=probe, owner=True, done=True)
        return out
    except PayrollError as exc:
        raise _http(exc)


# ---- the basis of the payroll (PAYROLL-MONTH B1) ------------------------------------


@router.get("/org/payroll/basis", response_model=PayrollBasis)
def get_payroll_basis(user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """За что платим преподавателю: действующее сейчас значение, с какого месяца и ожидающая смена (нужно выбрать, пока значения нет)."""
    return PayrollService(db).basis_view(user["org_id"])


@router.put("/org/payroll/basis", response_model=PayrollBasis)
def put_payroll_basis(request: PayrollBasisUpdate, user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """Выбрать основу зарплаты (``paid`` — за оплаченные уроки, ``held`` — за все проведённые): первый выбор действует на все месяцы, смена — со следующего месяца. Только владелец."""
    return PayrollService(db).set_basis(user["org_id"], user["user_id"], request.basis, request.expected.model_dump())


@router.delete("/org/payroll/basis/pending", response_model=PayrollBasis)
def cancel_payroll_basis_pending(
    from_month: str = Query(..., alias="from", pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)
):
    """Отменить ожидающую смену основы, которая начнётся с этого месяца (``from=ГГГГ-ММ``). Её уже нет (вступила в силу или отменена) — 409 ``PAYROLL_BASIS_CHANGED`` с текущим состоянием. Только владелец."""
    return PayrollService(db).cancel_basis_pending(user["org_id"], user["user_id"], from_month)


@router.get("/org/payroll/basis/history")
def payroll_basis_history(limit: int = Query(50, ge=1, le=200), user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """Журнал выбора основы: кто, когда, «было → стало»."""
    return PayrollService(db).basis_history(user["org_id"], limit)


# ---- the price the percent is taken from (ALGO-64) -------------------------------------


@router.get("/org/payroll/price-base", response_model=PayrollPriceBase)
def get_payroll_price_base(user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """От какой цены считаем зарплату: действующее сейчас значение, с какого месяца, ожидающая смена и слова строки и окна — всё словами сервера."""
    return PriceBaseService(db).view(user["org_id"])


@router.put("/org/payroll/price-base", response_model=PayrollPriceBase)
def put_payroll_price_base(request: PriceBaseUpdate, user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """Выбрать, от какой цены считаем зарплату (``student`` — от цены ученика, ``group`` — от цены группы): ЛЮБАЯ смена, первая тоже, действует с 1-го числа следующего месяца. ``expected`` — что владелец видел
    (значение и месяц ожидающей смены): иначе 409 ``PAYROLL_PRICE_BASE_CHANGED`` с текущим состоянием, ничего не записано. Значение, которое уже действует, при ожидающей смене ничего не меняет."""
    return PriceBaseService(db).set(user["org_id"], user["user_id"], request.price_base, request.expected.model_dump())


@router.delete("/org/payroll/price-base/pending", response_model=PayrollPriceBase)
def cancel_payroll_price_base_pending(
    from_month: str = Query(..., alias="from", pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)
):
    """Отменить ожидающую смену, которая начнётся с этого месяца (``from=ГГГГ-ММ``). Её уже нет — 409 ``PAYROLL_PRICE_BASE_CHANGED`` с текущим состоянием."""
    return PriceBaseService(db).cancel_pending(user["org_id"], user["user_id"], from_month)


@router.get("/org/payroll/price-base/preview", response_model=PriceBasePreview)
def preview_payroll_price_base(value: str = Query(...), user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """«Что изменится» при выборе значения ``value``: строки окна словами сервера. Ничего не пишет, сохранённых ведомостей не читает."""
    return PriceBaseService(db).preview(user["org_id"], value)


@router.get("/org/payroll/price-base/history")
def payroll_price_base_history(limit: int = Query(50, ge=1, le=200), user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """Журнал правила: кто, когда, «было → стало», с какого месяца."""
    return centre_policy.history(db, user["org_id"], limit=limit, section=centre_policy.PAYROLL_SECTION, key=centre_policy.PAYROLL_PRICE_BASE)


# ---- rates (UX-2) -----------------------------------------------------------------


@router.get("/org/payroll/rates", response_model=RatesResponse)
def list_rates(
    month: Optional[str] = Query(None, max_length=7),
    user: dict = Depends(require_payroll_owner),
    db: Session = Depends(get_db),
):
    """Ставки преподавателей на месяц (по умолчанию текущий): по каждому виду занятий — действующая и ближайшая будущая."""
    try:
        return RatesService(db).list_rates(user["org_id"], month)
    except PayrollError as exc:
        raise _http(exc)


@router.put("/org/payroll/rates/{teacher_id}", response_model=TeacherRates)
def put_rates(
    teacher_id: UUID,
    request: RatePut,
    user: dict = Depends(require_payroll_owner),
    db: Session = Depends(get_db),
):
    """Задать ставки преподавателя с месяца ``valid_from`` (ГГГГ-ММ); возвращает его строку списка на текущий месяц."""
    try:
        first = _month_start_or_none(request.valid_from)                                          # an invalid month is the service's 422, not ours
        probe = money_effects.teacher_probe(db, user["org_id"], first, True, teacher_id) if first else None          # A3: BEFORE the rate changes
        out = RatesService(db).put_rates(user["org_id"], user["user_id"], teacher_id, request)
        out.money_effects = money_effects.lesson_block(db, user["org_id"], students=[], probe=probe, owner=True, done=True)       # the saved sheets this rate moves, with the sum of THIS change
        return out
    except PayrollError as exc:
        raise _http(exc)


@router.get("/org/payroll/rates/{teacher_id}/history", response_model=list[RateHistoryRow])
def rates_history(teacher_id: UUID, user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """Все строки ставок преподавателя, новые выше."""
    try:
        return RatesService(db).history(user["org_id"], teacher_id)
    except PayrollError as exc:
        raise _http(exc)


# ---- month ------------------------------------------------------------------------


@router.get("/org/payroll/changed-months", response_model=ChangedMonths)
def changed_months(user: dict = Depends(require_org_admin), money_right: bool = Depends(money_rights_flag), db: Session = Depends(get_db)):
    """Месяцы (закрытые и переоткрытые, последние 12), где свежий итог сохранённой ведомости не равен сохранённому: ``{"items": [{"month": "2026-09", "teachers": 2}]}``.
    Владелец и администратор с доступом к деньгам (число преподавателей, без сумм); администратор без доступа — 403 ``MONEY_RIGHT_REQUIRED``, преподаватель — 403."""
    if not money_right:
        raise forbidden("MONEY_RIGHT_REQUIRED", MONEY_RIGHT_REQUIRED_TEXT)
    return {"items": PayrollService(db).changed_months(user["org_id"])}


@router.get("/org/payroll/months/{month}", response_model=MonthOverview)
def month_overview(month: str, user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """Преподаватели месяца: типы занятий, подсказанный %, сохранённая ведомость, предупреждения."""
    # without a chosen basis: 409 from the door of ``_collect`` (its first read; no separate guard here - the list of a month has a budget of queries)
    try:
        return PayrollService(db).month_overview(user["org_id"], month)
    except PayrollError as exc:
        raise _http(exc)


@router.post("/org/payroll/months/{month}/calculate", response_model=CalculateResponse)
def calculate_month(
    month: str,
    request: CalculateRequest,
    user: dict = Depends(require_basis_chosen),
    db: Session = Depends(get_db),
):
    """Предпросмотр ведомостей месяца. Ничего не записывает."""
    try:
        return PayrollService(db).calculate(user["org_id"], month, request)
    except PayrollError as exc:
        raise _http(exc)


@router.get("/org/payroll/months/{month}/export.xlsx")
def export_month(month: str, user: dict = Depends(require_basis_chosen), db: Session = Depends(get_db)):
    """Excel: первый лист «Итого» (учитель · заработано · выплачено · к выплате) и лист на каждого преподавателя с сохранённой ведомостью месяца."""
    missing: list = []
    try:
        sheets, label = PayrollService(db).sheets_for_export(user["org_id"], None, month, unsaved=missing)
    except PayrollError as exc:
        raise _http(exc)
    # the teachers who held lessons in the month but have no saved sheet: told on the first sheet «Итого», never silently left out
    unsaved = [{"teacher_name": t["teacher_name"], "note": UNSAVED_NOTE} for t in missing]
    org = db.get(Organization, user["org_id"])
    summary = {"month": label, "month_open": sheets[0].month_open, "unsaved": unsaved, "org_name": org.name if org else None,
               "as_of": payment_status.business_today()}
    return _xlsx(build_workbook([s.model_dump() for s in sheets], summary=summary), export_filename(label))


# ---- sheets -----------------------------------------------------------------------


@router.post("/org/payroll/sheets", response_model=SheetOut, status_code=201)
def save_sheet(
    request: SheetCreate, user: dict = Depends(require_basis_chosen), db: Session = Depends(get_db)
):
    """Сохранить ведомость преподавателя; если она уже есть — следующая редакция (нужен ``revision``)."""
    try:
        return PayrollService(db).save_sheet(user["org_id"], user["user_id"], request)
    except PayrollError as exc:
        raise _http(exc)


@router.get("/org/payroll/sheets", response_model=list[SheetBrief])
def list_sheets(
    month: Optional[str] = Query(None, max_length=7),
    user: dict = Depends(require_basis_chosen),
    db: Session = Depends(get_db),
):
    try:
        return PayrollService(db).list_sheets(user["org_id"], month)
    except PayrollError as exc:
        raise _http(exc)


@router.get("/org/payroll/sheets/{sheet_id}", response_model=SheetOut)
def get_sheet(sheet_id: UUID, user: dict = Depends(require_basis_chosen), db: Session = Depends(get_db)):
    try:
        return PayrollService(db).get_sheet(user["org_id"], sheet_id)
    except PayrollError as exc:
        raise _http(exc)


@router.patch("/org/payroll/sheets/{sheet_id}", response_model=SheetOut)
def patch_sheet(
    sheet_id: UUID,
    request: SheetPatch,
    user: dict = Depends(require_basis_chosen),
    db: Session = Depends(get_db),
):
    """Правка = новая редакция. ``revision`` защищает от чужой правки (409 SHEET_REVISION_CONFLICT)."""
    try:
        return PayrollService(db).patch_sheet(user["org_id"], user["user_id"], sheet_id, request)
    except PayrollError as exc:
        raise _http(exc)


@router.get("/org/payroll/sheets/{sheet_id}/revisions", response_model=list[RevisionOut])
def sheet_revisions(sheet_id: UUID, user: dict = Depends(require_basis_chosen), db: Session = Depends(get_db)):
    try:
        return PayrollService(db).revisions(user["org_id"], sheet_id)
    except PayrollError as exc:
        raise _http(exc)


@router.get("/org/payroll/sheets/{sheet_id}/diff", response_model=SheetDiff)
def sheet_diff(sheet_id: UUID, user: dict = Depends(require_basis_chosen), db: Session = Depends(get_db)):
    """Что изменится при пересчёте по текущим данным (по строкам)."""
    try:
        return PayrollService(db).diff(user["org_id"], sheet_id)
    except PayrollError as exc:
        raise _http(exc)


@router.get("/org/payroll/sheets/{sheet_id}/export.xlsx")
def export_sheet(sheet_id: UUID, user: dict = Depends(require_basis_chosen), db: Session = Depends(get_db)):
    try:
        sheets, label = PayrollService(db).sheets_for_export(user["org_id"], sheet_id, None)
    except PayrollError as exc:
        raise _http(exc)
    sheet = sheets[0]
    return _xlsx(build_workbook([sheet.model_dump()]), export_filename(label, sheet.teacher_name))


# ---- payouts (LOGIC-A, decision 6) ---------------------------------------------------------------------

_PAYOUT_ERRORS = {403: {"model": PayoutError}, 404: {"model": PayoutError}, 409: {"model": PayoutError}, 422: {"model": PayoutError}}


def _payout_http(exc: PayoutError_) -> HTTPException:
    return HTTPException(exc.status_code, exc.detail)


def _fresh(db: Session, org_id: str):
    service = PayrollService(db)
    return lambda sheet: service._fresh_total(org_id, sheet)


@router.get("/org/payroll/payouts", response_model=list[PayoutOut], responses=_PAYOUT_ERRORS)
def list_payouts(
    month: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}$"),
    teacher_id: Optional[UUID] = None,
    user: dict = Depends(require_basis_chosen),
    db: Session = Depends(get_db),
):
    """Выплаты (живые и отменённые) за месяц / преподавателя."""
    try:
        first = parse_month(month)[0] if month else None
        if teacher_id:
            PayrollService(db).require_teacher(user["org_id"], teacher_id)
        return PrPayoutService(db).list(user["org_id"], month=first, teacher_id=teacher_id)
    except PayrollError as exc:
        raise _http(exc)


@router.post("/org/payroll/sheets/{sheet_id}/payouts", response_model=PayoutCreated, status_code=201, responses=_PAYOUT_ERRORS)
def create_payout(
    sheet_id: UUID,
    request: PayoutCreate,
    idempotency_key: Optional[UUID] = Header(None, alias="Idempotency-Key"),
    user: dict = Depends(require_basis_chosen),
    db: Session = Depends(get_db),
):
    """Записать выплату зарплаты по сохранённой зарплате месяца (выплата вперёд допустима: «Выплачено вперёд» / «Выплачено больше»)."""
    try:
        return PrPayoutService(db).create(user["org_id"], sheet_id, user["user_id"], request, idempotency_key, _fresh(db, user["org_id"]))
    except PayoutError_ as exc:
        raise _payout_http(exc)


@router.post("/org/payroll/payouts/{payout_id}/void", response_model=PayoutVoided, responses=_PAYOUT_ERRORS)
def void_payout(
    payout_id: UUID,
    request: PayoutVoidRequest,
    user: dict = Depends(require_basis_chosen),
    db: Session = Depends(get_db),
):
    try:
        return PrPayoutService(db).void(user["org_id"], payout_id, user["user_id"], request.reason, _fresh(db, user["org_id"]))
    except PayoutError_ as exc:
        raise _payout_http(exc)


# ---- TEACHER-PAYROLL step 2: the remarks of the teachers (the owner only, like every payroll page) ----
@router.get("/org/payroll/remarks", response_model=LessonRemarkOwnerList)
def list_lesson_remarks(month: str = Query(..., max_length=7), teacher_id: UUID = Query(...), user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """Замечания одного преподавателя за месяц: открытые первыми; занятие из снимка; «сейчас в зарплате» — тем же методом и теми же словами, что видит преподаватель."""
    return LessonRemarks(db).owner_list(user["org_id"], teacher_id, month)


@router.post("/org/payroll/remarks/{remark_id}/resolve", response_model=LessonRemarkOwnerOut)
def resolve_lesson_remark(remark_id: UUID, request: LessonRemarkResolveBody, user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """Закрыть замечание ответом (необязательным).  Уже закрытое возвращается как есть: первый ответ остаётся.  Чужой центр и несуществующий идентификатор — 404."""
    return LessonRemarks(db).resolve(user["org_id"], remark_id, UUID(str(user["user_id"])), request.reply)


@router.get("/org/payroll/remark-months", response_model=LessonRemarkMonthSignal)
def lesson_remark_months(user: dict = Depends(require_payroll_owner), db: Session = Depends(get_db)):
    """Месяцы с открытыми замечаниями и их число (сигнал поперёк месяцев: владелец открыл по умолчанию другой месяц)."""
    return {"items": remark_months(db, user["org_id"])}

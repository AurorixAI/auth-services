"""
ALGO - PAY-2 endpoints: «деньги покупают дни» (design ``artifacts/partner_doc_check/pay2_tech_design.md`` §4).

Mounted by ``payments_router`` (so under ``/api/v1/auth``).  The routes and their schemas are the FROZEN contract of
PAY-2 (``tests/fixtures/pay2``, ``artifacts/partner_doc_check/pay2_contract.json``): a change needs a change of the
design and of the schemas first.  Same guard as every money endpoint: ``require_payments_access``.

"""
from datetime import date
from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from src.core.database import get_db

from src.models.auth import StudentRefund, StudentWriteoff

from .dependencies import require_payments_access
from . import issued_check
from . import xlsx_style
from .payments_reports import PaymentsReports
from .payments_service import PaymentError, PaymentService
from .payments_schemas import (
    BalancesPage,
    PayError,
    PaymentPreview,
    ReceiptItems,
    RefundReceiptOut,
    ReceiptsReport,
    RecordVoid,
    RefundCreate,
    RefundCreated,
    RefundVoided,
    StatementOut,
    WriteoffCreate,
    WriteoffCreated,
    WriteoffVoid,
    WriteoffVoided,
)

from . import money_effects  # noqa: E402


def _owner(user: dict) -> bool:
    return user.get("org_role") == "owner"


def _watch(db, user: dict, request, membership_ids, what: str, source: dict, *, debt_back: bool = False) -> issued_check.IssuedWatch:
    """ALGO-72 Б5: the check of the money handed out for the forgiveness and its cancellation (the road is the money right's: ``require_payments_access``); the forgiveness asks no confirmation (``confirm`` None: a debt that shrinks asks nothing)."""
    return issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, memberships=membership_ids, actor_role=user["org_role"],
                                    confirm=getattr(request, "confirmDebts", None), what=what, source=source, debt_back=debt_back)


def _membership_of(db, org_id, model, record_id) -> list:
    """The membership of a write-off / a refund (for the effects of its cancellation); an unknown record: no ids - the action itself answers 404."""
    row = db.query(model.membership_id).filter(model.id == record_id, model.org_id == org_id).first()
    return [row[0]] if row else []


router = APIRouter(tags=["Payments"])  # the prefix /auth comes from payments_router

_ERRORS = {403: {"model": PayError}, 404: {"model": PayError}, 409: {"model": PayError}, 422: {"model": PayError}}


def _http(exc: PaymentError) -> HTTPException:
    return HTTPException(exc.status_code, exc.detail)


def _role(user: dict) -> str:
    return user["org_role"]                       # W1 S15: the role of the live membership, never a default (these routes are behind the manager dependency)


@router.get(
    "/org/memberships/{membership_id}/payments/preview", response_model=PaymentPreview, responses=_ERRORS
)
def payment_preview(
    membership_id: UUID,
    amount: Optional[int] = Query(None, description="Сумма оплаты; без неё — только блок due"),
    paid_on: Optional[date] = Query(None, description="Дата оплаты; по умолчанию сегодня (бизнес-дата)"),
    replace_payment_id: Optional[UUID] = Query(None, description="Исправляемая оплата: исключается из расчёта"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """«Что закроет»: долг и текущий период сегодня + куда пойдёт введённая сумма. Ничего не записывает."""
    try:
        return PaymentService(db).preview(
            user["org_id"], membership_id, amount=amount, paid_on=paid_on, replace_payment_id=replace_payment_id, actor_role=_role(user))
    except PaymentError as exc:
        raise _http(exc)


@router.post(
    "/org/memberships/{membership_id}/writeoffs", response_model=WriteoffCreated, status_code=201,
    responses={**_ERRORS, **money_effects.probe_responses(WriteoffCreated)},
)
def create_writeoff(
    response: Response,
    membership_id: UUID,
    request: WriteoffCreate,
    idempotency_key: Optional[UUID] = Header(None, alias="Idempotency-Key"),
    dry_run: bool = Query(False, description="только последствия для денег (ничего не записывается)"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Простить долг (льгота, болезнь, договорённость): ``amount`` ≤ текущего долга или ``all: true``; причина 3..500."""
    try:
        watch = _watch(db, user, request, [membership_id], "долг прощён", {"kind": "writeoff", "membershipId": str(membership_id)})
        out, effects = money_effects.run_with_effects(
            db, user["org_id"], [membership_id], _owner(user),
            lambda texts: PaymentService(db).create_writeoff(
                user["org_id"], membership_id, user["user_id"], amount=request.amount, whole=request.all_debt,
                reason=request.reason, effective_on=request.effective_on, actor_role=_role(user),
                expected_debt=request.expected_debt, idempotency_key=idempotency_key, consequence=texts), dry_run=dry_run, journal=True, watch=watch)
        effects = {**effects, "forgiveness": money_effects.forgiveness_block(out.closes, effects)}      # V9: the period it closes and «оплачено преподавателю»
        out.money_effects, out.dry_run = effects, dry_run                   # A3 (ЗПД-5): a forgiven debt is paid to the teacher - named with the sum
        money_effects.answer_probe(response, dry_run)
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/writeoffs/{writeoff_id}/void", response_model=WriteoffVoided, responses=_ERRORS)
def void_writeoff(
    writeoff_id: UUID,
    request: WriteoffVoid,
    dry_run: bool = Query(False, description="только последствия для денег (ничего не записывается)"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Отменить прощение долга (долг возвращается); причина 3..500."""
    try:
        watch = _watch(db, user, request, _membership_of(db, user["org_id"], StudentWriteoff, writeoff_id), "прощение отменено", {"kind": "writeoff_void", "writeoffId": str(writeoff_id)}, debt_back=True)
        out, effects = money_effects.run_with_effects(
            db, user["org_id"], _membership_of(db, user["org_id"], StudentWriteoff, writeoff_id), _owner(user),
            lambda texts: PaymentService(db).void_writeoff(user["org_id"], writeoff_id, user["user_id"], request.reason, actor_role=_role(user),
                                                           expected_debt=request.expected_debt, consequence=texts), dry_run=dry_run, journal=True, watch=watch)
        effects = {**effects, "forgiveness": money_effects.forgiveness_void_block(effects)}      # Money-2 T14: the pay of the teacher the cancellation takes back
        out.money_effects, out.dry_run = effects, dry_run
        out.issued = watch.block
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.post(
    "/org/memberships/{membership_id}/refunds", response_model=RefundCreated, status_code=201, responses={**_ERRORS, **money_effects.probe_responses(RefundCreated)}
)
def create_refund(
    response: Response,
    membership_id: UUID,
    request: RefundCreate,
    idempotency_key: Optional[UUID] = Header(None, alias="Idempotency-Key"),
    dry_run: bool = Query(False, description="только последствия для денег (ничего не записывается)"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Вернуть аванс: ``amount`` ≤ возвратимого, способ обязателен. Это запись возврата, оплата не удаляется."""
    try:
        out, effects = money_effects.run_with_effects(
            db, user["org_id"], [membership_id], _owner(user),
            lambda texts: PaymentService(db).create_refund(
                user["org_id"], membership_id, user["user_id"], amount=request.amount, method=request.method,
                reason=request.reason, note=request.note, effective_on=request.effective_on, actor_role=_role(user),
                expected_refundable=request.expected_refundable, idempotency_key=idempotency_key, consequence=texts), dry_run=dry_run, journal=True)
        out.money_effects, out.dry_run = effects, dry_run
        money_effects.answer_probe(response, dry_run)
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/refunds/{refund_id}/void", response_model=RefundVoided, responses=_ERRORS)
def void_refund(
    refund_id: UUID,
    request: RecordVoid,
    dry_run: bool = Query(False, description="только последствия для денег (ничего не записывается)"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Отменить возврат (аванс возвращается); причина 3..500."""
    try:
        out, effects = money_effects.run_with_effects(
            db, user["org_id"], _membership_of(db, user["org_id"], StudentRefund, refund_id), _owner(user),
            lambda texts: PaymentService(db).void_refund(user["org_id"], refund_id, user["user_id"], request.reason, actor_role=_role(user),
                                                         expected_advance=request.expected_advance, consequence=texts), dry_run=dry_run, journal=True)
        out.money_effects, out.dry_run = effects, dry_run
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.get("/org/refunds/{refund_id}/receipt", response_model=RefundReceiptOut, responses=_ERRORS)
def refund_receipt(refund_id: UUID, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """«Квитанция о возврате» для печати (Money-1 V6): номер «В-n», сумма и сумма прописью, способ, причина, кто выдал, строка подписи получателя."""
    try:
        return PaymentService(db).refund_receipt(user["org_id"], refund_id)
    except PaymentError as exc:
        raise _http(exc)


@router.get("/org/memberships/{membership_id}/statement", response_model=StatementOut, responses=_ERRORS)
def membership_statement(
    membership_id: UUID,
    from_: Optional[date] = Query(None, alias="from"),
    to: Optional[date] = None,
    include_voided: bool = False,
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Выписка ученика в группе: стоимость периодов, оплаты (и куда пошли), прощённые долги, возвраты, переносы; бегущий итог."""
    try:
        return PaymentsReports(db).statement(
            user["org_id"], membership_id, date_from=from_, date_to=to, include_voided=include_voided)
    except PaymentError as exc:
        raise _http(exc)


@router.get(
    "/org/memberships/{membership_id}/statement/export",
    responses={
        200: {
            "content": {
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {},
                "text/csv": {},
            },
            "description": "Файл выписки",
        },
        **_ERRORS,
    },
)
def membership_statement_export(
    membership_id: UUID,
    format: Literal["xlsx", "csv"] = "xlsx",
    from_: Optional[date] = Query(None, alias="from"),
    to: Optional[date] = None,
    include_voided: bool = False,
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
) -> Response:
    """Выписка файлом (xlsx / csv)."""
    try:
        data, content_type, filename = PaymentsReports(db).statement_file(
            user["org_id"], membership_id, fmt=format, date_from=from_, date_to=to, include_voided=include_voided)
    except PaymentError as exc:
        raise _http(exc)
    return Response(
        content=data, media_type=content_type,
        headers=xlsx_style.attachment_headers(filename))


@router.get("/org/payments/receipts", response_model=ReceiptsReport, responses=_ERRORS)
def receipts_report(
    from_: date = Query(..., alias="from"),
    to: date = Query(...),
    group_by: Literal["day", "month"] = "day",
    method: Optional[str] = None,
    group_id: Optional[UUID] = None,
    teacher_id: Optional[UUID] = None,
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """«Поступления центра»: сколько пришло, куда ушло, прощено, возвращено; по способам / группам / преподавателям;
    позиция «долг / аванс» на сегодня; сверка. Диапазон ≤ 366 дней, ``group_by=day`` — ≤ 92."""
    try:
        return PaymentsReports(db).receipts_report(
            user["org_id"], from_, to, group_by=group_by, method=method, group_id=group_id, teacher_id=teacher_id)
    except PaymentError as exc:
        raise _http(exc)


@router.get("/org/payments/receipts/items", response_model=ReceiptItems, responses=_ERRORS)
def receipts_items(
    from_: date = Query(..., alias="from"),
    to: date = Query(...),
    column: Literal["received", "to_past_debt", "to_current", "to_advance", "written_off", "refunded"] = "received",
    bucket: Optional[str] = Query(None, description="День YYYY-MM-DD или месяц YYYY-MM из series"),
    method: Optional[str] = None,
    group_id: Optional[UUID] = None,
    teacher_id: Optional[UUID] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Раскрытие цифры отчёта до конкретных оплат / прощённых долгов / возвратов."""
    try:
        return PaymentsReports(db).receipts_items(
            user["org_id"], from_, to, column=column, bucket=bucket, method=method, group_id=group_id,
            teacher_id=teacher_id, limit=limit, offset=offset)
    except PaymentError as exc:
        raise _http(exc)


@router.get("/org/payments/balances", response_model=BalancesPage, responses=_ERRORS)
def payments_balances(
    kind: Literal["debt", "debtors", "to_pay", "advance"] = "debtors",
    group_id: Optional[UUID] = None,
    teacher_id: Optional[UUID] = None,
    search: Optional[str] = Query(None, max_length=100),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Раскрытие «позиции»: членства с неоплаченной суммой / авансом (в том числе ушедших и архивных). ``kind``: ``debtors`` — есть долг (срок прошёл), ``to_pay`` — есть сумма «К оплате» (в сроке),
    ``advance``; ``debt`` — старое имя ``debtors``. В ответе суммы ВСЕХ строк фильтра: ``debt_total`` = Σ ``debt_amount``, ``due_total`` = Σ ``due_amount``."""
    try:
        return PaymentsReports(db).balances(
            user["org_id"], kind=kind, group_id=group_id, teacher_id=teacher_id, search=search, limit=limit, offset=offset)
    except PaymentError as exc:
        raise _http(exc)

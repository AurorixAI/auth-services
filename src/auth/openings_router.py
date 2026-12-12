"""
ALGO - OPENING-BULK endpoints: «Остатки на начало» (the table of every membership, the batch preview / apply, the state of the checklist, the
Excel round trip).

Mounted by ``payments_router`` (under ``/api/v1/auth``).  The routes and their schemas are the FROZEN contract of the pack
(``artifacts/partner_doc_check/openings_contract.json``, ``tests/fixtures/openings``).  Guard of every route: ``require_payments_access`` (the owner,
or an admin with the right to money; everybody else 403); everything is limited to the organisation of the caller (a foreign id = not found).
"""
from typing import Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from sqlalchemy.orm import Session

from src.core.database import get_db

from . import issued_check, money_effects, xlsx_style
from .dependencies import require_payments_access
from .openings_schemas import (
    OpeningBatchApplied,
    OpeningBatchPreview,
    OpeningBatchPreviewRequest,
    OpeningBatchRequest,
    OpeningsError,
    OpeningsImportPreview,
    OpeningsList,
    OpeningsStateIn,
    OpeningsSummary,
)
from .logica_service import opening_allowed
from .openings_service import MAX_IMPORT_BYTES, OpeningsService
from .payments_service import OpeningOwnerOnly, PaymentError

router = APIRouter(tags=["Openings"])  # the prefix /auth comes from payments_router

_ERRORS = {403: {"model": OpeningsError}, 404: {"model": OpeningsError}, 409: {"model": OpeningsError}, 422: {"model": OpeningsError}}
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _http(exc: PaymentError) -> HTTPException:
    return HTTPException(exc.status_code, exc.detail)


def _role(user: dict) -> str:
    return user["org_role"]                       # W1 S15: the role of the live membership, never a default (these routes are behind the manager dependency)


def _can_set(result, user: dict):
    """R3c Г1: ``can_set_opening`` of the ASKING user (the cached summary is shared by the centre, so the field is set on a copy)."""
    allowed = opening_allowed(result.launch_closed, _role(user))
    update = {"can_set_opening": allowed, "can_reopen_launch": result.launch_closed and _role(user) == "owner"}
    groups = getattr(result, "groups", None)
    if groups and not allowed:      # Money-2 С4(б): a row is not editable for the one who may not set an opening (the same rule as the field above); the copy keeps the cached list of the centre as it is
        update["groups"] = [g.model_copy(update={"memberships": [r.model_copy(update={"editable": False, "reason_not_editable": r.reason_not_editable or OpeningOwnerOnly.TEXT}) for r in g.memberships]}) for g in groups]
    return result.model_copy(update=update)


@router.get("/org/opening-balances", response_model=OpeningsList, responses=_ERRORS)
def list_openings(
    group_id: Optional[UUID] = None,
    missing_only: bool = Query(False, description="Только членства без остатка (до начала учёта, без денег)"),
    q: Optional[str] = Query(None, max_length=100, description="Поиск: фамилия, имя, ID ученика"),
    include_left: bool = Query(False, description="Добавить ушедших до начала учёта (им доступен только долг)"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Все активные членства центра по группам: что внесено, версия строки, можно ли править. Без пересчёта долгов."""
    try:
        return _can_set(OpeningsService(db).list(user["org_id"], group_id=group_id, missing_only=missing_only, q=q, include_left=include_left), user)
    except PaymentError as exc:
        raise _http(exc)


@router.get("/org/opening-balances/summary", response_model=OpeningsSummary, responses=_ERRORS)
def openings_summary(user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Состояние запуска и счётчики без строк (баннер «Должников», чек-лист настроек)."""
    try:
        return _can_set(OpeningsService(db).summary(user["org_id"], use_cache=True), user)
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/opening-balances/batch/preview", response_model=OpeningBatchPreview, responses=_ERRORS)
def preview_batch(request: OpeningBatchPreviewRequest, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Сухой прогон пакета: ошибки по строкам, сводка по видам, эффект на долги, digest. Ничего не пишется."""
    try:
        out = OpeningsService(db).preview(user["org_id"], request, _role(user))
        if out.ok:          # LEDGER-FREEZE Б1: the REAL batch runs once more inside a transaction that is rolled back: what it leaves above «можно вернуть» is the block of the window
            watch = _watch(db, user, request, "остатки на начало заполнены")
            try:
                with money_effects.writes_rolled_back(db):
                    watch.around(lambda: OpeningsService(db).apply(user["org_id"], user["user_id"], _role(user), OpeningBatchRequest(items=request.items, reason=request.reason or "проба расчёта", digest=out.digest, idempotency_key=uuid4())))()
            except PaymentError:          # the pass that measures is not the write: a refusal of the write (the check after the writes, a stale row) is the answer of the write; the probe gives the plan as it did before the check
                out.issued = None
            else:
                watch.refuse_without_right()
                out.issued = watch.block
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/opening-balances/batch", response_model=OpeningBatchApplied, responses=_ERRORS)
def apply_batch(request: OpeningBatchRequest, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Применить пакет одной транзакцией (всё или ничего). Повтор того же idempotency_key — тот же ответ."""
    try:
        watch = _watch(db, user, request, "остатки на начало заполнены")
        out = watch.around(lambda: OpeningsService(db).apply(user["org_id"], user["user_id"], _role(user), request))()
        out.issued = watch.block
        return out
    except PaymentError as exc:
        raise _http(exc)


def _watch(db: Session, user: dict, request, what: str) -> issued_check.IssuedWatch:
    """LEDGER-FREEZE Б1: the check of the money handed out for a batch of openings: the memberships of its rows (the road is the money right's)."""
    ids = [i.membership_id for i in request.items]          # ``IssuedWatch`` reads the codes softly: a bad code is answered by the batch itself (422 / 404), as before the check
    return issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, memberships=ids, actor_role=_role(user), what=what, confirm=getattr(request, "confirmDebts", None),
                                    source={"kind": "openings_batch", "memberships": len(ids)}, centre_first=True)


@router.post("/org/opening-balances/state", response_model=OpeningsSummary, responses=_ERRORS)
def set_openings_state(request: OpeningsStateIn, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """«Готово» / «Не нужно»: состояние запуска остатков; ``pending`` — вернуть запуск (только владелец)."""
    try:
        return _can_set(OpeningsService(db).set_state(user["org_id"], user["user_id"], request.state, _role(user)), user)
    except PaymentError as exc:
        raise _http(exc)


@router.get(
    "/org/opening-balances/export",
    responses={200: {"content": {_XLSX: {}}, "description": "Файл остатков (лист «Остатки»)"}, **_ERRORS},
)
def export_openings(
    group_id: Optional[UUID] = None,
    missing_only: bool = False,
    q: Optional[str] = Query(None, max_length=100),
    include_left: bool = False,
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
) -> Response:
    """Остатки файлом .xlsx, заполненным текущими значениями: первый лист «Инструкция», лист «Остатки» (заголовок, колонки импорта, справочные серые, «Итого», скрытые ID в конце); читается по названиям колонок."""
    try:
        data, filename = OpeningsService(db).export(user["org_id"], group_id=group_id, missing_only=missing_only, q=q, include_left=include_left)
    except PaymentError as exc:
        raise _http(exc)
    return Response(content=data, media_type=_XLSX, headers=xlsx_style.attachment_headers(filename))


@router.post("/org/opening-balances/import/preview", response_model=OpeningsImportPreview, responses=_ERRORS)
async def import_preview(file: UploadFile = File(...), user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Разобрать файл остатков (.xlsx, ≤ 5 МБ, ≤ 5 000 строк): что будет изменено, ошибки строк, готовые items для POST /batch. Ничего не пишется."""
    data = await file.read(MAX_IMPORT_BYTES + 1)
    try:
        return await run_in_threadpool(OpeningsService(db).import_preview, user["org_id"], data, _role(user))
    except PaymentError as exc:
        raise _http(exc)

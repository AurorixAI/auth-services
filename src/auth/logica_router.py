"""
ALGO - LOGIC-A endpoints (pack «деньги»): opening balance, pause, leave / archive with money, lesson type of a group.

Mounted by ``payments_router`` (so under ``/api/v1/auth``).  The routes and their schemas are the FROZEN contract of the
pack (``artifacts/partner_doc_check/logicA_contract.json``, ``tests/fixtures/logicA``): a change needs a change of the spec
(``logicA_spec.md``) and of the schemas first.  Guards: opening balance / leave settlement / price - ``require_payments_access``;
pause, lesson type - ``require_payments_access`` too (Money-1 A4: they move money, so the owner or an administrator with the right only); leave - ``require_org_admin``, the part with money asks the right inside.
"""
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from sqlalchemy.orm import Session

from src.core.database import get_db

from . import issued_check
from . import money_effects
from .leave_service import LeaveService
from .lesson_types import LessonTypeService
from .logica_service import OpeningService, PauseService, pause_overlap_guard
from .payments_service import PaymentError
from .dependencies import has_payments_access, require_org_admin, require_payments_access
from .payments_schemas import (
    GroupLessonTypeChanged,
    GroupLessonTypes,
    LeavePreview,
    LeaveRequest,
    LeaveResult,
    LessonTypePut,
    LogicAError,
    OpeningOut,
    OpeningPut,
    OpeningSaved,
    OpeningVoided,
    PauseCreate,
    PauseOut,
    PausePatch,
    PauseSaved,
    PauseVoid,
    PauseVoided,
    OpeningVoidIn,
)

router = APIRouter(tags=["LogicA"])  # the prefix /auth comes from payments_router

_ERRORS = {403: {"model": LogicAError}, 404: {"model": LogicAError}, 409: {"model": LogicAError}, 422: {"model": LogicAError}}


def _http(exc: PaymentError) -> HTTPException:
    return HTTPException(exc.status_code, exc.detail)


def _role(user: dict) -> str:
    return user["org_role"]                       # W1 S15: the role of the live membership, never a default (these routes are behind the manager dependency)


# ---- opening balance ------------------------------------------------------------------------------------


@router.get("/org/memberships/{membership_id}/opening-balance", response_model=Optional[OpeningOut], responses=_ERRORS)
def get_opening(membership_id: UUID, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Остаток на начало: живая запись членства или null."""
    try:
        return OpeningService(db).get(user["org_id"], membership_id)
    except PaymentError as exc:
        raise _http(exc)


@router.put("/org/memberships/{membership_id}/opening-balance", response_model=OpeningSaved, responses=_ERRORS)
def put_opening(
    membership_id: UUID,
    request: OpeningPut,
    dry_run: bool = Query(False, description="Только посчитать последствия, ничего не писать"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Создать / заменить остаток на начало (все поля пустые = отменить живой)."""
    try:
        money = has_payments_access(user, db)
        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=money, memberships=[membership_id], actor_role=_role(user), confirm=request.confirmDebts,
                                         what="остаток на начало изменён", source={"kind": "opening", "membershipId": str(membership_id)})
        out, block = issued_check.run(db, watch, lambda dry: OpeningService(db).put(user["org_id"], membership_id, user["user_id"], request, dry_run=dry, actor_role=_role(user)), dry_run=dry_run)
        out.issued = block
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/opening-balances/{opening_id}/void", response_model=OpeningVoided, responses=_ERRORS)
def void_opening(
    opening_id: UUID, request: OpeningVoidIn, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)
):
    try:
        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=has_payments_access(user, db), actor_role=_role(user), confirm=request.confirmDebts, what="остаток на начало отменён",
                                         memberships=_opening_memberships(db, user["org_id"], opening_id), source={"kind": "opening_void", "id": str(opening_id)})
        out = watch.around(lambda: OpeningService(db).void(user["org_id"], opening_id, user["user_id"], request.reason, actor_role=_role(user)))()
        out.issued = watch.block
        return out
    except PaymentError as exc:
        raise _http(exc)


def _opening_memberships(db: Session, org_id, opening_id: UUID) -> list:
    """The membership of an opening balance (the scope of the check of the money handed out); an unknown opening is the service's own 404."""
    from src.models.auth import MembershipOpeningBalance

    return [m for (m,) in db.query(MembershipOpeningBalance.membership_id).filter(MembershipOpeningBalance.id == opening_id, MembershipOpeningBalance.org_id == org_id).all()]


# ---- pause ----------------------------------------------------------------------------------------------


@router.get("/org/memberships/{membership_id}/pauses", response_model=list[PauseOut], responses=_ERRORS)
def list_pauses(membership_id: UUID, user: dict = Depends(require_org_admin), db: Session = Depends(get_db)):
    try:
        return PauseService(db).list(user["org_id"], membership_id)
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/memberships/{membership_id}/pauses", response_model=PauseSaved, status_code=201, responses={**_ERRORS, **money_effects.probe_responses(PauseSaved)})
def create_pause(
    response: Response,
    membership_id: UUID,
    request: PauseCreate,
    dry_run: bool = Query(False),
    idempotency_key: Optional[UUID] = Header(None, alias="Idempotency-Key"),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Пауза: дни паузы не начисляются, место сохраняется. Те же даты повторно (двойной клик) - ничего нового."""
    try:
        money = has_payments_access(user, db)
        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=money, memberships=[membership_id], actor_role=_role(user), confirm=request.confirmDebts,
                                         what=f"пауза {request.first_day.strftime('%d.%m')}–{request.last_day.strftime('%d.%m')} поставлена", source={"kind": "pause", "membershipId": str(membership_id)}, guard=pause_overlap_guard)
        out, block = issued_check.run(db, watch, lambda dry: PauseService(db).create(
            user["org_id"], membership_id, user["user_id"], request, dry_run=dry, money=money, owner=user.get("org_role") == "owner", actor_role=_role(user)), dry_run=dry_run)
        out.issued = block
        money_effects.answer_probe(response, dry_run)
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.patch("/org/pauses/{pause_id}", response_model=PauseSaved, responses=_ERRORS)
def patch_pause(
    pause_id: UUID,
    request: PausePatch,
    dry_run: bool = Query(False),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    try:
        money = has_payments_access(user, db)
        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=money, memberships=_pause_memberships(db, user["org_id"], pause_id), actor_role=_role(user),
                                         confirm=request.confirmDebts, what=f"пауза{_pause_span(db, user['org_id'], pause_id)} изменена", source={"kind": "pause", "id": str(pause_id)})
        measuring = request.model_copy(update={"reason": request.reason or "проба расчёта"}) if dry_run else request      # the window asks no reason yet: the real pass that measures the block gets a placeholder
        out, block = issued_check.run(db, watch, lambda dry: PauseService(db).patch(
            user["org_id"], pause_id, user["user_id"], request if dry or not dry_run else measuring, dry_run=dry, money=money, owner=user.get("org_role") == "owner", actor_role=_role(user)), dry_run=dry_run)
        out.issued = block
        return out
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/pauses/{pause_id}/void", response_model=PauseVoided, responses=_ERRORS)
def void_pause(pause_id: UUID, request: PauseVoid, dry_run: bool = Query(False), user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    try:
        money = has_payments_access(user, db)
        watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=money, memberships=_pause_memberships(db, user["org_id"], pause_id), actor_role=_role(user),
                                         confirm=request.confirmDebts, what=f"пауза{_pause_span(db, user['org_id'], pause_id)} снята", source={"kind": "pause", "id": str(pause_id)})
        out, block = issued_check.run(db, watch, lambda dry: PauseService(db).void(
            user["org_id"], pause_id, user["user_id"], request.reason, money=money, actor_role=_role(user), dry_run=dry), dry_run=dry_run)
        out.issued = block
        return out
    except PaymentError as exc:
        raise _http(exc)


def _pause_span(db: Session, org_id, pause_id: UUID) -> str:
    """«12.11–19.11» of a pause (the words of the line of the journal of money: «пауза 12.11–19.11 снята»); empty when the pause is not there (the service answers 404)."""
    from src.models.auth import MembershipPause

    row = db.query(MembershipPause.first_day, MembershipPause.last_day).filter(MembershipPause.id == pause_id, MembershipPause.org_id == org_id).first()
    return f" {row[0].strftime('%d.%m')}–{row[1].strftime('%d.%m')}" if row else ""


def _pause_memberships(db: Session, org_id, pause_id: UUID) -> list:
    """The membership of a pause (the scope of the check of the money handed out); a pause that is not there is the service's own 404 (the check is built with no scope)."""
    from src.models.auth import MembershipPause

    return [m for (m,) in db.query(MembershipPause.membership_id).filter(MembershipPause.id == pause_id, MembershipPause.org_id == org_id).all()]


# ---- leave / archive with money -------------------------------------------------------------------------


@router.get("/org/groups/{group_id}/students/{student_id}/leave-preview", response_model=LeavePreview, responses=_ERRORS)
def leave_preview(group_id: UUID, student_id: UUID, user: dict = Depends(require_org_admin), db: Session = Depends(get_db)):
    """Что будет с деньгами ученика, если убрать его из группы сейчас: долг / аванс / возвратимое по этому членству."""
    try:
        return LeaveService(db).preview_group(user["org_id"], group_id, student_id, money=has_payments_access(user, db))
    except PaymentError as exc:
        raise _http(exc)


@router.post("/org/groups/{group_id}/students/{student_id}/leave", response_model=LeaveResult, responses=_ERRORS)
def leave_group(
    group_id: UUID,
    student_id: UUID,
    request: Optional[LeaveRequest] = None,
    user: dict = Depends(require_org_admin),
    db: Session = Depends(get_db),
):
    """Убрать из группы + выбранное с деньгами (``keep`` / ``writeoff`` / ``refund``) в одной транзакции."""
    try:
        return LeaveService(db).leave(user["org_id"], str(group_id), str(student_id), user["user_id"], _role(user), request,
                                      money=has_payments_access(user, db))
    except PaymentError as exc:
        raise _http(exc)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/org/students/{student_id}/archive-preview", response_model=LeavePreview, responses=_ERRORS)
def archive_preview(student_id: UUID, user: dict = Depends(require_org_admin), db: Session = Depends(get_db)):
    """Что будет с деньгами ученика по каждой его группе, если отправить его в архив сейчас."""
    try:
        return LeaveService(db).preview_student(user["org_id"], student_id, money=has_payments_access(user, db))
    except PaymentError as exc:
        raise _http(exc)


# ---- lesson type of a group -----------------------------------------------------------------------------


@router.get("/org/groups/{group_id}/lesson-types", response_model=GroupLessonTypes, responses=_ERRORS)
def get_lesson_types(group_id: UUID, user: dict = Depends(require_org_admin), db: Session = Depends(get_db)):
    try:
        return LessonTypeService(db).get(user["org_id"], group_id)
    except PaymentError as exc:
        raise _http(exc)


@router.put("/org/groups/{group_id}/lesson-type", response_model=GroupLessonTypeChanged, responses=_ERRORS)
def put_lesson_type(
    group_id: UUID,
    request: LessonTypePut,
    dry_run: bool = Query(False),
    user: dict = Depends(require_payments_access),
    db: Session = Depends(get_db),
):
    """Тип занятий группы с даты (по умолчанию сегодня; не раньше начала учёта центра и не в закрытый месяц). Список ведомостей — только владельцу."""
    try:
        return LessonTypeService(db).put(user["org_id"], group_id, user["user_id"], request, dry_run=dry_run,
                                         owner=user.get("org_role") == "owner", actor_role=_role(user))
    except PaymentError as exc:
        raise _http(exc)

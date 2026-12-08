"""PAY-F, part 2: the routes of «Выходной день центра» (mounted into the auth router: ``/api/v1/auth/org/days-off``).

Owner / admin of the centre give, list and cancel a day off; any member of the centre may ask whether a date is one (the hint when a lesson is created)."""
from __future__ import annotations

from datetime import date
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from src.core.database import get_db

from .dependencies import require_org_member
from .cancellation_kind import ChangeCancellationKind, change_cancellation_kind
from . import issued_check
from .days_off import DayOffVoidIn, DayOffApplied, DayOffDates, DayOffForDate, DayOffOut, DayOffPlan, DayOffRequest, DaysOffService, DayOffVoided
from .dependencies import require_payments_access
from .ops_router import _manager

# R3 #1 (I-6): a day off moves money - it turns the cancellations «по вине центра» into «праздник» (and back), which gives the students' deductions back or takes
# them; the write routes are for the owner / an administrator with the money right, the journal (a read) stays for any manager.
router = APIRouter(tags=["PAY-F days off"])


def _service(db: Session) -> DaysOffService:
    from .service import AuthService  # lazy: router.py imports this module while it is being imported itself

    return DaysOffService(AuthService(db))


@router.get("/org/days-off", response_model=List[DayOffOut])
def list_days_off(user: dict = Depends(_manager), db: Session = Depends(get_db)):
    """The journal of the days off (the live ones and the cancelled ones)."""
    return _service(db).list(user["org_id"])


@router.get("/org/days-off/for-date", response_model=DayOffForDate)
def day_off_for_date(day: date = Query(..., alias="date"), user: dict = Depends(require_org_member), db: Session = Depends(get_db)):
    """Is ``date`` a day off of the centre (a warning when a lesson is created on it - never a block)."""
    return _service(db).for_date(user["org_id"], day)


@router.post("/org/days-off/preview", response_model=DayOffPlan)
def preview_day_off(request: DayOffDates, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Dry run: how many lessons in how many groups would be cancelled, and which cannot be cancelled (nothing is written)."""
    return _service(db).plan(user["org_id"], request)


@router.post("/org/days-off", response_model=DayOffApplied, status_code=201)
def create_day_off(request: DayOffRequest, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Give the day off and cancel its lessons (the usual cancellation, kind ``holiday``)."""
    return _service(db).create(user["org_id"], user["user_id"], request)


@router.post("/org/days-off/{day_off_id}/apply", response_model=DayOffApplied)
def apply_day_off(day_off_id: UUID, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Finish a day off (idempotent): the lessons already cancelled stay, the rest is tried again (the exam-service did not answer, a lesson was busy)."""
    return _service(db).apply(user["org_id"], user["user_id"], day_off_id)


@router.post("/org/days-off/{day_off_id}/void", response_model=DayOffVoided)
def void_day_off(day_off_id: UUID, request: Optional[DayOffVoidIn] = None, dry_run: bool = Query(False), user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """«Отменить выходной»: its own, untouched, future lessons come back; the others are listed (``dry_run``: only the lists).  LEDGER-FREEZE Б1: the lessons that come back count again - money already handed out
    over what they cost is a block ``issued`` (409 without the confirmation ``confirmDebts``)."""
    watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, groups=_day_off_groups(db, user["org_id"], day_off_id), actor_role=user["org_role"],
                                     confirm=request.confirmDebts if request else None, what="выходной отменён", source={"kind": "day_off_void", "id": str(day_off_id)})
    out, block = issued_check.run(db, watch, lambda dry: _service(db).void(user["org_id"], user["user_id"], user["org_role"], day_off_id, dry_run=dry), dry_run=dry_run)
    out.issued = block
    return out


def _day_off_groups(db: Session, org_id, day_off_id: UUID) -> list:
    """The groups that have a cancelled lesson on a date of the day off (the scope of the check of the money handed out); an unknown day off is the service's own 404."""
    from src.models.auth import GroupAttendance, OrgDayOff

    row = db.query(OrgDayOff).filter(OrgDayOff.id == day_off_id, OrgDayOff.org_id == org_id).first()
    if row is None:
        return []
    return [g for (g,) in db.query(GroupAttendance.group_id).filter(GroupAttendance.org_id == org_id, GroupAttendance.status == "cancelled", GroupAttendance.lesson_date >= row.date_from.isoformat(),
                                                                      GroupAttendance.lesson_date <= row.date_to.isoformat()).distinct().all()]


@router.put("/org/groups/{group_id}/attendance/cancellation-kind")
def put_cancellation_kind(group_id: UUID, request: ChangeCancellationKind, dry_run: bool = Query(False, description="1 — ничего не писать, вернуть последствия подтверждения / смены вида"),
                          user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """«Изменить причину отмены»: the kind of a lesson that is already cancelled (``centre`` / ``holiday``), owner / admin, with a reason; the recalculation follows by itself."""
    return change_cancellation_kind(db, user["org_id"], str(group_id), request, actor_id=user["user_id"], dry_run=dry_run)

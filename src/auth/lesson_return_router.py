"""Money-1 A2 / A3: «Вернуть проведённый урок» and the impact of a correction of a held lesson.

Mounted by ``router.py`` (under ``/api/v1/auth``).  Both move or show money of a held lesson: the one dependency of the money rights (``require_payments_access``)."""
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from src.core.database import get_db

from . import issued_check
from .dependencies import money_rights_flag, require_org_member, require_payments_access
from .lesson_return import AttendanceImpactRequest, ReturnLessonRequest, correction_impact, return_completed_lesson

router = APIRouter(tags=["LessonReturn"])


@router.post("/org/groups/{group_id}/attendance/return")
def return_held_lesson(group_id: UUID, request: ReturnLessonRequest, user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Вернуть проведённый урок в «не проведён» (причина обязательна, месяц должен быть открыт). ``dryRun`` — только последствия для денег; ответ: ``moneyEffects``."""
    watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, groups=[group_id], actor_role=user["org_role"], confirm=request.confirmDebts,
                                     what=f"урок {request.lessonDate.strftime('%d.%m')} возвращён на отметку", source={"kind": "lesson_return", "groupId": str(group_id), "lessonId": request.lessonId, "lessonDate": request.lessonDate.isoformat()})

    def action(dry: bool) -> dict:
        return return_completed_lesson(db, user["org_id"], group_id, _asking(db, group_id, request, dry), actor_id=user["user_id"], owner=user.get("org_role") == "owner")

    out, block = issued_check.run(db, watch, action, dry_run=request.dryRun)
    out["issued"] = block
    return out


def _asking(db: Session, group_id: UUID, request: ReturnLessonRequest, dry: bool) -> ReturnLessonRequest:
    """The request the check runs: the window (``dry``) as it came; the measurement of the window runs the REAL return, which needs the version of the lesson the screen saw - the current one is read."""
    from src.models.auth import GroupAttendance

    if dry:
        return request.model_copy(update={"dryRun": True})
    if not request.dryRun:
        return request          # a real write asks for the version as always (422 ``VERSION_REQUIRED``)
    version = request.expectedVersion or db.query(GroupAttendance.version).filter(GroupAttendance.group_id == group_id, GroupAttendance.lesson_id == request.lessonId, GroupAttendance.lesson_date == request.lessonDate.isoformat()).scalar()
    return request.model_copy(update={"dryRun": False, "expectedVersion": int(version) if version else None})


@router.post("/org/groups/{group_id}/attendance/impact")
def attendance_correction_impact(group_id: UUID, request: AttendanceImpactRequest, user: dict = Depends(require_org_member), money_right: bool = Depends(money_rights_flag),
                                 db: Session = Depends(get_db)):
    """Что исправление отметок проведённого урока сделает с деньгами (ничего не записывает): ответ ``moneyEffects``.  Владелец и администратор с правом на деньги — со всем; преподаватель
    своего урока — то же без сумм (месяц и состояние ведомости, как у остальных без права); чужой урок без права — 403 ``MONEY_RIGHT_REQUIRED`` (R3 #24)."""
    return correction_impact(db, user["org_id"], group_id, request, owner=user.get("org_role") == "owner" and money_right, money_right=money_right, actor_id=user["user_id"])

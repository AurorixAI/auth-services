"""ALGO-95: the routes of «Начало занятий группы» (mounted into the auth router: ``/api/v1/auth/org/groups/{id}/lessons-start``).

``GET`` - everyone who sees the group (the dates of payment and the sums are the money right's only); ``PUT`` - the owner / an administrator with the money right (a probe: ``?dry_run=true``)."""
from __future__ import annotations

from datetime import date as date_type
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.core.database import get_db

from . import issued_check
from . import recalc_issued as ri
from .attendance_access import is_org_manager
from .dependencies import has_payments_access, require_org_member, require_payments_access
from .lessons_start import LessonsStartService
from .ops_rules import forbidden

router = APIRouter(tags=["ALGO-95 lessons start"])


class LessonsStartPut(BaseModel):
    date: date_type
    expected: date_type                                                          # the start the person saw: another one now = 409 ``LESSONS_START_CHANGED``
    answer: Optional[Literal["yes", "no"]] = None                                # «Да, занималась» / «Нет»; ``None`` - «Изменить» without the question
    confirmDebts: Optional[List[ri.DebtConfirm]] = Field(None, max_length=500)    # the list of the debts the screen saw (the window «выдано»)


@router.get("/org/groups/{group_id}/lessons-start")
def get_lessons_start(group_id: str, user: dict = Depends(require_org_member), db: Session = Depends(get_db)):
    """The card of the group: the start of the lessons, who said it, the question «the group worked earlier?» (a teacher sees only that there is one, without dates of payment)."""
    from .service import AuthService

    try:
        group = AuthService(db)._require_group_read_access(user["org_id"], group_id, actor_id=user["user_id"], is_org_admin=is_org_manager(user))
    except PermissionError as exc:
        raise forbidden("NO_GROUP_ACCESS", str(exc))
    return LessonsStartService(db).read(user["org_id"], group, money_right=has_payments_access(user, db), teacher=user["org_role"] == "teacher")


@router.put("/org/groups/{group_id}/lessons-start")
def put_lessons_start(group_id: str, request: LessonsStartPut, dry_run: bool = Query(False), user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Move the start of the lessons (or answer «no, earlier it did not work»).  The same code answers a probe and writes; exam-service is asked before the locks; the check of the money handed out is the usual one."""
    return apply_start(db, user, group_id, request, dry_run=dry_run)


def apply_start(db: Session, user: dict, group_id: str, request: LessonsStartPut, *, dry_run: bool) -> dict:
    """The body of the route (a test of two people at one moment calls it on two sessions)."""
    service = LessonsStartService(db)
    exams = service.exam_records(user["org_id"], group_id, request.date, request.expected)
    watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, groups=[group_id], actor_role=user["org_role"], confirm=request.confirmDebts,
                                     what="начало занятий изменено", source={"kind": "lessons_start", "groupId": str(group_id)})
    out, block = issued_check.run(db, watch, lambda dry: service.change(user["org_id"], group_id, typed=request.date, expected=request.expected, answer=request.answer, actor_id=user["user_id"],
                                                                        actor_role=user["org_role"], exams=exams, dry=dry), dry_run=dry_run)
    out["issued"] = block
    if not dry_run:
        note = service.after_write(user["org_id"], group_id, user["user_id"])
        if note:
            out["savedText"] = f"{out['savedText']}. {note}"
    return out

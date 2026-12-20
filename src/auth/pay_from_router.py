"""ALGO-101: the route of «Исправить „Оплату с“» (mounted into the auth router: ``PUT /api/v1/auth/org/memberships/{id}/pay-from``).

The money right's (the owner / an administrator with it); a probe is ``?dry_run=true`` and answers what the write answers (one code).  The read is ``payFrom`` of the row of the participation (``pay_from_edit.lines``)."""
from __future__ import annotations

from datetime import date as date_type
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.core.database import get_db

from . import issued_check
from . import recalc_issued as ri
from .dependencies import require_payments_access
from .pay_from_edit import PayFromService

router = APIRouter(tags=["ALGO-101 pay from"])


class PayFromPut(BaseModel):
    date: date_type
    expected: date_type                                                          # the day the person saw: another one now = 409 ``PAY_FROM_CHANGED``
    confirmDebts: Optional[List[ri.DebtConfirm]] = Field(None, max_length=500)    # the list of the debts the screen saw (the window «выдано»)


@router.put("/org/memberships/{membership_id}/pay-from")
def put_pay_from(membership_id: str, request: PayFromPut, dry_run: bool = Query(False), user: dict = Depends(require_payments_access), db: Session = Depends(get_db)):
    """Move the day a student pays from in one group (a probe: ``?dry_run=true``).  The same code answers a probe and writes; the check of the money handed out is the usual one."""
    return apply_pay_from(db, user, membership_id, request, dry_run=dry_run)


def apply_pay_from(db: Session, user: dict, membership_id: str, request: PayFromPut, *, dry_run: bool) -> dict:
    """The body of the route (a test of two people at one moment calls it on two sessions): the locks are student -> group -> participation (the student here, the rest in ``IssuedWatch``)."""
    service = PayFromService(db)
    if not dry_run:
        service.lock_student(user["org_id"], membership_id)
    watch = issued_check.IssuedWatch(db, user["org_id"], actor_id=user["user_id"], money_right=True, memberships=[membership_id], actor_role=user["org_role"], confirm=request.confirmDebts,
                                     what="«Оплата с» исправлена", source={"kind": "pay_from", "membershipId": str(membership_id)})
    out, block = issued_check.run(db, watch, lambda dry: service.change(user["org_id"], membership_id, typed=request.date, expected=request.expected, actor_id=user["user_id"],
                                                                         actor_role=user["org_role"], dry=dry), dry_run=dry_run)
    out["issued"] = block
    return out

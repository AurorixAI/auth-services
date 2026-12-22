"""
ALGO - LOGIC-A (F9, F13): a student leaves a group / is archived WITH his money.

Before the leaving the server shows the account «after the leaving» (the ledger with every stay closed today) and the owner chooses per
membership: ``keep`` (default), ``writeoff`` (only a debt; the reason is mandatory) or ``refund`` (only a refundable advance; the method is
mandatory).  The choice is carried out in the SAME transaction as the leaving, after the stay is closed; the numbers the client saw
(``expected_unpaid`` / ``expected_refundable``) are checked again under the locks - a difference is 409 ``BALANCE_CHANGED`` with the fresh
numbers and nothing is done.  A debt that is kept can still be paid after the leaving (S-5: not more than the debt).

Closing a stay also (F13) ends the individual price of the membership the day after, and (decision 2) cuts / cancels its pauses - the same
hooks run for «Убрать из группы», for a transfer (``add_student_to_group``) and for the archiving.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple
from uuid import UUID

from sqlalchemy.orm import Session

from src.models.auth import Group, GroupAudit, Student, StudentGroup, StudentRefund, StudentWriteoff

from . import billing_ledger as bl
from . import business_clock as bc
from . import issued_check
from . import leave_effects
from . import lesson_not_marked
from . import ledger_service as ls
from . import payment_status as ps
from . import payments_texts as tx
from . import pricing
from .logica_service import AUDIT_OPENING_SET, AUDIT_OPENING_VOID, PauseService
from .membership_periods import close_period, naive_utc
from .payments_schemas import (
    FreshBalance,
    LeaveMembership,
    LeaveMoney,
    LeavePreview,
    LeaveRequest,
    LeaveResult,
    SettledOut,
    SettleItem,
)
from .payments_service import (
    AUDIT_REFUND,
    AUDIT_WRITEOFF,
    AUDIT_WRITEOFF_VOID,
    MethodRequired,
    MoneyAccessDenied,
    PaymentConflict,
    PaymentError,
    PaymentForbidden,
    PaymentInvalid,
    PaymentNotFound,
    PaymentService,
    ReasonRequired,
    _utcnow,
    deadlock_guard,
)

logger = logging.getLogger(__name__)

AUDIT_LEFT = "student_left_group"
BALANCE_NEEDS_MONEY_RIGHT = "У ученика есть неоплаченные занятия — убрать может владелец или сотрудник с правом на деньги"
BALANCE_NEEDS_MONEY_RIGHT_ADVANCE = "У ученика есть оплата вперёд — убрать может владелец или сотрудник с правом на деньги"      # only an advance blocks
BALANCE_NEEDS_MONEY_RIGHT_BOTH = "У ученика есть неоплаченные занятия и оплата вперёд — убрать может владелец или сотрудник с правом на деньги"      # both do      # Money-2 T11: ONE text for the leaving and the archive; a fact, no sum
BALANCE_CHANGED_TEXT = "Сумма изменилась, откройте окно заново"      # PAY-TAILS Б1.3: the one refusal of a window whose numbers (or day) moved
LEFT_GROUP_REASON = "left_group"
RETURN_REASON = "return_group"


class BalanceChanged(PaymentConflict):
    code = "BALANCE_CHANGED"


class OpeningNotAllowedAdd(PaymentInvalid):
    code = "OPENING_NOT_ALLOWED"


# ---- hooks run whenever a stay is closed / reopened ------------------------------------------------------------


def on_membership_closed(db: Session, membership: StudentGroup, left_at: datetime, actor_id: str, via: str) -> None:
    """F13 + pauses.  The caller closed the period (``close_period``) and holds the locks; nothing is committed here.

    The individual price (with a sum) in force on the last day ends the day after - a return is then priced by the group; the scheduled
    individual prices dated after the last day are cancelled (Р3-1б: they belong to the stay that ended, a return finds a clean book); the pauses
    after the last day are cancelled and the one that holds it is cut to it (``via="transfer"``: the transfer then creates their rest in the new group, Money-2 T2).  The author is mandatory:
    the price audit has no row without one."""
    left_day = ps.business_date(left_at)
    books = pricing.load_books(db, [membership.group_id], [membership.id])
    price = books.price(membership.id, membership.group_id, left_day)
    if price.source == pricing.SOURCE_OVERRIDE and price.amount is not None:
        pricing.write_override(db, membership.id, actor_id, amount=None, valid_from=left_day.fromordinal(left_day.toordinal() + 1),
                               reason=LEFT_GROUP_REASON)
    pricing.cancel_rows_after(db, membership.id, actor_id, left_day, markers=False, why=LEFT_GROUP_REASON)
    PauseService(db).close_at_leave(membership.id, left_day, actor_id, via=via)


EMPTY_STAY_REASON = "Пребывание закрыто в день записи — неоплаченной суммы нет"
STAY_CLOSED_VIA = "stay_closed_same_day"          # UZ-P0 С1: the mark of the line of the journal of decisions; the decision is taken by it, never by the words above


def cancel_forgiveness_of_empty_stay(db: Session, membership: StudentGroup, period, actor_id: str) -> List[UUID]:
    """Money-2 У4: the stay that has just been closed is of NO day (opened and closed on one business day without a counted mark, ``ls.stay_of_period``): the debt it had is gone, so the forgiveness
    given to it while it was open would stand as an advance (and the night would name it, I-1).  The live forgiveness of THIS stay is cancelled by the closing itself, in the same transaction, with a line
    of the journal of decisions (the author is the one who closes; the same line as the cancel by hand - no check of the age or of the role here); a debt that comes back later with a mark is an ordinary
    debt.  A forgiveness entered BEFORE the stay opened (Б11.19 п. 3: by the moment of the record, not by its date) belongs to an earlier stay of the membership and is left alone.  Returns the ids of the cancelled forgivenesses."""
    day = ps.business_date(period.joined_at)
    if period.left_at is None or ps.business_date(period.left_at) != day:
        return []
    rows = (db.query(StudentWriteoff).filter(StudentWriteoff.membership_id == membership.id, StudentWriteoff.voided_at.is_(None))
            .with_for_update().all())
    if not rows:
        return []
    org_id = db.query(Group.org_id).filter(Group.id == membership.group_id).scalar()
    loader = ls.LedgerLoader(db, str(org_id), day)
    loader.load_facts([membership.id])
    if ls.stay_of_period(period, loader.marked_of(membership.id)) is not None:
        return []
    gone = loader.forgiveness_to_cancel(membership.id, naive_utc(period.joined_at))          # Ф1 (Б11.19 п. 3): the records made since the piece was opened that the account after the closing does not use - one function with the window
    rows = [r for r in rows if r.id in gone]
    if not rows:
        return []
    pay = PaymentService(db)
    role = pay.role_of(org_id, actor_id)
    for row in rows:
        row.voided_at, row.voided_by, row.void_reason = _utcnow(), UUID(str(actor_id)), EMPTY_STAY_REASON
        pay._audit(org_id, membership, actor_id, role, AUDIT_WRITEOFF_VOID, {
            "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id), "writeoff_id": str(row.id), "amount": int(row.amount),
            "reason": row.void_reason, "effective_on": row.effective_on.isoformat(), "auto": True, "via": STAY_CLOSED_VIA})
    db.flush()
    return [r.id for r in rows]


def close_stay(db: Session, membership: StudentGroup, at: datetime, actor_id: str, via: str) -> None:
    """THE one way a stay ends - a leaving, a transfer, an archiving (Money-2: one rule, one function): the open period ends at ``at`` and the hooks of ``on_membership_closed`` run
    (the individual price ends, the scheduled prices are cancelled, the pauses are cut).  ``via``: ``leave`` / ``transfer`` / ``archive`` (the line of the journal says it)."""
    period = close_period(membership, at)
    db.flush()
    on_membership_closed(db, membership, at.replace(tzinfo=None), actor_id, via=via)
    if period is not None:
        cancel_forgiveness_of_empty_stay(db, membership, period, actor_id)


def on_membership_returned(db: Session, membership: StudentGroup, now: datetime, actor_id: Optional[str]) -> bool:
    """A student comes back to a group he left: the marker of the earlier leave that lies AFTER today (he came back the day he left) is taken
    back, and an individual price that is STILL in force then ends today - he is priced by the group (a price given with the return replaces
    that marker of the same day).  Returns True when a marker was written."""
    if not actor_id:
        return False
    today = ps.business_date(now)
    pricing.cancel_rows_after(db, membership.id, actor_id, today, markers=True, why=RETURN_REASON)
    books = pricing.load_books(db, [membership.group_id], [membership.id])
    price = books.price(membership.id, membership.group_id, today)
    if price.source == pricing.SOURCE_OVERRIDE and price.amount is not None:
        pricing.write_override(db, membership.id, actor_id, amount=None, valid_from=today, reason=RETURN_REASON)
        return True
    return False


class LeaveService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.pay = PaymentService(db)

    # ---- the account "after the leaving"

    def _after(self, org_id: str, membership_ids: Sequence[UUID], today: date, moment: Optional[datetime] = None):
        """``{membership_id: (ledger after leaving today, refundable on today, loader)}`` - the stays are closed on today in memory, AT ``moment`` (TRANSFER-PRORATION А4: the moment of the probe, now - the lessons of today that began before it are
        the stay's: the window says what the record of this very moment will say; the check of the record against the window (409) is by the numbers)."""
        moment = naive_utc(moment) if moment is not None else _utcnow()      # the clock of the stays is naive UTC
        loader = ls.LedgerLoader(self.db, str(org_id), today, closing=set(membership_ids), closing_at=moment)      # Money-2 У2: the stays are judged as closed today - by the same rule as the record (a stay opened today and closed today charges nothing)
        loader.load_facts(list(membership_ids))
        out: Dict[UUID, Tuple[bl.Ledger, int]] = {}
        for mid in membership_ids:
            inp = loader.build_input(mid)
            if inp is None:
                continue
            closed = bl.sliced_input(inp, today, moment)
            ledger = bl.run_ledger(closed)
            out[mid] = (ledger, min(ledger.refundable, bl.refundable_at(closed, today, moment)))
        return out, loader

    def require_money_right_for_balance(self, org_id: str, membership_ids: Sequence[UUID], money: bool, day: Optional[date] = None) -> None:
        """Money-1 A4 / Money-2 T11: a student who has PAID AHEAD or OWES leaves (or is archived) with his advance / debt and his paid-until date - the owner / an administrator with the right decides that.
        The one rule of the leaving and of the archive of a student; the text is the same for both and names no sum (403)."""
        if money:
            return
        after, _ = self._after(org_id, list(membership_ids), day or ps.business_today())      # PAY-TAILS Б5.1: ``day`` - the day of the action's own moment (the right and the action read ONE moment)
        owes = any(ledger.debt > 0 for ledger, _refundable in after.values())
        ahead = any(ledger.advance > 0 for ledger, _refundable in after.values())
        if owes or ahead:
            raise PaymentForbidden(BALANCE_NEEDS_MONEY_RIGHT_BOTH if owes and ahead else BALANCE_NEEDS_MONEY_RIGHT if owes else BALANCE_NEEDS_MONEY_RIGHT_ADVANCE)

    def _money(self, ledger: bl.Ledger, refundable: int, loader: ls.LedgerLoader, membership: StudentGroup, today: date, snap: Optional[leave_effects.Snap] = None) -> LeaveMoney:
        price = loader.books.price(membership.id, membership.group_id, today)
        named = {"debt_amount": snap.named_debt, "due_amount": snap.named_due, "due_until": snap.due_until, "becomes_debt": snap.turns} if snap is not None else {}
        return LeaveMoney(
            **named, unpaid=ledger.debt, advance=ledger.advance, refundable=refundable, paid_until=ledger.covered_through,
            charged_after_leave=ledger.charged, individual_price_ends=price.source == pricing.SOURCE_OVERRIDE and price.amount is not None)

    def _preview(self, org_id: str, memberships: Sequence[StudentGroup], groups: Dict[UUID, Group], money: bool, kind: str) -> LeavePreview:
        today = ps.business_today()
        after, loader = self._after(org_id, [m.id for m in memberships], today)
        snaps = {s.membership_id: s for s in leave_effects.snapshot(self.db, org_id, memberships, today, after=after, loader=loader)}
        items: List[LeaveMembership] = []
        for m in memberships:
            ledger, refundable = after[m.id]
            allowed = ["keep"] + (["writeoff"] if ledger.debt > 0 else []) + (["refund"] if refundable > 0 else [])
            recalc = leave_effects.recalc_of([snaps[m.id]]) if money else None
            items.append(LeaveMembership(
                membership_id=str(m.id), group_id=str(m.group_id), group_name=groups[m.group_id].name,
                money=self._money(ledger, refundable, loader, m, today, snaps[m.id]) if money else None,
                has_open_balance=ledger.debt > 0 or ledger.advance > 0, allowed=allowed if money else ["keep"],
                effects=leave_effects.build([snaps[m.id]], kind=kind, money=money),
                recalc=recalc, others=leave_effects.others_of([snaps[m.id]], money),
                **leave_effects.unpaid_words(snaps[m.id], money, kind), details=leave_effects.detail_lines(snaps[m.id], money, recalc)))
        return LeavePreview(as_of=today, memberships=items, lessonNotMarked=lesson_not_marked.probe(self.db, org_id, memberships))      # Д2: a lesson of a package that waits for its mark is said by the probe (the write refuses with the same words)

    def preview_group(self, org_id: str, group_id: UUID, student_id: UUID, *, money: bool) -> LeavePreview:
        student = self.db.query(Student).filter(Student.id == student_id, Student.org_id == org_id).first()
        group = self.db.query(Group).filter(Group.id == group_id, Group.org_id == org_id).first()
        if not student or not group:
            raise PaymentNotFound("Ученик или группа не найдены")
        m = self.db.query(StudentGroup).filter(StudentGroup.student_id == student.id, StudentGroup.group_id == group.id,
                                               StudentGroup.is_active.is_(True)).first()
        if m is None:
            raise PaymentConflict("Ученик не в этой группе")
        return self._preview(org_id, [m], {group.id: group}, money, "leave")

    def preview_student(self, org_id: str, student_id: UUID, *, money: bool) -> LeavePreview:
        student = self.db.query(Student).filter(Student.id == student_id, Student.org_id == org_id).first()
        if not student:
            raise PaymentNotFound("Ученик не найден")
        ms = (self.db.query(StudentGroup).filter(StudentGroup.student_id == student.id, StudentGroup.is_active.is_(True))
              .order_by(StudentGroup.joined_at, StudentGroup.id).all())
        groups = {g.id: g for g in self.db.query(Group).filter(Group.id.in_([m.group_id for m in ms])).all()} if ms else {}
        return self._preview(org_id, ms, groups, money, "archive")

    # ---- settling (inside the caller's transaction; the stays are already closed and flushed)

    def settle(
        self, org_id: str, memberships: Sequence[StudentGroup], items: Sequence[SettleItem], actor_id: str, actor_role: str, *, money: bool, at: Optional[datetime] = None,
    ) -> List[SettledOut]:
        """Carry out the choices.  Raises ``PaymentError`` (the caller rolls back): 403 without access to money, 422 for a bad choice,
        409 ``BALANCE_CHANGED`` when the numbers moved.  ``at``: the one moment of the whole action (leave / archive) - the rows of the settlement carry it too."""
        todo = [i for i in items if i.action != "keep"]
        seen_ids = {id(i) for i in todo}
        checked = [i for i in items if money and id(i) not in seen_ids and (i.expected_unpaid is not None or i.expected_advance is not None or i.expected_as_of is not None)]      # PAY-TAILS Б5.1: «keep» is checked too
        if not todo and not checked:
            return []
        if todo and not money:
            raise MoneyAccessDenied("Нет доступа к оплатам")
        by_id = {str(m.id): m for m in memberships}
        seen = set()
        for item in [*todo, *checked]:
            if item.membership_id not in by_id:
                raise PaymentInvalid("Это членство не закрывается этим действием")
            if item.membership_id in seen:
                raise PaymentInvalid("Одно членство указано дважды")
            seen.add(item.membership_id)
        today = bc.utc_to_business_date(at) if at is not None else ps.business_today()      # TIME-TESTS: the day of the action's own moment, not a new reading of the clock
        ids = [by_id[i.membership_id].id for i in [*todo, *checked]]
        after, loader = self._after_closed(org_id, ids, today)
        # 1. every choice is checked against the numbers of NOW; any difference answers with ALL the fresh numbers.  PAY-TAILS Б5.1: the day of the probe, the debt and the advance the person SAW are checked for
        # EVERY membership he sent (a choice «keep» included) BEFORE anything is written; without the right to money nothing is sent and nothing is checked (the old behaviour)
        stale = []
        for item in [*todo, *checked]:
            ledger, refundable = after[by_id[item.membership_id].id]
            if item.expected_as_of is not None and item.expected_as_of != today:
                stale.append(item)
            elif item.expected_unpaid is not None and item.expected_unpaid != ledger.debt:
                stale.append(item)
            elif item.expected_advance is not None and item.expected_advance != ledger.advance:
                stale.append(item)
            elif item.action == "refund" and item.expected_refundable is not None and item.expected_refundable != refundable:
                stale.append(item)
        if stale:
            raise BalanceChanged(BALANCE_CHANGED_TEXT, fresh=[
                FreshBalance(membership_id=i.membership_id, debt=after[by_id[i.membership_id].id][0].debt,
                             advance=after[by_id[i.membership_id].id][0].advance,
                             refundable=after[by_id[i.membership_id].id][1]).model_dump() for i in [*todo, *checked]])
        if not todo:
            return []
        # 2. validation of what the choice needs
        out: List[SettledOut] = []
        now = (at.astimezone(timezone.utc).replace(tzinfo=None) if at is not None and at.tzinfo is not None else at) or _utcnow()
        stamps = bc.action_moments(now)          # the journal lines of the settlement: now + 1 us, + 2 us ... in the order of writing (the leave line itself stays at ``now``, before them)
        for item in todo:
            membership = by_id[item.membership_id]
            ledger, refundable = after[membership.id]
            if item.action == "writeoff":
                reason = (item.reason or "").strip()
                if not 3 <= len(reason) <= 500:
                    raise ReasonRequired("Причина: от 3 до 500 символов")
                if ledger.debt < 1:
                    raise PaymentInvalid("Неоплаченной суммы нет — прощать нечего")
                row = StudentWriteoff(org_id=UUID(str(org_id)), membership_id=membership.id, student_id=membership.student_id,
                                      group_id=membership.group_id, amount=ledger.debt, reason=reason, effective_on=today,
                                      created_by=UUID(str(actor_id)), created_at=now)
                self.db.add(row)
                self.db.flush()
                self.pay._audit(org_id, membership, actor_id, actor_role, AUDIT_WRITEOFF, {
                    "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id),
                    "writeoff_id": str(row.id), "amount": int(row.amount), "reason": reason, "effective_on": today.isoformat(),
                    "debt_before": ledger.debt, "debt_after": 0, "at_leave": True,
                    "expected_unpaid": item.expected_unpaid}, at=stamps.next())        # the numbers the client saw (null: it sent none) and the ones used
                out.append(SettledOut(membership_id=item.membership_id, action="writeoff", amount=int(row.amount), writeoff_id=str(row.id)))
            else:
                if not item.method:
                    raise MethodRequired("Укажите способ возврата")
                if refundable < 1:
                    raise PaymentInvalid(tx.NOTHING_TO_REFUND)
                row = self.pay._add_refund(          # Money-1 R3 (К3 = Д5): ONE way to create a refund - the number «В-n», the receipt of a refund (LESSONS 104)
                    org_id, lambda number: StudentRefund(
                        org_id=UUID(str(org_id)), membership_id=membership.id, student_id=membership.student_id,
                        group_id=membership.group_id, amount=refundable, method=item.method,
                        reason=(item.reason or "").strip() or "уход из группы", note=None, effective_on=today,
                        created_by=UUID(str(actor_id)), created_at=now, receipt_no=number))
                self.pay._audit(org_id, membership, actor_id, actor_role, AUDIT_REFUND, {
                    "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id),
                    "refund_id": str(row.id), "amount": int(refundable), "method": item.method, "effective_on": today.isoformat(),
                    "advance_before": ledger.advance, "advance_after": max(0, ledger.advance - int(refundable)), "debt_before": ledger.debt, "debt_after": ledger.debt, "at_leave": True,
                    "expected_refundable": item.expected_refundable, "refundable_used": refundable}, at=stamps.next())
                out.append(SettledOut(membership_id=item.membership_id, action="refund", amount=int(refundable), refund_id=str(row.id)))
        self.pay._family_check(org_id, [m.id for m in memberships])
        return out

    def _after_closed(self, org_id: str, ids: Sequence[UUID], today: date):
        """The ledgers of memberships whose stay is ALREADY closed in the database (flushed): ``(ledger, refundable today)``."""
        loader = ls.LedgerLoader(self.db, str(org_id), today)
        loader.load_facts(list(ids))
        out = {}
        for mid in ids:
            inp = loader.build_input(mid)
            ledger = bl.run_ledger(inp)
            out[mid] = (ledger, min(ledger.refundable, bl.refundable_at(inp, today)))
        return out, loader

    # ---- the leaving itself

    @deadlock_guard          # m3: a PostgreSQL deadlock is a 409 «повторите», never a 500
    def leave(
        self, org_id: str, group_id: str, student_id: str, actor_id: str, actor_role: str, body: Optional[LeaveRequest] = None,
        *, money: bool,
    ) -> LeaveResult:
        """«Убрать из группы»: closing of the stay + settlement + hooks + audit, one transaction."""
        from .service import AuthService  # lazy: service is heavy

        svc = AuthService(self.db)
        try:
            student = (self.db.query(Student).filter(Student.id == student_id, Student.org_id == org_id).with_for_update(key_share=True).first())   # DM-006: rows with an FK to the student insert meanwhile (LESSONS 23)
            group = (self.db.query(Group).filter(Group.id == group_id, Group.org_id == org_id).with_for_update().first())
            if not student or not group:
                raise ValueError("Ученик или группа не найдены")
            sg = (self.db.query(StudentGroup).filter(StudentGroup.student_id == student.id, StudentGroup.group_id == group.id,
                                                     StudentGroup.is_active.is_(True)).with_for_update(key_share=True).first())
            if not sg:
                raise PaymentConflict("Ученик не в этой группе")
            self.pay._lock_family(org_id, student.id)
            moment = bc.utc_now()   # DM-005: the one clock; TIME-TESTS: this ONE moment stamps the closed stay, the settlement rows, the day of the snapshot, the day of the right to money and the journal line of the leave
            self.require_money_right_for_balance(org_id, [sg.id], money, bc.utc_to_business_date(moment))
            svc._lock_groups_for_membership_change(org_id, [group.id])
            svc._assert_no_open_attendance_for_groups(org_id, [group.id])
            lesson_not_marked.assert_marked(self.db, org_id, [sg])          # LEDGER-FREEZE Б3: a package is not closed while a lesson of the stay that began waits for its mark
            before_close = leave_effects.snapshot(self.db, org_id, [sg], bc.utc_to_business_date(moment), moment=moment)      # Money-2 T3: read before the stay is closed
            now = moment.replace(tzinfo=timezone.utc)
            close_stay(self.db, sg, now, actor_id, "leave")
            if str(student.group_id or "") == str(group.id):
                successor = (self.db.query(StudentGroup).join(Group, Group.id == StudentGroup.group_id)
                             .filter(StudentGroup.student_id == student.id, StudentGroup.is_active.is_(True), Group.org_id == org_id)
                             .order_by((Group.status != "active"), StudentGroup.joined_at, StudentGroup.id).first())
                student.group_id = successor.group_id if successor else None
            settled = self.settle(org_id, [sg], body.settle if body else [], actor_id, actor_role, money=money, at=moment)
            self.db.add(GroupAudit(
                org_id=UUID(str(org_id)), group_id=group.id, actor_id=UUID(str(actor_id)),
                actor_role=actor_role if actor_role in ("owner", "admin", "teacher") else "admin",
                action=AUDIT_LEFT, assigned_teacher_id=group.teacher_id,
                snapshot={"student_id": str(student.id), "membership_id": str(sg.id), "reason": (body.reason if body else None),
                          "settled": [s.model_dump() for s in settled]},
                created_at=moment))
            self.db.flush()
            issued_check.retire(self.db, org_id, [sg.id], actor_id=actor_id, what="ученик убран из группы", source={"kind": "leave", "groupId": str(group.id), "studentId": str(student.id)})          # Д-2а 2.4: the stay is closed - the records that stood on the money handed out do not act any more
            self.db.commit()
        except PaymentError:
            self.db.rollback()
            raise
        except ValueError:
            self.db.rollback()
            raise
        done = leave_effects.after_settle(before_close, settled)
        return LeaveResult(message="Ученик убран из группы", settled=settled, effects=leave_effects.build(done, kind="leave", money=money, done=True),
                           recalc=leave_effects.recalc_of(before_close, done=True) if money else None, others=leave_effects.others_of(before_close, money))


def apply_add_opening(db: Session, org_id: str, membership: StudentGroup, actor_id: str, opening, *, transfer: bool, source: str = "add", facts_memory: Optional[dict] = None) -> Optional[Dict[str, str]]:
    """The opening balance given with «Добавить в группу» (needs access to money - the router checks).  A transfer that closes other
    memberships carries money along: no opening balance then (422 ``OPENING_NOT_ALLOWED``)."""
    from .logica_service import OpeningService

    if transfer:
        raise OpeningNotAllowedAdd("Остаток нельзя внести: ученик переводится из другой группы, его деньги переходят вместе с ним")
    if opening.paid_until is None and opening.debt_amount is None and opening.debt_on is None:
        return None
    service = OpeningService(db)
    if facts_memory is not None:      # a bulk adding: the facts of the schedule of the group are read once for all the students (ALGO-103: every account reads the first lesson of the group)
        service.pay.share_group_facts(facts_memory)
    today = ps.business_today()
    cancelled: List[UUID] = []
    actor_role = service.pay.role_of(org_id, actor_id)          # Money-2 T19: the real role of the author in the line of the journal (never a hand-written one)
    row, _ = service.apply(org_id, membership, actor_id, actor_role, opening, source=source, today=today, reason=getattr(opening, "reason", None), require_reason_when_money=False, voided=cancelled)
    if cancelled:          # a return into a group that kept an opening balance replaces it: the cancelled row must be named in the journal (the first opening of a stay leaves none); the author is mandatory
        service._audit(org_id, membership, actor_id, actor_role, AUDIT_OPENING_SET if row else AUDIT_OPENING_VOID, {
            "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id), "opening_id": str(row.id) if row else None,
            "voided_opening_id": str(cancelled[0]), "via": source})
    return service.over_payments(org_id, membership.id, today) if opening.paid_until is not None else None       # Money-1 R3 Д4: «оплачено до» on top of payments is named

"""DAYOFF-2А: taking a deduction away never happens in silence.

A deduction («перерасчёт» for a lesson the centre cancelled) is not cash, a refund always comes out of the payments (``billing_ledger.NOT_CASH``): when the deduction is taken away (the kind of the
cancellation changes to «праздник», the lesson is given back) the family that has ALREADY been handed money against it is left with a DEBT.  This module says it before the action and keeps the books after it:

* ``centre_worlds`` - the full account of every membership of the group (and of the memberships its transfers went to), the same loader every screen reads: the world «before» and the world «after» the action
  (the action runs in a transaction that is rolled back, ``money_effects.writes_rolled_back``);
* ``issued_lines`` - a pure function of the two worlds: the outflows that stood above «можно вернуть» in the world WITHOUT the deduction (``billing_ledger.outflows_over_limit``) and the transfers that carried
  less (``transfer_shrinks``); the debt of a membership is the least of three numbers: what stood above, the deduction taken away, the growth of the debt «before -> after»;
* ``issued_block`` - the words of the server for the window (the sums only for a role that holds the money right: ``DebtGuard`` refuses the others without a number);
* ``DebtGuard`` - the one place of the confirmation: the request carries the list «membership -> debt» the screen saw, the server compares it with its own, at the WRITE, under the locks;
* ``journal_line`` - the line of the journal of money (``RECALC_REMOVED``), not shown in the journal of the settings (``money_journal_actions.TRACE_ACTIONS``); it names the outflow (a refund or a transfer) each debt
  stands on;
* ``confirmed_lines`` / ``standing`` - THE one rule «a confirmed debt acts»: the outflow is alive, it still stands above «можно вернуть» (a transfer: the account it went to still owes) and the deduction of the lesson has
  not come back.  The night (``money_reconcile``) and the statement (``payments_reports``) both ask it; a line without the id of the outflow (written before) does not act.

Nothing here changes the account itself: the deduction is derived, the debt is what the ledger shows after the kind has changed."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from src.models.auth import Group, GroupAttendance, MembershipTransfer, OrgMoneyAudit, StudentGroup

from . import billing_ledger as bl
from . import business_clock as bc
from .money_journal_actions import RECALC_REMOVED
from .ops_rules import conflict
from .payments_texts import NBSP, num, plural

ISSUED_TITLE = "Из этого перерасчёта уже выдано — возникнет долг"
DEBTS_REQUIRED_TEXT = "Из перерасчёта уже выдано, поэтому возникнет долг. Проверьте список и подтвердите его"
DEBTS_CHANGED_TEXT = "Список долгов изменился: проверьте новый список и подтвердите его"
NEEDS_MONEY_RIGHT_TEXT = "Вернуть этот урок может владелец или администратор с правом на деньги"
KIND_TEXT = {bl.REFUND: "возврат"}


class DebtConfirm(BaseModel):
    """One entry of the list the screen confirms: the membership the debt falls on and the sum it saw."""
    membershipId: str = Field(..., min_length=1, max_length=64)
    debt: int = Field(..., ge=1)


@dataclass(frozen=True)
class MoneyWorld:
    """One membership as the full ledger sees it at this moment (the way every screen shows it)."""
    membership_id: str
    student_id: str
    group_id: str
    inp: bl.LedgerInput
    debt: int
    recalculated: int
    transfers_to: Tuple[Tuple[str, str], ...] = ()          # (id of the transfer outflow, the membership it went to) of the LIVE transfers out of this membership


@dataclass(frozen=True)
class IssuedLine:
    """One handed-out outflow and the debt that falls on ``debt_membership`` because of it."""
    source_membership: str
    debt_membership: str
    student_id: str
    outflow: bl.Outflow
    debt: int


def centre_worlds(db: Session, org_id: Any, group_id: Any, *, transfers: bool = False) -> Dict[str, MoneyWorld]:
    """``{membership id: MoneyWorld}`` of every membership of the group (``transfers``: and of the memberships its LIVE transfers went to).  A failure is raised, never answered with an empty world:
    a world nobody could read must not look like «nothing was handed out»."""
    from .payments_service import PaymentService

    ids = [mid for (mid,) in db.query(StudentGroup.id).filter(StudentGroup.group_id == group_id).all()]
    known = set(ids)
    dest: Dict[Any, List[Tuple[str, str]]] = {}
    if transfers and ids:
        for t in db.query(MembershipTransfer).filter(MembershipTransfer.from_membership_id.in_(ids), MembershipTransfer.voided_at.is_(None)).all():
            dest.setdefault(t.from_membership_id, []).append((f"tr:{t.id}", str(t.to_membership_id)))
            if t.to_membership_id not in known:
                known.add(t.to_membership_id)
                ids.append(t.to_membership_id)
    out: Dict[str, MoneyWorld] = {}
    loader = PaymentService(db)._loader(str(org_id), recalc=True)
    for start in range(0, len(ids), 150):
        for entry in loader.run(ids[start:start + 150]):
            m = entry.membership
            out[str(m.id)] = MoneyWorld(str(m.id), str(m.student_id), str(m.group_id), entry.inp, int(entry.ledger.debt), int(entry.ledger.recalculated), tuple(dest.get(m.id, ())))
    return out


def changes(was: Mapping[str, MoneyWorld], now: Mapping[str, MoneyWorld], group_id: Any) -> Tuple[Dict[str, int], Dict[str, int]]:
    """``(added, removed)``: ``{student id: sum}`` of the deductions of the group that got BIGGER / SMALLER between the two worlds (a student of two memberships in the group is summed)."""
    added: Dict[str, int] = {}
    removed: Dict[str, int] = {}
    for mid, before in was.items():
        after = now.get(mid)
        if before.group_id != str(group_id):
            continue
        delta = (after.recalculated if after is not None else 0) - before.recalculated
        if delta:
            into = added if delta > 0 else removed
            into[before.student_id] = into.get(before.student_id, 0) + abs(delta)
    return added, removed


def lock_memberships(db: Session, group_id: Any) -> None:
    """DAYOFF-2А Р2-1: the write that may leave a family with a debt takes the memberships of the whole group (a row lock FOR UPDATE, ascending id - the order of ``pricing._lock_memberships``) AFTER the group and
    the row of the lesson.  A refund takes the family only with ``FOR KEY SHARE``, which does not meet ``FOR KEY SHARE``: the lock here is the stronger one, so the two never run at the same moment - a refund
    entered meanwhile is seen by the world measured under the lock, a refund that comes later waits for the commit and is judged by the new account."""
    db.query(StudentGroup.id).filter(StudentGroup.group_id == group_id).order_by(StudentGroup.id).with_for_update().all()


@contextmanager
def deadlock_as_409(db: Session):
    """A deadlock PostgreSQL finds between this write and a leaving (family -> group) or a refund is a 409 «повторите», never a 500 (``payments_service.deadlock_guard`` for a function that has no ``self.db``)."""
    try:
        yield
    except OperationalError as exc:
        from .payments_service import CONCURRENT_EDIT_MESSAGE, ConcurrentEdit, is_deadlock

        if not is_deadlock(exc):
            raise
        db.rollback()
        raise ConcurrentEdit(CONCURRENT_EDIT_MESSAGE) from exc


def _allot(lines: Sequence[bl.OverLimit], cap: int) -> List[Tuple[bl.OverLimit, int]]:
    """The debt goes to the outflows in the order they were made, no outflow takes more than it stood above, the whole never goes above ``cap``."""
    left, out = cap, []
    for line in lines:
        part = min(line.over, left)
        if part > 0:
            out.append((line, part))
            left -= part
    return out


def issued_lines(was: Mapping[str, MoneyWorld], now: Mapping[str, MoneyWorld], group_id: Any) -> List[IssuedLine]:
    """The money handed out against the deductions that ``now`` no longer has (``group_id`` is the group whose deductions went).  Per membership of the group: ``removed`` = the deduction taken away;
    ``growth`` = how much its debt grew; the refunds that stood above «можно вернуть» in the world ``now`` get the debt first, then the transfers (their debt falls on the account the money went to, whose own
    growth is the cap); the debt of a membership never goes above ``removed`` and never above ``growth``."""
    out: List[IssuedLine] = []
    for mid, before in was.items():
        after = now.get(mid)
        if before.group_id != str(group_id) or after is None:
            continue
        removed = before.recalculated - after.recalculated
        if removed <= 0:
            continue
        own = _allot(bl.outflows_over_limit(after.inp), min(removed, max(0, after.debt - before.debt)))
        out.extend(IssuedLine(mid, mid, before.student_id, line.outflow, part) for line, part in own)
        left = removed - sum(part for _line, part in own)
        by_transfer = dict(before.transfers_to)
        for shrink in bl.transfer_shrinks(before.inp, after.inp):
            dest = by_transfer.get(shrink.outflow.id)
            d_before, d_after = was.get(dest), now.get(dest)
            if d_before is None or d_after is None:
                continue
            for line, part in _allot([shrink], min(left, max(0, d_after.debt - d_before.debt))):
                out.append(IssuedLine(mid, dest, before.student_id, line.outflow, part))
                left -= part
    return out


def debts_of(lines: Iterable[IssuedLine]) -> Dict[str, int]:
    """``{membership: debt}`` - the list the confirmation compares (one entry per membership the debt falls on)."""
    out: Dict[str, int] = {}
    for line in lines:
        out[line.debt_membership] = out.get(line.debt_membership, 0) + line.debt
    return out


def issued_block(db: Session, lines: Sequence[IssuedLine]) -> Optional[Dict[str, Any]]:
    """The block «Из этого перерасчёта уже выдано — возникнет долг» in the words of the server; ``None`` when nothing was handed out.  Rows: student · kind (возврат / перевод в «…») · day · sum · debt;
    ``debts`` is the list the screen sends back to confirm.  Only for a role that holds the money right (the caller)."""
    if not lines:
        return None
    from .money_effects import with_names

    memberships = {UUID(m) for line in lines for m in (line.source_membership, line.debt_membership)}
    names = {sg_id: name for sg_id, name in db.query(StudentGroup.id, Group.name).join(Group, Group.id == StudentGroup.group_id).filter(StudentGroup.id.in_(memberships)).all()}
    rows = []
    for line in lines:
        to_name = names.get(UUID(line.debt_membership))
        rows.append({"membershipId": line.debt_membership, "sourceMembershipId": line.source_membership, "outflowId": line.outflow.id, "studentId": line.student_id,
                     "kind": "refund" if line.outflow.kind == bl.REFUND else "transfer", "kindText": KIND_TEXT.get(line.outflow.kind) or f"перевод в «{to_name}»", "date": line.outflow.on.isoformat(),
                     "amount": line.outflow.amount, "debt": line.debt, "groupName": names.get(UUID(line.source_membership)), "debtGroupName": to_name})
    debts = debts_of(lines)
    total = sum(debts.values())
    students = len({line.student_id for line in lines})
    return {"title": ISSUED_TITLE, "lines": sorted(with_names(db, rows), key=lambda r: (r["name"] or "", r["studentId"], r["date"], r["outflowId"])), "debts": [{"membershipId": m, "debt": d} for m, d in sorted(debts.items())], "total": total, "students": students,
            "text": f"{ISSUED_TITLE}: всего {num(total)}{NBSP}сум ({students} {plural(students, 'ученик', 'ученика', 'учеников')})"}


def confirm_debts(block: Optional[Dict[str, Any]], confirmed: Optional[Sequence[DebtConfirm]], *, money_right: bool) -> None:
    """The confirmation of a debt, ONE rule for the two actions (the change of the kind, the return of a lesson).  The caller measures the world without the deduction UNDER THE LOCKS of the write and gives the
    block: returns when there is no debt or the request confirmed exactly the list of debts the server has now; otherwise 409 with the FRESH block (nothing is written).  A role without the money right
    gets a refusal without a number (LESSONS 204) - it is not asked to confirm what it may not see."""
    if block is None:
        return
    if not money_right:
        raise conflict("RECALC_ISSUED_NEEDS_MONEY_RIGHT", NEEDS_MONEY_RIGHT_TEXT)
    if not confirmed:
        raise conflict("RECALC_DEBTS_REQUIRED", DEBTS_REQUIRED_TEXT, issued=block)
    if {d.membershipId: d.debt for d in confirmed} != {d["membershipId"]: d["debt"] for d in block["debts"]}:
        raise conflict("RECALC_DEBTS_CHANGED", DEBTS_CHANGED_TEXT, issued=block)


def journal_line(db: Session, org_id: Any, actor_id: Any, block: Dict[str, Any], *, what: str, group_id: Any, lesson_id: str, lesson_date: date) -> None:
    """The line «перерасчёт снят с долгом» of the journal of money: who, which lesson, which students, what sums (the very list the owner confirmed).  The caller commits."""
    db.add(OrgMoneyAudit(org_id=UUID(str(org_id)), actor_id=UUID(str(actor_id)) if actor_id else None, action=RECALC_REMOVED, occurred_at=bc.utc_now(), details={
        "text": f"Перерасчёт снят с долгом: {what}, всего {num(block['total'])}{NBSP}сум", "what": what, "groupId": str(group_id), "lessonId": lesson_id, "lessonDate": lesson_date.isoformat(),
        "total": block["total"], "debts": [{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]],
        "students": [{"studentId": r["studentId"], "membershipId": r["membershipId"], "sourceMembershipId": r["sourceMembershipId"], "outflowId": r["outflowId"], "kind": r["kind"], "date": r["date"],
                      "amount": r["amount"], "debt": r["debt"]} for r in block["lines"]]}))


@dataclass(frozen=True)
class ConfirmedLine:
    """One debt the owner confirmed, as the journal of money keeps it: the membership it fell on, the outflow it stands on, the lesson whose deduction went."""
    entry_id: str
    occurred_at: Any
    what: str
    group_id: str
    lesson_id: str
    lesson_date: str
    debt_membership: str
    source_membership: str
    outflow_id: str
    debt: int


def confirmed_lines(db: Session, org_id: Any, *, membership_id: Any = None) -> Dict[str, List[ConfirmedLine]]:
    """``{debt membership: [ConfirmedLine, oldest first]}`` of the lines ``RECALC_REMOVED`` of the journal of money (of one membership when ``membership_id`` is given).  A line without the id of the outflow (written
    before this rule; none on stage or prod) is not read: it does not act."""
    query = db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == org_id, OrgMoneyAudit.action == RECALC_REMOVED)
    if membership_id is not None:
        query = query.filter(OrgMoneyAudit.details["debts"].contains([{"membershipId": str(membership_id)}]))
    out: Dict[str, List[ConfirmedLine]] = {}
    for row in query.order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id).all():
        d = row.details or {}
        for st in d.get("students", []):
            if not st.get("outflowId") or (membership_id is not None and st["membershipId"] != str(membership_id)):
                continue
            out.setdefault(st["membershipId"], []).append(ConfirmedLine(str(row.id), row.occurred_at, d.get("what") or "", d.get("groupId") or "", d.get("lessonId") or "", d.get("lessonDate") or "",
                                                                       st["membershipId"], st.get("sourceMembershipId") or st["membershipId"], st["outflowId"], int(st["debt"])))
    return out


def _deduction_is_back(db: Session, line: ConfirmedLine) -> bool:
    """The lesson is cancelled «по вине центра» again (its deduction is back, the debt that was confirmed is not the debt of this state): the confirmation was about the state without it."""
    return db.query(GroupAttendance.id).filter(GroupAttendance.group_id == line.group_id, GroupAttendance.lesson_id == line.lesson_id, GroupAttendance.lesson_date == line.lesson_date,
                                               GroupAttendance.status == "cancelled", GroupAttendance.cancellation_kind == "centre").first() is not None


def standing(db: Session, lines: Sequence[ConfirmedLine], inp: bl.LedgerInput, debt: int) -> List[Tuple[ConfirmedLine, int]]:
    """THE rule «a confirmed debt acts» (the night and the statement both ask it): per line of ONE membership (oldest first) the part of its debt that still stands - 0 when the outflow is gone (a refund
    cancelled, a transfer cancelled), when it no longer stands above «можно вернуть» (the kind came back, a payment came), when the deduction of the lesson is back; a transfer stands while the account it went to
    owes.  An outflow is never covered above what stands above it, the whole is never above the debt of the account (``debt``)."""
    over = {x.outflow.id: x.over for x in bl.outflows_over_limit(inp)} if any(not ln.outflow_id.startswith("tr:") for ln in lines) else {}
    left, out = max(0, debt), []
    for line in lines:
        part = 0
        if left > 0 and not _deduction_is_back(db, line):
            if line.outflow_id.startswith("tr:"):
                alive = db.query(MembershipTransfer.id).filter(MembershipTransfer.id == UUID(line.outflow_id[3:]), MembershipTransfer.voided_at.is_(None)).first() is not None
                room = left if alive else 0
            else:
                room = over.get(line.outflow_id, 0)
            part = max(0, min(line.debt, room, left))
            if not line.outflow_id.startswith("tr:"):
                over[line.outflow_id] = over.get(line.outflow_id, 0) - part
            left -= part
        out.append((line, part))
    return out

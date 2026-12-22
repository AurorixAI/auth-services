"""DAYOFF-2А: taking a deduction away never happens in silence.

A deduction («перерасчёт» for a lesson the centre cancelled) is not cash, a refund always comes out of the payments (``billing_ledger.NOT_CASH``): when the deduction is taken away (the kind of the
cancellation changes to «праздник», the lesson is given back) the family that has ALREADY been handed money against it is left with a DEBT.  This module says it before the action and keeps the books after it:

* ``centre_worlds`` - the full account of every membership of the group (and of the memberships its transfers went to), the same loader every screen reads: the world «before» and the world «after» the action
  (the action runs in a transaction that is rolled back, ``money_effects.writes_rolled_back``);
* the lines of a debt over money handed out (one function for every road: ``issued_check.grown_lines``) are made of two worlds of this module; the money-journal lines are written by ``issued_check`` too;
* ``issued_block`` - the words of the server for the window (the sums only for a role that holds the money right: ``DebtGuard`` refuses the others without a number);
* ``DebtGuard`` - the one place of the confirmation: the request carries the list «membership -> debt» the screen saw, the server compares it with its own, at the WRITE, under the locks;
* ``confirmed_lines`` / ``standing`` - THE one rule «a confirmed debt acts»: the outflow is alive, it still stands above «можно вернуть» (a transfer: the account it went to still owes) and the deduction of the lesson has
  not come back.  The night (``money_reconcile``) and the statement (``payments_reports``) both ask it; a line without the id of the outflow (written before) does not act.

Nothing here changes the account itself: the deduction is derived, the debt is what the ledger shows after the kind has changed."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import and_, false, or_
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from src.core import uz_pairs
from src.models.auth import Group, MembershipTransfer, OrgMoneyAudit, StudentGroup

from . import billing_ledger as bl
from . import business_clock as bc
from .money_journal_actions import DEBT_AFTER_MARK, DEBT_AFTER_SCHEDULE, DEBT_CONFIRMED, DEBT_CONFIRMED_UNDONE, DEBT_LINES, RECALC_REMOVED
from .ops_rules import conflict
from .payments_texts import NBSP, num

DEBT_TITLE = "Появится долг"       # Д3: the title of the block of the money handed out in EVERY window (the sum and the number of students follow it): «Появится долг 200 000 сум» / «Появится долг 500 000 сум у 3 учеников»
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
    owed: int = 0          # MONEY-ISSUED Д-2а: «ожидаемый долг» of the account of waiting (``Ledger.owed``) - the measure of the growth every watcher reads
    held_from: Optional[date] = field(default=None, compare=False)          # the first day (before the pause) of the earliest period a pause holds back
    ledger: Optional[bl.Ledger] = field(default=None, compare=False, repr=False)          # the account itself (``standing`` needs ``owed`` / ``held_from`` of it)
    held_on: Optional[date] = field(default=None, compare=False)          # Д-2б 2.10: the first day the earliest held period COUNTS (the day a pause ends): when the part of the debt that is not a debt yet becomes one


@dataclass(frozen=True)
class IssuedLine:
    """One handed-out outflow and the debt that falls on ``debt_membership`` because of it."""
    source_membership: str
    debt_membership: str
    student_id: str
    outflow: bl.Outflow
    debt: int
    now: int = 0          # Д-2б 2.10: the part of ``debt`` that is a debt TODAY (the growth of the debt of today is ONE room per participation, shared out among its lines in order)
    later_from: Optional[date] = None          # the day the rest (``debt - now``) becomes a debt (None: nothing is left, or the account names no day)


def centre_worlds(db: Session, org_id: Any, group_id: Any, *, transfers: bool = False) -> Dict[str, MoneyWorld]:
    """``{membership id: MoneyWorld}`` of every membership of the group (``transfers``: and of the memberships its LIVE transfers went to).  A failure is raised, never answered with an empty world:
    a world nobody could read must not look like «nothing was handed out»."""
    return worlds_of(db, org_id, [mid for (mid,) in db.query(StudentGroup.id).filter(StudentGroup.group_id == group_id).all()], transfers=transfers)


def worlds_of(db: Session, org_id: Any, membership_ids: Sequence[Any], *, transfers: bool = False) -> Dict[str, MoneyWorld]:
    """LEDGER-FREEZE Б1: the same worlds for ANY set of memberships (the memberships of one student, of one group, of the groups a day off touches); ``transfers`` adds the memberships the LIVE transfers out of them went to."""
    from .payments_service import PaymentService

    ids = list(dict.fromkeys(membership_ids))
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
            out[str(m.id)] = MoneyWorld(str(m.id), str(m.student_id), str(m.group_id), entry.inp, int(entry.ledger.debt), int(entry.ledger.recalculated), tuple(dest.get(m.id, ())),
                                      int(entry.ledger.owed), entry.ledger.held_from, entry.ledger, entry.ledger.held_on)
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
    """DAYOFF-2А Р2-1 / LEDGER-FREEZE Б1: the write that may leave a family with a debt takes the memberships of the whole group (a row lock FOR NO KEY UPDATE, ascending id - the order and the strength of
    ``pricing._lock_memberships``: a foreign-key insert, a payment, does not wait for it) AFTER the group and the row of the lesson.  A refund, a forgiveness and their cancellations take THE SAME lock first
    (``PaymentService._lock_family_after_group``), so the two never run at the same moment: a refund entered meanwhile is seen by the world measured under the lock, a refund that comes later waits for the commit and
    is judged by the new account."""
    db.query(StudentGroup.id).filter(StudentGroup.group_id == group_id).order_by(StudentGroup.id).with_for_update(key_share=True).all()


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


def debts_of(lines: Iterable[IssuedLine]) -> Dict[str, int]:
    """``{membership: debt}`` - the list the confirmation compares (one entry per membership the debt falls on)."""
    out: Dict[str, int] = {}
    for line in lines:
        out[line.debt_membership] = out.get(line.debt_membership, 0) + line.debt
    return out


def reason_text(kind: str, day: Any, to_name: Optional[str]) -> str:
    """Д3: why the debt appears, one row: «Возврат 21.11 больше, чем положено после изменения» / «Перевод 21.11 в «6Б» больше, чем положено после изменения» (the group the debt falls on; the DAY the money was handed out, may be a past one)."""
    ddmm = f"{day.day:02d}.{day.month:02d}"
    return (f"Возврат {ddmm}" if kind == "refund" else f"Перевод {ddmm} в «{to_name}»") + " больше, чем положено после изменения"


def issued_title(total: int, students: int) -> str:
    """Д3: THE title (and the ``text``) of the block of the money handed out: the sum first, the students only when there are several."""
    title = f"{DEBT_TITLE} {num(total)}{NBSP}сум"
    return title + (f" у {students}{NBSP}{'ученика' if students % 10 == 1 and students % 100 != 11 else 'учеников'}" if students > 1 else "")


def _ddmm(day: date) -> str:
    return f"{day.day:02d}.{day.month:02d}"


def _sum_words(value: int) -> str:
    return "0" if not value else f"{num(value)}{NBSP}сум"


def split_words(now: int, later: int, day: Optional[date]) -> str:
    """Д-2б 2.10: «Сейчас — 0, с 21.11, когда кончится пауза, — 144 000 сум» (the rest of the debt is held by a pause that is not over: it becomes a debt the day the held period counts); no day known - «позже»."""
    when = f"с {_ddmm(day)}, когда кончится пауза" if day is not None else "позже"
    return f"Сейчас — {_sum_words(now)}, {when}, — {num(later)}{NBSP}сум"


def outflow_clause(lines: Sequence[IssuedLine]) -> str:
    """Д-2б 2.10: why the debt appears, in the words of the money that was handed out: «деньги уже возвращены (возврат 12.11)» / «(возвраты 12.11, 14.11)» / «(перевод 12.11)»."""
    return _outflow_words(*_outflow_days(lines))


def _outflow_days(lines: Sequence[IssuedLine]) -> Tuple[List[date], List[date]]:
    """The days of the refunds and of the transfers of the lines (the Uzbek twin takes the days, not the lines)."""
    return (sorted({line.outflow.on for line in lines if line.outflow.kind == bl.REFUND}),
            sorted({line.outflow.on for line in lines if line.outflow.kind != bl.REFUND}))


def _outflow_words(refunds: Sequence[date], moves: Sequence[date]) -> str:
    parts: List[str] = []
    for word, days in (("возврат", refunds), ("перевод", moves)):
        if days:
            parts.append(f"{word if len(days) == 1 else word + 'ы'} {', '.join(_ddmm(d) for d in days)}")
    verb = "возвращены" if refunds and not moves else "переведены" if moves and not refunds else "возвращены или переведены"
    return f"деньги уже {verb} ({', '.join(parts)})"


def _issued_cause(total_now: int, total_later: int, common: Optional[date], refunds: Sequence[date], moves: Sequence[date]) -> str:
    """The second part of the title: why the debt appears and, when one day is common, the sentence of the pause (a function of its own for the Uzbek twin; the screen shows it under the head)."""
    return _outflow_words(refunds, moves) + (f". {split_words(total_now, total_later, common)}" if common is not None else "")


def _issued_full_title(total: int, students: int, total_now: int, total_later: int, common: Optional[date], refunds: Sequence[date], moves: Sequence[date]) -> str:
    """The whole title of the block of the money handed out: the head (the sum) and, when a part of the debt is held, the cause (a function of its own for the Uzbek twin).  ONE place that joins them."""
    title = issued_title(total, students)
    if total_later:
        title += f": {_issued_cause(total_now, total_later, common, refunds, moves)}"
    return title


def issued_block(db: Session, lines: Sequence[IssuedLine]) -> Optional[Dict[str, Any]]:
    """The block «Появится долг …» (the money is handed out already) in the words of the server; ``None`` when nothing was handed out.  Rows: student · kind (возврат / перевод в «…») · day · sum · debt;
    ``debts`` is the list the screen sends back to confirm.  Only for a role that holds the money right (the caller).  Д-2б 2.10: every row says how much of its debt is a debt TODAY (``now``), how much comes
    later (``later``) and the day it does (``laterFrom``, ISO); the block carries the sums and, when ONE day is common to all the rows that have a later part, ``laterFrom``; the title then says the whole
    sentence («… Сейчас — 0, с 21.11, когда кончится пауза, — 144 000 сум»); with several days the sentence is in the row of the student (``periodText``)."""
    if not lines:
        return None
    from .money_effects import with_names

    memberships = {UUID(m) for line in lines for m in (line.source_membership, line.debt_membership)}
    names = {sg_id: name for sg_id, name in db.query(StudentGroup.id, Group.name).join(Group, Group.id == StudentGroup.group_id).filter(StudentGroup.id.in_(memberships)).all()}
    total_now = sum(line.now for line in lines)
    total_later = sum(line.debt - line.now for line in lines)
    days = {line.later_from for line in lines if line.debt > line.now}
    common = next(iter(days)) if len(days) == 1 else None          # one day for all (None: no later part, or several days, or a day nobody knows)
    rows = []
    for line in lines:
        to_name = names.get(UUID(line.debt_membership))
        later = line.debt - line.now
        rows.append({"membershipId": line.debt_membership, "sourceMembershipId": line.source_membership, "outflowId": line.outflow.id, "studentId": line.student_id,
                     "kind": "refund" if line.outflow.kind == bl.REFUND else "transfer", "kindText": KIND_TEXT.get(line.outflow.kind) or f"перевод в «{to_name}»", "date": line.outflow.on.isoformat(),
                     "amount": line.outflow.amount, "debt": line.debt, "now": line.now, "later": later, "laterFrom": line.later_from.isoformat() if later and line.later_from else None,
                     "periodText": split_words(line.now, later, line.later_from) if later and (common is None) else None,          # the sentence of the row only when the days differ (one day: it is in the title)
                     "groupName": names.get(UUID(line.source_membership)), "debtGroupName": to_name,
                     "reasonText": reason_text("refund" if line.outflow.kind == bl.REFUND else "transfer", line.outflow.on, to_name)})
    debts = debts_of(lines)
    total = sum(debts.values())
    students = len({line.student_id for line in lines})
    outflow_days = _outflow_days(lines)
    title = _issued_full_title(total, students, total_now, total_later, common, *outflow_days)
    return {"title": title, "titleHead": issued_title(total, students), "titleCause": _issued_cause(total_now, total_later, common, *outflow_days) if total_later else None, "lines": sorted(with_names(db, rows), key=lambda r: (r["name"] or "", r["studentId"], r["date"], r["outflowId"])), "debts": [{"membershipId": m, "debt": d} for m, d in sorted(debts.items())], "total": total, "students": students,
            "now": total_now, "later": total_later, "laterFrom": common.isoformat() if common is not None else None, "text": title}


@dataclass(frozen=True)
class DebtWords:
    """The codes and the sentences of the three refusals of a confirmation (the lesson return / the change of the kind have their own words, the corrections of the past (LEDGER-FREEZE Б1) have theirs)."""
    needs_right: Tuple[str, str]
    required: Tuple[str, str]
    changed: Tuple[str, str]


LESSON_WORDS = DebtWords(("RECALC_ISSUED_NEEDS_MONEY_RIGHT", NEEDS_MONEY_RIGHT_TEXT), ("RECALC_DEBTS_REQUIRED", DEBTS_REQUIRED_TEXT), ("RECALC_DEBTS_CHANGED", DEBTS_CHANGED_TEXT))


def confirm_debts(block: Optional[Dict[str, Any]], confirmed: Optional[Sequence[DebtConfirm]], *, money_right: bool, words: DebtWords = LESSON_WORDS) -> None:
    """The confirmation of a debt, ONE rule for every action that may leave a family with a debt.  The caller measures the world after the action UNDER THE LOCKS of the write and gives the
    block: returns when there is no debt or the request confirmed exactly the list of debts the server has now; otherwise 409 with the FRESH block (nothing is written).  A role without the money right
    gets a refusal without a number (LESSONS 204) - it is not asked to confirm what it may not see."""
    if block is None:
        return
    if not money_right:
        raise conflict(*words.needs_right)
    if not confirmed:
        raise conflict(*words.required, issued=block)
    if {d.membershipId: d.debt for d in confirmed} != {d["membershipId"]: d["debt"] for d in block["debts"]}:
        raise conflict(*words.changed, issued=block)


@dataclass(frozen=True)
class ConfirmedLine:
    """One PART of a debt the owner confirmed, as the journal of money keeps it: the membership it fell on, the outflow it stands on, the lesson whose deduction went.  The KEY of a part (MONEY-ISSUED Д-1.6, П10) is
    ``(the record, the return, returnOf)``: one record may hold several parts of one outflow (a part that came back after a forgiveness was cancelled keeps the day of its first confirmation)."""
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
    lead: str = "Перерасчёт снят"          # how the statement names the line: the deduction taken away / a correction of the past / a mark of attendance
    since: str = ""          # ALGO-72 Б3-2: the day (ISO) the debt was FIRST confirmed, when this line confirms it AGAIN (the cancellation of a forgiveness): the term of the debt runs from it, not from the day of this line
    return_of: str = ""      # MONEY-ISSUED Д-1.6: the record whose taken-back part this part is (``""`` = a new confirmation)
    lesson_group_id: str = ""      # MONEY-ISSUED Д-2а 2.1: the group of the LESSON the action was about (``group_id`` is always the group of the DEBT); the statement names it, an old line without it falls back to ``group_id``

    @property
    def where(self) -> str:
        """The group the statement names for this line: the group of the lesson, else the group of the debt (an old line)."""
        return self.lesson_group_id or self.group_id

    @property
    def key(self) -> str:
        """The key of the part: record | return | returnOf (the ``снято`` line of the journal names it)."""
        return f"{self.entry_id}|{self.outflow_id}|{self.return_of}"

    @property
    def day(self) -> date:
        """The business day the term of this part runs from."""
        return date.fromisoformat(self.since) if self.since else bc.utc_to_business_date(self.occurred_at)


LEADS = {RECALC_REMOVED: "Перерасчёт снят", DEBT_CONFIRMED: "Долг после исправления", DEBT_AFTER_MARK: "Долг после отметки", DEBT_AFTER_SCHEDULE: "Долг после правки расписания"}


def confirmed_lines(db: Session, org_id: Any, *, membership_id: Any = None, memberships: Optional[Sequence[Any]] = None) -> Dict[str, List[ConfirmedLine]]:
    """``{debt membership: [ConfirmedLine, oldest first]}`` of the lines of the journal of money that say «this debt was confirmed / recorded» (``DEBT_LINES``: a deduction taken away, a correction of the past confirmed,
    a mark that left a debt) - of one membership when ``membership_id`` is given - MINUS what the opposite lines took back (``DEBT_CONFIRMED_UNDONE``: the correction was cancelled).  The opposite line names the PART it took
    back (``part`` = the ``returnOf`` of the part); an old line without it is shared out among the parts of its record and outflow by seniority (the part that was first confirmed first).  A line without the id of the
    outflow (written before this rule; none on stage or prod) is not read: it does not act."""
    lines = OrgMoneyAudit.action.in_(DEBT_LINES)
    undone = OrgMoneyAudit.action == DEBT_CONFIRMED_UNDONE
    if memberships is not None:          # Д-2а 2.4: the lines of SEVERAL memberships (the retirement of a student): one read of the journal
        wanted = {str(m) for m in memberships}
        if len(wanted) <= 40:          # a centre-wide action (a day off) reads the lines of the whole centre ONCE and filters here: not forty jsonb conditions per participation
            lines = and_(lines, or_(*[OrgMoneyAudit.details["debts"].contains([{"membershipId": m}]) for m in sorted(wanted)])) if wanted else and_(lines, false())
            undone = and_(undone, OrgMoneyAudit.details["membershipId"].astext.in_(sorted(wanted)))
    elif membership_id is not None:
        lines = and_(lines, OrgMoneyAudit.details["debts"].contains([{"membershipId": str(membership_id)}]))
        undone = and_(undone, OrgMoneyAudit.details["membershipId"].astext == str(membership_id))
    found = db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == org_id, or_(lines, undone)).order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id).all()          # ONE read: the lines and the lines that took them back
    exact: Dict[Tuple[str, str, str, str], int] = {}          # (record, membership, outflow, part) -> the sum taken back from exactly that part
    loose: Dict[Tuple[str, str, str], int] = {}               # (record, membership, outflow) -> the sum of an old line that does not name the part
    for row in found:
        if row.action != DEBT_CONFIRMED_UNDONE:
            continue
        d = row.details or {}
        base = (str(d.get("of")), str(d.get("membershipId")), str(d.get("outflowId")))
        if d.get("part") is None:
            loose[base] = loose.get(base, 0) + int(d.get("debt") or 0)
        else:
            exact[(*base, str(d["part"]))] = exact.get((*base, str(d["part"])), 0) + int(d.get("debt") or 0)
    parts: List[ConfirmedLine] = []
    for row in (r for r in found if r.action != DEBT_CONFIRMED_UNDONE):
        d = row.details or {}
        if membership_id is not None:
            uz_pairs.remember(d)          # UZ-С3 А2: the pair of ``what`` only on the road of the statement of ONE membership, never in the calculation of a centre or the reconciliation
        for st in d.get("students", []):
            if not st.get("outflowId") or (membership_id is not None and st["membershipId"] != str(membership_id)) or (memberships is not None and st["membershipId"] not in wanted):
                continue
            parts.append(ConfirmedLine(str(row.id), row.occurred_at, d.get("what") or "", d.get("groupId") or "", d.get("lessonId") or "", d.get("lessonDate") or "",
                                       st["membershipId"], st.get("sourceMembershipId") or st["membershipId"], st["outflowId"], int(st["debt"]), LEADS.get(row.action, "Перерасчёт снят"), str(st.get("since") or ""),
                                       str(st.get("returnOf") or ""), str(d.get("lessonGroupId") or "")))
    left: Dict[str, int] = {}
    for part in parts:
        mine = exact.get((part.entry_id, part.debt_membership, part.outflow_id, part.return_of), 0)
        back = min(part.debt, mine)
        exact[(part.entry_id, part.debt_membership, part.outflow_id, part.return_of)] = mine - back
        left[part.key] = part.debt - back
    for part in sorted(parts, key=lambda x: (x.day, x.entry_id)):          # an old line without a part: the part first confirmed is taken back first
        base = (part.entry_id, part.debt_membership, part.outflow_id)
        back = min(left[part.key], loose.get(base, 0))
        loose[base] = loose.get(base, 0) - back
        left[part.key] -= back
    out: Dict[str, List[ConfirmedLine]] = {}
    for part in parts:
        if left[part.key] > 0:
            out.setdefault(part.debt_membership, []).append(replace(part, debt=left[part.key]))
    return out


def standing_days(db: Session, lines: Sequence[ConfirmedLine], inp: bl.LedgerInput, ledger: bl.Ledger) -> List[Tuple[date, int]]:
    """LEDGER-FREEZE Б2 / Д-1.5: ``[(the day a confirmation counts from, the sum of it that STANDS)]`` - what the term of a debt (``pay_due.classify``) counts from.  One line of the journal is one entry (the standing sums of its
    parts added; a part confirmed AGAIN keeps the day of its first confirmation), the parts that do not stand are not there."""
    per_entry: Dict[Tuple[str, str], Tuple[date, int]] = {}
    for line, part in standing(db, lines, inp, int(ledger.debt), ledger):
        if part > 0:
            key = (line.entry_id, line.since)
            day, total = per_entry.get(key, (line.day, 0))
            per_entry[key] = (day, total + part)
    return list(per_entry.values())


@dataclass(frozen=True)
class StandingItem:
    """One part of a record for the pure rule of ``standing_parts``: its key, the day its term runs from, its sum, the outflow it stands on (a transfer: ``tr:...`` and whether it is alive)."""
    key: str
    day: date
    debt: int
    outflow_id: str
    transfer: bool
    alive: bool = True


def standing_parts(items: Sequence[StandingItem], over: Mapping[str, int], *, owed: int, debt: int, held_from: Optional[date] = None) -> List[Tuple[StandingItem, int]]:
    """MONEY-ISSUED Д-1.4 (П5), the pure rule «a confirmed debt acts»: per part (oldest first) the least of its sum, the excess of the return it stands on (shared out among the parts of that return in order) and ``owed`` of
    the account; a transfer: the least of its sum and ``owed`` of the account it went to (0 when the transfer is cancelled).  The part of ``owed`` that has NOT become a debt yet (``owed - debt``, the periods a pause holds) is
    taken off ONCE for the whole participation, from the NEWEST part, and only from the parts whose day is not before ``held_from`` (a record older than the held period is about an older debt: it stays whole).  The whole
    never goes above ``debt``."""
    over = dict(over)
    caps: List[int] = []
    for item in items:
        room = (owed if item.alive else 0) if item.transfer else over.get(item.outflow_id, 0)
        part = max(0, min(item.debt, room, owed))
        if not item.transfer:
            over[item.outflow_id] = over.get(item.outflow_id, 0) - part
        caps.append(part)
    future = max(0, owed - debt) if held_from is not None else 0
    for i in range(len(items) - 1, -1, -1):
        if future <= 0:
            break
        if held_from is not None and items[i].day >= held_from:
            take = min(caps[i], future)
            caps[i] -= take
            future -= take
    left, out = max(0, debt), []
    for item, cap in zip(items, caps):
        part = min(cap, left)
        left -= part
        out.append((item, part))
    return out


def standing(db: Session, lines: Sequence[ConfirmedLine], inp: bl.LedgerInput, debt: int, ledger: bl.Ledger, *, acting: bool = False) -> List[Tuple[ConfirmedLine, int]]:
    """THE rule «a confirmed debt acts» (the night, the statement, the term and the watcher all ask it; nobody reads the raw sum of a record): per part of ONE membership (oldest first) the part of its debt that still stands
    (``standing_parts``).  ``ledger`` = the account of ``inp`` (``owed`` and ``held_from`` come from it; REQUIRED - the caller has the account already, ``standing`` never runs one).  The excess of a return is asked of the judge only when a part stands on a refund.
    ``acting`` (MONEY-ISSUED Д-2а П5): the part that ACTS, whatever has become a debt yet - the least of the sum, the excess and ``owed`` with NOTHING taken off for a period a pause still holds and no cap of the debt of today:
    the measure of the watcher («непризнанное превышение», «снято»); the statement and the night ask the other one (what has already become a debt)."""
    if not lines:
        return []
    over = {x.outflow.id: x.over for x in bl.outflows_over_limit(inp)} if any(not ln.outflow_id.startswith("tr:") for ln in lines) else {}
    alive = {}
    for line in lines:
        if line.outflow_id.startswith("tr:"):
            alive[line.outflow_id] = db.query(MembershipTransfer.id).filter(MembershipTransfer.id == UUID(line.outflow_id[3:]), MembershipTransfer.voided_at.is_(None)).first() is not None
    items = [StandingItem(line.key, line.day, line.debt, line.outflow_id, line.outflow_id.startswith("tr:"), alive.get(line.outflow_id, True)) for line in lines]
    if acting:
        return [(line, part) for line, (_item, part) in zip(lines, standing_parts(items, over, owed=ledger.owed, debt=ledger.owed))]
    return [(line, part) for line, (_item, part) in zip(lines, standing_parts(items, over, owed=ledger.owed, debt=debt, held_from=ledger.held_from))]

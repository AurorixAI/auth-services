"""LEDGER-FREEZE Б1 / MONEY-ISSUED Д-2а: one check of the money that was already handed out - for every correction of the past (the rule of ``MONEY_ISSUED_THEORY.md``, П1-П11).

A refund or a transfer is judged by the account of ITS day (``billing_ledger.outflows_over_limit``).  A correction made later (a pause, a price, a payment cancelled, a mark of attendance, an opening balance, a day off, a
lesson given back) can make the account OWE more than before (``Ledger.owed``: the account of waiting, a period a pause holds back counted as begun) while money that was handed out stands above what the judge of its day allowed:
the family then has a DEBT over money the centre has already given back.  This module says it before the action and keeps the books after it:

* ``IssuedWatch`` - the one wrapper «до -> действие -> после»: it takes the locks of the groups (the group, then its memberships in ascending order - the order of ``recalc_issued`` and of the refund), reads the worlds of
  EVERY participation of the students it covers that holds money handed out (a refund or a transfer out; the others cost no ledger run), lets the action run with its ``commit`` held back (``money_effects.commits_held``),
  reads the worlds again and puts the lines into the block ``issued``.  A preview (``writes_rolled_back``) only measures.
* ``grown_lines`` - THE function of the lines (П2, П11): per participation the growth of its ``owed`` and the UNRECOGNISED excess (the excess of each refund now less what a live record already stands on it); the line is the
  least of the two, shared out among the refunds in the order they were made; then the transfers («стало меньше, чем перевели») out of what is left of the growth of the account they went to.
* a write with a non-empty block is a 409 without the confirmation (``confirmDebts``: the list «membership -> sum» the screen saw, compared with the server's own under the locks), a role without the right to the money is
  refused without a number (LESSONS 151); a confirmed write leaves one line per membership in the journal of money (``DEBT_CONFIRMED``) - the very lines the night, the statement and the term of the debt read; a mark of
  attendance is a FACT (``record_only``): it is written and the line ``DEBT_AFTER_MARK`` is added, nobody is asked;
* ``retire`` - the opposite line (``DEBT_CONFIRMED_UNDONE``, «снято») for the part of a record that does not ACT any more (П5): written after every action that can lower ``owed`` - those that ask (the watch) and those that never
  ask (a cancelled lesson, a leaving, a transfer, an archive): a record never «sleeps» and wakes up on somebody else's debt.

Nothing here changes the account: the debt is what the ledger shows after the action."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from typing import Any, Callable, ContextManager, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from src.models.auth import Group, MembershipTransfer, OrgMoneyAudit, Organization, StudentGroup, StudentRefund

from . import billing_ledger as bl
from . import business_clock as bc
from . import money_effects as me
from . import recalc_issued as ri
from .money_journal_actions import DEBT_AFTER_MARK, DEBT_AFTER_SCHEDULE, DEBT_CONFIRMED, DEBT_CONFIRMED_UNDONE
from .ops_rules import OpsError
from .payments_texts import NBSP, num, plural

NEEDS_RIGHT_TEXT = "Изменение создаёт долг у ученика — нужно решение владельца или администратора с доступом к деньгам"
REQUIRED_TEXT = "Изменение создаёт долг у ученика. Проверьте список и подтвердите его"
CHANGED_TEXT = "Список долгов изменился: проверьте новый список и подтвердите его"
WORDS = ri.DebtWords(("ISSUED_NEEDS_MONEY_RIGHT", NEEDS_RIGHT_TEXT), ("ISSUED_DEBTS_REQUIRED", REQUIRED_TEXT), ("ISSUED_DEBTS_CHANGED", CHANGED_TEXT))


def codes(values: Iterable[Any]) -> List[UUID]:
    """The codes that ARE codes (soft: a bad one is dropped, not an error)."""
    out: List[UUID] = []
    for value in values:
        try:
            out.append(value if isinstance(value, UUID) else UUID(str(value)))
        except ValueError:
            continue
    return out


def acting_by_outflow(acting: Mapping[str, Sequence[Tuple[ri.ConfirmedLine, int]]]) -> Dict[str, Dict[str, int]]:
    """``{membership: {outflow id: the sum of the live records that ACT on it}}`` out of ``ri.standing(..., acting=True)`` (the key of a part is record | return | returnOf, the outflow is one of its fields)."""
    out: Dict[str, Dict[str, int]] = {}
    for mid, parts in acting.items():
        for line, part in parts:
            out.setdefault(mid, {})[line.outflow_id] = out.get(mid, {}).get(line.outflow_id, 0) + part
    return out


def grown_lines(was: Mapping[str, ri.MoneyWorld], now: Mapping[str, ri.MoneyWorld], acting_before: Optional[Mapping[str, Mapping[str, int]]] = None) -> List[ri.IssuedLine]:
    """MONEY-ISSUED Д-2а 2.1 (П2, П8, П11): THE function of the lines, for every action, over ALL the participations of the worlds.  Per participation: the room = the growth of its ``owed`` (the account of waiting, a period a pause
    holds counted as begun); the UNRECOGNISED excess = per refund the excess of the judge in ``now`` less what a live record already ACTS on it (``acting_before``: ``{membership: {outflow: sum}}``), never below 0; the line of a refund is
    the least of the two, shared out among the refunds in the order they were made, the room shrinks by what was taken.  Then the transfers (the money did not leave the centre, but the debt can lie on the account it went to): a
    transfer that carries LESS than before (``bl.transfer_shrinks``) takes from what is left of the growth of the account it went to.  All the lines of one participation together are never above the growth of its ``owed``; the
    refunds come first, the transfers second.  A participation with no outflow costs nothing (no ledger run happened for it)."""
    acting_before = acting_before or {}
    room: Dict[str, int] = {mid: max(0, after.owed - was[mid].owed) for mid, after in now.items() if mid in was}
    out: List[ri.IssuedLine] = []
    for mid, after in now.items():
        before = was.get(mid)
        if before is None or not after.inp.outflows:
            continue
        stood = acting_before.get(mid, {})
        grown = [bl.OverLimit(x.outflow, x.over - stood.get(x.outflow.id, 0)) for x in bl.outflows_over_limit(after.inp) if x.outflow.kind == bl.REFUND and x.over - stood.get(x.outflow.id, 0) > 0]          # Д-4 п.3: a transfer is judged ONLY by ``transfer_shrinks`` below (П11)
        for line, part in ri._allot(grown, room[mid]):
            out.append(ri.IssuedLine(mid, mid, before.student_id, line.outflow, part))
            room[mid] -= part
    for mid, after in now.items():
        before = was.get(mid)
        if before is None or not before.inp.outflows:
            continue
        by_transfer = dict(before.transfers_to)
        for shrink in bl.transfer_shrinks(before.inp, after.inp):
            dest = by_transfer.get(shrink.outflow.id)
            if dest not in room:
                continue
            for line, part in ri._allot([shrink], room[dest]):
                out.append(ri.IssuedLine(mid, dest, before.student_id, line.outflow, part))
                room[dest] -= part
    return _split_today(out, was, now)


def _split_today(lines: List[ri.IssuedLine], was: Mapping[str, ri.MoneyWorld], now: Mapping[str, ri.MoneyWorld]) -> List[ri.IssuedLine]:
    """MONEY-ISSUED Д-2б 2.10 / Д-4 п.4: «сейчас» и «позже».  What of the lines of ONE participation comes later is bounded by the growth of what the account owes that is NOT a debt of today (``owed - debt``: a period a pause
    holds back): ONE reserve per participation, not one per line.  The rest of the lines is «сейчас» (the debt of today).  Shared out in the order the lines stand: the first lines get the «сейчас» first, the last ones
    carry the «позже» (the growth of the debt of today is not the room of a line - an unpaid October is not the November a pause holds); ``later_from`` is the day the earliest held period of that participation counts."""
    later = {mid: max(0, (after.owed - after.debt) - (was[mid].owed - was[mid].debt)) for mid, after in now.items() if mid in was}
    totals: Dict[str, int] = {}
    for line in lines:
        totals[line.debt_membership] = totals.get(line.debt_membership, 0) + line.debt
    today = {mid: total - min(total, later.get(mid, 0)) for mid, total in totals.items()}          # the sum that is a debt of today, per participation
    out: List[ri.IssuedLine] = []
    for line in lines:
        take = min(line.debt, today[line.debt_membership])
        today[line.debt_membership] -= take
        after = now.get(line.debt_membership)
        out.append(replace(line, now=take, later_from=(after.held_on if after is not None else None) if line.debt > take else None))
    return out


def holders(db: Session, ids: Sequence[Any]) -> List[Any]:
    """Only a membership that HOLDS money handed out (a live refund, a live transfer out) can come to owe over it - the rest costs no ledger run (two cheap queries decide, the group of 30 with nobody refunded is free)."""
    if not ids:
        return []
    refunded = {m for (m,) in db.query(StudentRefund.membership_id).filter(StudentRefund.membership_id.in_(ids), StudentRefund.voided_at.is_(None)).all()}
    moved = {m for (m,) in db.query(MembershipTransfer.from_membership_id).filter(MembershipTransfer.from_membership_id.in_(ids), MembershipTransfer.voided_at.is_(None)).all()}
    return [m for m in ids if m in refunded or m in moved]


def student_holds(db: Session, org_id: Any, student_id: Any, *, undone_into: Sequence[Any] = (), undone_from: Any = None) -> Optional[Tuple[str, Optional[str]]]:
    """Д-2а 2.6 / Д-2б (the transfer that THIS request cancels is not money handed out): does any participation of the student hold money handed out - ``("refund", None)`` for a live refund, ``("transfer", group name)`` for a live
    transfer out of one - or ``None``.  ONE RULE with the import (REL-2 п.10, REL-3 п.2): the facts are ``money_facts`` and the decision is ``MoneyFacts.holds`` - the same pure function for the single road and for a row of the import;
    the transfers the request does not count: ``undone_into`` - the participations it moves the student OUT of (``coming_from`` of ``leave_undo``), ``undone_from`` - the participation it RESTORES (``not_counted``)."""
    return money_facts(db, org_id, [student_id]).holds(student_id, not_counted(undone_from, undone_into))


def not_counted(undone_from: Any, undone_into: Sequence[Any] = ()) -> Callable[[Any, Any], bool]:
    """Not money handed out: the transfer FROM the restored participation INTO one of ``undone_into`` (a transfer back on the day of the leaving cancels the leaving - the rule of ``leave_undo._blocker``; Д-4 п.12: a transfer of
    ANOTHER participation into the same group is money handed over and stands) and, REL-2 п.7, any transfer INTO the restored participation (that money came IN; the cancel of the leaving takes nothing out of it)."""
    restored = None if undone_from is None else str(undone_from)
    taken_back = {str(x) for x in undone_into}
    return lambda from_id, to_id: restored is not None and (str(to_id) == restored or (str(from_id) == restored and str(to_id) in taken_back))


def held_words(held: Tuple[str, Optional[str]]) -> str:
    """The words of the money that stands over a cancel of a leaving (``student_holds``): ONE place for the single adding (``LEAVE_UNDO_SINGLE_ONLY``) and for the check of the import."""
    return "ему уже возвращали деньги" if held[0] == "refund" else f"его деньги уже переводили в группу «{held[1]}»"


class MoneyFacts:
    """What the books say of the money handed out of some students - read ONCE (``money_facts``), judged any number of times (``holds``) with no statement."""

    def __init__(self, owner: Mapping[Any, Any], refunded: Mapping[Any, bool], moved: Sequence[Tuple[Any, Any, str]]) -> None:
        self.owner, self.refunded, self.moved = owner, refunded, moved

    def holds(self, student_id: Any, not_money: Optional[Callable[[Any, Any], bool]] = None) -> Optional[Tuple[str, Optional[str]]]:
        """THE ONE RULE «is the money handed out»: a live refund of any participation of the student comes first, then the LATEST live transfer out of one; ``not_money(from membership, to membership)`` says of a transfer that it is
        NOT counted; ``None`` counts them all."""
        if student_id in self.refunded:
            return ("refund", None)
        for from_id, to_id, name in self.moved:
            if self.owner[from_id] == student_id and (not_money is None or not not_money(from_id, to_id)):
                return ("transfer", name)
        return None


def money_facts(db: Session, org_id: Any, student_ids: Sequence[Any]) -> MoneyFacts:
    """EVERY participation of the students of this centre (a closed one too: a leaving may hold a refund), THREE statements whatever the number of students - the import reads it once per file, never per row."""
    mine: Dict[Any, Any] = {}
    if student_ids:
        for mid, sid in db.query(StudentGroup.id, StudentGroup.student_id).join(Group, Group.id == StudentGroup.group_id).filter(Group.org_id == org_id, StudentGroup.student_id.in_(list(student_ids))).all():
            mine[mid] = sid
    if not mine:
        return MoneyFacts({}, {}, [])
    refunded = {mine[mid]: True for (mid,) in db.query(StudentRefund.membership_id).filter(StudentRefund.membership_id.in_(list(mine)), StudentRefund.voided_at.is_(None)).all()}
    moved = [(f, t, n) for f, t, n in (db.query(MembershipTransfer.from_membership_id, MembershipTransfer.to_membership_id, Group.name).join(StudentGroup, StudentGroup.id == MembershipTransfer.to_membership_id)
             .join(Group, Group.id == StudentGroup.group_id).filter(MembershipTransfer.from_membership_id.in_(list(mine)), MembershipTransfer.voided_at.is_(None)).order_by(MembershipTransfer.at.desc()).all())]
    return MoneyFacts(mine, refunded, moved)


def student_participations(db: Session, org_id: Any, *, memberships: Sequence[Any] = (), groups: Sequence[Any] = ()) -> List[UUID]:
    """MONEY-ISSUED Д-2а 2.2 (П8): EVERY participation (a closed one too: a leaving may hold a refund) of the students of the given memberships / groups of this centre - ONE query.  The others are only read, never locked."""
    if not memberships and not groups:
        return []
    base = or_(StudentGroup.id.in_(list(memberships)), StudentGroup.group_id.in_(list(groups)))
    students = select(StudentGroup.student_id).where(base)
    return [m for (m,) in db.query(StudentGroup.id).join(Group, Group.id == StudentGroup.group_id).filter(Group.org_id == org_id, StudentGroup.student_id.in_(students)).all()]


def _undone_line(db: Session, org_id: Any, actor_id: Any, *, what: str, line: ri.ConfirmedLine, mid: str, student_id: Optional[str], group_id: Optional[str], gone: int, before: int, after: int, source: Optional[Dict[str, Any]]) -> None:
    """One line «снято»: the part of a record (``line.key``) that does not act any more (``before`` -> ``after``)."""
    db.add(OrgMoneyAudit(org_id=UUID(str(org_id)), actor_id=UUID(str(actor_id)) if actor_id else None, action=DEBT_CONFIRMED_UNDONE, occurred_at=bc.utc_now(), details={
        "text": f"Долг после исправления снят: {what}, {num(gone)}{NBSP}сум", "what": what, "of": line.entry_id, "membershipId": mid, "outflowId": line.outflow_id, "part": line.return_of, "debt": gone, "before": before, "after": after,
        "studentId": student_id, "groupId": line.group_id or group_id, "source": source or {}}))


def lock_families(db: Session, groups: Sequence[Any]) -> None:
    """THE order of the locks of a write that may leave a family with a debt: the groups in ascending id, then the memberships of each of them in ascending id (``recalc_issued.lock_memberships``): the order of the refund and
    of ``IssuedWatch.start`` - two roads that take them THROUGH THIS FUNCTION never wait for each other in a circle.  The return of a student, a leaving and the adding take a participation EARLIER (before the groups), so a circle with a day off
    is possible: it ends with a 409 «Повторите» or with a repeat of the day off, never with a lost or a doubled write (``tests/test_rel5_day_off_refund_circle_pg.py``)."""
    db.query(Group.id).filter(Group.id.in_(list(groups))).order_by(Group.id).with_for_update(key_share=True).all()
    for group_id in groups:
        ri.lock_memberships(db, group_id)


def _retire_parts(db: Session, org_id: Any, actor_id: Any, *, what: str, mid: str, world: ri.MoneyWorld, parts: Iterable[Tuple[ri.ConfirmedLine, int]], source: Optional[Dict[str, Any]]) -> int:
    """Д-4 п.10: THE ONE loop that writes the lines «снято» of a participation: for every live part of a record (``parts``: the part and the sum of it that ACTS) the sum above what acts is taken back.  The number of lines written."""
    written = 0
    for line, part in parts:
        if line.debt - part > 0:
            _undone_line(db, org_id, actor_id, what=what, line=line, mid=mid, student_id=world.student_id, group_id=world.group_id, gone=line.debt - part, before=line.debt, after=part, source=source)
            written += 1
    return written


def retire(db: Session, org_id: Any, memberships: Iterable[Any] = (), *, actor_id: Any, what: str, source: Optional[Dict[str, Any]] = None, groups: Iterable[Any] = (), lock: bool = False) -> int:
    """MONEY-ISSUED Д-2а 2.4 (П5): the retirement of the records that do not ACT any more, for an action that never asks (a cancelled lesson, a leaving, a transfer, an archive of a student, a cancelled refund, a confirmed cancellation).
    Called INSIDE the transaction of the service, before its ``commit``, with NO locks of its own - except ``lock`` (Д-4 п.11: a day off retires AFTER its cycle in a transaction of its own, where nothing holds the groups): then, when
    a live record exists, the locks of the participations of ``groups`` are taken (``lock_families``) and the journal is read AGAIN under them - a write in flight that holds its own lines of «снято» is waited for, never doubled.
    ONE read of the journal first: no live record of the students' participations - no account is run (and no lock is taken).  Returns the number of lines written."""
    ids = student_participations(db, org_id, memberships=codes(memberships), groups=codes(groups))
    lines = ri.confirmed_lines(db, org_id, memberships=ids) if ids else {}
    if not lines:
        return 0
    if lock:
        asked = sorted(set(codes(groups)), key=str)
        with_record = select(StudentGroup.student_id).where(StudentGroup.id.in_([UUID(m) for m in lines]))
        holding = {g for (g,) in db.query(StudentGroup.group_id).filter(StudentGroup.student_id.in_(with_record), StudentGroup.group_id.in_(asked)).distinct().all()}          # REL-2 п.5 + REL-4 п.4: the groups where a student WITH A LIVE RECORD has a participation (a record of him may lie in another group: his account is read here too); the others have nothing to wait for.  Never empty when ``lines`` is not: ``ids`` are the participations of the students of ``asked``, every line belongs to one of them
        lock_families(db, [g for g in asked if g in holding])
        lines = ri.confirmed_lines(db, org_id, memberships=ids)
        if not lines:
            return 0
    db.flush()
    return sum(_retire_parts(db, org_id, actor_id, what=what, mid=mid, world=world, parts=ri.standing(db, lines[mid], world.inp, world.debt, world.ledger, acting=True), source=source)
               for mid, world in ri.worlds_of(db, org_id, [UUID(m) for m in lines], transfers=False).items())


class IssuedWatch:
    """The check of ONE action (see the module).  ``groups`` - the groups whose memberships are locked and, when ``memberships`` is not given, read; ``memberships`` - the memberships whose worlds are read (a
    student's own, the memberships of a payment) when the action touches one student only.  ``record_only`` (a mark of attendance) never refuses: ``mark`` says which lesson and how the mark changed."""

    def __init__(self, db: Session, org_id: Any, *, actor_id: Any, money_right: bool, what: str, confirm: Optional[Sequence[ri.DebtConfirm]] = None, groups: Iterable[Any] = (),
                 memberships: Iterable[Any] = (), source: Optional[Dict[str, Any]] = None, record_only: bool = False, mark: Optional[Dict[str, Any]] = None, actor_role: Optional[str] = None,
                 guard: Optional[Callable[[Session], ContextManager[Any]]] = None, centre_first: bool = False, words: ri.DebtWords = WORDS,
                 lock_groups: Iterable[Any] = (), applies: Optional[Callable[[Any], bool]] = None, schedule_edit: bool = False) -> None:
        self.schedule_edit = schedule_edit          # ALGO-102 p.2: a new weekly day / the stop of one (a FACT like a mark, no window): the line is ``DEBT_AFTER_SCHEDULE``, «Долг после правки расписания»
        self.applies = applies          # Д-2а 2.6: the answer of the action decides whether the check APPLIES (an adding that is not the cancel of a leaving of today is an ordinary return: a new service, no window)
        self._lock_groups = set(codes(lock_groups))          # groups to LOCK that are not part of the scope that is read (the groups an adding / a transfer closes)
        self.words = words          # the codes and sentences of the three refusals (a lesson given back / a change of the kind keep the ``RECALC_*`` family: the screen understands both)
        self.centre_first = centre_first          # the action locks the CENTRE first (a batch of openings): the check takes the same lock before the groups and the memberships, never after them
        self.guard = guard          # the catches of the write errors the action had on its own commit (a unique key of the price, an overlap of pauses): the final commit made HERE is inside them too
        self.db, self.org_id, self.actor_id, self.money_right = db, org_id, actor_id, money_right
        self.what, self.confirm, self.source, self.record_only, self.mark, self.actor_role = what, confirm, source or {}, record_only, mark or {}, actor_role
        self._memberships = codes(memberships)          # a code that is not a code is not looked for: the action itself answers it (404 / 422), as before the check existed
        self._groups = set(codes(groups))
        self._scope: Optional[Tuple[List[UUID], List[UUID]]] = None
        self.was: Dict[str, ri.MoneyWorld] = {}
        self.now: Dict[str, ri.MoneyWorld] = {}
        self.lines: List[ri.IssuedLine] = []
        self.block: Optional[Dict[str, Any]] = None
        self.measured = False          # the world after the action has been read (the block is the answer, ``None`` included)
        self._acting_before: Dict[str, List[Tuple[ri.ConfirmedLine, int]]] = {}          # per participation: (the live part of a record, the sum of it that ACTS before the action)
        self._lines: Dict[str, List[ri.ConfirmedLine]] = {}

    # ---------------------------------------------------------------------------------------------- the two measurements
    def start(self, *, lock: bool = True) -> "IssuedWatch":
        """BEFORE the action: the locks (the groups in ascending id, then the memberships of each in ascending id; a preview takes none), then the world of the memberships the action covers."""
        ordered, ids = self._resolve()
        if lock and self.centre_first:
            self.db.query(Organization.id).filter(Organization.id == self.org_id).with_for_update().first()
        if ordered and lock:
            lock_families(self.db, ordered)
        held = self._holders(ids)
        self.was = ri.worlds_of(self.db, self.org_id, held, transfers=True) if held else {}          # nobody holds money handed out: NO account is run
        self._lines = ri.confirmed_lines(self.db, self.org_id, memberships=list(self.was)) if self.was else {}          # the confirmed debts stand on money handed out: a scope with none of it has nothing to read
        self._acting_before = self._acting(self.was)
        return self

    def _resolve(self) -> Tuple[List[UUID], List[UUID]]:
        """``(the groups in ascending id to LOCK, the memberships to READ)`` of THIS centre only: a code of another centre is not locked and not read (a stranger's row is never made to wait).  The locks are those of the groups the
        action is about; the READ set (Д-2а 2.2, П8) is EVERY participation of the students it covers (the memberships given, or all of the groups): a pause in one group can move the charge of another.  Read once."""
        if self._scope is None:
            groups = set(self._groups) | self._lock_groups
            kept: List[UUID] = []
            if self._memberships:
                rows = (self.db.query(StudentGroup.id, StudentGroup.group_id).join(Group, Group.id == StudentGroup.group_id)
                        .filter(StudentGroup.id.in_(self._memberships), Group.org_id == self.org_id).all())
                mine = {m for m, _ in rows}
                kept = [m for m in self._memberships if m in mine]
                groups |= {g for _, g in rows}
            if groups:
                groups = {g for (g,) in self.db.query(Group.id).filter(Group.id.in_(groups), Group.org_id == self.org_id).all()}
            ordered = sorted(groups, key=str)
            read = [g for g in ordered if g in self._groups]          # the groups whose students are READ (the locked-only groups are not)
            ids = student_participations(self.db, self.org_id, memberships=kept) if kept else (student_participations(self.db, self.org_id, groups=read) if read and not self._memberships else [])
            self._scope = (ordered, ids)
        return self._scope

    def holds_money(self) -> bool:
        """Cheap, no lock: does any membership of the scope hold money handed out (a live refund / transfer out)?  A window of an action that touches none of them has no block to measure - it does not run the action twice."""
        _, ids = self._resolve()
        return bool(self._holders(ids))

    def _holders(self, ids: Sequence[Any]) -> List[Any]:
        """The memberships of ``ids`` that HOLD money handed out (see ``holders``): the memberships whose worlds are read before and after the action."""
        return holders(self.db, ids)

    def _acting(self, worlds: Mapping[str, ri.MoneyWorld]) -> Dict[str, List[Tuple[ri.ConfirmedLine, int]]]:
        """Per participation of ``worlds`` with a live record: the parts and the sum of each that ACTS (``recalc_issued.standing(..., acting=True)``, the one rule)."""
        return {mid: ri.standing(self.db, self._lines[mid], world.inp, world.debt, world.ledger, acting=True) for mid, world in worlds.items() if mid in self._lines}

    def measure(self) -> Optional[Dict[str, Any]]:
        """AFTER the action (flushed, not committed): the world again, the block of what the action leaves above «можно вернуть» (``None`` when nothing)."""
        self.now = ri.worlds_of(self.db, self.org_id, [UUID(m) for m in self.was], transfers=True) if self.was else {}
        self.lines = grown_lines(self.was, self.now, acting_by_outflow(self._acting_before))
        self.measured = True
        self.block = ri.issued_block(self.db, self.lines)
        return self.block

    # ---------------------------------------------------------------------------------------------- the decision
    def refuse_without_right(self) -> None:
        """A window for a role that does not hold the right to the money: it is refused without a number (the same refusal as the write) - a role that is not asked to confirm does not see the sums."""
        if self.block is not None and not self.record_only and not self.money_right:
            ri.confirm_debts(self.block, None, money_right=False, words=self.words)

    def settle(self) -> None:
        """The write, under the locks, before the commit (Д-2а 2.3, ONE transaction): the confirmation (409 with the fresh block when the list is not the one the server has NOW); 1) «снято» = the part of an old record that did not
        ACT before the action (a record never sleeps through a new line: the new line takes its day, ``_again``); 2) the new lines of the journal; 3) «снято» = what of the old records does not ACT after the action."""
        if self.block is not None and not self.record_only:
            try:
                ri.confirm_debts(self.block, self.confirm, money_right=self.money_right, words=self.words)
            except OpsError:
                self.db.rollback()
                raise
        if self.block is not None:
            self._retire_dormant()
            self.db.flush()
            self._write_lines()
        self._retire_after()

    def around(self, action: Callable[..., Any]) -> Callable[..., Any]:
        """``action`` (a service call that commits) inside the check.  Inside a preview (``writes_rolled_back``) it only measures; otherwise the commit of the action is held back until the check is settled and then made here."""
        def run(*args: Any, **kwargs: Any) -> Any:
            if me.is_preview(self.db):
                self.start(lock=False)
                result = action(*args, **kwargs)
                self.measure()
                self._applies_to(result)
                return result
            me.drop_after_commit(self.db)
            try:
                with ri.deadlock_as_409(self.db), (self.guard(self.db) if self.guard else nullcontext()):
                    with me.commits_held(self.db):
                        self.start()
                        result = action(*args, **kwargs)
                        self.measure()
                        self._applies_to(result)
                        self.settle()
                    self.db.commit()
            except BaseException:
                me.drop_after_commit(self.db)          # review П4: what waited for this commit is never done
                self.db.rollback()
                raise
            me.run_after_commit(self.db)          # review П4: the notices to other services go out AFTER the real commit, outside the guards and without the locks
            return result
        return run

    def _applies_to(self, result: Any) -> None:
        """The answer of the action says the check does not apply (an ordinary return of a student): no lines, no block."""
        if self.applies is not None and not self.applies(result):
            self.lines, self.block = [], None

    # ---------------------------------------------------------------------------------------------- the journal
    def _write_lines(self) -> None:
        """One line per membership the debt falls on: who, when (the moment of the line), what, the students and the sums (the very list that was confirmed)."""
        assert self.block is not None
        by_member: Dict[str, List[Dict[str, Any]]] = {}
        for row in self.block["lines"]:
            by_member.setdefault(row["membershipId"], []).append(row)
        for member, rows in by_member.items():
            total = sum(int(r["debt"]) for r in rows)
            group_id = self.db.query(StudentGroup.group_id).filter(StudentGroup.id == UUID(member)).scalar()
            title = 'Долг после правки расписания' if self.schedule_edit else 'Долг после отметки' if self.record_only else 'Долг после исправления'
            details = {"text": f"{title}: {self.what}, {num(total)}{NBSP}сум", "what": self.what, "kind": "schedule" if self.schedule_edit else "mark" if self.record_only else "correction",
                       "groupId": str(group_id), "studentId": rows[0]["studentId"], "membershipId": member, "total": total, "debts": [{"membershipId": member, "debt": total}], "source": self.source,
                       "actorRole": self.actor_role, **self._lesson_of(), **({"mark": {"lessonId": self.mark.get("lessonId"), "lessonDate": self.mark.get("lessonDate"), "before": (self.mark.get("before") or {}).get(rows[0]["studentId"]),
                                                                  "after": (self.mark.get("after") or {}).get(rows[0]["studentId"])}} if self.record_only and not self.schedule_edit else {}),
                       "students": [{"studentId": r["studentId"], "membershipId": member, "sourceMembershipId": r["sourceMembershipId"], "outflowId": r["outflowId"], "kind": r["kind"], "date": r["date"],
                                     "amount": r["amount"], "debt": part, **origin} for r in rows for part, origin in self._again(member, r)]}
            self.db.add(OrgMoneyAudit(org_id=UUID(str(self.org_id)), actor_id=UUID(str(self.actor_id)) if self.actor_id else None, action=DEBT_AFTER_SCHEDULE if self.schedule_edit else DEBT_AFTER_MARK if self.record_only else DEBT_CONFIRMED,
                                      occurred_at=bc.utc_now(), details=details))

    def _lesson_of(self) -> Dict[str, Any]:
        """Д-2а 2.1: an action about a LESSON names it in the line: ``lessonId`` / ``lessonDate`` and ``lessonGroupId`` (``groupId`` of the line is always the group of the DEBT)."""
        src = self.source
        return {"lessonId": src["lessonId"], "lessonDate": src.get("lessonDate"), "lessonGroupId": src.get("groupId")} if src.get("lessonId") else {}

    def _again(self, member: str, row: Mapping[str, Any]) -> List[Tuple[int, Dict[str, str]]]:
        """ALGO-72 Б3-2 / Д-2а П10 / Д-1.6 (for EVERY action): the sums of one row of the block with the origin of each.  «Снято» is read PER PART (the key of a part is record | outflow | returnOf; the line «снято» names it in
        ``part``; an old line without it is shared out among the parts of its record by seniority, as ``confirmed_lines`` does): every part that was taken back comes back under ITS OWN first day (``since``), the oldest first;
        ``returnOf`` of the new part is the KEY of the part it continues.  What is not a returning part is a new confirmation of today."""
        debt = int(row["debt"])
        outflow = row["outflowId"]
        rows = (self.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == UUID(str(self.org_id)), OrgMoneyAudit.action.in_((DEBT_CONFIRMED_UNDONE, *ri.DEBT_LINES)),
                                                      or_(OrgMoneyAudit.details["membershipId"].astext == member, OrgMoneyAudit.details["debts"].contains([{"membershipId": member}])))
                .order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id).all())
        exact: Dict[str, int] = {}          # part key -> the sum taken back from exactly that part
        loose: Dict[str, int] = {}          # record id -> the sum of an old line that does not name the part
        parts: Dict[str, Tuple[str, str, int]] = {}          # part key -> (day, record id, its sum)
        given: Dict[str, int] = {}          # part key -> what later parts already took over from it
        for entry in rows:
            d = entry.details or {}
            if entry.action == DEBT_CONFIRMED_UNDONE:
                if str(d.get("outflowId")) == outflow and str(d.get("membershipId")) == member:
                    if d.get("part") is None:
                        loose[str(d.get("of"))] = loose.get(str(d.get("of")), 0) + int(d.get("debt") or 0)
                    else:
                        key = f"{d.get('of')}|{outflow}|{d['part']}"
                        exact[key] = exact.get(key, 0) + int(d.get("debt") or 0)
                continue
            for st in d.get("students", []):
                if st.get("membershipId") == member and st.get("outflowId") == outflow:
                    key = f"{entry.id}|{outflow}|{st.get('returnOf') or ''}"
                    parts[key] = (str(st.get("since") or bc.utc_to_business_date(entry.occurred_at).isoformat()), str(entry.id), int(st["debt"]))
                    if st.get("returnOf"):
                        given[str(st["returnOf"])] = given.get(str(st["returnOf"]), 0) + int(st["debt"])
        back: Dict[str, int] = {}
        for key, (day, record, total) in sorted(parts.items(), key=lambda kv: (kv[1][0], kv[0])):          # an old line without a part: the part first confirmed is taken back first
            mine = min(total, exact.get(key, 0))
            extra = min(total - mine, loose.get(record, 0))
            loose[record] = loose.get(record, 0) - extra
            back[key] = mine + extra
        out: List[Tuple[int, Dict[str, str]]] = []
        for key in sorted((k for k in back if back[k] - given.get(k, 0) > 0), key=lambda k: (parts[k][0], k)):
            take = min(debt, back[key] - given.get(key, 0))
            if take > 0:
                out.append((take, {"since": parts[key][0], "returnOf": key}))
                debt -= take
        if debt > 0:
            out.append((debt, {}))
        return out

    def _retire_dormant(self) -> None:
        """Step 1 of ``settle``: the part of an old record that did NOT act before the action is taken back BEFORE the new lines are written: the new line then takes its day (``_again``) and there is ONE live record."""
        for mid, parts in self._acting_before.items():
            _retire_parts(self.db, self.org_id, self.actor_id, what=self.what, mid=mid, world=self.was[mid], parts=parts, source=self.source)

    def _retire_after(self) -> None:
        """Step 3 of ``settle``: what of the live records (the old ones and the lines just written) does not ACT in the world AFTER the action is taken back (the correction was cancelled, the money came): ``gone`` = the live sum less
        the sum that acts.  One read of the journal for the scope; nothing is read when the scope holds no live record."""
        if not self._lines and self.block is None:
            return
        self.db.flush()
        lines = ri.confirmed_lines(self.db, self.org_id, memberships=list(self.now))
        for mid, world in self.now.items():
            if mid in lines:
                _retire_parts(self.db, self.org_id, self.actor_id, what=self.what, mid=mid, world=world, parts=ri.standing(self.db, lines[mid], world.inp, world.debt, world.ledger, acting=True), source=self.source)


def run(db: Session, watch: IssuedWatch, action: Callable[[bool], Any], *, dry_run: bool) -> Tuple[Any, Optional[Dict[str, Any]]]:
    """THE way a route runs a service call that has its own ``dry_run`` inside the check: ``action(dry)`` calls the service.  The window (``dry_run``) first gets the usual answer and the usual refusals of the
    service, then the REAL action is run once more inside a transaction that is rolled back to measure the block; the write runs once, inside the check.  Returns ``(the answer of the service, the block)``;
    the block of a write is the list that was confirmed (``None`` when nothing had been handed out)."""
    if dry_run:
        result = action(True)
        if not watch.holds_money():          # nobody of the scope holds money handed out: there is nothing above «можно вернуть» to find - the window does not run the action a second time
            watch.measured = True
            return result, None
        with me.writes_rolled_back(db):
            watch.around(lambda: action(False))()
        watch.refuse_without_right()
        return result, watch.block
    return watch.around(lambda: action(False))(), watch.block


def probe(db: Session, watch: IssuedWatch, action: Callable[[], Any], *, dry_run: bool) -> Tuple[Any, Optional[Dict[str, Any]]]:
    """MONEY-ISSUED Д-2б 2.9: the way of a route whose service call has NO ``dry_run`` of its own (the creation of a make-up, the cancel of a planned price): the window (``dry_run``) runs the REAL call to its last line inside
    a transaction that is rolled back - its refusals are the refusals of the write, the block is measured by the very same check - and answers what the write would answer; the write runs once, inside the check.  A role that
    does not hold the right to the money is refused at the window without a number, as at the write.  Returns ``(the answer of the call, the block)``."""
    if dry_run:
        with me.writes_rolled_back(db):
            result = watch.around(action)()
        watch.refuse_without_right()
        return result, watch.block
    return watch.around(action)(), watch.block

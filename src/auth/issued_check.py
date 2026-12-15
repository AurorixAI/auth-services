"""LEDGER-FREEZE Б1: one check of the money that was already handed out - for every correction of the past.

A refund or a transfer is judged by the account of ITS day (``billing_ledger.outflows_over_limit``).  A correction made later (a pause taken off, a price corrected backwards, a payment cancelled, a mark of
attendance, an opening balance, a day off) can make the account owe more than the money that is still there: the family then has a DEBT over money the centre has already given back.  This module says it before the
action and keeps the books after it - the generalisation of ``recalc_issued`` (DAYOFF-2А, which keeps the words, the block, the confirmation and the journal), for ANY action:

* ``IssuedWatch`` - the one wrapper «до -> действие -> после -> выданное больше возвратимого?»: it takes the locks of the groups (the group, then its memberships in ascending order - the order of ``recalc_issued``
  and of the refund), reads the worlds of the memberships it covers, lets the action run with its ``commit`` held back (``money_effects.commits_held``), reads the worlds again and puts the growth of the excess into the
  block ``issued`` (the same form as the window of the kind of a cancellation).  A preview (``writes_rolled_back``) only measures.
* the debt of a membership is the growth of the excess of the outflows over «можно вернуть», never more than the growth of its debt (and for a transfer - of the debt of the account the money went to);
* a write with a non-empty block is a 409 without the confirmation (``confirmDebts``: the list «membership -> sum» the screen saw, compared with the server's own under the locks), a role without the right to the money
  is refused without a number (LESSONS 151); a confirmed write leaves one line per membership in the journal of money (``DEBT_CONFIRMED``) - the very lines the night, the statement and the term of the debt read
  (``recalc_issued.confirmed_lines``); a mark of attendance is a FACT (``record_only``): it is written and the line ``DEBT_AFTER_MARK`` is added, nobody is asked;
* the correction that is taken back (the pause is put back, the step of a price is cancelled) writes the OPPOSITE line (``DEBT_CONFIRMED_UNDONE``) for the sum that does not stand any more: a debt that appears later for
  another reason is dated by its own day, not by the old line.

Nothing here changes the account: the debt is what the ledger shows after the action."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from datetime import date
from typing import Any, Callable, ContextManager, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import Session

from src.models.auth import Group, MembershipTransfer, OrgMoneyAudit, Organization, StudentGroup, StudentRefund

from . import billing_ledger as bl
from . import business_clock as bc
from . import money_effects as me
from . import recalc_issued as ri
from .money_journal_actions import DEBT_AFTER_MARK, DEBT_CONFIRMED, DEBT_CONFIRMED_UNDONE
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


def grown_lines(was: Mapping[str, ri.MoneyWorld], now: Mapping[str, ri.MoneyWorld], *, debt_back: bool = False, confirmed: Optional[Mapping[str, Mapping[str, int]]] = None) -> List[ri.IssuedLine]:
    """The money handed out that stands above «можно вернуть» in ``now`` and did not (or stood less) in ``was``: per membership the outflows whose excess GREW (a refund; a transfer carries less), in the order they
    were made; the debt of a membership is never above the growth of its own debt (a transfer: of the debt of the account the money went to).  A membership with no outflow costs nothing (no ledger run).
    ``debt_back`` (ALGO-72 В5, the cancellation of a forgiveness): a forgiveness is not in the world of the day a refund was made, so the excess of an outflow does NOT grow when the forgiveness comes back - the DEBT does: the whole excess
    that stands now is what the returned debt can lie on, LESS what was already confirmed and still stood before the action (``confirmed``: ``{membership: {line|outflow: the part that stands}}``, ALGO-72 Б3-2 - the forgiveness
    of a part left it untouched, so its cancellation asks nothing about it); the sum of the lines is still never above the growth of the debt."""
    out: List[ri.IssuedLine] = []
    left_of_dest: Dict[str, int] = {}
    for mid, after in now.items():
        before = was.get(mid)
        if before is None or not after.inp.outflows:
            continue
        if debt_back:
            had = {}
            for key, part in (confirmed or {}).get(mid, {}).items():
                outflow = key.split("|")[1]          # Д-1.6: the key of a part is record | return | returnOf
                had[outflow] = had.get(outflow, 0) + part
        else:
            had = {x.outflow.id: x.over for x in bl.outflows_over_limit(before.inp)} if before.inp.outflows else {}
        grown = [bl.OverLimit(x.outflow, x.over - had.get(x.outflow.id, 0)) for x in bl.outflows_over_limit(after.inp) if x.over - had.get(x.outflow.id, 0) > 0]
        for line, part in ri._allot(grown, max(0, after.debt - before.debt)):
            out.append(ri.IssuedLine(mid, mid, before.student_id, line.outflow, part))
        by_transfer = dict(before.transfers_to)
        for shrink in bl.transfer_shrinks(before.inp, after.inp):
            dest = by_transfer.get(shrink.outflow.id)
            d_before, d_after = was.get(dest), now.get(dest)
            if d_before is None or d_after is None:
                continue
            left_of_dest.setdefault(dest, max(0, d_after.debt - d_before.debt))
            for line, part in ri._allot([shrink], left_of_dest[dest]):
                out.append(ri.IssuedLine(mid, dest, before.student_id, line.outflow, part))
                left_of_dest[dest] -= part
    return out


def over_growth(before: bl.LedgerInput, after: bl.LedgerInput) -> int:
    """ALGO-72 Б3-1: by how much the excess of the money handed out over «можно вернуть» (``bl.outflows_over_limit``, the floor of a pause included) GREW between two worlds of ONE membership: per outflow, what stands above the
    limit now minus what stood before (an outflow whose excess fell is not subtracted from another).  The measure of a pause written after a refund - never the growth of the charge or of the debt «today» (a period that has not begun
    yet has none).  A membership with no outflow costs nothing (no ledger run)."""
    if not after.outflows:
        return 0
    had = {x.outflow.id: x.over for x in bl.outflows_over_limit(before)} if before.outflows else {}
    return sum(max(0, x.over - had.get(x.outflow.id, 0)) for x in bl.outflows_over_limit(after))


class IssuedWatch:
    """The check of ONE action (see the module).  ``groups`` - the groups whose memberships are locked and, when ``memberships`` is not given, read; ``memberships`` - the memberships whose worlds are read (a
    student's own, the memberships of a payment) when the action touches one student only.  ``record_only`` (a mark of attendance) never refuses: ``mark`` says which lesson and how the mark changed."""

    def __init__(self, db: Session, org_id: Any, *, actor_id: Any, money_right: bool, what: str, confirm: Optional[Sequence[ri.DebtConfirm]] = None, groups: Iterable[Any] = (),
                 memberships: Iterable[Any] = (), source: Optional[Dict[str, Any]] = None, record_only: bool = False, mark: Optional[Dict[str, Any]] = None, actor_role: Optional[str] = None,
                 guard: Optional[Callable[[Session], ContextManager[Any]]] = None, centre_first: bool = False, debt_back: bool = False) -> None:
        self.debt_back = debt_back          # the action gives a forgiven debt back (the cancellation of a forgiveness): see ``grown_lines``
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
        self._standing_before: Dict[str, Dict[str, int]] = {}
        self._lines: Dict[str, List[ri.ConfirmedLine]] = {}

    # ---------------------------------------------------------------------------------------------- the two measurements
    def start(self, *, lock: bool = True) -> "IssuedWatch":
        """BEFORE the action: the locks (the groups in ascending id, then the memberships of each in ascending id; a preview takes none), then the world of the memberships the action covers."""
        ordered, ids = self._resolve()
        if lock and self.centre_first:
            self.db.query(Organization.id).filter(Organization.id == self.org_id).with_for_update().first()
        if ordered and lock:
            self.db.query(Group.id).filter(Group.id.in_(ordered)).order_by(Group.id).with_for_update(key_share=True).all()
            for group_id in ordered:
                ri.lock_memberships(self.db, group_id)
        self.was = ri.worlds_of(self.db, self.org_id, self._holders(ids), transfers=True)
        self._lines = ri.confirmed_lines(self.db, self.org_id) if self.was else {}          # the confirmed debts stand on money handed out: a scope with none of it has nothing to read
        self._standing_before = self._standing(self.was)
        return self

    def _resolve(self) -> Tuple[List[UUID], List[UUID]]:
        """``(the groups in ascending id, the memberships to read)`` of THIS centre only: a code of another centre is not locked and not read (a stranger's row is never made to wait); the memberships given by the caller come
        first-hand, those of a group are all of it.  Read once."""
        if self._scope is None:
            groups = set(self._groups)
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
            ids = kept or ([m for (m,) in self.db.query(StudentGroup.id).filter(StudentGroup.group_id.in_(ordered)).all()] if ordered and not self._memberships else [])
            self._scope = (ordered, ids)
        return self._scope

    def holds_money(self) -> bool:
        """Cheap, no lock: does any membership of the scope hold money handed out (a live refund / transfer out)?  A window of an action that touches none of them has no block to measure - it does not run the action twice."""
        _, ids = self._resolve()
        return bool(self._holders(ids))

    def _holders(self, ids: Sequence[Any]) -> List[Any]:
        """Only a membership that HOLDS money handed out (a live refund, a live transfer out) can come to owe over it - the rest costs no ledger run (two cheap queries decide, the group of 30 with nobody refunded is free):
        the memberships whose worlds are read before and after the action."""
        if not ids:
            return []
        refunded = {m for (m,) in self.db.query(StudentRefund.membership_id).filter(StudentRefund.membership_id.in_(ids), StudentRefund.voided_at.is_(None)).all()}
        moved = {m for (m,) in self.db.query(MembershipTransfer.from_membership_id).filter(MembershipTransfer.from_membership_id.in_(ids), MembershipTransfer.voided_at.is_(None)).all()}
        return [m for m in ids if m in refunded or m in moved]

    def measure(self) -> Optional[Dict[str, Any]]:
        """AFTER the action (flushed, not committed): the world again, the block of what the action leaves above «можно вернуть» (``None`` when nothing)."""
        self.now = ri.worlds_of(self.db, self.org_id, [UUID(m) for m in self.was], transfers=True)
        self.lines = grown_lines(self.was, self.now, debt_back=self.debt_back, confirmed=self._standing_before)
        self.measured = True
        self.block = ri.issued_block(self.db, self.lines)
        return self.block

    # ---------------------------------------------------------------------------------------------- the decision
    def refuse_without_right(self) -> None:
        """A window for a role that does not hold the right to the money: it is refused without a number (the same refusal as the write) - a role that is not asked to confirm does not see the sums."""
        if self.block is not None and not self.record_only and not self.money_right:
            ri.confirm_debts(self.block, None, money_right=False, words=WORDS)

    def settle(self) -> None:
        """The write, under the locks, before the commit: the confirmation (409 with the fresh block when the list is not the one the server has NOW), the lines of the journal, the opposite lines of the debts that do not stand."""
        if self.block is not None and not self.record_only:
            try:
                ri.confirm_debts(self.block, self.confirm, money_right=self.money_right, words=WORDS)
            except OpsError:
                self.db.rollback()
                raise
        if self.block is not None:
            self._write_lines()
        self._retire()

    def around(self, action: Callable[..., Any]) -> Callable[..., Any]:
        """``action`` (a service call that commits) inside the check.  Inside a preview (``writes_rolled_back``) it only measures; otherwise the commit of the action is held back until the check is settled and then made here."""
        def run(*args: Any, **kwargs: Any) -> Any:
            if me.is_preview(self.db):
                self.start(lock=False)
                result = action(*args, **kwargs)
                self.measure()
                return result
            me.drop_after_commit(self.db)
            try:
                with ri.deadlock_as_409(self.db), (self.guard(self.db) if self.guard else nullcontext()):
                    with me.commits_held(self.db):
                        self.start()
                        result = action(*args, **kwargs)
                        self.measure()
                        self.settle()
                    self.db.commit()
            except BaseException:
                me.drop_after_commit(self.db)          # review П4: what waited for this commit is never done
                self.db.rollback()
                raise
            me.run_after_commit(self.db)          # review П4: the notices to other services go out AFTER the real commit, outside the guards and without the locks
            return result
        return run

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
            details = {"text": f"{'Долг после отметки' if self.record_only else 'Долг после исправления'}: {self.what}, {num(total)}{NBSP}сум", "what": self.what, "kind": "mark" if self.record_only else "correction",
                       "groupId": str(group_id), "studentId": rows[0]["studentId"], "membershipId": member, "total": total, "debts": [{"membershipId": member, "debt": total}], "source": self.source,
                       "actorRole": self.actor_role, **({"mark": {"lessonId": self.mark.get("lessonId"), "lessonDate": self.mark.get("lessonDate"), "before": (self.mark.get("before") or {}).get(rows[0]["studentId"]),
                                                                  "after": (self.mark.get("after") or {}).get(rows[0]["studentId"])}} if self.record_only else {}),
                       "students": [{"studentId": r["studentId"], "membershipId": member, "sourceMembershipId": r["sourceMembershipId"], "outflowId": r["outflowId"], "kind": r["kind"], "date": r["date"],
                                     "amount": r["amount"], "debt": part, **origin} for r in rows for part, origin in self._again(member, r)]}
            self.db.add(OrgMoneyAudit(org_id=UUID(str(self.org_id)), actor_id=UUID(str(self.actor_id)) if self.actor_id else None, action=DEBT_AFTER_MARK if self.record_only else DEBT_CONFIRMED,
                                      occurred_at=bc.utc_now(), details=details))

    def _again(self, member: str, row: Mapping[str, Any]) -> List[Tuple[int, Dict[str, str]]]:
        """ALGO-72 Б3-2: the sums of one row of the block with the origin of each: for the cancellation of a forgiveness the part that was confirmed BEFORE and was taken back by the forgiveness (the lines ``debt_confirmed_undone``
        of this membership and outflow, the oldest first, less what a later line already took over: ``returnOf``) comes back under the day of its first confirmation (``since``); the rest is a new confirmation of today.  Other actions: the whole row, no origin."""
        debt = int(row["debt"])
        if not self.debt_back:
            return [(debt, {})]
        outflow = row["outflowId"]
        rows = (self.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == UUID(str(self.org_id)), OrgMoneyAudit.action.in_((DEBT_CONFIRMED_UNDONE, *ri.DEBT_LINES)),
                                                      or_(OrgMoneyAudit.details["membershipId"].astext == member, OrgMoneyAudit.details["debts"].contains([{"membershipId": member}])))
                .order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id).all())
        undone: Dict[str, int] = {}
        given: Dict[str, int] = {}
        day_of: Dict[str, str] = {}
        for entry in rows:
            d = entry.details or {}
            if entry.action == DEBT_CONFIRMED_UNDONE:
                if str(d.get("outflowId")) == outflow:
                    undone[str(d.get("of"))] = undone.get(str(d.get("of")), 0) + int(d.get("debt") or 0)
                continue
            for st in d.get("students", []):
                if st.get("membershipId") == member and st.get("outflowId") == outflow:
                    day_of[str(entry.id)] = str(st.get("since") or bc.utc_to_business_date(entry.occurred_at).isoformat())
                    if st.get("returnOf"):
                        given[str(st["returnOf"])] = given.get(str(st["returnOf"]), 0) + int(st["debt"])
        out: List[Tuple[int, Dict[str, str]]] = []
        for of in sorted((o for o in undone if o in day_of), key=lambda o: (day_of[o], o)):
            take = min(debt, undone[of] - given.get(of, 0))
            if take > 0:
                out.append((take, {"since": day_of[of], "returnOf": of}))
                debt -= take
        if debt > 0:
            out.append((debt, {}))
        return out

    def _standing(self, worlds: Mapping[str, ri.MoneyWorld]) -> Dict[str, Dict[str, int]]:
        """``{membership: {line id: the part of it that still stands}}`` of the confirmed debts of the memberships of ``worlds`` (the one rule ``recalc_issued.standing``)."""
        lines = self._lines
        out: Dict[str, Dict[str, int]] = {}
        for mid, world in worlds.items():
            if mid in lines:
                out[mid] = {line.key: part for line, part in ri.standing(self.db, lines[mid], world.inp, world.debt)}
        return out

    def _retire(self) -> None:
        """The opposite line for what stood before the action and does not stand after it (the correction was taken back, the money came): the confirmed sum is not the debt of this state any more."""
        if not self._standing_before:
            return
        after = self._standing({m: w for m, w in self.now.items() if m in self._standing_before})
        lines = self._lines
        for mid, parts in self._standing_before.items():
            for line in lines.get(mid, []):
                key = line.key          # Д-1.6: the key of a PART (record | return | returnOf)
                gone = parts.get(key, 0) - after.get(mid, {}).get(key, 0)
                if gone <= 0:
                    continue
                self.db.add(OrgMoneyAudit(org_id=UUID(str(self.org_id)), actor_id=UUID(str(self.actor_id)) if self.actor_id else None, action=DEBT_CONFIRMED_UNDONE, occurred_at=bc.utc_now(), details={
                    "text": f"Долг после исправления снят: {self.what}, {num(gone)}{NBSP}сум", "what": self.what, "of": line.entry_id, "membershipId": mid, "outflowId": line.outflow_id, "part": line.return_of, "debt": gone, "before": parts.get(key, 0), "after": after.get(mid, {}).get(key, 0),
                    "studentId": (self.was.get(mid).student_id if self.was.get(mid) else None), "groupId": line.group_id or (self.was[mid].group_id if mid in self.was else None), "source": self.source}))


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


def dated(day: date) -> str:
    return day.strftime("%d.%m")

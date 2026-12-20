"""ALGO-101 «Исправить „Оплату с“» (ALGO100_101_SPEC.md section 3, PAY_FROM_THEORY.md redaction 2, B): the day a student pays from in ONE group, changed in both directions.

After a correction the rows of the base (``billing_from`` of the stay, the individual price that went with it) are the SAME as after a right adding; the account is a function of those rows, so the sums are right at once.
What people entered between the adding and the correction is named in the answer (lessons marked, a forgiveness, an opening balance, another price) and judged by the rules of the theory.

* the read: ``payFrom`` of the row of a participation (``lines``);
* the write: ``PayFromService.change`` - a probe (``dry``) and a write are ONE code, called under the locks of ``IssuedWatch`` (``pay_from_router``);
* the chain: a stay whose leaving was cancelled is ONE stay (``chain_of``): the day is shown and edited at its FIRST piece.

Words and numbers are the server's (LESSONS 143)."""
from __future__ import annotations

from dataclasses import dataclass, replace as dc_replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from uuid import UUID

from src.models.auth import (Group, GroupAttendance, GroupAudit, MembershipPriceOverride, MembershipTransfer, OrgMoneyAudit, Student, StudentGroup, StudentGroupPeriod, StudentWriteoff, User)

from . import billing_ledger as bl
from . import billing_start
from . import business_clock as bc
from . import centre_policy
from . import ledger_service as ls
from . import membership_periods as mp
from . import money_effects as me
from . import payment_status as ps
from . import payments_texts as tx
from . import pricing
from . import recalc_issued as ri
from . import start_day_common as sdc
from .money_journal_actions import PAY_FROM_CHANGED
from .ops_rules import OpsError, forbidden, not_found, short_name
from .sheet_freeze import SheetFreeze
from .start_day_common import dm, dmy, refuse

MAX_DATES_LISTED = 6
OWNER_ONLY_TEXT = "«Оплату с» с датой старше {days} дней исправляет владелец"

CHANGED_TEXT = "«Оплату с» уже изменили: теперь она {date}. Проверьте и повторите"
TRANSFER_TEXT = "«Оплата с» задана переводом из «{group}»: дату перевода не меняют"
LEFT_TEXT = "Ученик ушёл из группы: «Оплата с» не меняется"
STUDENT_ARCHIVED_TEXT = "Ученик в архиве: «Оплата с» не меняется"
GROUP_ARCHIVED_TEXT = "Группа в архиве: «Оплата с» не меняется"
FORGIVEN_TEXT = "{day} простили {amount}. Сначала отмените прощение"
FORGIVEN_MORE_TEXT = "Прощение, которое уже учтено, после исправления легло бы иначе. Сначала отмените прощение"
OPENING_TEXT = "Долг на начало учёта ({amount} на {day}) стоит не раньше этой даты: он посчитается дважды. Сначала исправьте остаток"
PRICE_TEXT = "С {day} стоит другая цена: {amount}. Сначала исправьте её"
NOOP_TEXT = "«Оплата с» уже {date}"


# ================================================================================================ the stay: its chain, its day, who set it
def undone_leaves(db: Any, org_id: Any, group_ids: Iterable[Any]) -> Dict[UUID, Set[datetime]]:
    """``{membership id: the moments of the leavings that a cancel took back}`` (the sign of a chain is the LINE of the journal, not the dates: lesson 167) - the same lines ``LedgerLoader`` reads."""
    out: Dict[UUID, Set[datetime]] = {}
    groups = set(group_ids)
    if not groups:
        return out
    for (snap,) in db.query(GroupAudit.snapshot).filter(GroupAudit.org_id == org_id, GroupAudit.group_id.in_(groups), GroupAudit.action == ls.AUDIT_LEFT):
        snap = snap or {}
        if snap.get("event") == "leave_undone" and snap.get("membership_id") and snap.get("left_at"):
            out.setdefault(UUID(str(snap["membership_id"])), set()).add(mp.naive_utc(datetime.fromisoformat(snap["left_at"])))
    return out


def chain_of(periods: Sequence[StudentGroupPeriod], undone: Set[datetime]) -> List[StudentGroupPeriod]:
    """The pieces of the LAST stay: a piece opened by the cancel of the leaving of the previous one continues it (the leaving of the same business day, taken back).  Oldest first; empty - no periods."""
    if not periods:
        return []
    start = len(periods) - 1
    while start > 0:
        prev, cur = periods[start - 1], periods[start]
        linked = prev.left_at is not None and cur.joined_at is not None and ps.business_date(prev.left_at) == ps.business_date(cur.joined_at) and mp.naive_utc(prev.left_at) in undone
        if not linked:
            break
        start -= 1
    return list(periods[start:])


def day_of(piece: StudentGroupPeriod) -> date:
    """The first day a piece is charged from (``billing_from``, else the day he joined) - ``ledger_service.first_day_of_period``, the one rule."""
    return ls.first_day_of_period(piece)


def transfer_into(transfers: Iterable[MembershipTransfer], first: StudentGroupPeriod) -> Optional[MembershipTransfer]:
    """The live transfer that OPENED the stay (its moment is the moment the first piece began)."""
    for t in transfers:
        if t.voided_at is None and first.joined_at is not None and abs((t.at - mp.naive_utc(first.joined_at)).total_seconds()) < 1:
            return t
    return None


@dataclass
class PayStay:
    """One participation as the correction sees it: the pieces of its last stay, the day it pays from, and the transfer that set the day (if one did)."""

    membership: StudentGroup
    pieces: List[StudentGroupPeriod]
    transfer: Optional[MembershipTransfer]

    @property
    def date(self) -> date:
        return day_of(self.pieces[0])

    @property
    def added(self) -> date:
        """The business day the student was written into the group (the day an individual price given with the adding begins at the latest)."""
        return ps.business_date(self.pieces[0].joined_at)


def stay_of(db: Any, membership: StudentGroup, transfers: Optional[Iterable[MembershipTransfer]] = None) -> Optional[PayStay]:
    periods = mp.periods_by_membership(db, [membership.id]).get(membership.id, [])
    if not periods:
        return None
    org_id = db.query(Group.org_id).filter(Group.id == membership.group_id).scalar() if len(periods) > 1 else None
    undone = undone_leaves(db, org_id, [membership.group_id]).get(membership.id, set()) if len(periods) > 1 else set()
    pieces = chain_of(periods, undone)
    moved = transfers if transfers is not None else db.query(MembershipTransfer).filter(MembershipTransfer.to_membership_id == membership.id, MembershipTransfer.voided_at.is_(None)).all()
    return PayStay(membership, pieces, transfer_into(moved, pieces[0]))


# ================================================================================================ the read: ``payFrom`` of the row of a participation
def lines(db: Any, entries: Sequence[Any]) -> Dict[UUID, Dict[str, Any]]:
    """``{membership id: {date, canEdit, sourceText, setText}}`` for the rows of the payments (money roles only: the rows themselves are).  Fixed number of queries whatever the number of rows."""
    if not entries:
        return {}
    ids = [e.membership.id for e in entries]
    org_id = entries[0].group.org_id
    periods = mp.periods_by_membership(db, ids)
    manys = {e.membership.id: e.membership.group_id for e in entries if len(periods.get(e.membership.id, [])) > 1}
    undone = undone_leaves(db, org_id, set(manys.values())) if manys else {}
    stays: Dict[UUID, PayStay] = {}
    for e in entries:
        pieces = chain_of(periods.get(e.membership.id, []), undone.get(e.membership.id, set()))
        if pieces:
            stays[e.membership.id] = PayStay(e.membership, pieces, transfer_into(e.transfers_in, pieces[0]))
    from_groups = {t.from_membership_id for s in stays.values() if (t := s.transfer) is not None}
    group_names = {mid: name for mid, name in db.query(StudentGroup.id, Group.name).join(Group, Group.id == StudentGroup.group_id).filter(StudentGroup.id.in_(from_groups)).all()} if from_groups else {}
    said = _set_texts(db, org_id, list(stays))
    out: Dict[UUID, Dict[str, Any]] = {}
    for e in entries:
        stay = stays.get(e.membership.id)
        if stay is None:
            continue
        open_now = bool(e.membership.is_active) and e.student.status != "archived" and e.group.status == "active"
        out[e.membership.id] = {"date": stay.date.isoformat(), "canEdit": bool(open_now and stay.transfer is None),
                                "sourceText": f"перевод из «{group_names.get(stay.transfer.from_membership_id, '')}»" if stay.transfer is not None else None,
                                "setText": said.get(e.membership.id)}
    return out


def _set_texts(db: Any, org_id: Any, membership_ids: Sequence[UUID]) -> Dict[UUID, str]:
    """«исправил Валиев Р., 20.01» - the LAST correction of a participation (one query for the page)."""
    if not membership_ids:
        return {}
    rows = (db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == org_id, OrgMoneyAudit.action == PAY_FROM_CHANGED, OrgMoneyAudit.details["membershipId"].astext.in_([str(m) for m in membership_ids]))
            .order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id).all())
    if not rows:
        return {}
    users = {u.id: u for u in db.query(User).filter(User.id.in_({r.actor_id for r in rows if r.actor_id})).all()}
    out: Dict[UUID, str] = {}
    for r in rows:
        who = short_name(users.get(r.actor_id))
        out[UUID(r.details["membershipId"])] = (f"исправил {who}, " if who else "исправлено ") + dm(bc.utc_to_business_date(r.occurred_at))
    return out


def statement_lines(db: Any, org_id: Any, membership_id: Any) -> List[Any]:
    """The lines of the statement of the family about the corrections of «Оплата с» (a reference, in no sum): «Оплата с исправлена 20.01: 18.01 → 13.01»; oldest first."""
    from .payments_schemas import StatementReference

    rows = (db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == org_id, OrgMoneyAudit.action == PAY_FROM_CHANGED, OrgMoneyAudit.details["membershipId"].astext == str(membership_id))
            .order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id).all())
    out = []
    for row in rows:
        day = bc.utc_to_business_date(row.occurred_at)
        d = row.details or {}
        out.append(StatementReference(date=day, amount=0, text=f"Оплата с исправлена {dm(day)}: {dm(date.fromisoformat(d['from']))} → {dm(date.fromisoformat(d['to']))}"))
    return out


# ================================================================================================ the words
def _dates_of(days: Sequence[date]) -> str:
    """``ср 13.01, пт 15.01``; more than six - ``12 уроков с 11.01 по 05.02``."""
    if len(days) > MAX_DATES_LISTED:
        return f"{len(days)} {tx.plural(len(days), 'урок', 'урока', 'уроков')} с {dm(days[0])} по {dm(days[-1])}"
    return ", ".join(sdc.wd(d) for d in days)


def _short_dates(days: Sequence[date]) -> str:
    """``11 и 13.01`` (one month), ``11, 13 и 15.01``; days of two months are written whole: ``30.01 и 02.02``."""
    days = sorted(days)
    if len(days) == 1:
        return dm(days[0])
    if len({(d.year, d.month) for d in days}) == 1:
        return ", ".join(str(d.day) for d in days[:-1]) + " и " + dm(days[-1])
    names = [dm(d) for d in days]
    return ", ".join(names[:-1]) + " и " + names[-1]


# ================================================================================================ the operation
@dataclass
class Plan:
    """What a correction writes: the pieces that get a new ``billing_from``, the individual price that moves with the day."""

    old: date
    new: date
    pieces: List[Tuple[StudentGroupPeriod, Optional[date]]]
    price: Optional[Tuple[MembershipPriceOverride, date]] = None          # (the row, the day it moves to)
    price_note: Optional[str] = None

    @property
    def forward(self) -> bool:
        return self.new > self.old


class PayFromService:
    """The correction of the «Оплата с» of ONE participation (a probe and a write: one code)."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self.moved: Optional[Tuple[date, date]] = None

    # ---------------------------------------------------------------------------------------------- the rows
    def _membership(self, org_id: Any, membership_id: Any, lock: bool = False) -> Tuple[StudentGroup, Student, Group]:
        try:
            mid = UUID(str(membership_id))
        except ValueError:
            raise not_found("MEMBERSHIP_NOT_FOUND", "Членство не найдено")
        query = self.db.query(StudentGroup).join(Group, Group.id == StudentGroup.group_id).filter(StudentGroup.id == mid, Group.org_id == org_id)
        membership = (query.with_for_update().populate_existing().first() if lock else query.first())
        if membership is None:
            raise not_found("MEMBERSHIP_NOT_FOUND", "Членство не найдено")
        student = self.db.query(Student).filter(Student.id == membership.student_id).first()
        group = self.db.query(Group).filter(Group.id == membership.group_id).first()
        return membership, student, group

    def lock_student(self, org_id: Any, membership_id: Any) -> None:
        """The first of the three locks of the write (student -> group -> participation): the group and the participations are taken by ``IssuedWatch.start`` after it, in its order."""
        membership, _student, _group = self._membership(org_id, membership_id)
        self.db.query(Student).filter(Student.id == membership.student_id).with_for_update(key_share=True).populate_existing().first()

    # ---------------------------------------------------------------------------------------------- the checks
    def _refuse_state(self, stay: Optional[PayStay], student: Student, group: Group) -> None:
        membership = stay.membership if stay is not None else None
        if membership is None or stay is None:
            raise refuse("PAY_FROM_LEFT", LEFT_TEXT)
        if student.status == "archived":
            raise refuse("PAY_FROM_LEFT", STUDENT_ARCHIVED_TEXT)
        if group.status != "active":
            raise refuse("PAY_FROM_LEFT", GROUP_ARCHIVED_TEXT)
        if not membership.is_active or stay.pieces[-1].left_at is not None:
            raise refuse("PAY_FROM_LEFT", LEFT_TEXT)
        if stay.transfer is not None:
            name = self.db.query(Group.name).join(StudentGroup, StudentGroup.group_id == Group.id).filter(StudentGroup.id == stay.transfer.from_membership_id).scalar() or ""
            raise refuse("PAY_FROM_TRANSFER", TRANSFER_TEXT.format(group=name))

    def _range(self, org_id: Any, stay: PayStay, typed: date, today: date) -> None:
        """The usual bounds of the day (the start of the accounting … 62 days ahead; not before the day after an earlier stay): 422 of the checks of the adding become 409 ``PAY_FROM_RANGE``."""
        try:
            billing_start.check_pay_from(typed, today, billing_start.accounting_start_of(self.db, org_id))
            billing_start.check_pay_from_after_stay(self.db, stay.membership.id, typed, ignore={p.id for p in stay.pieces})
        except OpsError as exc:
            raise refuse("PAY_FROM_RANGE", exc.message)

    def marks(self, group: Group, student_id: Any, since: date, before: date) -> List[date]:
        """The days of lessons of the stay before ``before`` with a mark «был» or «опоздал» (the lessons the stay HAS been to), oldest first."""
        if before <= since:
            return []
        rows = (self.db.query(GroupAttendance.lesson_date).filter(GroupAttendance.group_id == group.id, GroupAttendance.status.in_(("completed", "in_progress")),
                                                                  GroupAttendance.lesson_date >= since.isoformat(), GroupAttendance.lesson_date < before.isoformat(),
                                                                  GroupAttendance.records[str(student_id)].astext.in_(("present", "late"))).all())
        return sorted({date.fromisoformat(r[0]) for r in rows})

    def _check_rights(self, stay: PayStay, group: Group, typed: date, today: date, actor_role: str) -> List[date]:
        """The ten days: 7 days are counted from the EARLIEST of the old day, the new day and the first lesson he was marked to before the new day (a shift forward repeated every week would make the payment money to give back).
        Returns the marks before the new day (the words use them)."""
        since = ps.business_date(mp.present_from(stay.pieces[0].joined_at, stay.pieces[0].billing_from))
        marked = self.marks(group, stay.membership.student_id, min(since, stay.date, typed), typed)
        earliest = min([stay.date, typed] + marked[:1])
        if actor_role != "owner" and earliest < today - timedelta(days=ps.ADMIN_BACKDATE_DAYS):
            raise forbidden("BACKDATE_OWNER_ONLY", OWNER_ONLY_TEXT.format(days=ps.ADMIN_BACKDATE_DAYS))
        return marked

    def _plan(self, stay: PayStay, typed: date) -> Plan:
        """The pieces and the price.  The first piece gets the new day always; every later piece of the chain begins at the LATER of the new day and its own day of the adding (the new day when it is later, else its «Оплата с» is cleared:
        empty = the day it was added), whatever stood there - a shift to X and back leaves the rows and the sums as they were."""
        old = stay.date
        pieces: List[Tuple[StudentGroupPeriod, Optional[date]]] = [(stay.pieces[0], typed)]
        pieces += [(p, typed if typed > ps.business_date(p.joined_at) else None) for p in stay.pieces[1:]]
        plan = Plan(old, typed, pieces)
        old_place, new_place = min(old, stay.added), min(typed, stay.added)
        rows = (self.db.query(MembershipPriceOverride).filter(MembershipPriceOverride.membership_id == stay.membership.id).order_by(MembershipPriceOverride.valid_from).all())
        mine = next((r for r in rows if r.valid_from == old_place and not self._marker(r)), None)
        low, high = min(old_place, new_place, old, typed), max(old, typed)
        for row in rows:
            if row is mine or self._marker(row) or not (low <= row.valid_from <= high):
                continue
            amount = tx.money(int(row.amount)) if row.amount is not None else "цена группы"
            raise refuse("PAY_FROM_PRICE", PRICE_TEXT.format(day=dm(row.valid_from), amount=amount))
        if mine is not None and old_place != new_place:
            plan.price = (mine, new_place)
            plan.price_note = f"Личная цена {tx.money(int(mine.amount))} — тоже с {dm(new_place)}" if mine.amount is not None else None
        return plan

    @staticmethod
    def _marker(row: MembershipPriceOverride) -> bool:
        """The rows the system writes when a stay is closed or opened (``pricing.LEFT_MARKERS``): they do not travel and never refuse."""
        return row.amount is None and (row.reason or "") in pricing.LEFT_MARKERS

    def _check_opening(self, org_id: Any, stay: PayStay, typed: date, today: date) -> Optional[str]:
        """The debt of the opening balance must lie on a day that is not later than the first day of the stay (the same check as at the adding, the DEBT only): else it would be counted twice.  The note for «оплачено до»."""
        from .logica_service import OpeningRange, OpeningService

        opening = OpeningService(self.db).live(stay.membership.id)
        if opening is None:
            return None
        if opening.debt_amount and opening.debt_on:
            earlier = [day_of(p) for p in mp.periods_by_membership(self.db, [stay.membership.id]).get(stay.membership.id, []) if p.id not in {c.id for c in stay.pieces}]
            try:
                OpeningService(self.db).validate(SimpleNamespace(paid_until=None, debt_amount=int(opening.debt_amount), debt_on=opening.debt_on), first_day=min([typed] + earlier),
                                                 accounting_start=billing_start.accounting_start_of(self.db, org_id), today=today)
            except OpeningRange:
                raise refuse("PAY_FROM_OPENING", OPENING_TEXT.format(amount=tx.money(int(opening.debt_amount)), day=dm(opening.debt_on)))
        if opening.paid_until:
            return f"Остаток на начало «оплачено до {dm(opening.paid_until)}» не меняется"
        return None

    # ---------------------------------------------------------------------------------------------- the operation
    def change(self, org_id: Any, membership_id: Any, *, typed: date, expected: date, actor_id: Any, actor_role: str, dry: bool) -> Dict[str, Any]:
        """The probe (``dry``: nothing is written) and the write.  Called under the locks of ``IssuedWatch`` (a write): the participation is read again with its row locked, every refusal is judged on what is true NOW."""
        membership, student, group = self._membership(org_id, membership_id, lock=not dry)
        stay = stay_of(self.db, membership)
        self._refuse_state(stay, student, group)
        assert stay is not None
        if typed == stay.date:                                    # a repeat after an answer that was lost: nothing to do
            return {"dryRun": dry, "date": typed.isoformat(), "limitText": None, "datesText": None, "money": [], "issued": None, "savedText": NOOP_TEXT.format(date=dm(typed))}
        if expected != stay.date:
            raise refuse("PAY_FROM_CHANGED", CHANGED_TEXT.format(date=dmy(stay.date)))
        today = ps.business_today()
        self._range(org_id, stay, typed, today)
        marked = self._check_rights(stay, group, typed, today, actor_role)
        plan = self._plan(stay, typed)
        opening_note = self._check_opening(org_id, stay, typed, today)
        if dry:
            with me.writes_rolled_back(self.db):
                return self._move(org_id, stay, group, student, plan, marked, opening_note, actor_id, actor_role, dry=True)
        return self._move(org_id, stay, group, student, plan, marked, opening_note, actor_id, actor_role, dry=False)

    def _move(self, org_id: Any, stay: PayStay, group: Group, student: Student, plan: Plan, marked: List[date], opening_note: Optional[str], actor_id: Any, actor_role: str, *, dry: bool) -> Dict[str, Any]:
        mid = str(stay.membership.id)
        was = ri.worlds_of(self.db, org_id, [stay.membership.id])
        reach = max(ps.business_today(), plan.old, plan.new)          # the account is read on the day the stay is charged from at the latest: a day that has not come is judged as it will be when it has (like the price of a group, ``money_impact``)
        freeze = SheetFreeze(self.db, org_id, min(plan.old, plan.new)).start()
        self._write(stay, plan, actor_id)
        self.db.flush()
        freeze.measure()
        now = ri.worlds_of(self.db, org_id, [stay.membership.id])
        was, now = {k: self._reached(w, reach) for k, w in was.items()}, {k: self._reached(w, reach) for k, w in now.items()}
        self._refuse_forgiveness(stay, was.get(mid), now.get(mid))
        closed = freeze.closed()
        if closed is not None:
            raise sdc.sheet_refusal("PAY_FROM_SHEET", closed)
        deltas = sdc.month_deltas(was, now, ("period", "package"), begun_only=True)
        money = sdc.month_blocks(self.db, was, deltas, extra=sdc.period_shifts(self.db, was, now, deltas))
        notes = [n for n in (plan.price_note, opening_note) if n]
        if notes:
            money.append({"title": "", "rows": [], "notes": notes})
        out = {"dryRun": dry, "date": plan.new.isoformat(), "limitText": None, "datesText": self._dates_text(group, stay, plan, marked, now.get(mid), actor_role), "money": money, "issued": None,
               "savedText": f"Оплата с {dm(plan.new)}" + self._saved_sum(deltas, mid)}
        if dry:
            return out
        sums = [{"month": m.isoformat()[:7], "was": pair[mid][0], "will": pair[mid][1]} for m, pair in sorted(deltas.items()) if mid in pair]
        text = f"«Оплата с» исправлена: {dm(plan.old)} → {dm(plan.new)}" + ("; " + "; ".join(f"{tx.MONTHS_NOMINATIVE[date.fromisoformat(s['month'] + '-01').month - 1]} {tx.num(s['was'])} → {tx.num(s['will'])}{tx.NBSP}сум" for s in sums) if sums else "")
        self.db.add(OrgMoneyAudit(org_id=UUID(str(org_id)), actor_id=UUID(str(actor_id)), action=PAY_FROM_CHANGED, occurred_at=bc.utc_now(),
                                  details={"text": text, "membershipId": mid, "studentId": str(student.id), "groupId": str(group.id), "from": plan.old.isoformat(), "to": plan.new.isoformat(), "months": sums,
                                           "pieces": [str(p.id) for p, _ in plan.pieces], "price": ({"from": plan.price[0].valid_from.isoformat(), "to": plan.price[1].isoformat(), "amount": plan.price[0].amount} if plan.price else None),
                                           "actorRole": actor_role, "total": 0}))
        self.moved = (plan.old, plan.new)
        self.db.commit()
        return out

    @staticmethod
    def _saved_sum(deltas: Dict[date, Dict[str, Tuple[int, int]]], mid: str) -> str:
        """«. Сумма за январь — 492 000»: the sum that changed, when it is the sum of ONE month (more months - the window has shown them, the message names the day only)."""
        changed = [(month, pair[mid][1]) for month, pair in deltas.items() if mid in pair]
        return f". Сумма за {tx.MONTHS_NOMINATIVE[changed[0][0].month - 1]} — {tx.num(changed[0][1])}" if len(changed) == 1 else ""

    @staticmethod
    def _reached(world: ri.MoneyWorld, reach: date) -> ri.MoneyWorld:
        """The world as the account says it on ``reach``."""
        return dc_replace(world, ledger=bl.run_ledger(dc_replace(world.inp, today=reach)))

    def _write(self, stay: PayStay, plan: Plan, actor_id: Any) -> None:
        """The rows of the base: ``billing_from`` of the pieces (always: also on the day of the adding - the stay is then charged from the START of the day, the lesson of that day is in its roster; ALGO-100) and the price."""
        for piece, day in plan.pieces:
            piece.billing_from = day
        if plan.price is not None:
            row, place = plan.price
            amount, reason, old_day = row.amount, row.reason, row.valid_from
            actor = str(actor_id)
            ctx = self.db.query(Group.id, Group.org_id, Group.teacher_id).join(StudentGroup, StudentGroup.group_id == Group.id).filter(StudentGroup.id == stay.membership.id).first()
            snapshot = {"actor_id": actor, "group_id": str(ctx.id), "membership_id": str(stay.membership.id), "student_id": str(stay.membership.student_id), "row_id": str(row.id),
                        "valid_from": old_day.isoformat(), "amount": None if amount is None else int(amount), "reason": reason, "cancelled_because": "pay_from_moved"}
            self.db.delete(row)
            self.db.flush()
            pricing._add_audit(self.db, org_id=ctx.org_id, group_id=ctx.id, teacher_id=ctx.teacher_id, actor=UUID(actor), action=pricing.ACTION_MEMBERSHIP_PRICE_CANCELLED, snapshot=snapshot, at=pricing._utcnow())
            pricing.write_override(self.db, stay.membership.id, actor, amount=amount, valid_from=place, reason=reason)

    def _refuse_forgiveness(self, stay: PayStay, before: Optional[ri.MoneyWorld], after: Optional[ri.MoneyWorld]) -> None:
        """A forgiveness must not change what it is: the forgiven debt becomes money, or less is applied and the debt grows, or more is applied.  Zero debt before and after is no loss."""
        if before is None or after is None or before.ledger is None or after.ledger is None:
            return
        a, b = before.ledger, after.ledger
        if not (bl.forgiveness_became_money(a, b) or (b.written_off < a.written_off and b.debt > a.debt) or b.written_off > a.written_off):
            return
        row = (self.db.query(StudentWriteoff).filter(StudentWriteoff.membership_id == stay.membership.id, StudentWriteoff.voided_at.is_(None)).order_by(StudentWriteoff.effective_on.desc(), StudentWriteoff.created_at.desc()).first())
        if row is None:
            raise refuse("PAY_FROM_FORGIVEN", FORGIVEN_MORE_TEXT)
        raise refuse("PAY_FROM_FORGIVEN", FORGIVEN_TEXT.format(day=dm(row.effective_on), amount=tx.money(int(row.amount))))

    # ---------------------------------------------------------------------------------------------- the words
    def _roster_of(self, group: Group, days: Sequence[Tuple[date, str]]) -> Dict[Tuple[date, str], Optional[Set[str]]]:
        """``{(day, lesson id): the ids of the roster frozen at the lesson}`` (``None`` - no frozen roster: the lesson has not begun)."""
        if not days:
            return {}
        rows = self.db.query(GroupAttendance).filter(GroupAttendance.group_id == group.id, GroupAttendance.lesson_date.in_({d.isoformat() for d, _ in days}), GroupAttendance.status.in_(("completed", "in_progress"))).all()
        wanted = {(d.isoformat(), lesson) for d, lesson in days}
        out: Dict[Tuple[date, str], Optional[Set[str]]] = {}
        for row in rows:
            if (row.lesson_date, row.lesson_id or "") in wanted:
                out[(date.fromisoformat(row.lesson_date), row.lesson_id or "")] = {str(x.get("student_id")) for x in row.roster_snapshot if isinstance(x, dict) and x.get("student_id")} if isinstance(row.roster_snapshot, list) else None
        return out

    def _dates_text(self, group: Group, stay: PayStay, plan: Plan, marked: List[date], world: Optional[ri.MoneyWorld], actor_role: str) -> Optional[str]:
        first, last = (plan.new, plan.old - timedelta(days=1)) if not plan.forward else (plan.old, plan.new - timedelta(days=1))
        lessons = [(d, lesson) for d, _start, lesson in billing_start.group_lessons(self.db, group, first, last)]
        parts: List[str] = []
        if not plan.forward:
            frozen = self._roster_of(group, lessons)
            sid = str(stay.membership.student_id)
            without = [d for d, lesson in lessons if (d, lesson) in frozen and frozen[(d, lesson)] is not None and sid not in frozen[(d, lesson)]]
            added = [d for d, _ in lessons if d not in without]
            if added:
                parts.append(f"В сумму войдут уроки: {_dates_of(added)}. Их можно будет отметить.")
            if without:
                parts.append(f"{_short_dates(without)} уже " + ("отмечен" if len(without) == 1 else "отмечены") + " без этого ученика: добавьте отметку в журнале.")
        else:
            if lessons:
                parts.append(f"Не оплачиваются уроки: {_dates_of([d for d, _ in lessons])}.")
            if marked:
                n = len(marked)
                parts.append(f"На {n} {tx.plural(n, 'уроке', 'уроках', 'уроках')} до {dm(plan.new)} стоит «был» — " + ("он бесплатный." if n % 10 == 1 and n % 100 != 11 else "они бесплатные."))
        teacher = self._teacher_phrase(group, lessons, world, actor_role)
        if teacher and lessons:
            parts.append(teacher)
        return " ".join(parts) or None

    def _teacher_phrase(self, group: Group, lessons: Sequence[Tuple[date, str]], world: Optional[ri.MoneyWorld], actor_role: str) -> Optional[str]:
        """«Преподавателю за них платят» / «… не платят»: only to who sees the payroll (the owner) and only from the account AFTER the move (``lesson_cover`` and the basis of the payroll); a mix says nothing."""
        if actor_role != "owner" or world is None or world.ledger is None or not lessons:
            return None
        from .payroll_service import PayrollService

        counts: Set[bool] = set()
        for day, lesson in lessons:
            basis = PayrollService(self.db).basis_at(str(group.org_id), day.replace(day=1))
            if basis is None:
                return None
            info = world.ledger.lesson_cover(day, lesson)
            counts.add(centre_policy.lesson_counts(basis, info.paid))
        if counts == {True}:
            return "Преподавателю за " + ("него" if len(lessons) == 1 else "них") + " платят."
        if counts == {False}:
            return "Преподавателю за " + ("него" if len(lessons) == 1 else "них") + " не платят."
        return None

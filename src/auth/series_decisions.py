"""LEDGER-FREEZE В: the decisions of the centre about a NEW weekly series (a slot written down after the agreement of the periods of the students - ``schedule_composition``).

Two independent decisions per series (``lesson_series_decisions``, one row per slot, written in the very transaction that adds the slot):

* the STUDENTS: ``free`` - the new lessons cost nothing (the default of an owner); ``paid`` - every period that does not hold the slot charges its «Новые уроки» (``billing_ledger.series_pieces``), lessons from the moment of the decision;
* the TEACHER: ``include`` - the pairs «student - lesson» of the series are paid as ordinary held lessons; ``none`` - not paid; ``wait`` - nobody has decided.

``wait`` is what a teacher and an administrator without the right of money leave (and what stays when no student was touched at adding: there is no silent «не включать»).  The series that waits is in the list «ждут решения» once a pair exists.
The change of a decision: ``paid -> free`` and the payroll - any time (the month of the lessons must be open); ``free -> paid`` - only before the first lesson of the series began; the first ``wait -> paid`` at any time (the lessons before
it stay free).  The decision «платно» never makes an already handed-out refund «over the limit» (the piece does not exist in a world before the MOMENT of the decision, ``billing_ledger.series_pieces``), so it has no check of the money handed out.  Every decision is a line of the journal of money (``SERIES_DECIDED``, «Оплаты → Решения»)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy import exists, func, or_
from sqlalchemy.orm import aliased
from sqlalchemy.orm.attributes import flag_modified  # noqa: F401  (kept for the callers that edit the schedule in the same transaction)

from src.models.auth import Group, GroupAttendance, LessonSeriesDecision, MembershipTransfer, OrgMoneyAudit, OrganizationMember, StudentGroup, StudentGroupPeriod, User

from . import billing_ledger as bl
from . import business_clock as bc
from . import ledger_service as ls
from . import membership_periods
from . import payment_status as ps
from . import payments_texts as tx
from .closed_period import ClosedPeriods, assert_lesson_open
from .money_journal_actions import SERIES_DECIDED
from .ops_rules import conflict, forbidden, not_found, short_name, unprocessable
from .sheet_freeze import SheetFreeze

FREE, PAID, WAIT = "free", "paid", "wait"
INCLUDE, NONE = "include", "none"
STUDENTS_VALUES, PAYROLL_VALUES = (FREE, PAID), (INCLUDE, NONE)
MONEY_RIGHT_TEXT = "Решить по новым урокам могут владелец и администратор с доступом к деньгам"
ONLY_BEFORE_FIRST_TEXT = "Сделать уроки платными можно только до первого урока"
NOTHING_TO_DECIDE_TEXT = "Выберите, что решить: уроки для учеников или зарплата"
TITLE = "Новые уроки по расписанию — решить"
LONG_AGO = datetime(2000, 1, 1)         # «paid since always»: every lesson of the series is a candidate (the probe of the pairs)
STUDENTS_WORDS = {FREE: "ученикам бесплатно", PAID: "ученикам платно", WAIT: "ученикам: ждёт решения"}
PAYROLL_WORDS = {INCLUDE: "в зарплату включить", NONE: "в зарплату не включать", WAIT: "зарплата: ждёт решения"}


class SeriesDecisions:
    """The one place that knows the table of the decisions: adding a slot, the block «новые уроки», the list of the series that wait, the decision itself."""

    def __init__(self, svc: Any) -> None:
        self.svc = svc
        self.db = svc.db

    # ================================================================================================ the centre
    def is_monthly(self, org_id: Any, day: date) -> bool:
        """The monthly modes only (a package has no «new lessons»): the mode of payment of the centre on ``day`` is a calendar one."""
        settings = ls.load_settings(self.db, str(org_id))
        return bl.regime_at(settings.regimes, day).mode == ps.CALENDAR

    def money_right(self, org_id: Any, org_role: str) -> bool:
        from .one_off_purpose import OneOffPurpose

        return OneOffPurpose(self.svc).money_right(org_id, org_role)

    def actor_role(self, org_id: Any, actor_id: Any) -> str:
        from .one_off_purpose import OneOffPurpose

        return OneOffPurpose(self.svc).actor_role(org_id, actor_id)

    # ================================================================================================ adding a slot
    def check_request(self, org_id: Any, actor_id: Any, students: Optional[str], payroll: Optional[str]) -> Tuple[bool, str]:
        """``(who decides, the role)``: the owner and an administrator with the right of money decide; the others leave ``wait`` and may not name a decision (403 ``MONEY_RIGHT_REQUIRED``).  A value that is not one of the two is a 422."""
        if students is not None and students not in STUDENTS_VALUES:
            raise unprocessable("STUDENTS_DECISION_INVALID", "Новые уроки для учеников: «бесплатно» или «платно»")
        if payroll is not None and payroll not in PAYROLL_VALUES:
            raise unprocessable("PAYROLL_DECISION_INVALID", "Новые уроки в зарплате: «включить» или «не включать»")
        role = self.actor_role(org_id, actor_id)
        decides = role in ("owner", "admin") and self.money_right(org_id, role)
        if (students is not None or payroll is not None) and not decides:
            raise forbidden("MONEY_RIGHT_REQUIRED", MONEY_RIGHT_TEXT)
        return decides, role

    def on_add(self, org_id: Any, group: Group, lesson_id: str, actor_id: Any, *, students: Optional[str], payroll: Optional[str], decides: bool, role: str) -> Optional[Dict[str, Any]]:
        """In the transaction of the new weekly slot (the slot and its journal line are flushed, nothing is committed): the record of the decisions - ``wait`` / ``wait`` - and, when the slot touches a student (the block exists),
        the choice of whoever decides (the default: ``free`` / ``none``).  Returns the block «новые уроки» of the answer (``None``: nobody is touched)."""
        now = bc.utc_now()
        row = LessonSeriesDecision(org_id=group.org_id, group_id=group.id, lesson_id=lesson_id, students=WAIT, payroll=WAIT, added_by=_uuid(actor_id), added_at=now)
        self.db.add(row)
        self.db.flush()
        block = self.block(org_id, group, lesson_id, since=now, money=decides)
        if block is not None and decides:
            self._apply(row, students or FREE, payroll or NONE, actor_id, now)
            self._journal(org_id, group, row, actor_id, role, WAIT, WAIT, now)
        return block

    def on_add_outside_month(self, group: Group, lesson_id: str, actor_id: Any) -> None:
        """LEDGER-FREEZE Г1-г: the record of a slot that is added where there is no choice to make (a centre in packages): ``free`` / ``include`` AT ONCE, the way the migration wrote the slots of before (the old rule: nothing is charged
        for new lessons, the teacher is paid for the held ones).  NOT through ``_apply``: nobody decided - ``students_by`` / ``payroll_by`` stay empty, there is no line of the journal and no block in the answer.  A centre that goes
        over to the month later finds the record: the lessons of the slot of the package era are not «waiting»."""
        now = bc.utc_now()
        self.db.add(LessonSeriesDecision(org_id=group.org_id, group_id=group.id, lesson_id=lesson_id, students=FREE, payroll=INCLUDE, added_by=_uuid(actor_id), added_at=now, students_at=now, payroll_at=now))
        self.db.flush()

    # ================================================================================================ the block
    def block(self, org_id: Any, group: Group, lesson_id: str, *, since: datetime, money: bool) -> Optional[Dict[str, Any]]:
        """The block «новые уроки» of the probe and of the answer of a new weekly lesson (``None`` = no student of the group is touched): the dates (inside the running periods of the touched students), how many students, the price of
        a lesson (ONE number when it is the same for all, else ``pricePerStudent``), may the role decide.  It is worked out by the book itself - the series is taken as «платно» from ``since`` and the pieces of the book are read
        (no second formula); the sums only for a role that holds the money (LESSONS 151).  Д5: ``headline`` (the words of the title by the way of the centre) and ``sameDates``; Д15 / Д16 (the money only): ``calcText`` and ``paidLabel``."""
        loader = ls.LedgerLoader(self.db, str(org_id), bc.business_today(), series_assume={(group.id, lesson_id): since})
        pieces = self._pieces(loader, group, lesson_id)
        if not pieces:
            return None
        dates = sorted({d for ds, _ in pieces for d in ds})
        prices = {unit for _, rows in pieces for unit, _ in rows}
        unit = next(iter(prices)) if len(prices) == 1 else None
        out = {"dates": [d.isoformat() for d in dates], "datesText": tx.series_dates_text(dates), "students": len(pieces), "canDecide": money,
               "unitPrice": unit if money else None, "pricePerStudent": len(prices) > 1 if money else False, "studentsDefault": FREE, "payrollDefault": NONE,
               "headline": HEADLINE, "sameDates": len({tuple(ds) for ds, _ in pieces}) == 1}
        out["dayLine"] = day_line(dates, len(pieces), out["sameDates"])
        if money:
            out["calcText"] = calc_text(pieces, None)
            out["calcTextDay"] = f"{tx.WEEKDAYS[dates[0].weekday()]}: {out['calcText']}"
            out["paidLabel"] = paid_label(unit)
        return out

    @staticmethod
    def _pieces(loader: Any, group: Group, lesson_id: str) -> List[Tuple[List[date], List[Tuple[int, int]]]]:
        """``[(the dates of the lessons of the series in the piece of a student, [(the price of a lesson, the sum of the piece)])]`` - ONE entry per student the series touches in a running period, read from the pieces of the book."""
        return SeriesDecisions._pieces_of(loader, group, [lesson_id])[lesson_id]

    @staticmethod
    def _pieces_of(loader: Any, group: Group, slots: List[str]) -> Dict[str, List[Tuple[List[date], List[Tuple[int, int]]]]]:
        """``{slot: pieces}`` of several series of ONE group from ONE pass of its book."""
        found = SeriesDecisions._pieces_of_groups(loader, [(group, slots)])
        return {slot: found[(group.id, slot)] for slot in slots}

    @staticmethod
    def _pieces_of_groups(loader: Any, wanted: List[Tuple[Group, List[str]]]) -> Dict[Tuple[Any, str], List[Tuple[List[date], List[Tuple[int, int]]]]]:
        """``{(group id, slot): pieces}`` of the series of SEVERAL groups from ONE pass of ONE loader (the groups are not linked by a transfer - ``_batches``; the assumptions of the loader are registered before the read)."""
        slots_of = {group.id: slots for group, slots in wanted}
        out: Dict[Tuple[Any, str], List[Tuple[List[date], List[Tuple[int, int]]]]] = {(group.id, slot): [] for group, slots in wanted for slot in slots}
        for entry in loader.run(loader.select(group_ids=list(slots_of), scope="tracked")):
            gid = entry.group.id
            for slot in slots_of.get(gid, ()):
                mine = [(s, [i for i, of in enumerate(s.of_series) if of == slot]) for s in entry.ledger.segments if s.kind == "series"]
                mine = [(s, idx) for s, idx in mine if idx]
                if mine:
                    out[(gid, slot)].append((sorted(s.days[i] for s, idx in mine for i in idx), [(s.price.amount, s.amount) for s, _ in mine]))
        return out

    def _batches(self, org_id: Any, group_ids: List[Any]) -> List[List[Any]]:
        """READY1-FIX-B 3.4: the groups that may share ONE loader.  A transfer links two groups (and, through the next transfer, a third): the loader reads the linked memberships and the assumption of a series of one group would be
        applied to the other (``ledger_service.series_rows``), so the groups of one linked set are never in the same batch - the i-th group of every set goes to the i-th batch (a set of one group: always the first).  The links are read in ONE query."""
        parent: Dict[Any, Any] = {}

        def root(x: Any) -> Any:
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        src, dst = aliased(StudentGroup), aliased(StudentGroup)
        for a, b in (self.db.query(src.group_id, dst.group_id).select_from(MembershipTransfer).join(src, src.id == MembershipTransfer.from_membership_id)
                     .join(dst, dst.id == MembershipTransfer.to_membership_id).filter(MembershipTransfer.org_id == org_id).distinct()):
            parent[root(a)] = root(b)
        batches: List[List[Any]] = []
        seen: Dict[Any, int] = {}
        for gid in group_ids:
            r = root(gid)
            n = seen.get(r, 0)
            seen[r] = n + 1
            if n == len(batches):
                batches.append([])
            batches[n].append(gid)
        return batches

    def pairs_of_group(self, org_id: Any, group: Group, slots: List[str]) -> Dict[str, Tuple[int, List[date]]]:
        """The pairs «student - lesson» of the series ``slots`` of ``group`` (the lesson is OUTSIDE the composition of the period of the student - the very predicate of the payroll, ``bl.outside_composition``): ``{slot id: (how many
        students, the dates)}`` for the slots that have a pair.  ONE pass of the book of the whole group for all its slots (every one is read as «платно» since always).  The lessons are looked for in the periods the book itself has
        (no window of a fixed number of days: a pause of up to a year lengthens a period of «свой месяц»): the regular lessons of the slot, the copies of a move and the make-ups of it that the centre did not cancel."""
        found = self.pairs_of_groups(org_id, [(group, slots)])
        return {slot: pair for (_gid, slot), pair in found.items()}

    def pairs_of_groups(self, org_id: Any, wanted: List[Tuple[Group, List[str]]]) -> Dict[Tuple[Any, str], Tuple[int, List[date]]]:
        """``pairs_of_group`` of SEVERAL groups: ``{(group id, slot): (students, dates)}``.  The groups that no transfer links share ONE loader (the assumptions of all of them are given to it BEFORE the read); the linked ones are read one by one
        (``_batches``): the result of every group is the one it has read by itself."""
        by_id = {group.id: (group, slots) for group, slots in wanted}
        out: Dict[Tuple[Any, str], Tuple[int, List[date]]] = {}
        for batch in self._batches(org_id, list(by_id)):
            loader = ls.LedgerLoader(self.db, str(org_id), bc.business_today(), series_assume={(gid, slot): LONG_AGO for gid in batch for slot in by_id[gid][1]})
            students: Dict[Tuple[Any, str], set] = {(gid, slot): set() for gid in batch for slot in by_id[gid][1]}
            found: Dict[Tuple[Any, str], set] = {key: set() for key in students}
            for entry in loader.run(loader.select(group_ids=batch, scope="all")):
                gid = entry.group.id
                if gid not in by_id or gid not in batch:
                    continue
                group = by_id[gid][0]
                for seg in entry.ledger.segments:
                    if seg.kind != "period" or not seg.days:
                        continue
                    inside = set(seg.days)
                    for lesson in loader.series_lessons(group, min(seg.days), max(seg.days)):
                        key = (gid, lesson.series_id)
                        if key in students and lesson.day in inside and bl.outside_composition(seg, lesson.series_id):
                            students[key].add(entry.membership.id)
                            found[key].add(lesson.day)
            out.update({key: (len(students[key]), sorted(found[key])) for key in students if students[key]})
        return out

    # ================================================================================================ the list «ждут решения»
    def _waiting(self, org_id: Any) -> List[Tuple[LessonSeriesDecision, Group, int, List[date]]]:
        """Д1: ``[(record, group, the number of students, the dates)]`` of the series that wait (the students or the payroll not decided) and have at least one pair «student - new lesson» - THE ONE selection of the list of the decisions
        and of the badge of «Замены» (the badge asks the count only: it builds no item).  A series of a group in any status.  The records are narrowed in SQL to those of groups that have a stay that WAS GOING at the moment of the record
        (a stay of the group BEGAN before the record: only then a period of a student has the slot outside its composition, А1.1; a student who came back after the record keeps the agreement of his EARLIEST stay - the stay that
        went on at the record would drop him, so the condition is not «went on»); the others of ONE group are read by ONE pass of its book, a group with no such record is not read."""
        went_on = (exists().where(StudentGroup.group_id == LessonSeriesDecision.group_id, StudentGroupPeriod.membership_id == StudentGroup.id, StudentGroupPeriod.joined_at < LessonSeriesDecision.added_at).correlate(LessonSeriesDecision))
        rows = (self.db.query(LessonSeriesDecision, Group).join(Group, Group.id == LessonSeriesDecision.group_id)
                .filter(LessonSeriesDecision.org_id == org_id, or_(LessonSeriesDecision.students == WAIT, LessonSeriesDecision.payroll == WAIT), LessonSeriesDecision.added_at.isnot(None), went_on)
                .order_by(LessonSeriesDecision.added_at, LessonSeriesDecision.id).all())
        by_group: Dict[Any, List[LessonSeriesDecision]] = {}
        groups: Dict[Any, Group] = {}
        for row, group in rows:
            by_group.setdefault(group.id, []).append(row)
            groups[group.id] = group
        found = self.pairs_of_groups(org_id, [(groups[gid], [r.lesson_id for r in mine]) for gid, mine in by_group.items()])
        shown = [(row, groups[row.group_id], *found[(row.group_id, row.lesson_id)]) for rows_of in by_group.values() for row in rows_of if (row.group_id, row.lesson_id) in found]
        shown.sort(key=lambda x: (x[0].added_at, str(x[0].id)))
        return shown

    def pending(self, org_id: Any, *, money: bool = False) -> List[Dict[str, Any]]:
        """The series that wait (the students or the payroll not decided) and have at least one pair «student - new lesson»: the items of the list of the decisions (the kind ``series``), next to the additional lessons.  A series of a group in
        any status (an archived group too: its held lessons stop the sheet all the same).  The list is read, nothing is written; it costs the same for any number of records that have no pair: a record whose group had no stay that began before the record
        (a pair is possible only in a period whose agreement is earlier than the slot, А1.1; the closed stays are counted) does not touch the book, and the others of ONE group are read by ONE pass of its book."""
        shown = self._waiting(org_id)
        if not shown:
            return []
        users = {u.id: u for u in self.db.query(User).filter(User.id.in_({r.added_by for r, *_ in shown if r.added_by})).all()}
        roles = {m.user_id: m.org_role for m in self.db.query(OrganizationMember).filter(OrganizationMember.org_id == org_id, OrganizationMember.user_id.in_([r.added_by for r, *_ in shown if r.added_by])).all()}
        items = []
        now = bc.utc_now()
        pieces = self._cards_pieces(org_id, shown, now)
        for row, group, count, dates in shown:
            card = self._card_calc(org_id, group, row, dates, now, money, pieces.get((group.id, row.lesson_id)))
            count = card.pop("students", count)          # the number of the students the decision touches NOW (running stays): ONE number for the title and the calculation; the dates of the title stay the dates of the pairs
            card.pop("dates", None)
            slot = next((s for s in (group.schedule or []) if isinstance(s, dict) and self.svc._lesson_id_for_slot(group, s) == row.lesson_id), {})
            author = users.get(row.added_by)
            items.append({
                "kind": "series", "lessonId": row.lesson_id, "groupId": str(group.id), "groupName": group.name, "lessonDate": dates[0].isoformat(), "startTime": slot.get("startTime"), "endTime": slot.get("endTime"),
                "purpose": "series", "title": TITLE, "teacher": None, "dates": [d.isoformat() for d in dates], "datesText": tx.series_dates_text(dates), "studentsPresent": 0, "studentsTotal": count,
                "createdBy": {"id": str(row.added_by), "name": short_name(author), "role": roles.get(row.added_by)} if row.added_by else None, "cardLine": card_line(short_name(author), row.added_at, count), "addedAt": row.added_at.isoformat() if row.added_at else None,
                "studentsDecision": row.students, "payrollDecision": row.payroll, **card})
        return items

    def _actual_block(self, org_id: Any, group: Group, row: LessonSeriesDecision, now: datetime) -> Optional[Dict[str, Any]]:
        """Д4: the ACTUAL block after a decision (the screen shows the result from it): what is charged now - a decision «платно» pressed after the first lesson began charges less than the card showed; ``None`` for «бесплатно» (nothing is charged)
        and when no student is touched.  Only for the money role (the decision is theirs)."""
        card = self._card_calc(org_id, group, row, [], now, True)
        if "calcText" not in card:
            return None
        return {"dates": [d.isoformat() for d in card["dates"]], "datesText": tx.series_dates_text(card["dates"]), "students": card["students"], "canMakePaid": card["canMakePaid"], "calcText": card["calcText"], "paidLabel": card["paidLabel"]}

    def _cards_pieces(self, org_id: Any, shown: List[Tuple[LessonSeriesDecision, Group, int, List[date]]], now: datetime) -> Dict[Tuple[Any, str], List[Tuple[List[date], List[Tuple[int, int]]]]]:
        """The pieces of the book for the cards of the list, ONE pass of the book of a group for the series that wait («если платно сейчас», all of them assumed paid from ``now``) and one for the series already decided «платно» (what is
        really charged): the cost of the list grows with the groups, not with the series."""
        out: Dict[Tuple[Any, str], List[Tuple[List[date], List[Tuple[int, int]]]]] = {}
        kinds: Dict[bool, Dict[Any, List[LessonSeriesDecision]]] = {}
        groups: Dict[Any, Group] = {}
        for row, group, _count, _dates in shown:
            if row.students != FREE:
                kinds.setdefault(row.students == PAID, {}).setdefault(group.id, []).append(row)
                groups[group.id] = group
        for is_paid, by_group in kinds.items():          # one kind of assumption per loader (none for the decided ones, «from now» for the waiting ones)
            for batch in self._batches(org_id, list(by_group)):
                loader = ls.LedgerLoader(self.db, str(org_id), bc.business_today(), **({} if is_paid else {"series_assume": {(gid, r.lesson_id): now for gid in batch for r in by_group[gid]}}))
                out.update(self._pieces_of_groups(loader, [(groups[gid], [r.lesson_id for r in by_group[gid]]) for gid in batch]))
        return out

    def _card_calc(self, org_id: Any, group: Group, row: LessonSeriesDecision, pair_dates: List[date], now: datetime, money: bool, pieces: Optional[List[Tuple[List[date], List[Tuple[int, int]]]]] = None) -> Dict[str, Any]:
        """Д4: what the card of a series says besides who and when - the calculation of the SERVER (the screen repeats no rule and adds no sum): ``dates`` (when the lessons of the series go in the running periods of the students, not the dates of the
        queue), ``students`` (those the decision touches NOW: one number for the title and the calculation), ``canMakePaid`` (may «платно» still be chosen: the rule of the first lesson is the server's) and, for a role with the money, ``calcText`` and
        ``paidLabel``.  The students are not decided («ждёт»): the calculation «если платно сейчас» (the book with the series taken as paid from this moment: the lessons that have already begun are free, the line says so); decided «платно»
        (only the payroll waits): what is really charged; «бесплатно»: no calculation."""
        began = row.students == FREE and self._first_lesson_began(org_id, group, row.lesson_id, now)
        out: Dict[str, Any] = {"canMakePaid": row.students != PAID and not began}
        if row.students == FREE:
            return out
        paid = row.students == PAID
        if pieces is None:
            loader = ls.LedgerLoader(self.db, str(org_id), bc.business_today(), **({} if paid else {"series_assume": {(group.id, row.lesson_id): now}}))
            pieces = self._pieces(loader, group, row.lesson_id)
        if not pieces:
            return out
        dates = sorted({d for ds, _ in pieces for d in ds})
        out.update(dates=dates, students=len(pieces))
        if money:
            unit = next(iter({u for _, rows in pieces for u, _ in rows})) if len({u for _, rows in pieces for u, _ in rows}) == 1 else None
            out["calcText"] = calc_text(pieces, "Начислено" if paid else "Если платно", past=any(d not in set(dates) for d in pair_dates))
            out["paidLabel"] = paid_label(unit)
        return out

    def waiting_count(self, org_id: Any) -> int:
        """Д1: the number of the series that wait and have a pair - the badge of «Замены» (``LessonSubstitutions.summary``); it builds no item (no name, no role) and reads one book per group that may have a pair."""
        return len(self._waiting(org_id))

    # ================================================================================================ the decision
    def decide(self, org_id: Any, actor_id: Any, actor_role: str, group_id: Any, lesson_id: str, *, students: Optional[str], payroll: Optional[str], dry_run: bool = False) -> Dict[str, Any]:
        """«Решить» by ONE record per series: the students and / or the payroll.  Under the lock of the group (two administrators never both decide); the owner or an administrator with the right of money (read under the
        lock).  ``dry_run``: everything runs, the answer carries what would change and nothing is written.  The first ``wait -> paid`` of a student who has left with money handed out has no check of the money handed out (see the head of the file)."""
        if actor_role not in ("owner", "admin"):
            raise forbidden("DECISION_FORBIDDEN", MONEY_RIGHT_TEXT)
        if students is None and payroll is None:
            raise unprocessable("NOTHING_TO_DECIDE", NOTHING_TO_DECIDE_TEXT)
        if students is not None and students not in STUDENTS_VALUES:
            raise unprocessable("STUDENTS_DECISION_INVALID", "Новые уроки для учеников: «бесплатно» или «платно»")
        if payroll is not None and payroll not in PAYROLL_VALUES:
            raise unprocessable("PAYROLL_DECISION_INVALID", "Новые уроки в зарплате: «включить» или «не включать»")
        try:
            wanted = _uuid(group_id)
        except ValueError:          # a code that is not a code is a group that is not there (404), not a server error
            wanted = None
        group = self.db.query(Group).filter(Group.id == wanted, Group.org_id == org_id).with_for_update(key_share=True).populate_existing().first() if wanted is not None else None
        if group is None:
            raise not_found("GROUP_NOT_FOUND", "Группа не найдена")
        if not self.money_right(org_id, actor_role):
            raise forbidden("MONEY_RIGHT_REQUIRED", MONEY_RIGHT_TEXT)
        row = self.db.query(LessonSeriesDecision).filter(LessonSeriesDecision.group_id == group.id, LessonSeriesDecision.lesson_id == lesson_id).with_for_update().populate_existing().first()
        if row is None:             # a slot that stands in the schedule and has no record (written by a way that does not make one): it waits, and the decision is possible all the same
            if not any(isinstance(slot, dict) and self.svc._lesson_id_for_slot(group, slot) == lesson_id for slot in (group.schedule or [])):
                raise not_found("SERIES_NOT_FOUND", "Урока в расписании группы нет")
            row = LessonSeriesDecision(org_id=group.org_id, group_id=group.id, lesson_id=lesson_id, students=WAIT, payroll=WAIT, added_by=_uuid(actor_id), added_at=bc.utc_now())
            self.db.add(row)
            self.db.flush()
        before_students, before_payroll = row.students, row.payroll
        now = bc.utc_now()
        if students is not None and students != row.students:
            if row.students == FREE and students == PAID and self._first_lesson_began(org_id, group, lesson_id, now):
                raise conflict("SERIES_ONLY_BEFORE_FIRST_LESSON", ONLY_BEFORE_FIRST_TEXT)
        if payroll is not None and payroll != row.payroll:
            self._assert_months_open(group, lesson_id, actor_id)
        changed = (students is not None and students != row.students) or (payroll is not None and payroll != row.payroll)
        if changed:
            freeze = SheetFreeze(self.db, org_id, self._first_day(group, lesson_id)).start() if students is not None and students != row.students else None      # review П3: the decision for the students moves the money of the periods (a piece «Новые уроки» appears or goes, the money goes to other lessons) -> the saved sheets are measured from the month of the first lesson of the series
            self._apply(row, students if students is not None else None, payroll if payroll is not None else None, actor_id, now)
            self._journal(org_id, group, row, actor_id, actor_role, before_students, before_payroll, now)
            self.db.flush()
            if freeze is not None:
                freeze.measure()
                closed = freeze.closed()
                if closed is not None:          # a saved sheet of a CLOSED month moved: the same refusal as the price (the order: before any check of the money handed out)
                    raise ClosedPeriods.of(self.db, org_id).month_conflict(closed, actor_id)
        if changed and not dry_run:          # Д-2а 2.4: the decision «бесплатно» lowers what the accounts owe - the records that stood on money handed out may not act any more
            from . import issued_check

            issued_check.retire(self.db, org_id, groups=[group.id], actor_id=actor_id, what="решение по новым урокам", source={"kind": "series_decision", "groupId": str(group.id), "lessonId": lesson_id})
        answer = {"groupId": str(group.id), "lessonId": lesson_id, "students": row.students, "payroll": row.payroll, "changed": changed, "dryRun": dry_run,
                  "text": _decision_text(row.students, row.payroll), "newLessons": self._actual_block(org_id, group, row, now)}
        if dry_run:
            self.db.rollback()
        else:
            self.db.commit()
        return answer

    @staticmethod
    def _apply(row: LessonSeriesDecision, students: Optional[str], payroll: Optional[str], actor_id: Any, now: datetime) -> None:
        if students is not None and students != row.students:
            row.students, row.students_by, row.students_at = students, _uuid(actor_id), now
        elif students is not None and row.students_at is None:
            row.students_by, row.students_at = _uuid(actor_id), now
        if payroll is not None and payroll != row.payroll:
            row.payroll, row.payroll_by, row.payroll_at = payroll, _uuid(actor_id), now

    def _first_day(self, group: Group, lesson_id: str) -> Optional[date]:
        """The day the series begins (the ``validFrom`` of its slot): the first month whose saved sheets a decision for the students can move.  T5: the slot is no more in the schedule (or has no day) - ``None``: the whole book is measured
        («today» would leave the past months unmeasured)."""
        slot = next((s for s in (group.schedule or []) if isinstance(s, dict) and self.svc._lesson_id_for_slot(group, s) == lesson_id), None)
        return date.fromisoformat(slot["validFrom"]) if slot is not None and isinstance(slot.get("validFrom"), str) and len(slot["validFrom"]) == 10 else None

    def _first_lesson_began(self, org_id: Any, group: Group, lesson_id: str, now: datetime) -> bool:
        """Has the FIRST lesson of the series begun (by the schedule, as of ``now``)?  The first lesson is the first regular lesson of the slot (its ``validFrom``, the day of the week of the slot); a lesson the centre cancelled is no lesson."""
        slot = next((s for s in (group.schedule or []) if isinstance(s, dict) and self.svc._lesson_id_for_slot(group, s) == lesson_id), None)
        if slot is None:
            return False
        today = bc.business_today()
        loader = ls.LedgerLoader(self.db, str(org_id), today)
        first = date.fromisoformat(slot["validFrom"]) if isinstance(slot.get("validFrom"), str) and len(slot["validFrom"]) == 10 else today
        cancelled = {(d, lid or "") for d, lid in self.db.query(GroupAttendance.lesson_date, GroupAttendance.lesson_id).filter(
            GroupAttendance.org_id == org_id, GroupAttendance.group_id == group.id, GroupAttendance.status == "cancelled", GroupAttendance.lesson_id == lesson_id)}
        for item in loader._occurrences(group, first, max(first, today)):
            if item["id"] == lesson_id and not item.get("isOneOff") and (item["occurrenceDate"], lesson_id) not in cancelled:
                start = ls._start_of(item)
                return start is not None and start <= now
        return False

    def _assert_months_open(self, group: Group, lesson_id: str, actor_id: Any = None) -> None:
        """The decision of the payroll touches the pay of the teachers of the held lessons of the series: a month that a saved sheet has closed is refused (409 ``PERIOD_CLOSED``, review П5: the refusal of a change of the money rules, like the price)."""
        rows = self.db.query(GroupAttendance).filter(GroupAttendance.org_id == group.org_id, GroupAttendance.group_id == group.id, GroupAttendance.status == "completed", GroupAttendance.lesson_id == lesson_id).all()
        loader = ls.LedgerLoader(self.db, str(group.org_id), bc.business_today())
        copies = loader._copies_of_slots(group, {lesson_id})
        if copies:
            rows += self.db.query(GroupAttendance).filter(GroupAttendance.org_id == group.org_id, GroupAttendance.group_id == group.id, GroupAttendance.status == "completed", GroupAttendance.lesson_id.in_(list(copies))).all()
        for att in rows:
            assert_lesson_open(self.db, group, att, change_by=actor_id or False)

    def _journal(self, org_id: Any, group: Group, row: LessonSeriesDecision, actor_id: Any, role: str, before_students: str, before_payroll: str, now: datetime) -> None:
        """The line of the journal of money for EVERY decision (who, when, what from what): «Оплаты → Решения» reads it."""
        text = f"Новые уроки по расписанию: {_decision_text(row.students, row.payroll)}"          # review П6: the group is the column of the row, not the words of the line
        self.db.add(OrgMoneyAudit(org_id=_uuid(org_id), actor_id=_uuid(actor_id) if actor_id else None, action=SERIES_DECIDED, occurred_at=now, details={
            "text": text, "groupId": str(group.id), "lessonId": row.lesson_id, "actorRole": role, "students": {"from": before_students, "to": row.students}, "payroll": {"from": before_payroll, "to": row.payroll}, "total": 0}))


HEADLINE = "Этим ученикам месяц уже начислен — новые уроки в него не вошли"


def students_word(count: int) -> str:
    """«1 ученик», «2 ученика», «5 учеников» (nominative, a no-break space inside)."""
    return f"{count}{tx.NBSP}{tx.plural(count, 'ученик', 'ученика', 'учеников')}"


def students_dative(count: int) -> str:
    """«1 ученику», «21 ученику», else «6 ученикам» (the dative: «… месяц уже начислен»)."""
    return f"{count}{tx.NBSP}{'ученику' if count % 10 == 1 and count % 100 != 11 else 'ученикам'}"


def day_line(dates: List[date], students: int, same_dates: bool) -> str:
    """T1: the line under the title of the block: «ср 18.11, ср 25.11 — 6 учеников» (the dates are the same) / «6 учеников — даты у них разные»."""
    nb = tx.NBSP
    return f"{tx.series_dates_text(dates)}{nb}— {students_word(students)}" if same_dates else f"{students_word(students)}{nb}— даты у них разные"


def card_line(author: Optional[str], added_at: Optional[datetime], students: int) -> Optional[str]:
    """T2: the line of the card of a series: «Автор: Рахимова Д., 14.11 · 6 ученикам месяц уже начислен» (the day is the day of Tashkent, not UTC; no student - only the author; no author - only the second part; neither - ``None``)."""
    who = None
    if author:
        who = f"Автор: {author}" + (f", {tx.ddmm(bc.utc_to_business_date(added_at))}" if added_at else "")
    touched = f"{students_dative(students)} месяц уже начислен" if students > 0 else None
    return " · ".join(x for x in (who, touched) if x) or None


def calc_text(pieces: List[Tuple[List[date], List[Tuple[int, int]]]], head: Optional[str], past: bool = False) -> str:
    """Д4 / Д15: THE line of the calculation of a series in the words of the server (the money only): one number of lessons and one price for all - «Если платно: 2 урока × 100 000 = 200 000 сум с ученика»; else
    «Если платно: всего 400 000 сум у 2 учеников».  ``head`` is the state («Если платно» - not decided yet, «Начислено» - decided); ``past``: lessons that have already begun are free, and the line says so."""
    nb = tx.NBSP
    lead = f"{head}: " if head else ""
    shapes = {(len(ds), tuple(sorted({u for u, _ in rows}))) for ds, rows in pieces}
    total = sum(amount for _, rows in pieces for _, amount in rows)
    if len(shapes) == 1 and len(next(iter(shapes))[1]) == 1:
        lessons, (unit,) = next(iter(shapes))
        text = f"{lead}{lessons}{nb}{tx.plural(lessons, 'урок', 'урока', 'уроков')} × {tx.num(unit)} = {tx.num(lessons * unit)}{nb}сум с ученика"
    else:
        text = f"{lead}всего {tx.num(total)}{nb}сум у {len(pieces)}{nb}{tx.genitive_students(len(pieces))}"
    return text + ("." + " Прошедшие уроки бесплатны." if past else "")


def paid_label(unit: Optional[int]) -> str:
    """Д16: the label of the tile «Платно»: «Платно — 100 000 за урок» (the price of a lesson); when it differs by student - «Платно»."""
    nb = tx.NBSP
    return "Платно" if unit is None else f"Платно{nb}— {tx.num(unit)}{nb}за{nb}урок"


def _decision_text(students: str, payroll: str) -> str:
    return f"{STUDENTS_WORDS[students]}, {PAYROLL_WORDS[payroll]}"


def _uuid(value: Any) -> Optional[UUID]:
    if value is None:
        return None
    return value if isinstance(value, UUID) else UUID(str(value))

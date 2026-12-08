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
from sqlalchemy.orm.attributes import flag_modified  # noqa: F401  (kept for the callers that edit the schedule in the same transaction)

from src.models.auth import Group, GroupAttendance, LessonSeriesDecision, OrgMoneyAudit, OrganizationMember, StudentGroup, StudentGroupPeriod, User

from . import billing_ledger as bl
from . import business_clock as bc
from . import ledger_service as ls
from . import membership_periods
from . import payment_status as ps
from . import payments_texts as tx
from .closed_period import assert_lesson_open
from .money_journal_actions import SERIES_DECIDED
from .ops_rules import conflict, forbidden, not_found, short_name, unprocessable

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
        (no second formula); the sums only for a role that holds the money (LESSONS 151)."""
        loader = ls.LedgerLoader(self.db, str(org_id), bc.business_today(), series_assume={(group.id, lesson_id): since})
        dates: set = set()
        prices: set = set()
        touched = 0
        for entry in loader.run(loader.select(group_id=group.id, scope="tracked")):
            mine = [(s, [i for i, slot in enumerate(s.of_series) if slot == lesson_id]) for s in entry.ledger.segments if s.kind == "series"]
            mine = [(s, idx) for s, idx in mine if idx]
            if not mine:
                continue
            touched += 1
            for s, idx in mine:
                dates |= {s.days[i] for i in idx}
                prices.add(s.price.amount)
        if not touched:
            return None
        ordered = sorted(dates)
        return {"dates": [d.isoformat() for d in ordered], "datesText": tx.series_dates_text(ordered), "students": touched, "canDecide": money,
                "unitPrice": (next(iter(prices)) if len(prices) == 1 else None) if money else None, "pricePerStudent": len(prices) > 1 if money else False,
                "studentsDefault": FREE, "payrollDefault": NONE}

    def pairs_of_group(self, org_id: Any, group: Group, slots: List[str]) -> Dict[str, Tuple[int, List[date]]]:
        """The pairs «student - lesson» of the series ``slots`` of ``group`` (the lesson is OUTSIDE the composition of the period of the student - the very predicate of the payroll, ``bl.outside_composition``): ``{slot id: (how many
        students, the dates)}`` for the slots that have a pair.  ONE pass of the book of the whole group for all its slots (every one is read as «платно» since always).  The lessons are looked for in the periods the book itself has
        (no window of a fixed number of days: a pause of up to a year lengthens a period of «свой месяц»): the regular lessons of the slot, the copies of a move and the make-ups of it that the centre did not cancel."""
        loader = ls.LedgerLoader(self.db, str(org_id), bc.business_today(), series_assume={(group.id, slot): LONG_AGO for slot in slots})
        students: Dict[str, set] = {slot: set() for slot in slots}
        found: Dict[str, set] = {slot: set() for slot in slots}
        for entry in loader.run(loader.select(group_id=group.id, scope="all")):
            for seg in entry.ledger.segments:
                if seg.kind != "period" or not seg.days:
                    continue
                inside = set(seg.days)
                for lesson in loader.series_lessons(group, min(seg.days), max(seg.days)):
                    if lesson.series_id in students and lesson.day in inside and bl.outside_composition(seg, lesson.series_id):
                        students[lesson.series_id].add(entry.membership.id)
                        found[lesson.series_id].add(lesson.day)
        return {slot: (len(students[slot]), sorted(found[slot])) for slot in slots if students[slot]}

    # ================================================================================================ the list «ждут решения»
    def _waiting(self, org_id: Any) -> List[Tuple[LessonSeriesDecision, Group, int, List[date]]]:
        """Д1: ``[(record, group, the number of students, the dates)]`` of the series that wait (the students or the payroll not decided) and have at least one pair «student - new lesson» - THE ONE selection of the list of the decisions
        and of the badge of «Замены» (the badge asks the count only: it builds no item).  A series of a group in any status.  The records are narrowed in SQL to those of groups that have a stay that WAS GOING at the moment of the record
        (``joined_at < added_at`` and the stay ended later or is open): only for them a period has the slot outside its composition (А1.1); the others of ONE group are read by ONE pass of its book, a group with no such record is not read."""
        went_on = (exists().where(StudentGroup.group_id == LessonSeriesDecision.group_id, StudentGroupPeriod.membership_id == StudentGroup.id, StudentGroupPeriod.joined_at < LessonSeriesDecision.added_at,
                                  or_(StudentGroupPeriod.left_at.is_(None), StudentGroupPeriod.left_at > LessonSeriesDecision.added_at)).correlate(LessonSeriesDecision))
        rows = (self.db.query(LessonSeriesDecision, Group).join(Group, Group.id == LessonSeriesDecision.group_id)
                .filter(LessonSeriesDecision.org_id == org_id, or_(LessonSeriesDecision.students == WAIT, LessonSeriesDecision.payroll == WAIT), LessonSeriesDecision.added_at.isnot(None), went_on)
                .order_by(LessonSeriesDecision.added_at, LessonSeriesDecision.id).all())
        by_group: Dict[Any, List[LessonSeriesDecision]] = {}
        groups: Dict[Any, Group] = {}
        for row, group in rows:
            by_group.setdefault(group.id, []).append(row)
            groups[group.id] = group
        found: Dict[Tuple[Any, str], Tuple[int, List[date]]] = {}
        for gid, mine in by_group.items():
            found.update({(gid, slot): pair for slot, pair in self.pairs_of_group(org_id, groups[gid], [r.lesson_id for r in mine]).items()})
        shown = [(row, groups[row.group_id], *found[(row.group_id, row.lesson_id)]) for rows_of in by_group.values() for row in rows_of if (row.group_id, row.lesson_id) in found]
        shown.sort(key=lambda x: (x[0].added_at, str(x[0].id)))
        return shown

    def pending(self, org_id: Any) -> List[Dict[str, Any]]:
        """The series that wait (the students or the payroll not decided) and have at least one pair «student - new lesson»: the items of the list of the decisions (the kind ``series``), next to the additional lessons.  A series of a group in
        any status (an archived group too: its held lessons stop the sheet all the same).  The list is read, nothing is written; it costs the same for any number of records that have no pair: a record whose group had no stay that began before the record
        (a pair is possible only in a period whose agreement is earlier than the slot, А1.1; the closed stays are counted) does not touch the book, and the others of ONE group are read by ONE pass of its book."""
        shown = self._waiting(org_id)
        if not shown:
            return []
        users = {u.id: u for u in self.db.query(User).filter(User.id.in_({r.added_by for r, *_ in shown if r.added_by})).all()}
        roles = {m.user_id: m.org_role for m in self.db.query(OrganizationMember).filter(OrganizationMember.org_id == org_id, OrganizationMember.user_id.in_([r.added_by for r, *_ in shown if r.added_by])).all()}
        items = []
        for row, group, count, dates in shown:
            slot = next((s for s in (group.schedule or []) if isinstance(s, dict) and self.svc._lesson_id_for_slot(group, s) == row.lesson_id), {})
            author = users.get(row.added_by)
            items.append({
                "kind": "series", "lessonId": row.lesson_id, "groupId": str(group.id), "groupName": group.name, "lessonDate": dates[0].isoformat(), "startTime": slot.get("startTime"), "endTime": slot.get("endTime"),
                "purpose": "series", "title": TITLE, "teacher": None, "dates": [d.isoformat() for d in dates], "datesText": tx.series_dates_text(dates), "studentsPresent": 0, "studentsTotal": count,
                "createdBy": {"id": str(row.added_by), "name": short_name(author), "role": roles.get(row.added_by)} if row.added_by else None, "addedAt": row.added_at.isoformat() if row.added_at else None,
                "studentsDecision": row.students, "payrollDecision": row.payroll})
        return items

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
            self._assert_months_open(group, lesson_id)
        changed = (students is not None and students != row.students) or (payroll is not None and payroll != row.payroll)
        if changed:
            self._apply(row, students if students is not None else None, payroll if payroll is not None else None, actor_id, now)
            self._journal(org_id, group, row, actor_id, actor_role, before_students, before_payroll, now)
            self.db.flush()
        answer = {"groupId": str(group.id), "lessonId": lesson_id, "students": row.students, "payroll": row.payroll, "changed": changed, "dryRun": dry_run,
                  "text": _decision_text(row.students, row.payroll)}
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

    def _assert_months_open(self, group: Group, lesson_id: str) -> None:
        """The decision of the payroll touches the pay of the teachers of the held lessons of the series: a month that a saved sheet has closed is refused (409 ``PERIOD_CLOSED``, the same as the decision on an additional lesson)."""
        rows = self.db.query(GroupAttendance).filter(GroupAttendance.org_id == group.org_id, GroupAttendance.group_id == group.id, GroupAttendance.status == "completed", GroupAttendance.lesson_id == lesson_id).all()
        loader = ls.LedgerLoader(self.db, str(group.org_id), bc.business_today())
        copies = loader._copies_of_slots(group, {lesson_id})
        if copies:
            rows += self.db.query(GroupAttendance).filter(GroupAttendance.org_id == group.org_id, GroupAttendance.group_id == group.id, GroupAttendance.status == "completed", GroupAttendance.lesson_id.in_(list(copies))).all()
        for att in rows:
            assert_lesson_open(self.db, group, att)

    def _journal(self, org_id: Any, group: Group, row: LessonSeriesDecision, actor_id: Any, role: str, before_students: str, before_payroll: str, now: datetime) -> None:
        """The line of the journal of money for EVERY decision (who, when, what from what): «Оплаты → Решения» reads it."""
        text = f"Новые уроки по расписанию, группа «{group.name}»: {_decision_text(row.students, row.payroll)}"
        self.db.add(OrgMoneyAudit(org_id=_uuid(org_id), actor_id=_uuid(actor_id) if actor_id else None, action=SERIES_DECIDED, occurred_at=now, details={
            "text": text, "groupId": str(group.id), "lessonId": row.lesson_id, "actorRole": role, "students": {"from": before_students, "to": row.students}, "payroll": {"from": before_payroll, "to": row.payroll}, "total": 0}))


def _decision_text(students: str, payroll: str) -> str:
    return f"{STUDENTS_WORDS[students]}, {PAYROLL_WORDS[payroll]}"


def _uuid(value: Any) -> Optional[UUID]:
    if value is None:
        return None
    return value if isinstance(value, UUID) else UUID(str(value))

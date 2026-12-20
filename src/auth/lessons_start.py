"""ALGO-95 «Начало занятий группы» (FIRST_MONTH_THEORY sections 10, 13, 14, 15.1; ALGO95_SPEC_R2): the day the group began to work.

The START of the lessons of a group is the earliest lesson of its ORIGINAL days by the TEMPLATE (no cancellations, no moves): ``schedule_composition.seen_slots`` says which days are original, ``first_day`` gives the day.
The one operation ``LessonsStartService.change`` moves ``validFrom`` of every original day (and the corrections of a day made before its first lesson) to a new date, in both directions; the rest of the
schedule (days written later, a day that never gave a lesson) is not touched and must stay what it was (``original_slots`` before = after, else 409 ``LESSONS_START_LATER_DAY``).  The same date typed as the answer
«no, it did not work earlier» writes a confirmation and moves nothing.

Words and numbers are the server's.  The route (``lessons_start_router``) is the money right's; the read is for everyone who sees the group (the dates of payment and the sums only for the money right)."""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from uuid import UUID

from sqlalchemy.orm.attributes import flag_modified

from src.models.auth import (Group, GroupAttendance, GroupAudit, GroupScheduleOneOffLesson, GroupScheduleOverride, LessonSeriesDecision, LessonSubstitutionRequest, LessonTeacherAssignment, OrgMoneyAudit,
                             OrgDayOff, Student, StudentGroup, User)

from . import billing_ledger as bl
from . import billing_start
from . import business_clock as bc
from . import ledger_service as ls
from . import money_effects as me
from . import payments_texts as tx
from . import recalc_issued as ri
from . import schedule_composition as sc
from . import schedule_rules
from .money_journal_actions import LESSONS_START_CHANGED
from .ops_rules import OpsError, conflict, hhmm_to_minutes, minutes_overlap, not_found, short_name, unprocessable, unavailable
from .sheet_freeze import SheetFreeze

ACTION_SET = "lessons_start_set"
ACTION_CONFIRMED = "lessons_start_confirmed"
MAX_AHEAD_DAYS = 365

CHANGED_TEXT = "Начало занятий уже изменили: теперь уроки считаются с {date}. Проверьте и повторите"
NOT_EARLIER_TEXT = "Уроки уже считаются с {date}. Укажите день раньше или ответьте «Нет»"
NO_SCHEDULE_TEXT = "У группы нет расписания: сначала добавьте дни занятий"
ARCHIVED_TEXT = "Группа в архиве: начало занятий не меняется"
TOO_FAR_TEXT = "Начало занятий можно указать не позже чем через 365 дней"
EXAM_DOWN_TEXT = "Сервис экзаменов временно недоступен: начало занятий не изменено"
SHEET_LINK_TEXT = "Открыть ведомость"


def _dm(day: date) -> str:
    return tx.ddmm(day)


def _dmy(day: date) -> str:
    return f"{day.day:02d}.{day.month:02d}.{day.year}"


def _wd(day: date) -> str:
    return f"{tx.WEEKDAYS[day.weekday()]} {_dm(day)}"


def refuse(code: str, message: str, link: Optional[Dict[str, str]] = None) -> OpsError:
    """409 ``{code, message, link}``: the screen shows any 409 with a ``code`` and a ``message`` as a refusal (contract 3v.4)."""
    return conflict(code, message, link=link)


# ================================================================================================ the facts of one group
@dataclass
class GroupStart:
    """What is known of the start of ONE group at this moment (read by ``read_state``)."""

    group: Group
    facts: sc.GroupFacts
    seen: List[sc.Slot]
    originals: Set[str]
    revisions: Dict[str, List[sc.Revision]]
    start: Optional[date]
    first_record: Optional[datetime]          # the moment the first day of the schedule was written down
    stops: List[datetime] = field(default_factory=list)
    stop_of: Dict[str, Optional[str]] = field(default_factory=dict)          # lesson id -> the date its stop acts from AS IT STANDS NOW (``None``: no stop): no lesson of the day on or after it

    def original_slots(self) -> List[sc.Slot]:
        return [s for s in self.seen if s.original]

    def weekdays(self) -> Set[int]:
        """The ISO weekdays of the original days AS THEY ARE at their first lesson (``first_lesson_view``)."""
        out: Set[int] = set()
        for slot in self.original_slots():
            payload = sc.first_lesson_view(slot, self.revisions.get(slot.lesson_id, ()))
            if payload.get("dayOfWeek") and schedule_rules.slot_has_time(payload):
                out.add(int(payload["dayOfWeek"]))
        return out


def read_state(db: Any, org_id: Any, group: Group, loader: Optional[ls.LedgerLoader] = None) -> GroupStart:
    """The start of ``group`` NOW: the original days among the days that gave a lesson (or will), their first lesson by the revisions the journal knows."""
    loader = loader or ls.LedgerLoader(db, str(org_id), bc.business_today())
    facts = loader._facts_of(group)
    revisions = {s.lesson_id: sc.known_revisions(facts, s.lesson_id, datetime.max) for s in facts.slots}
    seen, _view = sc.seen_slots(facts, bc.utc_now(), datetime.max, lambda lesson_id: revisions.get(lesson_id, []))
    originals = {s.lesson_id for s in seen if s.original}
    stop_of = {s.lesson_id: sc.stop_at(facts.stops.get(s.lesson_id, ()), datetime.max) for s in facts.slots}
    first = sc.first_day([s for s in seen if s.original], lambda lesson_id: revisions.get(lesson_id, ()), lambda lesson_id: stop_of.get(lesson_id), ())
    recorded = [s.recorded_at for s in facts.slots if s.recorded_at > sc.FLOOR]
    stops = [written for s in seen for written, _ in facts.stops.get(s.lesson_id, ())]
    return GroupStart(group, facts, list(seen), originals, revisions, first, min(recorded, default=None), stops, stop_of)


def _first_from(slot: sc.Slot, revisions: Sequence[Any], begin: date, stop: Optional[str]) -> Optional[date]:
    """The first lesson of a weekly day not earlier than ``begin`` by the corrections ``revisions`` laid over it, before its ``stop`` (``None``: none within a year or before the stop).  The lessons of a day are
    ``schedule_composition.slot_days`` - the one function the agreements read them with."""
    days = sc.slot_days(replace(slot, valid_from=begin.isoformat()), begin, begin + timedelta(days=365), stop, revisions, (), lambda day, payload: None, True)
    return days[0][0] if days else None


def _moved_revisions(revisions: Sequence[sc.Revision], first_old: date, target: date) -> List[sc.Revision]:
    """The corrections of a day MOVE WITH THE DAY: those made before its first lesson (``effective <= first_old``) and later than the new start are pulled to the new start (several: the last one wins, it is
    the only one that is in force at the first lesson)."""
    pre = [r for r in revisions if r.effective_date <= first_old.isoformat()]
    rest = [r for r in revisions if r.effective_date > first_old.isoformat()]
    keep = [r for r in pre if r.effective_date <= target.isoformat()]
    late = [r for r in pre if r.effective_date > target.isoformat()]
    if late:
        keep.append(sc.Revision(target.isoformat(), late[-1].payload, late[-1].written))
    return keep + rest


def _lessons(state: GroupStart, slots: Sequence[sc.Slot], valid_from: Dict[str, date], revisions: Dict[str, Sequence[Any]], a: date, b: date) -> Set[Tuple[str, date]]:
    """The template lessons ``(slot id, day)`` of the days ``slots`` in ``a .. b``: from their ``valid_from``, by their corrections, up to their stop, outside the archive of the group (``schedule_composition.slot_days``)."""
    found: Set[Tuple[str, date]] = set()
    for slot in slots:
        for day, _ in sc.slot_days(replace(slot, valid_from=valid_from[slot.lesson_id].isoformat()), a, b, state.stop_of.get(slot.lesson_id), revisions.get(slot.lesson_id, ()), state.facts.intervals, lambda d, p: None):
            found.add((slot.lesson_id, day))
    return found


@dataclass
class Plan:
    """The move of the start: the new date and what it does to the schedule."""

    old: date
    target: date
    typed: date
    limit_text: Optional[str]
    slots: List[sc.Slot]
    valid_from_old: Dict[str, date]
    first_old: Dict[str, date]
    revisions_new: Dict[str, List[sc.Revision]]
    removed: List[Tuple[str, date]] = field(default_factory=list)
    appeared: List[Tuple[str, date]] = field(default_factory=list)
    vanishing: List[sc.Slot] = field(default_factory=list)          # forward: the days with a stop that would be left with no lesson at all (``validFrom`` past their last lesson)

    @property
    def forward(self) -> bool:
        return self.target > self.old


def plan_move(state: GroupStart, typed: date, accounting_start: date) -> Plan:
    """The new start for the typed date: not earlier than the start of the accounting of the centre (nor earlier than the lessons already are, when they began before the accounting: a date that is the current start moves
    nothing), then the nearest lesson of the original days on or after it."""
    assert state.start is not None
    wanted, limit_text = typed, None
    floor = min(accounting_start, state.start)
    if wanted < floor:
        wanted = floor
        limit_text = f"Раньше {_dm(accounting_start)} не нужно: с этого дня центр ведёт учёт оплат" if floor == accounting_start else f"Раньше {_dm(state.start)} уроков нет: группа начала с этого дня"
    slots = state.original_slots()
    valid_old = {s.lesson_id: date.fromisoformat(s.valid_from) for s in slots}
    first_old: Dict[str, date] = {}
    for slot in slots:
        found = _first_from(slot, state.revisions.get(slot.lesson_id, ()), valid_old[slot.lesson_id], state.stop_of.get(slot.lesson_id))
        if found is not None:
            first_old[slot.lesson_id] = found
    firsts: List[date] = []
    for slot in slots:
        if slot.lesson_id not in first_old:
            continue
        moved = _moved_revisions(state.revisions.get(slot.lesson_id, []), first_old[slot.lesson_id], wanted)
        found = _first_from(slot, moved, wanted, state.stop_of.get(slot.lesson_id))
        if found is not None:
            firsts.append(found)
    target = min(firsts, default=state.start)
    if limit_text is None and target != typed:
        limit_text = f"{_dm(typed)} урока нет, ближайший — {_dm(target)}"
    revisions_new = {s.lesson_id: _moved_revisions(state.revisions.get(s.lesson_id, []), first_old[s.lesson_id], target) for s in slots if s.lesson_id in first_old}
    plan = Plan(state.start, target, typed, limit_text, [s for s in slots if s.lesson_id in first_old], valid_old, first_old, revisions_new)
    low, high = min(plan.old, target), max([plan.old, target, *first_old.values()])          # a day whose first lesson is later than both starts gets lessons too when its ``validFrom`` is pulled to the new start
    old_set = _lessons(state, plan.slots, valid_old, {s.lesson_id: state.revisions.get(s.lesson_id, ()) for s in plan.slots}, low, high)
    new_set = _lessons(state, plan.slots, {s.lesson_id: target for s in plan.slots}, revisions_new, low, high)
    plan.removed = sorted(old_set - new_set, key=lambda x: (x[1], x[0]))
    plan.appeared = sorted(new_set - old_set, key=lambda x: (x[1], x[0]))
    if plan.forward:
        plan.vanishing = [s for s in plan.slots if state.stop_of.get(s.lesson_id) and _first_from(s, revisions_new[s.lesson_id], target, state.stop_of[s.lesson_id]) is None]
    return plan


def originals_after(state: GroupStart, target: date) -> Set[str]:
    """``original_slots`` over the days as the move would leave them: ``validFrom`` of every original day is the new start."""
    facts = []
    for slot in state.seen:
        valid_from = target.isoformat() if slot.lesson_id in state.originals else slot.valid_from
        payload = sc.first_lesson_view(slot, state.revisions.get(slot.lesson_id, ())) if slot.lesson_id in state.originals else slot.base
        facts.append(schedule_rules.SlotFact(slot.lesson_id, int(payload.get("dayOfWeek") or 0), valid_from, slot.recorded_at if slot.journaled else None))
    return schedule_rules.original_slots(facts, state.stops)


def last_allowed(state: GroupStart, plan: Plan, accounting_start: date) -> date:
    """The latest date (a lesson day) the start can be moved to without turning a day written later into an original one; the current start when none is."""
    day = plan.target - timedelta(days=1)
    while day > plan.old:
        candidate = plan_move(state, day, accounting_start)
        if candidate.target > plan.old and not candidate.vanishing and originals_after(state, candidate.target) == state.originals:
            return candidate.target
        day -= timedelta(days=1)
    return plan.old


# ================================================================================================ the journal of the group
def audit_lines(db: Any, group_id: Any) -> List[GroupAudit]:
    return (db.query(GroupAudit).filter(GroupAudit.group_id == group_id, GroupAudit.action.in_((ACTION_SET, ACTION_CONFIRMED))).order_by(GroupAudit.created_at, GroupAudit.id).all())


def is_confirmed(lines: Sequence[GroupAudit], start: Optional[date]) -> bool:
    return start is not None and any((line.snapshot or {}).get("date") == start.isoformat() for line in lines)


def set_text(db: Any, lines: Sequence[GroupAudit]) -> Optional[str]:
    """«указал Валиев Р., 14.01»: the last line (a move or the answer «no»)."""
    if not lines:
        return None
    last = lines[-1]
    user = db.query(User).filter(User.id == last.actor_id).first()
    who = short_name(user)
    when = _dm(bc.utc_to_business_date(last.created_at))
    return f"указал {who}, {when}" if who else f"указано {when}"


# ================================================================================================ the question
def _own_first_day(ledger: Any) -> Optional[date]:
    """The student's OWN first day of the earliest piece the opening of the group moved (``Ledger.own_first``, ALGO-103 R6): it is there with no period in the book yet, is not cut by a month and does not depend on a
    pause; ``None`` = nothing was moved (nobody pays earlier than the group began, or no lesson of the template lies between): there is nothing to ask."""
    return getattr(ledger, "own_first", None) if ledger is not None else None


def _first_charged_day(ledger: Any) -> Optional[date]:
    """The first day the student is charged from in the book: the own first day when the opening moved it, else the first day of his first period (``None``: nothing is charged yet)."""
    if ledger is None:
        return None
    own = getattr(ledger, "own_first", None)
    if own is not None:
        return own
    firsts = [seg.days[0] for seg in ledger.segments if seg.kind == "period" and seg.days]
    return min(firsts, default=None)


def asking(db: Any, state: GroupStart, ledgers: Dict[str, Any], left: Optional[Dict[str, Any]] = None) -> List[Tuple[str, Any, date]]:
    """The students of the question «the group has already worked?»: the book has MOVED his first day to the opening of the group (``own_first``); who left before the schedule was written is out;
    ``[(membership id, its ledger, own first day)]`` (``ledgers``: ``{membership id: Ledger}`` - the one of a world or of a row of the book the page has already read: no second calculation;
    ``left``: ``{membership id: left_at}`` when the caller has read them for many groups in ONE query, else they are read here for this group)."""
    if state.start is None or not ledgers:
        return []
    if left is None:
        left = {str(i): at for i, at in db.query(StudentGroup.id, StudentGroup.left_at).filter(StudentGroup.group_id == state.group.id).all()}
    out: List[Tuple[str, Any, date]] = []
    for mid, ledger in ledgers.items():
        gone = left.get(mid)
        if gone is not None and state.first_record is not None and gone < state.first_record:
            continue
        first = _own_first_day(ledger)
        if first is not None and first < state.start:
            out.append((mid, ledger, first))
    return out


def question_texts(state: GroupStart, asked: Sequence[Tuple[str, Any, date]], accounting_start: date, money_right: bool, teacher: bool) -> Dict[str, Any]:
    """The question of the card: ``cardText`` (all roles; a teacher: no dates of payment), ``askText`` and ``suggested`` (the money right only)."""
    start = state.start
    assert start is not None
    if teacher:
        return {"cardText": "Начало занятий группы пока не подтверждено", "askText": None, "suggested": None}
    n = len(asked)
    verb = tx.plural(n, "платит", "платят", "платят")
    body = f"По расписанию группа начинает {_dm(start)}, а {n} {tx.plural(n, 'ученик', 'ученика', 'учеников')} {verb} раньше. Занималась ли она до {_dm(start)}?"
    if not money_right:
        return {"cardText": body[:-1] + " — укажет владелец", "askText": None, "suggested": None}
    earliest = max(min(first for _, _, first in asked), accounting_start)
    suggested = plan_move(state, earliest, accounting_start).target
    return {"cardText": body, "askText": f"Группа занималась до {_dm(start)}?", "suggested": suggested.isoformat()}


# ================================================================================================ the service
class LessonsStartService:
    """The read of the card and the one operation «начало занятий» (a probe and a write, one code)."""

    def __init__(self, db: Any) -> None:
        self.db = db

    # ------------------------------------------------------------------------------------------------ the read
    def _group(self, org_id: Any, group_id: Any, lock: bool = False) -> Group:
        try:
            gid = UUID(str(group_id))
        except ValueError:
            raise not_found("GROUP_NOT_FOUND", "Группа не найдена")
        query = self.db.query(Group).filter(Group.id == gid, Group.org_id == org_id)
        group = (query.with_for_update().populate_existing().first() if lock else query.first())
        if group is None:
            raise not_found("GROUP_NOT_FOUND", "Группа не найдена")
        return group

    def read(self, org_id: Any, group: Group, *, money_right: bool, teacher: bool) -> Dict[str, Any]:
        """``GET .../lessons-start`` (contract 3a)."""
        state = read_state(self.db, org_id, group)
        if state.start is None:
            return {"date": None, "lineText": None, "setText": None, "confirmed": None, "canEdit": False, "question": None}
        lines = audit_lines(self.db, group.id)
        confirmed = is_confirmed(lines, state.start)
        active = group.status == "active"
        question = None
        if active and not confirmed:
            asked = asking(self.db, state, {mid: w.ledger for mid, w in ri.centre_worlds(self.db, org_id, group.id).items()})
            if asked:
                question = question_texts(state, asked, billing_start.accounting_start_of(self.db, org_id), money_right, teacher)
        return {"date": state.start.isoformat(), "lineText": f"Уроки считаются с {_dmy(state.start)}", "setText": set_text(self.db, lines), "confirmed": confirmed,
                "canEdit": bool(money_right and active), "question": question}

    # ------------------------------------------------------------------------------------------------ before the locks
    def exam_records(self, org_id: Any, group_id: Any, typed: date, expected: date) -> List[Dict[str, Any]]:
        """Exam-service is asked BEFORE any lock (a slow answer must not hold the group): the exams of the lessons that a move FORWARD takes away (the lesson date earlier than the new start).  503 when it does not answer."""
        typed = max(typed, min(billing_start.accounting_start_of(self.db, org_id), expected))          # the date as the plan reads it (``plan_move``): a date before the accounting is the start of the accounting, never earlier than the lessons are
        if typed <= expected:
            return []
        from .service import AuthService

        group = self._group(org_id, group_id)
        if group.status != "active":
            return []
        state = read_state(self.db, org_id, group)
        if state.start is None or typed <= state.start:
            return []
        found: List[Dict[str, Any]] = []
        for slot in state.original_slots():
            try:
                answer = AuthService(self.db)._fetch_exam_recurring_end_impact(org_id=str(org_id), group_id=str(group.id), lesson_id=slot.lesson_id, effective_from=slot.valid_from)
            except (RuntimeError, ValueError):
                raise unavailable("EXAM_SERVICE_UNAVAILABLE", EXAM_DOWN_TEXT)
            for exam in (answer or {}).get("exams") or []:
                found.append({"lessonId": slot.lesson_id, "date": exam.get("lesson_date"), "title": exam.get("title")})
        return found

    # ------------------------------------------------------------------------------------------------ the operation
    def change(self, org_id: Any, group_id: Any, *, typed: date, expected: date, answer: Optional[str], actor_id: Any, actor_role: str, exams: Sequence[Dict[str, Any]], dry: bool) -> Dict[str, Any]:
        """The probe (``dry``: nothing is written) and the write of the start.  Called under the locks of ``IssuedWatch`` (a write) - the group is read again with its row locked, every refusal is judged on what is true NOW."""
        if answer == "no" and typed != expected:
            raise unprocessable("LESSONS_START_ANSWER_NO_DATE", "Ответ «Нет» записывается с тем же днём, что и сейчас")
        group = self._group(org_id, group_id, lock=not dry)
        if group.status != "active":
            raise refuse("LESSONS_START_RANGE", ARCHIVED_TEXT)
        state = read_state(self.db, org_id, group)
        if state.start is None:
            raise refuse("LESSONS_START_RANGE", NO_SCHEDULE_TEXT)
        if typed > bc.business_today() + timedelta(days=MAX_AHEAD_DAYS):
            raise refuse("LESSONS_START_RANGE", TOO_FAR_TEXT)
        if state.start != expected:
            raise refuse("LESSONS_START_CHANGED", CHANGED_TEXT.format(date=_dmy(state.start)))
        accounting_start = billing_start.accounting_start_of(self.db, org_id)
        plan = plan_move(state, typed, accounting_start)
        if answer == "yes" and plan.target >= state.start:
            raise refuse("LESSONS_START_NOT_EARLIER", NOT_EARLIER_TEXT.format(date=_dm(state.start)))
        if plan.target == state.start:
            return self._confirm(org_id, group, state, plan, answer, actor_id, actor_role, dry)
        self._refuse_later_day(state, plan, accounting_start)
        self._refuse_stopped_day(state, plan, accounting_start)
        if plan.forward:
            self._refuse_records(org_id, group, plan, exams)
        self._refuse_overlap(org_id, state, group, plan, accounting_start)
        return self._execute(org_id, group, state, plan, actor_id, actor_role, dry)

    # ------------------------------------------------------------------------------------------------ refusals
    def _refuse_later_day(self, state: GroupStart, plan: Plan, accounting_start: date) -> None:
        after = originals_after(state, plan.target)
        if after == state.originals:
            return
        allowed = last_allowed(state, plan, accounting_start)
        by_id = {s.lesson_id: s for s in state.seen}
        if plan.forward:
            days = _day_words([by_id[i] for i in sorted(after - state.originals) if i in by_id], state)
            tail = f"Дальше {_dm(allowed)} нельзя: {days} добавили в расписание позже" if allowed > plan.old else f"Сдвинуть вперёд нельзя: {days} добавили в расписание позже"
        else:
            days = _day_words([by_id[i] for i in sorted(state.originals - after) if i in by_id], state)
            tail = f"Сдвинуть назад нельзя: {days} записан{'ы' if ' и ' in days else ''} в расписание отдельно"
        raise refuse("LESSONS_START_LATER_DAY", tail)

    def _refuse_stopped_day(self, state: GroupStart, plan: Plan, accounting_start: date) -> None:
        """Forward: past the last lesson of a day that was stopped the day would be left with no lesson at all and could not come back (a stopped original day keeps its lessons up to the stop): the last date that keeps it is named."""
        if not plan.vanishing:
            return
        allowed = last_allowed(state, plan, accounting_start)
        by_stop: Dict[str, List[sc.Slot]] = {}
        for slot in plan.vanishing:
            by_stop.setdefault(state.stop_of[slot.lesson_id], []).append(slot)
        said = "; ".join(f"{_day_words(slots, state)} убрали из расписания с {_dm(date.fromisoformat(stop))}" for stop, slots in sorted(by_stop.items()))
        raise refuse("LESSONS_START_STOPPED_DAY", f"Дальше {_dm(allowed)} нельзя: {said}" if allowed > plan.old else f"Сдвинуть вперёд нельзя: {said}")

    def _refuse_records(self, org_id: Any, group: Group, plan: Plan, exams: Sequence[Dict[str, Any]]) -> None:
        """Forward: a lesson that the move takes away has a RECORD (begun, held, cancelled by the fault of the centre or waiting, a move, a substitute, a request, a make-up, an exam).  The rows of a holiday do not count."""
        wanted = {(lesson_id, day.isoformat()): day for lesson_id, day in plan.removed}
        if not wanted:
            return
        lesson_ids = {lesson_id for lesson_id, _ in plan.removed}
        dates = {d for _, d in wanted}
        why: Dict[Tuple[str, str], str] = {}
        for row in self.db.query(GroupAttendance).filter(GroupAttendance.group_id == group.id, GroupAttendance.lesson_id.in_(lesson_ids), GroupAttendance.lesson_date.in_(dates)).all():
            key = (row.lesson_id, row.lesson_date)
            if key not in wanted:
                continue
            if row.status == "in_progress":
                why[key] = "урок начат"
            elif row.status == "completed":
                why[key] = "урок проведён"
            elif row.cancellation_kind == "holiday" and row.converted_from_kind is None:
                continue
            elif row.cancellation_kind == "centre":
                why[key] = "урок отменён по вине центра"
            elif row.cancellation_kind == "unconfirmed":
                why[key] = "отмена урока ждёт подтверждения"
            else:
                why[key] = "урок перенесён или отменён"
        for row in self.db.query(LessonTeacherAssignment).filter(LessonTeacherAssignment.group_id == group.id, LessonTeacherAssignment.lesson_id.in_(lesson_ids), LessonTeacherAssignment.lesson_date.in_(dates),
                                                                 LessonTeacherAssignment.cancelled_at.is_(None)).all():
            if (row.lesson_id, row.lesson_date) in wanted:
                why.setdefault((row.lesson_id, row.lesson_date), "назначена замена")
        for row in self.db.query(LessonSubstitutionRequest).filter(LessonSubstitutionRequest.group_id == group.id, LessonSubstitutionRequest.lesson_id.in_(lesson_ids), LessonSubstitutionRequest.lesson_date.in_(dates),
                                                                   LessonSubstitutionRequest.status.in_(("pending", "substituted", "rescheduled"))).all():
            if (row.lesson_id, row.lesson_date) in wanted:
                why.setdefault((row.lesson_id, row.lesson_date), "есть заявка на замену")
        for row in self.db.query(GroupScheduleOverride).filter(GroupScheduleOverride.group_id == group.id, GroupScheduleOverride.scope == "occurrence", GroupScheduleOverride.lesson_id.in_(lesson_ids),
                                                               GroupScheduleOverride.effective_date.in_(dates)).all():
            if (row.lesson_id, row.effective_date) in wanted:
                why.setdefault((row.lesson_id, row.effective_date), "урок перенесён")
        for row in self.db.query(GroupScheduleOneOffLesson).filter(GroupScheduleOneOffLesson.group_id == group.id, GroupScheduleOneOffLesson.made_up_lesson_id.in_(lesson_ids), GroupScheduleOneOffLesson.made_up_date.in_(dates)).all():
            if (row.made_up_lesson_id, row.made_up_date) in wanted:
                why.setdefault((row.made_up_lesson_id, row.made_up_date), "назначена отработка")
        for exam in exams:
            key = (exam.get("lessonId"), exam.get("date"))
            if key in wanted:
                why.setdefault(key, "назначен экзамен")
        if why:
            key = min(why, key=lambda k: (wanted[k], k[0]))
            raise refuse("LESSONS_START_HAS_RECORDS", f"Начало нельзя сдвинуть на {_dm(plan.target)}: {_wd(wanted[key])} — {why[key]}. Сначала разберитесь с этим уроком")

    def _clashes(self, group: Group, plan: Plan) -> List[Tuple[date, Dict[str, Any], GroupScheduleOneOffLesson, bool]]:
        """The lessons that appear and fall on the time of a one-off lesson of THIS group: ``(day, payload of the new lesson, the one-off, it was held)``, by day.  A one-off lesson that was cancelled is no lesson: it does not
        stand in the way."""
        if not plan.appeared:
            return []
        slots = {s.lesson_id: s for s in plan.slots}
        dates = {d.isoformat() for _, d in plan.appeared}
        one_offs: Dict[str, List[GroupScheduleOneOffLesson]] = {}
        for row in self.db.query(GroupScheduleOneOffLesson).filter(GroupScheduleOneOffLesson.group_id == group.id, GroupScheduleOneOffLesson.lesson_date.in_(dates)).all():
            one_offs.setdefault(row.lesson_date, []).append(row)
        marks = {(r.lesson_id, r.lesson_date): r.status for r in self.db.query(GroupAttendance).filter(GroupAttendance.group_id == group.id, GroupAttendance.lesson_date.in_(dates),
                                                                                                         GroupAttendance.lesson_id.in_([r.id for rows in one_offs.values() for r in rows])).all()}
        found = []
        for lesson_id, day in plan.appeared:
            payload = schedule_rules.revised_payload(dict(slots[lesson_id].base), plan.revisions_new.get(lesson_id, ()), day.isoformat())
            for row in one_offs.get(day.isoformat(), []):
                other = row.payload or {}
                status = marks.get((row.id, row.lesson_date))
                if status != "cancelled" and other.get("startTime") and minutes_overlap(hhmm_to_minutes(payload["startTime"]), hhmm_to_minutes(payload["endTime"]), hhmm_to_minutes(other["startTime"]), hhmm_to_minutes(other["endTime"])):
                    found.append((day, payload, row, status == "completed"))
        return sorted(found, key=lambda x: (x[0], x[2].id))

    def _refuse_overlap(self, org_id: Any, state: GroupStart, group: Group, plan: Plan, accounting_start: date) -> None:
        """A lesson that appears must not cover a one-off lesson of THIS group at the same time (a future date: the usual ``TEACHER_BUSY`` of the teacher).  A one-off lesson that was HELD cannot be taken off: the answer names the
        nearest start from which nothing covers it."""
        from .lesson_teachers import LessonTeachers
        from .service import AuthService

        if not plan.appeared:
            return
        for day, payload, row, held in self._clashes(group, plan):
            other = row.payload or {}
            if held:
                nearest = self._clear_start(state, group, plan, accounting_start)
                tail = f"Начните с {_dm(nearest)}" if nearest is not None else "Подходящего дня для начала нет"
                raise refuse("LESSONS_START_OVERLAP", f"Урок {_wd(day)} {other['startTime']} уже проведён разовым. {tail}")
            raise refuse("LESSONS_START_OVERLAP", f"Урок {_wd(day)} {payload['startTime']} совпал бы по времени с разовым уроком группы ({other['startTime']}–{other['endTime']}). Отмените или перенесите разовый урок")
        slots = {s.lesson_id: s for s in plan.slots}
        today = bc.business_today()
        teachers = LessonTeachers(AuthService(self.db))
        if not group.teacher_id:
            return
        for lesson_id, day in plan.appeared:
            if day < today:
                continue
            payload = schedule_rules.revised_payload(dict(slots[lesson_id].base), plan.revisions_new.get(lesson_id, ()), day.isoformat())
            items = schedule_rules.ScheduleRules(AuthService(self.db))._items(group, lesson_id, [day], payload["startTime"], payload["endTime"])
            teachers.raise_if_busy(teachers.teacher_conflicts(org_id, group.teacher_id, items, ignore={i.key for i in items}), None)

    def _clear_start(self, state: GroupStart, group: Group, plan: Plan, accounting_start: date) -> Optional[date]:
        """The nearest start after ``plan.target`` (towards the old one, which it may not pass) from which no appearing lesson covers a one-off lesson; ``None``: none."""
        seen = {plan.target}
        limit = plan.old if not plan.forward else plan.target + timedelta(days=60)
        day = plan.target + timedelta(days=1)
        while day < limit:
            candidate = plan_move(state, day, accounting_start)
            if candidate.target >= limit:
                return None
            if candidate.target not in seen:
                seen.add(candidate.target)
                if not self._clashes(group, candidate):
                    return candidate.target
            day = max(day, candidate.target) + timedelta(days=1)
        return None

    # ------------------------------------------------------------------------------------------------ the answer «no»
    def _confirm(self, org_id: Any, group: Group, state: GroupStart, plan: Plan, answer: Optional[str], actor_id: Any, actor_role: str, dry: bool) -> Dict[str, Any]:
        """The date is the same as it is.  Without an answer nothing happens.  The answer «no» (the group did not work before this day) is a MONEY action: the books read it (``GroupFacts.confirmed_start``), so it goes the road
        of the move - the probe and the write are one code (``_answer``), the worlds before and after, the debt over money handed out, the saved sheets."""
        if answer != "no":
            return {"dryRun": dry, "date": plan.target.isoformat(), "limitText": plan.limit_text, "datesText": None, "money": [], "issued": None, "savedText": f"Уроки считаются с {_dm(state.start)}"}
        if dry:
            with me.writes_rolled_back(self.db):
                return self._answer(org_id, group, state, plan, actor_id, actor_role, dry=True)
        return self._answer(org_id, group, state, plan, actor_id, actor_role, dry=False)

    def _answer(self, org_id: Any, group: Group, state: GroupStart, plan: Plan, actor_id: Any, actor_role: str, *, dry: bool) -> Dict[str, Any]:
        """The answer «no» written once (a repeat writes nothing).  What the students pay changes only for those whose first day the opening of the group had NOT moved before (the rule «the group was working» no longer holds):
        their sums are «было → станет» and the line of the journal of money; when nothing changes the notes say what each pays, month by month, and there is no line."""
        was = ri.centre_worlds(self.db, org_id, group.id)
        asked = asking(self.db, state, {mid: w.ledger for mid, w in was.items()})
        already = is_confirmed(audit_lines(self.db, group.id), state.start)
        text = f"До {_dm(state.start)} группа не занималась"
        if not already:
            freeze = SheetFreeze(self.db, org_id, min((first for _, _, first in asked), default=state.start)).start()
            self.db.add(GroupAudit(org_id=group.org_id, group_id=group.id, actor_id=UUID(str(actor_id)), actor_role=actor_role if actor_role in ("owner", "admin", "teacher") else "admin", action=ACTION_CONFIRMED,
                                   assigned_teacher_id=group.teacher_id, snapshot={"date": state.start.isoformat(), "text": text}))
            self.db.flush()
            freeze.measure()
            closed = freeze.closed()
            if closed is not None:
                raise refuse("LESSONS_START_SHEET", f"Нельзя: ведомость зарплаты за {tx.MONTHS_NOMINATIVE[closed.month.month - 1]} уже закрыта и изменилась бы. Откройте месяц заново",
                             {"text": SHEET_LINK_TEXT, "href": f"/owner/payroll?month={closed.label}"})
        money = self._money(was, ri.centre_worlds(self.db, org_id, group.id), plan, asked)
        changed = any(block["rows"] for block in money)
        if not changed:
            money = self._answer_notes(org_id, state, asked)
        out = {"dryRun": dry, "date": plan.target.isoformat(), "limitText": plan.limit_text, "datesText": None, "money": money, "issued": None, "savedText": f"Записано: до {_dm(state.start)} группа не занималась"}
        if not already and changed:
            self.db.add(OrgMoneyAudit(org_id=UUID(str(org_id)), actor_id=UUID(str(actor_id)), action=LESSONS_START_CHANGED, occurred_at=bc.utc_now(),
                                      details={"text": f"Начало занятий {_dm(state.start)}: до этого дня группа не занималась", "groupId": str(group.id), "from": state.start.isoformat(), "to": state.start.isoformat(), "answer": "no",
                                               "actorRole": actor_role, "total": 0}))
        if not already:
            self.db.commit()
        return out

    def _answer_notes(self, org_id: Any, state: GroupStart, asked: Sequence[Tuple[str, Any, date]]) -> List[Dict[str, Any]]:
        """What the answer «no» leaves those who pay earlier, MONTH BY MONTH from the month of their own first day to the month of the start: ``У 3 учеников январь — 431 000, 7 уроков из 13`` and ``декабрь — 0`` where nothing is
        charged (the sums are the book's, read as of the end of the month of the start, so a group that has not opened yet is told as well)."""
        if not asked or state.start is None:
            return []
        assert state.start is not None
        reach = max(date(state.start.year, state.start.month, calendar.monthrange(state.start.year, state.start.month)[1]), bc.business_today())
        loader = ls.LedgerLoader(self.db, str(org_id), bc.business_today())
        loader.load_facts([UUID(mid) for mid, _, _ in asked])
        by_month: Dict[date, Dict[Tuple[int, int, int], int]] = {}
        for mid, _ledger, first in asked:
            ledger = bl.run_ledger(replace(loader.build_input(UUID(mid)), today=reach))
            cells = {}
            for seg in ledger.segments:
                if seg.kind == "period":
                    cells.setdefault(seg.period_start.replace(day=1), []).append(seg)
            month, last = first.replace(day=1), state.start.replace(day=1)
            for _ in range(36):
                if month > last:
                    break
                segs = cells.get(month, [])
                amount = sum(int(x.amount) for x in segs)
                head = next((x for x in segs if x.came is not None), segs[0] if segs else None)
                key = (amount, int(head.lessons_in_part or 0) if head and amount else 0, int(head.lessons_in_period or 0) if head and amount else 0)
                by_month.setdefault(month, {})[key] = by_month.setdefault(month, {}).get(key, 0) + 1
                month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
        blocks = []
        for month in sorted(by_month):
            notes = []
            for (amount, part, whole), n in sorted(by_month[month].items(), key=lambda kv: (-kv[1], kv[0])):
                who = f"У {n} {tx.plural(n, 'ученика', 'учеников', 'учеников')} {tx.MONTHS_NOMINATIVE[month.month - 1]}"
                notes.append(f"{who} — {tx.num(amount)}, {part} {tx.plural(part, 'урок', 'урока', 'уроков')} из {whole}" if amount and whole else f"{who} — {tx.num(amount)}" if amount else f"{who} — 0")          # a period by days («личный месяц») has no lessons to count
            blocks.append({"title": f"Сумма за {tx.MONTHS_NOMINATIVE[month.month - 1]}:", "rows": [], "notes": notes})
        return blocks

    # ------------------------------------------------------------------------------------------------ the move
    def _execute(self, org_id: Any, group: Group, state: GroupStart, plan: Plan, actor_id: Any, actor_role: str, dry: bool) -> Dict[str, Any]:
        """The probe and the write are ONE code: the move is made (in a probe, inside a transaction that is rolled back), the accounts are read before and after, the saved sheets are measured by the write itself."""
        if dry:
            with me.writes_rolled_back(self.db):
                return self._move(org_id, group, state, plan, actor_id, actor_role, dry=True)
        return self._move(org_id, group, state, plan, actor_id, actor_role, dry=False)

    def _move(self, org_id: Any, group: Group, state: GroupStart, plan: Plan, actor_id: Any, actor_role: str, *, dry: bool) -> Dict[str, Any]:
        was = ri.centre_worlds(self.db, org_id, group.id)
        asked_before = asking(self.db, state, {mid: w.ledger for mid, w in was.items()})
        freeze = SheetFreeze(self.db, org_id, min(plan.old, plan.target)).start()
        holiday_rows, decided = self._write_schedule(org_id, group, plan, actor_id)
        self.db.flush()
        freeze.measure()
        closed = freeze.closed()
        if closed is not None:
            raise refuse("LESSONS_START_SHEET", f"Нельзя: ведомость зарплаты за {tx.MONTHS_NOMINATIVE[closed.month.month - 1]} уже закрыта и изменилась бы. Откройте месяц заново",
                         {"text": SHEET_LINK_TEXT, "href": f"/owner/payroll?month={closed.label}"})
        now = ri.centre_worlds(self.db, org_id, group.id)
        money = self._money(was, now, plan, asked_before)
        out = {"dryRun": dry, "date": plan.target.isoformat(), "limitText": plan.limit_text, "datesText": self._dates_text(org_id, group, state, plan), "money": money, "issued": None,
               "savedText": f"Уроки считаются с {_dm(plan.target)}"}
        if dry:
            return out
        text = f"Начало занятий: с {_dm(plan.old)} на {_dm(plan.target)}"
        line = GroupAudit(org_id=group.org_id, group_id=group.id, actor_id=UUID(str(actor_id)), actor_role=actor_role if actor_role in ("owner", "admin", "teacher") else "admin", action=ACTION_SET,
                               assigned_teacher_id=group.teacher_id, snapshot={"date": plan.target.isoformat(), "from": plan.old.isoformat(), "to": plan.target.isoformat(), "text": text,
                                                                               "days": [{"lessonId": s.lesson_id, "validFrom": {"was": plan.valid_from_old[s.lesson_id].isoformat(), "now": plan.target.isoformat()}} for s in plan.slots],
                                                                               "appeared": [{"lessonId": i, "date": d.isoformat()} for i, d in plan.appeared], "removedHolidays": holiday_rows,
                                                                               "decided": decided})
        self.db.add(line)
        self.db.add(OrgMoneyAudit(org_id=UUID(str(org_id)), actor_id=UUID(str(actor_id)), action=LESSONS_START_CHANGED, occurred_at=bc.utc_now(),
                                  details={"text": text, "groupId": str(group.id), "from": plan.old.isoformat(), "to": plan.target.isoformat(), "actorRole": actor_role, "total": 0}))
        self.db.commit()
        return out

    def _write_schedule(self, org_id: Any, group: Group, plan: Plan, actor_id: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """The days move: ``validFrom`` of every original day = the new start; the corrections made before its first lesson move with it; the holiday rows of the lessons that are gone are taken off (with a trace), the lessons that appear on a day off of the centre get their row of a holiday
        in this same transaction; the decisions about the new lessons of the days that were «waiting» become «free / include» (the trace is in the line of the journal).  Returns ``(the holiday rows taken off, the decisions made)``."""
        moved = {s.lesson_id for s in plan.slots}
        target = plan.target.isoformat()
        group.schedule = [({**slot, "validFrom": target} if isinstance(slot, dict) and _slot_id(group, slot) in moved else slot) for slot in (group.schedule or [])]
        flag_modified(group, "schedule")
        for lesson_id in moved:
            rows = (self.db.query(GroupScheduleOverride).filter(GroupScheduleOverride.group_id == group.id, GroupScheduleOverride.lesson_id == lesson_id, GroupScheduleOverride.scope == "recurring")
                    .order_by(GroupScheduleOverride.effective_date).all())
            pre = [r for r in rows if r.effective_date <= plan.first_old[lesson_id].isoformat()]
            late = [r for r in pre if r.effective_date > target]
            if late:
                keeper = late[-1]
                for row in late[:-1]:
                    self.db.delete(row)
                self.db.flush()
                at_target = next((r for r in pre if r.effective_date == target), None)
                if at_target is not None:
                    at_target.payload = keeper.payload
                    self.db.delete(keeper)
                else:
                    keeper.effective_date = target
                self.db.flush()
        removed_rows: List[Dict[str, Any]] = []
        if plan.removed:
            lesson_ids = {i for i, _ in plan.removed}
            wanted = {(i, d.isoformat()) for i, d in plan.removed}
            for row in self.db.query(GroupAttendance).filter(GroupAttendance.group_id == group.id, GroupAttendance.lesson_id.in_(lesson_ids), GroupAttendance.status == "cancelled",
                                                              GroupAttendance.cancellation_kind == "holiday").all():
                if (row.lesson_id, row.lesson_date) in wanted:
                    removed_rows.append({"lessonId": row.lesson_id, "date": row.lesson_date, "reason": row.cancellation_reason})
                    self.db.delete(row)
        decided: List[Dict[str, Any]] = []
        for row in self.db.query(LessonSeriesDecision).filter(LessonSeriesDecision.group_id == group.id, LessonSeriesDecision.lesson_id.in_(moved)).order_by(LessonSeriesDecision.lesson_id).all():
            now = bc.utc_now()
            if row.students == "wait":
                row.students, row.students_at = "free", now
                decided.append({"lessonId": row.lesson_id, "students": {"was": "wait", "now": "free"}})
            if row.payroll == "wait":
                row.payroll, row.payroll_at = "include", now
                decided.append({"lessonId": row.lesson_id, "payroll": {"was": "wait", "now": "include"}})
        self._day_off_rows(org_id, group, plan, actor_id)
        return removed_rows, decided

    def _day_off_rows(self, org_id: Any, group: Group, plan: Plan, actor_id: Any) -> None:
        """The lessons that appear on a live day off of the centre are cancelled as the day off's own lessons (past dates included) - by their row of a holiday, written WITH the move: such a lesson has no exam, no substitute and no
        mark, so nothing is asked of anybody, and the sums the move names already have it."""
        if not plan.appeared:
            return
        from .days_off import DaysOffService
        from .lesson_substitutions import Substitutions
        from .service import AuthService

        self.db.flush()
        svc = AuthService(self.db)
        days_off = DaysOffService(svc)
        subs = Substitutions(svc)
        for lesson_id, day in plan.appeared:
            live = days_off.live_for_date(org_id, day)
            if live is not None:
                subs.day_off_row_of_new_lesson(group, lesson_id, day, actor_id, live)

    # ------------------------------------------------------------------------------------------------ the words
    def _dates_text(self, org_id: Any, group: Group, state: GroupStart, plan: Plan) -> Optional[str]:
        today = bc.business_today()
        parts: List[str] = []
        if plan.appeared:
            past = sorted({d for _, d in plan.appeared if d < today})
            future = sorted({d for _, d in plan.appeared if d >= today})
            if past:
                parts.append(f"В журнале появятся прошедшие уроки: {tx.series_dates_text(past)}. Отметить их можно после сохранения.")
            if future:
                parts.append(f"В расписании появятся уроки: {tx.series_dates_text(future)}.")
            first = min(d for _, d in plan.appeared)
            late = self.db.query(StudentGroup).filter(StudentGroup.group_id == group.id).all()
            if any(m.joined_at is not None and bc.utc_to_business_date(m.joined_at) > first for m in late):
                parts.append("Кого добавили позже этих уроков, в них не входят.")
            holidays = self._holiday_dates(org_id, [d for _, d in plan.appeared])
            if holidays:
                parts.append(f"На выходной приходится: {tx.series_dates_text(holidays)} — эти уроки снимутся сами.")
        if plan.removed:
            by_teacher = self._unmarked_by_teacher(group, plan)
            n = len({(i, d) for i, d in plan.removed})
            parts.append(f"Из журнала уйдут неотмеченные уроки: {n}{by_teacher}.")
        return " ".join(parts) or None

    def _holiday_dates(self, org_id: Any, days: Sequence[date]) -> List[date]:
        live = self.db.query(OrgDayOff).filter(OrgDayOff.org_id == org_id, OrgDayOff.voided_at.is_(None)).all()
        return sorted({d for d in days if any(o.date_from <= d <= o.date_to for o in live)})

    def _unmarked_by_teacher(self, group: Group, plan: Plan) -> str:
        user = self.db.query(User).filter(User.id == group.teacher_id).first() if group.teacher_id else None
        who = short_name(user)
        return f" ({who})" if who else ""

    # ------------------------------------------------------------------------------------------------ the money
    def _money(self, was: Dict[str, ri.MoneyWorld], now: Dict[str, ri.MoneyWorld], plan: Plan, asked_before: Sequence[Tuple[str, Any, date]]) -> List[Dict[str, Any]]:
        """«было → станет» per month (one block per month): the sum the period of the month charges, by student; equal pairs are one row «у 11 учеников».  Who is not touched but pays later is a note."""
        def months(world: Optional[ri.MoneyWorld]) -> Dict[date, int]:
            out: Dict[date, int] = {}
            if world is not None and world.ledger is not None:
                for seg in world.ledger.segments:
                    if seg.kind == "period":
                        month = seg.period_start.replace(day=1)
                        out[month] = out.get(month, 0) + int(seg.amount)
            return out

        def spans(world: Optional[ri.MoneyWorld]) -> Dict[date, Tuple[date, date]]:
            out: Dict[date, Tuple[date, date]] = {}
            if world is not None and world.ledger is not None:
                for seg in world.ledger.segments:
                    if seg.kind == "period":
                        month = seg.period_start.replace(day=1)
                        first, last = out.get(month, (seg.period_start, seg.period_end))
                        out[month] = (min(first, seg.period_start), max(last, seg.period_end))
            return out

        deltas: Dict[date, Dict[str, Tuple[int, int]]] = {}
        quiet: Dict[date, Dict[date, int]] = {}
        later = max(plan.old, plan.target)
        for mid, before in was.items():
            a, b = months(before), months(now.get(mid))
            for month in sorted(set(a) | set(b)):
                if a.get(month, 0) != b.get(month, 0):
                    deltas.setdefault(month, {})[mid] = (a.get(month, 0), b.get(month, 0))
        names = {str(s.id): " ".join(p for p in (s.last_name, s.first_name) if p) for s in self.db.query(Student).filter(Student.id.in_([UUID(w.student_id) for w in was.values()])).all()} if was else {}
        shifts: Dict[date, Dict[Tuple[str, str], List[str]]] = {}          # the period of a student moved (a «personal month» begins on his own first day) while its sum did not: said in words, there is no row of money for it
        for mid, before in was.items():
            a, b = spans(before), spans(now.get(mid))
            for month in sorted(set(a) & set(b)):
                if a[month] != b[month] and not (month in deltas and mid in deltas[month]):
                    shifts.setdefault(month, {}).setdefault((f"{_dm(a[month][0])}–{_dm(a[month][1])}", f"{_dm(b[month][0])}–{_dm(b[month][1])}"), []).append(names.get(before.student_id, "—"))
        for mid, world in was.items():
            if mid not in now or not self._is_open(mid):
                continue
            first = _first_charged_day(world.ledger)
            if first is None or first < later:
                continue
            month = first.replace(day=1)
            if month in deltas and mid in deltas[month]:
                continue
            quiet.setdefault(month, {})[first] = quiet.get(month, {}).get(first, 0) + 1
        blocks = []
        for month in sorted(set(deltas) | set(quiet) | set(shifts)):
            groups: Dict[Tuple[int, int], List[str]] = {}
            for mid, pair in deltas.get(month, {}).items():
                groups.setdefault(pair, []).append(names.get(was[mid].student_id, "—"))
            rows = []
            for (a, b), who in groups.items():
                label = who[0] if len(who) == 1 else f"у {len(who)} {tx.plural(len(who), 'ученика', 'учеников', 'учеников')}"
                rows.append({"label": label, "was": a, "will": b, "_n": len(who)})
            rows.sort(key=lambda r: (-r["_n"] if r["_n"] > 1 else 1, r["label"]))
            for r in rows:
                del r["_n"]
            notes = [f"У {n} {tx.plural(n, 'ученика', 'учеников', 'учеников')}" + " сумма не изменится: они платят с " + _dm(day) for day, n in sorted(quiet.get(month, {}).items())]
            for (was_span, now_span), who in sorted(shifts.get(month, {}).items()):
                people = ", ".join(sorted(who)) if len(who) <= 3 else f"у {len(who)} {tx.plural(len(who), 'ученика', 'учеников', 'учеников')}"
                notes.append(f"Период: {was_span} → {now_span} ({people})")
            blocks.append({"title": f"Сумма за {tx.MONTHS_NOMINATIVE[month.month - 1]}:", "rows": rows, "notes": notes})
        return blocks

    def _is_open(self, membership_id: str) -> bool:
        return bool(self.db.query(StudentGroup.is_active).filter(StudentGroup.id == UUID(membership_id)).scalar())


WEEKDAYS_ACCUSATIVE = ("понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье")


def _day_words(slots: Sequence[sc.Slot], state: GroupStart) -> str:
    """The days in words a person understands (the accusative: «среду», «пятницу и субботу»)."""
    names = []
    for slot in slots:
        payload = sc.first_lesson_view(slot, state.revisions.get(slot.lesson_id, ()))
        names.append(WEEKDAYS_ACCUSATIVE[int(payload.get("dayOfWeek") or slot.base.get("dayOfWeek") or 1) - 1])
    return " и ".join(dict.fromkeys(names)) or "день"


def _slot_id(group: Group, slot: Dict[str, Any]) -> str:
    from .service import AuthService

    return AuthService._lesson_id_for_slot(group, slot)


# ================================================================================================ «Оплаты»
def open_groups(db: Any, org_id: Any, entries: Sequence[Any], loader: ls.LedgerLoader) -> List[Group]:
    """The groups with an open question «the group has already worked?» among the rows the page of the payments has ALREADY worked out (``entries``: ledgers of the book, no second calculation): the group is active, has a
    schedule, its start is not confirmed and a student pays earlier.  Archived groups never ask."""
    by_group: Dict[Any, List[Any]] = {}
    for e in entries:
        if e.group.status == "active" and _own_first_day(e.ledger) is not None:          # a group where nobody has a day moved to its opening has no question: nothing more is read for it
            by_group.setdefault(e.group.id, []).append(e)
    if not by_group:
        return []
    left = {str(i): at for i, at in db.query(StudentGroup.id, StudentGroup.left_at).filter(StudentGroup.id.in_([e.membership.id for rows in by_group.values() for e in rows])).all()}          # ONE query for all the groups
    confirmed: Dict[Any, Set[str]] = {}
    for group_id, snapshot in db.query(GroupAudit.group_id, GroupAudit.snapshot).filter(GroupAudit.group_id.in_(list(by_group)), GroupAudit.action.in_((ACTION_SET, ACTION_CONFIRMED))).all():
        confirmed.setdefault(group_id, set()).add((snapshot or {}).get("date"))
    found: List[Group] = []
    for group_id, rows in by_group.items():
        state = read_state(db, org_id, rows[0].group, loader)
        if state.start is None or state.start.isoformat() in confirmed.get(group_id, set()):
            continue
        if asking(db, state, {str(e.membership.id): e.ledger for e in rows}, left):
            found.append(rows[0].group)
    return sorted(found, key=lambda g: (g.name or "", str(g.id)))


def open_text(count: int) -> str:
    return f"Не указано начало занятий: {count} {tx.plural(count, 'группа', 'группы', 'групп')}. Суммы могут измениться"

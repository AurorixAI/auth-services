"""ALGO-95 «Начало занятий группы» (FIRST_MONTH_THEORY sections 10, 13, 14, 15.1; ALGO95_SPEC_R2): the day the group began to work.

The START of the lessons of a group is the earliest lesson of its ORIGINAL days by the TEMPLATE (no cancellations, no moves): ``schedule_composition._seen_slots`` says which days are original, ``_first_day`` gives the day.
The one operation ``LessonsStartService.change`` moves ``validFrom`` of every original day (and the corrections of a day made before its first lesson) to a new date, in both directions; the rest of the
schedule (days written later, a day that never gave a lesson) is not touched and must stay what it was (``original_slots`` before = after, else 409 ``LESSONS_START_LATER_DAY``).  The same date typed as the answer
«no, it did not work earlier» writes a confirmation and moves nothing.

Words and numbers are the server's.  The route (``lessons_start_router``) is the money right's; the read is for everyone who sees the group (the dates of payment and the sums only for the money right)."""
from __future__ import annotations

import calendar
import logging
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
from .closed_period import ClosedPeriods
from .money_journal_actions import LESSONS_START_CHANGED
from .ops_rules import OpsError, conflict, not_found, short_name, unprocessable, unavailable
from .sheet_freeze import SheetFreeze

logger = logging.getLogger(__name__)
RETRY_TEXT = "Часть уроков на выходные дни снять не удалось: сохраните ещё раз, это доведёт дело до конца"
ACTION_SET = "lessons_start_set"
ACTION_CONFIRMED = "lessons_start_confirmed"
MAX_AHEAD_DAYS = 365
OPEN_QUESTION_ABOUT = "ALGO-95"

CHANGED_TEXT = "Начало занятий уже изменили: теперь уроки считаются с {date}. Проверьте и повторите"
NOT_EARLIER_TEXT = "Уроки уже считаются с {date}. Укажите день раньше или ответьте «Нет»"
NO_SCHEDULE_TEXT = "У группы нет расписания: сначала добавьте дни занятий"
ARCHIVED_TEXT = "Группа в архиве: начало занятий не меняется"
TOO_FAR_TEXT = "Начало занятий можно указать не позже чем через 365 дней"
MONEY_RIGHT_TEXT = "Начало занятий группы указывает владелец или администратор с доступом к деньгам"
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

    def original_slots(self) -> List[sc.Slot]:
        return [s for s in self.seen if s.original]

    def weekdays(self) -> Set[int]:
        """The ISO weekdays of the original days AS THEY ARE at their first lesson (``_first_lesson_view``)."""
        out: Set[int] = set()
        for slot in self.original_slots():
            payload = sc._first_lesson_view(slot, self.revisions.get(slot.lesson_id, ()))
            if payload.get("dayOfWeek") and schedule_rules.slot_has_time(payload):
                out.add(int(payload["dayOfWeek"]))
        return out


def read_state(db: Any, org_id: Any, group: Group, loader: Optional[ls.LedgerLoader] = None) -> GroupStart:
    """The start of ``group`` NOW: the original days among the days that gave a lesson (or will), their first lesson by the revisions the journal knows."""
    loader = loader or ls.LedgerLoader(db, str(org_id), bc.business_today())
    facts = loader._facts_of(group)
    revisions = {s.lesson_id: sc.known_revisions(facts, s.lesson_id, datetime.max) for s in facts.slots}
    seen, _view = sc._seen_slots(facts, bc.utc_now(), datetime.max, lambda lesson_id: revisions.get(lesson_id, []))
    originals = {s.lesson_id for s in seen if s.original}
    first = sc._first_day([s for s in seen if s.original], lambda lesson_id: revisions.get(lesson_id, ()), lambda lesson_id: None, ())
    recorded = [s.recorded_at for s in facts.slots if s.recorded_at > sc._FLOOR]
    stops = [written for s in seen for written, _ in facts.stops.get(s.lesson_id, ())]
    return GroupStart(group, facts, list(seen), originals, revisions, first, min(recorded, default=None), stops)


def _first_from(slot: sc.Slot, revisions: Sequence[Any], begin: date) -> Optional[date]:
    """The first lesson of a weekly day not earlier than ``begin`` by the corrections ``revisions`` laid over it (``None``: none within a year)."""
    day = begin
    for _ in range(366):
        payload = schedule_rules.revised_payload(dict(slot.base), revisions, day.isoformat())
        if payload.get("dayOfWeek") == day.isoweekday() and schedule_rules.slot_has_time(payload):
            return day
        day += timedelta(days=1)
    return None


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
    """The template lessons ``(slot id, day)`` of the days ``slots`` in ``a .. b``: from their ``valid_from``, by their corrections, outside the archive of the group; no stop (the template)."""
    found: Set[Tuple[str, date]] = set()
    for slot in slots:
        day = max(a, valid_from[slot.lesson_id])
        while day <= b:
            payload = schedule_rules.revised_payload(dict(slot.base), revisions.get(slot.lesson_id, ()), day.isoformat())
            if (payload.get("dayOfWeek") == day.isoweekday() and schedule_rules.slot_has_time(payload)
                    and not schedule_rules.lesson_is_inactive(state.facts.intervals, day.isoformat(), payload.get("startTime"))):
                found.add((slot.lesson_id, day))
            day += timedelta(days=1)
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

    @property
    def forward(self) -> bool:
        return self.target > self.old


def plan_move(state: GroupStart, typed: date, accounting_start: date) -> Plan:
    """The new start for the typed date: not earlier than the start of the accounting of the centre, then the nearest lesson of the original days on or after it."""
    assert state.start is not None
    wanted, limit_text = typed, None
    if wanted < accounting_start:
        wanted, limit_text = accounting_start, f"Раньше {_dm(accounting_start)} не нужно: с этого дня центр ведёт учёт оплат"
    slots = state.original_slots()
    valid_old = {s.lesson_id: date.fromisoformat(s.valid_from) for s in slots}
    first_old: Dict[str, date] = {}
    for slot in slots:
        found = _first_from(slot, state.revisions.get(slot.lesson_id, ()), valid_old[slot.lesson_id])
        if found is not None:
            first_old[slot.lesson_id] = found
    firsts: List[date] = []
    for slot in slots:
        if slot.lesson_id not in first_old:
            continue
        moved = _moved_revisions(state.revisions.get(slot.lesson_id, []), first_old[slot.lesson_id], wanted)
        found = _first_from(slot, moved, wanted)
        if found is not None:
            firsts.append(found)
    target = min(firsts, default=state.start)
    if limit_text is None and target != typed:
        limit_text = f"{_dm(typed)} урока нет, ближайший — {_dm(target)}"
    revisions_new = {s.lesson_id: _moved_revisions(state.revisions.get(s.lesson_id, []), first_old[s.lesson_id], target) for s in slots if s.lesson_id in first_old}
    plan = Plan(state.start, target, typed, limit_text, [s for s in slots if s.lesson_id in first_old], valid_old, first_old, revisions_new)
    low, high = min(plan.old, target), max(plan.old, target)
    old_set = _lessons(state, plan.slots, valid_old, {s.lesson_id: state.revisions.get(s.lesson_id, ()) for s in plan.slots}, low, high)
    new_set = _lessons(state, plan.slots, {s.lesson_id: target for s in plan.slots}, revisions_new, low, high)
    plan.removed = sorted(old_set - new_set, key=lambda x: (x[1], x[0]))
    plan.appeared = sorted(new_set - old_set, key=lambda x: (x[1], x[0]))
    return plan


def originals_after(state: GroupStart, target: date) -> Set[str]:
    """``original_slots`` over the days as the move would leave them: ``validFrom`` of every original day is the new start."""
    facts = []
    for slot in state.seen:
        valid_from = target.isoformat() if slot.lesson_id in state.originals else slot.valid_from
        payload = sc._first_lesson_view(slot, state.revisions.get(slot.lesson_id, ())) if slot.lesson_id in state.originals else slot.base
        facts.append(schedule_rules.SlotFact(slot.lesson_id, int(payload.get("dayOfWeek") or 0), valid_from, slot.recorded_at if slot.journaled else None))
    return schedule_rules.original_slots(facts, state.stops)


def last_allowed(state: GroupStart, plan: Plan, accounting_start: date) -> date:
    """The latest date (a lesson day) the start can be moved to without turning a day written later into an original one; the current start when none is."""
    day = plan.target - timedelta(days=1)
    while day > plan.old:
        candidate = plan_move(state, day, accounting_start)
        if candidate.target > plan.old and originals_after(state, candidate.target) == state.originals:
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


def asking(db: Any, state: GroupStart, ledgers: Dict[str, Any]) -> List[Tuple[str, Any, date]]:
    """The students of the question «the group has already worked?»: the book has MOVED his first day to the opening of the group (``own_first``); who left before the schedule was written is out;
    ``[(membership id, its ledger, own first day)]`` (``ledgers``: ``{membership id: Ledger}`` - the one of a world or of a row of the book the page has already read: no second calculation)."""
    if state.start is None or not ledgers:
        return []
    members = {str(i): left for i, left in db.query(StudentGroup.id, StudentGroup.left_at).filter(StudentGroup.group_id == state.group.id).all()}
    out: List[Tuple[str, Any, date]] = []
    for mid, ledger in ledgers.items():
        left = members.get(mid)
        if left is not None and state.first_record is not None and left < state.first_record:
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
        return {"cardText": "Начало занятий группы пока не подтверждено", "askText": None, "answerBy": None, "suggested": None}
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
        self.finish: Optional[GroupAudit] = None          # the move whose lessons on a day off are still to be taken off: ``after_write`` does it AFTER the commit (and a repeat of the request again)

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
        if plan.forward:
            self._refuse_records(org_id, group, plan, exams)
        else:
            self._refuse_overlap(org_id, group, plan)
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

    def _refuse_overlap(self, org_id: Any, group: Group, plan: Plan) -> None:
        """Backward: a lesson that appears must not cover a one-off lesson of THIS group at the same time (a future date: the usual ``TEACHER_BUSY`` of the teacher)."""
        from .lesson_teachers import LessonTeachers
        from .ops_rules import hhmm_to_minutes, minutes_overlap
        from .service import AuthService

        if not plan.appeared:
            return
        slots = {s.lesson_id: s for s in plan.slots}
        dates = {d.isoformat() for _, d in plan.appeared}
        one_offs: Dict[str, List[GroupScheduleOneOffLesson]] = {}
        for row in self.db.query(GroupScheduleOneOffLesson).filter(GroupScheduleOneOffLesson.group_id == group.id, GroupScheduleOneOffLesson.lesson_date.in_(dates)).all():
            one_offs.setdefault(row.lesson_date, []).append(row)
        for lesson_id, day in plan.appeared:
            payload = schedule_rules.revised_payload(dict(slots[lesson_id].base), plan.revisions_new.get(lesson_id, ()), day.isoformat())
            for row in one_offs.get(day.isoformat(), []):
                other = row.payload or {}
                if other.get("startTime") and minutes_overlap(hhmm_to_minutes(payload["startTime"]), hhmm_to_minutes(payload["endTime"]), hhmm_to_minutes(other["startTime"]), hhmm_to_minutes(other["endTime"])):
                    raise refuse("LESSONS_START_OVERLAP", f"Урок {_wd(day)} {payload['startTime']} совпал бы по времени с разовым уроком группы ({other['startTime']}–{other['endTime']}). Отмените или перенесите разовый урок")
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

    # ------------------------------------------------------------------------------------------------ the answer «no»
    def _confirm(self, org_id: Any, group: Group, state: GroupStart, plan: Plan, answer: Optional[str], actor_id: Any, actor_role: str, dry: bool) -> Dict[str, Any]:
        """The date is the same as it is: with the answer «no» it is written down once (a repeat writes nothing), the days are not touched; the money rows say what the students pay."""
        notes: List[Dict[str, Any]] = []
        if answer == "no":
            notes = self._answer_notes(org_id, state, asking(self.db, state, {mid: w.ledger for mid, w in ri.centre_worlds(self.db, org_id, group.id).items()}))
        out = {"dryRun": dry, "date": plan.target.isoformat(), "limitText": plan.limit_text, "datesText": None, "money": notes, "issued": None,
               "savedText": f"Записано: до {_dm(state.start)} группа не занималась" if answer == "no" else f"Уроки считаются с {_dm(state.start)}"}
        if answer == "no" and not dry and not is_confirmed(audit_lines(self.db, group.id), state.start):
            self.db.add(GroupAudit(org_id=group.org_id, group_id=group.id, actor_id=UUID(str(actor_id)), actor_role=actor_role if actor_role in ("owner", "admin", "teacher") else "admin", action=ACTION_CONFIRMED,
                                   assigned_teacher_id=group.teacher_id, snapshot={"date": state.start.isoformat(), "text": f"До {_dm(state.start)} группа не занималась"}))
            self.db.commit()
        if not dry:
            self.finish = self._unfinished(group)          # a repeat of the request finishes what a failed one left (the lessons on a day off)
        return out

    def _unfinished(self, group: Group) -> Optional[GroupAudit]:
        """The last move of the start that has lessons on a day off not taken off yet (``dayOffsApplied`` false); a later move or none: nothing is left."""
        moves = [line for line in audit_lines(self.db, group.id) if line.action == ACTION_SET]
        if not moves:
            return None
        snap = moves[-1].snapshot or {}
        return moves[-1] if snap.get("appeared") and snap.get("dayOffsApplied") is False else None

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
                notes.append(f"{who} — {tx.num(amount)}, {part} {tx.plural(part, 'урок', 'урока', 'уроков')} из {whole}" if amount else f"{who} — 0")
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
        holiday_rows = self._write_schedule(group, plan)
        self.db.flush()
        changed = freeze.measure()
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
                                                                               "dayOffsApplied": not plan.appeared})
        self.db.add(line)
        self.db.add(OrgMoneyAudit(org_id=UUID(str(org_id)), actor_id=UUID(str(actor_id)), action=LESSONS_START_CHANGED, occurred_at=bc.utc_now(),
                                  details={"text": text, "groupId": str(group.id), "from": plan.old.isoformat(), "to": plan.target.isoformat(), "actorRole": actor_role, "total": 0}))
        self.finish = line if plan.appeared else None
        self.db.commit()
        return out

    def _write_schedule(self, group: Group, plan: Plan) -> List[Dict[str, Any]]:
        """The days move: ``validFrom`` of every original day = the new start; the corrections made before its first lesson move with it; the holiday rows of the lessons that are gone are taken off (with a trace);
        the decisions about the new lessons of the days that were «waiting» become «free / include»."""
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
        for row in self.db.query(LessonSeriesDecision).filter(LessonSeriesDecision.group_id == group.id, LessonSeriesDecision.lesson_id.in_(moved)).all():
            now = bc.utc_now()
            if row.students == "wait":
                row.students, row.students_at = "free", now
            if row.payroll == "wait":
                row.payroll, row.payroll_at = "include", now
        return removed_rows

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

        deltas: Dict[date, Dict[str, Tuple[int, int]]] = {}
        quiet: Dict[date, Dict[date, int]] = {}
        later = max(plan.old, plan.target)
        for mid, before in was.items():
            a, b = months(before), months(now.get(mid))
            for month in sorted(set(a) | set(b)):
                if a.get(month, 0) != b.get(month, 0):
                    deltas.setdefault(month, {})[mid] = (a.get(month, 0), b.get(month, 0))
        names = {str(s.id): " ".join(p for p in (s.last_name, s.first_name) if p) for s in self.db.query(Student).filter(Student.id.in_([UUID(w.student_id) for w in was.values()])).all()} if was else {}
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
        for month in sorted(set(deltas) | set(quiet)):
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
            blocks.append({"title": f"Сумма за {tx.MONTHS_NOMINATIVE[month.month - 1]}:", "rows": rows, "notes": notes})
        return blocks

    def _is_open(self, membership_id: str) -> bool:
        return bool(self.db.query(StudentGroup.is_active).filter(StudentGroup.id == UUID(membership_id)).scalar())

    # ------------------------------------------------------------------------------------------------ after the commit
    def after_write(self, org_id: Any, group_id: Any, actor_id: Any) -> Optional[str]:
        """AFTER the commit (``apply_to_lesson`` commits by itself and rolls back on a failure): the lessons that appeared on a day off of the centre are taken off like the day off's own, past dates included.  The move
        stands whatever happens here; a failure leaves ``dayOffsApplied`` false and answers a sentence - the SAME request again (the repeat of the save) finishes it (what is already cancelled stays).  Returns that sentence."""
        line = self.finish
        if line is None:
            return None
        from .days_off import DaysOffService
        from .service import AuthService

        by_lesson: Dict[str, List[date]] = {}
        for item in (line.snapshot or {}).get("appeared") or []:
            by_lesson.setdefault(item["lessonId"], []).append(date.fromisoformat(item["date"]))
        line_id = line.id
        try:
            for lesson_id, days in by_lesson.items():
                DaysOffService(AuthService(self.db)).apply_to_lesson(org_id, str(actor_id), group_id, lesson_id, min(days), max(days), allow_past=True)
            done = self.db.query(GroupAudit).filter(GroupAudit.id == line_id).with_for_update().first()
            done.snapshot = {**(done.snapshot or {}), "dayOffsApplied": True}
            self.db.commit()
        except Exception:          # noqa: BLE001 - the start is written and stays; the lessons on a day off are finished by the next save
            self.db.rollback()
            logger.exception("lessons start: the lessons that appeared on a day off were not taken off group=%s", group_id)
            return RETRY_TEXT
        return None


WEEKDAYS_ACCUSATIVE = ("понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье")


def _day_words(slots: Sequence[sc.Slot], state: GroupStart) -> str:
    """The days in words a person understands (the accusative: «среду», «пятницу и субботу»)."""
    names = []
    for slot in slots:
        payload = sc._first_lesson_view(slot, state.revisions.get(slot.lesson_id, ()))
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
        if e.group.status == "active":
            by_group.setdefault(e.group.id, []).append(e)
    if not by_group:
        return []
    confirmed: Dict[Any, Set[str]] = {}
    for group_id, snapshot in db.query(GroupAudit.group_id, GroupAudit.snapshot).filter(GroupAudit.group_id.in_(list(by_group)), GroupAudit.action.in_((ACTION_SET, ACTION_CONFIRMED))).all():
        confirmed.setdefault(group_id, set()).add((snapshot or {}).get("date"))
    found: List[Group] = []
    for group_id, rows in by_group.items():
        state = read_state(db, org_id, rows[0].group, loader)
        if state.start is None or state.start.isoformat() in confirmed.get(group_id, set()):
            continue
        if asking(db, state, {str(e.membership.id): e.ledger for e in rows}):
            found.append(rows[0].group)
    return sorted(found, key=lambda g: (g.name or "", str(g.id)))


def open_text(count: int) -> str:
    return f"Не указано начало занятий: {count} {tx.plural(count, 'группа', 'группы', 'групп')}. Суммы могут измениться"

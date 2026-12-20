"""
LEDGER-FREEZE А1: the COMPOSITION of a period - the weekly slots of a group that are in the price of one period of one student.

The decision (08.12, Р2): what the centre and the family agreed on is the schedule that was WRITTEN DOWN when they agreed.  The moment ``T`` of the agreement of a period is the later of two: the start of the period
(00:00 of the business day) and the moment the student was written down (``Stay.joined_at``); the core (``billing_ledger``) works it out and asks this module for the composition at ``T``.

* ALGO-94 (FIRST_MONTH_THEORY sections 13 and 14): the agreement SEES the schedule as it was written - a participation closed by a LEAVING at the moment it closed, an open one as it stands now, one closed by a TRANSFER (the cash was not paid
  out, the rest is recounted in the new group) as it stands now (theory 14.3, simplified).  The moment ``T`` is not earlier than 00:00 of the first lesson
  of the group (``_group_start``: before it the schedule is a draft); a day written later is read by its real schedule, only an original day has the view of its first lesson (14.1).  A weekday that never gave a lesson and never will (every line of its stop leaves it no lesson) is not seen when the stop is known to the agreement at its moment ``T`` or was written not later than the
  calendar day after the day itself was written; a weekday written after the closing is not seen.  The seen days are chosen FIRST, the original ones are worked out over them (``schedule_rules.original_slots``); a day corrected before its first
  lesson is read as it was at that lesson;
* a slot is in the composition when it was written down not later than ``T`` (``recorded_at``: the line ``GroupAudit(lesson_added)`` of the slot, else 00:00 of its ``validFrom``); the slots of the ORIGINAL schedule of the group
  (``schedule_rules.original_slots``: written with the first schedule, each from its first lesson that could still be held) are in it always - the first schedule describes the work the group already does; the one exception: every stay of the student in the period closed before the earliest seen slot
  was written down - the composition is EMPTY (the period goes by days, as a group with no schedule);
* the DENOMINATOR (``pattern``) of the composition is the weekly template of its slots inside the period: a slot that is not original from its ``validFrom``; up to the stop AS IT WAS WRITTEN at ``T`` (the last line
  ``GroupScheduleAudit(recurring_end)`` of the slot written not after ``T`` - a stop written or moved later does not move it); the day and the time of the slot are those it had at ``T`` (the revisions written not after ``T``,
  laid over by their dates); a move of a day (a revision of the same slot) is the same slot;
* the NUMERATOR (``starts``) is the real lessons of the slots of the composition (``LedgerLoader._lesson_starts`` filtered by ``holds``).

ONE function, ``Composition``, is read by every reader of the denominator (the cell of the common month, the share of a leaving and of a transfer, the price of a lesson of a deduction, the cancellations of regular lessons, the
windows of a preview); there is no second formula of the denominator.  ``outside`` is the seam of the lessons of the slots that are NOT in the composition («урок вне состава для этого ученика и периода»): until the decision of
a series (part В) such a lesson behaves like an additional lesson that waits for a decision - free for the student, «ждёт решения» in the payroll.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import billing_ledger as bl
from . import business_clock as bc
from . import schedule_rules

AUDIT_START_CONFIRMED = "lessons_start_confirmed"      # ALGO-95: the line of the journal of the group «the group did not work before this first lesson» (``snapshot['date']`` = the first lesson that was asked about)
AUDIT_LESSON_ADDED = "lesson_added"      # the line of the journal of the group that ``schedule_rules`` writes when a slot is added (``GroupAudit.snapshot['lessonId']``)


def day_start(day: date) -> datetime:
    """00:00 of a business day as the moment of the clock of the stays (naive UTC)."""
    return bc.business_wall_to_utc(datetime.combine(day, time.min))


@dataclass(frozen=True)
class Slot:
    """A weekly slot of a group as the composition reads it."""

    lesson_id: str
    valid_from: str          # its own ``validFrom`` (ISO): the day it gives lessons from
    recorded_at: datetime    # when it was written down (naive UTC)
    base: Dict[str, Any]     # the payload of the slot (``AuthService._slot_payload``)
    original: bool = False   # of the original schedule of the days an agreement SEES (worked out per agreement in ``_seen_slots``, never here): in every composition
    journaled: bool = True   # the slot has a line ``lesson_added`` of the journal (``recorded_at`` is the moment of that line, not the 00:00 of its ``validFrom``)
    emptied_at: Optional[datetime] = None      # ALGO-94: when the slot became a day that never gave a lesson and never will (the first line of its stop that leaves it no lesson, ``datetime.min`` = a stop with no line), else ``None``


@dataclass(frozen=True)
class GroupFacts:
    """What the composition of one group is made from (read once per loader)."""

    slots: Tuple[Slot, ...]
    stops: Dict[str, Tuple[Tuple[datetime, str], ...]]            # lesson id -> ``(written at, effective date)`` of every line ``recurring_end`` of the slot, in time
    revisions: Dict[str, Tuple[Any, ...]]                          # lesson id -> the ``recurring`` revisions (``GroupScheduleOverride`` rows) by their dates
    # Р1 (MONEY-ISSUED Д-Р): the lines of the journal of the revisions - lesson id -> effective date -> ``(written at, payload after)`` in time.  A revision of the SAME date is rewritten in place (the row has only the last
    # payload); what was known at a moment is read from here, a revision with no line (written before the journal, by hand) from the row itself
    lines: Dict[str, Dict[str, Tuple[Tuple[datetime, Any], ...]]] = field(default_factory=dict)
    intervals: Tuple[Tuple[datetime, Optional[datetime]], ...] = ()        # the intervals in which the group is archived: no lesson of the slots in them
    # ALGO-103 R6 (theory 15.3): the first lesson the staff CONFIRMED («the group did not work before it»: the date of the last line ``lessons_start_confirmed``); ``None`` = no answer.  It holds only for that very first lesson
    confirmed_start: Optional[date] = None

    @property
    def ids(self) -> Set[str]:
        return {s.lesson_id for s in self.slots}


def facts_of(group: Any, added: Dict[str, datetime], stops: Dict[str, List[Tuple[datetime, str]]], overrides: Iterable[Any], lines: Optional[Dict[str, Dict[str, List[Tuple[datetime, Any]]]]] = None, confirmed_start: Optional[date] = None) -> GroupFacts:
    """The facts of ``group``: ``added`` = ``{lesson id: when the line lesson_added was written}``, ``stops`` = the lines ``recurring_end`` of its slots, ``overrides`` = its schedule overrides (the ``recurring`` ones are kept)."""
    from .service import AuthService  # lazy: service is heavy

    raw = [s for s in (getattr(group, "schedule", None) or []) if isinstance(s, dict)]
    revisions: Dict[str, List[Any]] = {}
    stops = {k: list(v) for k, v in stops.items()}
    for o in overrides:
        if o.scope == "recurring":
            revisions.setdefault(o.lesson_id, []).append(o)
        elif o.scope == "recurring_end" and o.lesson_id not in stops:
            stops[o.lesson_id] = [(datetime.min, o.effective_date)]      # a stop with no line of the journal (written before the journal / by hand): known always
    ids = [AuthService._lesson_id_for_slot(group, s) for s in raw]
    owns = [schedule_rules.slot_valid_from(group, s) for s in raw]
    payloads = [AuthService._slot_payload(s) for s in raw]
    stops_sorted = {k: tuple(sorted(v)) for k, v in stops.items()}
    revisions_sorted = {k: tuple(sorted(v, key=lambda o: (o.effective_date, o.created_at or datetime.min))) for k, v in revisions.items()}
    slots: List[Slot] = []
    for lesson_id, own, payload in zip(ids, owns, payloads):
        slots.append(Slot(lesson_id, own, added.get(lesson_id) or (datetime.min if own <= "0001-01-01" else day_start(date.fromisoformat(own))), payload,      # no line: 00:00 of its validFrom (a slot of before the journal: always known)
                          journaled=lesson_id in added, emptied_at=_emptied_at(own, payload, stops_sorted.get(lesson_id, ()), revisions_sorted.get(lesson_id, ()))))
    return GroupFacts(
        tuple(slots), stops_sorted, revisions_sorted,
        {lesson: {day: tuple(sorted(rows, key=lambda x: x[0])) for day, rows in by_day.items()} for lesson, by_day in (lines or {}).items()}, tuple(schedule_rules.parse_intervals(group)), confirmed_start)


@dataclass(frozen=True)
class Revision:
    """A revision of a weekly slot AS KNOWN at a moment: the date it acts from, the payload and when that version was written (``schedule_rules.revised_payload`` reads ``effective_date`` and ``payload``)."""

    effective_date: str
    payload: Any
    written: datetime


def known_revisions(facts: GroupFacts, lesson_id: str, moment: datetime) -> List[Revision]:
    """Р1: the revisions of a slot as they stood at ``moment``.  By the JOURNAL: for every date a revision acts from, the last line written not after the moment (a date written only later is not known; a date rewritten in place
    is read in the version it had).  A revision with no line of the journal (before the journal, by hand) is read from its row (``created_at``, ``payload``)."""
    out: List[Revision] = []
    by_day = facts.lines.get(lesson_id, {})
    for row in facts.revisions.get(lesson_id, ()):
        rows = by_day.get(row.effective_date)
        if rows:
            seen = [x for x in rows if x[0] <= moment]
            if seen:
                out.append(Revision(row.effective_date, seen[-1][1], seen[-1][0]))
        elif (row.created_at or datetime.min) <= moment:
            out.append(Revision(row.effective_date, row.payload, row.created_at or datetime.min))
    return out


MISTAKE_WINDOW_DAYS = 1                  # ALGO-94: a day taken off within the calendar day after it was written is a mistake of the writing, not a change of the work of the group
FIRST_LESSON_SPAN_DAYS = 60              # how far from its ``validFrom`` the first lesson of a weekly slot is looked for
_FLOOR = datetime(2000, 1, 1)            # a moment that stands for «always» (``datetime.min`` of a line with no journal) where a calendar day is asked


def _has_lesson(valid_from: str, base: Dict[str, Any], revisions: Sequence[Any], end: str) -> bool:
    """Does a weekly slot give a lesson from ``valid_from`` up to ``end`` (exclusive) by its revisions?  The days of a slot are the days of its weekday as the revisions lay it over (no archive, no stop)."""
    day = date.fromisoformat(valid_from)
    last = date.fromisoformat(end)
    while day < last:
        payload = schedule_rules.revised_payload(base, revisions, day.isoformat())
        if payload["dayOfWeek"] == day.isoweekday() and schedule_rules.slot_has_time(payload):
            return True
        day += timedelta(days=1)
    return False


def _emptied_at(valid_from: str, base: Dict[str, Any], stops: Sequence[Tuple[datetime, str]], revisions: Sequence[Any]) -> Optional[datetime]:
    """ALGO-94: the moment a slot became a day that gave no lesson and never will - the first line of its stop (in time) after which no lesson is left between ``valid_from`` and the date the stop acts from; ``None`` = it has lessons."""
    for written, effective in stops:
        if not _has_lesson(valid_from, base, revisions, effective):
            return written
    return None


def _group_start(facts: GroupFacts, shared: Optional[Dict[Any, Any]], group_key: Any) -> datetime:
    """ALGO-94 (theory 14.2): 00:00 of the day of the first lesson of the group by its days that gave a lesson (with their corrections); before it the schedule is a draft and no agreement is earlier.  ``datetime.min`` = no such day."""
    key = ("first lesson", group_key)
    if shared is not None and key in shared:
        return shared[key]
    first = _first_day([s for s in facts.slots if s.emptied_at is None], lambda lesson_id: facts.revisions.get(lesson_id, ()), lambda lesson_id: None, ())
    answer = day_start(first) if first is not None else datetime.min
    if shared is not None:
        shared[key] = answer
    return answer


def _first_day(slots: Sequence[Slot], revisions_of: Callable[[str], Sequence[Any]], stop_of: Callable[[str], Optional[str]], intervals: Sequence[Tuple[datetime, Optional[datetime]]]) -> Optional[date]:
    """ALGO-94 / ALGO-103: THE first lesson of a set of weekly days - the earliest lesson any of them gave (with their corrections, their stop, outside the archive ``intervals``); a day that is not dated (``validFrom`` of the floor) has none.
    ``None`` = no lesson.  The one function of «the group began» (``_group_start``: the moment before which the schedule is a draft) and of ``Composition.first_lesson`` (the day the month of the opening is counted from)."""
    first: List[date] = []
    for slot in slots:
        if slot.valid_from > _FLOOR.date().isoformat():
            begin = date.fromisoformat(slot.valid_from)
            days = _slot_days(slot, begin, begin + timedelta(days=FIRST_LESSON_SPAN_DAYS), stop_of(slot.lesson_id), revisions_of(slot.lesson_id), intervals, lambda day, payload: None, True)
            if days:
                first.append(days[0][0])
    return min(first, default=None)


def _first_lesson_view(slot: Slot, known: Sequence[Any]) -> Dict[str, Any]:
    """ALGO-94: the payload of a slot as it was at its FIRST lesson (the revisions known to the agreement laid over it): a day corrected before it was held is the corrected day from the beginning.  No revision known: the payload itself."""
    if not known:
        return slot.base
    day = date.fromisoformat(slot.valid_from)
    for _ in range(FIRST_LESSON_SPAN_DAYS):
        payload = schedule_rules.revised_payload(slot.base, known, day.isoformat())
        if payload["dayOfWeek"] == day.isoweekday() and schedule_rules.slot_has_time(payload):
            return payload
        day += timedelta(days=1)
    return slot.base


def composition_of(facts: GroupFacts, moment: datetime, closed_at: Optional[datetime], lessons: Callable[[date, date, bool, bool], Sequence[Dict[str, Any]]],
                   start_of: Callable[[Dict[str, Any]], Optional[datetime]], occurrence_start: Callable[[date, Dict[str, Any]], Optional[datetime]],
                   shared: Optional[Dict[Any, Any]] = None, group_key: Any = None, by_transfer: bool = False) -> bl.Composition:
    """The composition of a period of the agreement moment ``moment`` (``closed_at``: when the last stay of the student in the period closed, ``None`` = he is still in it; ``by_transfer``: it was closed by a TRANSFER - no cash was paid out, the rest is recounted in the new group: the agreement then sees the schedule as it stands now, as an open one).  ``moment`` is raised to 00:00 of the first lesson of the group (theory 14.2: before it the schedule is a draft).  ``lessons(a, b, regular, pattern)`` = the lessons of the
    group that count for a share (resolved occurrences: the numerator before the composition filters it; ``pattern``: the one-off lessons that stand in the old denominator), ``start_of(item)`` = the start of one of them, ``occurrence_start(day, payload)`` = the start of a lesson by a payload.
    ``shared`` + ``group_key``: the memory of ONE loader (never of a module, never between requests) - the pattern of a window is worked out once for the same group, window, kept slots and their stops / known revisions (the answer is a tuple)."""
    horizon = datetime.max if closed_at is None or by_transfer else closed_at       # ALGO-94: the agreement sees what was written not later than this
    moment = max(moment, min(_group_start(facts, shared, group_key), horizon))      # ALGO-103 R6: a draft ends at the first lesson, but a closed agreement is never moved past its own closing by what was written after it
    state: Dict[str, Tuple[Optional[str], List[Any]]] = {}      # lesson id of a kept slot -> (its stop, the revisions known) as they were at ``moment`` (worked out once for the composition)

    def known_of(lesson_id: str) -> Tuple[Optional[str], List[Any]]:
        if lesson_id not in state:
            state[lesson_id] = (_stop_at(facts.stops.get(lesson_id, ()), moment), known_revisions(facts, lesson_id, moment))
        return state[lesson_id]

    seen, view = _seen_slots(facts, moment, horizon, lambda lesson_id: known_of(lesson_id)[1], shared, group_key)
    empty = closed_at is not None and closed_at < min((s.recorded_at for s in seen), default=datetime.max)      # А1.3: every stay closed before the first seen slot was written down - the group had no schedule for him
    ids = facts.ids          # ALL the days of the group: a lesson of a day this agreement does not see is «outside», never «a one-off»
    kept = {s.lesson_id for s in seen if not empty and (s.original or s.recorded_at <= moment)}

    def holds(lesson_id: str) -> bool:
        return lesson_id not in ids or lesson_id in kept        # a one-off lesson is no slot: the old rules decide it

    days_key: List[Any] = []

    def same_days() -> Tuple[Any, ...]:
        """What makes two compositions of one group say the same days: the kept slots with their view, the stop known and the revisions known (the key of the memory of the loader)."""
        if not days_key:
            days_key.append((frozenset(kept), tuple((s.lesson_id, s.original, (None if view[s.lesson_id] is s.base else tuple(sorted((k, str(v)) for k, v in view[s.lesson_id].items()))), known_of(s.lesson_id)[0], tuple((r.effective_date, r.written) for r in known_of(s.lesson_id)[1])) for s in seen if s.lesson_id in kept)))
        return days_key[0]

    memo: Dict[Tuple[str, date, date, bool], Sequence[Tuple[date, Optional[datetime]]]] = {}       # the readers ask the same window again and again (a leaving, a cell, a window of a preview)

    def real(a: date, b: date, regular: bool = False) -> Sequence[Tuple[date, Optional[datetime]]]:
        if ("real", a, b, regular) not in memo:
            memo["real", a, b, regular] = [(date.fromisoformat(item["occurrenceDate"]), start_of(item)) for item in lessons(a, b, regular, False) if item.get("isOneOff") or holds(str(item["id"]))]
        return memo["real", a, b, regular]

    def template(a: date, b: date, regular: bool = False) -> Sequence[Tuple[date, Optional[datetime]]]:
        if ("template", a, b, regular) not in memo:
            memo["template", a, b, regular] = _template(a, b, regular)
        return memo["template", a, b, regular]

    def _template(a: date, b: date, regular: bool) -> Tuple[Tuple[date, Optional[datetime]], ...]:
        key = None
        if shared is not None:          # the same group, window and kept slots with the same stops and the same known revisions give the same lessons (the revisions known only grow with the moment: their number says which)
            key = ("template", group_key, a, b, regular, same_days())
            if key in shared:
                return shared[key]
        found: List[Tuple[date, Optional[datetime]]] = []
        for slot in seen:
            if slot.lesson_id not in kept:
                continue
            begin = None if slot.original else date.fromisoformat(slot.valid_from)
            stop, known = known_of(slot.lesson_id)
            day = a if begin is None else max(a, begin)
            while day <= b:
                if stop is None or day.isoformat() < stop:
                    payload = schedule_rules.revised_payload(dict(view[slot.lesson_id]), known, day.isoformat())
                    if payload["dayOfWeek"] == day.isoweekday() and schedule_rules.slot_has_time(payload):
                        found.append((day, occurrence_start(day, payload)))
                day += timedelta(days=1)
        if not regular:         # a cell that began before ``REGULAR_SCHEDULE_FROM`` counts the ordinary one-off lessons in the denominator, as before (they are no slot)
            found.extend((date.fromisoformat(item["occurrenceDate"]), start_of(item)) for item in lessons(a, b, False, True) if item.get("isOneOff"))
        answer = tuple(sorted(found, key=lambda x: (x[0], x[1] or datetime.min)))
        if key is not None:
            shared[key] = answer
        return answer

    def agreed(a: date, b: date, regular: bool = False) -> Sequence[Tuple[date, Optional[datetime]]]:
        if ("agreed", a, b, regular) not in memo:
            memo["agreed", a, b, regular] = _agreed(a, b, regular)
        return memo["agreed", a, b, regular]

    def _agreed(a: date, b: date, regular: bool) -> Tuple[Tuple[date, Optional[datetime]], ...]:
        """Р1: the AGREED lessons - those of the kept slots by the schedule written at the moment of the agreement (the revisions of the journal known then), counted from the REAL start of the slot (``validFrom``, the original ones too),
        up to the stop that stands NOW (a stop moves only earlier, so it only takes lessons away; the stop known at the moment too), without the lessons that fall into an archive of the group (as ``starts``).  The ordinary one-off
        lessons (a cell before ``REGULAR_SCHEDULE_FROM``) are the same facts as in ``starts``.  Always inside ``pattern``: the same slots, the same revisions, a stop that is not later."""
        key = None
        if shared is not None:
            key = ("agreed", group_key, a, b, regular, tuple((s.lesson_id, tuple((r.effective_date, r.written) for r in known_of(s.lesson_id)[1])) for s in seen if s.lesson_id in kept))
            if key in shared:
                return shared[key]
        found: List[Tuple[date, Optional[datetime]]] = []
        for slot in seen:
            if slot.lesson_id not in kept:
                continue
            known_stop, known = known_of(slot.lesson_id)
            stop = min((x for x in (known_stop, _stop_at(facts.stops.get(slot.lesson_id, ()), datetime.max)) if x), default=None)
            found.extend(_slot_days(slot, a, b, stop, known, facts.intervals, occurrence_start))
        if not regular:
            found.extend((date.fromisoformat(item["occurrenceDate"]), start_of(item)) for item in lessons(a, b, False, False) if item.get("isOneOff"))
        answer = tuple(sorted(found, key=lambda x: (x[0], x[1] or datetime.min)))
        if key is not None:
            shared[key] = answer
        return answer

    # ALGO-103 (15.1): the first lesson of the group by the days of THIS composition (the seen days that are kept, their corrections and stop known at the moment, outside the archive); ``None`` = none
    first_key = ("first lesson of the days", group_key, same_days())
    if shared is not None and first_key in shared:
        first = shared[first_key]
    else:
        first = _first_day([s for s in seen if s.lesson_id in kept], lambda lesson_id: known_of(lesson_id)[1], lambda lesson_id: known_of(lesson_id)[0], facts.intervals)
        if shared is not None:
            shared[first_key] = first
    return bl.Composition(holds=holds, starts=real, pattern=template, agreed=agreed, first_lesson=first, first_written=min((bc.utc_to_business_date(max(s.recorded_at, _FLOOR)) for s in facts.slots if s.recorded_at <= horizon), default=None), confirmed_start=facts.confirmed_start)


def _seen_slots(facts: GroupFacts, moment: datetime, horizon: datetime, known: Callable[[str], Sequence[Any]], shared: Optional[Dict[Any, Any]] = None,
                group_key: Any = None) -> Tuple[List[Slot], Dict[str, Dict[str, Any]]]:
    """ALGO-94 (theory section 13): the days an agreement of the moment ``moment`` that sees what was written up to ``horizon`` has - FIRST the seen days are chosen, THEN the original ones are worked out over them.  Not seen: a day written after
    ``horizon``; a day that never gave a lesson and never will (``Slot.emptied_at``) when that stop was written not later than ``moment`` or (within ``horizon``) not later than the calendar day after the day itself was written.  Returns the
    seen slots with ``original`` worked out and the payload of each as it stood at its first lesson (``known`` = the revisions known to the agreement).  ``shared`` + ``group_key``: the memory of one loader - the answer is the same for the
    same group, the same seen days, the same stops written within the ``horizon`` and the same known revisions."""
    window = timedelta(days=MISTAKE_WINDOW_DAYS)
    rest: List[Slot] = []
    for slot in facts.slots:
        if slot.recorded_at > horizon:
            continue
        gone = slot.emptied_at
        if gone is not None and (gone <= moment or (gone <= horizon and bc.utc_to_business_date(max(gone, _FLOOR)) <= bc.utc_to_business_date(max(slot.recorded_at, _FLOOR)) + window)):
            continue
        rest.append(slot)
    revised = {s.lesson_id: known(s.lesson_id) for s in rest if s.lesson_id in facts.revisions}
    stops = [written for s in rest for written, _ in facts.stops.get(s.lesson_id, ()) if written <= horizon]
    key = None
    if shared is not None:
        key = ("seen", group_key, tuple(s.lesson_id for s in rest), tuple(stops), tuple((i, tuple((r.effective_date, r.written) for r in known_of)) for i, known_of in revised.items()))
        if key in shared:
            return shared[key]
    view = {s.lesson_id: _first_lesson_view(s, revised.get(s.lesson_id, ())) for s in rest}
    original = schedule_rules.original_slots(
        [schedule_rules.SlotFact(s.lesson_id, int(view[s.lesson_id].get("dayOfWeek") or 0), s.valid_from, s.recorded_at if s.journaled else None) for s in rest], stops)
    view = {s.lesson_id: view[s.lesson_id] if s.lesson_id in original else s.base for s in rest}      # 14.1: the view «as at the first lesson» belongs to an ORIGINAL day only; an added day is read by its real schedule
    answer = ([replace(s, original=s.lesson_id in original) for s in rest], view)
    if key is not None:
        shared[key] = answer
    return answer


def _slot_days(slot: Slot, a: date, b: date, stop: Optional[str], known: Sequence[Any], intervals: Sequence[Tuple[datetime, Optional[datetime]]],
               occurrence_start: Callable[[date, Dict[str, Any]], Optional[datetime]], first_only: bool = False) -> List[Tuple[date, Optional[datetime]]]:
    """The lessons of ONE weekly slot in ``a .. b`` by the schedule ``known`` (the revisions laid over by their dates), from its real ``validFrom`` up to ``stop`` (exclusive), outside the archive of the group.  ``first_only``: stop at the first one."""
    found: List[Tuple[date, Optional[datetime]]] = []
    day = max(a, date.fromisoformat(slot.valid_from))
    while day <= b:
        if stop is None or day.isoformat() < stop:
            payload = schedule_rules.revised_payload(dict(slot.base), known, day.isoformat())
            if payload["dayOfWeek"] == day.isoweekday() and schedule_rules.slot_has_time(payload) and not schedule_rules.lesson_is_inactive(intervals, day.isoformat(), payload.get("startTime")):
                found.append((day, occurrence_start(day, payload)))
                if first_only:
                    break
        day += timedelta(days=1)
    return found


def slot_lessons(facts: GroupFacts, lesson_id: str, moment: datetime, a: date, b: date, occurrence_start: Callable[[date, Dict[str, Any]], Optional[datetime]]) -> List[Tuple[date, Optional[datetime]]]:
    """Р1, «Новые уроки»: the lessons of the slot ``lesson_id`` in ``a .. b`` by the schedule that stood at ``moment`` (the moment of the decision «платно»): the revisions and the stop known then.  The number of the lessons
    a student of a period can be charged for does not grow when the day of the series is changed later."""
    slot = next((s for s in facts.slots if s.lesson_id == lesson_id), None)
    if slot is None:
        return []
    return _slot_days(slot, a, b, _stop_at(facts.stops.get(lesson_id, ()), moment), known_revisions(facts, lesson_id, moment), facts.intervals, occurrence_start)


def _stop_at(lines: Sequence[Tuple[datetime, str]], moment: datetime) -> Optional[str]:
    """The stop of a slot as it was written at ``moment``: the effective date of the last line written not after it (``None`` = no stop)."""
    known = [effective for written, effective in lines if written <= moment]
    return known[-1] if known else None


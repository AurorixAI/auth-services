"""
LEDGER-FREEZE А1: the COMPOSITION of a period - the weekly slots of a group that are in the price of one period of one student.

The decision (08.12, Р2): what the centre and the family agreed on is the schedule that was WRITTEN DOWN when they agreed.  The moment ``T`` of the agreement of a period is the later of two: the start of the period
(00:00 of the business day) and the moment the student was written down (``Stay.joined_at``); the core (``billing_ledger``) works it out and asks this module for the composition at ``T``.

* a slot is in the composition when it was written down not later than ``T`` (``recorded_at``: the line ``GroupAudit(lesson_added)`` of the slot, else 00:00 of its ``validFrom``); the slots of the ORIGINAL schedule of the group
  (``schedule_rules.ORIGINAL_SCHEDULE_DAYS``) are in it always - the first schedule describes the work the group already does; the one exception: every stay of the student in the period closed before the earliest slot of
  the group was written down - the composition is EMPTY (the period goes by days, as a group with no schedule);
* the DENOMINATOR (``pattern``) of the composition is the weekly template of its slots inside the period: a slot that is not original from its ``validFrom``; up to the stop AS IT WAS WRITTEN at ``T`` (the last line
  ``GroupScheduleAudit(recurring_end)`` of the slot written not after ``T`` - a stop written or moved later does not move it); the day and the time of the slot are those it had at ``T`` (the revisions written not after ``T``,
  laid over by their dates); a move of a day (a revision of the same slot) is the same slot;
* the NUMERATOR (``starts``) is the real lessons of the slots of the composition (``LedgerLoader._lesson_starts`` filtered by ``holds``).

ONE function, ``Composition``, is read by every reader of the denominator (the cell of the common month, the share of a leaving and of a transfer, the price of a lesson of a deduction, the cancellations of regular lessons, the
windows of a preview); there is no second formula of the denominator.  ``outside`` is the seam of the lessons of the slots that are NOT in the composition («урок вне состава для этого ученика и периода»): until the decision of
a series (part В) such a lesson behaves like an additional lesson that waits for a decision - free for the student, «ждёт решения» in the payroll.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import billing_ledger as bl
from . import business_clock as bc
from . import schedule_rules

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
    original: bool           # of the original schedule of the group: in every composition
    base: Dict[str, Any]     # the payload of the slot (``AuthService._slot_payload``)


@dataclass(frozen=True)
class GroupFacts:
    """What the composition of one group is made from (read once per loader)."""

    slots: Tuple[Slot, ...]
    stops: Dict[str, Tuple[Tuple[datetime, str], ...]]            # lesson id -> ``(written at, effective date)`` of every line ``recurring_end`` of the slot, in time
    revisions: Dict[str, Tuple[Any, ...]]                          # lesson id -> the ``recurring`` revisions (``GroupScheduleOverride`` rows) by their dates
    first_recorded: Optional[datetime]                             # when the EARLIEST slot of the group was written down

    @property
    def ids(self) -> Set[str]:
        return {s.lesson_id for s in self.slots}


def facts_of(group: Any, added: Dict[str, datetime], stops: Dict[str, List[Tuple[datetime, str]]], overrides: Iterable[Any]) -> GroupFacts:
    """The facts of ``group``: ``added`` = ``{lesson id: when the line lesson_added was written}``, ``stops`` = the lines ``recurring_end`` of its slots, ``overrides`` = its schedule overrides (the ``recurring`` ones are kept)."""
    from .service import AuthService  # lazy: service is heavy

    raw = [s for s in (getattr(group, "schedule", None) or []) if isinstance(s, dict)]
    with schedule_rules.ignoring_valid_from():
        pattern_from = {id(s): schedule_rules.slot_valid_from(group, s) for s in raw}
    slots: List[Slot] = []
    for s in raw:
        lesson_id = AuthService._lesson_id_for_slot(group, s)
        own = schedule_rules.slot_valid_from(group, s)
        slots.append(Slot(lesson_id, own, added.get(lesson_id) or (datetime.min if own <= "0001-01-01" else day_start(date.fromisoformat(own))), pattern_from[id(s)] == "0001-01-01", AuthService._slot_payload(s)))      # no line: 00:00 of its validFrom (a slot of before the journal: always known)
    revisions: Dict[str, List[Any]] = {}
    stops = {k: list(v) for k, v in stops.items()}
    for o in overrides:
        if o.scope == "recurring":
            revisions.setdefault(o.lesson_id, []).append(o)
        elif o.scope == "recurring_end" and o.lesson_id not in stops:
            stops[o.lesson_id] = [(datetime.min, o.effective_date)]      # a stop with no line of the journal (written before the journal / by hand): known always
    return GroupFacts(
        tuple(slots), {k: tuple(sorted(v)) for k, v in stops.items()}, {k: tuple(sorted(v, key=lambda o: (o.effective_date, o.created_at or datetime.min))) for k, v in revisions.items()},
        min((s.recorded_at for s in slots), default=None))


def composition_of(facts: GroupFacts, moment: datetime, closed_at: Optional[datetime], lessons: Callable[[date, date, bool, bool], Sequence[Dict[str, Any]]],
                   start_of: Callable[[Dict[str, Any]], Optional[datetime]], occurrence_start: Callable[[date, Dict[str, Any]], Optional[datetime]],
                   shared: Optional[Dict[Any, Any]] = None, group_key: Any = None) -> bl.Composition:
    """The composition of a period of the agreement moment ``moment`` (``closed_at``: when the last stay of the student in the period closed, ``None`` = he is still in it).  ``lessons(a, b, regular, pattern)`` = the lessons of the
    group that count for a share (resolved occurrences: the numerator before the composition filters it; ``pattern``: the one-off lessons that stand in the old denominator), ``start_of(item)`` = the start of one of them, ``occurrence_start(day, payload)`` = the start of a lesson by a payload.
    ``shared`` + ``group_key``: the memory of ONE loader (never of a module, never between requests) - the pattern of a window is worked out once for the same group, window, kept slots and their stops / known revisions (the answer is a tuple)."""
    empty = closed_at is not None and facts.first_recorded is not None and closed_at < facts.first_recorded      # А1.3: every stay closed before the first slot was written down - the group had no schedule for him
    ids = facts.ids
    kept = {s.lesson_id for s in facts.slots if not empty and (s.original or s.recorded_at <= moment)}

    def holds(lesson_id: str) -> bool:
        return lesson_id not in ids or lesson_id in kept        # a one-off lesson is no slot: the old rules decide it

    memo: Dict[Tuple[str, date, date, bool], Sequence[Tuple[date, Optional[datetime]]]] = {}       # the readers ask the same window again and again (a leaving, a cell, a window of a preview)

    def real(a: date, b: date, regular: bool = False) -> Sequence[Tuple[date, Optional[datetime]]]:
        if ("real", a, b, regular) not in memo:
            memo["real", a, b, regular] = [(date.fromisoformat(item["occurrenceDate"]), start_of(item)) for item in lessons(a, b, regular, False) if item.get("isOneOff") or holds(str(item["id"]))]
        return memo["real", a, b, regular]

    def template(a: date, b: date, regular: bool = False) -> Sequence[Tuple[date, Optional[datetime]]]:
        if ("template", a, b, regular) not in memo:
            memo["template", a, b, regular] = _template(a, b, regular)
        return memo["template", a, b, regular]

    state: Dict[str, Tuple[Optional[str], List[Any]]] = {}      # lesson id of a kept slot -> (its stop, the revisions known) as they were at ``moment`` (worked out once for the composition)

    def known_of(lesson_id: str) -> Tuple[Optional[str], List[Any]]:
        if lesson_id not in state:
            state[lesson_id] = (_stop_at(facts.stops.get(lesson_id, ()), moment), [r for r in facts.revisions.get(lesson_id, ()) if (r.created_at or datetime.min) <= moment])
        return state[lesson_id]

    def _template(a: date, b: date, regular: bool) -> Tuple[Tuple[date, Optional[datetime]], ...]:
        key = None
        if shared is not None:          # the same group, window and kept slots with the same stops and the same known revisions give the same lessons (the revisions known only grow with the moment: their number says which)
            key = ("template", group_key, a, b, regular, frozenset(kept), tuple((s.lesson_id, known_of(s.lesson_id)[0], len(known_of(s.lesson_id)[1])) for s in facts.slots if s.lesson_id in kept))
            if key in shared:
                return shared[key]
        found: List[Tuple[date, Optional[datetime]]] = []
        for slot in facts.slots:
            if slot.lesson_id not in kept:
                continue
            begin = None if slot.original else date.fromisoformat(slot.valid_from)
            stop, known = known_of(slot.lesson_id)
            day = a if begin is None else max(a, begin)
            while day <= b:
                if stop is None or day.isoformat() < stop:
                    payload = schedule_rules.revised_payload(dict(slot.base), known, day.isoformat())
                    if payload["dayOfWeek"] == day.isoweekday() and schedule_rules.slot_has_time(payload):
                        found.append((day, occurrence_start(day, payload)))
                day += timedelta(days=1)
        if not regular:         # a cell that began before ``REGULAR_SCHEDULE_FROM`` counts the ordinary one-off lessons in the denominator, as before (they are no slot)
            found.extend((date.fromisoformat(item["occurrenceDate"]), start_of(item)) for item in lessons(a, b, False, True) if item.get("isOneOff"))
        answer = tuple(sorted(found, key=lambda x: (x[0], x[1] or datetime.min)))
        if key is not None:
            shared[key] = answer
        return answer

    return bl.Composition(holds=holds, starts=real, pattern=template)


def _stop_at(lines: Sequence[Tuple[datetime, str]], moment: datetime) -> Optional[str]:
    """The stop of a slot as it was written at ``moment``: the effective date of the last line written not after it (``None`` = no stop)."""
    known = [effective for written, effective in lines if written <= moment]
    return known[-1] if known else None


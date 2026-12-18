"""MONEY-ISSUED Д-Р (Р2): a weekly lesson cannot be taken OFF a date that the centre cancelled with a deduction inside a period that has begun (or is held by a pause).

The deduction for a lesson the centre cancelled is the money of the family that the centre promised (``recalc_on``: «вычитать отменённые центром уроки»).  A change of the DAY of a weekly lesson or its stop from a date that
carries such a cancellation takes the lesson away from the date and the promised deduction goes with it (``on_schedule_changed(ended=True)`` deletes the rows of the cancellation).  The way out always exists: the lesson of that day
will not be held anyway, so the change is asked from the next day, or the lesson is given back first.  The time, the room and the format keep the lesson on its dates and are free.

The guard stands under the lock of the group, BEFORE the first write and before the bridge to the exams (the callers).  Only a lesson of the kind ``centre`` counts; a date where the lesson was not before the change (an old
cancellation row left after an earlier change of the day) is not checked; a centre with no deduction on that day and a centre that counts by lessons (packages) have nothing to lose.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, List, Optional

from . import billing_ledger as bl
from . import ledger_service as ls
from . import payment_status as ps
from .ops_rules import conflict
from src.models.auth import Group, GroupAttendance, LessonSubstitutionRequest, StudentGroup

CODE = "CENTRE_CANCELLED_AHEAD"


def _text(days: List[date]) -> str:
    named = ", ".join(d.strftime("%d.%m") for d in days[:3]) + (" и др." if len(days) > 3 else "")
    one = len(days) == 1
    return (f"{'Урок' if one else 'Уроки'} {named} {'отменён' if one else 'отменены'} по вине центра, и за {'него' if one else 'них'} снята оплата. "
            f"Выберите дату с {(days[-1] + timedelta(days=1)).strftime('%d.%m')} или сначала верните {'урок' if one else 'уроки'}")


def assert_not_removing_cancelled(svc: Any, group: Group, lesson_id: str, effective_from: date, stands_after: Callable[[date], bool]) -> None:
    """Refuse (409 ``CENTRE_CANCELLED_AHEAD``) a change of the lesson ``lesson_id`` of ``group`` from ``effective_from`` that takes it off a date it stood on, where the centre cancelled it with a deduction, inside the latest
    period of the students that has begun or is held by a pause.  ``stands_after(day)``: whether the lesson stands on ``day`` AFTER the change (a stop: never).  The bills of the students are read only when a cancellation
    of that kind is found."""
    db = svc.db
    first = effective_from.isoformat()
    cancelled = {row[0] for row in db.query(GroupAttendance.lesson_date).filter(
        GroupAttendance.group_id == group.id, GroupAttendance.lesson_id == lesson_id, GroupAttendance.lesson_date >= first, GroupAttendance.status == "cancelled", GroupAttendance.cancellation_kind == "centre")}
    if not cancelled:
        return
    cancelled -= {row[0] for row in db.query(LessonSubstitutionRequest.lesson_date).filter(                    # a lesson that was MOVED: its copy lives on, the original is not «taken off»
        LessonSubstitutionRequest.group_id == group.id, LessonSubstitutionRequest.lesson_id == lesson_id, LessonSubstitutionRequest.lesson_date >= first, LessonSubstitutionRequest.status == "rescheduled")}
    settings = ls.load_settings(db, str(group.org_id))
    candidates = sorted(date.fromisoformat(day) for day in cancelled
                        if bl.recalc_on(settings.recalc_versions, date.fromisoformat(day)) and bl.regime_at(settings.regimes, date.fromisoformat(day)).mode == ps.CALENDAR)
    if not candidates:
        return
    stood = {date.fromisoformat(item["occurrenceDate"]) for item in svc._resolved_occurrences_for_group(group, date_from=candidates[0], date_to=candidates[-1]) if item["id"] == lesson_id}
    lost = [day for day in candidates if day in stood and not stands_after(day)]
    if not lost:
        return
    today = ps.business_today()
    border = _border(db, group, settings, today)
    lost = [day for day in lost if border is not None and day <= border]
    if lost:
        raise conflict(CODE, _text(lost), allowedFrom=(lost[-1] + timedelta(days=1)).isoformat())          # Д-2б 2.10 / S-Y4: the day the screen puts into the field («Поставить 26.11»), the same the words name


def _border(db: Any, group: Group, settings: ls.LedgerSettings, today: date) -> Optional[date]:
    """The latest last day of a period of the students of the group that has begun or is held by a pause.  The common month: the end of the present cell.  A personal period: the greatest of the ends of the begun periods and of
    ``Ledger.held_to`` (the period that only a pause keeps from beginning) of every live participation of the group."""
    regime = bl.regime_at(settings.regimes, today)
    if regime.mode != ps.CALENDAR:
        return None
    if regime.anchor == ps.FIXED_DAY:
        return ps.billing_period_end(ps.billing_period_start(today, regime.billing_day), regime.billing_day)
    ids = [row[0] for row in db.query(StudentGroup.id).filter(StudentGroup.group_id == group.id, StudentGroup.is_active.is_(True))]
    if not ids:
        return None
    loader = ls.LedgerLoader(db, str(group.org_id), today, settings)
    loader.load_facts(ids)
    border: Optional[date] = None
    for membership_id in ids:
        ledger = bl.run_ledger(loader.build_input(membership_id))
        ends = [seg.period_end for seg in ledger.segments if seg.kind == "period" and seg.begun]
        if ledger.held_to is not None:
            ends.append(ledger.held_to)
        if ends:
            border = max(border, max(ends)) if border is not None else max(ends)
    return border


def revision_stands(svc: Any, group: Group, lesson_id: str, effective_from: date, updated: dict, later: List[tuple]) -> Callable[[date], bool]:
    """``stands_after`` of a revision of the series from ``effective_from``: the new payload acts from that date up to the next revision planned after it; a revision planned later that the same patch changes is read patched
    (``later``: ``[(revision, patched payload, fields)]`` of ``revise_recurring_lesson``), one that the patch leaves alone as it is."""
    from src.models.auth import GroupScheduleOverride

    patched = {revision.id: payload for revision, payload, _fields in later}

    def stands(day: date) -> bool:
        after = updated
        for row in svc.db.query(GroupScheduleOverride).filter(
                GroupScheduleOverride.group_id == group.id, GroupScheduleOverride.lesson_id == lesson_id, GroupScheduleOverride.scope == "recurring",
                GroupScheduleOverride.effective_date > effective_from.isoformat(), GroupScheduleOverride.effective_date <= day.isoformat()).order_by(GroupScheduleOverride.effective_date):
            after = patched.get(row.id, row.payload or after)
        return after["dayOfWeek"] == day.isoweekday()

    return stands

"""ALGO-94 (theory FIRST_MONTH_THEORY section 8, edition 2): which weekdays of a group are its ORIGINAL schedule when the schedule is written down after today's lesson.

Pure: no database.  The worlds run the real ``schedule_composition.facts_of`` -> ``composition_of`` -> ``billing_ledger.run_ledger`` (nothing is patched), January 2027 (1.01 is a Friday), price 800 000, the common month, the first of
the month; the expected values are counted by hand (lessons of the student / lessons of the month).  Unless said otherwise the group is Mon / Wed / Fri 15:00, 13 lessons in the month.
"""
import random
from dataclasses import dataclass
from datetime import date as D, datetime, timedelta
from types import SimpleNamespace as NS
from typing import List, Optional, Tuple

import pytest

from src.auth import billing_ledger as bl
from src.auth import business_clock as bc
from src.auth import payment_status as ps
from src.auth import schedule_composition as sc
from src.auth import schedule_rules as sr
from src.auth.ledger_service import occurrence_start
from tests.pay2_ledger_helpers import credit, flat, make, pause

pytestmark = pytest.mark.time_limit(240)


def J(day: int) -> D:
    return D(2027, 1, day)


def at(day: D, hh: int = 12, mm: int = 0) -> datetime:
    """A Tashkent wall time as the naive UTC moment of the clock of the stays."""
    return sc.day_start(day) + timedelta(hours=hh, minutes=mm)


@dataclass
class S:
    """A weekly slot of a test world: id, weekday, validFrom, when written down (``None`` = no line of the journal), hour of the lesson, the stop (written at, from date)."""

    i: str
    wd: int
    vf: D
    rec: Optional[datetime]
    hh: int = 15
    stop: Optional[Tuple[datetime, D]] = None


def starts(s: S, d: D) -> datetime:
    return at(d, s.hh)


def facts(slots, intervals=()):
    group = NS(id="g", created_at=datetime(2026, 1, 1), status="active", updated_at=None, inactive_intervals=[{"from": a.strftime(sr.ISO), "to": b.strftime(sr.ISO) if b else None} for a, b in intervals],
               schedule=[{"id": x.i, "dayOfWeek": x.wd, "startTime": f"{x.hh:02d}:00", "endTime": f"{x.hh + 1:02d}:00", "format": "offline", "validFrom": x.vf.isoformat()} for x in slots])
    return sc.facts_of(group, {x.i: x.rec for x in slots if x.rec}, {x.i: [(x.stop[0], x.stop[1].isoformat())] for x in slots if x.stop}, ())


def real_of(slots, intervals=()):
    def real(a, b, regular=False, pattern=False):
        out, d = [], a
        while d <= b:
            for s in slots:
                if d.isoweekday() == s.wd and d >= s.vf and (not s.stop or d < s.stop[1]) and not any(x <= starts(s, d) and (y is None or starts(s, d) < y) for x, y in intervals):
                    out.append({"id": s.i, "occurrenceDate": d.isoformat(), "startTime": f"{s.hh:02d}:00", "endTime": f"{s.hh + 1:02d}:00", "isOneOff": False})
            d += timedelta(days=1)
        return out
    return real


def run(slots, stay, today=J(31), price=800_000, pauses=(), credits=(), cancels=(), intervals=(), anchor=ps.FIXED_DAY, start=D(2027, 1, 1), series=None, full=False, facts_override=None):
    f = facts_override or facts(slots, intervals)
    real = real_of(slots, intervals)
    comp = lambda m, c: sc.composition_of(f, m, c, real, lambda it: occurrence_start(D.fromisoformat(it["occurrenceDate"]), it), occurrence_start)
    inp = make(today=today, stays=stay if isinstance(stay, list) else [stay], price_at=flat(price), regimes=[bl.Regime(anchor=anchor, billing_day=1)], start=start, credits=list(credits))
    days = lambda a, b: [D.fromisoformat(x["occurrenceDate"]) for x in real(a, b)]
    kw = dict(pauses=tuple(pauses), composition=comp, regular_only_from=D(2026, 1, 1), lesson_days=days, regular_lesson_days=days, centre_cancels=tuple(cancels), recalc_versions=(bl.RecalcVersion(D(2026, 1, 1), True),) if cancels else ())
    if series:
        kw["series"] = lambda a, b: [bl.SeriesLesson(x["id"], x["id"], D.fromisoformat(x["occurrenceDate"]), occurrence_start(D.fromisoformat(x["occurrenceDate"]), x), series[x["id"]]) for x in real(a, b) if x["id"] in series]
        kw["series_plan"] = lambda slot, m, a, b: sc.slot_lessons(f, slot, m, a, b, occurrence_start)
    ledger = bl.run_ledger(__import__("dataclasses").replace(inp, **kw))
    return ledger if full else next(((x.amount, x.lessons_in_part, x.lessons_in_period) for x in ledger.segments if x.kind == "period"), (0, None, None))      # ALGO-103: a month wholly before the first lesson of the group has no period (0)


def mwf(vfs, recs, hh=15):
    return [S("mon", 1, vfs[0], recs[0], hh), S("wed", 3, vfs[1], recs[1], hh), S("fri", 5, vfs[2], recs[2], hh)]


W18, W9 = at(J(11), 18), at(J(11), 9)
SHIFT = mwf([J(18), J(11), J(11)], [W18] * 3)          # written 11.01 18:00 after today's Monday lesson: Monday «from 18.01», Wednesday and Friday «from 11.01»


# ---------------------------------------------------------------------------------------------------------------- the worlds of the ТЗ (table «Мир»)


def test_w01_first_day_written_after_the_lesson_of_the_day():
    """Mon 11.01 15:00 is over when the schedule is written (18:00); the student from 13.01 has Wed 13, 20, 27, Fri 15, 22, 29, Mon 18, 25 = 8 of 13 (was 8 of 11)."""
    assert run(SHIFT, bl.Stay(J(13), None, joined_at=at(J(11), 19))) == (492_000, 8, 13)


def test_w02_tue_thu_written_after_the_lesson():
    """Tue 12.01 15:00 is over at 18:00; Thu from 14.01, Tue from 19.01.  The student from 13.01: Thu 14, 21, 28 + Tue 19, 26 = 5 of 8 (was 5 of 6)."""
    slots = [S("tue", 2, J(19), at(J(12), 18)), S("thu", 4, J(14), at(J(12), 18))]
    assert run(slots, bl.Stay(J(13), None, joined_at=at(J(12), 19))) == (500_000, 5, 8)


def test_w03_written_in_advance_all_from_the_opening_day():
    """Written 20.12, all three days «from 11.01», the student from 11.01: 9 of 13 (unchanged)."""
    assert run(mwf([J(11)] * 3, [at(D(2026, 12, 20))] * 3), bl.Stay(J(11), None, joined_at=at(D(2026, 12, 25)))) == (554_000, 9, 13)


def test_w04_the_whole_week_written_at_once_each_day_from_its_first_lesson():
    """11 / 13 / 15.01 written at once 11.01 09:00; every day starts at its first lesson: the student from 11.01 has 9 of 13 (was 9 of 10)."""
    assert run(mwf([J(11), J(13), J(15)], [W9] * 3), bl.Stay(J(11), None, joined_at=at(J(11), 10))) == (554_000, 9, 13)


def test_w05_written_on_sunday_before_the_opening_monday():
    assert run(mwf([J(18)] * 3, [at(J(10), 12)] * 3), bl.Stay(J(18), None, joined_at=at(J(10), 13))) == (369_000, 6, 13)


def test_w06_a_late_day_on_purpose_stays_late():
    """Mon from 11.01, Wed from 18.01 (13.01 is skipped on purpose), written at once: Wed is NOT original, 5 of 6."""
    assert run([S("mon", 1, J(11), W9), S("wed", 3, J(18), W9)], bl.Stay(J(11), None, joined_at=at(J(11), 10))) == (667_000, 5, 6)


def test_w07_a_day_a_fortnight_later_stays_late():
    assert run([S("mon", 1, J(11), W9), S("wed", 3, D(2027, 2, 1), W9)], bl.Stay(J(11), None, joined_at=at(J(11), 10))) == (600_000, 3, 4)


def test_w08_old_group_with_no_journal_and_a_new_day_written_later():
    """Mon / Wed since 01.10.2026 (no journal), Fri from 15.01 written 14.01: the period of December has the old days only: Dec 14, 16, 21, 23, 28, 30 = 6 of 9.  The first record of the group is the 00:00 of 01.10 of the days with no journal."""
    slots = [S("mon", 1, D(2026, 10, 1), None), S("wed", 3, D(2026, 10, 1), None), S("fri", 5, J(15), at(J(14), 12))]
    ledger = run(slots, bl.Stay(D(2026, 12, 14), None, joined_at=at(D(2026, 12, 14), 10)), start=D(2026, 12, 1), today=J(20), full=True)
    period = next(x for x in ledger.segments if x.kind == "period")
    assert (period.amount, period.lessons_in_part, period.lessons_in_period) == (533_000, 6, 9)


def test_w09_second_day_written_in_the_evening_after_its_lesson():
    """Mon 11.01 09:00, Tue 12.01 18:00 (the Tuesday lesson is over) from 19.01; the student from 13.01: Mon 18, 25 + Tue 19, 26 = 4 of 8 (was 4 of 6)."""
    slots = [S("mon", 1, J(11), W9), S("tue", 2, J(19), at(J(12), 18))]
    assert run(slots, bl.Stay(J(13), None, joined_at=at(J(12), 19))) == (400_000, 4, 8)


def test_w10_a_friday_stopped_and_written_again_from_a_later_date():
    """Mon / Wed / Fri written 11.01 09:00; Friday stopped from 12.01 (written 11.01 10:00) and written again 12.01 from 15.01 17:00; the student from 13.01 (unchanged: the new Friday is not original either way)."""
    slots = [S("mon", 1, J(11), W9), S("wed", 3, J(11), W9), S("fri", 5, J(11), W9, stop=(at(J(11), 10), J(12))), S("fri2", 5, J(15), at(J(12), 9), hh=17)]
    assert run(slots, bl.Stay(J(13), None, joined_at=at(J(12), 12))) == (492_000, 8, 13)


CANCEL_WED = bl.CentreCancel(J(20), "wed", entered=at(J(19)), start=at(J(20), 15))


def test_w11_full_month_deduction_of_a_cancel_of_the_centre():
    """The student paid the whole month and the centre cancelled Wed 20.01: the deduction is a lesson of 13, 800 000 / 13 = 62 000 (was 73 000 = 1 / 11)."""
    ledger = run(SHIFT, bl.Stay(J(1), None, joined_at=at(J(11), 19)), credits=[credit("p", J(12), 800_000)], cancels=[CANCEL_WED], full=True)
    assert [r.amount for r in ledger.recalcs] == [62_000]


def test_w12_own_period_from_13th_and_a_leaving():
    """The own period 13.01 - 12.02 (Mon 18, 25, 1, 8; Wed 13, 20, 27, 3, 10; Fri 15, 22, 29, 5, 12 = 14), the leaving 27.01 20:00: 13, 15, 18, 20, 22, 25, 27 = 7 of 14."""
    ledger = run(SHIFT, bl.Stay(J(13), J(27), joined_at=at(J(11), 19), left_at=at(J(27), 20)), anchor="payment_date", today=J(28), full=True)
    period = next(x for x in ledger.segments if x.kind == "period")
    assert (period.amount, period.lessons_in_part, period.lessons_in_period) == (400_000, 7, 14)


def test_w12b_own_period_from_a_day_before_the_record():
    """The same group, the stay from 11.01 (before the record): the days of the student before the record are the same lessons of the group: 400 000 of 7 / 14 (was 5 / 9)."""
    ledger = run(SHIFT, bl.Stay(J(11), J(27), joined_at=at(J(11), 10), left_at=at(J(27), 20)), anchor="payment_date", today=J(28), full=True)
    period = next(x for x in ledger.segments if x.kind == "period")
    assert (period.amount, period.lessons_in_part, period.lessons_in_period) == (400_000, 7, 14)


def test_w13_a_student_before_the_schedule_the_decision_paid_adds_nothing():
    """The student was written at 10:00 and the group at 18:00: the series of Monday decided «paid» at 19:00 adds nothing (492 000; was 533 000 + 178 000 of new lessons)."""
    ledger = run(SHIFT, bl.Stay(J(11), None, joined_at=at(J(11), 10)), series={"mon": at(J(11), 19)}, full=True)
    period = next(x for x in ledger.segments if x.kind == "period")
    assert (period.amount, period.lessons_in_part, period.lessons_in_period) == (492_000, 8, 13)
    assert sum(x.amount for x in ledger.segments if x.kind == "series") == 0


def test_w14_a_student_between_two_records_of_days():
    """Mon written 11.01 09:00, the student 10:00, Wed / Fri written 12.01 from 13 / 15.01: the same week as «from 12.01»: 9 of 13 (was 3 of 4 = 600 000)."""
    slots = [S("mon", 1, J(11), W9), S("wed", 3, J(13), at(J(12), 9)), S("fri", 5, J(15), at(J(12), 9))]
    assert run(slots, bl.Stay(J(11), None, joined_at=at(J(11), 10))) == (554_000, 9, 13)


def test_w15_written_in_the_evening_of_the_25th_and_the_next_month():
    """Written 25.01 18:00 after Monday's lesson: Wed from 27.01, Fri from 29.01, Mon from 01.02.  A student from 26.01 has Wed 27, Fri 29 = 2 of 13; in February (Mon 1, 8, 15, 22 · Wed 3, 10, 17, 24 · Fri 5, 12, 19, 26 = 12)
    a student from 12.02 has Fri 12, Mon 15, Wed 17, Fri 19, Mon 22, Wed 24, Fri 26 = 7 of 12."""
    slots = [S("mon", 1, D(2027, 2, 1), at(J(25), 18)), S("wed", 3, J(27), at(J(25), 18)), S("fri", 5, J(29), at(J(25), 18))]
    assert run(slots, bl.Stay(J(26), None, joined_at=at(J(25), 19))) == (123_000, 2, 13)
    ledger = run(slots, bl.Stay(D(2027, 2, 12), None, joined_at=at(D(2027, 2, 12), 10)), start=D(2027, 2, 1), today=D(2027, 2, 28), full=True)
    period = next(x for x in ledger.segments if x.kind == "period")
    assert (period.amount, period.lessons_in_part, period.lessons_in_period) == (467_000, 7, 12)


# ---------------------------------------------------------------------------------------------------------------- the rest of the cuts of the probes


def test_all_stops_before_a_record_forbid_the_second_branch():
    """A stop of the group written BEFORE the day was written makes the day late: Sat written 11.01 and stopped from 12.01, the real week written 14.01 (first record 11.01): Mon / Wed / Fri of 14.01 are not original."""
    ids = sr.original_slots([sr.SlotFact("sat", 6, "2027-01-11", at(J(11), 9)), sr.SlotFact("mon", 1, "2027-01-18", at(J(11), 12))], [at(J(11), 10)])
    assert ids == {"sat"}


def test_stop_with_no_journal_line_counts_as_written_always():
    ids = sr.original_slots([sr.SlotFact("mon", 1, "2027-01-11", at(J(11), 9)), sr.SlotFact("wed", 3, "2027-01-18", at(J(11), 9))], [datetime.min])
    assert ids == {"mon"}


def test_function_pure_cases():
    f = sr.SlotFact
    # branch 1: as now (validFrom up to the earliest + 1 day), journal or not
    assert sr.original_slots([f("a", 1, "2027-01-11", None), f("b", 3, "2027-01-12", None), f("c", 5, "2027-01-13", None)], []) == {"a", "b"}
    # branch 2: the day written with the first schedule and starts at its first lesson that can still be held
    assert sr.original_slots([f("a", 1, "2027-01-18", at(J(11), 18)), f("b", 3, "2027-01-11", at(J(11), 18))], []) == {"a", "b"}
    # the Wednesday from 18.01 while 13.01 is free: late on purpose
    assert sr.original_slots([f("a", 1, "2027-01-11", at(J(11), 9)), f("b", 3, "2027-01-18", at(J(11), 9))], []) == {"a"}
    # written two days after the first record: the second branch is closed
    assert sr.original_slots([f("a", 1, "2027-01-11", at(J(11), 9)), f("b", 2, "2027-01-19", at(J(13), 9))], []) == {"a"}
    # the day after the first record by the CALENDAR (Tashkent), not 24 hours: 11.01 23:30 and 12.01 23:30 are a day apart, 13.01 00:10 is not
    assert sr.original_slots([f("a", 1, "2027-01-11", at(J(11), 23, 30)), f("b", 2, "2027-01-19", at(J(12), 23, 30))], []) == {"a", "b"}
    assert sr.original_slots([f("a", 1, "2027-01-11", at(J(11), 23, 30)), f("b", 2, "2027-01-19", at(J(13), 0, 10))], []) == {"a"}
    # 24 hours would refuse 11.01 00:10 -> 12.01 23:50 (47 h 40 m): by the calendar it is the next day
    assert sr.original_slots([f("a", 1, "2027-01-11", at(J(11), 0, 10)), f("b", 2, "2027-01-19", at(J(12), 23, 50))], []) == {"a", "b"}
    # the first record of a day with no journal is the 00:00 of its validFrom
    assert sr.original_slots([f("old", 1, "2026-10-01", None), f("new", 5, "2027-01-15", at(J(14), 12))], []) == {"old"}
    # the weekday: Friday 15.01 is the first Friday after 11.01 + 1 -> 15.01 is original; Friday 22.01 is not
    assert sr.original_slots([f("a", 1, "2027-01-11", at(J(11), 9)), f("b", 5, "2027-01-15", at(J(11), 9))], []) == {"a", "b"}
    assert sr.original_slots([f("a", 1, "2027-01-11", at(J(11), 9)), f("b", 5, "2027-01-22", at(J(11), 9))], []) == {"a"}


def test_cancel_of_the_centre_reader_sees_only_days_a_lesson_was_held():
    """``ledger_service`` reads cancels of the centre only on days of a lesson: Mon 18.01 with validFrom 18.01 gives the deduction, a cancel of a day before validFrom does not exist (no lesson)."""
    slots = [S("mon", 1, J(18), W18), S("wed", 3, J(11), W18), S("fri", 5, J(11), W18)]
    mon18 = bl.CentreCancel(J(18), "mon", entered=at(J(17)), start=at(J(18), 15))
    ledger = run(slots, bl.Stay(J(1), None, joined_at=at(J(11), 19)), credits=[credit("p", J(12), 800_000)], cancels=[mon18], full=True)
    assert [r.amount for r in ledger.recalcs] == [62_000]
    f = facts(slots)
    assert {s.lesson_id for s in sc._seen_slots(f, at(J(31)), datetime.max, lambda _id: ())[0] if s.original} == {"mon", "wed", "fri"}
    assert not [d for d in range(1, 18) if D(2027, 1, d).isoweekday() == 1 and D(2027, 1, d).isoformat() >= "2027-01-18"]


# ---------------------------------------------------------------------------------------------------------------- properties (random worlds, a fixed seed)

WORLDS = 3200


def _world(rnd: random.Random):
    wds = rnd.sample(range(1, 8), rnd.choice((2, 3)))
    base = D(2027, 1, rnd.randint(4, 14))
    written = at(base, rnd.randint(7, 20))
    slots = []
    for k, wd in enumerate(wds):
        first = base + timedelta(days=(wd - base.isoweekday()) % 7)
        shift = rnd.choice((0, 0, 0, 7, 14, -2, 1)) if rnd.random() < 0.8 else rnd.randint(-5, 25)
        rec = written + timedelta(minutes=rnd.choice((0, 0, 5, 30, 600, 1400, 1500, 2900, 5000))) if rnd.random() < 0.9 else None
        slots.append(S(f"s{k}", wd, max(D(2027, 1, 1), first + timedelta(days=shift)), rec, rnd.choice((9, 15, 18))))
    if rnd.random() < 0.2:
        victim = rnd.choice(slots)
        victim.stop = (written + timedelta(minutes=rnd.choice((-5, 5, 120, 3000))), victim.vf + timedelta(days=rnd.randint(1, 20)))
    first_day = D(2027, 1, rnd.randint(1, 20))
    return slots, bl.Stay(first_day, None, joined_at=at(first_day, rnd.randint(7, 21)) + timedelta(days=rnd.choice((0, 0, -2, 1))))


def _now(slots) -> set:
    first = min(x.vf for x in slots)
    return {x.i for x in slots if x.vf <= first + timedelta(days=1)}


def _original(slots) -> set:
    return sr.original_slots([sr.SlotFact(x.i, x.wd, x.vf.isoformat(), x.rec) for x in slots], [w for x in slots if x.stop for w in (x.stop[0],)])


def test_property_the_old_original_days_stay_original():
    rnd = random.Random(94)
    for _ in range(WORLDS):
        slots, _ = _world(rnd)
        assert _now(slots) <= _original(slots), slots


def test_property_one_day_group_is_not_changed():
    """A group all of whose days start the same day (written in advance in one go) has the same days as now: the sum is the same as with the old set of days."""
    rnd = random.Random(94_01)
    for _ in range(WORLDS // 4):
        slots, stay = _world(rnd)
        day = min(x.vf for x in slots)
        for x in slots:
            x.vf = day
        assert _original(slots) == {x.i for x in slots}


def test_property_order_of_days_and_reading_day_and_share_in_the_bounds():
    rnd = random.Random(94_02)
    for _ in range(WORLDS // 4):
        slots, stay = _world(rnd)
        shuffled = list(slots)
        rnd.shuffle(shuffled)
        a = run(slots, stay)
        assert run(shuffled, stay) == a
        assert 0 <= a[0] <= 800_000, (a, slots)
        assert _original(slots) == _original(shuffled)
        days = {run(slots, stay, today=J(d)) for d in (22, 25, 28, 31) if J(d) >= stay.first}
        assert len(days) <= 1, (days, slots, stay)


def test_property_the_set_does_not_depend_on_the_order_of_slots():
    rnd = random.Random(94_03)
    for _ in range(WORLDS):
        slots, _ = _world(rnd)
        shuffled = list(slots)
        rnd.shuffle(shuffled)
        assert _original(slots) == _original(shuffled)

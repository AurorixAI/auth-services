"""ALGO-94, round two (FIRST_MONTH_THEORY section 13): the agreement sees the schedule as it was WRITTEN - a closed (by a leaving) one at the moment of the closing, an open one now - the day that never gave a lesson and never
will is not in it, and the original days are worked out over the days it sees.

Pure: no database.  The worlds run the real ``schedule_composition.facts_of`` -> ``composition_of`` -> ``billing_ledger.run_ledger`` (nothing is patched), January 2027 (1.01 is a Friday), price 800 000, the common month, the
first of the month.  The expected sums are counted by hand: ``(amount, lessons of the student, lessons of the month)``.  The note «before» is what the head 46766919 gave.
"""
import random
from dataclasses import dataclass, field, replace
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
from tests.pay2_ledger_helpers import credit, flat, make

pytestmark = pytest.mark.time_limit(280)

ONE = timedelta(days=1)
WORLDS = 3000


def J(day: int) -> D:
    return D(2027, 1, day)


def at(day: D, hh: int = 12, mm: int = 0) -> datetime:
    """A Tashkent wall time as the naive UTC moment of the clock of the stays."""
    return sc.day_start(day) + timedelta(hours=hh, minutes=mm)


def biz(moment: datetime) -> D:
    return bc.utc_to_business_date(moment)


def first_on(weekday: int, day: D) -> D:
    return day + timedelta(days=(weekday - day.isoweekday()) % 7)


@dataclass
class V:
    """A weekly slot of a world: id, weekday, validFrom, when written down (``None`` = no line of the journal), hour of the lesson, the stops (written at, from date) in time, the revisions of the day (from date, new weekday, written)."""

    i: str
    wd: int
    vf: D
    rec: Optional[datetime]
    hh: int = 15
    stops: List[Tuple[datetime, D]] = field(default_factory=list)
    revs: List[Tuple[D, int, datetime]] = field(default_factory=list)


def stopped(*args) -> list:
    return [(a, b) for a, b in args]


def vfacts(slots, intervals=()) -> sc.GroupFacts:
    group = NS(id="g", created_at=datetime(2026, 1, 1), status="active", updated_at=None, inactive_intervals=[{"from": a.strftime(sr.ISO), "to": b.strftime(sr.ISO) if b else None} for a, b in intervals],
               schedule=[{"id": x.i, "dayOfWeek": x.wd, "startTime": f"{x.hh:02d}:00", "endTime": f"{x.hh + 1:02d}:00", "format": "offline", "validFrom": x.vf.isoformat()} for x in slots])
    overrides = [NS(scope="recurring", lesson_id=x.i, effective_date=e.isoformat(), payload={"dayOfWeek": wd, "startTime": f"{x.hh:02d}:00", "endTime": f"{x.hh + 1:02d}:00", "format": "offline"}, created_at=w) for x in slots for e, wd, w in x.revs]
    return sc.facts_of(group, {x.i: x.rec for x in slots if x.rec}, {x.i: [(w, e.isoformat()) for w, e in x.stops] for x in slots if x.stops}, overrides)


def vreal(slots):
    """The real lessons of the group NOW (the stop written last, the revisions by their dates): an independent count, not the code under test."""
    def real(a, b, regular=False, pattern=False):
        out, d = [], a
        while d <= b:
            for x in slots:
                wd = x.wd
                for e, new, _ in sorted(x.revs):
                    if e <= d:
                        wd = new
                end = x.stops[-1][1] if x.stops else None
                if d >= x.vf and (end is None or d < end) and wd == d.isoweekday():
                    out.append({"id": x.i, "occurrenceDate": d.isoformat(), "startTime": f"{x.hh:02d}:00", "endTime": f"{x.hh + 1:02d}:00", "isOneOff": False})
            d += ONE
        return out
    return real


def composition(f, real, moment, closed, shared=None, transfer=False, chain=None):
    """``chain``: when the stay was closed by a transfer, the moment the LAST stay of the chain of transfers closed (``None`` = a stay of the chain is open)."""
    kw = {"by_transfer": True, **({"chain_closed_at": chain} if chain is not None else {})} if transfer else {}
    return sc.composition_of(f, moment, closed, real, lambda it: occurrence_start(D.fromisoformat(it["occurrenceDate"]), it), occurrence_start, shared, "g", **kw)


def run(slots, stay, today=J(31), credits=(), transfer=False, full=False, start=D(2027, 1, 1), price=800_000, chain=None):
    f = vfacts(slots)
    real = vreal(slots)
    shared = {}
    comp = lambda m, c: composition(f, real, m, c, shared, transfer, chain)
    inp = make(today=today, stays=stay if isinstance(stay, list) else [stay], price_at=flat(price), regimes=[bl.Regime(anchor=ps.FIXED_DAY, billing_day=1)], start=start, credits=list(credits))
    days = lambda a, b: [D.fromisoformat(x["occurrenceDate"]) for x in real(a, b)]
    ledger = bl.run_ledger(replace(inp, pauses=(), composition=comp, regular_only_from=D(2026, 1, 1), lesson_days=days, regular_lesson_days=days))
    if full:
        return ledger
    found = [(x.amount, x.lessons_in_part, x.lessons_in_period) for x in ledger.segments if x.kind == "period"]
    return found[0] if found else None


W9, W18 = at(J(11), 9), at(J(11), 18)


def mw(rec=W9):
    return [V("mon", 1, J(11), rec), V("wed", 3, J(11), rec)]


# ---------------------------------------------------------------------------------------------------------------- the table of section 13 (hand: lessons of the student / lessons of the month)


def test_t01_a_day_written_by_mistake_and_removed_the_same_morning_student_after():
    """Mon, Wed since 11.01 and a Friday written 09:00 and stopped 09:10 «from 11.01» (no lesson of it ever).  The student from 11.01: Mon 11, 18, 25 + Wed 13, 20, 27 = 6 of 8 (Mon 4 + Wed 4) = 600 000.  Before: 480 000."""
    slots = mw() + [V("fri", 5, J(11), W9, stops=stopped((at(J(11), 9, 10), J(11))))]
    assert run(slots, bl.Stay(J(11), None, joined_at=at(J(11), 10))) == (600_000, 6, 8)


def test_t01b_the_same_the_student_written_before_the_mistake():
    """The student written 10.01, the day written and removed 11.01: the day is no day of the agreement either: 600 000.  Before: 369 000."""
    slots = mw() + [V("fri", 5, J(11), W9, stops=stopped((at(J(11), 9, 10), J(11))))]
    assert run(slots, bl.Stay(J(11), None, joined_at=at(J(10), 10))) == (600_000, 6, 8)


@pytest.mark.parametrize("valid_from, before", [(J(11), 427_000), (J(12), 427_000), (J(15), 492_000)])
def test_t02_a_friday_stopped_and_written_again(valid_from, before):
    """Mon from 18.01, Wed and Fri from 11.01 written 11.01 18:00; the Friday is stopped at 18:20 «from 12.01» and written again at 18:30 «from 11 / 12 / 15.01»; the student from 13.01 (19:00): Wed 13, 20, 27 + Fri 15, 22, 29 +
    Mon 18, 25 = 8 of 13 = 492 000 (before: 427 000 / 427 000 / 492 000)."""
    slots = [V("mon", 1, J(18), W18), V("wed", 3, J(11), W18), V("fri", 5, J(11), W18, stops=stopped((at(J(11), 18, 20), J(12)))), V("fri2", 5, valid_from, at(J(11), 18, 30), hh=17)]
    assert run(slots, bl.Stay(J(13), None, joined_at=at(J(11), 19))) == (492_000, 8, 13)


LATE = [V("mon", 1, J(11), W9), V("wed", 3, J(13), at(J(12), 9)), V("fri", 5, J(15), at(J(12), 9))]
LEFT = bl.Stay(J(11), J(11), joined_at=at(J(11), 10), left_at=at(J(11), 20))


def test_t03_left_on_the_day_and_the_days_written_the_next_morning():
    """He left 11.01 20:00 (the money of the leaving is out), Wed / Fri written 12.01: the agreement of a closed participation saw only Monday: 1 of 4 = 200 000.  Before: 62 000 (1 of 13)."""
    assert run(LATE, LEFT, credits=[credit("p", J(11), 800_000)], today=J(12)) == (200_000, 1, 4)


def test_t04_left_on_the_day_and_a_day_taken_off_the_next_morning():
    """Mon, Wed, Fri written 11.01 09:00, he left 11.01 20:00, the Friday stopped 12.01 09:00 «from 15.01»: the closed one saw the three days: 1 of 13 = 62 000 (as before the stop, and as before the rule)."""
    slots = mw() + [V("fri", 5, J(11), W9, stops=stopped((at(J(12), 9), J(15))))]
    assert run(slots, LEFT, today=J(12)) == (62_000, 1, 13)
    assert run(mw() + [V("fri", 5, J(11), W9)], LEFT, today=J(12)) == (62_000, 1, 13)


TRIAL = V("trial", 6, J(11), at(D(2026, 12, 20), 12), stops=stopped((at(J(5), 12), J(11))))


def test_t05_a_trial_day_of_december_removed_the_real_week_written_in_the_evening():
    """A Saturday of 20.12 stopped 05.01 «from 11.01» (it gave no lesson) and the week written 11.01 18:00 (Mon from 18.01): the student from 13.01 has 8 of 13 = 492 000 (as before)."""
    slots = [TRIAL, V("mon", 1, J(18), W18), V("wed", 3, J(11), W18), V("fri", 5, J(11), W18)]
    assert run(slots, bl.Stay(J(13), None, joined_at=at(J(11), 19))) == (492_000, 8, 13)


def test_t06_the_same_trial_the_dates_of_the_days_11_13_15():
    """The week written 11.01 09:00 with the dates 11 / 13 / 15.01; the student from 11.01 (10:00): Mon 11, 18, 25 + Wed 13, 20, 27 + Fri 15, 22, 29 = 9 of 13 = 554 000.  Before: 600 000 (9 of 12: the trial was the first record)."""
    slots = [TRIAL, V("mon", 1, J(11), W9), V("wed", 3, J(13), W9), V("fri", 5, J(15), W9)]
    assert run(slots, bl.Stay(J(11), None, joined_at=at(J(11), 10))) == (554_000, 9, 13)


A13 = bl.Stay(J(13), None, joined_at=at(J(11), 19))


def test_t07_a_friday_corrected_to_thursday_before_its_first_lesson():
    """Mon, Wed and a Friday written 11.01 09:00; 09:10 the Friday is moved to Thursday «from 12.01» (its first lesson would be 15.01): it is a Thursday from its first lesson: Mon 4 + Wed 4 + Thu 7, 14, 21, 28 = 12; the student from
    13.01: Mon 18, 25, Wed 13, 20, 27, Thu 14, 21, 28 = 8 of 12 = 533 000.  Before: 492 000."""
    slots = mw() + [V("x", 5, J(11), W9, revs=[(J(12), 4, at(J(11), 9, 10))])]
    assert run(slots, A13) == (533_000, 8, 12)


def test_t08_a_thursday_corrected_to_friday_before_its_first_lesson():
    """The same the other way round: Thu -> Fri «from 12.01»: Mon 4 + Wed 4 + Fri 1, 8, 15, 22, 29 = 13; the student from 13.01: 2 + 3 + 3 (Fri 15, 22, 29) = 8 of 13 = 492 000.  Before: 533 000."""
    slots = mw() + [V("x", 4, J(11), W9, revs=[(J(12), 5, at(J(11), 9, 10))])]
    assert run(slots, A13) == (492_000, 8, 13)


def test_t09_friday_moved_to_wednesday_after_a_lesson_was_held_and_stopped():
    """Mon from 11.01; a Friday written 09:00 and moved to Wednesday «from 12.01» at 09:05 (the lesson of Wed 13.01 is held), stopped 12.01 12:00 «from 14.01»; the student from 11.01 (10:00) did not know the stop: the denominator
    Mon 4 + Wed 6, 13, 20, 27 = 8, the lessons he had: Mon 11, 18, 25 + Wed 13 = 4 of 8 = 400 000.  Before: 356 000 (4 of 9)."""
    slots = [V("mon", 1, J(11), W9), V("x", 5, J(11), W9, revs=[(J(12), 3, at(J(11), 9, 5))], stops=stopped((at(J(12), 12), J(14))))]
    assert run(slots, bl.Stay(J(11), None, joined_at=at(J(11), 10))) == (400_000, 4, 8)


E3 = [V("mon", 1, J(11), at(D(2026, 12, 20))), V("wed", 3, J(11), at(D(2026, 12, 20))), V("x", 5, J(11), at(D(2026, 12, 20)), stops=stopped((at(J(5), 12), J(22)), (at(J(8), 12), J(15))))]


def test_t10_a_stop_written_and_moved_each_agreement_sees_the_stop_it_knew():
    """A Friday stopped 05.01 «from 22.01» and moved 08.01 «from 15.01»: a contract of 06.01 knew the first stop: Fri 1, 8, 15 -> the month 4 + 4 + 3 = 11; the student from 11.01: 6 (Mon 11, 18, 25, Wed 13, 20, 27) of 11 = 436 000.
    A contract of 09.01 knew the second: the Friday has no lesson from 11.01, the month 4 + 4 + 0 = 8 and 6 of 8 = 600 000 (before: 436 000 / 480 000).
    Round three (14.2): before the first lesson of the group (11.01) the schedule is a draft, so the contract of 06.01 is made at 11.01 00:00 and sees the second stop too: 600 000 in both (the first number was 436 000)."""
    assert run(E3, bl.Stay(J(11), None, joined_at=at(J(6), 12))) == (600_000, 6, 8)      # ALGO-94 round three, 14.2: the agreement is not earlier than the first lesson of the group (11.01 00:00): both see the second stop
    assert run(E3, bl.Stay(J(11), None, joined_at=at(J(9), 12))) == (600_000, 6, 8)


def test_t11_transferred_out_the_same_evening_the_days_written_the_next_morning_count_in_the_group_he_left():
    """A transfer closes the stay but gives no cash: the sum of the old group is by the schedule NOW (the rest is recounted in the new group).  Mon + Wed + Fri of the old group = 13, the day he was there: 1 of 13 = 62 000 (8 of 13 = 492 000
    in the new one: 554 000 together).  The same stay closed by a LEAVING: 1 of 4 = 200 000."""
    assert run(LATE, LEFT, transfer=True, today=J(12)) == (62_000, 1, 13)
    assert run(LATE, LEFT, transfer=False, today=J(12)) == (200_000, 1, 4)


def test_t12_a_day_written_after_the_closing_is_not_in_the_numerator():
    """A second Monday lesson (22:00) was written 12.01 for the day of the leaving 11.01 23:00: the leaving did not see it, the lesson of 22:00 is not his (the day is in ``facts.ids``: it must answer «no»): 1 of 4 = 200 000.
    Before: 2 of 8."""
    slots = [V("mon", 1, J(11), W9), V("mon2", 1, J(11), at(J(12), 9), hh=22)]
    assert run(slots, bl.Stay(J(11), J(11), joined_at=at(J(11), 10), left_at=at(J(11), 23)), today=J(12)) == (200_000, 1, 4)
    comp = composition(vfacts(slots), vreal(slots), at(J(11), 10), at(J(11), 23))
    assert [d for d, _ in comp.starts(J(11), J(11))] == [J(11)] and not comp.holds("mon2") and comp.holds("mon")      # the numerator of the agreement itself, not only the smaller of the two sets


def test_a_closed_participation_before_the_first_record_goes_by_days_for_both_kinds_of_closing():
    """A1.3 stays: every stay closed before the first day was written: the composition is EMPTY, a leaving and a transfer alike."""
    slots = [V("mon", 1, J(11), at(J(12), 9)), V("wed", 3, J(11), at(J(12), 9))]
    f, real = vfacts(slots), vreal(slots)
    for transfer in (False, True):
        comp = composition(f, real, at(J(11), 10), at(J(11), 20), None, transfer)
        assert comp.pattern(J(1), J(31)) == () and not comp.holds("mon"), transfer


def test_the_weekday_of_a_day_is_the_one_it_had_at_its_first_lesson_when_the_original_days_are_worked_out():
    """Mon from 11.01 (09:00) and a day written 11.01 18:00 «from 18.01» as a Monday, moved to Wednesday «from 12.01» at 18:10 (before its first lesson): as a Monday it would be the original one (first Monday from 12.01 is 18.01), as a Wednesday
    it is a late day on purpose (13.01 is free): the month is Mon 4 + Wed 20, 27 = 6, the student from 11.01 (19:00) has Mon 11, 18, 25 + Wed 20, 27 = 5 of 6 = 667 000."""
    slots = [V("mon", 1, J(11), W9), V("x", 1, J(18), W18, revs=[(J(12), 3, at(J(11), 18, 10))])]
    assert run(slots, bl.Stay(J(11), None, joined_at=at(J(11), 19))) == (667_000, 5, 6)


def test_a_participation_closed_by_a_transfer_before_the_first_seen_day_was_written_is_empty_though_a_hidden_day_is_older():
    """The trial Saturday (written 20.12, taken off 05.01 without a lesson) is hidden; the week was written 11.01 09:00; a stay closed by a transfer 11.01 08:00 is closed before the first day it SEES was written: the composition is empty (A1.3)
    - the hidden day is not the first record."""
    slots = [TRIAL] + mw()
    comp = composition(vfacts(slots), vreal(slots), at(J(11), 7), at(J(11), 8), None, True)
    assert comp.pattern(J(1), J(31)) == () and not comp.holds("mon")


def test_the_original_view_of_a_day_is_the_one_it_had_at_its_first_lesson():
    """An original day corrected before its first lesson is read as corrected from the beginning (t07, t08); a contract that does not know the correction yet reads the old one."""
    f, real = vfacts(mw() + [V("x", 5, J(11), W9, revs=[(J(12), 4, at(J(11), 9, 10))])]), vreal(mw())
    known = composition(f, real, at(J(11), 10), None).pattern(J(1), J(31))
    unknown = composition(f, real, at(J(11), 9, 5), None).pattern(J(1), J(31))
    assert [d for d, _ in known if d.isoweekday() == 4] == [J(7), J(14), J(21), J(28)] and not [d for d, _ in known if d.isoweekday() == 5]
    assert [d for d, _ in unknown if d.isoweekday() == 5] == [J(1), J(8), J(15), J(22), J(29)] and not [d for d, _ in unknown if d.isoweekday() == 4]


def test_a_day_with_no_line_of_the_journal_is_not_original_by_the_second_branch():
    """A day of an old group (no line of the journal) is kept by its own date only: «from 13.01» with no line it is not original (it would start at its first lesson only by the record); the day of the same shape WITH the line is."""
    base = [V("mon", 1, J(11), W9)]
    without = vfacts(base + [V("wed", 3, J(13), None)])
    with_line = vfacts(base + [V("wed", 3, J(13), at(J(11), 9, 1))])
    assert not [d for d, _ in composition(without, vreal([]), at(J(1), 0), None).pattern(J(1), J(17)) if d.isoweekday() == 3]
    assert [d for d, _ in composition(with_line, vreal([]), at(J(1), 0), None).pattern(J(1), J(17)) if d.isoweekday() == 3] == [J(6), J(13)]


# ---------------------------------------------------------------------------------------------------------------- the memory of one loader


def test_two_contracts_of_one_group_in_one_loader_do_not_share_a_foreign_template():
    """The same loader (one ``shared`` memory) asks the pattern of two contracts of one group whose seen days differ: a closed one that saw the Monday only and an open one that sees the three days; each gets its own."""
    f, real = vfacts(LATE), vreal(LATE)
    memory = {}
    closed = composition(f, real, at(J(11), 10), at(J(11), 20), memory).pattern(J(1), J(31))
    open_ = composition(f, real, at(J(12), 12), None, memory).pattern(J(1), J(31))
    assert closed == composition(f, real, at(J(11), 10), at(J(11), 20), {}).pattern(J(1), J(31)) and len(closed) == 4
    assert open_ == composition(f, real, at(J(12), 12), None, {}).pattern(J(1), J(31)) and len(open_) == 13
    again = composition(f, real, at(J(11), 10), at(J(11), 20), memory, True).pattern(J(1), J(31))      # the same agreement closed by a transfer sees the schedule now
    assert again == open_ and again == composition(f, real, at(J(11), 10), at(J(11), 20), {}, True).pattern(J(1), J(31))


def test_corrected_day_two_contracts_in_one_loader():
    """The contract that knows the correction and the one that does not, in one memory: Thursday and Friday do not mix."""
    f, real = vfacts(mw() + [V("x", 5, J(11), W9, revs=[(J(12), 4, at(J(11), 9, 10))])]), vreal([])
    memory = {}
    a = composition(f, real, at(J(11), 9, 5), None, memory).pattern(J(1), J(31))
    b = composition(f, real, at(J(11), 10), None, memory).pattern(J(1), J(31))
    assert a == composition(f, real, at(J(11), 9, 5), None, {}).pattern(J(1), J(31)) and b == composition(f, real, at(J(11), 10), None, {}).pattern(J(1), J(31)) and a != b


# ---------------------------------------------------------------------------------------------------------------- properties (random worlds, a fixed seed)


def _typo_world(rnd: random.Random):
    """Good days written together and one day written by mistake and taken off before its first lesson (the stop is written not later than the next calendar day after the day itself)."""
    rec = at(J(rnd.randint(4, 12)), rnd.randint(8, 20))
    weekdays = rnd.sample(range(1, 8), rnd.randint(2, 4))
    pick = lambda wd, r: rnd.choice((biz(r), first_on(wd, biz(r) + ONE)))
    good = [V(f"g{i}", wd, pick(wd, rec), rec + timedelta(minutes=30 * rnd.randint(0, 3))) for i, wd in enumerate(weekdays[:-1])]
    wd = weekdays[-1]
    v = pick(wd, rec)
    typo = V("typo", wd, v, rec, stops=[(rec + timedelta(minutes=rnd.randint(5, 600)), v + timedelta(days=rnd.randint(0, (first_on(wd, v) - v).days)))])
    first = J(rnd.randint(1, 20))
    stay = bl.Stay(first, None, joined_at=rec + timedelta(minutes=rnd.randint(-3000, 3000)))
    slots = good + [typo]
    rnd.shuffle(slots)
    return good, slots, stay, rec


def test_property_a_mistaken_day_is_the_world_without_it():
    rnd = random.Random(9401)
    for _ in range(WORLDS):
        good, slots, stay, _ = _typo_world(rnd)
        assert run(slots, stay) == run(good, stay), ([(x.i, x.wd, str(x.vf), str(x.rec), x.stops) for x in slots], stay)


def test_property_the_sum_of_a_participation_closed_by_a_leaving_does_not_move_with_what_is_written_later():
    """Whatever is written (and stopped) after the moment of the leaving, the sum of the closed participation stays - but a stay of ONE day in a group with no lesson by then goes by days (A1.3) and is out of the comparison."""
    rnd = random.Random(9402)
    checked = 0
    for _ in range(WORLDS):
        _, slots, _, rec = _typo_world(rnd)
        lo = rec + timedelta(minutes=rnd.choice((rnd.randint(10, 2500), rnd.randint(2500, 9000))))
        first = min(biz(lo), J(rnd.randint(1, 20)))
        stay = bl.Stay(first, biz(lo), joined_at=min(rec, lo) - timedelta(minutes=rnd.randint(0, 600)), left_at=lo)
        later = []
        for x in slots:
            written = x.rec + timedelta(minutes=rnd.choice((0, 0, 1440, 2000)))
            vf = max(x.vf, biz(written))
            stops = []
            if x.stops:
                wr = max(x.stops[0][0], written + timedelta(minutes=5))
                stops = [(wr, max(x.stops[0][1], vf, biz(wr) + ONE))]
            later.append(V(x.i, x.wd, vf, written, stops=stops))
        then = [V(x.i, x.wd, x.vf, x.rec, stops=x.stops if x.stops and x.stops[0][0] <= lo else []) for x in later if x.rec <= lo]
        if not then:
            continue
        a, b = run(later, stay), run(then, stay)
        if (a and a[1]) or (b and b[1]):
            checked += 1
            assert (a or (0,))[0] == (b or (0,))[0], (a, b, [(x.i, x.wd, str(x.vf), str(x.rec), x.stops) for x in later], stay)
    assert checked > WORLDS // 4


def _head_pattern(slots, moment) -> list:
    """The pattern of an OPEN agreement of a world with no stop and no revision by the rule of the head 46766919: the original days (``original_slots`` over all the days) are in always, the others when written by the moment."""
    facts = [sr.SlotFact(x.i, x.wd, x.vf.isoformat(), x.rec) for x in slots]
    original = sr.original_slots(facts, [])
    out = []
    for x in slots:
        if x.i in original or (x.rec or at(x.vf, 0)) <= moment:
            day = J(1) if x.i in original else x.vf
            while day <= J(31):
                if day.isoweekday() == x.wd:
                    out.append(day)
                day += ONE
    return sorted(out)


def test_property_an_open_agreement_of_a_world_without_stops_and_corrections_is_the_head():
    """Only the groups that had NO edit before their first lesson: an agreement made before 00:00 of the first lesson of the group is raised to it (ALGO-94, 14.2: before it the schedule is a draft), the others are the head."""
    rnd = random.Random(9403)
    kept = 0
    for _ in range(WORLDS):
        weekdays = rnd.sample(range(1, 8), rnd.randint(2, 4))
        base = J(rnd.randint(4, 14))
        slots = [V(f"s{k}", wd, max(J(1), first_on(wd, base) + timedelta(days=rnd.choice((0, 0, 7, 14, -2, 1)))), at(base, rnd.randint(7, 20)) + timedelta(minutes=rnd.choice((0, 5, 600, 1400, 2900))) if rnd.random() < 0.9 else None, rnd.choice((9, 15))) for k, wd in enumerate(weekdays)]
        moment = at(J(rnd.randint(1, 20)), rnd.randint(7, 21))
        if moment < at(min(first_on(x.wd, x.vf) for x in slots), 0):
            continue
        kept += 1
        comp = composition(vfacts(slots), vreal(slots), moment, None)
        assert [d for d, _ in comp.pattern(J(1), J(31))] == _head_pattern(slots, moment), ([(x.i, x.wd, str(x.vf), str(x.rec)) for x in slots], moment)
    assert kept > WORLDS // 3


def test_property_the_memory_of_a_loader_gives_the_answers_of_a_fresh_one():
    rnd = random.Random(9404)
    for _ in range(WORLDS // 3):
        _, slots, _, rec = _typo_world(rnd)
        if rnd.random() < 0.5:
            slots.append(V("late", rnd.randint(1, 7), J(rnd.randint(11, 25)), rec + timedelta(days=rnd.randint(0, 3), minutes=rnd.randint(0, 600))))
        f, real = vfacts(slots), vreal(slots)
        memory = {}
        for _ in range(4):
            moment = rec + timedelta(minutes=rnd.randint(-3000, 5000))
            closed = None if rnd.random() < 0.5 else moment + timedelta(minutes=rnd.randint(0, 3000))
            transfer = closed is not None and rnd.random() < 0.4
            a, b = composition(f, real, moment, closed, memory, transfer), composition(f, real, moment, closed, {}, transfer)
            for call in (lambda c: c.pattern(J(1), J(31)), lambda c: c.agreed(J(1), J(31)), lambda c: c.starts(J(1), J(31))):
                assert call(a) == call(b), (moment, closed, transfer)

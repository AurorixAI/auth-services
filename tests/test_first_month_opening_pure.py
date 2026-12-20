"""ALGO-103 (FIRST_MONTH_THEORY 15.1): the month a group opened in is counted by LESSONS for every student.  A student's first paid day is not earlier than the first lesson of the group ``F`` when the schedule has a
lesson between his «Оплата с» and ``F``; the rest is the ordinary incomplete month: price x (his lessons from ``F``) / (all lessons of the month by the schedule).

Pure: no database.  The worlds run the real ``facts_of`` -> ``composition_of`` -> ``run_ledger`` (nothing is patched).  February 2027 (1.02 is a Monday, Mon / Wed / Fri: 12 lessons, 6 of them from 15.02), January 2027 (13 lessons),
price 800 000, the common month from the 1st.  The sums are counted by hand; the oracle of the properties counts the lessons from a list of weekdays and the dates, the ledger is not asked.
"""
import random
from dataclasses import replace
from datetime import date as D, timedelta

import pytest

from src.auth import billing_ledger as bl
from src.auth import pay_due, pay_upcoming
from src.auth import payment_status as ps
from tests.pay2_ledger_helpers import credit, flat, make, pause
from tests.test_first_month_visible_pure import V, at, first_on, vfacts, vreal, composition

pytestmark = pytest.mark.time_limit(280)

MWF = (1, 3, 5)
REC = at(D(2027, 1, 18), 10)
TODAY = D(2027, 2, 28)


def F(day: int) -> D:
    return D(2027, 2, day)


def J(day: int) -> D:
    return D(2027, 1, day)


def sched(weekdays, valid_from, rec, **kw):
    return [V(f"d{w}", w, valid_from, rec, **kw) for w in weekdays]


def stay(first, last=None, joined=None, left=None):
    return bl.Stay(first, last, joined_at=joined or at(D(2027, 1, 20), 10), left_at=left)


def world(slots, stays, today=TODAY, credits=(), pauses=(), anchor=ps.FIXED_DAY, day=1, price=800_000, price_at=None, cancels=(), intervals=(), regimes=None, start=D(2027, 1, 1), order=None):
    facts, real, shared = vfacts(slots, intervals), vreal(slots), {}
    inp = make(today=today, stays=stays if isinstance(stays, list) else [stays], price_at=price_at or flat(price), regimes=regimes or [bl.Regime(anchor=anchor, billing_day=day)], start=start, credits=list(credits))
    days = lambda a, b: [D.fromisoformat(x["occurrenceDate"]) for x in real(a, b)]
    return replace(inp, pauses=tuple(pauses), composition=lambda m, c: composition(facts, real, m, c, shared), regular_only_from=D(2026, 1, 1), lesson_days=days, regular_lesson_days=days,
                   centre_cancels=tuple(cancels), recalc_versions=(bl.RecalcVersion(D(2026, 1, 1), True),) if cancels else ())


def periods(inp):
    ledger = bl.run_ledger(inp)
    return ledger, [s for s in ledger.segments if s.kind == "period"]


def charged(inp, start):
    """The charge of the period that begins on ``start``: ``(amount, lessons of the student, lessons of the month)`` (``(0, 0, 0)`` = no charge)."""
    _, segs = periods(inp)
    found = [(s.amount, s.lessons_in_part, s.lessons_in_period) for s in segs if s.period_start == start and s.amount > 0]
    return found[0] if found else (0, 0, 0)


def amount(inp, start):
    return charged(inp, start)[0]


def sticker(inp, dd=5):
    ledger = bl.run_ledger(inp)
    due = pay_due.classify(ledger, inp.today, dd, 2, True)
    return ledger, due, pay_upcoming.forecast(inp, ledger, dd, 2)


G15 = lambda: sched(MWF, F(15), REC)


# ---------------------------------------------------------------------------------------------------------------- the sums


@pytest.mark.parametrize("first", [1, 3, 15])
def test_a_group_opened_on_the_15th_every_student_pays_the_six_lessons_from_it(first):
    """Mon / Wed / Fri 12 lessons in February, 6 from 15.02: 800 000 x 6 / 12 = 400 000 for the student of the 1st, the 3rd and the 15th alike (before: 800 000, 400 000, 400 000)."""
    assert charged(world(G15(), stay(F(first))), F(1)) == (400_000, 6, 12)


def test_a_group_opened_in_march_charges_nothing_for_february_and_the_full_month_for_march():
    """The first lesson is 01.03: February has no lesson of the group (0), March is whole (800 000); the forecast of the student of 01.02 is «01.03» (before: 800 000 for February)."""
    inp = world(sched(MWF, D(2027, 3, 1), REC), stay(F(1)), today=F(20))
    ledger, due, upcoming = sticker(inp)
    assert amount(inp, F(1)) == 0 and (ledger.debt, due.name) == (0, "none")
    assert amount(replace(inp, today=D(2027, 3, 5)), D(2027, 3, 1)) == 800_000
    assert upcoming is not None and (upcoming.begin, upcoming.amount) == (D(2027, 3, 1), 800_000)


def test_a_group_opened_on_the_11th_of_january_nine_of_thirteen():
    """Mon 11 / Wed 13 / Fri 15 (each day from its own first lesson); January has 13 lessons, 9 from 11.01: 800 000 x 9 / 13 = 553 846 -> 554 000 (before: 800 000)."""
    slots = [V(f"d{w}", w, first_on(w, J(11)), at(J(8), 10)) for w in MWF]
    assert charged(world(slots, stay(J(1), joined=at(J(8), 11)), today=J(31)), J(1)) == (554_000, 9, 13)


def test_the_first_lesson_of_the_month_is_the_opening_the_month_is_whole():
    """The group opens on Monday 01.02, the first lesson of the month: nothing is cut (800 000, as before)."""
    assert amount(world(sched(MWF, F(1), REC), stay(F(1))), F(1)) == 800_000


def test_a_month_that_begins_on_a_day_without_a_lesson_is_whole_when_the_first_lesson_is_the_next_day():
    """April 2027 begins on Thursday 01.04, the group opens on 01.04, its first lesson is Friday 02.04: no lesson of the schedule lies between the student's day and F - 800 000 and the basis is «full»."""
    inp = world(sched(MWF, D(2027, 4, 1), REC), stay(D(2027, 4, 1)), today=D(2027, 4, 30))
    _, segs = periods(inp)
    first = next(s for s in segs if s.period_start == D(2027, 4, 1))
    assert (first.amount, first.basis) == (800_000, "full")


def test_the_common_day_ten_the_month_of_the_opening_is_a_cell_of_twelve_lessons_ten_from_the_opening():
    """The cell 10.02 .. 09.03 holds 12 lessons (Wed 10, Fri 12, Mon 15, Wed 17, Fri 19, Mon 22, Wed 24, Fri 26, Mon 1, Wed 3, Fri 5, Mon 8), 10 of them from 15.02: 800 000 x 10 / 12 = 667 000 (before: 800 000)."""
    assert charged(world(G15(), stay(F(10)), today=D(2027, 3, 12), day=10), F(10)) == (667_000, 10, 12)


# ---------------------------------------------------------------------------------------------------------------- the term


def test_the_term_counts_from_the_opening_no_debt_before_it_and_a_term_from_it():
    """Student of 01.02, group 15.02, the term of 5 days: on 07.02 nothing is owed (before: a debt of 800 000 from the 1st); on 16.02 «к оплате до 19.02» (the 15th + 4 days); on 21.02 a debt."""
    g = G15()
    before = sticker(world(g, stay(F(1)), today=F(7)))
    assert (before[0].debt, before[1].name) == (0, "none") and before[2] is not None and before[2].begin == F(15)
    on_16 = sticker(world(g, stay(F(1)), today=F(16)))[1]
    assert (on_16.name, on_16.due_amount, on_16.due_until) == ("due", 400_000, F(19))
    on_21 = sticker(world(g, stay(F(1)), today=F(21)))
    assert on_21[1].name == "debt" and on_21[1].debt_amount == 400_000 and on_21[0].debt == 400_000


# ---------------------------------------------------------------------------------------------------------------- the intersections


def cancels(days):
    return [bl.CentreCancel(F(d), f"d{F(d).isoweekday()}", at(F(d), 9), at(F(d), 15)) for d in days]


def net(inp, start=F(1)):
    ledger, _ = periods(inp)
    return amount(inp, start) - ledger.recalculated


def test_a_centre_cancel_of_one_lesson_costs_a_sixth_of_the_period_all_six_cost_all_of_it():
    """400 000 for 6 lessons: one cancelled lesson takes 400 000 / 6 = 66 667 -> 67 000 off (333 000), all six take it all (0): the denominator is the one of the period, nothing is taken twice."""
    assert net(world(G15(), stay(F(1)), cancels=cancels([17]))) == 333_000
    assert net(world(G15(), stay(F(1)), cancels=cancels([15, 17, 19, 22, 24, 26]))) == 0


def test_a_leaving_pause_and_return_inside_the_month_of_the_opening():
    """Leaving 22.02 evening: 15, 17, 19, 22 = 4 of 12 = 267 000.  Pause 22-28.02: 15, 17, 19 = 3 of 12 = 200 000.  Pause 01-10.02 (before the opening): 400 000.  Left 19.02, back 24.02: 15, 17, 19, 24, 26 = 5 of 12 = 333 000."""
    g = G15()
    assert amount(world(g, stay(F(1), F(22), left=at(F(22), 20)), today=D(2027, 3, 2)), F(1)) == 267_000
    assert amount(world(g, stay(F(1)), pauses=[pause(F(22), F(28), F(21))]), F(1)) == 200_000
    assert amount(world(g, stay(F(1)), pauses=[pause(F(1), F(10), F(1))]), F(1)) == 400_000
    back = [stay(F(1), F(19), left=at(F(19), 20)), bl.Stay(F(24), None, joined_at=at(F(24), 10))]
    assert amount(world(g, back), F(1)) == 333_000


def test_a_friday_stopped_from_20_02_leaves_five_of_twelve_for_everyone():
    """Mon / Wed / Fri from 15.02, the Friday stopped from 20.02 (written 18.02): the lessons of the student 15, 17, 19, 22, 24 = 5 of the 12 of the month: 333 000 for the student of the 1st and of the 3rd alike."""
    slots = [V("d1", 1, F(15), REC), V("d3", 3, F(15), REC), V("d5", 5, F(15), REC, stops=[(at(F(18), 10), F(20))])]
    assert amount(world(slots, stay(F(1))), F(1)) == amount(world(slots, stay(F(3))), F(1)) == 333_000


def test_the_archive_of_the_group_moves_the_opening_to_the_first_lesson_that_was_held():
    """Written 18.01 «from 01.02», the group was in the archive 25.01 - 12.02 10:00: the first lesson held is Friday 12.02 15:00 -> 12, 15, 17, 19, 22, 24, 26 = 7 of 12 = 467 000 (before: 800 000)."""
    inp = world(sched(MWF, F(1), REC), stay(F(1)), intervals=[(at(J(25), 10), at(F(12), 10))])
    assert amount(inp, F(1)) == 467_000


def test_a_student_who_left_before_the_schedule_was_written_is_counted_by_days_as_before():
    """He lived 01.01 - 12.01 and left 12.01 evening, the schedule «from 14.01» was written on 14.01: no lesson was in his time - the composition is empty and the month is counted by days: 12 / 31 x 800 000 = 310 000."""
    inp = world(sched(MWF, J(14), at(J(14), 10)), stay(J(1), J(12), joined=at(J(11), 9), left=at(J(12), 20)), today=J(20))
    assert amount(inp, J(1)) == 310_000


def test_a_sunday_from_the_11th_and_a_wednesday_written_on_the_13th_six_of_eight():
    """Sunday from 11.01 (17, 24, 31 = 3) and Wednesday written on 13.01 (13, 20, 27 = 3): 6 of the 8 lessons of the month = 600 000 for a student of 01.01 added on the 14th."""
    slots = [V("d7", 7, J(11), at(J(11), 10)), V("d3", 3, J(13), at(J(13), 9))]
    assert charged(world(slots, stay(J(1), joined=at(J(14), 11)), today=J(31)), J(1)) == (600_000, 6, 8)


def test_the_price_individual_changed_in_the_month_and_the_package():
    """Individual 500 000: 250 000.  800 000 -> 900 000 from 10.02: the price of the day of the opening, 900 000 x 6 / 12 = 450 000 for the student of the 1st and of the 15th.  The package is a package still (see below: the rule does not touch it)."""
    g = G15()
    assert amount(world(g, stay(F(1)), price=500_000), F(1)) == 250_000
    changed = flat(800_000, changes={F(10): 900_000})
    assert amount(world(g, stay(F(1)), price_at=changed), F(1)) == amount(world(g, stay(F(15)), price_at=changed), F(1)) == 450_000
    assert bl.run_ledger(world(g, stay(F(1)), regimes=[bl.Regime(mode=bl.LESSONS, package_size=12)])).mode == bl.LESSONS


def test_paid_in_advance_the_advance_stays_until_the_opening_and_is_halved_from_it():
    """800 000 paid on 03.02: before 15.02 it is an advance of 800 000 (nothing charged); from 15.02 400 000 is spent and 400 000 stays."""
    paid = [credit("p", F(3), 800_000)]
    before = bl.run_ledger(world(G15(), stay(F(1)), today=F(10), credits=paid))
    assert (before.advance, before.debt) == (800_000, 0)
    after = bl.run_ledger(world(G15(), stay(F(1)), today=TODAY, credits=paid))
    assert (after.advance, after.debt) == (400_000, 0)


def test_a_forgiveness_entered_before_the_start_was_moved_is_not_burnt():
    """800 000 forgiven on 05.02 while the group was «from 01.02»; the group is moved to 15.02: the period costs 400 000 and the forgiveness (800 000) covers it - no debt, the forgiveness is on the account, not lost."""
    forgiven = [credit("w", F(5), 800_000, kind=bl.WRITEOFF)]
    ledger = bl.run_ledger(world(G15(), stay(F(1)), credits=forgiven))
    assert (ledger.debt, amount(world(G15(), stay(F(1)), credits=forgiven), F(1))) == (0, 400_000)


def test_an_old_group_with_the_archive_a_day_written_later_and_a_full_change_of_days_stays_whole():
    """The group works since 10.2026: an archive 01-12.02, a Saturday written 05.02 «from 06.02», a change of all days (Mon / Wed / Fri until 12.02, Tue / Thu from 16.02) do NOT make February incomplete: 800 000 as before."""
    old = sched(MWF, D(2026, 10, 1), at(D(2026, 9, 25), 10))
    assert amount(world(old, stay(F(1)), intervals=[(at(F(1), 0), at(F(12), 10))]), F(1)) == 800_000
    assert amount(world(old + [V("d6", 6, F(6), at(F(5), 10))], stay(F(1))), F(1)) == 800_000
    swapped = [replace(x, stops=[(at(F(12), 18), F(13))]) for x in old] + sched((2, 4), F(16), at(F(12), 18))
    assert amount(world(swapped, stay(F(1))), F(1)) == 800_000


def test_the_personal_month_starts_with_the_opening_fifteenth_to_fourteenth_costs_the_full_price():
    """The personal month (the month of the day «Оплата с»): the student of 01.02, group 15.02 - the month is 15.02 - 14.03 for 800 000, not 01.02 - 28.02 (before: 800 000 for 01.02 - 28.02 and a part of the next)."""
    inp = world(G15(), stay(F(1)), today=D(2027, 3, 20), anchor=ps.PAYMENT_DATE)
    _, segs = periods(inp)
    first = next(s for s in segs if s.amount > 0)
    assert (first.period_start, first.period_end, first.amount) == (F(15), D(2027, 3, 14), 800_000)


def test_the_own_first_day_of_the_student_is_kept_apart_from_the_charged_one():
    """The field the forgiveness and the question of ALGO-95 read: the student of 01.02 is charged from 15.02, ``came`` is still 01.02; the student of 15.02 has no shift (``None``)."""
    _, segs = periods(world(G15(), stay(F(1))))
    first = next(s for s in segs if s.kind == "period" and s.amount > 0)
    assert (first.days[0], first.came) == (F(15), F(1))
    _, segs = periods(world(G15(), stay(F(15))))
    first = next(s for s in segs if s.kind == "period" and s.amount > 0)
    assert (first.days[0], first.came) == (F(15), None)


# ---------------------------------------------------------------------------------------------------------------- the properties by an oracle written from the weekdays


def mdays(a, b, weekdays):
    return [a + timedelta(days=k) for k in range((b - a).days + 1) if (a + timedelta(days=k)).isoweekday() in weekdays]


CELLS = [(J(1), J(31)), (F(1), F(28)), (D(2027, 3, 1), D(2027, 3, 31)), (D(2027, 4, 1), D(2027, 4, 30))]
ORACLE_WORLDS = 1500


def at_day(moment):
    """The business day (Tashkent) of a naive UTC moment."""
    from src.auth import business_clock
    return business_clock.utc_to_business_date(moment)


def bc_start(day):
    """00:00 of a business day as the naive UTC moment."""
    from src.auth import schedule_composition
    return schedule_composition.day_start(day)


def test_property_the_sum_is_the_price_by_the_lessons_from_the_opening_for_any_start_and_any_order_of_entering():
    """1500 worlds: the weekdays (1-3), the first day of the group (any of 75 days), «ahead» (every day from the first day) or each day from its own first lesson, an extra day written and removed before the start, the student's day
    (month starts and any day), entered before or after the schedule.  The sum of every month = price x (lessons from max(his day, F)) / (lessons of the month) - from the dates, the ledger is not asked."""
    rnd, bad = random.Random(103), []
    for k in range(ORACLE_WORLDS):
        wds = tuple(sorted(rnd.sample(range(1, 7), rnd.choice((2, 2, 3, 3, 1)))))
        start = J(1) + timedelta(days=rnd.randrange(0, 75))
        ahead = rnd.random() < .5
        rec = at(start - timedelta(days=rnd.randrange(1, 20)), rnd.randrange(9, 20))
        slots = [V(f"d{w}", w, start if ahead else first_on(w, start), rec + timedelta(minutes=w)) for w in wds]
        if rnd.random() < .3:
            extra = rnd.choice([w for w in range(1, 7) if w not in wds])
            slots.append(V("x", extra, start, rec + timedelta(minutes=9), stops=[(rec + timedelta(hours=1), start)]))
        paid_from = J(1) + timedelta(days=rnd.choice((0, 31, 59, rnd.randrange(0, 80))))
        joined = rec + rnd.choice((-1, 1)) * timedelta(days=rnd.randrange(0, 8), minutes=33)
        ledger = bl.run_ledger(world(slots, stay(paid_from, joined=joined), today=D(2027, 4, 30)))
        opening = min(first_on(w, start) for w in wds)
        written = at_day(rec)
        # R6 rule 2 (from the dates, not from the ledger): a cell of the student over BEFORE the day the schedule was first written, and he was in the group by its end - the group has been working, nothing is moved to the opening: a cell he is in whole costs
        # the whole price (a cell he comes into in the middle is not asked)
        worked = any(b < written and b >= paid_from and joined < bc_start(b + timedelta(days=1)) for a, b in CELLS)
        for a, b in CELLS:
            if b < paid_from:
                continue
            whole = mdays(a, b, wds)
            want = ps.prorated(800_000, sum(1 for d in whole if d >= max(paid_from, opening)), len(whole))
            if worked:
                if a < paid_from:
                    continue
                want = 800_000
            got = sum(s.amount for s in ledger.segments if s.kind == "period" and s.period_start == a)
            if got != want:
                bad.append((wds, start, opening, paid_from, a, got, want))
    assert not bad, bad[:3]


def test_property_the_sum_does_not_depend_on_which_day_before_the_opening_the_student_pays_from():
    """The same group of 15.02, the student pays from any day 01.02 .. 15.02: the sum of February is 400 000 for all of them (a lesson of the schedule lies between his day and F for every day up to the 14th that has one before the 15th - the
    13th and the 14th have none: Sat / Sun, the first lesson after them is the 15th - they are the same too)."""
    assert {amount(world(G15(), stay(F(d))), F(1)) for d in range(1, 16)} == {400_000}


def test_property_the_order_of_entering_the_student_and_the_schedule_changes_nothing():
    """The schedule written before the student (11.01 evening, «from 12.01») or after him (the student of 01.01 entered 05.01): the same first lesson, the same sum - 9 of 13? no: from 12.01 Mon 18, 25 / Wed 13, 20, 27 / Fri 15, 22, 29 = 8 of 13 = 492 000."""
    slots = sched(MWF, J(12), at(J(11), 18))
    before = amount(world(slots, stay(J(1), joined=at(J(11), 19)), today=J(31)), J(1))
    after = amount(world(slots, stay(J(1), joined=at(J(5), 9)), today=J(31)), J(1))
    assert before == after == 492_000


def test_the_opening_is_read_from_the_days_of_the_agreement_not_from_the_group_now():
    """The student left on Saturday 20.02; a Saturday «from 06.02» was written on 25.02, after he had left: his contract does not hold it, so his first paid day is Monday 15.02 (not 06.02) and he pays 15, 17, 19 = 3 of 12 = 200 000;
    the group «now» began on 06.02 - the opening of the group is not the opening of his contract."""
    inp = world(G15() + [V("d6", 6, F(6), at(F(25), 10))], stay(F(1), F(20), left=at(F(20), 20)), today=D(2027, 3, 2))
    _, segs = periods(inp)
    first = next(s for s in segs if s.kind == "period" and s.period_start == F(1))
    assert (first.amount, first.days[0], first.came) == (200_000, F(15), F(1))


def test_a_package_is_not_moved_by_the_opening():
    """A student of a package starts his count on his own day: the piece of his stay is 01.02 - (the package counts lessons, not the calendar), the calendar mode of the same world starts it on the opening 15.02."""
    package = [bl.Regime(mode=bl.LESSONS, package_size=12)]
    assert bl._pieces_of(world(G15(), stay(F(1)), regimes=package))[4] == [(F(1), None)]
    assert bl._pieces_of(world(G15(), stay(F(1))))[4] == [(F(15), None)]


# ---------------------------------------------------------------------------------------------------------------- ``Ledger.own_first`` and the one place of the shift (R6 items 4, 5)


def own_first_of(inp):
    return bl.run_ledger(inp).own_first


def test_own_first_is_there_with_no_period_in_the_book_and_is_not_cut_by_the_month():
    """Group of 15.02 (written 18.01), today 20.01, the student pays from 01.01: nothing of the group is in the book yet - and the field already says the first own day, 01.01 (January is not a cell of the book).  The student of 01.02, today 28.02:
    ``came`` of the period is cut by the month (01.02), the field is the day itself.  The student of 15.02 and the one of a package: nothing was moved, ``None``."""
    assert own_first_of(world(G15(), stay(J(1), joined=at(J(5), 9)), today=J(20))) == J(1)
    inp = world(G15(), stay(J(1), joined=at(J(5), 9)), today=D(2027, 2, 28))
    ledger, segs = periods(inp)
    assert ledger.own_first == J(1) and [s.came for s in segs if s.amount > 0 and s.days[0] == F(15)] == [F(1)]
    assert own_first_of(world(G15(), stay(F(15)))) is None
    assert own_first_of(world(G15(), stay(F(1)), regimes=[bl.Regime(mode=bl.LESSONS, package_size=12)])) is None


def test_own_first_is_the_earliest_own_day_and_does_not_depend_on_a_pause():
    """A pause 15-16.02 on a student of 03.02: the charged day is 17.02, the own day is still 03.02.  Two stays of the same student - the first one is closed before the opening (no piece, nothing moved), the second begins exactly with F:
    nothing is moved, ``None`` and no ``came`` (the day of the opening is not given to a stay that began on it)."""
    inp = world(G15(), stay(F(3)), pauses=[pause(F(15), F(16), F(14))])
    ledger, segs = periods(inp)
    assert ledger.own_first == F(3) and [(s.days[0], s.came) for s in segs if s.amount > 0][0] == (F(17), F(3))
    inp = world(G15(), [stay(F(1), F(3), left=at(F(3), 20)), bl.Stay(F(15), None, joined_at=at(F(15), 9))])
    ledger, segs = periods(inp)
    assert ledger.own_first is None and [s.came for s in segs if s.amount > 0] == [None]


def test_the_shift_is_counted_in_one_place_pieces_of_gives_the_first_charged_day_and_the_own_one():
    """``_pieces_of`` returns the dictionary «the first charged day of a piece -> its own first day»; the book reads it and counts nothing of its own (the student of 01.02 with the group of 15.02: ``{15.02: 01.02}``)."""
    assert bl._pieces_of(world(G15(), stay(F(1))))[6] == {F(15): F(1)}
    assert bl._pieces_of(world(G15(), stay(F(15))))[6] == {}

"""REGIME-PREVIEW правка 3 (03.12.2026), А1/А8: «смена действует с момента сохранения» - the core of the book (pure ledger, no database).

A student on PACKAGES of 10 (500 000 a package) when the centre saves a deferred change on day ``c`` at the moment ``at``.  Whether his package HAS BEGUN is decided by the lessons that began BY THE SCHEDULE before the
moment of the saving: the lessons of the days before ``c`` and the lessons of ``c`` that began before ``at`` (``billing_ledger._lessons_switch``).  What the teacher marks later does not move the day of the transition of a lesson
that begins after the saving.

The world (the numbers are written from these rows, LESSONS 216, 224):
* Mon/Wed/Fri 15:00-16:00 Tashkent = 10:00 UTC (the clock of ``Regime.at`` and of the start of a lesson is naive UTC); a lesson at 10:00 / 17:00 Tashkent is 05:00 / 12:00 UTC;
* December 2026: Tue 1 .. Thu 31: lessons 2, 4, 7, 9, 11, 14, 16, 18, 21, 23, 25, 28, 30 = 13 (the cell of the shared month from the 1st), the 1st of January is Friday;
* November 2026: 2, 4, 6, 9, 11, 13, 16, 18, 20, 23, 25, 27, 30 (13), October 2026: 2, 5, 7, 9, 12, 14, 16, 19, 21, 23, 26, 28, 30;
* the new way is «общий месяц с 1-го числа»: a month costs 650 000 (the variant 780 000), a package 500 000; a lesson of the month: 650 000 / 13 = 50 000 (780 000 / 13 = 60 000);
* the student joined on 01.11 (the case 7: on 03.12); «N counted before» = he was marked at N lessons before ``c`` (the others of the schedule were not counted: no mark or an excused absence).
The price of the new way is dated by a day of the test (the group has ONE price: a package that begins on or after the day of the price costs the price of its FIRST lesson).
"""
import random
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from src.auth import billing_ledger as bl
from src.auth import payment_status as ps
from src.auth import payroll_engine as engine

from tests.pay2_ledger_helpers import credit, flat

D = date
DT = datetime
PACK10 = bl.Regime(mode=bl.LESSONS, package_size=10)
FIRST_NOV = D(2026, 11, 1)
OLD_ORACLE_DAY = None


def mwf(a: date, b: date):
    out, d = [], a
    while d <= b:
        if d.weekday() in (0, 2, 4):
            out.append(d)
        d += timedelta(days=1)
    return out


def utc(day: date, hour: int, minute: int = 0) -> datetime:
    """The Tashkent wall time ``hour:minute`` of ``day`` as the naive UTC the book reads (UTC+5)."""
    return datetime(day.year, day.month, day.day, hour, minute) - timedelta(hours=5)


def lesson(day: date, hour: int = 15, lid: str = "") -> bl.CountedLesson:
    return bl.CountedLesson(day, lid or f"l{day.isoformat()}", utc(day, hour))


NOV_10 = [lesson(d) for d in mwf(D(2026, 11, 2), D(2026, 11, 23))]                         # 2, 4, 6, 9, 11, 13, 16, 18, 20, 23 - ten lessons
assert len(NOV_10) == 10
DEC_AFTER_7 = [lesson(d) for d in mwf(D(2026, 12, 7), D(2026, 12, 28))]                    # 7, 9, 11, 14, 16, 18, 21, 23, 25, 28 - ten lessons


def new_way(c: date, at: datetime, **kw) -> bl.Regime:
    return bl.Regime(effective_from=c, defer=True, at=at, **({"anchor": ps.FIXED_DAY, "billing_day": 1} | kw))


def book(counted, c, at, *, today=D(2026, 12, 31), month=650_000, price_from=D(2026, 12, 1), new=None, old=PACK10, stay=FIRST_NOV, credits=(), **kw):
    """The ledger of the student: the old way, the version saved on ``c`` at ``at``; the price of a package 500 000, from ``price_from`` the price is ``month``."""
    inp = bl.LedgerInput(today=today, accounting_start=D(2026, 9, 1), stays=(bl.Stay(stay),), regimes=(old, new or new_way(c, at)),
                         price_at=flat(500_000, changes={price_from: month}), lesson_days=lambda a, b: mwf(a, b), pattern_days=lambda a, b: mwf(a, b),
                         counted_lessons=tuple(counted), credits=tuple(credits), **kw)
    return inp, bl.run_ledger(inp)


def switch_day(inp: bl.LedgerInput) -> date:
    (piece,) = bl.regime_starts(inp, inp.regimes).pieces
    return piece[2][-1]


def shape(lg: bl.Ledger):
    return [(s.kind, s.period_start, s.period_end, s.amount) for s in lg.segments]


# the OLD rule (before the fix) as an independent oracle: lessons of the days BEFORE and ON ``c`` (the whole day), the day after the last lesson of the package that has begun
def old_rule(size: int, days, begin: date, c: date) -> date:
    held = sorted(d for d in days if d >= begin)
    n = sum(1 for d in held if d <= c)
    if n == 0:
        return c
    if n % size == 0:
        return c + timedelta(days=1)
    end = ((n + size - 1) // size) * size
    return held[end - 1] + timedelta(days=1) if len(held) >= end else date.max


# ====================================================================================================== 1.  Thursday 03.12 10:00, nothing counted before: the first lesson is Friday 04.12


@pytest.mark.parametrize("marked", [[], [D(2026, 12, 4)], [D(2026, 12, 4), D(2026, 12, 7), D(2026, 12, 9)]], ids=["no_lesson_marked", "friday_marked", "all_marked"])
def test_a8_1_nothing_counted_before_the_saving_the_new_way_acts_from_the_day_of_the_saving_whenever_the_lessons_are_marked(marked):
    # 03.12 10:00 = 05:00 UTC.  Counted before: 0 -> the transition is 03.12 whatever is marked later (lessons of the days AFTER the day of the saving are not asked).  The month from 03.12: lessons 4, 7, 9, 11, 14, 16, 18, 21, 23, 25, 28, 30
    # = 12 of 13: 650 000 x 12 / 13 = 600 000
    inp, lg = book([lesson(d) for d in marked], D(2026, 12, 3), utc(D(2026, 12, 3), 10))
    assert switch_day(inp) == D(2026, 12, 3)
    assert shape(lg) == [("period", D(2026, 12, 1), D(2026, 12, 31), 600_000)] and lg.charged == 600_000


# ====================================================================================================== 2.  Monday 07.12 10:00, 0 counted before; the lesson of 07.12 15:00 is marked in the evening


@pytest.mark.parametrize("month, expected", [(650_000, 550_000), (780_000, 660_000)])
def test_a8_2_the_lesson_that_begins_after_the_saving_is_the_new_way_and_the_book_is_the_same_before_and_after_it_is_marked(month, expected):
    # 07.12 10:00; lessons of the month from 07.12: 7, 9, 11, 14, 16, 18, 21, 23, 25, 28, 30 = 11 of 13: 650 000 x 11 / 13 = 550 000; 780 000 x 11 / 13 = 660 000
    at = utc(D(2026, 12, 7), 10)
    before = book([], D(2026, 12, 7), at, month=month, price_from=D(2026, 12, 7))
    after = book([lesson(D(2026, 12, 7))], D(2026, 12, 7), at, month=month, price_from=D(2026, 12, 7))
    assert switch_day(before[0]) == switch_day(after[0]) == D(2026, 12, 7)
    assert shape(before[1]) == shape(after[1]) == [("period", D(2026, 12, 1), D(2026, 12, 31), expected)]
    assert before[1].charged == after[1].charged == expected and before[1].debt == after[1].debt


def test_a8_2_the_old_entry_without_a_moment_counts_the_lesson_of_the_day_of_the_saving_as_before():
    # no ``at`` = the end of the day: the lesson of 07.12 is counted (n = 1: the package has begun, it is finished first) - the rule of before the fix; the transition waits for the 10th lesson (here: 7, 9, 11, 14, 16, 18, 21, 23, 25, 28)
    held = [lesson(d) for d in mwf(D(2026, 12, 7), D(2026, 12, 28))]
    inp, lg = book(held, D(2026, 12, 7), None, new=bl.Regime(effective_from=D(2026, 12, 7), defer=True, anchor=ps.FIXED_DAY, billing_day=1), price_from=D(2026, 12, 8))
    assert switch_day(inp) == D(2026, 12, 29)
    assert shape(lg)[0] == ("package", D(2026, 12, 7), D(2026, 12, 28), 500_000)


# ====================================================================================================== 3 / 4.  Monday 07.12, ten counted before


@pytest.mark.parametrize("month, tail", [(650_000, 50_000), (780_000, 60_000)])
def test_a8_3_a_lesson_that_began_before_the_saving_began_the_second_package_it_is_finished_first(month, tail):
    # 07.12 20:00 = 15:00 UTC.  Ten counted before 07.12 (02.11 .. 23.11) + the lesson of 07.12 15:00 (10:00 UTC, before the saving) -> n = 11: the second package has begun and goes on to its 10th lesson:
    # 7, 9, 11, 14, 16, 18, 21, 23, 25, 28 -> the transition is 29.12.  The package 500 000 (the price of ITS first lesson: the price of the month is dated 08.12) + 30.12 of the cell: 1 of 13 = 650 000 / 13 = 50 000 (780 000 / 13 = 60 000)
    at = utc(D(2026, 12, 7), 20)
    inp, lg = book(NOV_10 + DEC_AFTER_7, D(2026, 12, 7), at, month=month, price_from=D(2026, 12, 8))
    assert switch_day(inp) == D(2026, 12, 29)
    assert shape(lg) == [("package", D(2026, 11, 2), D(2026, 11, 23), 500_000), ("package", D(2026, 12, 7), D(2026, 12, 28), 500_000), ("period", D(2026, 12, 1), D(2026, 12, 31), tail)]
    assert lg.charged == 500_000 + 500_000 + tail
    # while the second package is open (today 09.12: lessons 7 and 9) there is no transition yet and no month
    inp, lg = book(NOV_10 + DEC_AFTER_7[:2], D(2026, 12, 7), at, today=D(2026, 12, 9), month=month, price_from=D(2026, 12, 8))
    assert switch_day(inp) == date.max and [s.kind for s in lg.segments] == ["package", "package"]


@pytest.mark.parametrize("month, debt", [(650_000, 50_000), (780_000, 160_000)])
def test_a8_4_the_same_saved_in_the_morning_the_lesson_of_the_day_is_the_new_way_and_the_second_package_paid_goes_to_it(month, debt):
    # 07.12 10:00 (05:00 UTC): ten counted before, the lesson of 07.12 15:00 begins AFTER the saving -> n = 10, nothing of the day is counted -> the transition is 07.12.  The month from 07.12: 11 of 13 = 550 000 (660 000).
    # Paid: package 1 on 01.11 (500 000) and the second package on the morning of 07.12 (500 000).  Charged 500 000 + 550 000 = 1 050 000 (500 000 + 660 000 = 1 160 000) - 1 000 000 paid -> the debt 50 000 (160 000):
    # the second package is money in the account of the new way (no lesson of it was held: nothing was charged by it)
    at = utc(D(2026, 12, 7), 10)
    pays = [credit("p1", D(2026, 11, 1), 500_000), credit("p2", D(2026, 12, 7), 500_000)]
    inp, lg = book(NOV_10 + DEC_AFTER_7, D(2026, 12, 7), at, month=month, price_from=D(2026, 12, 7), credits=pays)
    assert switch_day(inp) == D(2026, 12, 7)
    assert shape(lg) == [("package", D(2026, 11, 2), D(2026, 11, 23), 500_000), ("period", D(2026, 12, 1), D(2026, 12, 31), 550_000 if month == 650_000 else 660_000)]
    assert (lg.charged, lg.debt, lg.advance) == (500_000 + (550_000 if month == 650_000 else 660_000), debt, 0)


# ====================================================================================================== 5.  nine counted before, the lesson of the day is the 10th


def test_a8_5_nine_counted_before_the_tenth_is_the_lesson_of_the_day_the_transition_waits_for_it_and_is_the_next_day():
    # 07.12 10:00.  Nine counted before (02.11 .. 20.11).  The lesson 07.12 is NOT marked: n = 9, the package is open -> «when it ends» (date.max).  It is marked (it began after the saving: n stays 9, it is the 10th of the list):
    # the transition is 08.12.  December: the package 500 000 (9 + the lesson of 07.12) + the month from 08.12: 9, 11, 14, 16, 18, 21, 23, 25, 28, 30 = 10 of 13 = 650 000 x 10 / 13 = 500 000
    at = utc(D(2026, 12, 7), 10)
    nine = NOV_10[:9]
    inp, lg = book(nine, D(2026, 12, 7), at, price_from=D(2026, 12, 1))
    assert switch_day(inp) == date.max
    inp, lg = book(nine + [lesson(D(2026, 12, 7))], D(2026, 12, 7), at, price_from=D(2026, 12, 1))
    assert switch_day(inp) == D(2026, 12, 8)
    assert shape(lg) == [("package", D(2026, 11, 2), D(2026, 12, 7), 500_000), ("period", D(2026, 12, 1), D(2026, 12, 31), 500_000)] and lg.charged == 1_000_000


# ====================================================================================================== 6.  four counted before: nothing changes against the old rule


@pytest.mark.parametrize("hour", [10, 20])
def test_a8_6_the_package_in_the_middle_is_finished_first_as_before(hour):
    # four counted before (02.11, 04.11, 06.11, 09.11), the saving 07.12 at 10:00 or 20:00; the other held lessons are of the days after the saving (9, 11, 14, 16, 18, 21, 23, 25, 28, 30): n = 4 - the package is open.
    # The 10th held lesson is the 6th of them: 4 + (9, 11, 14, 16, 18, 21) -> 21.12, the transition 22.12 - at 20:00 as at 10:00 and as the old rule says
    held = NOV_10[:4] + [lesson(d) for d in mwf(D(2026, 12, 9), D(2026, 12, 30))]          # 9, 11, 14, 16, 18, 21, 23, 25, 28, 30 (ten lessons after the day of the saving)
    inp, lg = book(held, D(2026, 12, 7), utc(D(2026, 12, 7), hour))
    assert switch_day(inp) == D(2026, 12, 22) == old_rule(10, [c.day for c in held], FIRST_NOV, D(2026, 12, 7))


# ====================================================================================================== 7.  a student who came on 03.12, the lesson of 04.12 is not marked at the saving of 07.12 10:00


def test_a8_7_the_lesson_before_the_saving_that_is_marked_later_moves_the_transition_the_book_is_the_honest_correction_of_a_fact():
    at = utc(D(2026, 12, 7), 10)
    came = D(2026, 12, 3)
    # not marked: n = 0 -> 07.12.  Month from 07.12: 11 of 13 = 550 000
    inp, lg = book([], D(2026, 12, 7), at, stay=came, price_from=D(2026, 12, 1))
    assert switch_day(inp) == D(2026, 12, 7) and shape(lg) == [("period", D(2026, 12, 1), D(2026, 12, 31), 550_000)]
    # 04.12 is marked later: n = 1 -> the package has begun; the lessons 4, 7, 9, 11, 14, 16, 18, 21, 23, 25 are the package, the 10th is 25.12 -> the transition 26.12; the month: 28, 30 = 2 of 13 = 100 000
    held = [lesson(d) for d in mwf(D(2026, 12, 4), D(2026, 12, 25))]
    assert len(held) == 10
    inp, lg = book(held, D(2026, 12, 7), at, stay=came, price_from=D(2026, 12, 26))
    assert switch_day(inp) == D(2026, 12, 26)
    assert shape(lg) == [("package", D(2026, 12, 4), D(2026, 12, 25), 500_000), ("period", D(2026, 12, 1), D(2026, 12, 31), 100_000)] and lg.charged == 600_000


# ====================================================================================================== 10.  the packages ended before the day, no counted lesson of the day: the chain starts on the day


def test_a8_10_the_full_packages_ended_before_the_day_and_no_counted_lesson_of_the_day_the_new_personal_chain_begins_on_the_day():
    # 07.12 10:00, ten counted before, the lesson of 07.12 begins after the saving -> 07.12 (the rule before the fix: 08.12).  The new way is «свой месяц» (the payment date): the first period is 07.12 .. 06.01, a full month 650 000
    at = utc(D(2026, 12, 7), 10)
    personal = bl.Regime(effective_from=D(2026, 12, 7), defer=True, at=at)
    inp, lg = book(NOV_10, D(2026, 12, 7), at, new=personal, price_from=D(2026, 12, 7))
    assert switch_day(inp) == D(2026, 12, 7) and old_rule(10, [c.day for c in NOV_10], FIRST_NOV, D(2026, 12, 7)) == D(2026, 12, 8)
    period = next(s for s in lg.segments if s.kind == "period")
    assert (period.period_start, period.period_end, period.amount) == (D(2026, 12, 7), D(2027, 1, 6), 650_000)


# ====================================================================================================== 11.  the centre cancels the lesson of the day of the saving afterwards


def test_a8_11_the_centre_cancels_the_lesson_of_the_day_after_the_saving_the_deduction_is_from_the_period_of_the_new_way():
    # case 2 (07.12 10:00, 0 counted before): the month from 07.12 = 11 of 13 = 550 000; the recalculation of the cancellations is on; the centre cancels the lesson of 07.12 at 12:00: the deduction is one lesson of the month
    # 650 000 / 13 = 50 000 from the period of the new way: 550 000 - 50 000 = 500 000
    at = utc(D(2026, 12, 7), 10)
    cancel = bl.CentreCancel(D(2026, 12, 7), "l2026-12-07", utc(D(2026, 12, 7), 12))
    inp, lg = book([], D(2026, 12, 7), at, price_from=D(2026, 12, 7), today=D(2026, 12, 31), centre_cancels=(cancel,), recalc_versions=(bl.RecalcVersion(D(2026, 10, 1), True),))
    period = next(s for s in lg.segments if s.kind == "period")
    assert period.amount == 550_000 and lg.charged == 550_000                      # the charge is the same; the cancelled lesson is a deduction from the period of the new way
    assert (lg.recalculated, lg.debt) == (50_000, 500_000) and [(r.lesson_id, r.amount, r.segment_id) for r in lg.recalcs] == [("l2026-12-07", 50_000, period.id)]


# ====================================================================================================== 12.  two packages in a row


def test_a8_12_two_full_packages_before_the_day_the_morning_saving_acts_from_the_day_like_the_case_4():
    # 20 counted before: the first twenty lessons from 01.10: 2, 5, 7, 9, 12, 14, 16, 19, 21, 23, 26, 28, 30 (Oct), 2, 4, 6, 9, 11, 13, 16 (Nov).  07.12 10:00: n = 20, none of the day -> 07.12: 11 of 13 = 550 000
    twenty = [lesson(d) for d in mwf(D(2026, 10, 1), D(2026, 11, 30))[:20]]
    assert twenty[-1].day == D(2026, 11, 16)
    inp, lg = book(twenty, D(2026, 12, 7), utc(D(2026, 12, 7), 10), stay=D(2026, 10, 1), price_from=D(2026, 12, 7))
    assert switch_day(inp) == D(2026, 12, 7)
    assert [s.kind for s in lg.segments] == ["package", "package", "period"] and lg.segments[-1].amount == 550_000
    # the same at 20:00 with the lesson of 07.12 15:00 held: it began the third package (n = 21) -> finished first (the 10th of it: 28.12), the transition 29.12
    inp, lg = book(twenty + DEC_AFTER_7, D(2026, 12, 7), utc(D(2026, 12, 7), 20), stay=D(2026, 10, 1), price_from=D(2026, 12, 8))
    assert switch_day(inp) == D(2026, 12, 29)


# ====================================================================================================== 13.  package 10 -> package 8 (the same function)


def test_a8_13_a_package_to_a_package_the_lesson_of_the_day_by_the_same_rule():
    pack8 = lambda at: bl.Regime(effective_from=D(2026, 12, 3), defer=True, at=at, mode=bl.LESSONS, package_size=8)
    # case 1 (03.12 10:00, nothing counted before): package 8 from 03.12
    inp, _ = book([], D(2026, 12, 3), utc(D(2026, 12, 3), 10), new=pack8(utc(D(2026, 12, 3), 10)))
    assert switch_day(inp) == D(2026, 12, 3)
    # case 3 (07.12 20:00, ten counted before + the lesson of 07.12 15:00 before the saving): the second package of 10 is finished first (28.12), the package of 8 from 29.12
    at = utc(D(2026, 12, 7), 20)
    new = replace(pack8(at), effective_from=D(2026, 12, 7))
    inp, lg = book(NOV_10 + DEC_AFTER_7, D(2026, 12, 7), at, new=new)
    assert switch_day(inp) == D(2026, 12, 29) and [s.kind for s in lg.segments] == ["package", "package"]          # 02.11 .. 23.11 and 07.12 .. 28.12 (both of 10); the package of 8 from 29.12 has no lesson yet (a package is charged at its first lesson)
    # case 4 (07.12 10:00): the package of 8 begins with the lesson of 07.12
    at = utc(D(2026, 12, 7), 10)
    inp, _ = book(NOV_10, D(2026, 12, 7), at, new=replace(pack8(at), effective_from=D(2026, 12, 7)))
    assert switch_day(inp) == D(2026, 12, 7)


# ====================================================================================================== 14.  payroll «по оплаченным» for the lesson of the day of the saving


@pytest.mark.parametrize("month, lesson_price, pay", [(650_000, 54_167, 27_083), (780_000, 65_000, 32_500)])
def test_a8_14_the_lesson_of_the_day_of_the_saving_is_covered_by_the_month_and_paid_by_the_divisor_of_the_centre(month, lesson_price, pay):
    # case 2 with the month paid in full on 07.12: the lesson of 07.12 is covered by the money of the period of the NEW way, its price is the price of the month.  Divisor of the centre 12 (``DEFAULT_DIVISOR``):
    # the price of a lesson 650 000 / 12 = 54 166.67 -> 54 167 (780 000 / 12 = 65 000); the teacher's 50 %: 650 000 x 0.5 / 12 = 27 083.33 -> 27 083 (780 000 x 0.5 / 12 = 32 500)
    at = utc(D(2026, 12, 7), 10)
    held = lesson(D(2026, 12, 7))
    inp, lg = book([held], D(2026, 12, 7), at, today=D(2026, 12, 8), month=month, price_from=D(2026, 12, 7), credits=[credit("p", D(2026, 12, 7), 550_000 if month == 650_000 else 660_000)])
    cover = lg.lesson_cover(D(2026, 12, 7), held.lesson_id)
    assert (cover.paid, cover.source, cover.price.amount) == (True, "money", month)
    assert engine.DEFAULT_DIVISOR == 12 and -(-2 * month // (2 * 12)) == lesson_price
    assert engine.lessons_amount(Decimal(50), [(cover.price.amount, engine.DEFAULT_DIVISOR)]) == pay


# ====================================================================================================== 15.  two lessons on the day of the saving


def test_a8_15_two_lessons_of_the_day_one_before_the_saving_and_one_after_the_package_is_cut_by_the_lesson_that_began_after():
    # 07.12 12:00 (07:00 UTC); nine counted before; the lessons of 07.12: 10:00 (05:00 UTC, the 10th of the package) and 17:00 (12:00 UTC, after the saving).  n = 10, the lesson of the day is counted -> 08.12 (c + 1).
    # The lesson of 17:00 is in the window of the OLD way and began the second package: the package is cut at 08.12 and charges only the lessons held: 1 lesson x 500 000 / 10 = 50 000.  The month from 08.12: 9, 11, ..., 30 = 10 of 13 = 500 000
    at = utc(D(2026, 12, 7), 12)
    held = NOV_10[:9] + [lesson(D(2026, 12, 7), 10, "morning"), lesson(D(2026, 12, 7), 17, "evening")]
    inp, lg = book(held, D(2026, 12, 7), at, price_from=D(2026, 12, 8))
    assert switch_day(inp) == D(2026, 12, 8)
    kinds = [(s.kind, s.amount) for s in lg.segments]
    assert kinds == [("package", 500_000), ("package", 50_000), ("period", 500_000)], shape(lg)
    assert lg.charged == 1_050_000


# ====================================================================================================== 16.  a pause on the day of the saving; a stay that ends on the day of the saving


def test_a8_16_a_pause_on_the_day_of_the_saving_the_book_has_no_exception():
    # ten counted before, a pause 07.12-09.12 (entered 01.12); 07.12 10:00 -> n = 10, no counted lesson of the day -> 07.12.  The days of the pause are nobody's: the month from 07.12 has the study days 10.12 .. 31.12; lessons
    # 11, 14, 16, 18, 21, 23, 25, 28, 30 = 9 of 13 = 650 000 x 9 / 13 = 450 000
    from tests.pay2_ledger_helpers import pause

    inp, lg = book(NOV_10, D(2026, 12, 7), utc(D(2026, 12, 7), 10), price_from=D(2026, 12, 7), pauses=(pause(D(2026, 12, 7), D(2026, 12, 9), D(2026, 12, 1)),))
    assert switch_day(inp) == D(2026, 12, 7) and lg.reconciles
    assert shape(lg)[-1] == ("period", D(2026, 12, 1), D(2026, 12, 31), 450_000)


def test_a8_16_a_stay_that_ends_on_the_day_of_the_saving_the_book_has_no_exception():
    # the student is moved to another group on 07.12 (his stay ends on 07.12), ten counted before; 07.12 10:00 -> 07.12: he is in the new way for ONE day: the lesson of 07.12 (held, after the saving): 1 of 13 = 650 000 / 13 = 50 000
    inp, lg = book(NOV_10 + [lesson(D(2026, 12, 7))], D(2026, 12, 7), utc(D(2026, 12, 7), 10), price_from=D(2026, 12, 7), stay=FIRST_NOV)
    inp = replace(inp, stays=(bl.Stay(FIRST_NOV, D(2026, 12, 7)),))
    lg = bl.run_ledger(inp)
    assert switch_day(inp) == D(2026, 12, 7) and lg.reconciles
    assert shape(lg)[-1] == ("period", D(2026, 12, 1), D(2026, 12, 31), 50_000)


# ====================================================================================================== 17.  a forgiveness / a transfer that comes in to the package that began on the day of the saving


@pytest.mark.parametrize("kind, amount, debt, advance", [
    # 07.12 10:00, ten counted before, the lesson of 07.12 held.  Charged: package 1 500 000 (paid on 01.11) + the month from 07.12 (11 of 13) 550 000 = 1 050 000; the first 500 000 is paid.
    # (before the fix the lesson of 07.12 began a package 2 and the forgiveness / the transfer fell on it; now there is no such package: they go to the period of the new way)
    (bl.WRITEOFF, 300_000, 250_000, 0),             # 550 000 - 300 000
    (bl.WRITEOFF, 600_000, 0, 0),                    # more than the charge: the forgiveness covers 550 000, the rest is not money - it is not an advance (an advance is money only)
    (bl.TRANSFER_IN, 300_000, 250_000, 0),
    (bl.TRANSFER_IN, 700_000, 0, 150_000),           # money: 700 000 - 550 000 = an advance 150 000
])
def test_a8_17_a_forgiveness_or_a_transfer_in_goes_to_the_period_of_the_new_way(kind, amount, debt, advance):
    at = utc(D(2026, 12, 7), 10)
    credits = [credit("p1", D(2026, 11, 1), 500_000), credit("x", D(2026, 12, 8), amount, kind)]
    inp, lg = book(NOV_10 + [lesson(D(2026, 12, 7))], D(2026, 12, 7), at, today=D(2026, 12, 10), price_from=D(2026, 12, 7), credits=credits)
    assert switch_day(inp) == D(2026, 12, 7) and lg.reconciles
    assert [s.kind for s in lg.segments][:2] == ["package", "period"] and lg.segments[1].amount == 550_000 and lg.charged == 1_050_000      # a later period of January is only the place of the rest (not begun, not charged)
    assert (lg.debt, lg.advance) == (debt, advance)


# ====================================================================================================== 18.  an old entry without a moment: the rule of before, except the one case the fix names


def test_a8_18_an_entry_without_a_moment_is_counted_by_the_old_rule_except_for_full_packages_with_no_lesson_of_the_day():
    rng = random.Random(1203)
    changed = same = 0
    for _ in range(400):
        size = rng.choice([4, 8, 10])
        c = D(2026, 12, 1) + timedelta(days=rng.randint(0, 20))
        begin = D(2026, 10, 1)
        days = sorted(rng.sample(mwf(D(2026, 10, 1), D(2027, 1, 31)), rng.randint(0, 30)))
        priced = [(d, utc(d, 15)) for d in days]
        new = bl._lessons_switch(size, priced, begin, c, None)
        old = old_rule(size, days, begin, c)
        n_before = sum(1 for d in days if d < c)
        full_without_day = n_before > 0 and n_before % size == 0 and not any(d == c for d in days)
        if full_without_day:
            assert (old, new) == (c + timedelta(days=1), c)
            changed += 1
        else:
            assert new == old, (size, c, days)
            same += 1
    assert changed > 5 and same > 100                  # both branches are really visited


def test_a8_the_moment_decides_only_the_day_of_the_saving():
    # a lesson of the day c that begins exactly AT the moment is not before it; one minute earlier is
    c = D(2026, 12, 7)
    held = [(D(2026, 11, d), utc(D(2026, 11, d), 15)) for d in (2, 4, 6, 9, 11, 13, 16, 18, 20, 23)] + [(c, utc(c, 15))]
    assert bl._lessons_switch(10, held, FIRST_NOV, c, utc(c, 15)) == c                      # the saving at 15:00 sharp: the lesson of 15:00 is not before it: n = 10, none of the day -> c
    assert bl._lessons_switch(10, held, FIRST_NOV, c, utc(c, 15) + timedelta(minutes=1)) == date.max      # a minute later: it is counted (n = 11, the package 2 is open)
    # a lesson whose start is unknown counts as before
    unknown = [(d, None if d == c else s) for d, s in held]
    assert bl._lessons_switch(10, unknown, FIRST_NOV, c, utc(c, 10)) == date.max

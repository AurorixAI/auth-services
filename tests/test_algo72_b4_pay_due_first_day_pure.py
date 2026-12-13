"""ALGO-72 Б4: the term of payment of a part of the common month counts from the first LESSON only for a student who came INSIDE the period; a period shortened from the END (a leaving, a transfer) counts from its start like a full one.

World: the common month (the 1st) 600 000, the group meets Mon / Wed / Fri; November 2026 (the weekdays are asked of ``date``, not counted in the head: 01.11 is a Sunday, 02.11 a Monday); the term is 5 days.
  * the whole month, nobody paid: the term counts from 01.11 (the first billable day): 01, 02, 03, 04, 05 -> 05.11 included; on 20.11 overdue = the days 06 .. 20 = 15;
  * left on 12.11 (the period is shortened from the end; his first LESSON is Mon 02.11): before Б4 the term counted from 02.11 -> 06.11, overdue 14; now as the whole month: 05.11, overdue 15;
  * came on Wed 04.11 (a lesson that day): inside the period -> from the first lesson 04.11: 04 .. 08 -> 08.11, overdue 09 .. 20 = 12;
  * came on Sat 07.11 (the first lesson Mon 09.11): 09, 10, 11, 12, 13 -> 13.11, overdue 14 .. 20 = 7;
  * a pause 01 - 04.11 at the start (the first billable day 05.11 is later than the start of the period; the first lesson after it is Fri 06.11): 06, 07, 08, 09, 10 -> 10.11, overdue 11 .. 20 = 10;
  * a transfer in the middle of the month: the part before it (left 12.11) is the leaving's (05.11, 15), the part after it (came Fri 13.11, a lesson that day): 13 .. 17 -> 17.11, overdue 18 .. 20 = 3.
The sums do not change; the border of the day is the business day of Tashkent (UTC+5): 05.11 23:59:59 is still «к оплате до 05.11», 06.11 00:00:00 is the debt.
"""
from dataclasses import replace
from datetime import date, datetime, timezone

import pytest

from src.auth import billing_ledger as bl
from src.auth import business_clock as bc
from src.auth import pay_due as pd
from src.auth import payment_status as ps
from tests.pay2_ledger_helpers import D, flat, make, weekly

MON, WED, FRI = 0, 2, 4
LESSON_DAYS = weekly({MON, WED, FRI})


def world(today, stays, pauses=()):
    reg = bl.Regime(anchor=ps.FIXED_DAY, billing_day=1)
    inp = make(today=today, stays=stays, price_at=flat(600_000), regimes=[reg], lesson_days=LESSON_DAYS, start=D(2026, 10, 1))
    return replace(inp, pauses=tuple(bl.Pause(a, b) for a, b in pauses))


def due(inp, closed=False):
    ledger = bl.run_ledger(inp)
    return ledger, pd.classify(ledger, inp.today, 5, 2, True, closed)


def test_the_calendar_of_the_world():
    assert [D(2026, 11, d).weekday() for d in (1, 2, 4, 6, 7, 9, 13)] == [6, MON, WED, FRI, 5, MON, FRI]


def test_the_whole_month_counts_from_its_first_day():
    ledger, r = due(world(D(2026, 11, 20), [bl.Stay(D(2026, 11, 1))]))
    assert (r.name, r.overdue_days) == (pd.DEBT, 15)
    _, r5 = due(world(D(2026, 11, 5), [bl.Stay(D(2026, 11, 1))]))
    assert (r5.name, r5.due_until) == (pd.DUE, D(2026, 11, 5))


def test_a_period_shortened_from_the_end_counts_like_a_full_one():
    left = [bl.Stay(D(2026, 11, 1), D(2026, 11, 12))]
    ledger, r = due(world(D(2026, 11, 20), left))
    november = [s for s in ledger.segments if s.kind == "period" and s.period_start == D(2026, 11, 1)][0]
    assert november.first_lesson == D(2026, 11, 2) and november.days[0] == D(2026, 11, 1)            # his first lesson is 02.11 - not the start of the term any more
    assert (r.name, r.overdue_days) == (pd.DEBT, 15)                                               # before Б4: 14
    same_sum = bl.run_ledger(world(D(2026, 11, 20), left)).debt
    assert same_sum == ledger.debt                                                               # the money does not depend on the term


@pytest.mark.parametrize("came,overdue,until_on_the_last_day", [(D(2026, 11, 4), 12, D(2026, 11, 8)), (D(2026, 11, 7), 7, D(2026, 11, 13))])
def test_a_student_who_came_inside_the_period_counts_from_the_first_lesson(came, overdue, until_on_the_last_day):
    _, r = due(world(D(2026, 11, 20), [bl.Stay(came)]))
    assert (r.name, r.overdue_days) == (pd.DEBT, overdue)
    _, last = due(world(until_on_the_last_day, [bl.Stay(came)]))
    assert (last.name, last.due_until) == (pd.DUE, until_on_the_last_day)


def test_a_pause_at_the_start_of_the_month_counts_from_the_first_lesson_after_it():
    inp = world(D(2026, 11, 20), [bl.Stay(D(2026, 11, 1))], pauses=[(D(2026, 11, 1), D(2026, 11, 4))])
    _, r = due(inp)
    assert (r.name, r.overdue_days) == (pd.DEBT, 10)                                              # the term 06 .. 10.11
    _, on_last = due(replace(inp, today=D(2026, 11, 10)))
    assert (on_last.name, on_last.due_until) == (pd.DUE, D(2026, 11, 10))


def test_a_transfer_in_the_middle_of_the_month_both_parts():
    left = [bl.Stay(D(2026, 11, 1), D(2026, 11, 12))]
    came = [bl.Stay(D(2026, 11, 13))]
    assert due(world(D(2026, 11, 20), left))[1].overdue_days == 15            # the old group: as a full month
    _, r = due(world(D(2026, 11, 20), came))
    assert (r.name, r.overdue_days) == (pd.DEBT, 3)                           # the new group: 13 .. 17 -> 17.11, overdue 18 .. 20


def test_the_border_of_the_day_is_the_business_day_of_tashkent():
    inp = world(D(2026, 11, 5), [bl.Stay(D(2026, 11, 1))])
    before_midnight = datetime(2026, 11, 5, 18, 59, 59, tzinfo=timezone.utc)          # 23:59:59 in Tashkent (UTC+5)
    after_midnight = datetime(2026, 11, 5, 19, 0, 0, tzinfo=timezone.utc)             # 00:00:00 on 06.11
    day_a, day_b = bc.utc_to_business_date(before_midnight), bc.utc_to_business_date(after_midnight)
    assert (day_a, day_b) == (D(2026, 11, 5), D(2026, 11, 6))
    assert due(replace(inp, today=day_a))[1].name == pd.DUE and due(replace(inp, today=day_b))[1].name == pd.DEBT

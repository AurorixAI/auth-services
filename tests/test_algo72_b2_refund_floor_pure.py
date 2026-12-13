"""ALGO-72 Б2 + В1 (pure ledger): a pause on the FIRST day of a stay does not make the payment of the period refundable - «пол возврата» (the numbers by hand in the comments).

The world: the common month (fixed billing day 1) 800 000, the group meets Mon / Wed (LESSONS 137: two days a week); November 2026 has 9 lessons (Mon 2 9 16 23 30, Wed 4 11 18 25); Thu 12.11 has none.
The student comes Thu 12.11 and pays 444 000 that day: from 12.11 the lessons 16, 18, 23, 25, 30 are 5 of 9 = 800 000 x 5 / 9 = 444 444 -> 444 000 (whole thousands).
A pause 12.11 - 12.11 loses no lesson (the sum is the same 444 000) but moves the first billable day to 13.11: the period «has not begun» on 12.11 (``begun = days[0] <= today``): charged 0, the whole payment an
advance.  Before Б2 ``refundable`` = that advance (444 000): the refund went through on 12.11 and on 13.11 the period began with the debt of 444 000.  The floor: a period whose NOMINAL first day (12.11) has come, and
whose days up to the first billable one are ALL days of a pause of this stay, counts as begun for the sum to give back: refundable = max(0, covering - (charged + the sum of such periods)).
"""
from dataclasses import replace

from src.auth import billing_ledger as bl
from src.auth import payment_status as ps
from tests import pay_tails_b7_tools as tools
from tests.pay2_ledger_helpers import D, flat, make, pause, weekly

PAY, WO = bl.PAYMENT, bl.WRITEOFF
credit = tools.mk_credit
MON_WED = weekly((0, 2))
COMMON = tools.FIXED1
PERSONAL = bl.Regime()          # the payment-date chain: every period has the nominal length of its month in study days


def common(today, credits=(), pauses=(), stays=None, outflows=(), floor=None):
    inp = make(today=today, stays=stays or [bl.Stay(D(2026, 11, 12))], price_at=flat(800_000), regimes=[COMMON], start=D(2026, 9, 1), lesson_days=MON_WED, credits=credits, outflows=outflows, floor=floor)
    return replace(inp, pauses=tuple(pauses))


def personal(today, credits=(), pauses=(), outflows=()):
    inp = make(today=today, stays=[bl.Stay(D(2026, 11, 12))], price_at=flat(800_000), regimes=[PERSONAL], start=D(2026, 9, 1), lesson_days=MON_WED, credits=credits, outflows=outflows)
    return replace(inp, pauses=tuple(pauses))


def pay(on, amount, cid="p"):
    return credit(cid, PAY, on, on, 10, amount)


def figures(inp):
    ledger = bl.run_ledger(inp)
    assert ledger.reconciles, ledger.flags
    return dict(charged=ledger.charged, debt=ledger.debt, advance=ledger.advance, refundable=ledger.refundable)


P12 = pause(D(2026, 11, 12), D(2026, 11, 12), D(2026, 11, 12))
PAID_12 = pay(D(2026, 11, 12), 444_000)


# ---------------------------------------------------------------------------------------------------------------------------- П15-1 .. П15-3: the common month
def test_p15_1_the_pause_of_the_first_day_the_payment_is_not_returnable_and_on_13_11_there_is_no_debt():
    # 12.11: the pause moves the first billable day to 13.11, the period has not begun: charged 0, advance 444 000.  Before Б2 refundable 444 000 (the refund of 444 000 went through);
    # after: the days 12.11 .. 12.11 (before the first billable day 13.11) are ALL pause days, the nominal first day 12.11 <= today: the floor is the sum of the period 444 000: refundable max(0, 444 000 - (0 + 444 000)) = 0.
    inp = common(D(2026, 11, 12), [PAID_12], [P12])
    assert figures(inp) == dict(charged=0, debt=0, advance=444_000, refundable=0)
    assert bl.refund_limit(inp, D(2026, 11, 12)).amount == 0
    # 13.11 (the pause is over by itself): the period began, charged 444 000 = the payment: debt 0 (the refund that used to go through left a debt of 444 000 here)
    assert figures(common(D(2026, 11, 13), [PAID_12], [P12])) == dict(charged=444_000, debt=0, advance=0, refundable=0)


def test_p15_2_without_the_pause_the_refund_is_refused_as_before():
    # the period began on 12.11: charged 444 000, advance 0, refundable 0 - the same before and after Б2
    inp = common(D(2026, 11, 12), [PAID_12])
    assert figures(inp) == dict(charged=444_000, debt=0, advance=0, refundable=0)
    assert bl.refund_limit(inp, D(2026, 11, 12)).amount == 0


def test_p15_3_a_pause_that_takes_lessons_away_the_money_of_those_lessons_stays_returnable():
    # pause 12.11 - 20.11 (the lessons 16, 18 are inside): the billable days 21.11 - 30.11, the lessons 23, 25, 30 = 3 of 9: 800 000 x 3 / 9 = 266 667 -> 267 000.  The period has not begun until 21.11.
    # advance 444 000 - 0 = 444 000; the floor = the CURRENT sum of the period 267 000: refundable 444 000 - 267 000 = 177 000 (before Б2: 444 000): 177 000 goes, 178 000 does not.
    pause_long = pause(D(2026, 11, 12), D(2026, 11, 20), D(2026, 11, 12))
    for today in (D(2026, 11, 12), D(2026, 11, 18)):
        inp = common(today, [PAID_12], [pause_long])
        assert figures(inp) == dict(charged=0, debt=0, advance=444_000, refundable=177_000)
        assert bl.refund_limit(inp, today).amount == 177_000
        assert bl.outflows_over_limit(replace(inp, outflows=(bl.Outflow("r", bl.REFUND, today, tools.at(today, 20), 177_000),))) == ()
        assert [o.over for o in bl.outflows_over_limit(replace(inp, outflows=(bl.Outflow("r", bl.REFUND, today, tools.at(today, 20), 178_000),)))] == [1_000]
    # 21.11 the period began: charged 267 000, advance 444 000 - 267 000 = 177 000, the floor is not needed any more: refundable 177 000
    assert figures(common(D(2026, 11, 21), [PAID_12], [pause_long])) == dict(charged=267_000, debt=0, advance=177_000, refundable=177_000)


def test_p15_4_the_personal_period_the_pause_of_the_first_day_800_000_is_not_returnable():
    # the personal period 800 000: 12.11 .. 11.12 without the pause; the pause 12.11 moves the chain to 13.11 .. 12.12 (30 study days): not begun on 12.11: advance 800 000.
    # before Б2 refundable 800 000, after 0 (the nominal first day = the first day of the stay 12.11, the pause covers it); 13.11: charged 800 000 = the payment, debt 0.
    inp = personal(D(2026, 11, 12), [pay(D(2026, 11, 12), 800_000)], [P12])
    assert figures(inp) == dict(charged=0, debt=0, advance=800_000, refundable=0)
    assert bl.refund_limit(inp, D(2026, 11, 12)).amount == 0
    assert figures(personal(D(2026, 11, 13), [pay(D(2026, 11, 12), 800_000)], [P12])) == dict(charged=800_000, debt=0, advance=0, refundable=0)
    # no pause: the period began on 12.11 (refundable 0 as before)
    assert figures(personal(D(2026, 11, 12), [pay(D(2026, 11, 12), 800_000)])) == dict(charged=800_000, debt=0, advance=0, refundable=0)


def test_p15_4b_the_personal_period_k1_the_pause_of_the_first_day_of_the_SECOND_period():
    # two months paid (1 600 000) on 12.11; the periods 12.11 .. 11.12 and 12.12 .. 10.01.  A pause on 12.12 (the first day of the second period): the second begins 13.12.
    # today 12.12: the first period began (charged 800 000), the second has not: advance 800 000; its nominal first day 12.12 <= today, the pause covers it: the floor 800 000: refundable 0 (before Б2: 800 000).
    pause_2 = pause(D(2026, 12, 12), D(2026, 12, 12), D(2026, 12, 12))
    inp = personal(D(2026, 12, 12), [pay(D(2026, 11, 12), 1_600_000)], [pause_2])
    assert figures(inp) == dict(charged=800_000, debt=0, advance=800_000, refundable=0)


# П15-6 (the pause taken off with a refund that exists) is a route of the product: ``test_algo72_b2_pause_first_day_refund_pg``
# ---------------------------------------------------------------------------------------------------------------------------- П15-5, П15-7, П15-8 and the other reasons of a shift
def test_p15_5_packages_are_not_touched():
    # a package of 8 lessons for 800 000 paid before the first lesson: an advance and returnable by design - with the pause or without it (no lesson held: no period, the floor has nothing to count)
    for pauses in ((), (P12,)):
        inp = replace(make(today=D(2026, 11, 12), stays=[bl.Stay(D(2026, 11, 12))], price_at=flat(800_000), regimes=[bl.Regime(mode=bl.LESSONS, package_size=8)], start=D(2026, 9, 1), lesson_days=MON_WED,
                           credits=[PAID_12]), pauses=tuple(pauses))
        assert figures(inp) == dict(charged=0, debt=0, advance=444_000, refundable=444_000)


def test_p15_7_a_payment_after_the_pause_on_13_11_the_period_has_begun():
    # paid 13.11, the pause 12.11: the period began on 13.11 (the first billable day): charged 444 000, refundable 0 - the same before and after
    inp = common(D(2026, 11, 13), [pay(D(2026, 11, 13), 444_000)], [P12])
    assert figures(inp) == dict(charged=444_000, debt=0, advance=0, refundable=0)


def test_p15_8_not_paid_the_pause_of_the_first_day_no_debt_that_day_and_the_debt_from_the_next():
    assert figures(common(D(2026, 11, 12), [], [P12])) == dict(charged=0, debt=0, advance=0, refundable=0)
    assert figures(common(D(2026, 11, 13), [], [P12])) == dict(charged=444_000, debt=444_000, advance=0, refundable=0)


def test_a_shift_for_another_reason_than_the_pause_has_no_floor():
    # «Оплата с» 14.11 (the floor of billing), no pause: the days 14.11 .. 30.11 hold the lessons 16, 18, 23, 25, 30 = 5 of 9 = 444 000; the period has not begun: advance = refundable = 444 000 (a payment made in advance of the billing start)
    inp = common(D(2026, 11, 12), [PAID_12], floor=D(2026, 11, 14))
    assert figures(inp) == dict(charged=0, debt=0, advance=444_000, refundable=444_000)
    # a pause that covers only a part of the shift (the days 12.11 .. 13.11 are the stay's, the pause 13.11 alone): the first day 12.11 is billable: the period began
    assert figures(common(D(2026, 11, 12), [PAID_12], [pause(D(2026, 11, 13), D(2026, 11, 13), D(2026, 11, 12))]))["charged"] == 444_000


# ---------------------------------------------------------------------------------------------------------------------------- the intersections (LESSONS 156)
def test_the_pause_of_the_first_day_x_a_transfer_the_money_that_travels_is_the_whole_payment_as_before():
    # the transfer out on 12.11 closes the stay on 12.11 (``sliced_input``): the stay of one day, wholly a pause day: no period at all: refundable_at = advance = 444 000 - the money that travels (unchanged by Б2);
    # the old account after it: charged 0, debt 0, advance 0.
    inp = common(D(2026, 11, 13), [PAID_12], [P12], stays=[bl.Stay(D(2026, 11, 12), D(2026, 11, 12))], outflows=(bl.Outflow("t", bl.TRANSFER_OUT, D(2026, 11, 12), tools.at(D(2026, 11, 12), 40), 444_000),))
    assert bl.refundable_at(replace(inp, outflows=()), D(2026, 11, 12)) == 444_000
    assert figures(inp) == dict(charged=0, debt=0, advance=0, refundable=0)
    assert bl.outflows_over_limit(inp) == ()


def test_the_pause_of_the_first_day_x_a_leaving_the_refund_of_the_leaving_is_the_advance_as_before():
    # the student leaves on 12.11 (the stay is closed on 12.11): no period was ever charged: the whole 444 000 goes back with the leaving, and there is no debt for the student who is gone.  Unchanged by Б2.
    left = [bl.Stay(D(2026, 11, 12), D(2026, 11, 12))]
    inp = common(D(2026, 11, 12), [PAID_12], [P12], stays=left)
    assert bl.refundable_at(inp, D(2026, 11, 12)) == 444_000
    after = replace(inp, outflows=(bl.Outflow("r", bl.REFUND, D(2026, 11, 12), tools.at(D(2026, 11, 12), 40), 444_000),))
    assert figures(after) == dict(charged=0, debt=0, advance=0, refundable=0) and bl.outflows_over_limit(after) == ()
    # a day later still the same: nothing to charge
    assert figures(replace(after, today=D(2026, 11, 20))) == dict(charged=0, debt=0, advance=0, refundable=0)


def test_the_pause_of_the_first_day_x_a_forgiveness_a_forgiveness_has_no_debt_to_take_before_the_period_begins():
    # nothing paid, the pause 12.11, the forgiveness of 100 000 dated 12.11: no begun period, no debt: the forgiveness is not USED (0), advance 0, refundable 0 (the floor never goes below 0)
    inp = common(D(2026, 11, 12), [credit("w", WO, D(2026, 11, 12), D(2026, 11, 12), 10, 100_000)], [P12])
    ledger = bl.run_ledger(inp)
    assert (ledger.written_off, ledger.advance, ledger.refundable, ledger.debt) == (0, 0, 0, 0)
    # 13.11 the period began (444 000), a forgiveness of 100 000 dated 13.11 is used: debt 344 000
    ledger = bl.run_ledger(common(D(2026, 11, 13), [credit("w", WO, D(2026, 11, 13), D(2026, 11, 13), 10, 100_000)], [P12]))
    assert (ledger.written_off, ledger.debt, ledger.refundable) == (100_000, 344_000, 0)


def test_the_segment_carries_the_nominal_first_day():
    # the common month: the first day of the student's participation in the cell (12.11) while the billable days begin on 13.11; the personal period: k = 0 the first day of the stay, k > 0 the start of the period
    (seg,) = [s for s in bl.run_ledger(common(D(2026, 11, 12), [PAID_12], [P12])).segments if s.kind == "period"]
    assert (seg.nominal_first, seg.days[0]) == (D(2026, 11, 12), D(2026, 11, 13))
    segs = [s for s in bl.run_ledger(personal(D(2026, 12, 12), [pay(D(2026, 11, 12), 1_600_000)], [pause(D(2026, 12, 12), D(2026, 12, 12), D(2026, 12, 12))])).segments if s.kind == "period"]
    assert [(s.nominal_first, s.days[0]) for s in segs[:2]] == [(D(2026, 11, 12), D(2026, 11, 12)), (D(2026, 12, 12), D(2026, 12, 13))]
    first = [s for s in bl.run_ledger(personal(D(2026, 11, 12), [pay(D(2026, 11, 12), 800_000)], [P12])).segments if s.kind == "period"][0]
    assert (first.nominal_first, first.days[0]) == (D(2026, 11, 12), D(2026, 11, 13))

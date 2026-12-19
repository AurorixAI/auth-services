"""ALGO-91 (MONEY_OUTFLOW_THEORY, Редакция 2): which payment a refund / a transfer takes its money from - ``billing_ledger.apply_outflows``.

THE RULE.  A REFUND (the sum is stored): (1) the records that stand not later than the refund by (date, moment), newest first; (2) the records of the SAME date entered LATER than it, OLDEST first (a new record is always last in the queue);
(3) the records of a later date, newest first, the flag ``outflow_exceeds_money``.  A TRANSFER OUT (the sum is DERIVED by the day, ``sliced_input``): (1) the transfers IN of the same date that came LATER than it, the nearest first (money that came home the same
day never left); (2) as before: by the date, newest first; (3) later dates, the flag.  The flag stays where it was (the set of the money available is the same).  Prices of the worlds: 356 000 a period (the stay since 19.12); «the forgiven»
= ``written_off`` (the part of the forgiveness that covered a charge).  Every world: the numbers by hand, then the old rule («было») for the record.

Not here (ALGO-93): the sum of a transfer by the slice of the day (a payment of the same day after the transfer goes with it), the late refund against ``_alive_forgiveness``, a cancel after the leaving day, the transfer back the NEXT day."""
from datetime import datetime

import pytest

from src.auth import billing_ledger as bl
from tests.outflow_order_tools import DAY, D1, Net, old_apply_outflows, round_trip_world
from tests.pay2_ledger_helpers import D, at, credit, flat, make, outflow

NEXT = D(2026, 12, 20)
BASE = dict(today=DAY, stays=[bl.Stay(DAY, None)], price_at=flat(356_000))
P0 = lambda: credit("p0", DAY, 356_000, minutes=600)                               # 10:00 the whole period is paid
REFUND = lambda a=89_000: outflow("r", DAY, a, bl.REFUND, minutes=660)              # 11:00 a lesson cancelled by the centre -> 89 000 returned
FORGIVE = lambda a=89_000, m=700: credit("w", DAY, a, bl.WRITEOFF, minutes=m)       # the lesson was put back, the debt 89 000 confirmed, then forgiven


def run(credits, outflows, **kw):
    return bl.run_ledger(make(**{**BASE, **kw}, credits=credits, outflows=outflows))


def both(credits, outflows, **kw):
    """(the ledger by the new rule, the ledger by the old one)."""
    new = run(credits, outflows, **kw)
    real = bl.apply_outflows
    bl.apply_outflows = old_apply_outflows
    try:
        return new, run(credits, outflows, **kw)
    finally:
        bl.apply_outflows = real


def facts(l):
    return (l.debt, l.advance, l.written_off)


# ---- the worlds of the lead (probe d1): the refund 89 000 of 11:00, the forgiveness 89 000 of 11:40 -------------------------------------------------------------------------------------------------

def test_w1_the_forgiven_debt_alone_nothing_changes():
    # 356 000 paid; refund 89 000 -> the money 267 000 + the forgiveness 89 000 = 356 000: debt 0, advance 0, forgiven 89 000; the refund came out of p0 (the only record)
    new, old = both([P0(), FORGIVE()], [REFUND()])
    assert facts(new) == (0, 0, 89_000) and new.refunded_from["p0"] == 89_000
    assert facts(old) == facts(new)


def test_w2_one_thousand_paid_after_the_refund_is_an_advance_the_forgiveness_stays():
    # 13:00 +1 000: the period is closed (267 000 + 89 000 = 356 000) -> the 1 000 is the advance; the refund 89 000 stands before it (11:00 < 13:00) and takes only from p0: p0 267 000, n 1 000.
    # was: the newest-by-date record n gave 1 000 to the refund, p0 gave 88 000 -> p0 268 000, the forgiveness got room 88 000, advance 0 (the student paid 1 000 and was forgiven 1 000 less)
    n = credit("n", DAY, 1_000, minutes=760)
    new, old = both([P0(), FORGIVE(), n], [REFUND()])
    assert facts(new) == (0, 1_000, 89_000)
    assert (new.refunded_from, new.net_money["p0"], new.net_money["n"]) == ({"p0": 89_000, "n": 0, "w": 0}, 267_000, 1_000)
    assert facts(old) == (0, 0, 88_000) and old.refunded_from["n"] == 1_000


def test_w3_one_hundred_thousand_paid_after_the_refund_is_an_advance_the_forgiveness_stays():
    # +100 000 at 13:00: advance 100 000, forgiven 89 000.  was: the refund took 89 000 of n (n 11 000), p0 356 000 closed the period alone -> advance 11 000, the forgiveness gone (0)
    n = credit("n", DAY, 100_000, minutes=760)
    new, old = both([P0(), FORGIVE(), n], [REFUND()])
    assert facts(new) == (0, 100_000, 89_000) and new.net_money["n"] == 100_000
    assert facts(old) == (0, 11_000, 0)


def test_w4_the_payment_of_the_next_day_was_always_right():
    # a payment of 20.12: dated after the refund; the refund never touched it (a later date) - the same before and after the change
    n = credit("n", NEXT, 1_000, minutes=760)
    new, old = both([P0(), FORGIVE(), n], [REFUND()], today=NEXT)
    assert facts(new) == (0, 1_000, 89_000) and facts(old) == facts(new)
    assert new.refunded_from == old.refunded_from == {"p0": 89_000, "n": 0, "w": 0}


def test_w5_a_payment_entered_BEFORE_the_refund_the_same_day_gives_its_money_first():
    # 10:20 +1 000 (before the refund of 11:00): it stands -> newest first: n 1 000, then p0 88 000: p0 268 000, the forgiveness 88 000, advance 0 (the 1 000 went back to the student) - as before
    n = credit("n", DAY, 1_000, minutes=620)
    new, old = both([P0(), n, FORGIVE()], [REFUND()])
    assert facts(new) == (0, 0, 88_000) and new.refunded_from == {"p0": 88_000, "n": 1_000, "w": 0}
    assert facts(old) == facts(new) and old.refunded_from == new.refunded_from


def test_w6_the_refund_bigger_than_what_there_was_takes_the_later_record_oldest_first_and_no_flag():
    # p0 356 000 (10:00); 15:00 n 600 000; the refund 400 000 at 11:00 (the service allows it: the judge of the day counts the payment of the day).  Stands: p0 -> 356 000; the rest 44 000 from n (same date, later); n 556 000.
    # Money 556 000, the period 356 000: advance 200 000 either way; no flag (the set of the money is the same).  was: n gave all 400 000 (the newest) -> p0 356 000, n 200 000
    n = credit("n", DAY, 600_000, minutes=900)
    new, old = both([P0(), n], [outflow("r", DAY, 400_000, bl.REFUND, minutes=660)])
    assert new.refunded_from == {"p0": 356_000, "n": 44_000} and new.net_money == {"p0": 0, "n": 556_000}
    assert old.refunded_from == {"p0": 0, "n": 400_000}
    assert facts(new) == facts(old) == (0, 200_000, 0) and not new.flags and not old.flags


def test_w6b_two_later_records_are_taken_oldest_first():
    # p0 100 000 (10:00); the refund 150 000 (11:00); n1 70 000 (12:00), n2 90 000 (13:00): stands p0 100 000; then oldest first: n1 50 000; n2 untouched (was: n2 90 000 + n1 ... newest first)
    n1, n2 = credit("n1", DAY, 70_000, minutes=720), credit("n2", DAY, 90_000, minutes=780)
    new, old = both([credit("p0", DAY, 100_000, minutes=600), n1, n2], [outflow("r", DAY, 150_000, bl.REFUND, minutes=660)])
    assert new.refunded_from == {"p0": 100_000, "n1": 50_000, "n2": 0}
    assert old.refunded_from == {"p0": 0, "n1": 60_000, "n2": 90_000}      # n2 90 000 then n1 60 000, p0 untouched
    assert new.paid - new.refunded == old.paid - old.refunded


def test_w7_no_forgiveness_the_debt_is_the_same_only_who_gave_changes():
    # p0 356 000, refund 89 000 (11:00), n 50 000 (12:40), no forgiveness: money 317 000 either way, debt 39 000.  was: n 50 000 + p0 39 000; now p0 89 000
    n = credit("n", DAY, 50_000, minutes=760)
    new, old = both([P0(), n], [REFUND()])
    assert facts(new) == facts(old) == (39_000, 0, 0)
    assert new.refunded_from == {"p0": 89_000, "n": 0} and old.refunded_from == {"p0": 39_000, "n": 50_000}


def test_a_record_dated_a_later_day_is_taken_last_and_the_flag_stays():
    # p0 50 000 (19.12 10:00); a refund 80 000 of 19.12 (the service never allows it: only 50 000 stood); n 100 000 dated 20.12.  Stands p0 50 000; no same-date later; the rest 30 000 from the later date -> the flag, as before
    n = credit("n", NEXT, 100_000, minutes=1)
    new, old = both([credit("p0", DAY, 50_000, minutes=600), n], [outflow("r", DAY, 80_000, bl.REFUND, minutes=660)], today=NEXT)
    assert new.refunded_from == old.refunded_from == {"p0": 50_000, "n": 30_000}
    assert bl.F_OUTFLOW_EXCEEDS in new.flags and bl.F_OUTFLOW_EXCEEDS in old.flags


def test_a_record_without_a_moment_always_existed_it_stands():
    # p0 (no stamp, datetime.min) 100 000 dated 19.12; the refund 40 000 at 11:00; n 30 000 at 12:00 -> p0 stands (min <= 11:00): the refund from p0 40 000 (n untouched)
    p0 = bl.Credit("p0", bl.PAYMENT, DAY, datetime.min, 100_000)
    n = credit("n", DAY, 30_000, minutes=720)
    new, old = both([p0, n], [outflow("r", DAY, 40_000, bl.REFUND, minutes=660)])
    assert new.refunded_from == {"p0": 40_000, "n": 0} and old.refunded_from == {"p0": 10_000, "n": 30_000}


def test_the_same_moment_stands():
    # the payment and the refund at the same minute: «not later than» -> it stands (<=): the refund from p 20 000, not from the older q
    new, _ = both([credit("q", DAY, 50_000, minutes=100), credit("p", DAY, 50_000, minutes=660)], [outflow("r", DAY, 20_000, bl.REFUND, minutes=660)])
    assert new.refunded_from == {"q": 0, "p": 20_000}


def test_the_corrected_payment_stands_by_the_moment_of_the_FIRST_record_of_the_chain():
    # «they paid then»: p0 was entered at 10:00 and corrected at 14:00 (the ledger gets the moment of the chain, 10:00) - the refund of 11:00 takes it first-class; the payment of 12:00 stays whole
    first_record = at(DAY, 600)
    p0 = bl.Credit("p0", bl.PAYMENT, DAY, bl.chain_moment([first_record, at(DAY, 840)]), 200_000)
    n = credit("n", DAY, 100_000, minutes=720)
    new, old = both([p0, n], [outflow("r", DAY, 50_000, bl.REFUND, minutes=660)])
    assert new.refunded_from == {"p0": 50_000, "n": 0} and old.refunded_from == {"p0": 0, "n": 50_000}


def test_two_refunds_of_a_day_with_a_payment_between_them():
    # p0 100 000 (10:00); r1 30 000 (11:00); n 50 000 (12:00); r2 60 000 (13:00).  r1 stands p0 -> p0 70 000.  r2 stands: n 50 000 (newest), then p0 10 000 -> n 0, p0 60 000.
    # was: r1 took n 30 000 (n 20 000), r2 took n 20 000 then p0 40 000: p0 60 000, n 0 - the same net, other owners (r1: p0 30 000 now, n 30 000 was)
    p0, n = credit("p0", DAY, 100_000, minutes=600), credit("n", DAY, 50_000, minutes=720)
    new, old = both([p0, n], [outflow("r1", DAY, 30_000, bl.REFUND, minutes=660), outflow("r2", DAY, 60_000, bl.REFUND, minutes=780)])
    assert new.refunded_from == {"p0": 40_000, "n": 50_000}      # r1 30 000 + r2 10 000 from p0, r2 50 000 from n: the totals per record
    assert new.net_money == {"p0": 60_000, "n": 0} == old.net_money
    assert old.refunded_from == {"p0": 40_000, "n": 50_000}      # the same totals per record at the end of the day - the owner of the piece per refund is what changed (not stored)


# ---- the worlds of Opus (the round trip A -> B -> A; the sum of a transfer is DERIVED by the day) -------------------------------------------------------------------------------------------------

def _trip(credits, extra=(), **kw):
    net = round_trip_world(credits, extra, **kw)
    return net, net.run("A")


def _old_trip(credits, extra=(), **kw):
    real = bl.apply_outflows
    bl.apply_outflows = old_apply_outflows
    try:
        return _trip(credits, extra, **kw)
    finally:
        bl.apply_outflows = real


def test_w1b_no_money_there_and_back_in_one_day_the_trip_was_not_made():
    # nothing paid; 10:00 A->B, 11:00 back, 12:00 the whole debt 356 000 forgiven, 13:00 +100 000.  The sum of the transfers is derived by the DAY: both carry 100 000 (the payment of the day is in the slice).
    # The out of 10:00 takes first what came home at 11:00 (the nearest): the payment n stays -> debt 0, advance 100 000, forgiven 356 000.  was: out took n (the newest by the date), the forgiveness lost 100 000: advance 0, forgiven 256 000
    w = credit("w", DAY, 356_000, bl.WRITEOFF, minutes=720)
    n = credit("n", DAY, 100_000, minutes=780)
    _, new = _trip([w], [n])
    _, old = _old_trip([w], [n])
    assert facts(new) == (0, 100_000, 356_000)
    assert facts(old) == (0, 0, 256_000)


def test_w1a_p0_corrected_after_the_forgiveness_there_and_back_and_one_hundred_thousand_no_new_harm():
    # p0 50 000 (10.12: 1 000 corrected to 50 000 after the forgiveness), forgiven 355 000 on 12.12 (it covers 306 000 = 356 000 - 50 000); 19.12 A->B at 10:00 and back at 11:00; 13:00 +100 000.
    # The sum of the transfer by the day: p0 50 000 is spent on the period, the free money is n 100 000 -> both transfers carry 100 000.  Home first: the out takes the in (11:00), n and p0 stay whole.
    # Debt 0, advance 100 000 (what was paid), forgiven 306 000.  The strict-by-moment rule of the first edition gave A 49 000 more here (100 000 paid, 149 000 got): the lead's slip, the reason of the revision.
    # The old rule gave the same numbers (the out took n, the in came back): only who owns the 100 000 changes - a payment (n) instead of the transfer in.
    p0 = credit("p0", D1, 50_000, minutes=0)
    w = credit("w", D(2026, 12, 12), 355_000, bl.WRITEOFF, minutes=20)
    n = credit("n", DAY, 100_000, minutes=780)
    net, new = _trip([p0, w], [n])
    _, old = _old_trip([p0, w], [n])
    assert [net.x(t) for t in net.l] == [100_000, 100_000]
    assert facts(new) == facts(old) == (0, 100_000, 306_000)
    assert (new.net_money["p0"], new.net_money["n"], new.net_money["in:2"]) == (50_000, 100_000, 0)
    assert (old.net_money["n"], old.net_money["in:2"]) == (0, 100_000)
    assert not new.flags


def test_w1c_the_payment_of_the_day_after_the_transfer_the_sum_by_the_day_no_false_flag_the_trip_leaves_the_money_whole():
    # P0 700 000 (10.12); 10:00 there, 11:00 back (the same sum x by the day, 1 185 000 here: the account sliced by the day holds 700 000 + the 600 000 of 15:00 less the charges); 15:00 +600 000.
    # The out takes what came home first (the whole in of 11:00), so p0 700 000 and n 600 000 stay whole; no flag: the set of the money is the same as before.  Debt 0, advance 944 000 either way.
    # was: the out took n 600 000 and 585 000 of the in (the in lost 585 000, n 0)
    n = credit("n", DAY, 600_000, minutes=900)
    p0 = credit("p0", D1, 700_000, minutes=10)
    _, new = _trip([p0], [n])
    _, old = _old_trip([p0], [n])
    assert not new.flags and not old.flags
    assert facts(new) == facts(old) == (0, 944_000, 0)
    assert (new.net_money["p0"], new.net_money["n"], new.net_money["in:2"]) == (700_000, 600_000, 0)
    assert (old.net_money["n"], old.net_money["in:2"]) == (0, 600_000)

"""MONEY-ISSUED Д-4 (pure): items 3, 4 - the lines of ``grown_lines`` by hand (thousands of sum)."""
from dataclasses import replace
from datetime import date

from src.auth import billing_ledger as bl
from src.auth import issued_check
from src.auth import recalc_issued as ri
from tests.pay2_ledger_helpers import D, at, flat, make

PERSON = D(2026, 11, 13)


def world(outflows, owed, debt, held_on=None, credits=()):
    inp = make(today=PERSON, stays=[bl.Stay(D(2026, 11, 12))], price_at=flat(800_000), credits=list(credits), outflows=list(outflows))
    return ri.MoneyWorld("m1", "s1", "g1", inp, debt, 0, (), owed, None, bl.run_ledger(inp), held_on)


# ----------------------------------------------------------------------------------------------------------------- item 3
def test_item3_a_transfer_is_never_a_line_of_the_refund_pass_only_a_shrinking_transfer_is():
    """13.11 the student is moved A -> B (100 on the day, 04:00) and back the same day; no money stands in the account the judge of 04:00 sees (limit 0), so the transfer out is «over» in the judge's list.  The growth of
    ``owed`` is 100.  The pass of the REFUNDS must not take the transfer: its amount did not change (``transfer_shrinks`` is empty), so NO line («перевод больше…» is not asked)."""
    move = bl.Outflow("t1", bl.TRANSFER_OUT, D(2026, 11, 13), at(D(2026, 11, 13), 240), 100_000)
    was, now = {"m1": world([move], 0, 0)}, {"m1": world([move], 100_000, 100_000)}
    assert [x.over for x in bl.outflows_over_limit(now["m1"].inp)] == [100_000]          # the judge DOES name the transfer ...
    assert issued_check.grown_lines(was, now) == []          # ... the lines do not


# ----------------------------------------------------------------------------------------------------------------- item 4
def test_item4_the_cancel_of_244_with_an_unpaid_october_and_a_held_november_says_now_0_later_144():
    """The example of the spec: a payment of 244 000 is cancelled; 100 000 of it was the UNPAID October (it is a debt of TODAY: ``debt`` 0 -> 100), 144 000 the November a pause holds back (``owed`` grows 244 in all); the
    refund stands 144 000 over.  The growth of the debt of today (100) is NOT the room of this line: the October debt is not the November one.  The room of «позже» = the growth of (owed - debt) = 244 - 100 = 144:
    later = min(144, 144) = 144, now = 144 - 144 = 0 -> «Сейчас — 0, с 21.11, … — 144 000 сум»."""
    one = ri.IssuedLine("m1", "m1", "s1", bl.Outflow("r1", bl.REFUND, D(2026, 11, 12), at(D(2026, 11, 12), 10), 177_000), 144_000)
    was, now = {"m1": world([], 0, 0)}, {"m1": world([], 244_000, 100_000, held_on=D(2026, 11, 21))}
    (got,) = issued_check._split_today([one], was, now)
    assert (got.debt, got.now, got.later_from) == (144_000, 0, D(2026, 11, 21))


def test_item4_one_reserve_of_later_per_participation_is_shared_out_in_the_order_of_the_lines():
    """Two refunds of 100 each; ``owed`` 0 -> 200, ``debt`` 0 -> 50: the room of «позже» = 200 - 50 = 150, the room of «сейчас» is the rest: of 200 in all 150 is later, 50 now; the first line (the oldest refund) gets the
    «сейчас» first: line 1 = 50 now + 50 later, line 2 = 0 now + 100 later (150 in all)."""
    a = ri.IssuedLine("m1", "m1", "s1", bl.Outflow("r1", bl.REFUND, D(2026, 11, 12), at(D(2026, 11, 12), 10), 100_000), 100_000)
    b = ri.IssuedLine("m1", "m1", "s1", bl.Outflow("r2", bl.REFUND, D(2026, 11, 12), at(D(2026, 11, 12), 20), 100_000), 100_000)
    was, now = {"m1": world([], 0, 0)}, {"m1": world([], 200_000, 50_000, held_on=D(2026, 11, 21))}
    got = issued_check._split_today([a, b], was, now)
    assert [(x.now, x.debt - x.now) for x in got] == [(50_000, 50_000), (0, 100_000)] and [x.later_from for x in got] == [D(2026, 11, 21)] * 2

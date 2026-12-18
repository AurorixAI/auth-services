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


# ----------------------------------------------------------------------------------------------------------------- item 8
def _held_world(forgiven, *, cancel=True):
    """The world of Д-2б in November 2026 (800 000 a month, Mon + Wed: 2 4 9 11 16 18 23 25 30 = 9 lessons, one lesson = 89 000): the student comes Thu 12.11, the pause 12-12 is entered the same day (the period begins 13.11);
    a forgiveness of ``forgiven`` is entered 13.11; the centre cancels Mon 23.11 (entered 13.11, the deduction 800 000 / 9 = 88 889 -> 89 000); 14.11 the pause is EDITED to 12-20 (the period is HELD back: it begins
    21.11).  Today 14.11 is a day of the pause: the account of waiting counts the held period as begun."""
    from tests.pay2_ledger_helpers import credit, edit_pause, pause, weekly
    from tests.test_money_issued_calc_pure import COMMON, MON_WED

    credits = [credit("w", D(2026, 11, 13), forgiven, bl.WRITEOFF, minutes=30)] if forgiven else []
    held = edit_pause(pause(D(2026, 11, 12), D(2026, 11, 12), D(2026, 11, 12)), D(2026, 11, 12), D(2026, 11, 20), D(2026, 11, 14))
    inp = make(today=D(2026, 11, 14), stays=[bl.Stay(D(2026, 11, 12))], price_at=flat(800_000), regimes=[COMMON], lesson_days=MON_WED, credits=credits)
    return replace(inp, pauses=(held,), centre_cancels=(bl.CentreCancel(D(2026, 11, 23), "l23", at(D(2026, 11, 13), 10)),) if cancel else (), recalc_versions=(bl.RecalcVersion(D(2026, 1, 1), True),))


def test_item8_a_held_period_a_cancel_of_the_centre_inside_it_and_a_forgiveness_entered_before_the_pause_was_edited():
    """The held period 21.11 - 30.11 has 3 lessons (23, 25, 30) = 267 000, the centre cancelled one of them: the place of the period = 267 000 - 89 000 = 178 000.
    - no forgiveness: nobody pays it, ``owed`` = 178 000;
    - forgiveness 100 000 (it lay on the period of the world known on 13.11, 5 lessons = 444 000, and the edit does not cut it: 100 000 < 178 000): ``owed`` = 178 000 - 100 000 = 78 000;
    - forgiveness 267 000: it lay on the period of 13.11 up to 267 000; the edit makes the place 178 000, the 89 000 above it are cut off: alive 178 000, ``owed`` = 178 000 - 178 000 = 0."""
    assert [bl.run_ledger(_held_world(f)).owed for f in (0, 100_000, 267_000)] == [178_000, 78_000, 0]
    assert bl.run_ledger(_held_world(0, cancel=False)).owed == 267_000          # without the cancel the place is the whole 267 000


# ----------------------------------------------------------------------------------------------------------------- item 10
def test_item10_the_lines_undone_are_written_by_one_function():
    """Д-4 п.10: the three loops that wrote «снято» (``retire``, the dormant part, the part after the action) go through ONE function: ``_undone_line`` is called from ``_retire_parts`` only."""
    import inspect

    source = inspect.getsource(issued_check)
    assert source.count("_undone_line(") == 2, "the definition and the one call in ``_retire_parts``"
    assert source.count("_retire_parts(") == 4, "the definition and the three roads"

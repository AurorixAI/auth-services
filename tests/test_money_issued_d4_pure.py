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

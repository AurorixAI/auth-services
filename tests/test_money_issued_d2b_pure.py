"""MONEY-ISSUED Д-2б 2.10 (pure): the block says «сейчас» and «позже».  The growth of the debt of TODAY is ONE room per participation, shared out among the lines in the order they stand.

Hand (thousands): two refunds of 100 each, no money at all (the judge limit is 0, so each refund stands 100 over); the action raises the account of waiting by 200 (``owed`` 0 -> 200) and the debt of today by 100.
The lines: the first refund 100, the second 100; the room of today 100 goes to the FIRST line: line 1 = 100 now + 0 later, line 2 = 0 now + 100 later (from the day the held period counts, 21.11).  The block: now 100, later 100.
"""
from dataclasses import replace
from datetime import date

from src.auth import billing_ledger as bl
from src.auth import issued_check
from src.auth import recalc_issued as ri
from tests.pay2_ledger_helpers import D, at, flat, make

PERSON = D(2026, 11, 13)


def refund(oid, minutes, amount=100_000):
    return bl.Outflow(oid, bl.REFUND, D(2026, 11, 12), at(D(2026, 11, 12), minutes), amount)


def world(owed, debt, held_on=None):
    inp = make(today=PERSON, stays=[bl.Stay(D(2026, 11, 12))], price_at=flat(800_000), credits=[], outflows=[refund("r1", 10), refund("r2", 20)])
    ledger = bl.run_ledger(inp)
    return ri.MoneyWorld("m1", "s1", "g1", inp, debt, 0, (), owed, None, ledger, held_on)


def test_two_refunds_of_100_a_growth_of_today_of_100_the_first_takes_it_now_the_second_comes_later():
    was, now = {"m1": world(0, 0)}, {"m1": world(200_000, 100_000, held_on=D(2026, 11, 21))}
    got = issued_check.grown_lines(was, now)
    assert [(x.outflow.id, x.debt, x.now, x.later_from) for x in got] == [("r1", 100_000, 100_000, None), ("r2", 100_000, 0, D(2026, 11, 21))]


def test_the_room_of_today_is_one_per_participation_not_one_per_line():
    was, now = {"m1": world(0, 0)}, {"m1": world(200_000, 200_000, held_on=D(2026, 11, 21))}
    got = issued_check.grown_lines(was, now)
    assert [(x.debt, x.now, x.later_from) for x in got] == [(100_000, 100_000, None), (100_000, 100_000, None)]
    was, now = {"m1": world(0, 0)}, {"m1": world(200_000, 0, held_on=D(2026, 11, 21))}
    assert [(x.debt, x.now, x.later_from) for x in issued_check.grown_lines(was, now)] == [(100_000, 0, D(2026, 11, 21)), (100_000, 0, D(2026, 11, 21))]


def test_a_shrinking_debt_of_today_is_no_room():
    was, now = {"m1": world(0, 50_000)}, {"m1": world(200_000, 20_000, held_on=D(2026, 11, 21))}
    assert [x.now for x in issued_check.grown_lines(was, now)] == [0, 0]


def test_the_words_of_the_split():
    nb = "\u00a0"
    assert ri.split_words(0, 144_000, D(2026, 11, 21)) == f"Сейчас — 0, с 21.11, когда кончится пауза, — 144{nb}000{nb}сум"
    assert ri.split_words(100_000, 100_000, D(2026, 11, 21)) == f"Сейчас — 100{nb}000{nb}сум, с 21.11, когда кончится пауза, — 100{nb}000{nb}сум"
    assert ri.split_words(0, 5_000, None) == f"Сейчас — 0, позже, — 5{nb}000{nb}сум"


def test_the_clause_of_the_money_that_was_handed_out():
    one = ri.IssuedLine("m", "m", "s", refund("r1", 1), 1)
    two = ri.IssuedLine("m", "m", "s", replace(refund("r2", 2), on=D(2026, 11, 14)), 1)
    move = ri.IssuedLine("m", "n", "s", replace(refund("t", 3), kind=bl.TRANSFER_OUT, on=D(2026, 11, 15)), 1)
    assert ri.outflow_clause([one]) == "деньги уже возвращены (возврат 12.11)"
    assert ri.outflow_clause([one, two]) == "деньги уже возвращены (возвраты 12.11, 14.11)"
    assert ri.outflow_clause([move]) == "деньги уже переведены (перевод 15.11)"
    assert ri.outflow_clause([one, move]) == "деньги уже возвращены или переведены (возврат 12.11, перевод 15.11)"


def test_refund_backdated_words_2_11():
    """Д-2б 2.11: the three words of a refund dated back that the judge of its day holds."""
    from datetime import date

    from src.auth import payments_texts as tx

    nb = "\u00a0"
    day = date(2026, 11, 20)
    assert tx.refund_backdated_refusal(day, 0, date(2026, 11, 24)) == "На 20.11 вернуть было нечего: оплата внесена 24.11. Оформите возврат сегодняшним днём"
    assert tx.refund_backdated_refusal(day, 0, None) == "На 20.11 вернуть было нечего"
    assert tx.refund_backdated_refusal(day, 100_000, date(2026, 11, 24)) == f"На 20.11 вернуть можно было не больше 100{nb}000{nb}сум"

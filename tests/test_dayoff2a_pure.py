"""DAYOFF-2А С2 (pure, no database): «деньги из перерасчёта выданы» - the examples of the spec by hand (``DAYOFF2A_SPEC.md`` С2 + Р2-3).

The world: the month March 2026, the fixed billing day 1, price 600 000, 12 lessons in March (Mon / Wed / Fri without 30.03), the setting of the recalculation on.  The lesson 11.03 was cancelled «по вине центра»:
the deduction is 600 000 / 12 = 50 000.  A deduction is not cash: «до» is the world with the cancellation, «после» the world without it (the kind went to «праздник»).  The debt of a membership is the least of three
numbers: what stood above «можно вернуть» on the day of the outflow, the deduction taken away, the growth of the debt «до -> после»."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from src.auth import billing_ledger as bl
from src.auth import payment_status as ps
from src.auth import issued_check
from src.auth import recalc_issued as ri
from tests.pay2_ledger_helpers import D, at, credit, flat, make, outflow

GROUP, OTHER = "g-1", "g-2"


def lessons(first: date, last: date):
    out, day = [], first
    while day <= last:
        if day.weekday() in (0, 2, 4) and day != D(2026, 3, 30):
            out.append(day)
        day += timedelta(days=1)
    return out


def world(today, credits=(), outflows=(), *, cancelled=True, since=D(2026, 3, 1)):
    inp = make(today=today, stays=[bl.Stay(since)], price_at=flat(600_000), regimes=[bl.Regime(anchor=ps.FIXED_DAY, billing_day=1)], credits=credits, outflows=outflows, lesson_days=lessons, start=D(2026, 3, 1))
    cancels = (bl.CentreCancel(D(2026, 3, 11), "l1", at(D(2026, 3, 11))),) if cancelled else ()
    return replace(inp, centre_cancels=cancels, recalc_versions=(bl.RecalcVersion(D(2026, 1, 1), True),))


def mw(mid, inp, group=GROUP, transfers=()):
    ledger = bl.run_ledger(inp)
    return ri.MoneyWorld(mid, "s-" + mid, group, inp, ledger.debt, ledger.recalculated, tuple(transfers), ledger.owed, ledger.held_from, ledger)


def pair(today, credits, outflows):
    """``(was, now)`` of ONE membership: the world with the cancellation and the one without it."""
    return {"m1": mw("m1", world(today, credits, outflows))}, {"m1": mw("m1", world(today, credits, outflows, cancelled=False))}


def lines(today, credits, outflows):
    was, now = pair(today, credits, outflows)
    return was, now, issued_check.grown_lines(was, now)


def test_the_deduction_of_the_example_is_50_000_and_taking_it_away_makes_the_debt_50_000():
    was, now, _ = lines(D(2026, 3, 29), [credit("p", D(2026, 3, 1), 600_000)], [outflow("r", D(2026, 3, 28), 50_000)])
    assert (was["m1"].recalculated, was["m1"].debt, now["m1"].recalculated, now["m1"].debt) == (50_000, 0, 0, 50_000)


def test_a_paid_in_full_and_50_000_returned_is_a_debt_of_50_000_with_the_line_of_the_refund():
    """(а) paid 600 000, refund 50 000 (28.03, after the last lesson) -> the debt 50 000, the line «возврат, 28.03, 50 000»."""
    _, _, got = lines(D(2026, 3, 29), [credit("p", D(2026, 3, 1), 600_000)], [outflow("r", D(2026, 3, 28), 50_000)])
    assert [(x.outflow.kind, x.outflow.on, x.outflow.amount, x.debt) for x in got] == [(bl.REFUND, D(2026, 3, 28), 50_000, 50_000)] and ri.debts_of(got) == {"m1": 50_000}


def test_b_paid_in_full_and_30_000_returned_is_a_debt_of_30_000():
    """(б) paid 600 000, refund 30 000 -> the debt 30 000 (not the whole deduction: only what was handed out)."""
    _, _, got = lines(D(2026, 3, 29), [credit("p", D(2026, 3, 1), 600_000)], [outflow("r", D(2026, 3, 28), 30_000)])
    assert [(x.outflow.amount, x.debt) for x in got] == [(30_000, 30_000)]


def test_c_paid_300_000_and_nothing_returned_has_no_line_and_the_debt_only_grows():
    """(в) paid 300 000, no refunds -> nobody was handed anything: no line (the debt 250 000 -> 300 000 is the sums of С1, not the block «выдано»)."""
    was, now, got = lines(D(2026, 3, 26), [credit("p", D(2026, 3, 1), 300_000)], [])
    assert got == [] and (was["m1"].debt, now["m1"].debt) == (250_000, 300_000)


def test_d_a_refund_made_before_the_deduction_appeared_is_not_handed_out_of_it():
    """(д) paid 650 000 (overpaid by 50 000), refund 50 000 on 02.03, the lesson was cancelled on 11.03: the refund fitted without the deduction -> not in the list.  The control: the same 50 000 returned on
    28.03 (after the last lesson) out of 600 000 paid IS in the list."""
    _, now, got = lines(D(2026, 3, 26), [credit("p", D(2026, 3, 1), 650_000)], [outflow("r", D(2026, 3, 2), 50_000)])
    assert got == [] and bl.outflows_over_limit(now["m1"].inp) == ()
    _, _, control = lines(D(2026, 3, 26), [credit("p", D(2026, 3, 1), 600_000)], [outflow("r", D(2026, 3, 28), 50_000)])
    assert [x.debt for x in control] == [50_000]


def test_e_an_overpaid_student_whose_refund_fitted_has_none_even_when_april_is_unpaid():
    """(е) paid 650 000 (overpaid by 50 000), refund 50 000 on 25.03, April is begun and unpaid (today 10.04): the refund was judged on ITS day, not today -> nothing handed out of the deduction.  The control: judged
    on TODAY (``refund_limit`` of the account today) the same refund would have been above the limit - the check that this test can fail."""
    today = D(2026, 4, 10)
    _, now, got = lines(today, [credit("p", D(2026, 3, 1), 650_000)], [outflow("r", D(2026, 3, 25), 50_000)])
    assert got == [] and bl.outflows_over_limit(now["m1"].inp) == ()
    assert bl.run_ledger(now["m1"].inp).refundable == 0          # today's judgement would have called it an excess


def test_g_the_second_payment_covers_it_so_the_debt_is_not_created_at_all():
    """(ж) 28.03 refund 50 000 out of the deduction (paid 600 000), 05.04 payment 700 000, April charged 600 000: after the deduction is taken away the student has an ADVANCE of 50 000, not a debt -> no block.
    The control: the refund stands above «можно вернуть» on its day (without the cap by the growth of the debt it would be listed)."""
    today = D(2026, 4, 10)
    cr = [credit("p1", D(2026, 3, 1), 600_000), credit("p2", D(2026, 4, 5), 700_000)]
    was, now, got = lines(today, cr, [outflow("r", D(2026, 3, 28), 50_000)])
    assert got == [] and (was["m1"].debt, now["m1"].debt) == (0, 0)
    assert [o.over for o in bl.outflows_over_limit(now["m1"].inp)] == [50_000]


def test_two_refunds_share_the_deduction_in_the_order_they_were_made():
    """paid 600 000, refunds 30 000 (20.03) and 30 000 (28.03): the deduction is 50 000, so the debt is 50 000 in all - 30 000 on the first, 20 000 on the second."""
    _, _, got = lines(D(2026, 3, 29), [credit("p", D(2026, 3, 1), 600_000)], [outflow("r1", D(2026, 3, 20), 30_000), outflow("r2", D(2026, 3, 28), 30_000)])
    assert [(x.outflow.id, x.debt) for x in got] == [("r1", 30_000), ("r2", 20_000)] and ri.debts_of(got) == {"m1": 50_000}


def test_g_a_transfer_to_another_group_is_a_debt_of_50_000_on_the_account_it_went_to():
    """(г) 50 000 of the deduction went with the student to another group (the transfer is DERIVED: it carries what could leave the old account that day).  Without the deduction it carries nothing: the
    old account has no outflow any more, the new one has no credit of 50 000 -> the debt 50 000 on the account of the new group, the line says «перевод в «Г2»»."""
    old_before = world(D(2026, 3, 29), [credit("p", D(2026, 3, 1), 600_000)], [bl.Outflow("tr:t1", bl.TRANSFER_OUT, D(2026, 3, 28), at(D(2026, 3, 28)), 50_000)])
    old_after = world(D(2026, 3, 29), [credit("p", D(2026, 3, 1), 600_000)], [], cancelled=False)
    new_before = world(D(2026, 3, 29), [credit("a", D(2026, 3, 1), 550_000), bl.Credit("tr:t1", bl.TRANSFER_IN, D(2026, 3, 28), at(D(2026, 3, 28)), 50_000)], [], cancelled=False)
    new_after = world(D(2026, 3, 29), [credit("a", D(2026, 3, 1), 550_000)], [], cancelled=False)
    was = {"old": mw("old", old_before, transfers=[("tr:t1", "new")]), "new": mw("new", new_before, OTHER)}
    now = {"old": mw("old", old_after, transfers=[("tr:t1", "new")]), "new": mw("new", new_after, OTHER)}
    assert (was["new"].debt, now["new"].debt) == (0, 50_000) and (was["old"].debt, now["old"].debt) == (0, 0)
    got = issued_check.grown_lines(was, now)
    assert [(x.source_membership, x.debt_membership, x.outflow.kind, x.outflow.amount, x.debt) for x in got] == [("old", "new", bl.TRANSFER_OUT, 50_000, 50_000)]
    assert ri.debts_of(got) == {"new": 50_000}
    assert issued_check.grown_lines(was, was) == []          # control: nothing taken away - nothing handed out


def test_a_world_that_lost_no_deduction_has_no_debt_whatever_was_returned():
    cr, out = [credit("p", D(2026, 3, 1), 600_000)], [outflow("r", D(2026, 3, 28), 50_000)]
    was = {"m1": mw("m1", world(D(2026, 3, 29), cr, out))}
    assert issued_check.grown_lines(was, was) == []


# ===================================================================================== FIX1 СФ5: the definition in the other modes, three and more outflows
def pd_world(today, credits=(), outflows=(), *, cancelled=True):
    """The month FROM THE DATE OF THE PAYMENT (not the shared month): the student joined 02.03, the period is 02.03 - 01.04 (Mon / Wed / Fri without 30.03: 13 lessons), price 600 000: a lesson is worth 600 000 / 13 = 46 154 ->
    46 000 (the rounding of the ledger to a thousand)."""
    inp = make(today=today, stays=[bl.Stay(D(2026, 3, 2))], price_at=flat(600_000), regimes=[bl.Regime(anchor=ps.PAYMENT_DATE)], credits=credits, outflows=outflows, lesson_days=lessons, start=D(2026, 3, 1))
    cancels = (bl.CentreCancel(D(2026, 3, 11), "l1", at(D(2026, 3, 11))),) if cancelled else ()
    return replace(inp, centre_cancels=cancels, recalc_versions=(bl.RecalcVersion(D(2026, 1, 1), True),))


def pd_lines(today, credits, outflows):
    was, now = {"m1": mw("m1", pd_world(today, credits, outflows))}, {"m1": mw("m1", pd_world(today, credits, outflows, cancelled=False))}
    return was, now, issued_check.grown_lines(was, now)


def test_a_in_the_month_from_the_date_of_the_payment_the_refund_of_the_deduction_is_the_debt():
    """(а) the mode «месяц от даты оплаты»: paid 600 000 on 02.03, the deduction 46 000, refunded 46 000 on 28.03: the account stood at 0 (600 000 + 46 000 - 600 000 - 46 000), without the deduction it is a debt of 46 000
    -> one line, the refund, 46 000."""
    was, now, got = pd_lines(D(2026, 3, 29), [credit("p", D(2026, 3, 2), 600_000)], [outflow("r", D(2026, 3, 28), 46_000)])
    assert (was["m1"].recalculated, was["m1"].debt, now["m1"].recalculated, now["m1"].debt) == (46_000, 0, 0, 46_000)
    assert [(x.outflow.kind, x.outflow.amount, x.debt) for x in got] == [(bl.REFUND, 46_000, 46_000)]


def test_e_in_the_month_from_the_date_of_the_payment_an_overpaid_student_whose_refund_fitted_has_none():
    """(е) paid 646 000 (overpaid by the deduction), refunded 46 000 on 25.03; the second period (from 02.04) is begun and unpaid on 10.04: the refund was judged on ITS day (the excess of the first period) - nothing
    handed out of the deduction.  The control: judged on TODAY it would be above the limit."""
    _, now, got = pd_lines(D(2026, 4, 10), [credit("p", D(2026, 3, 2), 646_000)], [outflow("r", D(2026, 3, 25), 46_000)])
    assert got == [] and bl.outflows_over_limit(now["m1"].inp) == ()
    assert bl.run_ledger(now["m1"].inp).refundable == 0


def lessons_world(cancelled: bool):
    """The mode «пакеты уроков» (12 lessons for 600 000, 3 held): a package is paid for LESSONS, not for days - a lesson the centre cancelled is never held, so it has no deduction at all."""
    held = [bl.CountedLesson(d, f"h{i}") for i, d in enumerate([D(2026, 3, 2), D(2026, 3, 4), D(2026, 3, 6)])]
    inp = make(today=D(2026, 3, 29), stays=[bl.Stay(D(2026, 3, 2))], price_at=flat(600_000), regimes=[bl.Regime(mode=bl.LESSONS, package_size=12)], credits=[credit("p", D(2026, 3, 2), 600_000)],
               outflows=[outflow("r", D(2026, 3, 28), 50_000)], lesson_days=lessons, start=D(2026, 3, 1), counted=held)
    cancels = (bl.CentreCancel(D(2026, 3, 11), "l1", at(D(2026, 3, 11))),) if cancelled else ()
    return replace(inp, centre_cancels=cancels, recalc_versions=(bl.RecalcVersion(D(2026, 1, 1), True),))


def test_a_and_e_in_the_mode_of_packages_there_is_no_deduction_so_nothing_is_ever_handed_out_of_it():
    """(а)(е) packages: 600 000 paid, 3 lessons held (150 000 spent), refunded 50 000: the account (advance 400 000, no debt) is the same with and without the cancelled lesson - no deduction, no debt, no line (a false
    line «выдано» would be a lie in a window that cannot take anything away)."""
    was, now = {"m1": mw("m1", lessons_world(True))}, {"m1": mw("m1", lessons_world(False))}
    assert (was["m1"].recalculated, now["m1"].recalculated, was["m1"].debt, now["m1"].debt) == (0, 0, 0, 0)
    assert issued_check.grown_lines(was, now) == [] and bl.outflows_over_limit(now["m1"].inp) == ()


def test_three_outflows_two_refunds_and_a_transfer_share_the_deduction_in_the_order_they_were_made():
    """Hand (the shared month, 50 000): paid 600 000; refunds 10 000 (15.03) and 10 000 (20.03), a transfer of 30 000 (28.03) - the account stood at 0.  Without the deduction both refunds stand above (nothing
    could leave): the debt of the account is 20 000 (the growth), 10 000 + 10 000 on the refunds; the 30 000 left of the deduction are the transfer: the new account does not get them -> the debt 30 000 there.  The list:
    the refunds first, the transfer last, the sum 50 000 = the deduction."""
    cr = [credit("p", D(2026, 3, 1), 600_000)]
    refunds = [outflow("r1", D(2026, 3, 15), 10_000), outflow("r2", D(2026, 3, 20), 10_000)]
    old_before = world(D(2026, 3, 29), cr, [*refunds, bl.Outflow("tr:t1", bl.TRANSFER_OUT, D(2026, 3, 28), at(D(2026, 3, 28)), 30_000)])
    old_after = world(D(2026, 3, 29), cr, refunds, cancelled=False)
    new_before = world(D(2026, 3, 29), [credit("a", D(2026, 3, 1), 570_000), bl.Credit("tr:t1", bl.TRANSFER_IN, D(2026, 3, 28), at(D(2026, 3, 28)), 30_000)], [], cancelled=False)
    new_after = world(D(2026, 3, 29), [credit("a", D(2026, 3, 1), 570_000)], [], cancelled=False)
    was = {"old": mw("old", old_before, transfers=[("tr:t1", "new")]), "new": mw("new", new_before, OTHER)}
    now = {"old": mw("old", old_after, transfers=[("tr:t1", "new")]), "new": mw("new", new_after, OTHER)}
    assert (was["old"].debt, now["old"].debt, was["new"].debt, now["new"].debt) == (0, 20_000, 0, 30_000)
    got = issued_check.grown_lines(was, now)
    assert [(x.outflow.id, x.debt_membership, x.debt) for x in got] == [("r1", "old", 10_000), ("r2", "old", 10_000), ("tr:t1", "new", 30_000)]
    assert ri.debts_of(got) == {"old": 20_000, "new": 30_000}

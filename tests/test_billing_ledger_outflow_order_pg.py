"""ALGO-91 (MONEY_OUTFLOW_THEORY, Редакция 2), the scenario M42 through the routes of the product (PostgreSQL; the clock moves between the steps of ONE day, 12.11.2026).

World (hand-counted; the common month from the 1st, 800 000 a month, the group meets Mon + Wed, the student comes Thu 12.11: his lessons 16 18 23 25 30 = 5 of 9 = 444 444 -> 444 000; the centre recalculates a lesson it cancels: 800 000 / 9 -> 89 000):
  09:00 the student is written down;                      10:00 the payment 444 000: charged 444 000, nothing owed;
  10:30 the centre cancels the lesson of 23.11 IN ADVANCE: charged 444 000 - 89 000 = 355 000, «можно вернуть» 444 000 - 355 000 = 89 000;
  11:00 the REFUND 89 000 (legal): money 355 000;         11:30 the lesson is put back (the owner confirms the debt of 89 000): charged 444 000, money 355 000 -> the debt 89 000;
  12:00 the debt 89 000 is FORGIVEN: money 355 000 + forgiveness 89 000 = 444 000: debt 0;
  13:00 + 1 000: the period is closed (355 000 + 89 000 = 444 000), the 1 000 is the ADVANCE - the forgiveness stays whole (89 000 used).
  The refund of 11:00 stands BEFORE the payment of 13:00, so it took its 89 000 from the payment of 10:00 only.
  was: the refund took «the newest by the date» - the 1 000 of 13:00 (money that was not yet on the account at 11:00) and 88 000 of the first payment: money 356 000, the forgiveness used 88 000, advance 0 (a student who paid 1 000 was forgiven 1 000 less).
  With +100 000 at 13:00: advance 100 000, forgiven 89 000; was: the refund took 89 000 of the new payment, the first stayed whole (444 000 covers the period alone): advance 11 000, forgiven 0.
The window of the payment (``payments/preview``), the record, the receipt, the statement and the night I-6 say the same."""
from datetime import date

import pytest

from src.auth import billing_ledger as bl
from src.auth import money_reconcile as mr
from tests.money1b_helpers import account, clock_at
from tests.outflow_order_tools import old_apply_outflows
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, needs_pg, pay, refund  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_algo72_b6_issued_rule_pg import cancel_future, centre_recalc, expect_block, restore_call
from tests.pg_world import pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)
from tests.test_pay_tails_money_pg import forgive
from tests.test_pay_tails_money_rows_pg import probe, receipt_of
from tests.test_payments_service_pg import pay as pay_written

pytestmark = [needs_pg, pytest.mark.time_limit(240)]
D = date
DAY = D(2026, 11, 12)


def m42(w, fixed_today):
    """Everything up to the forgiveness of 12:00; returns ``(group, student, membership)``."""
    g = centre(w, fixed_today)
    centre_recalc(w)
    with clock_at("09:00"):
        s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    with clock_at("10:00"):
        pay(w, m, 444_000, DAY)
    with clock_at("10:30"):
        cancel_future(w, g, "2026-11-23")
    assert account(w, m.id, DAY).refundable == 89_000
    with clock_at("11:00"):
        refund(w, m, 89_000, expected=89_000, expect=201)
    with clock_at("11:30"):
        expect_block(restore_call(w, g, "2026-11-23"), 89_000, 89_000, 0, ok=200, needs="RECALC_DEBTS_REQUIRED")
    led = account(w, m.id, DAY)
    assert (led.charged, led.debt, led.advance) == (444_000, 89_000, 0)
    with clock_at("12:00"):
        forgive(w, s, g)
    led = account(w, m.id, DAY)
    assert (led.debt, led.advance, led.written_off) == (0, 0, 89_000)
    return g, s, m


def last_balance(w, m):
    return owner(w).get(f"{API}/org/memberships/{m.id}/statement").json()


@pytest.mark.parametrize("amount,advance", [(1_000, 1_000), (100_000, 100_000)])
def test_m42_the_payment_after_the_refund_is_an_advance_the_forgiveness_stays_window_record_receipt_statement_agree(world, fixed_today, amount, advance):
    g, s, m = m42(world, fixed_today)
    with clock_at("13:00"):
        window = probe(world, s, g, amount, DAY)
        written = pay_written(world, s, g, amount=amount, paid_on=DAY)
    led = account(world, m.id, DAY)
    assert (led.debt, led.advance, led.written_off) == (0, advance, 89_000)
    assert (window["result"]["debt_amount_after"], window["result"]["due_after"], window["result"]["advance_after"]) == (0, 0, advance), window["result"]
    receipt = receipt_of(world, written)
    assert receipt["money_rows"] == window["result"]["money_rows"] and [r["state"] for r in receipt["money_rows"]] == ["advance"]
    assert sum(r["amount"] for r in receipt["money_rows"]) == amount
    statement = last_balance(world, m)
    assert statement["rows"][-1]["balance_after"] == advance and statement["summary"]["advance"] == advance and statement["summary"]["debt_amount"] == 0 and statement["summary"]["reconciles"] is True
    night = mr.run(world.db, apply=True, only=[world.org.id])
    assert [i for i in night["items"] if i["org"] == str(world.org.id) and i["invariant"] == "I-6"] == [] and night["byInvariant"]["I-6"] == 0
    # the refund of 11:00 took its 89 000 from the payment of 10:00 alone: ONE record gave money, the new payment is whole
    assert [v for v in led.refunded_from.values() if v] == [89_000] and amount in led.net_money.values()


def test_m42_was_the_old_rule_took_the_money_of_the_evening_payment(world, fixed_today, monkeypatch):
    """The record of «было»: the same world under the rule before ALGO-91 gives the advance 0 and the forgiveness 88 000 (see the module)."""
    g, s, m = m42(world, fixed_today)
    monkeypatch.setattr(bl, "apply_outflows", old_apply_outflows)
    with clock_at("13:00"):
        pay_written(world, s, g, amount=1_000, paid_on=DAY)
    led = account(world, m.id, DAY)
    assert (led.debt, led.advance, led.written_off) == (0, 0, 88_000)

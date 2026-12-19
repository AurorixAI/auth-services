"""ALGO-91 (MONEY_OUTFLOW_THEORY, Редакция 2), the worlds of Opus 1б and 1а: a student goes A -> B and BACK the same day (the transfer sum is DERIVED by the day), through the routes of the product (PostgreSQL, ``ops_helpers.clock``).

World (``world3`` of test_transfer_proration_pg; every number by hand): 700 000 a month in both groups, the student in A since Wed 11.11 (his period 11.11 - 10.12 = 13 lessons), the clock of the trip 02.12: 08:43 A -> B, 09:00 B -> A (the same stay,
the leaving is undone; B has no lesson between the moments and charges nothing).  The period of A is 700 000 again (the whole period), the transfers carry what the account of A holds by the slice of the day.
  1б  nothing was paid.  The debt 700 000 is forgiven at 12:00; at 13:00 + 100 000.  The slice of the day holds the 100 000 (free: the forgiveness covered the charge), so both transfers carry 100 000.  The transfer out of 08:43 takes FIRST what
      came home at 09:00 (the nearest): the payment stays whole: debt 0, advance 100 000, forgiven 700 000.  was: the out took the payment (the newest by the date), the in of 100 000 covered the charge: forgiven 600 000, advance 0.
  1а  50 000 paid on 01.12 (p0); the debt 650 000 forgiven on 01.12 (all); the trip; + 100 000 at 13:00: advance 100 000 (what was paid now), forgiven 650 000, debt 0; the account of B holds nothing.  No new harm: a rule that took the
      transfer out of the OLDEST (strict by the moment) gave A 49 000 more than was paid; here the transfer carries 100 000 and takes it back from the in.
"""
import pytest

from src.auth import billing_ledger as bl
from tests.outflow_order_tools import old_apply_outflows
from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, build_org, client
from tests.test_transfer_proration_pg import book, member, transfer, world3

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


def forgive_all(w, s, g):
    r = client(w, "owner").post(f"{API}/org/memberships/{member(w, s, g).id}/writeoffs", json={"all": True, "reason": "Договорённость с родителем"})
    assert r.status_code == 201, r.text


def pay(w, s, g, amount, day="2026-12-02"):
    r = client(w, "owner").post(f"{API}/org/memberships/{member(w, s, g).id}/payments", json={"amount": amount, "paid_on": day, "method": "cash"})
    assert r.status_code == 201, r.text


def trip_world(w, clock, *, paid, forgive_at, forgive_on=None):
    a, b, s, ma = world3(w, clock, paid=paid)          # the payment of ``paid`` is dated 01.12 (12:00)
    if forgive_on:
        clock.set(f"{forgive_on} 12:30")
        forgive_all(w, s, a)
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    clock.set("2026-12-02 09:00")
    done = transfer(w, s, b, a)
    assert done["leave_undo"] is not None and done["leave_undo"]["undone"] is True
    clock.set(f"2026-12-02 {forgive_at}")
    return a, b, s


def test_w1b_nothing_was_paid_there_and_back_the_forgiveness_stays_whole_and_the_new_payment_is_an_advance(pg_session, clock):
    w = build_org(pg_session)
    a, b, s = trip_world(w, clock, paid=0, forgive_at="12:00")
    assert book(w, clock, s, a)[0].debt == 700_000
    forgive_all(w, s, a)
    clock.set("2026-12-02 13:00")
    pay(w, s, a, 100_000)
    led = book(w, clock, s, a)[0]
    assert (led.debt, led.advance, led.written_off) == (0, 100_000, 700_000)
    assert (led.transferred_out, led.transferred_in) == (100_000, 100_000)           # the trip carried the free 100 000 there and back: it was not made
    mid = book(w, clock, s, b)[0]
    assert (mid.debt, mid.advance, mid.charged) == (0, 0, 0)


def test_w1b_was_the_old_rule_let_the_transfer_take_the_payment(pg_session, clock, monkeypatch):
    w = build_org(pg_session)
    a, b, s = trip_world(w, clock, paid=0, forgive_at="12:00")
    forgive_all(w, s, a)
    monkeypatch.setattr(bl, "apply_outflows", old_apply_outflows)
    clock.set("2026-12-02 13:00")
    pay(w, s, a, 100_000)
    led = book(w, clock, s, a)[0]
    assert (led.debt, led.advance, led.written_off) == (0, 0, 600_000)


def test_w1a_a_small_payment_a_big_forgiveness_there_and_back_and_a_new_payment_no_new_harm(pg_session, clock):
    w = build_org(pg_session)
    a, b, s = trip_world(w, clock, paid=50_000, forgive_at="12:00", forgive_on="2026-12-01")
    led = book(w, clock, s, a)[0]
    assert (led.debt, led.written_off) == (0, 650_000)
    clock.set("2026-12-02 13:00")
    pay(w, s, a, 100_000)
    led = book(w, clock, s, a)[0]
    assert (led.debt, led.advance, led.written_off) == (0, 100_000, 650_000)
    assert led.paid - led.refunded == 150_000                      # 50 000 + 100 000 were paid; nothing was given back or made up
    mid = book(w, clock, s, b)[0]
    assert (mid.debt, mid.advance, mid.charged) == (0, 0, 0)

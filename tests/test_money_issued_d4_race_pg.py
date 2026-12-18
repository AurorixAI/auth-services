"""MONEY-ISSUED Д-4 п.11 (PostgreSQL, TWO real connections, no ``sleep``): a day off retires the records AFTER its cycle in a transaction of its own (every lesson of the cycle has committed by itself) - the retirement
must run UNDER THE LOCKS of the participations of its groups, like every other road that writes «снято» (``IssuedWatch``).  Without them it reads the journal while a watched action holds its own lines uncommitted and
writes «снято» for the SAME part a second time.

World (``test_algo72_b6_issued_rule_pg.later_world``, thousands of sum): payments 300 + 144, the pause 12-20.11, the refund 177; the payment 144 is cancelled and confirmed on 13.11: the record 144 (the excess 177 - 33 = 144; owed 144;
the debt of today 0, the held period counts from 21.11).  14.11 the family pays 10 and the retirement of THAT write is held back (a dormant part: ``acting`` = the least of 144 and owed 134 = 134, the record is alive 144): the part
10 is the one two roads want to take back.  Then, at the same moment:
  * the day off of Mon 23.11 is applied: its cycle commits (a holiday: no deduction in the common month), and the road is held just before ``_retire``;
  * the family pays 5 more: a watched write - owed 129, the record alive 144: its step 3 takes back 15 (the dormant 10 and its own 5) in ONE line; it is held after the line is written, before the commit;
  * the day off goes on: ``_retire``.
By hand: «снято» in all = 15, written ONCE; the record is alive 144 - 15 = 129 = owed 129.  Without the locks the day off reads the journal before the commit of the payment (acting 134, alive 144) and writes the
10 again: 25 in all, alive 119 < owed."""
import threading
from datetime import date

import pytest

from src.auth import days_off, issued_check
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_a16_two_connections_pg import _finish, _thread
from tests.test_algo72_b2_pause_first_day_refund_pg import D, no_exams, pay  # noqa: F401
from tests.test_algo72_b6_issued_rule_pg import expect_block, later_world, journal, payment_id, void_payment
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)
from tests.test_pay_stale_window_pg import wait_until_blocked_or_done
from tests.test_payment_carry_over_pg import engine  # noqa: F401  (engine = fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(180)]
UNDONE = "debt_confirmed_undone"


def _alive(world, m):
    from src.auth import recalc_issued as ri

    world.db.expire_all()
    return sum(line.debt for line in ri.confirmed_lines(world.db, world.org.id).get(str(m.id), []))


def test_a_day_off_retires_under_the_locks_so_a_watched_write_in_flight_and_the_day_off_take_a_part_back_once(world, fixed_today, engine, monkeypatch):
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    assert _alive(world, m) == 144_000
    fixed_today(D(2026, 11, 14))
    with monkeypatch.context() as hold:
        hold.setattr(issued_check.IssuedWatch, "_retire_after", lambda self: None)          # the dormant part: the write that lowered owed did not retire (the road of a dormant record, as in Д-2а)
        pay(world, m, 10_000, D(2026, 11, 14))
    assert _alive(world, m) == 144_000 and journal(world, UNDONE) == []
    ids = {"org": str(world.org.id), "owner": str(world.owner.id)}
    day_held, day_go = threading.Event(), threading.Event()
    pay_held, pay_go = threading.Event(), threading.Event()
    real_retire, real_after = days_off.DaysOffService._retire, issued_check.IssuedWatch._retire_after

    def day_off_retire(self, *a, **k):
        day_held.set()
        assert day_go.wait(60), "the day off was never released"
        return real_retire(self, *a, **k)

    def after_hooked(self):
        real_after(self)          # step 3 of the payment: the part that does not act in the world after it (144 - 129 = 15) is written ...
        pay_held.set()          # ... and NOT committed: its locks and its line are held
        assert pay_go.wait(60), "the payment was never released"

    monkeypatch.setattr(days_off.DaysOffService, "_retire", day_off_retire)
    t_day, o_day = _thread(engine, ids, lambda client, session: client.post(f"{API}/org/days-off", json={"dateFrom": "2026-11-23", "dateTo": "2026-11-23", "reason": "Хайит"}))
    assert day_held.wait(60), "the day off never reached its retirement"
    monkeypatch.setattr(issued_check.IssuedWatch, "_retire_after", after_hooked)
    t_pay, o_pay = _thread(engine, ids, lambda client, session: client.post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 5_000, "paid_on": "2026-11-14", "method": "cash"}))
    assert pay_held.wait(60), "the payment never reached its retirement"
    day_go.set()          # the day off retires NOW, while the payment holds its lines uncommitted
    wait_until_blocked_or_done(engine, t_day)
    # with the locks it WAITS for the payment; without them it runs through (the outcome below decides, not this wait)
    pay_go.set()
    _finish(t_pay, t_day)
    assert "error" not in o_day and "error" not in o_pay, (o_day.get("error"), o_pay.get("error"))
    assert (o_day["response"].status_code, o_pay["response"].status_code) == (201, 201), (o_day["response"].text[:300], o_pay["response"].text[:300])
    lines = journal(world, UNDONE)
    assert sum(x.details["debt"] for x in lines) == 15_000, [(x.details["debt"], x.details["what"]) for x in lines]          # 10 (dormant) + 5 (its own) = 15, once
    assert _alive(world, m) == 129_000

"""REL-5 п.5 (PostgreSQL, two real connections, through the routes of the product): the circle «a day off × a refund» - the probe L1 of the checker of REL-4 as a standing test.

The day off of Mon 23.11 retires the records of the money handed out under ``lock_families`` (the groups, then the memberships).  A refund in the LATER group of a student who walks in two groups takes his participation EARLIER (before the
groups), so the two roads can wait for each other in a circle.  By hand: the day off is held inside ``lock_families`` right after the memberships of its first group are locked (and, in the second run, 1.6 s later); the refund of
10 000 starts meanwhile.  The circle ends in one of two ways and never in a loss or a double write: the day off is created (201) in both, and the refund is written exactly once (201, one row) or refused with a 409 «Повторите» (no row)."""
import threading
import time

import pytest

from src.auth import issued_check
from src.models.auth import StudentRefund
from tests.money1b_helpers import add, fresh_student, set_schedule, slot
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401
from tests.test_algo72_a16_two_connections_pg import _finish, _thread
from tests.test_algo72_b2_pause_first_day_refund_pg import D, centre, no_exams  # noqa: F401
from tests.test_algo72_b6_issued_rule_pg import expect_block, later_world, payment_id, void_payment
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401
from tests.test_pay_stale_window_pg import wait_until_blocked_or_done
from tests.test_payment_carry_over_pg import engine  # noqa: F401

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


class Z:
    def __init__(self, world, fixed_today):
        self.w, self.fixed = world, fixed_today
        self.g, self.s, m = later_world(world, fixed_today)
        expect_block(lambda dry=False, confirm=None: void_payment(world, payment_id(world, m, 144_000), dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
        self.first, self.third = centre(world, fixed_today, name="Первая"), centre(world, fixed_today, name="Третья")
        set_schedule(world, [slot("tue", 2, "2026-10-01"), slot("thu", 4, "2026-10-01")], self.third)          # no lesson on Monday: the day off does not touch it
        fixed_today(D(2026, 11, 13))
        add(world, self.s, group=self.first, mode="add", pay_from="2026-11-13")
        self.early, self.late = sorted((self.g, self.first), key=lambda g: str(g.id))          # the order of ``lock_families``
        self.ids = {"org": str(world.org.id), "owner": str(world.owner.id)}

    def walker_of(self, *groups, order=None):
        """A student with NO record who walks in the groups; ``order``: his participation of ``late`` has the smaller id (the family lock takes it first)."""
        for n in range(12):
            t = fresh_student(self.w, f"Прохожий{n}")
            for g in groups:
                add(self.w, t, group=g, mode="add", pay_from="2026-11-13")
            if order is None or membership(self.w, t, self.late).id < membership(self.w, t, self.early).id:
                return t
        raise AssertionError("no order in 12 tries")


def day_off(client, day="2026-11-23"):
    return client.post(f"{API}/org/days-off", json={"dateFrom": day, "dateTo": day, "reason": "Хайит"})


class Hold:
    """The day off stops INSIDE ``lock_families`` of its retirement: ``after`` the memberships of the first group are locked, or ``before`` them (the groups are locked already)."""

    def __init__(self, monkeypatch, where):
        self.held, self.go, self.me, self.tries, self.inside, self.fired = threading.Event(), threading.Event(), {}, [], False, False
        real_f, real_m = issued_check.lock_families, issued_check.ri.lock_memberships

        def families(db, groups):
            if db is self.me.get("s"):
                self.tries.append([str(g)[:4] for g in groups]); self.inside = True
            return real_f(db, groups)

        def members(db, group_id):
            mine = db is self.me.get("s") and self.inside and not self.fired
            if mine and where == "before":
                self.fired = True; self.held.set(); assert self.go.wait(90)
            out = real_m(db, group_id)
            if mine and where == "after":
                self.fired = True; self.held.set(); assert self.go.wait(90)
            return out

        monkeypatch.setattr(issued_check, "lock_families", families)
        monkeypatch.setattr(issued_check.ri, "lock_memberships", members)

    def run(self, z, engine, other, wait=0.0):
        z.w.db.rollback()

        def go_off(client, session):
            self.me["s"] = session
            return day_off(client)

        t1, o1 = _thread(engine, z.ids, go_off)
        assert self.held.wait(90), o1
        t2, o2 = _thread(engine, z.ids, lambda c, _s: other(c))
        wait_until_blocked_or_done(engine, t2)
        blocked = t2.is_alive()
        time.sleep(wait)
        self.go.set(); _finish(t1, t2)
        z.w.db.expire_all()
        return o1, o2, blocked


def brief(o):
    return (o["response"].status_code, o["response"].text[:110]) if "response" in o else ("ERROR", repr(o.get("error"))[:200])


@pytest.mark.parametrize("wait", [0.0, 1.6])
def test_a_refund_in_the_later_group_and_a_day_off_never_lose_or_double_a_write(world, fixed_today, engine, monkeypatch, wait):
    z = Z(world, fixed_today)
    t = z.walker_of(z.g, z.first)
    m = membership(world, t, z.late)
    assert owner(world).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 900_000, "paid_on": "2026-11-13", "method": "cash"}).status_code == 201
    mid = m.id
    h = Hold(monkeypatch, "after")
    o1, o2, blocked = h.run(z, engine, lambda c: c.post(f"{API}/org/memberships/{mid}/refunds", json={"amount": 10_000, "method": "cash", "reason": "вернули деньги"}), wait)
    n = world.db.query(StudentRefund).filter_by(membership_id=mid, voided_at=None).count()
    assert brief(o1)[0] == 201, brief(o1)          # the day off is created in both outcomes
    assert brief(o2)[0] in (201, 409), brief(o2)          # the refund: written (201) or «Повторите» (409), nothing else
    assert (brief(o2)[0] == 201) == (n == 1) and n in (0, 1), (brief(o2), n)          # the state agrees with the answer in each outcome: one row or none, never two

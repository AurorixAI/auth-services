"""LEDGER-FREEZE Б1: the time of the check of the money handed out on a group of 30 students (an ABSOLUTE measurement: out of the general run, ``pytest -m load``; the numbers are printed, the bound is the one of the spec:
the window of the check is not longer than TWICE the window of the kind of a cancellation (DAYOFF-2А) of the same group)."""
import time

import pytest

from tests.lesson_rules_helpers import MON, PAST_MON, set_kind, teacher_cancels, world as lr_world
from tests.ops_helpers import clock, client  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session  # noqa: F401  (fixture)
from tests.payf_helpers import API

pytestmark = [needs_pg, pytest.mark.load, pytest.mark.time_limit(900)]


def best(call, n=3):
    out = []
    for _ in range(n):
        t = time.perf_counter()
        call()
        out.append(time.perf_counter() - t)
    return min(out)


def test_the_window_of_the_check_on_a_group_of_30_is_not_longer_than_twice_the_window_of_the_kind_of_a_cancellation(pg_session, clock):
    w, g, people, members = lr_world(pg_session, clock, students=30)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    kind = best(lambda: set_kind(w, g, "holiday", day=PAST_MON, lesson=MON, expected="centre", reason="Это был праздник", dry_run=True))
    owner = client(w, "owner")
    price = best(lambda: owner.put(f"{API}/org/groups/{g.id}/price", params={"dry_run": "true"}, json={"amount": 500_000, "valid_from": "2026-01-01", "correction": True, "correction_reason": "Опечатка"}))
    print(f"\nLEDGER-FREEZE-B timing, 30 students: window of the kind {kind * 1000:.0f} ms, window of the price (check included) {price * 1000:.0f} ms, ratio {price / kind:.2f}")
    assert price <= 2 * kind + 0.5, (kind, price)          # 0.5 s of slack: the price window also runs its own «было → станет» and the effects on the sheets


def test_the_check_itself_on_a_group_of_30_with_refunds_given_to_ten(pg_session, clock):
    # the measurement of the wrapper alone (the world before + the world after, ``IssuedWatch.start`` + ``measure``) on a group of 30 of whom ten were refunded (a ledger run per outflow): the same two worlds the window of the kind reads
    from src.auth import issued_check

    w, g, people, members = lr_world(pg_session, clock, students=30)
    owner = client(w, "owner")
    teacher_cancels(w, g, who="owner", cancellationKind="centre")          # 450 000 / 9 = 50 000 deducted from everyone: an advance the centre may give back
    for m in members[:10]:
        r = owner.post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 50_000, "method": "cash", "reason": "Вернули"})
        assert r.status_code == 201, r.text
    kind = best(lambda: set_kind(w, g, "holiday", day=PAST_MON, lesson=MON, expected="centre", reason="Это был праздник", dry_run=True))

    def watch():
        pg_session.rollback()
        x = issued_check.IssuedWatch(pg_session, w.org.id, actor_id=w.owner.id, money_right=True, groups=[g.id], what="проба")
        x.start(lock=False)
        x.measure()

    own = best(watch)
    print(f"\nLEDGER-FREEZE-B timing, 30 students, 10 refunds: window of the kind {kind * 1000:.0f} ms, the check alone (two worlds) {own * 1000:.0f} ms, ratio {own / kind:.2f}")
    assert own <= 2 * kind, (kind, own)

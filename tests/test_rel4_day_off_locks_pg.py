"""REL-4 п.4 (PostgreSQL, through the routes of the product, two real connections for the waits): a day off retires the records of the money handed out AFTER its cycle, under the locks of the groups where the students
WITH A LIVE RECORD walk - not only of the groups where the record lies.

World (``later_world`` of the money tests, thousands of sum): «5А» (Mon + Wed) holds the record 144 of the student Аля (payments 300 + 144, the pause 12-20.11, the refund 177, the payment 144 cancelled and confirmed on 13.11).
Аля walks in «Первая» too (Mon + Wed, no record there); «Третья» (Mon + Wed) has nobody.  The day off of Mon 23.11 touches all three groups.
By hand: the students with a live record: Аля.  The groups of the day off where Аля has a participation: «5А» and «Первая» - those two are locked, «Третья» is not (nobody of it has a record: nothing to wait for).
Before: only the groups that hold the RECORD (a participation with a line) were locked - «5А» alone; a write in «Первая» (the account of Аля is read there too) could run through the retirement."""
import threading

import pytest

from src.auth import issued_check
from tests.money1b_helpers import add, fresh_student
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_a16_two_connections_pg import _finish, _thread
from tests.test_algo72_b2_pause_first_day_refund_pg import D, centre, no_exams  # noqa: F401
from tests.test_algo72_b6_issued_rule_pg import expect_block, later_world, payment_id, void_payment
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)
from tests.test_pay_stale_window_pg import wait_until_blocked_or_done
from tests.test_payment_carry_over_pg import engine  # noqa: F401

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


def _world(world, fixed_today):
    """The record 144 in «5А»; Аля also in «Первая»; «Третья» empty; a student who is in no group yet (for the writes of the waits)."""
    g, s, m = later_world(world, fixed_today)
    expect_block(lambda dry=False, confirm=None: void_payment(world, payment_id(world, m, 144_000), dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    first, third = centre(world, fixed_today, name="Первая"), centre(world, fixed_today, name="Третья")
    fixed_today(D(2026, 11, 13))
    add(world, s, group=first, mode="add", pay_from="2026-11-13")
    free = fresh_student(world, "Свободный")
    return g, first, third, free


def _day_off(client):
    return client.post(f"{API}/org/days-off", json={"dateFrom": "2026-11-23", "dateTo": "2026-11-23", "reason": "Хайит"})


def test_a_day_off_locks_the_groups_where_the_students_with_a_live_record_walk(world, fixed_today, monkeypatch):
    g, first, third, _free = _world(world, fixed_today)
    asked = []
    real = issued_check.lock_families
    monkeypatch.setattr(issued_check, "lock_families", lambda db, groups: asked.append(sorted(str(x) for x in groups)) or real(db, groups))
    r = _day_off(owner(world))
    assert r.status_code == 201, r.text
    assert asked == [sorted([str(g.id), str(first.id)])], (asked, str(third.id))          # «5А» (the record) and «Первая» (Аля walks there); «Третья» is not locked


def test_a_write_in_the_group_where_the_student_with_a_record_walks_waits_for_the_retirement_of_a_day_off(world, fixed_today, engine, monkeypatch):
    """Two real connections.  The day off is held right AFTER it took its locks.  A write in «Третья» (nobody there has a record) goes through at once; the same write in «Первая» (Аля walks there) WAITS for the day off and goes
    through when it is released.  Before: «Первая» was not locked, the write ran through the retirement."""
    g, first, third, free = _world(world, fixed_today)
    gids, fid = {"first": first.id, "third": third.id}, free.id
    ids = {"org": str(world.org.id), "owner": str(world.owner.id)}
    held, go = threading.Event(), threading.Event()
    real = issued_check.lock_families

    def hold(db, groups):
        real(db, groups)
        held.set()
        assert go.wait(60), "the day off was never released"

    monkeypatch.setattr(issued_check, "lock_families", hold)
    world.db.rollback()
    t_day, o_day = _thread(engine, ids, lambda client, session: _day_off(client))
    assert held.wait(60), "the day off never took its locks"
    t_third, o_third = _thread(engine, ids, lambda client, session: client.post(f"{API}/org/groups/{gids['third']}/students/{fid}", params={"mode": "add"}, json={}))
    t_third.join(timeout=30)
    assert not t_third.is_alive(), "a write in a group nobody of whose students has a record waits for the day off"
    t_first, o_first = _thread(engine, ids, lambda client, session: client.post(f"{API}/org/groups/{gids['first']}/students/{fid}", params={"mode": "add"}, json={}))
    wait_until_blocked_or_done(engine, t_first)
    waited = t_first.is_alive()
    go.set()
    _finish(t_day, t_first, t_third)
    assert waited, "the write in the group where the student with a record walks did not wait for the day off"
    assert "error" not in o_day and "error" not in o_first and "error" not in o_third, (o_day.get("error"), o_first.get("error"), o_third.get("error"))
    assert (o_day["response"].status_code, o_third["response"].status_code) == (201, 200), (o_day["response"].text[:200], o_third["response"].text[:200])
    assert o_first["response"].status_code in (200, 409), o_first["response"].text[:200]          # the second add of the same student is the person's own business: the point is that it waited

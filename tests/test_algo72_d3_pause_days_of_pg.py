"""ALGO-72 Д3: ``LedgerLoader.pause_days_of`` of a participation that is neither loaded as facts nor read yet READS its live pauses (it used to answer «no pauses»: the table of openings loads the marks of the participations of a
centre alone, and a student with a one-day stay on a day of his pause was charged that day).

World of ``test_algo72_b2_pause_first_day_refund_pg``: the student of 12.11, the pause 12.11 - 13.11 (hand: two days, 12 and 13.11); a pause taken off is not counted (the second student: pause 16.11 - 16.11 taken off -> no days).
"""
from datetime import date

from src.auth import ledger_service as ls
from src.auth import payment_status as ps
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, no_exams, put_pause  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = needs_pg
D = date


def test_the_pause_days_of_an_unread_participation_are_read_on_demand(world, fixed_today):
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    put_pause(world, m, "2026-11-12", "2026-11-13")
    taken = enrol(world, fixed_today, g, name="Вторая")
    m2 = membership(world, taken, g)
    pid = put_pause(world, m2, "2026-11-16", "2026-11-16")["pause"]["id"]
    assert owner(world).post(f"{API}/org/pauses/{pid}/void", json={"reason": "ошибка"}).status_code == 200
    world.db.expire_all()
    loader = ls.LedgerLoader(world.db, str(world.org.id), D(2026, 11, 12))          # nothing loaded, nothing read
    assert loader.pause_days_of(m.id) == {D(2026, 11, 12), D(2026, 11, 13)}
    assert loader.pause_days_of(m2.id) == set()
    queries = []
    from sqlalchemy import event

    event.listen(world.db.get_bind(), "before_cursor_execute", lambda *a: queries.append(1))
    assert loader.pause_days_of(m.id) == {D(2026, 11, 12), D(2026, 11, 13)} and not queries          # read once: the second ask costs no query

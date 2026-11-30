"""PAY-TAILS Б5.3: the list of 300 rows when EVERY row has a forecast (the charge of all of them begins later) against the same list when none has: the forecast is one more reading of the account of a row, no new loader.
The numbers are printed (``-s``); the test only keeps the cost within a loose bound (a regression of an order of magnitude).

LOAD (rule 206): the four tests with an absolute bound in seconds (60 / 120) (the correctness of the night over 300 accounts - no I-6 - is a test of its own, in the general run) depend on the load of the machine: marked ``load``, NOT in the general run (``addopts = -m 'not load'``).  Alone, on a quiet machine:
``scripts/test_fast.sh -m load tests/test_pay_tails_perf_pg.py``."""
import time
from datetime import date

import pytest

from tests.money1b_helpers import add, fresh_student
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401  (fixtures)
from tests.test_pay_tails_upcoming_pg import world_om

pytestmark = needs_pg
D = date
N = 300


def timed(w, **params):
    best = None
    for _ in range(3):
        w.db.expire_all()
        start = time.perf_counter()
        r = owner(w).get(f"{API}/org/payments/status", params={"bucket": "active", "limit": 500, **params})
        took = time.perf_counter() - start
        assert r.status_code == 200, r.text
        best = took if best is None else min(best, took)
    return best, r.json()


@pytest.mark.load          # an ABSOLUTE bound of time / memory: out of the general run (``-m "not load"``), see the head of the file
def test_a_list_of_300_rows_with_a_forecast_on_every_row(world, fixed_today):
    g = world_om(world, fixed_today)
    g.max_students = None                                                        # a group of 300 (the setup of the world, not a step of the person)
    world.db.commit()
    ids = [fresh_student(world, f"Ученик{i:03d}") for i in range(N)]
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/bulk", params={"mode": "add"}, json={"student_ids": [str(s.id) for s in ids]})
    assert r.status_code == 200 and r.json()["added"] == N, r.text[:300]
    with_forecast, page = timed(world)
    assert page["total"] == N and sum(1 for x in page["items"] if x["state"] == "starts") == N
    fixed_today(D(2026, 11, 24))                                                 # the charge has begun: no forecast on any row
    without, page2 = timed(world, bucket="to_pay")
    line = f"PERF rows={N} with forecast on every row: {with_forecast:.2f}s; the same list when nothing starts later: {without:.2f}s"
    print(line)
    import os
    if os.environ.get("PAYTAILS_PERF_FILE"):
        open(os.environ["PAYTAILS_PERF_FILE"], "a", encoding="utf-8").write(line + "\n")
    assert with_forecast < 60


@pytest.mark.load          # an ABSOLUTE bound of time / memory: out of the general run (``-m "not load"``), see the head of the file
def test_a_list_of_300_rows_when_every_account_has_three_lessons_cancelled_by_the_centre(world, fixed_today):
    # R4 (Б7.8 шаг 5): a cancel of a lesson is an event with its own moment, so a world is generated per moment for every account that has a cancel: 300 accounts x 3 cancels entered at three different moments,
    # every account has a payment.  The same list as above (``timed``: the best of three, the tab of the debtors: every account owes), read on 24.11.
    from tests.test_payments_service_pg import pay

    g = world_om(world, fixed_today, today=D(2026, 11, 3))
    g.max_students = None
    world.db.commit()
    assert owner(world).put(f"{API}/org/settings/payments", json={"centre_cancel_recalc": True}).status_code == 200
    ids = [fresh_student(world, f"Ученик{i:03d}") for i in range(N)]
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/bulk", params={"mode": "add"}, json={"student_ids": [str(s.id) for s in ids]})
    assert r.status_code == 200 and r.json()["added"] == N, r.text[:300]
    for s in ids:
        pay(world, s, g, amount=300_000, paid_on=D(2026, 11, 3))
    for entered, lesson_id, day in ((D(2026, 11, 9), "s2", "2026-11-10"), (D(2026, 11, 11), "s4", "2026-11-12"), (D(2026, 11, 12), "s5", "2026-11-13")):
        fixed_today(entered)
        r = owner(world).post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": day, "lessonId": lesson_id, "status": "cancelled", "records": {}, "cancellationReason": "Преподаватель заболел", "cancellationKind": "centre"})
        assert r.status_code == 200, r.text
    fixed_today(D(2026, 11, 24))
    took, page = timed(world, bucket="debtors")                                  # every account owes: 600 000 - 300 000 - the deductions
    assert page["total"] == N
    line = f"PERF rows={N} with three cancelled lessons on every account: {took:.2f}s"
    print(line)
    import os
    if os.environ.get("PAYTAILS_PERF_FILE"):
        open(os.environ["PAYTAILS_PERF_FILE"], "a", encoding="utf-8").write(line + "\n")
    assert took < 60


@pytest.mark.load          # an ABSOLUTE bound of time / memory: out of the general run (``-m "not load"``), see the head of the file
def test_a_list_of_300_rows_where_a_third_of_the_students_left_and_came_back(world, fixed_today):
    # PAY-TAILS Б11.9 п. 5: every closed stay is an event of the account (one more world when there is a forgiveness): 300 accounts, a payment on every one, a third of them LEFT the group on 10.11 and were
    # taken back on 17.11 (two stays); the list of the debtors read on 24.11.
    from tests.test_payments_service_pg import pay

    g = world_om(world, fixed_today, today=D(2026, 11, 3))
    g.max_students = None
    world.db.commit()
    ids = [fresh_student(world, f"Ученик{i:03d}") for i in range(N)]
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/bulk", params={"mode": "add"}, json={"student_ids": [str(s.id) for s in ids]})
    assert r.status_code == 200 and r.json()["added"] == N, r.text[:300]
    for s in ids:
        pay(world, s, g, amount=300_000, paid_on=D(2026, 11, 3))
    fixed_today(D(2026, 11, 10))
    for s in ids[::3]:
        assert owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={}).status_code == 200
    fixed_today(D(2026, 11, 17))
    for s in ids[::3]:
        add(world, s, group=g, mode="add")
    fixed_today(D(2026, 11, 24))
    took, page = timed(world, bucket="debtors")
    assert page["total"] == N
    line = f"PERF rows={N} where a third of the students left and came back: {took:.2f}s"
    print(line)
    import os
    if os.environ.get("PAYTAILS_PERF_FILE"):
        open(os.environ["PAYTAILS_PERF_FILE"], "a", encoding="utf-8").write(line + "\n")
    assert took < 60


def _centre_of_300_forgiven(world, fixed_today, n: int = N):
    """The setup of the steps of a person: one centre of ``n`` accounts (300; the correctness half takes 30 - the probes judge every account alone, the size is the business of the load test), EVERY with a payment (03.11) and a forgiveness (24.11)."""
    from tests.test_payments_service_pg import mid, pay

    g = world_om(world, fixed_today, today=D(2026, 11, 3))
    g.max_students = None
    world.db.commit()
    ids = [fresh_student(world, f"Ученик{i:03d}") for i in range(n)]
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/bulk", params={"mode": "add"}, json={"student_ids": [str(s.id) for s in ids]})
    assert r.status_code == 200 and r.json()["added"] == n, r.text[:300]
    for s in ids:
        pay(world, s, g, amount=300_000, paid_on=D(2026, 11, 3))
    fixed_today(D(2026, 11, 24))
    for s in ids:
        r = owner(world).post(f"{API}/org/memberships/{mid(world, s, g)}/writeoffs", json={"amount": 50_000, "reason": "болезнь", "effective_on": "2026-11-24"})
        assert r.status_code == 201, r.text


def test_the_nightly_run_with_a_forgiveness_on_every_account_has_no_i6_finding(world, fixed_today):
    """PAY-TAILS Б10 - the CORRECTNESS half (in the general run, FIX1 СФ4): the same night over 30 accounts (the 300 are the load test), EVERY with a payment and a forgiveness: the probes of I-6 find nothing on honest accounts.  No bound of time:
    the cost is the next test (``load``)."""
    from src.auth import money_reconcile as mr

    _centre_of_300_forgiven(world, fixed_today, 30)
    world.db.expire_all()
    assert [f for f in mr.reconcile_org(world.db, world.org.id) if f.invariant == "I-6"] == []


@pytest.mark.load          # an ABSOLUTE bound of time / memory: out of the general run (``-m "not load"``), see the head of the file
def test_the_nightly_run_over_300_accounts_with_a_forgiveness_before_and_after_i6(world, fixed_today, monkeypatch):
    """PAY-TAILS Б10: the COST of the probes of I-6 in the night: the same run over one centre of 300 accounts, EVERY with a payment and a forgiveness, without the probes (as before) and with them.  The numbers are
    printed (``-s``); the test keeps the cost within a loose bound.  (Its correctness half - no I-6 on honest accounts - is the test above, in the general run.)"""
    from src.auth import money_reconcile as mr

    _centre_of_300_forgiven(world, fixed_today)

    def run_once():
        world.db.expire_all()
        start = time.perf_counter()
        mr.reconcile_org(world.db, world.org.id)
        return time.perf_counter() - start

    with monkeypatch.context() as m:
        m.setattr(mr, "check_probes", lambda *a, **k: [])
        before = min(run_once() for _ in range(3))
    after = min(run_once() for _ in range(3))
    line = f"PERF night rows={N} with a forgiveness on every account: before I-6 {before:.2f}s, with I-6 {after:.2f}s"
    print(line)
    import os
    if os.environ.get("PAYTAILS_PERF_FILE"):
        open(os.environ["PAYTAILS_PERF_FILE"], "a", encoding="utf-8").write(line + "\n")
    assert after < 120


QUERIES = {}


def count_queries(w, **params):
    """The number of SQL statements of ONE read of the list (the engine of the test session)."""
    from sqlalchemy import event

    engine = w.db.get_bind()
    n = []

    def on(conn, cursor, statement, parameters, context, executemany):
        n.append(statement)

    w.db.expire_all()
    event.listen(engine, "before_cursor_execute", on)
    try:
        r = owner(w).get(f"{API}/org/payments/status", params={"bucket": "active", "limit": 500, **params})
    finally:
        event.remove(engine, "before_cursor_execute", on)
    assert r.status_code == 200, r.text
    return len(n), r.json()


@pytest.mark.parametrize("rows", [30, 300])
def test_the_number_of_queries_of_the_list_does_not_grow_with_the_pauses_a_leaving_took_off(world, fixed_today, rows):
    # PAY-TAILS Б11.12 п. 2 (lesson 165): «a pause taken off by a leaving» is read from the journal (a line that voids the pause with ``via``) - in the same query as the forms of the pauses, NOT one query per row.
    # A third of the rows: a pause 17 - 30.11 entered on 03.11 and taken off by the leaving of 10.11; a third: the same pause voided by a HUMAN with the words of the leaving; the list is read on 24.11.  The number of
    # statements is the same for 30 and for 300 rows.
    from tests.test_payments_service_pg import pay
    from tests.test_pay_tails_b77_pg import pause_on

    g = world_om(world, fixed_today, today=D(2026, 11, 3))
    g.max_students = None
    world.db.commit()
    ids = [fresh_student(world, f"Ученик{i:03d}") for i in range(rows)]
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/bulk", params={"mode": "add"}, json={"student_ids": [str(s.id) for s in ids]})
    assert r.status_code == 200 and r.json()["added"] == rows, r.text[:300]
    pauses = {}
    for k, s in enumerate(ids):
        pay(world, s, g, amount=300_000, paid_on=D(2026, 11, 3))
        if k % 3 != 2:
            pauses[k] = pause_on(world, s, g, "2026-11-17", "2026-11-30")
    fixed_today(D(2026, 11, 8))
    for k, s in enumerate(ids):
        if k % 3 == 1:
            assert owner(world).post(f"{API}/org/pauses/{pauses[k]}/void", json={"reason": "ученик ушёл из группы"}).status_code == 200
    fixed_today(D(2026, 11, 10))
    for k, s in enumerate(ids):
        if k % 3 == 0:
            assert owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={}).status_code == 200
    fixed_today(D(2026, 11, 24))
    count, page = count_queries(world, bucket="debtors")
    assert page["total"] > 0
    line = f"PERF queries rows={rows}: {count}"
    print(line)
    import os
    if os.environ.get("PAYTAILS_PERF_FILE"):
        open(os.environ["PAYTAILS_PERF_FILE"], "a", encoding="utf-8").write(line + "\n")
    QUERIES[rows] = count
    if len(QUERIES) == 2:
        assert QUERIES[30] == QUERIES[300], QUERIES

"""ALGO-79 stage 2 (C1b, PostgreSQL): the result of the shared calculation is KEPT while nothing is written (the token of the generations says so) and never for a reader who has just written.

Redis is a double (``FakeRedis``; the suite never reaches a real one: ``conftest``); two «processes» are two coalescers, each with a counter of its own, over one Redis double.  The routes are called through HTTP, every
write is a payment through the route (the hook raises the counters, as in the product).  Every number is the number of calculations of the centre (``_centre_result`` is counted), never a pause."""
from __future__ import annotations

import gc
import threading
import types

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from src.auth import payment_status as ps
from src.auth import payments_index as pi
from src.auth import payments_router as router_module
from src.auth.payments_service import PaymentService
from src.core import ledger_generation as lg
from src.core import redis_client
from src.core.config import get_settings
from tests.ledger_redis_helpers import BrokenRedis, shared_redis  # noqa: F401  (fixtures)
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_generation_pg import SUMMARY, _centre, day  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, owner

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
STATUS = f"{API}/org/payments/status"
WAIT = 20.0


@pytest.fixture(autouse=True)
def shared_on(monkeypatch):
    monkeypatch.setenv("PAYMENTS_INDEX", "1")
    monkeypatch.setattr(pi, "STORE_TTL_SECONDS", 15.0)          # (the suite sets the old cache to 0)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def co(monkeypatch, shared_redis):
    """A fresh store with the REAL token of the process (``lg.read_full_token`` over the Redis double)."""
    fresh = pi.CentreCoalescer()
    monkeypatch.setattr(pi, "COALESCER", fresh)
    return fresh


@pytest.fixture
def calls(monkeypatch):
    seen = []
    real = PaymentService._centre_result

    def counted(self, org_id, *rest):
        seen.append(org_id)
        return real(self, org_id, *rest)

    monkeypatch.setattr(PaymentService, "_centre_result", counted)
    return seen


def pay(w, m, amount=100_000):
    r = owner(w).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": amount, "paid_on": "2026-10-21", "method": "cash"})
    assert r.status_code == 201, r.text


def debt(w, **params):
    r = owner(w).get(SUMMARY, params=params)
    assert r.status_code == 200, r.text
    return r.json()["debt_total"]


def test_one_reader_without_writes_makes_one_calculation_and_a_write_makes_the_next_one(world, co, day, calls):
    """The summary, «Должники», «К оплате», a second page, the summary again: ONE calculation; after a payment the next request works the centre out again and sees it."""
    m = _centre(world)
    c = owner(world)
    first = c.get(SUMMARY).json()
    answers = [c.get(f"{STATUS}?bucket=debtors").json(), c.get(f"{STATUS}?bucket=to_pay").json(), c.get(f"{STATUS}?bucket=debtors&limit=1&offset=1").json(), c.get(SUMMARY).json()]
    assert len(calls) == 1 and co.served_from_store == 4
    assert answers[3] == first and answers[0]["total"] == first["debtors"] >= 1
    again = [c.get(f"{STATUS}?bucket=debtors").json(), c.get(f"{STATUS}?bucket=advance&limit=500").json()]
    assert again[0] == answers[0] and len(calls) == 1             # what a reader got is the same for the next one: the kept objects are not changed by a request
    pay(world, m)
    after = c.get(SUMMARY).json()
    assert len(calls) == 2 and after["debt_total"] == first["debt_total"] - 100_000
    assert c.get(SUMMARY).json() == after and len(calls) == 2


def test_fresh_one_always_calculates_after_the_arrival_of_the_request(world, co, day, calls):
    _centre(world)
    c = owner(world)
    c.get(SUMMARY)
    assert c.get(SUMMARY).status_code == 200 and len(calls) == 1
    assert c.get(SUMMARY + "?fresh=1").status_code == 200 and len(calls) == 2
    assert c.get(f"{STATUS}?bucket=debtors&fresh=1").status_code == 200 and len(calls) == 3
    assert c.get(STATUS + "?bucket=debtors").status_code == 200 and len(calls) == 3      # the calculation of the fresh reader is kept for the others


def test_a_write_that_no_counter_knows_is_seen_by_the_fresh_reader_and_only_by_him(world, co, day, calls, monkeypatch):
    """The other process saved a payment and its raise in Redis was lost: the kept result is good for the plain reader for the time of the store (accepted), never for the reader who wrote."""
    m = _centre(world)
    c = owner(world)
    before = debt(world)
    with monkeypatch.context() as quiet:
        quiet.setattr(lg, "local_bump", lambda *a, **k: None)
        quiet.setattr(lg, "bump", lambda *a, **k: None)
        pay(world, m)
    assert debt(world) == before, "the lag of the time of the store is gone (the test lost its point)"
    assert debt(world, fresh=1) == before - 100_000
    assert debt(world) == before - 100_000 and len(calls) == 2    # his calculation is kept: the others see the write too


def test_a_failed_raise_in_redis_does_not_hide_the_write_from_its_own_process(world, co, day, calls, monkeypatch):
    m = _centre(world)
    before = debt(world)
    monkeypatch.setattr(lg, "bump", lambda *a, **k: None)         # the raise in Redis is lost; the counter of the process went up first
    pay(world, m)
    assert debt(world) == before - 100_000 and len(calls) == 2


def test_redis_that_cannot_raise_but_can_be_read_does_not_hide_the_write_either(world, co, day, calls, monkeypatch, shared_redis):
    class CannotRaise:
        def pipeline(self, *a, **k):
            import redis

            raise redis.ConnectionError("the raise fails (test)")

    m = _centre(world)
    before = debt(world)
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: CannotRaise())
    pay(world, m)
    assert debt(world) == before - 100_000 and len(calls) == 2


def test_two_processes_one_redis_a_write_of_one_is_seen_by_the_other(world, shared_redis, day, calls, monkeypatch):
    """Two coalescers = two processes (each with a counter of its own, one Redis): the one that did NOT see the write (nothing local) learns it from Redis."""
    m = _centre(world)
    org = str(world.org.id)
    procs = []
    for _ in range(2):
        local = lg.LocalGenerations()
        procs.append(pi.CentreCoalescer(token_reader=lambda o, local=local: lg.read_full_token(o, ps.business_today().isoformat(), local=local)))
    a, b = procs

    def read(co):
        monkeypatch.setattr(pi, "COALESCER", co)
        return debt(world)

    before = read(a)
    assert read(b) == before and len(calls) == 2 and read(a) == before and read(b) == before and len(calls) == 2
    pay(world, m)                                                  # the hook of THIS test process raised Redis (and the general local counter that no coalescer here reads)
    assert read(a) == before - 100_000 and read(b) == before - 100_000 and len(calls) == 4
    assert read(a) == read(b) == before - 100_000 and len(calls) == 4
    assert org in a.kept_orgs and org in b.kept_orgs


def test_redis_stopped_the_answers_are_right_nothing_is_kept(world, co, day, calls, monkeypatch):
    m = _centre(world)
    right = debt(world)
    co.clear_store()
    monkeypatch.setattr(redis_client, "get_redis", lambda: BrokenRedis())
    assert debt(world) == right and debt(world) == right and len(calls) == 3      # one calculation per request (the first one above was kept; the store was cleared)
    assert co.kept_orgs == [] and co.served_from_store == 0
    pay(world, m)
    assert debt(world) == right - 100_000


def test_the_setting_of_the_time_of_the_store_off_keeps_nothing(world, co, day, calls, monkeypatch):
    _centre(world)
    monkeypatch.setattr(pi, "STORE_TTL_SECONDS", 0)
    debt(world), debt(world)
    assert len(calls) == 2 and co.kept_orgs == []


def test_the_midnight_of_tashkent_drops_the_kept_result(world, co, day, calls, monkeypatch):
    from datetime import date

    _centre(world)
    c = owner(world)
    assert c.get(SUMMARY).json()["as_of"] == "2026-10-21" and c.get(SUMMARY).json()["as_of"] == "2026-10-21" and len(calls) == 1
    monkeypatch.setattr(ps, "business_today", lambda tz=None: date(2026, 10, 22))
    assert c.get(SUMMARY).json()["as_of"] == "2026-10-22" and len(calls) == 2


def test_what_is_kept_holds_plain_values_only(world, co, day):
    """No ORM object, session, loader or pydantic row in the store: bytes, numbers, strings (the pydantic summary is the one object of the centre)."""
    from sqlalchemy.orm.state import InstanceState

    from src.auth import ledger_service as ls
    from src.auth.payments_schemas import MembershipPaymentRow

    _centre(world)
    assert debt(world) >= 0 and co.kept_orgs
    seen, stack, bad, rows = set(), [co._kept], [], 0
    while stack:
        obj = stack.pop()
        if id(obj) in seen:
            continue
        seen.add(id(obj))
        if isinstance(obj, MembershipPaymentRow):
            rows += 1
        if isinstance(obj, (Session, ls.LedgerLoader, InstanceState)) or str(getattr(type(obj), "__module__", "")).startswith("src.models"):
            bad.append(type(obj).__name__)
            continue
        stack.extend(r for r in gc.get_referents(obj) if not isinstance(r, (type, types.ModuleType, types.FunctionType, types.BuiltinFunctionType, types.MethodType)))
    assert not bad and rows == 0, (bad, rows)


def test_the_waiting_readers_of_the_route_hold_no_connection(world, co, day, monkeypatch):
    """Through the ROUTE (not the service): a reader that has an open transaction when he comes (the check of the rights read something) gives the connection back before he waits for the leader."""
    _centre(world)
    org = str(world.org.id)
    gate, reached, joined, box, lock = threading.Event(), threading.Event(), threading.Event(), {"n": 0}, threading.Lock()

    def stand():
        reached.set()
        assert gate.wait(WAIT)

    def count():
        with lock:
            box["n"] += 1
            if box["n"] >= 9:
                joined.set()

    co.points["before_token"], co.points["joined"] = stand, count
    from starlette.requests import Request

    def reader():
        with Session(bind=world.db.get_bind(), autoflush=False) as s:
            s.execute(text("select 1"))                      # an open transaction: a connection is held
            assert s.in_transaction()
            router_module.payments_summary(Request({"type": "http", "headers": [], "state": {}}), True, {"org_id": org}, s)

    baseline = world.db.get_bind().pool.checkedout()
    threads = [threading.Thread(target=reader, daemon=True) for _ in range(10)]
    threads[0].start()
    assert reached.wait(WAIT)
    for t in threads[1:]:
        t.start()
    assert joined.wait(WAIT)
    assert world.db.get_bind().pool.checkedout() == baseline, "a waiting reader holds a connection"
    gate.set()
    for t in threads:
        t.join(WAIT)
        assert not t.is_alive()


def test_the_route_gives_fresh_and_the_arrival_of_the_request_to_the_shared_calculation(world, co, day, monkeypatch):
    """``fresh=1`` of the query and the arrival the queue layer wrote into the scope reach the coalescer (the wait is counted from the arrival; the reader after his own write skips the kept result)."""
    from starlette.requests import Request

    _centre(world)
    org = str(world.org.id)
    seen = []
    real = pi.CentreCoalescer.get

    def spy(self, org_id, compute, *, fresh=False, arrived_at=None):
        seen.append((fresh, arrived_at))
        return real(self, org_id, compute, fresh=fresh, arrived_at=arrived_at)

    monkeypatch.setattr(pi.CentreCoalescer, "get", spy)
    state = {"arrived_at": 123.5}
    request = Request({"type": "http", "headers": [], "state": state})
    with Session(bind=world.db.get_bind(), autoflush=False) as s:
        router_module.payments_summary(request, True, {"org_id": org}, s)
        router_module.payments_summary(request, False, {"org_id": org}, s)
    assert seen == [(True, 123.5), (False, 123.5)]
    assert owner(world).get(SUMMARY + "?fresh=1").status_code == 200 and seen[-1][0] is True and seen[-1][1] is None      # no queue layer in the test client: no arrival, the wait starts at the call


def test_flag_off_nothing_is_kept_and_the_shared_calculation_is_not_used(world, co, day, calls, monkeypatch):
    """``PAYMENTS_INDEX=0``: the old way, as before ALGO-79 - the routes do not touch the coalescer or the store even when the time of the store is on."""
    _centre(world)
    monkeypatch.setenv("PAYMENTS_INDEX", "0")
    get_settings.cache_clear()
    c = owner(world)
    assert c.get(SUMMARY).status_code == 200 and c.get(f"{STATUS}?bucket=debtors").status_code == 200
    assert co.calculations == 0 and co.kept_orgs == [] and co.served_from_store == 0
    assert len(calls) == 0                                         # (the old way does not go through the calculation of the shared result)

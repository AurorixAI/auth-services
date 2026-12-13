"""READY-1 Б 4.1 (PostgreSQL): the summary cache is EXACT and works in two processes.

The cache keeps the generations of the centre and of the whole platform (counters in Redis) read BEFORE the calculation; an entry is good only while they are the same.  A counter
grows only after the commit of the OUTER transaction (``after_commit`` also fires when a SAVEPOINT closes); the centres to forget are collected in ``session.info``: a rolled back
SAVEPOINT does not erase them, a rolled back outer transaction does, with no increase.  Redis is a double (``FakeRedis``); the two-process test and the stopped Redis use a real container
(``r1b41-...``)."""
from __future__ import annotations

import logging
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import false, insert, select, update
from sqlalchemy.orm import Session

from src.auth import business_clock as bc
from src.auth import payment_status as ps
from src.auth import payments_service as svc
from src.auth.payments_service import PaymentService
from src.core import ledger_generation as lg
from src.models.auth import Group, OrgDayOff, StudentPaymentFile, User

from tests.ledger_redis_helpers import BrokenRedis, FakeRedis, generations, old_way, shared_redis  # noqa: F401  (fixtures)
from tests.pg_world import give_group_price, make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, D, membership, owner, settings_block, stay
from tests.test_pay2_perf_concurrency_pg import count_statements

pytestmark = [needs_pg, pytest.mark.time_limit(300), pytest.mark.usefixtures("old_way")]      # ALGO-79 C1a: this file is about the cache of the old way (the shared calculation keeps nothing: ``test_payments_index_pg``)
SUMMARY = f"{API}/org/payments/summary"


def _centre(w):
    settings_block(w, accounting_start_date="2026-09-01")
    give_group_price(w.db, w.group, 500_000, valid_from=D(2026, 1, 1))
    m = membership(w)
    stay(w, m, D(2026, 9, 15))
    return m


def _sess(w):
    return Session(bind=w.db.get_bind(), autoflush=False)


@pytest.fixture
def day(monkeypatch):
    monkeypatch.setattr(ps, "business_today", lambda tz=None: D(2026, 10, 21))


# ------------------------------------------------------------------------------------ the exact moment of the reset

def test_a_reader_between_the_savepoint_and_the_commit_does_not_keep_the_old_summary(world, shared_redis, day, monkeypatch):
    m = _centre(world)
    c = owner(world)
    before = PaymentService(world.db).summary(str(world.org.id)).model_dump(mode="json")        # no cache: nothing is cached before the reader below
    real = PaymentService._add_with_receipt
    seen = {}

    def add_then_a_reader_asks(self, org_id, build):
        payment = real(self, org_id, build)                      # the SAVEPOINT of the payment is closed here, the outer transaction is not committed yet
        with _sess(world) as reader:
            seen["old"] = PaymentService(reader).summary(str(org_id), use_cache=True).debt_total      # a parallel reader caches the OLD state now
        return payment

    monkeypatch.setattr(PaymentService, "_add_with_receipt", add_then_a_reader_asks)
    assert c.post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 100_000, "paid_on": "2026-10-21", "method": "cash"}).status_code == 201
    assert seen["old"] == before["debt_total"]
    assert c.get(SUMMARY).json()["debt_total"] == before["debt_total"] - 100_000


def test_a_rolled_back_savepoint_after_an_earlier_write_still_resets(world, shared_redis):
    org = str(world.org.id)
    with _sess(world) as s:
        s.get(Group, world.group.id).name = "Новое имя"
        s.flush()
        sp = s.begin_nested()
        s.get(Group, world.group.id).description = "x"
        s.flush()
        sp.rollback()                                            # the marks of the earlier write stay
        s.commit()
    assert generations(shared_redis, org) == (1, 0)


def test_a_rolled_back_outer_transaction_does_not_raise_the_generation(world, shared_redis):
    org = str(world.org.id)
    with _sess(world) as s:
        s.get(Group, world.group.id).name = "Откат"
        s.flush()
        s.rollback()
        s.commit()                                               # nothing left to write
    assert generations(shared_redis, org) == (0, 0)


def test_closing_a_savepoint_does_not_raise_it_and_the_commit_raises_it_once(world, shared_redis):
    org = str(world.org.id)
    with _sess(world) as s:
        with s.begin_nested():
            s.get(Group, world.group.id).name = "В точке"
        assert generations(shared_redis, org) == (0, 0)          # the SAVEPOINT closed, the data is not saved yet
        s.commit()
    assert generations(shared_redis, org) == (1, 0)


def test_other_centre_is_not_touched(world, shared_redis):
    with _sess(world) as s:
        s.get(Group, world.group.id).name = "Свой центр"
        s.commit()
    assert generations(shared_redis, str(world.other_org.id)) == (0, 0)


def test_a_login_alone_does_not_raise_the_general_generation_but_a_name_does(world, shared_redis):
    with _sess(world) as s:
        u = s.get(User, world.teacher.id)
        u.last_login_at, u.login_count = datetime.now(timezone.utc), 5
        s.commit()
    assert generations(shared_redis, str(world.org.id)) == (0, 0)
    with _sess(world) as s:
        s.get(User, world.teacher.id).first_name = "Другое"
        s.commit()
    assert generations(shared_redis, str(world.org.id)) == (0, 1)


@pytest.mark.parametrize("how", ["insert_from_select", "bulk_update", "bulk_delete"])
def test_a_write_past_the_flush_raises_the_general_generation(world, shared_redis, how):
    with _sess(world) as s:
        if how == "insert_from_select":
            s.execute(insert(StudentPaymentFile).from_select(["id"], select(StudentPaymentFile.id).where(false())))
        elif how == "bulk_update":
            s.execute(update(Group).where(false()).values(name="x"))
        else:
            s.query(StudentPaymentFile).filter(false()).delete(synchronize_session=False)
        s.commit()
    assert generations(shared_redis, str(world.org.id)) == (0, 1)


def test_the_test_clock_moves_the_general_generation(world, shared_redis, monkeypatch):
    monkeypatch.setattr(bc, "TEST_CLOCK_MODE", True)
    monkeypatch.setattr(bc, "_read_offset", lambda: 0)

    class _R:
        def set(self, *a):
            return True

    monkeypatch.setattr(bc, "_redis", lambda: _R())
    bc.set_offset(60)
    assert generations(shared_redis, str(world.org.id)) == (0, 1)


# ------------------------------------------------------------------------------------ the cache itself

def test_the_cache_serves_until_a_write_and_only_for_the_summary_endpoint(world, shared_redis, day):
    m = _centre(world)
    c = owner(world)
    first, n = count_statements(world, lambda: c.get(SUMMARY).json())
    again, n_again = count_statements(world, lambda: c.get(SUMMARY).json())
    assert again == first and n_again < n
    # the default of the service is the calculation with no cache
    _, n_plain = count_statements(world, lambda: PaymentService(world.db).summary(str(world.org.id)))
    assert n_plain > n_again
    assert c.post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 100_000, "paid_on": "2026-10-21", "method": "cash"}).status_code == 201
    assert c.get(SUMMARY).json()["debt_total"] == first["debt_total"] - 100_000


def test_midnight_in_tashkent_drops_the_cache(world, shared_redis):
    _centre(world)
    c = owner(world)
    try:
        bc.set_clock(lambda: datetime(2026, 10, 21, 18, 59, 30, tzinfo=timezone.utc))      # 23:59:30 in Tashkent
        first = c.get(SUMMARY).json()
        _, n_cached = count_statements(world, lambda: c.get(SUMMARY).json())
        bc.set_clock(lambda: datetime(2026, 10, 21, 19, 0, 5, tzinfo=timezone.utc))        # 00:00:05 of the next day
        after, n_new = count_statements(world, lambda: c.get(SUMMARY).json())
    finally:
        bc.set_clock(None)
    assert first["as_of"] == "2026-10-21" and after["as_of"] == "2026-10-22"
    assert n_new > n_cached


def test_a_day_off_of_the_centre_changes_the_summary_at_once(world, shared_redis, day):
    _centre(world)
    c = owner(world)
    c.get(SUMMARY)
    _, cached = count_statements(world, lambda: c.get(SUMMARY).json())
    made = c.post(f"{API}/org/days-off", json={"dateFrom": "2026-10-20", "dateTo": "2026-10-20", "reason": "Праздник"})
    assert made.status_code in (200, 201), made.text
    assert world.db.query(OrgDayOff).filter_by(org_id=world.org.id).count() >= 1
    assert generations(shared_redis, str(world.org.id))[0] >= 1
    fresh, n = count_statements(world, lambda: c.get(SUMMARY).json())
    assert n > cached                                           # not the cache of 15 s: recalculated
    assert fresh == PaymentService(world.db).summary(str(world.org.id)).model_dump(mode="json")


def test_redis_down_means_no_cache_and_one_warning(world, monkeypatch, caplog):
    from src.core import redis_client

    _centre(world)
    svc._SUMMARY_CACHE.clear()
    monkeypatch.setattr(svc, "SUMMARY_TTL_SECONDS", 30.0)
    monkeypatch.setattr(redis_client, "get_redis", lambda: BrokenRedis())
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: BrokenRedis())
    c = owner(world)
    lg.reset_for_tests()                                         # the writes of the set-up above had their warning already
    with caplog.at_level(logging.WARNING):
        c.get(SUMMARY)
        _, n1 = count_statements(world, lambda: c.get(SUMMARY).json())
        _, n2 = count_statements(world, lambda: c.get(SUMMARY).json())
        c.get(SUMMARY)
    assert n1 > 3 and n2 > 3 and svc._SUMMARY_CACHE == {}
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "ledger" in r.getMessage().lower()]
    assert len(warnings) == 1, [r.getMessage() for r in warnings]


def test_a_failing_counter_after_the_commit_never_raises_and_clears_the_local_cache(world, shared_redis, day, monkeypatch, caplog):
    m = _centre(world)
    c = owner(world)
    c.get(SUMMARY)
    assert svc._SUMMARY_CACHE
    from src.core import redis_client

    monkeypatch.setattr(redis_client, "get_redis", lambda: BrokenRedis())
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: BrokenRedis())
    with caplog.at_level(logging.WARNING):
        r = c.post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 100_000, "paid_on": "2026-10-21", "method": "cash"})
    assert r.status_code == 201                                  # the payment is saved, the answer is not a 500
    assert svc._SUMMARY_CACHE == {}
    assert any(rec.levelno >= logging.WARNING and "ledger" in rec.getMessage() for rec in caplog.records)


# ------------------------------------------------------------------------------------ two processes (a real Redis)

@pytest.fixture
def real_redis(monkeypatch):
    """A throwaway Redis container ``r1b41-<id>``, stopped by its name at the end."""
    if not shutil.which("docker"):
        pytest.skip("no docker on this machine: the two-process test needs a real Redis container")
    name = f"r1b41-{uuid.uuid4().hex[:8]}"
    out = subprocess.run(["docker", "run", "-d", "--name", name, "-p", "127.0.0.1::6379", "redis:7-alpine"], capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        pytest.skip(f"cannot start the Redis container: {out.stderr[-200:]}")
    try:
        port = subprocess.run(["docker", "port", name, "6379/tcp"], capture_output=True, text=True, timeout=30).stdout.split(":")[-1].strip()
        import redis

        from src.core import redis_client

        client = redis.Redis(host="127.0.0.1", port=int(port), decode_responses=True, socket_connect_timeout=0.5, socket_timeout=0.5)
        for _ in range(60):
            try:
                client.ping()
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        else:
            pytest.fail("the Redis container did not answer in 30 s")
        monkeypatch.setattr(redis_client, "get_redis", lambda: client)
        monkeypatch.setattr(redis_client, "get_redis_direct", lambda: client)
        monkeypatch.setattr(svc, "SUMMARY_TTL_SECONDS", 30.0)
        yield SimpleClient(client, name)
    finally:
        subprocess.run(["docker", "rm", "-fv", name], capture_output=True, timeout=60)


class SimpleClient:
    def __init__(self, client, name):
        self.client, self.name = client, name


def test_a_write_in_process_a_is_seen_by_the_summary_of_process_b_at_once(world, real_redis, day):
    """Two processes = two memories (the dicts of the cache are theirs) and ONE Redis.  B asks and caches; A writes; B's very next ask is the new one."""
    m = _centre(world)
    c = owner(world)
    cache_a, cache_b = {}, {}
    org = str(world.org.id)

    def as_process(cache, fn):
        old = svc._SUMMARY_CACHE
        svc._SUMMARY_CACHE = cache
        try:
            return fn()
        finally:
            svc._SUMMARY_CACHE = old

    ask = lambda: PaymentService(world.db).summary(org, use_cache=True)          # noqa: E731
    first_b = as_process(cache_b, ask)
    assert cache_b and not cache_a
    again_b, n = count_statements(world, lambda: as_process(cache_b, ask))
    assert again_b is first_b and n == 0                                          # B serves from ITS memory
    r = as_process(cache_a, lambda: c.post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 100_000, "paid_on": "2026-10-21", "method": "cash"}))
    assert r.status_code == 201
    assert as_process(cache_b, ask).debt_total == first_b.debt_total - 100_000


@pytest.mark.time_limit(240)
def test_redis_stopped_for_real_means_no_cache_and_one_warning(world, real_redis, day, caplog):
    _centre(world)
    c = owner(world)
    c.get(SUMMARY)
    subprocess.run(["docker", "stop", "-t", "1", real_redis.name], capture_output=True, timeout=60)
    from src.core import redis_client

    redis_client.reset_for_tests()
    lg.reset_for_tests()
    with caplog.at_level(logging.WARNING):
        for _ in range(4):
            r = c.get(SUMMARY)
            assert r.status_code == 200
    mine = [rec for rec in caplog.records if rec.levelno == logging.WARNING and "ledger" in rec.getMessage().lower()]
    assert len(mine) == 1, [rec.getMessage() for rec in mine]

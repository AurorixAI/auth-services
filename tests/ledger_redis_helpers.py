"""READY-1 Б 4.1: a Redis double for the tests of the generations of the ledger (the suite never reaches a real Redis: ``conftest`` puts ``get_redis -> None``).
``FakeRedis`` keeps the counters in a dict; ``BrokenRedis`` answers every call with a connection error (Redis down)."""
from __future__ import annotations

import pytest


class _Pipe:
    def __init__(self, owner):
        self.owner, self.todo = owner, []

    def incr(self, key):
        self.todo.append(key)
        return self

    def execute(self):
        return [self.owner.incr(k) for k in self.todo]


class FakeRedis:
    def __init__(self):
        self.store = {}

    def incr(self, key):
        self.store[key] = int(self.store.get(key, 0)) + 1
        return self.store[key]

    def get(self, key):
        return None if key not in self.store else str(self.store[key])

    def mget(self, keys):
        return [self.get(k) for k in keys]

    def pipeline(self, transaction=True):
        return _Pipe(self)


class BrokenRedis:
    def _boom(self, *a, **k):
        import redis

        raise redis.ConnectionError("redis is down (test)")

    incr = get = mget = pipeline = _boom


@pytest.fixture
def shared_redis(monkeypatch):
    """A working counter store for the test; the local caches of the process start empty."""
    from src.auth import payments_service as svc
    from src.core import redis_client

    from src.core import ledger_generation

    ledger_generation.reset_for_tests()          # the set-up of the world raised counters while there was no store: those kept raises (and the pause) are not this test's
    fake = FakeRedis()
    monkeypatch.setattr(redis_client, "get_redis", lambda: fake)
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: fake)
    monkeypatch.setattr(svc, "SUMMARY_TTL_SECONDS", 30.0)
    monkeypatch.setattr(svc, "OPENINGS_SUMMARY_TTL_SECONDS", 30.0)
    svc._SUMMARY_CACHE.clear()
    svc._OPENINGS_SUMMARY_CACHE.clear()
    yield fake
    svc._SUMMARY_CACHE.clear()
    svc._OPENINGS_SUMMARY_CACHE.clear()


def generations(fake, org_id):
    """``(generation of the centre, the general one)`` as the counters hold them now."""
    from src.core import ledger_generation as lg

    return int(fake.get(lg.org_key(org_id)) or 0), int(fake.get(lg.all_key()) or 0)


@pytest.fixture
def old_way(monkeypatch):
    """ALGO-79 C1a: the flag ``PAYMENTS_INDEX`` is OFF - the routes of «Оплаты» take the old way (every reader works the centre out himself; the summary has its cache under the generations).
    For the tests that are ABOUT that way: the cache of the summary, the light path of the tab «Все», the reference of the new one."""
    from src.core.config import get_settings

    monkeypatch.setenv("PAYMENTS_INDEX", "0")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()

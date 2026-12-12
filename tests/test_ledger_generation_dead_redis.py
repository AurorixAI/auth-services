"""READY1-FIX-B 12.3 (addition): with a really dead Redis ``bump`` does not pay the timeout of the client (0.5 s) on EVERY write.

After a failed direct attempt the next direct attempts are made not oftener than once in ``DIRECT_RETRY_SECONDS`` (2 s, per process); in between ``bump`` goes the failure way at once
(the local caches are cleared, the ERROR is written once a minute).  Redis alive again -> within 2 s the counter grows again."""
from __future__ import annotations

import logging
import time

import pytest

from src.core import ledger_generation as lg
from src.core import redis_client

pytestmark = pytest.mark.time_limit(60)


class DeadRedis:
    """A client whose every call costs the connect timeout and fails (a stopped Redis)."""

    def __init__(self, cost: float = 0.5) -> None:
        self.cost = cost
        self.attempts = 0

    def pipeline(self, transaction=False):
        return self

    def incr(self, key):
        return self

    def execute(self):
        self.attempts += 1
        time.sleep(self.cost)
        raise ConnectionError("redis is dead")


class LiveRedis:
    def __init__(self) -> None:
        self.counters: dict = {}
        self._queue: list = []

    def pipeline(self, transaction=False):
        return self

    def incr(self, key):
        self._queue.append(key)
        return self

    def execute(self):
        for key in self._queue:
            self.counters[key] = self.counters.get(key, 0) + 1
        self._queue = []


@pytest.fixture
def clock(monkeypatch):
    """The clock of ``ledger_generation`` is a list the test moves (the sleeps of the dead client are real, the 2 s pauses are not waited for)."""
    now = [1000.0]
    monkeypatch.setattr(lg, "_now", lambda: now[0], raising=False)
    return now


def test_twenty_writes_with_a_dead_redis_cost_one_timeout_not_twenty(monkeypatch, clock, caplog):
    dead = DeadRedis(cost=0.5)
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: dead)
    cleared = []
    monkeypatch.setattr(lg, "_local_caches", [])         # this test's hook only, gone with the test
    lg.register_local_cache(lambda: cleared.append(1))
    started = time.monotonic()
    with caplog.at_level(logging.ERROR, logger=lg.__name__):
        for _ in range(20):
            lg.bump(["org-1"])
    spent = time.monotonic() - started
    assert dead.attempts == 1, dead.attempts
    assert spent < 1.0 + 0.5, spent                       # one timeout of 0.5 s, the other 19 writes at once ("not more than ~1 s above the usual")
    assert len(cleared) == 20                             # every write clears the cache of THIS process
    assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1     # ERROR once a minute, not on every write
    clock[0] += 61
    lg.bump(["org-1"]) if False else None


def test_a_second_attempt_comes_after_two_seconds_and_the_error_again_after_a_minute(monkeypatch, clock, caplog):
    dead = DeadRedis(cost=0.0)
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: dead)
    with caplog.at_level(logging.ERROR, logger=lg.__name__):
        lg.bump(["o"])
        clock[0] += 1.9
        lg.bump(["o"])
        assert dead.attempts == 1
        clock[0] += 0.2                                   # 2.1 s after the failure
        lg.bump(["o"])
        assert dead.attempts == 2
        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(errors) == 1                           # still the same minute
        clock[0] += 61
        lg.bump(["o"])
        clock[0] += 2.1
        lg.bump(["o"])
        assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 2


def test_redis_alive_again_the_counter_grows_within_two_seconds(monkeypatch, clock):
    holder = {"client": DeadRedis(cost=0.0)}
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: holder["client"])
    lg.bump(["org-1"])
    live = LiveRedis()
    holder["client"] = live                               # Redis is back
    lg.bump(["org-1"])
    assert live.counters == {}                            # inside the pause: no attempt yet
    clock[0] += 2.0
    lg.bump(["org-1"], general=True)
    assert live.counters == {lg.org_key("org-1"): 1, lg.all_key(): 1}
    lg.bump(["org-1"])                                    # a success clears the pause: the next write goes straight through
    assert live.counters[lg.org_key("org-1")] == 2


def test_a_live_redis_is_never_throttled(monkeypatch, clock):
    live = LiveRedis()
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: live)
    for _ in range(20):
        lg.bump(["org-1"])
    assert live.counters[lg.org_key("org-1")] == 20

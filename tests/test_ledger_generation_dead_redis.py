"""READY1-FIX-B 12.3 (addition): with a really dead Redis ``bump`` does not pay the timeout of the client (0.5 s) on EVERY write.

After a failed direct attempt the next direct attempts are made not oftener than once in ``DIRECT_RETRY_SECONDS`` (2 s, per process); in between ``bump`` goes the failure way at once
(the local caches are cleared, one WARNING an interval; the skipped raises are kept and sent with the next success).  Redis alive again -> within 2 s the counter grows again."""
from __future__ import annotations

import logging
import time

import pytest

from src.core import ledger_generation as lg
from src.core import redis_client
from src.core.redis_client import get_redis_direct as REAL_DIRECT      # the autouse fixture of conftest replaces the module attribute with None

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
    with caplog.at_level(logging.WARNING, logger=lg.__name__):
        for _ in range(20):
            lg.bump(["org-1"])
    spent = time.monotonic() - started
    assert dead.attempts == 1, dead.attempts
    assert spent < 1.0 + 0.5, spent                       # one timeout of 0.5 s, the other 19 writes at once ("not more than ~1 s above the usual")
    assert len(cleared) == 20                             # every write clears the cache of THIS process
    assert len([r for r in caplog.records if r.levelno == logging.WARNING and 'ledger' in r.getMessage()]) == 1     # one line an interval, not on every write


def test_a_second_attempt_comes_after_two_seconds_and_the_error_again_after_a_minute(monkeypatch, clock, caplog):
    dead = DeadRedis(cost=0.0)
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: dead)
    with caplog.at_level(logging.WARNING, logger=lg.__name__):
        lg.bump(["o"])
        clock[0] += 1.9
        lg.bump(["o"])
        assert dead.attempts == 1
        clock[0] += 0.2                                   # 2.1 s after the failure
        lg.bump(["o"])
        assert dead.attempts == 2
        errors = [r for r in caplog.records if r.levelno == logging.WARNING and 'ledger' in r.getMessage()]
        assert len(errors) == 1                           # still the same minute
        clock[0] += 61
        lg.bump(["o"])
        clock[0] += 2.1
        lg.bump(["o"])
        assert len([r for r in caplog.records if r.levelno == logging.WARNING and 'ledger' in r.getMessage()]) == 2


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


def test_the_raises_that_were_skipped_are_sent_with_the_next_success_of_any_centre(monkeypatch, clock):
    holder = {"client": DeadRedis(cost=0.0)}
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: holder["client"])
    lg.bump(["org-a"])                                    # fails
    lg.bump(["org-b"], general=True)                      # skipped inside the pause
    lg.bump(["org-c"])                                    # skipped
    live = LiveRedis()
    holder["client"] = live
    clock[0] += 2.1
    lg.bump(["org-d"])                                    # the next success carries the others
    assert live.counters == {lg.org_key(o): 1 for o in ("org-a", "org-b", "org-c", "org-d")} | {lg.all_key(): 1}
    lg.bump(["org-d"])
    assert live.counters[lg.org_key("org-d")] == 2 and live.counters[lg.org_key("org-a")] == 1 and live.counters[lg.all_key()] == 1     # nothing is sent twice


# ------------------------------------------------------------------ the real client of redis-py: no retries, 0.3 s

def _silent_server():
    """A socket that accepts the connection (the kernel does) and never answers: a Redis whose packets are lost - the read timeout of the client ends the call."""
    import socket

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(64)
    return srv


def _real_client_for(monkeypatch, url):
    from src.core.config import get_settings

    monkeypatch.setattr(get_settings(), "redis_url", url)          # restored by the monkeypatch; the cached settings are not rebuilt
    monkeypatch.setattr(redis_client, "get_redis_direct", REAL_DIRECT)
    redis_client.reset_for_tests()


def test_the_client_of_the_counters_has_no_retries_and_short_timeouts_and_is_not_the_shared_one(monkeypatch):
    _real_client_for(monkeypatch, "redis://127.0.0.1:1/0")
    try:
        direct = REAL_DIRECT()
        kwargs = direct.connection_pool.connection_kwargs
        assert kwargs["socket_timeout"] == 0.3 and kwargs["socket_connect_timeout"] == 0.3
        assert direct.get_retry().get_retries() == 0
        assert direct is not redis_client._make_client() and redis_client._make_client().connection_pool.connection_kwargs["socket_timeout"] == 0.5     # the shared one is as it was
    finally:
        redis_client.reset_for_tests()


@pytest.mark.parametrize("silent", [False, True])
def test_a_really_dead_redis_one_failed_attempt_is_short_and_twenty_writes_are_not_twenty_attempts(monkeypatch, caplog, silent):
    srv = _silent_server() if silent else None
    port = srv.getsockname()[1] if silent else 1                       # a closed port refuses at once; the silent one answers nothing
    _real_client_for(monkeypatch, f"redis://127.0.0.1:{port}/0")
    try:
        started = time.monotonic()
        lg.bump(["org-1"])
        one = time.monotonic() - started
        started = time.monotonic()
        with caplog.at_level(logging.WARNING, logger=lg.__name__):
            for _ in range(20):
                lg.bump(["org-1"])
        twenty = time.monotonic() - started
        print(f"failed attempt silent={silent}: {one:.3f} s; 20 writes after it: {twenty:.3f} s")
        assert one < 0.8 and twenty < 1.5, (one, twenty)
        assert len([r for r in caplog.records if r.levelno == logging.WARNING and "ledger" in r.getMessage()]) <= 1
        assert lg._pending_orgs == {"org-1"}
    finally:
        if srv:
            srv.close()
        redis_client.reset_for_tests()

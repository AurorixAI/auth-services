"""READY1-FIX-B 12.3 (mini-check): the SHARED Redis client makes ONE retry without a pause (not the 10 retries of redis-py): a dead Redis costs the first call about 1 s at most,
and the next calls within RETRY_AFTER_FAILURE_SECONDS cost nothing (the «down» mark)."""
from __future__ import annotations

import socket
import time
import types

import pytest

from src.core import redis_client
from src.core.redis_client import get_redis as REAL_GET_REDIS      # the autouse fixture of conftest replaces the module attribute with None

pytestmark = pytest.mark.time_limit(30)

LIMIT = 1.2


def _free_closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def point_at(monkeypatch):
    from src.core import config

    def go(url: str):
        redis_client.reset_for_tests()
        monkeypatch.setattr(redis_client, "get_redis", REAL_GET_REDIS)
        monkeypatch.setattr(config, "get_settings", lambda: types.SimpleNamespace(redis_url=url))

    yield go
    redis_client.reset_for_tests()


def _first_call_then_second(expected_error=Exception):
    client = REAL_GET_REDIS()
    assert client is not None
    started = time.monotonic()
    with pytest.raises(expected_error) as caught:
        client.get("k")
    first = time.monotonic() - started
    redis_client.mark_down(caught.value)
    started = time.monotonic()
    again = REAL_GET_REDIS()
    second = time.monotonic() - started
    return first, again, second


def test_closed_port_first_call_is_quick_then_the_client_is_absent(point_at):
    point_at(f"redis://127.0.0.1:{_free_closed_port()}/0")
    first, again, second = _first_call_then_second()
    assert first < LIMIT, first
    assert again is None and second < 0.05, (again, second)


def test_silent_socket_first_call_is_quick_then_the_client_is_absent(point_at):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)                       # accepts in the kernel, never answers
    try:
        point_at(f"redis://127.0.0.1:{srv.getsockname()[1]}/0")
        first, again, second = _first_call_then_second()
    finally:
        srv.close()
    assert first < LIMIT, first
    assert again is None and second < 0.05, (again, second)


def test_the_shared_client_is_set_to_exactly_one_retry_without_a_pause(point_at):
    """The behaviour must not depend on the default of the installed redis-py (older versions retried 10 times with pauses): the retry is set explicitly."""
    from redis.backoff import NoBackoff

    point_at("redis://127.0.0.1:1/0")
    retry = REAL_GET_REDIS().get_retry()
    assert retry is not None and retry._retries == 1 and isinstance(retry._backoff, NoBackoff)


def test_a_failed_dev_code_write_warns_once_a_minute(monkeypatch, caplog):
    import logging

    from src.auth import dev_router

    class Broken:
        def set(self, *a, **k):
            raise ConnectionError("down")

    monkeypatch.setattr(redis_client, "get_redis", lambda: Broken())
    monkeypatch.setattr(dev_router, "_last_memory_only_warning", float("-inf"))
    with caplog.at_level(logging.WARNING, logger=dev_router.__name__):
        dev_router.remember_code("a@b.kz", "111")
        dev_router.remember_code("c@d.kz", "222")
    lines = [r for r in caplog.records if "only in the memory" in r.getMessage()]
    assert len(lines) == 1
    assert dev_router._DEV_CODES["a@b.kz"] == "111"

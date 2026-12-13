"""ALGO-79 C2: the heavy reads of «Оплаты» (summary, status) have a queue of their own, taken BEFORE the general one (``src/core/overload.py``).

Pure ASGI, no database.  The inner application holds a request until the test lets it go (an ``asyncio.Event``); «a request waits in a queue» is read from the queue itself, never from a pause."""
from __future__ import annotations

import asyncio
import json
import logging

import pytest

from src.core import overload
from src.core.config import Settings, get_settings
from src.core.overload import ConcurrencyFuse

pytestmark = pytest.mark.time_limit(60)
SUMMARY = "/api/v1/auth/org/payments/summary"
STATUS = "/api/v1/auth/org/payments/status"
WRITE = "/api/v1/auth/org/payments"
LIGHT_READ = "/api/v1/auth/org/payments/income"


class Held:
    """The inner application: every request is counted, then held until ``release`` (or ``open_all``)."""

    def __init__(self, fail=False):
        self.entered, self.inside, self.max_inside, self.fail = [], 0, 0, fail
        self.gate = asyncio.Event()
        self.arrived = asyncio.Event()

    async def __call__(self, scope, receive, send):
        await receive()
        self.entered.append((scope["method"], scope["path"]))
        self.inside += 1
        self.max_inside = max(self.max_inside, self.inside)
        self.arrived.set()
        try:
            await self.gate.wait()
            if self.fail:
                raise RuntimeError("boom")
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})
        finally:
            self.inside -= 1


async def call(app, path, method="GET", hang_up=None):
    """One request: ``(status, headers, body)``; ``hang_up`` (an Event) plays a client that hangs up once it is set."""
    sent, messages = [], [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive():
        if messages:
            return messages.pop(0)
        if hang_up is None:
            await asyncio.Event().wait()
        await hang_up.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    await app({"type": "http", "method": method, "path": path, "headers": [], "query_string": b""}, receive, send)
    start = next((m for m in sent if m["type"] == "http.response.start"), None)
    return (start["status"] if start else None, {k.decode(): v.decode() for k, v in (start["headers"] if start else [])}, b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body"))


async def until(condition, what):
    """Let the loop run until ``condition()``: a bounded number of turns, never a fixed pause."""
    for _ in range(20000):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError(f"never became true: {what}")


def fuse_of(inner, limit=6, heavy=2, wait=3.0, heavy_wait=0.3):
    return ConcurrencyFuse(inner, settings=lambda: (limit, wait), heavy=lambda: (heavy, heavy_wait))


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 30))


def test_with_every_heavy_place_taken_a_write_passes_at_once_and_the_next_heavy_read_gets_a_503():
    inner = Held()
    fuse = fuse_of(inner, limit=6, heavy=2, heavy_wait=0.2)

    async def go():
        first, second = asyncio.create_task(call(fuse, SUMMARY)), asyncio.create_task(call(fuse, STATUS))
        await until(lambda: len(inner.entered) == 2, "two heavy reads inside")
        write = asyncio.create_task(call(fuse, WRITE, "POST"))
        await until(lambda: len(inner.entered) == 3, "the write is inside while both heavy places are taken")
        third = await call(fuse, SUMMARY)                       # the 11th: waits its own queue (0.2 s), then the fast 503
        assert third[0] == 503 and third[1]["retry-after"] == "2" and json.loads(third[2])["code"] == "server_busy"
        assert len(inner.entered) == 3, "the refused heavy read never entered the route"
        inner.gate.set()
        return [r[0] for r in await asyncio.gather(first, second, write)]

    assert run(go()) == [200, 200, 200]
    assert inner.max_inside == 3


def test_a_heavy_read_that_waits_holds_no_place_of_the_general_gate():
    """L=3, H=1: while the second heavy read waits in its own queue, the two other general places are free for writes (waiting INSIDE the strict general queue would hold them behind it)."""
    inner = Held()
    fuse = fuse_of(inner, limit=3, heavy=1, heavy_wait=20.0)

    async def go():
        first = asyncio.create_task(call(fuse, SUMMARY))
        await until(lambda: len(inner.entered) == 1, "first heavy read inside")
        second = asyncio.create_task(call(fuse, STATUS))
        await until(lambda: len(fuse._heavy_gate.waiters) == 1, "second heavy read in the heavy queue")
        assert fuse._gate.active == 1, "the waiting heavy read took a place of the general gate"
        writes = [asyncio.create_task(call(fuse, WRITE, "POST")), asyncio.create_task(call(fuse, LIGHT_READ))]
        await until(lambda: len(inner.entered) == 3, "two light requests are inside while the heavy read waits")
        assert len(fuse._heavy_gate.waiters) == 1
        inner.gate.set()
        return [r[0] for r in await asyncio.gather(first, second, *writes)]

    assert run(go()) == [200] * 4
    assert [e for e in inner.entered if e[1] in (SUMMARY, STATUS)] == [("GET", SUMMARY), ("GET", STATUS)]      # the one who waited longest goes next


def test_only_get_of_the_two_paths_is_heavy():
    inner = Held()
    fuse = fuse_of(inner, limit=8, heavy=1, heavy_wait=0.05)

    async def go():
        held = asyncio.create_task(call(fuse, SUMMARY))
        await until(lambda: len(inner.entered) == 1, "heavy read inside")
        others = [asyncio.create_task(call(fuse, SUMMARY, "POST")), asyncio.create_task(call(fuse, SUMMARY + "/x")), asyncio.create_task(call(fuse, LIGHT_READ)), asyncio.create_task(call(fuse, "/api/v1/org/payments/summary"))]
        await until(lambda: len(inner.entered) == 5, "POST of the path, other paths: not limited")
        inner.gate.set()
        return [r[0] for r in await asyncio.gather(held, *others)]

    assert run(go()) == [200] * 5


def test_the_heavy_place_goes_back_when_the_general_queue_refuses_or_the_route_fails():
    inner = Held()
    fuse = fuse_of(inner, limit=1, heavy=1, wait=0.1)

    async def go():
        holder = asyncio.create_task(call(fuse, WRITE, "POST"))
        await until(lambda: len(inner.entered) == 1, "the only general place is taken")
        refused = await call(fuse, SUMMARY)                      # gets the heavy place, waits 0.1 s for the general one, gets a 503
        assert refused[0] == 503
        assert fuse._heavy_gate.active == 0, "the heavy place was not given back after the refusal of the general queue"
        inner.gate.set()
        assert (await holder)[0] == 200
        failing = Held(fail=True)
        failing.gate.set()
        broken = ConcurrencyFuse(failing, settings=lambda: (1, 0.1), heavy=lambda: (1, 0.1))
        with pytest.raises(RuntimeError):
            await call(broken, STATUS)
        assert broken._heavy_gate.active == 0 and broken._gate.active == 0
        return True

    assert run(go())


def test_a_client_that_hangs_up_in_the_heavy_queue_takes_no_place_and_is_not_run():
    inner = Held()
    fuse = fuse_of(inner, limit=6, heavy=1, heavy_wait=20.0)

    async def go():
        first = asyncio.create_task(call(fuse, SUMMARY))
        await until(lambda: len(inner.entered) == 1, "first heavy read inside")
        gone = asyncio.Event()
        quitter = asyncio.create_task(call(fuse, STATUS, hang_up=gone))
        await until(lambda: len(fuse._heavy_gate.waiters) == 1, "second heavy read waits")
        gone.set()
        status = (await quitter)[0]
        assert status == 503 and not fuse._heavy_gate.waiters and fuse._heavy_gate.active == 1
        inner.gate.set()
        assert (await first)[0] == 200
        assert fuse._heavy_gate.active == 0 and len(inner.entered) == 1

    run(go())


def test_the_heavy_limit_is_off_when_the_whole_fuse_is_off(monkeypatch):
    monkeypatch.setenv("HTTP_CONCURRENCY_LIMIT", "0")
    get_settings.cache_clear()
    try:
        assert overload.heavy_settings()[0] == 0
    finally:
        get_settings.cache_clear()
    inner = Held()
    inner.gate.set()
    off = ConcurrencyFuse(inner, settings=lambda: (0, 3.0), heavy=lambda: (1, 0.1))

    async def two():
        return await asyncio.gather(call(off, SUMMARY), call(off, SUMMARY))

    assert [r[0] for r in run(two())] == [200, 200]


def test_the_defaults_and_the_rule_of_the_start(caplog):
    s = Settings()
    assert (s.http_heavy_read_limit, s.http_heavy_queue_wait_seconds) == (10, 12.0)
    assert overload.rule_violation(s.http_concurrency_limit, s.thread_pool_size, s.db_pool_size + s.db_max_overflow, s.http_heavy_read_limit) is None
    text = overload.rule_violation(16, 40, 38, 13)
    assert text and "heavy reads H=13" in text and "L-4=12" in text
    assert overload.rule_violation(0, 40, 38, 99) is None                      # the whole fuse is off: nothing to check
    assert overload.rule_violation(16, 40, 38, 12) is None                     # exactly L-4 is allowed


def test_a_broken_heavy_limit_is_a_warning_at_the_start(monkeypatch, caplog):
    monkeypatch.setenv("HTTP_HEAVY_READ_LIMIT", "14")
    get_settings.cache_clear()
    try:
        with caplog.at_level(logging.WARNING, logger="src.core.overload"):
            text = overload.warn_if_rule_broken()
        assert text and "heavy reads" in text
    finally:
        get_settings.cache_clear()

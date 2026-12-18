"""AUTH-GATE Г2 / Г6: the fuse of concurrent requests (``src/core/overload.py``) as a pure ASGI middleware, without a database.

An inner application that takes time stands behind the fuse; the requests are made with the raw ASGI interface (so a client that hangs up can be played exactly).
"""
import asyncio
import json
import logging
import time

import pytest

pytestmark = pytest.mark.time_limit(120)  # a hang is a failure with a name (tests/hang_guard.py)

from src.core import overload
from src.core.overload import ConcurrencyFuse


def make_scope(path="/api/v1/x", method="GET"):
    return {"type": "http", "method": method, "path": path, "headers": [], "query_string": b""}


class Probe:
    """The inner application: counts who is inside at the same time, sleeps, answers 200 (``chunks`` > 1 streams the body)."""

    def __init__(self, delay=0.05, chunks=1, fail=False):
        self.delay, self.chunks, self.fail = delay, chunks, fail
        self.inside = self.max_inside = self.entered = 0
        self.bodies = []

    async def __call__(self, scope, receive, send):
        self.entered += 1
        delay = 0 if scope["path"].startswith("/health") else self.delay
        self.inside += 1
        self.max_inside = max(self.max_inside, self.inside)
        try:
            body = b""
            while True:
                message = await receive()
                body += message.get("body", b"")
                if not message.get("more_body"):
                    break
            self.bodies.append(body)
            if self.fail:
                raise RuntimeError("boom")
            await send({"type": "http.response.start", "status": 200, "headers": []})
            for index in range(self.chunks):
                await asyncio.sleep(delay / self.chunks)
                await send({"type": "http.response.body", "body": b"x", "more_body": index < self.chunks - 1})
        finally:
            self.inside -= 1


async def call(app, path="/api/v1/x", body=b"", hang_up_after=None):
    """One request; returns ``(status, headers, body, seconds)`` (``status`` None when nothing was sent)."""
    sent, started = [], time.perf_counter()
    messages = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive():
        if messages:
            return messages.pop(0)
        if hang_up_after is None:
            await asyncio.sleep(3600)
        await asyncio.sleep(hang_up_after)
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    await app(make_scope(path), receive, send)
    start = next((m for m in sent if m["type"] == "http.response.start"), None)
    return (
        start["status"] if start else None,
        {k.decode(): v.decode() for k, v in (start["headers"] if start else [])},
        b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body"),
        time.perf_counter() - started,
    )


def fuse_of(inner, limit, wait):
    return ConcurrencyFuse(inner, settings=lambda: (limit, wait))


def run(coro):
    return asyncio.run(coro)


def test_never_more_than_L_requests_in_work():
    inner = Probe(delay=0.05)
    fuse = fuse_of(inner, 3, 5)

    async def go():
        return await asyncio.gather(*[call(fuse) for _ in range(12)])

    results = run(go())
    assert [r[0] for r in results] == [200] * 12
    assert inner.max_inside == 3


def test_the_wait_ends_with_a_fast_503_in_the_accepted_form():
    inner = Probe(delay=1.0)
    fuse = fuse_of(inner, 1, 0.2)

    async def go():
        return await asyncio.gather(call(fuse), call(fuse), call(fuse))

    first, second, third = run(go())
    assert first[0] == 200
    for refused in (second, third):
        status, headers, body, seconds = refused
        assert status == 503 and headers["retry-after"] == "2"
        assert json.loads(body) == {"detail": overload.BUSY_TEXT, "code": "server_busy", "nothing_written": True}      # S-Y 56.5: refused BEFORE the route: nothing was written
        assert 0.15 <= seconds < 1.8, seconds                      # after W (0.2 s), not after 30 s; the upper bound is x3 for a loaded machine
    assert inner.entered == 1                                       # the refused ones never entered the route


def test_a_place_freed_inside_the_wait_goes_to_the_one_who_waited_longest():
    order = []

    class Ordered:
        async def __call__(self, scope, receive, send):
            await receive()
            order.append(scope["path"])
            await asyncio.sleep(0.05)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

    fuse = fuse_of(Ordered(), 1, 5)

    async def go():
        tasks = []
        for index in range(5):
            tasks.append(asyncio.create_task(call(fuse, path=f"/r{index}")))
            await asyncio.sleep(0.005)
        return await asyncio.gather(*tasks)

    assert [r[0] for r in run(go())] == [200] * 5
    assert order == [f"/r{i}" for i in range(5)]


def test_a_client_that_hangs_up_in_the_queue_takes_no_place_and_is_not_run():
    inner = Probe(delay=1.5)                                        # the holder works 1.5 s: a hung-up request that waited for it would take >= 1.4 s
    fuse = fuse_of(inner, 1, 5)

    async def go():
        holder = asyncio.create_task(call(fuse))
        await asyncio.sleep(0.05)
        gone = await call(fuse, hang_up_after=0.1)                  # hangs up after 0.1 s of waiting
        waiting_before = len(fuse._gate.waiters)
        active_before = fuse._gate.active
        third_started = time.perf_counter()
        third = await call(fuse)                                    # the real next one: gets the place as soon as the holder is done
        return gone, waiting_before, active_before, await holder, third, time.perf_counter() - third_started

    gone, waiting_before, active_before, holder, third, third_seconds = run(go())
    assert gone[3] < 0.9, gone[3]                                   # left the queue when it hung up, did not wait for the holder
    assert (waiting_before, active_before) == (0, 1)               # only the holder has a place; the one who left has none
    assert holder[0] == 200 and third[0] == 200
    assert inner.entered == 2                                       # the holder and the third; the one who hung up never ran
    assert fuse._gate.active == 0 and not fuse._gate.waiters


def test_a_request_that_entered_is_never_cut_by_the_fuse():
    """It takes longer than W and streams its body in pieces: it is finished in full (the fuse refuses only BEFORE the route)."""
    inner = Probe(delay=0.6, chunks=3)
    fuse = fuse_of(inner, 1, 0.1)

    async def go():
        return await asyncio.gather(call(fuse), call(fuse))

    first, second = run(go())
    assert first[0] == 200 and first[2] == b"xxx"
    assert second[0] == 503


def test_the_body_read_while_waiting_reaches_the_route():
    inner = Probe(delay=0.2)
    fuse = fuse_of(inner, 1, 5)

    async def go():
        return await asyncio.gather(call(fuse, body=b"first"), call(fuse, body=b"second"))

    results = run(go())
    assert [r[0] for r in results] == [200, 200]
    assert sorted(inner.bodies) == [b"first", b"second"]


def test_health_probes_are_outside_the_fuse_when_it_is_full():
    inner = Probe(delay=2.0)                                        # the holder works 2 s: a probe that waited for the place would take as long
    fuse = fuse_of(inner, 1, 5)

    async def go():
        holder = asyncio.create_task(call(fuse))
        await asyncio.sleep(0.05)
        probes = [await call(fuse, path=p) for p in ("/health/live", "/health", "/health/ready")]
        return probes, await holder

    probes, _ = run(go())
    assert [p[0] for p in probes] == [200, 200, 200]
    assert max(p[3] for p in probes) < 0.9


def test_a_place_is_freed_when_the_route_fails():
    inner = Probe(delay=0, fail=True)
    fuse = fuse_of(inner, 1, 1)

    async def go():
        for _ in range(3):
            with pytest.raises(RuntimeError):
                await call(fuse)
        return fuse._gate.active

    assert run(go()) == 0


def test_limit_zero_switches_the_fuse_off():
    inner = Probe(delay=0.05)
    fuse = fuse_of(inner, 0, 1)

    async def go():
        return await asyncio.gather(*[call(fuse) for _ in range(30)])

    assert [r[0] for r in run(go())] == [200] * 30
    assert inner.max_inside == 30


def test_other_scopes_pass():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    fuse = fuse_of(inner, 1, 1)
    run(fuse({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


# ---------------------------------------------------------------------------------------------------------------- the rule and the log
def test_the_rule_L_less_than_T_and_2L_plus_6_within_C():
    assert overload.rule_violation(24, 40, 60) is None             # the numbers of production: 24 < 40, 2*24+6 = 54 <= 60
    assert overload.rule_violation(0, 3, 1) is None                # the fuse is off: nothing to keep
    assert "thread pool" in overload.rule_violation(40, 40, 200)
    assert "connection pool" in overload.rule_violation(24, 40, 53)
    assert overload.rule_violation(24, 40, 54) is None
    both = overload.rule_violation(50, 40, 60)
    assert "thread pool" in both and "connection pool" in both


def test_a_broken_rule_is_a_warning_at_the_start_not_a_refusal(monkeypatch, caplog):
    from src.core.config import get_settings

    monkeypatch.setenv("HTTP_CONCURRENCY_LIMIT", "24")
    monkeypatch.setenv("DB_POOL_SIZE", "2")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "0")
    get_settings.cache_clear()
    try:
        with caplog.at_level(logging.WARNING, logger="src.core.overload"):
            text = overload.warn_if_rule_broken()                  # does not raise
        assert text and "connection pool" in text
        assert any("overload rule broken" in r.message for r in caplog.records)
    finally:
        get_settings.cache_clear()


def test_the_defaults_keep_the_rule():
    from src.core.config import Settings

    s = Settings()
    assert (s.http_concurrency_limit, s.http_queue_wait_seconds) == (16, 3.0)
    assert (s.db_pool_size, s.db_max_overflow, s.db_pool_timeout, s.thread_pool_size) == (10, 28, 5.0, 40)
    assert overload.rule_violation(s.http_concurrency_limit, s.thread_pool_size, s.db_pool_size + s.db_max_overflow) is None


def test_one_line_of_the_log_with_counts_and_nothing_else(monkeypatch, caplog):
    """Г6 / Р2-10: waits, refusals, hang-ups and the longest queue since the last line - one warning per report time, no addresses, names or tokens."""
    monkeypatch.setattr(overload, "REPORT_SECONDS", 0.3)
    overload.STATS.waited = overload.STATS.refused = overload.STATS.dropped = overload.STATS.max_queue = 0
    inner = Probe(delay=0.5)
    fuse = fuse_of(inner, 1, 0.1)

    async def go():
        await asyncio.gather(call(fuse), call(fuse), call(fuse))
        await asyncio.sleep(0.5)                                   # the report fires 0.3 s after the first event

    with caplog.at_level(logging.WARNING, logger="src.core.overload"):
        run(go())
    lines = [r.message for r in caplog.records if "request fuse" in r.message]
    assert len(lines) == 1, lines
    assert "waited for a place 2" in lines[0] and "refused with 503 2" in lines[0] and "longest queue 2" in lines[0]
    assert "/api" not in lines[0] and "127.0.0.1" not in lines[0]
    assert (overload.STATS.waited, overload.STATS.refused) == (0, 0)  # counted from zero again


def test_a_quiet_server_writes_nothing(caplog):
    overload.STATS.waited = overload.STATS.refused = overload.STATS.dropped = overload.STATS.max_queue = 0
    inner = Probe(delay=0.01)
    fuse = fuse_of(inner, 5, 1)

    async def go():
        await asyncio.gather(*[call(fuse) for _ in range(5)])

    with caplog.at_level(logging.WARNING, logger="src.core.overload"):
        run(go())
        overload.STATS.flush()
    assert [r for r in caplog.records if "request fuse" in r.message] == []


# ---- ALGO-72 А6: a burst of session refreshes against the fuse (a measure with a virtual clock; no change of the code) ---------------------------------------------------------------
class VirtualLoop(asyncio.SelectorEventLoop):
    """An event loop whose clock is the test's own: when nothing is ready it jumps to the next timer instead of waiting, so «3 seconds of waiting» take no time and the result is exact."""

    def __init__(self):
        super().__init__()
        self._virtual_now = 0.0

    def time(self):
        return self._virtual_now

    def _run_once(self):
        if not self._ready and self._scheduled:
            self._virtual_now = max(self._virtual_now, self._scheduled[0]._when)
        super()._run_once()


def run_virtual(coro):
    loop = VirtualLoop()
    try:
        return loop.run_until_complete(coro), loop.time()
    finally:
        loop.close()


REFRESH_SECONDS = 0.0056     # ONE real measure on PostgreSQL (ALGO-72, 14.12): the median of 120 refreshes of a session (claim + rotate + commit) through the whole application: 5.6 ms (5.4-5.7 in three runs of 40)
PLACES, WAIT = 16, 3.0       # config.py: http_concurrency_limit, http_queue_wait_seconds


def test_a_burst_of_150_refreshes_is_all_served_never_more_than_16_in_work():
    """150 «at once» (a school opens in the morning), the real time of one refresh: 150 / 16 = 9.375 -> 10 turns, the last ends at 10 * 5.6 ms = 56 ms, far inside the 3 s of waiting: no 503."""
    inner = Probe(delay=REFRESH_SECONDS)
    fuse = fuse_of(inner, PLACES, WAIT)

    async def go():
        return await asyncio.gather(*[call(fuse, path="/api/v1/auth/refresh") for _ in range(150)])

    results, ended = run_virtual(go())
    assert [r[0] for r in results] == [200] * 150
    assert inner.max_inside == PLACES and inner.entered == 150
    assert ended == pytest.approx(10 * REFRESH_SECONDS, abs=1e-9)


def test_the_border_a_refresh_that_takes_so_long_that_150_do_not_fit_in_3_seconds_gives_exactly_the_counted_number_of_503():
    """By hand: t = 0.4 s, L = 16, W = 3 s. The places go at 0, 0.4, 0.8 ... 2.8 s (8 turns; the 9th would be at 3.2 s > 3 s): 8 * 16 = 128 served, 150 - 128 = 22 get 503 after exactly 3 s.
    The formula: served = L * (floor(W / t) + 1) = 16 * (7 + 1) = 128; the border of «all served» is N * t / L > W (150 * 0.4 / 16 = 3.75 > 3)."""
    inner = Probe(delay=0.4)
    fuse = fuse_of(inner, PLACES, WAIT)

    async def go():
        return await asyncio.gather(*[call(fuse, path="/api/v1/auth/refresh") for _ in range(150)])

    results, ended = run_virtual(go())
    statuses = [r[0] for r in results]
    assert statuses.count(200) == 128 and statuses.count(503) == 22 and inner.entered == 128
    assert inner.max_inside == PLACES
    assert ended == pytest.approx(3.2, abs=1e-6)                    # the last turn works until 3.2 s; the refused ones were answered at 3.0 s

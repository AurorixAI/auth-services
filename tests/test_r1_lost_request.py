"""READY-1 A-6 (blocker B3): a request that waited for a place in the fuse must never stay without an answer.

Cause (artifacts/analysis/READY1_LOST_REQUEST.md): ``RequestIDMiddleware`` used to be a ``BaseHTTPMiddleware`` OUTSIDE the fuse; its ``receive`` opens an anyio task group and
cancels it itself, so the cancel of the queue watcher (``_stop`` in ``src/core/overload.py``) could merge with the anyio cancel and be swallowed: the watcher went on into a
second ``receive()``, ``_stop`` waited for the hang-up of the client, the place stayed taken, and the route ran for a dead connection.

The earlier fuse tests use a home-made ``receive`` on bare asyncio, so the hole was not seen. Here the chain is the real one: (i) exact, by the iteration of the loop, through the real
``RequestIDMiddleware`` -> ``ConcurrencyFuse``; (ii) end to end, the real application (the middleware of ``main_v2``) on a real uvicorn socket (asyncio and uvloop).
"""
import asyncio
import logging
import os
import socket
import time

import pytest

pytestmark = pytest.mark.time_limit(180)  # a hang is a failure with a name (tests/hang_guard.py)

os.environ.setdefault("SECRET_KEY", "test-secret-key-must-be-at-least-32-chars-ok")
os.environ.setdefault("APP_ENV", "testing")
os.environ.setdefault("DATABASE_URL", "postgresql://algo:algo@localhost:5432/algo_test")

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from src.core.middleware import RequestIDMiddleware
from src.core.overload import ConcurrencyFuse

try:
    import uvloop
except ImportError:                                       # the Mac venv may lack it; the Linux image of the build has it (like the container)
    uvloop = None


# ---------------------------------------------------------------------------------------------------------------------------- (i) exact, by the loop iteration
def uvicorn_like_receive(body: bytes = b""):
    """The first message is ready at once; after that ``receive`` waits for the hang-up (``http.disconnect``) - as the ``receive`` of uvicorn does."""
    first = [{"type": "http.request", "body": body, "more_body": False}]
    hang_up = asyncio.Event()

    async def receive():
        if first:
            return first.pop()
        await hang_up.wait()
        return {"type": "http.disconnect"}

    return receive, hang_up


async def asgi_call(app, path, method="GET", body=b"", receive=None):
    sent = []

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path, "raw_path": path.encode(), "query_string": b"",
             "headers": [(b"host", b"t")], "scheme": "http", "server": ("t", 80), "client": ("c", 1), "root_path": ""}
    await app(scope, receive or uvicorn_like_receive(body)[0], send)
    start = next((m for m in sent if m["type"] == "http.response.start"), None)
    return (start["status"] if start else None), b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


async def _echo(request: Request):
    body = await request.body()
    return PlainTextResponse(str(len(body)))


def make_chain(k: int, queued: asyncio.Event):
    """RequestIDMiddleware -> ConcurrencyFuse(limit=1, wait=3) -> route. ``/hold`` is the holder: it frees the place ``k`` loop iterations after the other request is created (the other one reaches the queue in the first iterations, so a small ``k`` frees the place while it is only being queued)."""
    inner = Starlette(routes=[Route("/echo", _echo, methods=["GET", "POST"])])

    async def routes(scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/hold":
            await queued.wait()
            for _ in range(k):
                await asyncio.sleep(0)
            await send({"type": "http.response.start", "status": 200, "headers": []})        # bare: the place is freed at once when the holder returns
            await send({"type": "http.response.body", "body": b"held"})
            return
        await inner(scope, receive, send)

    fuse = ConcurrencyFuse(routes, settings=lambda: (1, 3.0))
    return RequestIDMiddleware(fuse), fuse


async def waiter_outcome(k: int, method: str):
    queued = asyncio.Event()
    chain, fuse = make_chain(k, queued)
    body = b"x" * 100 if method == "POST" else b""
    holder_receive, holder_hang_up = uvicorn_like_receive()
    waiter_receive, waiter_hang_up = uvicorn_like_receive(body)
    holder = asyncio.ensure_future(asgi_call(fuse, "/hold", receive=holder_receive))      # the holder goes straight to the fuse: it only has to hold a place
    while fuse._gate is None or fuse._gate.active < 1:
        await asyncio.sleep(0)
    waiter = asyncio.ensure_future(asgi_call(chain, "/echo", method=method, body=body, receive=waiter_receive))
    queued.set()                                          # the holder counts its k iterations from the moment the waiting request is created
    started = time.perf_counter()
    try:
        result = await asyncio.wait_for(asyncio.shield(waiter), timeout=1.0)
    except asyncio.TimeoutError:
        result = None
    seconds = time.perf_counter() - started
    waiter_hang_up.set()                                  # the client of a lost request gives up (nginx, 30 s) - the test does not wait that long
    holder_hang_up.set()
    await asyncio.wait_for(asyncio.gather(holder, waiter, return_exceptions=True), timeout=5)
    return result, seconds, fuse._gate.active


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_a_request_that_waited_for_a_place_is_answered_whenever_the_place_is_freed(method):
    """k = 0..24 iterations of the loop between 'the waiting request is created' and 'the place is freed' (the window is the first iterations of the watcher of the queue): the answer comes
    within 1 s for EVERY k (the body of a POST is not lost)."""
    lost = []
    for k in range(25):
        result, seconds, active = asyncio.run(waiter_outcome(k, method))
        want = (200, b"100" if method == "POST" else b"0")
        if result != want or seconds >= 1.0 or active != 0:
            lost.append((k, result, round(seconds, 2), active))
    assert not lost, f"{method}: k with no answer in 1 s (k, result, seconds, places still taken): {lost}"


# ---------------------------------------------------------------------------------------------------------------------------- (ii) end to end: real uvicorn
BURSTS, PER_BURST, ROUTE_PAUSE = 10, 30, 0.02
QUEUE_WAIT = 3
PROBE = "/__r1_lost_request_probe"


def _free_socket() -> socket.socket:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(256)
    return sock


async def _http(port: int, method: str, timeout: float):
    """One request on its own connection; ``(status, seconds)``; status None = no answer within ``timeout`` (the client hangs up, as nginx does)."""
    started = time.perf_counter()
    body = b"y" * 50 if method == "POST" else b""
    head = f"{method} {PROBE} HTTP/1.1\r\nHost: t\r\nConnection: close\r\nContent-Length: {len(body)}\r\n\r\n".encode()
    writer = None
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout)
        writer.write(head + body)
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout)
        status = int(line.split()[1]) if line else None
        await asyncio.wait_for(reader.read(), timeout)
        return status, time.perf_counter() - started
    except (asyncio.TimeoutError, OSError, ValueError, IndexError):
        return None, time.perf_counter() - started
    finally:
        if writer is not None:
            writer.close()


def test_the_chain_of_the_test_is_the_chain_of_the_application():
    """(ii) uses ``main_v2.app`` itself; the order of the middleware that matter here is pinned, so a change of it is seen."""
    import src.api.internal_router  # noqa: F401  (import order: avoids a pre-existing router cycle)
    from src.api import main_v2

    names = [m.cls.__name__ for m in main_v2.app.user_middleware]           # outermost first
    order = ["PlatformResponseHeaders", "CORSMiddleware", "RequestIDMiddleware", "OriginGuardMiddleware", "UploadSizeLimitMiddleware", "ConcurrencyFuse"]
    assert [n for n in names if n in order] == order


def run_bursts(method: str, loop_kind: str, bursts: int, per_burst: int, pause: float, limit: int = 2, threaded: bool = False):
    """The real application on a real uvicorn socket; ``bursts`` volleys of ``per_burst`` simultaneous requests; ``(answered, refused, silent, slowest seconds, route runs)``: ``refused`` = the honest 503 of the fuse
    (the place was not free within the queue wait), any other status fails at once."""
    import uvicorn

    import src.api.internal_router  # noqa: F401
    from src.api import main_v2
    from src.core.config import get_settings

    loggers = {name: logging.getLogger(name).level for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi")}   # uvicorn sets levels of the shared loggers; no other test may feel it
    saved = {name: os.environ.get(name) for name in ("HTTP_CONCURRENCY_LIMIT", "HTTP_QUEUE_WAIT_SECONDS")}
    os.environ["HTTP_CONCURRENCY_LIMIT"], os.environ["HTTP_QUEUE_WAIT_SECONDS"] = str(limit), str(QUEUE_WAIT)
    get_settings.cache_clear()
    executions = []

    async def probe(request: Request):
        await request.body()
        executions.append(1)
        if threaded:                                      # like the sync routes of the application: every step goes through the thread pool, the loop is busy at odd moments
            await run_in_threadpool(time.sleep, pause)
        else:
            await asyncio.sleep(pause)
        return PlainTextResponse("ok")

    app = main_v2.app
    before = len(app.router.routes)
    app.add_api_route(PROBE, probe, methods=[method])

    async def scenario():
        sock = _free_socket()
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_config=None, log_level=None, access_log=False))
        serving = asyncio.ensure_future(server.serve(sockets=[sock]))
        while not server.started:
            await asyncio.sleep(0.01)
        answered, refused, silent, slowest = 0, 0, 0, 0.0
        try:
            for _ in range(bursts):
                results = await asyncio.gather(*[_http(port, method, 5.0) for _ in range(per_burst)])
                for status, seconds in results:
                    if status == 200:
                        answered += 1
                    elif status == 503:
                        refused += 1
                    else:
                        assert status is None, status
                        silent += 1
                    slowest = max(slowest, seconds)
            await asyncio.sleep(0.5)                      # a route that runs for a hung-up client does it after the client's timeout
        finally:
            server.should_exit = True
            await serving
            sock.close()
        return answered, refused, silent, slowest

    try:
        if loop_kind == "uvloop":
            loop = uvloop.new_event_loop()
            try:
                answered, refused, silent, slowest = loop.run_until_complete(scenario())
            finally:
                loop.close()
        else:
            answered, refused, silent, slowest = asyncio.run(scenario())
    finally:
        del app.router.routes[before:]
        for name, value in saved.items():
            os.environ.pop(name, None) if value is None else os.environ.__setitem__(name, value)
        for name, level in loggers.items():
            logging.getLogger(name).setLevel(level)
        get_settings.cache_clear()
    return answered, refused, silent, slowest, len(executions)


SHAPES = {
    "limit2_30x10_pause20ms": dict(bursts=10, per_burst=30, pause=0.02, limit=2, threaded=False),         # the shape of the spec
    "limit24_40x30_threads_5ms": dict(bursts=30, per_burst=40, pause=0.005, limit=24, threaded=True),     # the shape of the stage volley (L=24, 40 at once, 30 volleys, every step through the thread pool)
}


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("loop_kind", ["asyncio"] + (["uvloop"] if uvloop else []))
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_bursts_on_a_real_uvicorn_are_all_answered_and_the_route_runs_only_for_answered_ones(method, loop_kind, shape):
    cfg = SHAPES[shape]
    answered, refused, silent, slowest, runs = run_bursts(method, loop_kind, **cfg)
    total = cfg["bursts"] * cfg["per_burst"]
    said = f"{method}/{loop_kind}/{shape}: answered {answered} of {total}, refused {refused}, no answer {silent}, slowest {slowest:.1f} s"
    assert silent == 0 and answered + refused == total, said                # the defect of A-6: a request of the queue left WITHOUT an answer - never
    # an honest 503 is an answer too, but only when the machine itself stood still for the whole queue wait (a shared runner of GitHub, 19.12: 8 of 1200 at 3.5 s) and for a few requests only
    assert refused == 0 or (slowest >= QUEUE_WAIT and refused <= total * 0.05), said
    assert slowest < 5.0
    assert runs == answered, f"the route ran {runs} times for {answered} answers 200"

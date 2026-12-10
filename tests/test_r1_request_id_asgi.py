"""READY-1 A-6.2 / A-6.3: ``RequestIDMiddleware`` is a pure ASGI middleware (no ``BaseHTTPMiddleware`` in ``src``), its behaviour is the old one, and ``_stop`` of the fuse never waits without a limit.

The behaviour tests run on the real application (``main_v2.app`` with probe routes, no database) and on the real chain of the fuse; they passed before the rewrite as well (they pin it).
"""
import ast
import asyncio
import logging
import os
import time
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.time_limit(120)  # a hang is a failure with a name (tests/hang_guard.py)

os.environ.setdefault("SECRET_KEY", "test-secret-key-must-be-at-least-32-chars-ok")
os.environ.setdefault("APP_ENV", "testing")
os.environ.setdefault("DATABASE_URL", "postgresql://algo:algo@localhost:5432/algo_test")

import structlog
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response, StreamingResponse

import src.api.internal_router  # noqa: E402,F401  (import order: avoids a pre-existing router cycle)
from src.api import main_v2  # noqa: E402
from src.core import overload  # noqa: E402
from src.core.middleware import RequestIDMiddleware  # noqa: E402
from src.core.overload import ConcurrencyFuse  # noqa: E402

SRC = Path(__file__).resolve().parent.parent / "src"
ECHO = "/__r1_rid"
background_ran = []
bound_in_route = {}


@pytest.fixture(scope="module")
def http():
    app = main_v2.app
    before = len(app.router.routes)

    @app.get(f"{ECHO}/ok")
    def ok(request: Request):
        bound_in_route["log"] = structlog.contextvars.get_contextvars().get("request_id")
        bound_in_route["state"] = request.state.request_id
        return {"request_id": request.state.request_id}

    @app.get(f"{ECHO}/typed/{{number}}")
    def typed(number: int):
        return {"number": number}

    @app.get(f"{ECHO}/boom")
    def boom():
        raise RuntimeError("boom")

    @app.get(f"{ECHO}/own-header")
    def own_header():
        return Response("x", headers={"X-Request-ID": "from-the-route"})

    @app.get(f"{ECHO}/stream")
    def stream():
        return StreamingResponse((f"chunk{i};".encode() for i in range(50)), media_type="text/plain")

    @app.get(f"{ECHO}/file")
    def file():
        return Response(b"\x01\x02\x03" * 1_000_000, media_type="application/octet-stream", headers={"Content-Disposition": 'attachment; filename="r.xlsx"'})

    @app.get(f"{ECHO}/background")
    def background(tasks: BackgroundTasks):
        tasks.add_task(background_ran.append, 1)
        return {"queued": True}

    yield TestClient(app, raise_server_exceptions=False)
    del app.router.routes[before:]


def test_the_request_id_is_in_200_404_422_and_500(http):
    ok, not_found, bad, boom = http.get(f"{ECHO}/ok"), http.get(f"{ECHO}/nothing-here"), http.get(f"{ECHO}/typed/abc"), http.get(f"{ECHO}/boom")
    assert [ok.status_code, not_found.status_code, bad.status_code, boom.status_code] == [200, 404, 422, 500]
    for response in (ok, not_found, bad, boom):
        assert uuid.UUID(response.headers["x-request-id"])
    assert boom.json()["request_id"] == boom.headers["x-request-id"]      # the handler of 500 reads request.state.request_id


def test_a_good_client_id_is_kept_a_bad_one_is_replaced_and_the_route_id_is_not_doubled(http):
    assert http.get(f"{ECHO}/ok", headers={"X-Request-ID": "trace-me-123"}).headers["x-request-id"] == "trace-me-123"
    bad = http.get(f"{ECHO}/ok", headers={"X-Request-ID": "a b;c"}).headers["x-request-id"]
    assert uuid.UUID(bad)
    own = http.get(f"{ECHO}/own-header", headers={"X-Request-ID": "mine-1"})
    assert own.headers.get_list("x-request-id") == ["mine-1"]               # one header, the middleware's, not the route's and not both


def test_the_id_is_bound_in_the_log_context_and_in_the_state_inside_the_route(http):
    response = http.get(f"{ECHO}/ok", headers={"X-Request-ID": "bound-77"})
    assert response.json()["request_id"] == "bound-77"
    assert bound_in_route == {"log": "bound-77", "state": "bound-77"}


def test_streaming_answers_files_and_background_tasks_still_work(http):
    streamed = http.get(f"{ECHO}/stream")
    assert streamed.text == "".join(f"chunk{i};" for i in range(50)) and streamed.headers["x-request-id"]
    file = http.get(f"{ECHO}/file")
    assert len(file.content) == 3_000_000 and "r.xlsx" in file.headers["content-disposition"] and file.headers["x-request-id"]
    before = len(background_ran)
    assert http.get(f"{ECHO}/background").status_code == 200
    assert len(background_ran) == before + 1


def test_the_preflight_of_cors_is_answered_as_before(http):
    origin = main_v2._allowed_origins[0]
    response = http.options(f"{ECHO}/ok", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})
    assert response.status_code == 200 and response.headers["access-control-allow-origin"] == origin


def _call(scope_type="http", path="/x"):
    sent = []

    async def send(message):
        sent.append(message)

    messages = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive():                                      # like uvicorn: the body once, then it waits for a hang-up that does not come
        if messages:
            return messages.pop()
        await asyncio.Event().wait()

    scope = {"type": scope_type, "path": path, "headers": [], "method": "GET", "query_string": b""}
    return scope, receive, send, sent


def test_lifespan_and_websocket_go_through_as_they_are():
    seen = []

    async def inner(scope, receive, send):
        seen.append((scope, receive, send))

    chain = RequestIDMiddleware(inner)
    for kind in ("lifespan", "websocket"):
        scope, receive, send, _ = _call(kind)
        asyncio.run(chain(scope, receive, send))
        assert seen[-1][0] is scope and seen[-1][1] is receive and seen[-1][2] is send and "state" not in scope


def test_the_application_gets_the_receive_of_the_server_as_it_is():
    seen = []

    async def inner(scope, receive, send):
        seen.append(receive)
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    scope, receive, send, sent = _call()
    asyncio.run(RequestIDMiddleware(inner)(scope, receive, send))
    assert seen == [receive]
    assert dict(sent[0]["headers"])[b"x-request-id"] and scope["state"]["request_id"]


def test_the_503_of_the_full_fuse_carries_the_request_id():
    async def inner(scope, receive, send):
        await asyncio.sleep(0.5)
        await PlainTextResponse("ok")(scope, receive, send)

    chain = RequestIDMiddleware(ConcurrencyFuse(inner, settings=lambda: (1, 0.05)))

    async def go():
        first = asyncio.ensure_future(_run(chain))
        await asyncio.sleep(0.05)
        second = await _run(chain, {"X-Request-ID": "full-1"})
        return second, await first

    second, first = asyncio.run(go())
    assert first[0] == 200 and second[0] == 503 and second[1][b"x-request-id"] == b"full-1"


async def _run(app, headers=None):
    scope, receive, send, sent = _call()
    scope["headers"] = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    return start["status"], dict(start["headers"])


def test_there_is_no_base_http_middleware_in_src():
    """Its ``receive`` opens an anyio task group and swallowed the cancel of the fuse's watcher (A-6); ``@app.middleware("http")`` is the same class under another name."""
    found = []
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8", errors="replace"))):
            named = (isinstance(node, ast.Name) and node.id == "BaseHTTPMiddleware") or (isinstance(node, ast.Attribute) and node.attr == "BaseHTTPMiddleware")
            imported = isinstance(node, ast.alias) and node.name.split(".")[-1] == "BaseHTTPMiddleware"
            decorator = (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "middleware"
                         and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == "http")
            if named or imported or decorator:
                found.append(f"{path.relative_to(SRC)}:{node.lineno}")
    assert not found, found


# ---------------------------------------------------------------------------------------------------------------------------- _stop is bounded
def _stubborn(seconds):
    """A task that ignores a cancel for ``seconds`` (a ``receive`` whose cancel scope swallows it)."""
    async def run():
        until = asyncio.get_running_loop().time() + seconds
        while asyncio.get_running_loop().time() < until:
            try:
                await asyncio.sleep(until - asyncio.get_running_loop().time())
            except asyncio.CancelledError:
                pass
        return False
    return asyncio.ensure_future(run())


def test_stop_gives_up_after_the_budget_and_says_it_in_one_line(caplog, monkeypatch):
    monkeypatch.setattr(overload, "STOP_BUDGET_SECONDS", 0.3)

    async def go():
        watcher = _stubborn(1.5)
        await asyncio.sleep(0)
        started = time.perf_counter()
        with caplog.at_level(logging.WARNING, logger="src.core.overload"):
            await overload._stop(watcher, "rid-stop-1")
        took = time.perf_counter() - started
        alive = not watcher.done()
        await watcher                                        # it ends by itself; its outcome was taken by the callback
        return took, alive

    took, alive = asyncio.run(go())
    lines = [r.getMessage() for r in caplog.records if "fuse watcher did not stop" in r.getMessage()]
    assert 0.25 <= took < 0.6 and alive
    assert len(lines) == 1 and "request_id=rid-stop-1" in lines[0]
    assert overload.STOP_BUDGET_SECONDS == 0.3 and 0 < overload.STOP_STEP_SECONDS <= 0.05


def test_stop_of_an_ordinary_watcher_is_quiet_and_the_budget_is_one_second(caplog):
    assert overload.STOP_BUDGET_SECONDS <= 1.0

    async def go():
        watcher = asyncio.ensure_future(asyncio.sleep(3600))
        await asyncio.sleep(0)
        await overload._stop(watcher, "rid-stop-2")
        return watcher.cancelled()

    with caplog.at_level(logging.WARNING, logger="src.core.overload"):
        assert asyncio.run(go())
    assert not [r for r in caplog.records if "did not stop" in r.getMessage()]


def test_a_request_whose_watcher_cannot_be_stopped_still_gets_its_answer_and_the_place_goes_back(caplog, monkeypatch):
    monkeypatch.setattr(overload, "STOP_BUDGET_SECONDS", 0.3)
    state = {"calls": 0}

    async def stubborn_receive():
        state["calls"] += 1
        if state["calls"] > 1:                                # the route gets an empty body
            return {"type": "http.request", "body": b"", "more_body": False}
        await _stubborn(1.5)
        return {"type": "http.disconnect"}

    async def inner(scope, receive, send):
        await asyncio.sleep(0.1)
        await PlainTextResponse("ok")(scope, receive, send)

    fuse = ConcurrencyFuse(inner, settings=lambda: (1, 3))

    async def go():
        holder = asyncio.ensure_future(_run(fuse))
        await asyncio.sleep(0.02)
        scope, _, send, sent = _call()
        scope["state"] = {"request_id": "rid-wait-1"}
        waiter = asyncio.ensure_future(fuse(scope, stubborn_receive, send))
        await asyncio.wait_for(asyncio.gather(holder, waiter), timeout=4)
        await asyncio.sleep(1.6)                              # the left watcher ends by itself
        return sent[0]["status"], fuse._gate.active

    with caplog.at_level(logging.WARNING, logger="src.core.overload"):
        assert asyncio.run(go()) == (200, 0)
    assert len([r for r in caplog.records if "fuse watcher did not stop" in r.getMessage() and "request_id=rid-wait-1" in r.getMessage()]) == 1

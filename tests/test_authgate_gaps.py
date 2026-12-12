"""AUTH-GATE ГФ4: what the first round of tests did not pin. The REAL application (``main_v2.app``, every middleware); routes of the test are added to it and removed after."""
import asyncio
import hashlib
import os
import time
import uuid

import httpx
import pytest

pytestmark = pytest.mark.time_limit(120)  # a hang is a failure with a name (tests/hang_guard.py)

os.environ.setdefault("SECRET_KEY", "test-secret-key-must-be-at-least-32-chars-ok")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-key-must-be-at-least-32")
os.environ.setdefault("APP_ENV", "testing")

from src.api import main_v2  # noqa: E402
from src.core.config import get_settings  # noqa: E402

PREFIX = f"/gate-test-{uuid.uuid4().hex[:8]}"


@pytest.fixture
def routes(monkeypatch):
    """Adds routes to the real app; the fuse: one place, a long wait."""
    from fastapi import Request

    monkeypatch.setenv("HTTP_CONCURRENCY_LIMIT", "1")
    monkeypatch.setenv("HTTP_QUEUE_WAIT_SECONDS", "10")
    get_settings.cache_clear()
    before = len(main_v2.app.router.routes)

    async def slow():
        await asyncio.sleep(0.6)
        return {"ok": True}

    async def body_digest(request: Request):
        body = await request.body()
        return {"size": len(body), "sha": hashlib.sha256(body).hexdigest()}

    async def upload(request: Request):
        form = await request.form()
        data = await form["file"].read()
        return {"size": len(data), "sha": hashlib.sha256(data).hexdigest(), "note": form["note"]}

    async def builtin_timeout():
        raise TimeoutError("a library timed out")

    async def httpx_timeout():
        raise httpx.ReadTimeout("a service did not answer")

    main_v2.app.add_api_route(f"{PREFIX}/slow", slow, methods=["GET"])
    main_v2.app.add_api_route(f"{PREFIX}/body", body_digest, methods=["POST"])
    main_v2.app.add_api_route(f"{PREFIX}/upload/attachments", upload, methods=["POST"])
    main_v2.app.add_api_route(f"{PREFIX}/builtin-timeout", builtin_timeout, methods=["GET"])
    main_v2.app.add_api_route(f"{PREFIX}/httpx-timeout", httpx_timeout, methods=["GET"])
    yield
    del main_v2.app.router.routes[before:]
    get_settings.cache_clear()


def client():
    transport = httpx.ASGITransport(app=main_v2.app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver", headers={"Origin": main_v2._allowed_origins[0]}, timeout=30)


async def queued(path, **kwargs):
    """The slow request holds the only place; the POST waits in the queue and then goes through the whole chain."""
    async with client() as c:
        holder = asyncio.create_task(c.get(f"{PREFIX}/slow"))
        await asyncio.sleep(0.1)
        started = time.perf_counter()
        response = await c.post(path, **kwargs)
        waited = time.perf_counter() - started
        await holder
        return response, waited


def test_a_big_json_body_that_waited_in_the_queue_arrives_whole(routes):
    payload = b'{"v": "' + (b"x" * 200_000) + b'"}'
    response, waited = asyncio.run(queued(f"{PREFIX}/body", content=payload, headers={"content-type": "application/json"}))
    assert waited > 0.3                                            # it really stood in the queue
    assert response.status_code == 200, response.text
    assert response.json() == {"size": len(payload), "sha": hashlib.sha256(payload).hexdigest()}


def test_a_multipart_over_64_kb_that_waited_in_the_queue_arrives_whole(routes):
    data = os.urandom(300_000)
    response, waited = asyncio.run(queued(f"{PREFIX}/upload/attachments", files={"file": ("a.bin", data)}, data={"note": "n1"}))
    assert waited > 0.3
    assert response.status_code == 200, response.text
    assert response.json() == {"size": len(data), "sha": hashlib.sha256(data).hexdigest(), "note": "n1"}


def test_a_body_sent_in_pieces_arrives_whole_after_the_queue(routes):
    """The raw ASGI interface: the body comes in 64 KB pieces (``more_body``), the first of them is read by the watcher of the queue and replayed."""
    pieces = [os.urandom(65_536) for _ in range(4)]
    whole = b"".join(pieces)

    async def go():
        async with client() as c:
            holder = asyncio.create_task(c.get(f"{PREFIX}/slow"))
            await asyncio.sleep(0.1)
            queue = [{"type": "http.request", "body": piece, "more_body": index < len(pieces) - 1} for index, piece in enumerate(pieces)]
            sent = []

            async def receive():
                if queue:
                    await asyncio.sleep(0.01)
                    return queue.pop(0)
                await asyncio.sleep(3600)

            async def send(message):
                sent.append(message)

            headers = [(b"origin", main_v2._allowed_origins[0].encode()), (b"content-type", b"application/octet-stream"),
                       (b"content-length", str(len(whole)).encode()), (b"host", b"testserver")]
            scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http", "path": f"{PREFIX}/body",
                     "raw_path": f"{PREFIX}/body".encode(), "query_string": b"", "headers": headers, "client": ("127.0.0.1", 1), "server": ("testserver", 80)}
            await main_v2.app(scope, receive, send)
            await holder
            return sent

    sent = asyncio.run(go())
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert status == 200, body
    assert hashlib.sha256(whole).hexdigest() in body.decode()


@pytest.mark.parametrize("route", ["builtin-timeout", "httpx-timeout"])
def test_a_timeout_inside_a_route_is_a_500_not_a_busy_server(routes, route):
    """Only the wait for a database connection (sqlalchemy's ``TimeoutError``) is «server busy»; any other timeout of a route is an error of the route."""
    async def go():
        async with client() as c:
            return await c.get(f"{PREFIX}/{route}")

    response = asyncio.run(go())
    assert response.status_code == 500, (response.status_code, response.text)
    assert "retry-after" not in response.headers
    assert response.json().get("code") != "server_busy"


def test_the_thread_pool_has_the_configured_number_of_places_after_the_start(monkeypatch):
    """The lifespan of the application sets the places of the pool of THIS loop to ``THREAD_POOL_SIZE`` (the check of the schema head and the database check are not the subject here)."""
    import anyio.to_thread

    from src.auth import exam_release_worker
    from src.core import db_timezone

    monkeypatch.setenv("THREAD_POOL_SIZE", "17")
    get_settings.cache_clear()
    monkeypatch.setattr("src.core.schema_head.check_schema_at_head", lambda *a, **k: None)
    monkeypatch.setattr(db_timezone, "verify_database_timezone", lambda engine: None)
    monkeypatch.setattr(exam_release_worker, "enabled", lambda: False)

    async def go():
        before = anyio.to_thread.current_default_thread_limiter().total_tokens
        async with main_v2.lifespan(main_v2.app):
            return before, anyio.to_thread.current_default_thread_limiter().total_tokens

    try:
        before, after = asyncio.run(go())
    finally:
        get_settings.cache_clear()
    assert after == 17 and before != 17


def test_a_background_task_holds_the_place_until_its_end(routes):
    """The accepted behaviour (the reason of the deadline of a letter): the answer has gone, but the place of the fuse is free only when the background task is over."""
    from starlette.background import BackgroundTask
    from starlette.responses import JSONResponse

    async def work():
        await asyncio.sleep(0.5)

    async def answers():
        return JSONResponse({"ok": True}, status_code=200, background=BackgroundTask(work))

    main_v2.app.add_api_route(f"{PREFIX}/bg", answers, methods=["GET"])
    seen = {}

    async def go():
        started = time.perf_counter()
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http", "path": f"{PREFIX}/bg",
                 "raw_path": f"{PREFIX}/bg".encode(), "query_string": b"", "headers": [(b"host", b"testserver")], "client": ("127.0.0.1", 1), "server": ("testserver", 80)}

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        gate_of = lambda: next(m for m in _fuses() if m._gate is not None)._gate  # noqa: E731

        async def send(message):
            if message["type"] == "http.response.start":
                seen["answered"] = time.perf_counter() - started
            if message["type"] == "http.response.body" and not message.get("more_body"):
                seen["active_at_end_of_body"] = gate_of().active

        await main_v2.app(scope, receive, send)
        seen["done"] = time.perf_counter() - started
        seen["active_end"] = gate_of().active

    def _fuses():
        from src.core.overload import ConcurrencyFuse

        node = main_v2.app.middleware_stack
        while node is not None:
            if isinstance(node, ConcurrencyFuse):
                yield node
                return
            node = getattr(node, "app", None)

    main_v2.app.middleware_stack = main_v2.app.build_middleware_stack()
    asyncio.run(go())
    assert seen["answered"] < 0.3
    assert seen["active_at_end_of_body"] == 1                      # the answer has gone, the place is still held
    assert seen["done"] >= 0.5 and seen["active_end"] == 0

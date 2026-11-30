"""AUTH-GATE (parts Г1, Г2, Г3, Г4, Г6): the server answers under a burst and does not freeze.

One event loop, ``httpx.AsyncClient`` over ``ASGITransport`` and ``asyncio.gather`` on N requests to the REAL application (``main_v2.app``, every middleware).
The database is the Postgres of the tests; the sizes are made small so that the deadlock of the thread pool and the connection pool (every request holds a
connection while it waits for a thread, every thread waits for a connection) shows at N = 20 instead of N = 70: connections 2 + 0, wait for a connection 3 s,
threads 3. ``get_db`` is replaced by a sync GENERATOR (as the real one: it runs in the thread pool, a ready-made ``lambda`` would bypass the pool), the thread
pool is set inside the running loop (every loop has its own). The limits of the fuse come through the environment of the settings, as in production.
"""
import asyncio
import os
import time
import uuid
from datetime import timedelta

import pytest

os.environ.setdefault("SECRET_KEY", "test-secret-key-must-be-at-least-32-chars-ok")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-key-must-be-at-least-32")
os.environ.setdefault("APP_ENV", "testing")
os.environ.setdefault("DATABASE_URL", "postgresql://algo:algo@localhost:5432/algo_test")

from tests.pg_world import needs_pg  # noqa: E402

pytestmark = [needs_pg, pytest.mark.time_limit(300)]  # a hang is a failure with a name (tests/hang_guard.py)

API = "/api/v1/auth"


@pytest.fixture
def seeded():
    """A staff member with a live session of a real organisation, and his access token."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import src.api.internal_router  # noqa: F401  (import order: avoids a pre-existing router cycle)
    from src.auth import user_sessions
    from src.auth.service import create_access_token
    from src.core.db_timezone import utc_connect_args
    from tests.pg_world import DB_URL, make_member, make_org, make_user

    from src.models.auth import Organization

    engine = create_engine(DB_URL, connect_args=utc_connect_args(DB_URL))
    Organization.metadata.create_all(engine)
    db = sessionmaker(engine, autoflush=False)()
    org = make_org(db, "gate org")
    user = make_user(db, "admin", "Гейт")
    make_member(db, org, user, "admin")
    sid = uuid.uuid4()
    user_sessions.issue(db, user.id, f"gate-{sid}", timedelta(days=1), remember=True, session_id=sid)
    db.commit()
    token = create_access_token(str(user.id), "admin", str(org.id), "admin", sid=str(sid))
    ids = (str(user.id), str(org.id))
    db.close()
    engine.dispose()
    yield {"token": token, "user_id": ids[0], "org_id": ids[1]}


def _settings(monkeypatch, limit, wait):
    from src.core.config import get_settings

    monkeypatch.setenv("HTTP_CONCURRENCY_LIMIT", str(limit))
    monkeypatch.setenv("HTTP_QUEUE_WAIT_SECONDS", str(wait))
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _clear_settings():
    yield
    from src.core.config import get_settings

    get_settings.cache_clear()


def run_flood(seeded, n, *, pool=2, overflow=0, pool_timeout=3, threads=3, path=f"{API}/me", slow=0.0, extra=None, origin=None):
    """N parallel GETs of ``path`` with the real token. Returns ``[(status, seconds, headers)]`` (and the answers of ``extra`` coroutines)."""
    import httpx
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from src.api import main_v2
    from src.core.database import get_db
    from src.core.db_timezone import utc_connect_args
    from tests.pg_world import DB_URL

    engine = create_engine(DB_URL, pool_size=pool, max_overflow=overflow, pool_timeout=pool_timeout, connect_args=utc_connect_args(DB_URL))
    if slow:
        @event.listens_for(engine, "before_cursor_execute")
        def _slow(conn, cursor, statement, parameters, context, executemany):
            cursor.execute(f"SELECT pg_sleep({slow})")          # a real slow database, not a sleep of the test

    factory = sessionmaker(engine, autoflush=False)

    def small_db():                                              # a sync generator, like the real get_db: FastAPI runs it in the thread pool
        db = factory()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    main_v2.app.dependency_overrides[get_db] = small_db
    headers = {"Authorization": f"Bearer {seeded['token']}"}
    if origin:
        headers["Origin"] = origin

    async def go():
        import anyio.to_thread

        anyio.to_thread.current_default_thread_limiter().total_tokens = threads
        transport = httpx.ASGITransport(app=main_v2.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=headers, timeout=60) as client:
            async def one():
                started = time.perf_counter()
                response = await client.get(path)
                return response.status_code, time.perf_counter() - started, dict(response.headers)

            coroutines = [one() for _ in range(n)]
            if extra:
                coroutines += [extra(client) for _ in range(1)]
            return await asyncio.gather(*coroutines)

    try:
        return asyncio.run(go())
    finally:
        main_v2.app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def count(results):
    codes = [r[0] for r in results]
    return {c: codes.count(c) for c in sorted(set(codes))}


def test_a_small_burst_is_answered_in_full(seeded, monkeypatch):
    """N = 4 is under the threshold (2 connections + 3 threads = 5): every answer is 200 in under a second (the green control of the reproduction)."""
    _settings(monkeypatch, 2, 3)
    results = run_flood(seeded, 4)
    assert count(results) == {200: 4}
    assert max(r[1] for r in results) < 1.0


def test_burst_over_the_pool_sizes_does_not_freeze(seeded, monkeypatch):
    """Г1 / Р2-6: N = 20 over the pools 2 + 3. Before the fuse part of the answers were 500 after ~3 s (the pool wait): now only 200 and the fuse's 503, no 500,
    at least L successes, nothing slower than W + 2 s."""
    limit, wait = 2, 3
    _settings(monkeypatch, limit, wait)
    results = run_flood(seeded, 20)
    codes = count(results)
    slowest = round(max(r[1] for r in results), 2)
    assert 500 not in codes, (codes, slowest)
    assert set(codes) <= {200, 503}, codes
    assert codes.get(200, 0) >= limit, codes
    assert max(r[1] for r in results) <= wait + 2, [round(r[1], 2) for r in results]


@pytest.mark.load                                              # absolute bounds of time (health < 1 s while the server is full): on a loaded machine they flicker, so it runs alone
def test_a_slow_database_gives_a_503_after_the_wait_not_after_thirty_seconds(seeded, monkeypatch):
    """Г2 / Р2-6 / Р2-4 / Р2-5: L requests are in work on a slow database (pg_sleep), the others get 503 after W (not after the 30 s of nginx) with ``Retry-After``,
    the CORS headers and the request id; ``/health/live`` and ``/health`` answer in under a second while the fuse is full; nobody gets 500."""
    from src.api import main_v2

    limit, wait = 2, 1
    _settings(monkeypatch, limit, wait)
    origin = main_v2._allowed_origins[0]

    async def health(client):
        due = time.perf_counter() + 0.3
        await asyncio.sleep(0.3)                                  # the fuse is full by now
        started = due
        live = await client.get("/health/live")
        mid = time.perf_counter()
        full = await client.get("/health")
        end = time.perf_counter()
        return "health", live.status_code, mid - started, full.status_code, end - mid

    results = run_flood(seeded, 8, pool=4, pool_timeout=5, threads=8, slow=0.5, extra=health, origin=origin)
    health_row, results = results[-1], results[:-1]
    codes = count(results)
    assert codes == {200: limit, 503: 8 - limit}, codes
    refused = [r for r in results if r[0] == 503]
    assert all(wait - 0.1 <= r[1] <= wait + 1.0 for r in refused), [round(r[1], 2) for r in refused]
    for _, _, headers in refused:
        assert headers.get("retry-after") == "2"
        assert headers.get("access-control-allow-origin") == origin
        assert headers.get("x-request-id")
    _, live_code, live_s, full_code, full_s = health_row
    assert (live_code, full_code) == (200, 200)
    assert live_s < 1.0 and full_s < 1.0, (live_s, full_s)


def test_the_pool_wait_is_a_503_with_a_text_for_a_read_and_a_text_for_a_write(seeded, monkeypatch):
    """Г3 / Р2-3: a connection that is not there in 5 s is an explicit 503 + ``Retry-After`` (not the 500 of the general handler); a read says «повторите»,
    a write says that the action may have been saved."""
    import httpx
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from src.api import main_v2
    from src.core.database import get_db
    from src.core.db_timezone import utc_connect_args
    from tests.pg_world import DB_URL

    _settings(monkeypatch, 0, 3)                                   # the fuse is off: only the pool is under test
    engine = create_engine(DB_URL, pool_size=1, max_overflow=0, pool_timeout=0.5, connect_args=utc_connect_args(DB_URL))
    factory = sessionmaker(engine, autoflush=False)

    def small_db():
        db = factory()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    main_v2.app.dependency_overrides[get_db] = small_db
    holder = factory()
    holder.execute(__import__("sqlalchemy").text("SELECT 1"))     # the only connection is taken
    headers = {"Authorization": f"Bearer {seeded['token']}", "Origin": main_v2._allowed_origins[0]}

    async def go():
        transport = httpx.ASGITransport(app=main_v2.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=headers) as client:
            return await client.get(f"{API}/me"), await client.put(f"{API}/me", json={})

    try:
        read, write = asyncio.run(go())
    finally:
        holder.close()
        main_v2.app.dependency_overrides.pop(get_db, None)
        engine.dispose()
    assert read.status_code == 503 and read.headers.get("retry-after") == "2"
    assert read.headers.get("access-control-allow-origin") == main_v2._allowed_origins[0]
    assert "повторите" in read.json()["detail"] and "могло сохраниться" not in read.json()["detail"]
    assert write.status_code == 503 and write.headers.get("retry-after") == "2"
    assert "могло сохраниться" in write.json()["detail"]


def test_a_long_import_does_not_freeze_the_loop(seeded, monkeypatch):
    """Г4: the whole import (the flags, the parse, the write) runs in the thread pool: while a slow import is in work a light request is answered in under a second
    (before: the import ran in the event loop and every other request waited for it)."""
    import httpx

    from src.api import main_v2
    from src.auth import import_limits, import_ops

    _settings(monkeypatch, 0, 3)

    def slow_preview(*args, **kwargs):
        time.sleep(1.5)                                            # a long parse; it must not stand in the event loop
        raise import_limits.ImportFileRejected("stop")

    monkeypatch.setattr(import_ops, "preview", slow_preview)
    headers = {"Authorization": f"Bearer {seeded['token']}"}

    async def go():
        transport = httpx.ASGITransport(app=main_v2.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=headers, timeout=30) as client:
            async def importing():
                return await client.post(f"{API}/org/import/preview", files={"file": ("a.xlsx", b"x" * 100)})

            async def light():
                due = time.perf_counter() + 0.3                     # when the request should have been sent: a frozen loop sends it late, and that counts
                await asyncio.sleep(0.3)
                response = await client.get("/health/live")
                return response.status_code, time.perf_counter() - due

            return await asyncio.gather(importing(), light())

    imported, (light_code, light_s) = asyncio.run(go())
    assert imported.status_code == 422                             # the behaviour of the route did not change
    assert light_code == 200 and light_s < 1.0, light_s


@pytest.mark.parametrize("route", ["payments", "excuses", "support"])
def test_the_connection_goes_back_to_the_pool_before_the_body_of_an_upload_is_read(route, monkeypatch):
    """Р2-7: the access check has taken a connection; a client that sends its file slowly must not hold it. At the moment the route starts to read the body the
    session has no open transaction (the control: it had one a moment before), and the order «refusal of a wrong id first, body after» is kept."""
    import httpx
    from fastapi import HTTPException
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from src.api import main_v2
    from src.auth import attendance_excuses_router, payments_router, support_router
    from src.auth.dependencies import require_org_teacher, require_payments_access
    from src.core.database import get_db
    from src.core.db_timezone import utc_connect_args
    from starlette.requests import Request
    from tests.pg_world import DB_URL

    _settings(monkeypatch, 0, 3)
    engine = create_engine(DB_URL, pool_size=2, max_overflow=0, connect_args=utc_connect_args(DB_URL))
    factory = sessionmaker(engine, autoflush=False)
    seen = {}
    user = {"org_id": str(uuid.uuid4()), "user_id": str(uuid.uuid4()), "org_role": "admin", "role": "admin"}

    def small_db():
        db = factory()
        db.execute(text("SELECT 1"))                              # what the access check did: a transaction is open, a connection is held
        seen["before"] = db.in_transaction()
        seen["db"] = db
        try:
            yield db
        finally:
            db.close()

    async def recording_form(self, *args, **kwargs):
        seen["at_form"] = seen["db"].in_transaction()
        raise HTTPException(422, "stop")

    app = main_v2.app
    overrides = {get_db: small_db, require_payments_access: lambda: user, require_org_teacher: lambda: user,
                 attendance_excuses_router._admin: lambda: user}
    app.dependency_overrides.update(overrides)
    monkeypatch.setattr(Request, "form", recording_form)
    monkeypatch.setattr(payments_router.PaymentService, "precheck_file_upload", lambda self, org_id, payment_id: None)
    monkeypatch.setattr(support_router.svc, "own_ticket", lambda *a, **k: None)
    path = {"payments": f"{API}/org/payments/{uuid.uuid4()}/files",
            "excuses": f"{API}/org/attendance/excuses/{uuid.uuid4()}/files",
            "support": f"{API}/support/tickets/{uuid.uuid4()}/attachments"}[route]

    async def go():
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post(path, files={"file": ("a.png", b"x" * 20)})

    try:
        response = asyncio.run(go())
    finally:
        for dependency in overrides:
            app.dependency_overrides.pop(dependency, None)
        engine.dispose()
    assert response.status_code == 422, response.text
    assert seen["before"] is True and seen["at_form"] is False

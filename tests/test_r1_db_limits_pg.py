"""READY-1 (rev2.1 №4): a statement that runs longer than ``statement_timeout`` (120 s) and a wait for a lock longer than ``lock_timeout`` (60 s) are cut by the database - in the engine of the APPLICATION only.
The request is rolled back as a whole and answers 503 «Не сохранено, повторите» with ``Retry-After`` (not 500). The thresholds are lowered to 1 s here; the real application (``main_v2.app``, every middleware
and handler) is driven over HTTP. Alembic (``utc_connect_args``) and the nightly reconcile (``make_engine(limits=False)``) do not get the limits."""
import threading
import time

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from src.core import database, request_watch
from src.core.config import get_settings
from src.core.database import get_db
from src.core.db_timezone import utc_connect_args
from src.models.auth import Organization

from tests import hang_guard
from tests.pg_world import DB_URL, needs_pg, pg_session, world  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(120)]

PROBE = "/api/v1/r1-test"
router = APIRouter()


@router.get("/slow")
def slow(db: Session = Depends(get_db)):
    db.execute(text("SELECT pg_sleep(4)"))
    return {"done": True}


@router.post("/write-then-slow")
def write_then_slow(db: Session = Depends(get_db)):
    db.add(Organization(name="r1-must-not-stay"))
    db.flush()
    db.execute(text("SELECT pg_sleep(4)"))
    db.commit()
    return {"done": True}


@router.post("/lock/{org_id}")
def lock_row(org_id: str, db: Session = Depends(get_db)):
    db.execute(text("UPDATE organizations SET name = name WHERE id = :i"), {"i": org_id})
    db.commit()
    return {"done": True}


@pytest.fixture
def limited(monkeypatch, pg_session):
    """The application with an engine of its own whose limits are 1 s; the hook of the test suite that sets lock_timeout 120 s on every connection is taken off meanwhile."""
    from src.api import main_v2

    s = get_settings()
    monkeypatch.setattr(s, "database_url", DB_URL)
    monkeypatch.setattr(s, "db_statement_timeout_ms", 1000)
    monkeypatch.setattr(s, "db_lock_timeout_ms", 1000)
    event.remove(Engine, "connect", hang_guard.set_lock_timeout)
    engine = database.make_engine()
    factory = sessionmaker(engine, autoflush=False)

    def own_db():                                            # a sync generator like the real get_db
        db = factory()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    main_v2.app.dependency_overrides[get_db] = own_db
    routes_before = list(main_v2.app.router.routes)             # the routes of the application come back whole (a test that adds a route of its own does not leave it for the next file)
    main_v2.app.include_router(router, prefix=PROBE)
    try:
        yield TestClient(main_v2.app, raise_server_exceptions=False)
    finally:
        main_v2.app.router.routes[:] = routes_before
        main_v2.app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        event.listen(Engine, "connect", hang_guard.set_lock_timeout)


def _org_names(like="r1-must-not-stay"):
    engine = create_engine(DB_URL, poolclass=NullPool, connect_args=utc_connect_args(DB_URL))
    try:
        with engine.connect() as conn:
            return conn.execute(text("SELECT count(*) FROM organizations WHERE name = :n"), {"n": like}).scalar()
    finally:
        engine.dispose()


def test_a_statement_over_the_limit_is_503_not_saved_and_with_retry_after(limited):
    started = time.monotonic()
    r = limited.get(f"{PROBE}/slow")
    assert r.status_code == 503, r.text
    assert time.monotonic() - started < 3.5                      # cut at 1 s, not run to the end (4 s)
    assert r.headers["retry-after"] == "5" and r.json()["code"] == "db_timeout"
    assert r.json()["detail"] == "Сервер не успел ответить, повторите"


def test_a_write_cut_by_the_limit_is_rolled_back_as_a_whole_and_says_not_saved(limited):
    r = limited.post(f"{PROBE}/write-then-slow")
    assert r.status_code == 503, r.text
    assert r.json()["detail"] == "Не сохранено, повторите" and r.headers["retry-after"] == "5"
    assert _org_names() == 0                                     # nothing of the transaction is in the database


def test_a_wait_for_a_lock_over_the_limit_is_503(limited, world):
    holder = create_engine(DB_URL, poolclass=NullPool, connect_args=utc_connect_args(DB_URL)).connect()
    try:
        holder.execute(text("SELECT id FROM organizations WHERE id = :i FOR UPDATE"), {"i": str(world.org.id)})   # the row is held by another transaction
        started = time.monotonic()
        r = limited.post(f"{PROBE}/lock/{world.org.id}")
        assert r.status_code == 503, r.text
        assert 0.8 < time.monotonic() - started < 3.5
        assert r.json()["detail"] == "Не сохранено, повторите" and r.headers["retry-after"] == "5"
    finally:
        holder.rollback()
        holder.close()
    assert limited.post(f"{PROBE}/lock/{world.org.id}").status_code == 200   # the lock is free: the same request goes through


def test_another_operational_error_stays_a_500_with_the_request_id(limited, monkeypatch):
    from sqlalchemy.exc import OperationalError

    class Orig(Exception):
        pgcode = "08006"

    from src.api import main_v2

    own = APIRouter()

    @own.get("/broken")
    def broken():
        raise OperationalError("SELECT 1", {}, Orig("connection lost"))

    main_v2.app.include_router(own, prefix=PROBE)               # removed with the rest by the fixture
    r = limited.get(f"{PROBE}/broken")
    assert r.status_code == 500 and r.json()["detail"] == "Внутренняя ошибка сервера" and r.json()["request_id"]


def _show(engine, name):
    with engine.connect() as conn:
        return conn.execute(text(f"SHOW {name}")).scalar()


def test_the_limits_are_in_the_engine_of_the_application_and_not_in_alembic_or_the_reconcile(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "database_url", DB_URL)
    monkeypatch.setattr(s, "db_statement_timeout_ms", 120_000)
    monkeypatch.setattr(s, "db_lock_timeout_ms", 60_000)
    app_engine, reconcile_engine = database.make_engine(), database.make_engine(limits=False)
    alembic_like = create_engine(DB_URL, poolclass=NullPool, connect_args=utc_connect_args(DB_URL))     # exactly how alembic/env.py builds its connection
    try:
        assert _show(app_engine, "statement_timeout") == "2min"
        assert _show(reconcile_engine, "statement_timeout") == "0"
        assert _show(alembic_like, "statement_timeout") == "0"
        assert "statement_timeout" not in utc_connect_args(DB_URL)["options"] and "lock_timeout" not in utc_connect_args(DB_URL)["options"]
        assert "idle_in_transaction" not in database.app_connect_args(DB_URL)["options"]
        assert database.app_connect_args(DB_URL)["options"] == "-c timezone=UTC -c statement_timeout=120000 -c lock_timeout=60000"
        assert database.app_connect_args(DB_URL, limits=False) == utc_connect_args(DB_URL)
    finally:
        for e in (app_engine, reconcile_engine, alembic_like):
            e.dispose()
    # the reconcile script builds its engine without the limits
    source = open("scripts/money_reconcile.py", encoding="utf-8").read()
    assert "make_engine(limits=False)" in source and "import engine" not in source


def test_the_nightly_reconcile_keeps_its_own_limit_on_an_engine_without_the_engine_limits(monkeypatch):
    from src.auth import money_reconcile

    engine = database.make_engine(limits=False)
    try:
        with Session(engine) as db:
            money_reconcile._read_only(db)
            assert db.execute(text("SHOW statement_timeout")).scalar() == "2min"      # its own SET LOCAL (120 s), not the engine's
            db.rollback()
    finally:
        engine.dispose()


# ---- the snapshot of pg_stat_activity of the watchdog -------------------------------------------------------


def test_the_snapshot_shows_who_waits_for_whom_and_carries_no_values(world):
    secret = "secret-person@example.test"
    holder = create_engine(DB_URL, poolclass=NullPool, connect_args=utc_connect_args(DB_URL)).connect()
    waiter_engine = create_engine(DB_URL, poolclass=NullPool, connect_args=utc_connect_args(DB_URL))
    holder.execute(text("SELECT id FROM organizations WHERE id = :i FOR UPDATE"), {"i": str(world.org.id)})
    outcome = []

    def wait():
        with waiter_engine.connect() as conn:
            try:
                conn.execute(text(f"UPDATE organizations SET name = name WHERE id = '{world.org.id}' AND '{secret}' <> ''"))
            finally:
                conn.rollback()
        outcome.append("done")

    t = threading.Thread(target=wait, daemon=True)
    t.start()
    try:
        lines = []
        for _ in range(40):                                   # wait until the waiter is seen waiting
            lines = request_watch.pg_snapshot()
            if any("wait=Lock" in line for line in lines):
                break
            time.sleep(0.1)
        waiting = [line for line in lines if "wait=Lock" in line]
        assert waiting, lines
        assert "blocked_by=[" in waiting[0] and "blocked_by=[]" not in waiting[0]
        assert "state=active" in waiting[0] and "query_age_s=" in waiting[0] and "xact_age_s=" in waiting[0]
        assert any("state=idle in transaction" in line for line in lines)      # the holder
        assert secret not in "\n".join(lines) and str(world.org.id) not in "\n".join(lines)
        assert all(len(line.split("operator=")[1]) <= request_watch.OPERATOR_CHARS + 4 for line in lines)
    finally:
        holder.rollback()
        holder.close()
        t.join(10)
        waiter_engine.dispose()
    assert outcome == ["done"]

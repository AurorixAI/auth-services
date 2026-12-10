"""READY-1: the guard of the commit (src/core/database.py, ``before_commit`` of ``Session``).

PostgreSQL answers ``COMMIT`` in a transaction that an error aborted with the tag ``ROLLBACK`` and no error, and the driver raises nothing: a code that swallowed a failed statement and went on to ``commit()``
would say "saved" over an empty database.  The first test PROVES that on the real database; the rest show that the guard refuses it, makes it a 500 with ``request_id`` and does not fire where it must not."""
import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from src.auth import money_effects
from src.core import database
from src.core.database import CommitInFailedTransaction, get_db
from src.core.db_timezone import utc_connect_args
from src.models.auth import Organization
from tests.pg_world import DB_URL, needs_pg, pg_session  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(60)]

NAME = "r1-guard-swallowed"
PROBE = "/api/v1/r1-guard"
router = APIRouter()


def _count(name=NAME):
    engine = create_engine(DB_URL, poolclass=NullPool, connect_args=utc_connect_args(DB_URL))
    try:
        with engine.connect() as conn:
            return conn.execute(text("SELECT count(*) FROM organizations WHERE name = :n"), {"n": name}).scalar()
    finally:
        engine.dispose()


def _swallow_error(db: Session) -> None:
    try:
        db.execute(text("SELECT 1/0"))
    except DBAPIError:
        pass                                                  # the bug of the class: the error is swallowed and there is no rollback()


@router.post("/swallow")
def swallow(db: Session = Depends(get_db)):
    db.add(Organization(name=NAME))
    db.flush()
    _swallow_error(db)
    db.commit()
    return {"saved": True}


@router.post("/plain")
def plain(db: Session = Depends(get_db)):
    db.add(Organization(name="r1-guard-plain"))
    db.commit()
    return {"saved": True}


@pytest.fixture
def client(pg_session):
    from src.api import main_v2

    factory = sessionmaker(pg_session.get_bind(), autoflush=False)

    def own_db():
        db = factory()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    main_v2.app.dependency_overrides[get_db] = own_db
    routes_before = list(main_v2.app.router.routes)
    main_v2.app.include_router(router, prefix=PROBE)
    try:
        yield TestClient(main_v2.app, raise_server_exceptions=False)
    finally:
        main_v2.app.router.routes[:] = routes_before
        main_v2.app.dependency_overrides.pop(get_db, None)


def test_proof_postgres_answers_commit_of_an_aborted_transaction_with_a_rollback_and_no_error(pg_session):
    """The behaviour the guard exists for, WITHOUT the guard: the driver and the session raise nothing, the row is not in the database."""
    event.remove(Session, "before_commit", database._refuse_commit_of_aborted_transaction)
    try:
        db = pg_session
        db.add(Organization(name=NAME))
        db.flush()
        _swallow_error(db)
        db.commit()                                           # no exception ...
    finally:
        event.listen(Session, "before_commit", database._refuse_commit_of_aborted_transaction)
    assert _count() == 0                                      # ... and nothing is saved


def test_the_guard_refuses_the_commit_of_a_swallowed_error_and_nothing_is_saved(pg_session):
    db = pg_session
    db.add(Organization(name=NAME))
    db.flush()
    _swallow_error(db)
    with pytest.raises(CommitInFailedTransaction):
        db.commit()
    db.rollback()
    assert _count() == 0


def test_over_http_a_swallowed_error_before_the_commit_is_a_500_with_the_request_id_not_a_200(client):
    r = client.post(f"{PROBE}/swallow")
    assert r.status_code == 500, r.text
    body = r.json()
    assert body["detail"] == "Внутренняя ошибка сервера" and body["request_id"] and r.headers["x-request-id"] == body["request_id"]
    assert _count() == 0


def test_an_ordinary_commit_and_a_savepoint_rolled_back_inside_do_not_trigger_the_guard(client, pg_session):
    assert client.post(f"{PROBE}/plain").status_code == 200
    assert _count("r1-guard-plain") == 1
    db = pg_session
    db.add(Organization(name="r1-guard-outer"))
    db.flush()
    savepoint = db.begin_nested()
    try:
        db.execute(text("SELECT 1/0"))
    except DBAPIError:
        savepoint.rollback()                                  # the right way: the error is taken back by the savepoint, the transaction lives
    db.commit()
    assert _count("r1-guard-outer") == 1
    db.add(Organization(name="r1-guard-released"))
    with db.begin_nested():                                   # a savepoint that is released (its own commit) inside the transaction
        db.flush()
    db.commit()
    assert _count("r1-guard-released") == 1


def test_a_held_commit_of_a_money_action_does_not_trigger_the_guard(pg_session):
    db = pg_session
    with money_effects.commits_held(db):
        db.add(Organization(name="r1-guard-held"))
        db.commit()                                           # only a flush while it is held
    assert _count("r1-guard-held") == 0                       # nothing is committed yet
    db.commit()                                               # the caller commits once: the guard is silent
    assert _count("r1-guard-held") == 1


def test_a_bare_connection_of_alembic_has_no_session_and_the_guard_does_not_touch_it(pg_session):
    """Alembic (``alembic/env.py``) works on ``engine.connect()``, not on a ``Session``: the guard is not on its way.  The same swallowed error on a bare connection stays what it was (harmless to the guard)."""
    engine = pg_session.get_bind()
    with engine.connect() as conn:
        try:
            conn.execute(text("SELECT 1/0"))
        except DBAPIError:
            pass
        conn.commit()                                         # no CommitInFailedTransaction: not a Session


def test_a_session_without_a_connection_yet_and_a_sqlite_session_commit_quietly():
    with sessionmaker(create_engine(DB_URL, poolclass=NullPool, connect_args=utc_connect_args(DB_URL)))() as db:
        db.commit()                                           # nothing begun: no connection, nothing to check
    lite = sessionmaker(create_engine("sqlite://"))()
    lite.execute(text("SELECT 1"))
    lite.commit()                                             # not PostgreSQL: the guard does nothing
    lite.close()

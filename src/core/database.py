"""
ALGO V1 — Database Session Factory  (moved from src/api/database.py)

Usage:
    # In FastAPI routes — use the Depends injection:
    from src.core.database import get_db
    def my_route(db: Session = Depends(get_db)): ...

    # In scripts / CLI / domain modules — use the context manager:
    from src.core.database import db_session
    with db_session() as db:
        result = db.query(...)
"""

from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from src.core.config import get_settings
from src.core.db_timezone import _is_postgres, utc_connect_args


def app_connect_args(url, *, limits: bool = True) -> dict:
    """``connect_args`` of the engine of the APPLICATION: the UTC session plus the safety limits of READY-1 (``statement_timeout``, ``lock_timeout``).
    Not in ``utc_connect_args``: that one is shared with Alembic, whose migrations may run long. ``idle_in_transaction_session_timeout`` is not set on purpose:
    the import holds a transaction between its steps. ``limits=False`` is the engine of the nightly reconcile (it sets its own ``SET LOCAL statement_timeout``)."""
    args = utc_connect_args(url)
    if not limits or not _is_postgres(url):
        return args
    s = get_settings()
    extra = []
    if int(s.db_statement_timeout_ms) > 0:
        extra.append(f"-c statement_timeout={int(s.db_statement_timeout_ms)}")
    if int(s.db_lock_timeout_ms) > 0:
        extra.append(f"-c lock_timeout={int(s.db_lock_timeout_ms)}")
    if extra:
        args["options"] = " ".join([str(args.get("options") or "").strip(), *extra]).strip()
    return args


def make_engine(*, limits: bool = True):
    s = get_settings()
    return create_engine(
        s.database_url,
        echo=s.debug,
        pool_pre_ping=True,
        pool_size=s.db_pool_size,
        max_overflow=s.db_max_overflow,
        pool_timeout=s.db_pool_timeout,  # AUTH-GATE: shorter than the 30 s of nginx; a connection that is not there is an honest 503 (src/core/overload.py)
        connect_args=app_connect_args(s.database_url, limits=limits),  # session TimeZone=UTC (ROADMAP #49) + the limits of a statement and of a lock wait (READY-1)
    )


engine = make_engine()

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


class CommitInFailedTransaction(RuntimeError):
    """READY-1 (guard of the commit): ``commit()`` was called on a PostgreSQL transaction that is in the state "aborted by an error".  The server answers such a COMMIT with ``ROLLBACK``
    and no error, and the driver raises nothing: the request would say "saved" over an empty database.  The message has no data of people or money - only the place is in the log (the traceback)."""


from src.core import ledger_hook  # noqa: E402,F401  (READY-1 Б 4.1: the listeners of the generations of the ledger belong to EVERY Session of the process, scripts included)


@event.listens_for(Session, "before_commit")
def _refuse_commit_of_aborted_transaction(session: Session) -> None:
    """A statement failed, the error was swallowed without ``rollback()``, and the code went on to ``commit()``: refuse loudly (the general handler makes it a 500 with ``request_id``).
    Not PostgreSQL (SQLite in tests) - nothing to check.  A savepoint is not checked (the outer commit is), a held commit of a money action is a ``flush`` and never gets here.
    Covers every ``Session`` of the process (the request, the background task, the scripts); Alembic works on a bare connection, not on a Session, and is not touched."""
    if session.get_nested_transaction() is not None:
        return
    transaction = session.get_transaction()
    for entry in list(getattr(transaction, "_connections", {}).values()):
        raw = getattr(getattr(entry[0], "connection", None), "dbapi_connection", None)
        status = getattr(raw, "get_transaction_status", None)
        if status is not None and status() == _TRANSACTION_STATUS_INERROR:
            raise CommitInFailedTransaction("commit() of a transaction that was aborted by an error that was swallowed (no rollback before the commit)")


try:
    from psycopg2.extensions import TRANSACTION_STATUS_INERROR as _TRANSACTION_STATUS_INERROR
except ImportError:                                   # no driver of PostgreSQL: the guard never fires
    _TRANSACTION_STATUS_INERROR = -1


def get_db():
    """
    FastAPI dependency — yields a scoped SQLAlchemy Session.

    Rolls back automatically on any exception, closes session in all cases.
    """
    db: Session = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def db_session():
    """
    Synchronous context manager for use outside FastAPI.

    Example:
        with db_session() as db:
            repo = KnowledgeRepository(db)
            items = repo.get_all_skills()
    """
    db: Session = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

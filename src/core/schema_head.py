"""The database must be at the head of the migrations when the application starts (READY-1 R1-B 4.3).

The migrations are applied ONCE, before gunicorn, by ``docker-entrypoint.sh`` (``alembic upgrade head``). A worker that waited for a migration lock
inside ``lifespan`` would not answer the master and a long migration would kill both workers on ``--timeout``. The worker therefore only CHECKS and
refuses to start, with a plain message, when the database is not at the head.
"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Engine


class SchemaNotAtHeadError(RuntimeError):
    """The database is not at the head of the migrations; nobody applied them before the start."""


def _script_directory() -> ScriptDirectory:
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    return ScriptDirectory.from_config(config)


def check_schema_at_head(engine: Engine) -> None:
    """Raise ``SchemaNotAtHeadError`` unless the revision stored in the database equals the head of the migration files."""
    heads = set(_script_directory().get_heads())
    with engine.connect() as connection:
        current = set(MigrationContext.configure(connection).get_current_heads())
    if current != heads:
        raise SchemaNotAtHeadError(
            f"The database is at {sorted(current) or 'no revision (empty)'}, the code needs {sorted(heads)}. "
            "The migrations are applied before the start (docker-entrypoint.sh: `alembic upgrade head`); for a local run use `alembic upgrade head` first."
        )

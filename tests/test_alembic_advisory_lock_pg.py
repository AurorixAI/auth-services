"""READY1-FIX-B 13.2: two containers on one database do not fight for the DDL - ``alembic/env.py`` holds ``pg_advisory_lock`` for the time of the migration.

Two REAL processes ``alembic upgrade head`` at the same moment on an empty database: both end with exit code 0, there is one revision row at the head, and the schema
(columns, indexes) is the same as that of a database migrated by one process alone."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from src.core.db_timezone import utc_connect_args

pytestmark = pytest.mark.time_limit(420)

BASE_URL = os.environ.get("A5_AUTH_MIGRATION_TEST_DATABASE_URL")
ROOT = Path(__file__).resolve().parent.parent
DB_RACE = "a5_auth_advisory_race"
DB_SOLO = "a5_auth_advisory_solo"

needs_pg = pytest.mark.skipif(not BASE_URL, reason="Requires isolated a5_auth_migrations PostgreSQL")


def _shape(url: str):
    engine = create_engine(url, connect_args=utc_connect_args(url))
    try:
        with engine.connect() as c:
            columns = c.execute(text("SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema='public' ORDER BY 1, 2")).all()
            indexes = c.execute(text("SELECT tablename, indexname FROM pg_indexes WHERE schemaname='public' ORDER BY 1, 2")).all()
            versions = c.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
        return [tuple(r) for r in columns], [tuple(r) for r in indexes], list(versions)
    finally:
        engine.dispose()


def _upgrade(url: str) -> subprocess.Popen:
    env = {**os.environ, "DATABASE_URL": url}
    return subprocess.Popen([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


@needs_pg
def test_two_simultaneous_upgrades_both_end_with_zero_and_leave_one_schema_at_the_head():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    base = make_url(BASE_URL)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT", connect_args=utc_connect_args(BASE_URL))
    urls = {name: base.set(database=name).render_as_string(hide_password=False) for name in (DB_RACE, DB_SOLO)}
    procs = []
    try:
        with admin.connect() as c:
            for name in urls:
                c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
                c.execute(text(f"CREATE DATABASE {name}"))
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "alembic"))
        heads = ScriptDirectory.from_config(config).get_heads()
        assert len(heads) == 1

        solo = _upgrade(urls[DB_SOLO])
        out, _ = solo.communicate(timeout=300)
        assert solo.returncode == 0, out[-800:]

        procs = [_upgrade(urls[DB_RACE]), _upgrade(urls[DB_RACE])]            # started back to back: both reach the empty database together
        results = []
        for p in procs:
            out, _ = p.communicate(timeout=300)
            results.append((p.returncode, out[-800:]))
        assert [code for code, _ in results] == [0, 0], results

        race_columns, race_indexes, race_versions = _shape(urls[DB_RACE])
        solo_columns, solo_indexes, solo_versions = _shape(urls[DB_SOLO])
        assert race_versions == heads == solo_versions
        assert race_columns == solo_columns and race_indexes == solo_indexes
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)
        with admin.connect() as c:
            for name in urls:
                c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        admin.dispose()


def test_env_takes_the_advisory_lock_on_its_own_connection_and_releases_it_in_a_finally():
    src = (ROOT / "alembic" / "env.py").read_bytes().decode("utf-8")
    assert "pg_advisory_lock" in src and "pg_advisory_unlock" in src
    online = src[src.index("def run_migrations_online"):]
    assert online.index("pg_advisory_lock") < online.index("context.run_migrations()") < online.index("pg_advisory_unlock")
    assert "finally" in online

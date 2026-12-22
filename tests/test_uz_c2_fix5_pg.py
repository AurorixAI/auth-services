"""UZ-С2 fix 2: the migrations (``alembic upgrade head``, the entrypoint of the container) start with ``ALGO_UZ_TEXTS=1`` whatever file of the layer is broken: exit 0, ONE line ``uz_off why=…``,
the schema untouched.  A real process per kind of breakage, on a database that is already at the head (the import of ``src.models`` by ``alembic/env.py`` is what loads the layer)."""
import os
import pathlib
import shutil
import subprocess
import sys

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from src.core.db_timezone import utc_connect_args
from tests.test_uz_c2_fix5 import BREAKAGES, UZ_DIR

pytestmark = pytest.mark.time_limit(900)
BASE_URL = os.environ.get("A5_AUTH_MIGRATION_TEST_DATABASE_URL")
ROOT = pathlib.Path(__file__).resolve().parent.parent
DB = "a5_auth_uz_off"
needs_pg = pytest.mark.skipif(not BASE_URL, reason="Requires isolated a5_auth_migrations PostgreSQL")


def _alembic(url, extra_env, timeout=600):
    env = {k: v for k, v in os.environ.items() if k not in ("ALGO_UZ_TEXTS", "ALGO_UZ_DICTIONARY", "ALGO_UZ_DIR")}
    env.update(DATABASE_URL=url, PYTHONPATH=str(ROOT), **extra_env)
    return subprocess.run([sys.executable, "-W", "ignore", "-m", "alembic", "upgrade", "head"], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)


def _version(url):
    engine = create_engine(url, connect_args=utc_connect_args(url))
    try:
        with engine.connect() as c:
            return c.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    finally:
        engine.dispose()


@needs_pg
def test_2_the_migrations_start_with_one_error_line_whatever_file_is_broken(tmp_path):
    base = make_url(BASE_URL)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT", connect_args=utc_connect_args(BASE_URL))
    url = base.set(database=DB).render_as_string(hide_password=False)
    try:
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)"))
            c.execute(text(f"CREATE DATABASE {DB}"))
        first = _alembic(url, {"ALGO_UZ_TEXTS": "1"})                    # the layer is on and the files are good: the real first start
        assert first.returncode == 0, first.stderr[-800:]
        assert "uz_off" not in first.stderr
        head = _version(url)
        assert len(head) == 1
        for kind, (name, content) in sorted(BREAKAGES.items()):
            folder = tmp_path / kind
            folder.mkdir()
            for f in ("uz.json", "fields.json", "keep.json", "russian_only.json"):
                shutil.copy(UZ_DIR / f, folder / f)
            (folder / name).unlink() if content is None else (folder / name).write_text(content, encoding="utf-8")
            done = _alembic(url, {"ALGO_UZ_TEXTS": "1", "ALGO_UZ_DIR": str(folder)})
            assert done.returncode == 0, (kind, done.stderr[-800:])
            assert len([line for line in done.stderr.splitlines() if "uz_off why=" in line]) == 1, (kind, done.stderr[-800:])
            assert _version(url) == head
    finally:
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)"))
        admin.dispose()

"""READY-1 R1-B 4.3 - the start of two workers: the migrations run ONCE before gunicorn (entrypoint), a worker only checks the head.
The real gunicorn with two processes is probed by artifacts/ready1/r1b43_probe.sh; here are the pieces that do not need a server."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from src.core import schema_head

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.time_limit(60)


def test_a_worker_refuses_to_start_on_a_database_that_is_not_at_the_head(monkeypatch):
    from src.api import main_v2
    from src.core import db_timezone

    monkeypatch.setattr(db_timezone, "verify_database_timezone", lambda engine: None)
    monkeypatch.setattr("src.core.database.engine", create_engine("sqlite://"))          # an empty database: no revision at all

    async def start():
        async with main_v2.lifespan(main_v2.app):
            pass

    with pytest.raises(schema_head.SchemaNotAtHeadError, match="alembic upgrade head"):
        asyncio.run(start())


def test_the_worker_never_applies_a_migration(monkeypatch):
    from alembic import command

    from src.api import main_v2
    from src.core import db_timezone

    def boom(*a, **k):
        raise AssertionError("a worker applied a migration")

    monkeypatch.setattr(command, "upgrade", boom)
    monkeypatch.setattr(db_timezone, "verify_database_timezone", lambda engine: None)
    monkeypatch.setattr(schema_head, "check_schema_at_head", lambda engine: None)

    async def start():
        async with main_v2.lifespan(main_v2.app):
            pass

    asyncio.run(start())
    assert "command.upgrade" not in (ROOT / "src/api/main_v2.py").read_text(encoding="utf-8")


def test_the_image_migrates_once_in_the_entrypoint_and_runs_two_workers_without_preload():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    entry = (ROOT / "docker-entrypoint.sh").read_text(encoding="utf-8")
    assert 'ENTRYPOINT ["/app/docker-entrypoint.sh"]' in dockerfile
    assert re.search(r'CMD \["gunicorn", "src\.api\.main_v2:app"', dockerfile)
    assert re.search(r'"--workers",\s*"2"', dockerfile)
    assert "--preload" not in dockerfile.replace("No --preload", "")
    assert "pickle" not in dockerfile
    lines = [ln.strip() for ln in entry.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    assert lines == ["set -e", "cd /app", "alembic upgrade head", 'exec "$@"']
    assert (ROOT / "docker-entrypoint.sh").stat().st_mode & 0o111, "the entrypoint must be executable"


def test_the_defaults_of_the_pools_follow_the_rule_of_two_workers():
    from src.core import overload
    from src.core.config import Settings

    s = Settings()
    assert (s.http_concurrency_limit, s.db_pool_size, s.db_max_overflow) == (16, 10, 28)
    assert overload.rule_violation(s.http_concurrency_limit, s.thread_pool_size, s.db_pool_size + s.db_max_overflow) is None
    assert 2 * (s.db_pool_size + s.db_max_overflow) <= 76


def test_the_dev_invitation_code_is_found_by_the_other_process(monkeypatch):
    """The e2e stand reads the code of a staff invitation: the request that made it and the request that reads it may be two different workers."""
    from src.auth import dev_router
    from src.core import redis_client

    shared = {}

    class FakeRedis:
        def set(self, key, value, ex=None):
            shared[key] = value

        def get(self, key):
            return shared.get(key)

    monkeypatch.setattr(redis_client, "get_redis", lambda: FakeRedis())
    dev_router._DEV_CODES.clear()
    dev_router.remember_code(" Person@Staff.test ", "CODE-1")
    dev_router._DEV_CODES.clear()                                  # the other process has an empty memory
    assert dev_router.dev_invite_code("person@staff.test") == {"code": "CODE-1"}


def test_the_dev_invitation_code_falls_back_to_the_memory_when_redis_is_down(monkeypatch):
    from src.auth import dev_router
    from src.core import redis_client

    monkeypatch.setattr(redis_client, "get_redis", lambda: None)
    dev_router.remember_code("a@staff.test", "CODE-2")
    assert dev_router.dev_invite_code("a@staff.test") == {"code": "CODE-2"}

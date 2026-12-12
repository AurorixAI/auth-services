"""READY1-FIX-B 13.1: the number of gunicorn workers comes from WEB_CONCURRENCY (next to the limit and the pools), not from the image.

The image alone is ONE process (the old compose + the new image = today's 24 / 20+40); the compose of the service says 2.  At the start a warning when
``WEB_CONCURRENCY x (DB_POOL_SIZE + DB_MAX_OVERFLOW) > 90`` (``max_connections=100`` of the database)."""
from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from src.core import overload
from src.core.config import get_settings

ROOT = Path(__file__).resolve().parent.parent


def _text(name: str) -> str:
    return (ROOT / name).read_bytes().decode("utf-8")


@pytest.fixture
def pools(monkeypatch):
    def set_(workers, pool, overflow):
        monkeypatch.setenv("DB_POOL_SIZE", str(pool))
        monkeypatch.setenv("DB_MAX_OVERFLOW", str(overflow))
        if workers is None:
            monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
        else:
            monkeypatch.setenv("WEB_CONCURRENCY", str(workers))
        get_settings.cache_clear()

    yield set_
    get_settings.cache_clear()


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "WEB_CONCURRENCY" in r.getMessage()]


@pytest.mark.parametrize("workers,pool,overflow,warns", [(2, 10, 28, False), (1, 10, 28, False), (None, 10, 28, False), (3, 10, 28, True), (2, 10, 36, True), (2, 5, 40, False), (2, 6, 40, True)])
def test_the_start_warns_when_the_workers_can_take_more_connections_than_the_database_allows(pools, caplog, workers, pool, overflow, warns):
    pools(workers, pool, overflow)
    with caplog.at_level(logging.WARNING, logger="src.core.overload"):
        text = overload.warn_if_workers_exceed_connections()          # never raises, the server starts anyway
    assert (text is not None) is warns
    found = _warnings(caplog)
    assert len(found) == (1 if warns else 0), found
    if warns:
        assert str(max(1, workers or 1) * (pool + overflow)) in found[0] and "90" in found[0]


def test_a_junk_value_of_the_variable_counts_as_one_process_and_does_not_break_the_start(pools, monkeypatch, caplog):
    pools(None, 10, 28)
    monkeypatch.setenv("WEB_CONCURRENCY", "много")
    with caplog.at_level(logging.WARNING, logger="src.core.overload"):
        assert overload.warn_if_workers_exceed_connections() is None


def test_the_lifespan_calls_the_check_next_to_the_rule(monkeypatch):
    src = _text("src/api/main_v2.py")
    assert "overload.warn_if_workers_exceed_connections()" in src and src.index("warn_if_rule_broken()") < src.index("warn_if_workers_exceed_connections()")


def test_the_image_has_no_fixed_workers_and_defaults_to_one_process():
    docker = _text("Dockerfile")
    cmd = docker[docker.index("CMD ["):]
    assert "--workers" not in cmd
    assert re.search(r"^\s*(ENV\s+)?WEB_CONCURRENCY=1\b", docker, re.M)
    assert docker.count("WEB_CONCURRENCY") >= 1 and "ENTRYPOINT" in docker and '"gunicorn"' in cmd    # gunicorn is still the command; the entrypoint ``exec``s it


@pytest.mark.parametrize("name", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_the_compose_of_the_service_sets_two_workers_next_to_the_pools(name):
    compose = _text(name)
    assert "WEB_CONCURRENCY=${WEB_CONCURRENCY:-2}" in compose
    assert compose.index("DB_POOL_SIZE") < compose.index("WEB_CONCURRENCY") < compose.index("HTTP_QUEUE_WAIT_SECONDS") + 80

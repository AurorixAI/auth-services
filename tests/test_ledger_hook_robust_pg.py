"""READY1-FIX-B 12.2 / 12.3: the hook of the generations of the ledger never breaks a write, and the counter is raised even while ``redis_client`` has Redis marked «down».

12.2: an error in the classification of a flush / of a statement -> the general counter is marked, ERROR in the journal, the write goes on (the data is saved; a 500 would be a lie).
12.3: ``redis_client.get_redis`` answers ``None`` for 15 s after ONE failure; ``bump`` must not skip the counter for that time (the other process would keep a stale summary longer than one failure):
it asks Redis directly (short timeouts of the client), and never raises."""
from __future__ import annotations

import logging
import time

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from src.core import ledger_generation as lg
from src.core import ledger_hook as lh
from src.core import redis_client
from src.models.auth import Group

from tests.ledger_redis_helpers import BrokenRedis, FakeRedis, generations, shared_redis  # noqa: F401  (fixtures)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(120)]
REAL_DIRECT = getattr(redis_client, "get_redis_direct", None)         # ``conftest`` swaps it for «no Redis» in every test


def _sess(w):
    return Session(bind=w.db.get_bind(), autoflush=False)


def _boom(*a, **k):
    raise RuntimeError("the classification is broken (test)")


def test_a_broken_classification_of_a_flush_does_not_break_the_write_and_raises_the_general_counter(world, shared_redis, monkeypatch, caplog):
    monkeypatch.setattr(lh, "writes_of", _boom)
    with caplog.at_level(logging.ERROR):
        with _sess(world) as s:
            s.get(Group, world.group.id).name = "Сбой разбора"
            s.commit()                                           # no exception
    with _sess(world) as s:
        assert s.get(Group, world.group.id).name == "Сбой разбора"      # the write is saved
    assert generations(shared_redis, str(world.org.id)) == (0, 1)
    assert any(r.levelno >= logging.ERROR and "ledger" in r.getMessage().lower() for r in caplog.records)


def test_a_broken_classification_of_a_statement_does_not_break_the_write_and_raises_the_general_counter(world, shared_redis, monkeypatch, caplog):
    monkeypatch.setattr(lh, "ledger_models", _boom)
    with caplog.at_level(logging.ERROR):
        with _sess(world) as s:
            s.execute(update(Group).where(Group.id == world.group.id).values(name="Сбой оператора"))
            s.commit()
    with _sess(world) as s:
        assert s.get(Group, world.group.id).name == "Сбой оператора"
    assert generations(shared_redis, str(world.org.id)) == (0, 1)
    assert any(r.levelno >= logging.ERROR for r in caplog.records)


def test_bump_raises_the_counter_while_redis_is_marked_down_but_alive(monkeypatch):
    assert REAL_DIRECT is not None, "redis_client.get_redis_direct is missing"
    shared, direct = BrokenRedis(), FakeRedis()                # the shared client must NOT be touched; the direct one has its own client
    monkeypatch.setattr(redis_client, "_client", shared)
    monkeypatch.setattr(redis_client, "_down_until", time.monotonic() + 600)       # one failure a second ago: ``get_redis`` says «no Redis» for 15 s
    monkeypatch.setattr(redis_client, "_direct_client", direct)
    monkeypatch.setattr(redis_client, "get_redis_direct", REAL_DIRECT)
    assert redis_client.get_redis() is None                    # the shared path is really «down»
    lg.bump(["org-1"], True)
    assert generations(direct, "org-1") == (1, 1)              # the centre counter and the general one are raised through the direct client


def test_bump_never_raises_when_the_direct_call_fails_too(monkeypatch, caplog):
    assert REAL_DIRECT is not None, "redis_client.get_redis_direct is missing"
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: BrokenRedis())
    with caplog.at_level(logging.WARNING):
        lg.bump(["org-1"], False)                                # no exception
        lg.bump(["org-1"], False)                                # inside the retry interval: the failure way, no second line
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "ledger" in r.getMessage().lower()]
    assert len(warnings) == 1                                    # one WARNING an interval (``_warn``)
    assert lg._pending_orgs == {"org-1"} and lg._pending_general is False       # the raise is kept for later
    # the next successful attempt (the interval over) sends it, with the raise of ANOTHER centre
    fake = FakeRedis()
    monkeypatch.setattr(lg, "_direct_blocked_until", float("-inf"))
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: fake)
    lg.bump(["org-2"], True)
    assert generations(fake, "org-1") == (1, 1) and generations(fake, "org-2") == (1, 1)
    assert not lg._pending_orgs and lg._pending_general is False

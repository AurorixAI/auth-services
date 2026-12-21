"""UZ-P0 (server, PostgreSQL): the confirmation of a diagnostic code - what is a guess and what is a state - through the route a browser calls.

Hand count: a guess is a code that exists NOWHERE.  A pending / confirmed code is confirmed (200).  A started, completed, expired, cancelled code is a state a student can meet (400, not counted).
A code with a NUL byte (``%00``) is refused by the database driver before any row is read: it is a 400 as it always was, never a 500 from a second query inside the handler, and not counted.
"""
from datetime import timedelta

import pytest

import src.api.internal_router  # noqa: F401  (import order: avoids a pre-existing router cycle)
from src.auth import router as auth_router
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_diagnostic_invite_cancelled_pg import invite, public_client

pytestmark = [needs_pg, pytest.mark.time_limit(120)]

IP = {"x-real-ip": "203.0.113.55"}


def _confirm(client, code):
    return client.post(f"/api/v1/auth/diagnostic/{code}/confirm", headers=IP)


@pytest.fixture
def misses(monkeypatch):
    seen = []
    real = auth_router._count_diagnostic_code_miss
    monkeypatch.setattr(auth_router, "_count_diagnostic_code_miss", lambda bucket: (seen.append(bucket), real(bucket))[1])
    return seen


def test_a_code_with_a_nul_byte_is_a_400_not_a_500_and_not_a_guess(world, misses):
    client = public_client(world)
    client.raise_server_exceptions = False
    r = _confirm(client, "%00")
    assert r.status_code == 400, r.text
    assert misses == []


def test_only_a_code_that_exists_nowhere_is_a_guess(world, misses):
    client = public_client(world)
    student = world.students[0]
    states = {s: invite(world, student, s, expires_in=timedelta(hours=-1) if s == "expired" else timedelta(hours=24)) for s in ("in_progress", "completed", "expired", "cancelled")}
    for status, row in states.items():
        r = _confirm(client, row.code)
        assert r.status_code == 400, (status, r.text)
    assert misses == []                                   # four states a student can meet: nothing is counted
    pending = invite(world, student, "pending")
    assert _confirm(client, pending.code).status_code == 200 and misses == []
    assert _confirm(client, "NOSUCHCODE").status_code == 400
    assert len(misses) == 1                               # the one that exists nowhere

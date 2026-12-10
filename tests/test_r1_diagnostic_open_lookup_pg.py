"""READY-1 (A1): the open lookup of a diagnostic code (no internal token) does not carry ``org_id`` and ``id`` of the invite; ``student_id``, the name, the class and the status stay
(the screen gives ``student_id`` to ``createSession``). diagnostic-service (a valid ``X-Internal-Service-Token``) gets the whole answer as before.

``confirm`` is NOT changed: the tests pin what it does now (a repeat right after is a success; after the session has started it is 400) - the screen repeats the lookup, not the confirm."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.internal_router import router as internal_router
from src.core.config import get_settings
from src.core.database import get_db
from src.models.auth import DiagnosticInvite

from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(120)]

API = "/api/v1/auth"
INTERNAL = "/api/v1/internal"


def _client(w):
    from src.auth.router import router as auth_router

    app = FastAPI()
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(internal_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: w.db
    return TestClient(app)


def _token():
    return {"X-Internal-Service-Token": get_settings().internal_service_token}


@pytest.fixture
def pending(world, monkeypatch):
    monkeypatch.setattr(get_settings(), "internal_service_token", "r1-test-internal-token")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    row = DiagnosticInvite(
        org_id=world.org.id, student_id=world.students[0].id, created_by=world.admin.id, code=uuid4().hex[:10].upper(),
        class_level=9, diagnostic_type="initial", status="pending", expires_at=now + timedelta(hours=24),
    )
    world.db.add(row)
    world.db.commit()
    world.row = row
    return world


def test_the_open_answer_has_no_org_id_and_no_invite_id_but_keeps_what_the_screen_needs(pending):
    w = pending
    for headers in ({}, {"X-Internal-Service-Token": "wrong"}, {"X-Internal-Service-Token": ""}):
        r = _client(w).get(f"{API}/diagnostic/{w.row.code}", headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert "org_id" not in body and "id" not in body
        assert str(w.org.id) not in r.text and str(w.row.id) not in r.text
        assert body["student_id"] == str(w.students[0].id)
        assert (body["student_first_name"], body["student_last_name"]) == ("Алия", "Каримова")
        assert body["class_level"] == 9 and body["status"] == "pending" and body["diagnostic_type"] == "initial" and body["expires_at"]


def test_the_internal_answer_is_whole_as_before(pending):
    w = pending
    r = _client(w).get(f"{API}/diagnostic/{w.row.code}", headers=_token())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == str(w.row.id) and body["org_id"] == str(w.org.id) and body["student_id"] == str(w.students[0].id)
    assert set(body) == {"id", "student_id", "student_first_name", "student_last_name", "class_level", "diagnostic_type", "status", "org_id", "expires_at"}


def test_a_cancelled_open_answer_has_no_ids_either(pending):
    w = pending
    w.row.status = "cancelled"
    w.row.cancelled_at = datetime.now(timezone.utc).replace(tzinfo=None)
    w.row.cancel_reason = "student_archived"
    w.db.commit()
    body = _client(w).get(f"{API}/diagnostic/{w.row.code}").json()
    assert body["status"] == "cancelled" and body["message"] and "org_id" not in body and "id" not in body and "cancel_reason" not in body


def test_confirm_stays_as_it_is_a_repeat_right_after_is_a_success_and_after_the_start_it_is_400(pending):
    """Pinned, not changed (the screen after «unknown whether it went through» looks the code up first)."""
    w = pending
    client = _client(w)
    first = client.post(f"{API}/diagnostic/{w.row.code}/confirm")
    again = client.post(f"{API}/diagnostic/{w.row.code}/confirm")
    assert first.status_code == 200 and again.status_code == 200
    assert first.json()["status"] == "confirmed" and again.json() == first.json()
    assert set(first.json()) == {"status", "class_level", "student_id"}                  # A-3: the open answer has no ``id`` and no ``org_id`` (as the lookup of the code)
    assert str(w.org.id) not in first.text and str(w.row.id) not in first.text
    internal = client.post(f"{API}/diagnostic/{w.row.code}/confirm", headers=_token())   # a valid internal token: the whole answer as before
    assert internal.status_code == 200 and internal.json()["id"] == str(w.row.id) and internal.json()["org_id"] == str(w.org.id) and internal.json()["student_id"] == str(w.students[0].id)
    assert client.get(f"{API}/diagnostic/{w.row.code}").json()["status"] == "confirmed"

    session = str(uuid4())
    started = client.post(f"{INTERNAL}/diagnostic/{w.row.code}/start", json={"session_id": session}, headers=_token())
    assert started.status_code == 200, started.text
    after = client.post(f"{API}/diagnostic/{w.row.code}/confirm")
    assert after.status_code == 400 and after.json()["detail"] == "Диагностика не найдена или уже начата"
    assert client.get(f"{API}/diagnostic/{w.row.code}").json()["status"] == "in_progress"

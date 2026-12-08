"""LEDGER-FREEZE Г1: the check of the money handed out (``IssuedWatch``) reads the codes SOFTLY and touches only the rows of ITS centre.

Before the part Б a bad code of a group / a membership was answered by the action itself (404 / 422 / 400) and a code of another centre was a 404 - the check must not change a single answer, never be a 500 (a
``ValueError`` of ``UUID()`` in its constructor) and never lock (make wait) a row of a stranger.  One case per place where the check is built (``grep "IssuedWatch("``): the answer with a bad code and with a code
of another centre, and the locking statements of the second ones (none of them names a foreign row).
"""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from sqlalchemy import event

from src.models.auth import Group, OrganizationMember, StudentGroup
from tests.test_payment_carry_over_pg import engine  # noqa: F401  (engine = fixture)
from tests.pg_world import (  # noqa: F401  (fixtures)
    business_today, give_group_price, make_client, make_group, make_student, needs_pg, pg_session, world,
)

pytestmark = [needs_pg, pytest.mark.time_limit(90)]          # a request that queues behind a held lock stops at the lock timeout (1.5 s); the whole test has its own limit (LESSONS 210-211)

API = "/api/v1/auth"
BAD = "not-a-uuid"
ZERO = "00000000-0000-0000-0000-000000000000"


# the answers of the actions themselves: measured on the head before the part Б (``282de66``) for the old places; ``decide_a_series`` (a new road of the part В) answers 404 ``GROUP_NOT_FOUND`` like a stranger's group.
# ``add_student_with_an_opening`` and ``mark_attendance``: a bad code of the group in the path was a ``DataError`` of the action's own read (a 500; it was so before the release 2).  Г1-а: a code that is not a code is a group that is not there -
# the answer of a stranger's group: the mark 404 ``GROUP_NOT_FOUND``, the adding 400 «Группа не найдена» (the table of ``test_a_bad_code_of_an_enrolment_is_answered_like_an_unknown_one`` below).
EXPECTED_BAD = {
    'mark_attendance': (404, 'GROUP_NOT_FOUND'),
    'add_student_with_an_opening': (400, None),
    'decide_a_series': (404, 'GROUP_NOT_FOUND'),
    'openings_batch': (404, 'NOT_FOUND'),
    'openings_batch_preview': (404, 'NOT_FOUND'),
}
EXPECTED_FOREIGN = {
    'mark_attendance': (404, 'GROUP_NOT_FOUND'),
    'add_student_with_an_opening': (400, None),
    'day_off_void': (404, 'DAY_OFF_NOT_FOUND'),
    'decide_a_series': (404, 'GROUP_NOT_FOUND'),
    'excuse_reset': (404, None),
    'excuse_review': (404, None),
    'excuse_review_bulk': (200, None),
    'group_price': (404, None),
    'individual_price': (404, None),
    'lesson_return': (422, 'VERSION_REQUIRED'),
    'opening_put': (404, None),
    'opening_void': (404, None),
    'openings_batch': (404, 'NOT_FOUND'),
    'openings_batch_preview': (404, 'NOT_FOUND'),
    'pause_create': (404, None),
    'pause_patch': (404, None),
    'pause_void': (404, None),
    'payment_create': (404, None),
    'payment_replace': (404, None),
    'payment_restore': (404, None),
    'payment_void': (404, None),
}


def _owner(w):
    return make_client(w, user=w.owner)


def _recording(w):
    """Collect the locking statements (and their parameters) the engine sends."""
    seen = []
    engine = w.db.get_bind()

    def record(conn, cursor, statement, parameters, context, executemany):
        if " FOR " in statement and statement.lstrip().upper().startswith("SELECT"):
            seen.append((statement, str(parameters)))

    event.listen(engine, "before_cursor_execute", record)
    return seen, lambda: event.remove(engine, "before_cursor_execute", record)


def _foreign_membership(w):
    return w.db.query(StudentGroup).filter_by(student_id=w.foreign_student.id, group_id=w.foreign_group.id).one()


def _places(w):
    """``name -> (method, path, body, the places where the code stands)``: every place of ``IssuedWatch(`` that takes a code the caller wrote."""
    fm = str(_foreign_membership(w).id)
    fg = str(w.foreign_group.id)
    today = business_today().isoformat()
    return {
        # place: router.py add_student_to_group (the group in the path is a plain string)
        "add_student_with_an_opening": [
            ("POST", f"{API}/org/groups/{{G}}/students/{w.students[0].id}?mode=add", {"opening_balance": {"debt_amount": 1000, "debt_on": today}}),
        ],
        # place: router._mark_watch (the group of a mark is a plain string; the watch is built before the action for any role that may mark)
        "mark_attendance": [("POST", f"{API}/org/groups/{{G}}/attendance", {"lessonDate": today, "lessonId": "x", "status": "completed", "records": {str(w.students[0].id): "present"}})],
        # place: one_off_router.decide_series (the group and the slot are plain strings)
        "decide_a_series": [("POST", f"{API}/org/groups/{{G}}/series/lesson-x/decision", {"students": "free"})],
        # place: openings_router._watch (the memberships of the rows are plain strings): the preview and the write
        "openings_batch_preview": [("POST", f"{API}/org/opening-balances/batch/preview", {"items": [{"membership_id": "{M}", "version": "x", "clear": True}]})],
        "openings_batch": [("POST", f"{API}/org/opening-balances/batch", {"items": [{"membership_id": "{M}", "version": "x", "clear": True}], "reason": "проверка кода", "idempotency_key": "11111111-1111-1111-1111-111111111111", "digest": "x"})],
        # places that take a typed code (a bad one is a 422 of the framework before the check; a foreign one reaches it)
        "group_price": [("PUT", f"{API}/org/groups/{{GU}}/price", {"amount": 450000})],
        "individual_price": [("PUT", f"{API}/org/memberships/{{MU}}/price-override", {"amount": 300000, "reason": "проверка"})],
        "payment_create": [("POST", f"{API}/org/memberships/{{MU}}/payments", {"amount": 5, "paid_on": today, "method": "cash"})],
        "payment_void": [("POST", f"{API}/org/payments/{{GU}}/void", {"reason": "проверка"})],
        "payment_replace": [("POST", f"{API}/org/payments/{{GU}}/replace", {"amount": 6, "paid_on": today, "reason": "проверка", "method": "cash"})],
        "payment_restore": [("POST", f"{API}/org/payments/{{GU}}/restore", {"reason": "проверка"})],
        "opening_put": [("PUT", f"{API}/org/memberships/{{MU}}/opening-balance", {"debt_amount": 1000, "debt_on": "2026-01-01"})],
        "opening_void": [("POST", f"{API}/org/opening-balances/{{GU}}/void", {"reason": "проверка"})],
        "pause_create": [("POST", f"{API}/org/memberships/{{MU}}/pauses", {"first_day": today, "last_day": (business_today() + timedelta(days=3)).isoformat(), "reason": "проверка"})],
        "pause_patch": [("PATCH", f"{API}/org/pauses/{{GU}}", {"reason": "проверка"})],
        "pause_void": [("POST", f"{API}/org/pauses/{{GU}}/void", {"reason": "проверка"})],
        "day_off_void": [("POST", f"{API}/org/days-off/{{GU}}/void", {"reason": "проверка"})],
        "lesson_return": [("POST", f"{API}/org/groups/{{GU}}/attendance/return", {"lessonDate": today, "lessonId": "x", "reason": "проверка"})],
        "excuse_review": [("POST", f"{API}/org/attendance/excuses/{{GU}}/review", {"decision": "confirmed"})],
        "excuse_reset": [("POST", f"{API}/org/attendance/excuses/{{GU}}/reset", {})],
        "excuse_review_bulk": [("POST", f"{API}/org/attendance/excuses/review-bulk", {"ids": ["{GU}"], "decision": "confirmed"})],
    }, {"G": BAD, "GU": ZERO, "M": BAD, "MU": ZERO}, {"G": fg, "GU": fg, "M": fm, "MU": fm}


def _call(client, method, path, body, codes):
    def sub(value):
        if isinstance(value, str):
            for k, v in codes.items():
                value = value.replace("{" + k + "}", v)
            return value
        if isinstance(value, list):
            return [sub(x) for x in value]
        if isinstance(value, dict):
            return {k: sub(v) for k, v in value.items()}
        return value

    try:
        r = client.request(method, sub(path), json=sub(body))
    except Exception as exc:          # the test client raises what the server did not answer: that is the outcome (a 500 in production)
        return "EXC", type(exc).__name__
    try:
        detail = r.json().get("detail")
    except Exception:
        detail = None
    code = detail.get("code") if isinstance(detail, dict) else None
    return r.status_code, code


def _names(w):
    return list(_places(w)[0])


@pytest.mark.parametrize("place", ["add_student_with_an_opening", "mark_attendance", "decide_a_series", "openings_batch_preview", "openings_batch"])
def test_a_bad_code_is_answered_by_the_action_as_before_the_check(world, place):
    """A code that is not a code (a plain string of the path or of a row of the batch): the answer is the one of the action, as before the part Б (``EXPECTED_BAD``, measured on the head before it) - the check
    neither raises its own error nor changes the code of the answer."""
    places, bad, _ = _places(world)
    (method, path, body), = places[place]
    got = _call(_owner(world), method, path, body, bad)
    assert got == EXPECTED_BAD[place], (place, got)


@pytest.mark.parametrize("place", ["add_student_with_an_opening", "mark_attendance", "decide_a_series", "openings_batch_preview", "openings_batch", "group_price", "individual_price",
                                                                    "payment_create", "payment_void", "payment_replace", "payment_restore", "opening_put", "opening_void", "pause_create",
                                                                    "pause_patch", "pause_void", "day_off_void", "lesson_return", "excuse_review", "excuse_reset", "excuse_review_bulk"])
def test_a_code_of_another_centre_is_answered_as_before_and_no_row_of_a_stranger_is_waited_for(world, engine, place):
    """The codes of the group / the membership / the object of ANOTHER centre: the answer of the action (``EXPECTED_FOREIGN``, measured before the part Б), and the check does not queue behind a row of a stranger:
    another session holds ``FOR UPDATE`` on the foreign group, the foreign membership and the foreign student, the request has one second to wait for a lock (a wait is a failure with the name of the place)."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    places, _, foreign = _places(world)
    (method, path, body), = places[place]
    holder = Session(engine)
    try:
        holder.execute(text("SELECT id FROM groups WHERE id = :g FOR UPDATE"), {"g": world.foreign_group.id})
        holder.execute(text("SELECT id FROM student_groups WHERE group_id = :g FOR UPDATE"), {"g": world.foreign_group.id})
        holder.execute(text("SELECT id FROM students WHERE id = :s FOR UPDATE"), {"s": world.foreign_student.id})
        world.db.execute(text("SET lock_timeout = '1500ms'"))
        got = _call(_owner(world), method, path, body, foreign)
    finally:
        world.db.rollback()
        world.db.execute(text("SET lock_timeout = 0"))
        holder.rollback()
        holder.close()
    assert got == EXPECTED_FOREIGN[place], (place, got)


def test_a_pause_that_overlaps_at_the_final_commit_is_a_409_never_a_500(world, monkeypatch):
    """The catch of ``PauseService.create`` on ITS commit (the exclusion ``ex_membership_pauses_no_overlap``) also stands on the commit the check makes after the action (``guard=pause_overlap_guard``): the overlap
    that slips through is the coded 409 ``PAUSE_OVERLAP`` and nothing is written; any other integrity error is not hidden."""
    from sqlalchemy.exc import IntegrityError

    membership = world.db.query(StudentGroup).filter_by(student_id=world.students[0].id, group_id=world.group.id).one()
    first = business_today() + timedelta(days=2)
    body = {"first_day": first.isoformat(), "last_day": (first + timedelta(days=3)).isoformat(), "reason": "проверка"}
    original = world.db.commit

    def collide(message):
        def commit():
            world.db.rollback()
            raise IntegrityError("INSERT INTO membership_pauses", {}, Exception(message))
        return commit

    monkeypatch.setattr(world.db, "commit", collide('conflicting key value violates exclusion constraint "ex_membership_pauses_no_overlap"'))
    r = _owner(world).post(f"{API}/org/memberships/{membership.id}/pauses", json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PAUSE_OVERLAP", r.text
    monkeypatch.setattr(world.db, "commit", collide("some other constraint"))
    with pytest.raises(IntegrityError):
        _owner(world).post(f"{API}/org/memberships/{membership.id}/pauses", json=body)
    monkeypatch.setattr(world.db, "commit", original)
    r = _owner(world).post(f"{API}/org/memberships/{membership.id}/pauses", json=body)
    assert r.status_code == 201, r.text


def test_a_deadlock_of_the_adding_with_an_opening_keeps_its_old_answer(world, monkeypatch):
    """Before the check the adding with an opening balance answered a deadlock with the plain text of ``_concurrent_edit_or_raise`` (409); inside the check the answer is the same (not the coded error of the check)."""
    from types import SimpleNamespace

    from sqlalchemy.exc import OperationalError

    from src.auth.payments_service import CONCURRENT_EDIT_MESSAGE
    from src.auth.service import AuthService

    def dead(self, *args, **kwargs):
        raise OperationalError("UPDATE", {}, SimpleNamespace(pgcode="40P01"))

    monkeypatch.setattr(AuthService, "add_student_to_group", dead)
    other = make_group(world.db, world.org, world.teacher2, "Вторая")
    world.db.commit()
    r = _owner(world).post(f"{API}/org/groups/{other.id}/students/{world.students[0].id}?mode=add", json={"opening_balance": {"debt_amount": 1000, "debt_on": business_today().isoformat()}})
    assert r.status_code == 409 and r.json()["detail"] == CONCURRENT_EDIT_MESSAGE, r.text


ENROLMENT_PLACES = {
    "add_bad_group": ("POST", "/org/groups/{G}/students/{S}?mode=add", {}),
    "add_bad_group_with_an_opening": ("POST", "/org/groups/{G}/students/{S}?mode=add", {"opening_balance": {"debt_amount": 1000, "debt_on": "2026-01-01"}}),
    "add_bad_student": ("POST", "/org/groups/{GR}/students/{X}?mode=add", {}),
    "add_bad_student_with_an_opening": ("POST", "/org/groups/{GR}/students/{X}?mode=add", {"opening_balance": {"debt_amount": 1000, "debt_on": "2026-01-01"}}),
    "bulk_bad_group": ("POST", "/org/groups/{G}/students/bulk?mode=add", {"student_ids": ["{S}"]}),
    "bulk_bad_student": ("POST", "/org/groups/{GR}/students/bulk?mode=add", {"student_ids": ["{X}"]}),
}


@pytest.mark.parametrize("place", sorted(ENROLMENT_PLACES))
def test_a_bad_code_of_an_enrolment_is_answered_like_an_unknown_one(world, place):
    """LEDGER-FREEZE Г1-а: a code of a group or a student that is not a code is a group / a student that is not there: the answer is the one of a well-formed code of nobody (measured on ``282de66``: a ``DataError``, a 500;
    an unknown group: 400 «Группа не найдена», an unknown student: 400 «Ученик не найден»; the bulk: a line of ``skipped_details``).  A bad code is never an exception."""
    method, path, body = ENROLMENT_PLACES[place]
    ids = {"S": str(world.students[0].id), "GR": str(world.group.id)}

    def ask(code):
        codes = {**ids, "G": code, "X": code}

        def sub(value):
            if isinstance(value, str):
                for k, v in codes.items():
                    value = value.replace("{" + k + "}", v)
                return value
            if isinstance(value, list):
                return [sub(x) for x in value]
            if isinstance(value, dict):
                return {k: sub(v) for k, v in value.items()}
            return value

        r = _owner(world).request(method, f"{API}{sub(path)}", json=sub(body))
        world.db.rollback()
        return r.status_code, r.json(), code

    bad_status, bad_body, _ = ask(BAD)
    zero_status, zero_body, _ = ask(ZERO)
    assert bad_status == zero_status == (200 if place.startswith("bulk") else 400), (bad_status, bad_body)
    dump = lambda b, c: json.dumps(b, ensure_ascii=False).replace(c, "<code>")          # noqa: E731
    assert dump(bad_body, BAD) == dump(zero_body, ZERO)
    if not place.startswith("bulk"):
        assert bad_body == {"detail": "Ученик не найден" if "student" in place else "Группа не найдена"}


@pytest.mark.parametrize("branch", ["watched", "no_check"])
def test_a_deadlock_on_a_mark_is_the_coded_409_to_repeat_on_both_branches(world, monkeypatch, branch):
    """LEDGER-FREEZE Г1-б (through the HTTP client of the application): a deadlock inside the check of the money handed out (``deadlock_as_409`` -> ``ConcurrentEdit``) and the same deadlock on the branch with no check (nobody's mark
    changes: the plain ``save()``) are ONE answer on the road itself: 409 ``CONCURRENT_EDIT`` with the text «повторите», nothing is written (a rollback) - not a 500."""
    from types import SimpleNamespace

    from sqlalchemy.exc import OperationalError

    from src.auth.payments_service import CONCURRENT_EDIT_MESSAGE
    from src.auth.service import AuthService

    def dead(self, *args, **kwargs):
        raise OperationalError("UPDATE", {}, SimpleNamespace(pgcode="40P01"))

    monkeypatch.setattr(AuthService, "save_group_attendance", dead)
    records = {str(world.students[0].id): "present"} if branch == "watched" else {}          # an empty mark changes nobody's: no watch
    r = _owner(world).post(f"{API}/org/groups/{world.group.id}/attendance", json={"lessonDate": business_today().isoformat(), "lessonId": "x", "status": "completed", "records": records})
    assert r.status_code == 409 and r.json()["detail"] == {"code": "CONCURRENT_EDIT", "message": CONCURRENT_EDIT_MESSAGE}, r.text

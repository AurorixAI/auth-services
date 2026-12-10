"""READY-1 rev3 (A-1, A-2): an operator cancel (statement_timeout, 57014) in the middle of a MONEY write, driven over HTTP through the real application (its handler, its fuse).

A-1 - a save of a payroll sheet holds the locks of the teacher's money and of the basis; the cancel inside the list of unfinished lessons must END the request (503, nothing saved), not roll the
      locks back and go on.  A second request of the same sheet waits for the lock and goes through only after the first one is over.
A-2 - the text of the 503 says «Не сохранено» only when nothing was committed by the request; a cancel after the commit of a payment says the action is saved.
The cancel is a real one: ``SET LOCAL statement_timeout`` + ``pg_sleep`` inside the transaction of the request (the transaction is really aborted, as after a real cancel)."""
import threading
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from src.auth.payments_service import PaymentService
from src.auth.service import AuthService
from src.core.database import get_db
from src.core.db_timezone import utc_connect_args
from src.models.auth import PayrollSheet, StudentPayment

from tests.pg_world import DB_URL, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import D, TODAY, e1_world, fixed_today, membership  # noqa: F401  (fixtures)
from tests.test_payroll_pg import lesson, owner, pay_calendar, pct, previous_month, seed_rates

pytestmark = [needs_pg, pytest.mark.time_limit(120)]

API = "/api/v1/auth"
WRITE_NOT_SAVED = "Не сохранено, повторите"
WRITE_SAVED = "Действие сохранено, но сервер не успел показать результат — обновите страницу"


@pytest.fixture
def real_app(world):
    """The real application (``main_v2.app``: fuse, handlers) with a session of its own per request, as the real ``get_db`` gives; the identity of the owner."""
    from src.api import main_v2
    from src.auth.dependencies import get_current_active_user_payload

    engine = create_engine(DB_URL, connect_args=utc_connect_args(DB_URL))
    factory = sessionmaker(engine, autoflush=False)

    def own_db():
        db = factory()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    payload = {"sub": str(world.owner.id), "role": "owner", "type": "access", "org_id": str(world.org.id), "org_role": "owner"}
    main_v2.app.dependency_overrides[get_db] = own_db
    main_v2.app.dependency_overrides[get_current_active_user_payload] = lambda: payload
    try:
        yield lambda: TestClient(main_v2.app, raise_server_exceptions=False)
    finally:
        main_v2.app.dependency_overrides.pop(get_db, None)
        main_v2.app.dependency_overrides.pop(get_current_active_user_payload, None)
        engine.dispose()


def count(sql, **params):
    """A fresh connection: what is really in the database."""
    engine = create_engine(DB_URL, poolclass=NullPool, connect_args=utc_connect_args(DB_URL))
    try:
        with engine.connect() as conn:
            return conn.execute(text(sql), params).scalar()
    finally:
        engine.dispose()


def cancel(db):
    """What the operator does at ``statement_timeout``: the statement is cut after 0.5 s, the transaction is aborted (a real 57014 ``OperationalError`` is raised)."""
    db.execute(text("SET LOCAL statement_timeout = 500"))
    db.execute(text("SELECT pg_sleep(3)"))


# ---- A-1: the sheet ------------------------------------------------------------------------------------------------------------------------------------------------------------------


def _sheet_world(world):
    m = previous_month()
    s0, s1, s2 = world.students
    for n in range(1, 6):
        lesson(world, m.d(n), {s: "present" for s in world.students})
    for s in world.students:
        pay_calendar(world, s, m.first, m.last)
    seed_rates(world, [pct(world)])
    look = owner(world).post(f"{API}/org/payroll/months/{m.label}/calculate", json={"teacher_ids": [str(world.teacher.id)]})
    assert look.status_code == 200, look.text
    return m, {"month": m.label, "teacher_id": str(world.teacher.id), "expected_fingerprint": look.json()["sheets"][0]["source_fingerprint"]}


def _sheets(world, m):
    return count("SELECT count(*) FROM payroll_sheets WHERE org_id = :o AND teacher_id = :t AND period_month = :m", o=str(world.org.id), t=str(world.teacher.id), m=m.first)


def test_a1_a_cancel_inside_the_open_lessons_ends_the_save_and_the_second_request_waits_for_the_lock(world, real_app, monkeypatch):
    m, body = _sheet_world(world)
    original = AuthService.get_open_attendance_actions
    events, a_in, lock = [], threading.Event(), threading.Lock()
    calls = {"n": 0}

    def cancelled_once(self, *args, **kwargs):
        with lock:
            calls["n"] += 1
            mine = calls["n"]
        if mine == 1:
            events.append("A: in the list of open lessons")
            a_in.set()
            try:
                cancel(self.db)
            finally:
                events.append("A: cancelled")
        else:
            events.append("B: in the list of open lessons")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(AuthService, "get_open_attendance_actions", cancelled_once)
    answers = {}

    def first():
        answers["A"] = real_app().post(f"{API}/org/payroll/sheets", json=body)

    t = threading.Thread(target=first, daemon=True)
    t.start()
    assert a_in.wait(20)
    answers["B"] = real_app().post(f"{API}/org/payroll/sheets", json=body)      # the same teacher, the same month, while A is inside the cancelled read: it waits for the lock of A
    t.join(30)
    assert not t.is_alive()
    a, b = answers["A"], answers["B"]
    assert a.status_code == 503 and a.json()["detail"] == WRITE_NOT_SAVED and a.json()["code"] == "db_timeout" and a.headers["retry-after"] == "5", a.text
    assert b.status_code == 201, b.text                                          # B went through the lock after A was over and saved the sheet
    assert events.index("A: cancelled") < events.index("B: in the list of open lessons"), events          # B never read inside A's transaction: the locks of A were held up to its end
    assert _sheets(world, m) == 1                                                # one sheet: B's; A saved nothing
    assert count("SELECT count(*) FROM payroll_sheet_revisions WHERE sheet_id = :s", s=b.json()["id"]) == 1


def test_a1_the_cancel_alone_saves_nothing_and_a_repeat_goes_through(world, real_app, monkeypatch):
    m, body = _sheet_world(world)
    original = AuthService.get_open_attendance_actions
    state = {"cancel": True}

    def maybe(self, *args, **kwargs):
        if state["cancel"]:
            cancel(self.db)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(AuthService, "get_open_attendance_actions", maybe)
    r = real_app().post(f"{API}/org/payroll/sheets", json=body)
    assert r.status_code == 503 and r.json()["detail"] == WRITE_NOT_SAVED, r.text
    assert _sheets(world, m) == 0
    state["cancel"] = False
    again = real_app().post(f"{API}/org/payroll/sheets", json=body)
    assert again.status_code == 201, again.text
    assert _sheets(world, m) == 1


def test_a1_any_other_failure_of_the_list_stays_as_it_was_the_save_goes_on_with_the_old_answer_kept(world, real_app, monkeypatch):
    """Not a limit of the database: a failed list is «unknown» (Money-1 A6) - the save is not stopped by it, as before the change."""
    m, body = _sheet_world(world)

    def broken(self, *args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(AuthService, "get_open_attendance_actions", broken)
    r = real_app().post(f"{API}/org/payroll/sheets", json=body)
    assert r.status_code == 201, r.text
    assert _sheets(world, m) == 1


def test_a1_the_read_of_the_page_keeps_the_unknown_answer_on_a_cancel(world, monkeypatch):
    """The overview is a read that holds no lock: a cancelled list is still «could not be checked», not a 503 of the whole page."""
    from sqlalchemy.exc import OperationalError

    from src.auth.payroll_service import PayrollService

    class Orig(Exception):
        pgcode = "57014"

    def cancelled(self, *args, **kwargs):
        raise OperationalError("SELECT 1", {}, Orig("canceling statement due to statement timeout"))

    monkeypatch.setattr(AuthService, "get_open_attendance_actions", cancelled)
    m = previous_month()
    svc = PayrollService(world.db)
    assert svc._open_lessons(str(world.org.id), m.first, m.last) is None
    with pytest.raises(OperationalError):
        svc._open_lessons(str(world.org.id), m.first, m.last, under_locks=True)


# ---- A-2: the text of the 503 of a payment -------------------------------------------------------------------------------------------------------------------------------------------


def _payment(real_app, m, key, amount=100_000):
    return real_app().post(f"{API}/org/memberships/{m.id}/payments", json={"amount": amount, "paid_on": TODAY.isoformat(), "method": "cash"}, headers={"Idempotency-Key": key})


def _payments(world):
    return count("SELECT count(*) FROM student_payments WHERE org_id = :o AND amount = 100000", o=str(world.org.id))


def test_a2_a_cancel_before_the_commit_says_not_saved_and_the_repeat_with_the_same_key_goes_through(world, fixed_today, real_app, monkeypatch):
    m = e1_world(world)
    key = str(uuid4())
    original = PaymentService._save_snapshot
    state = {"cancel": True}

    def maybe(self, *args, **kwargs):
        if state["cancel"]:
            cancel(self.db)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(PaymentService, "_save_snapshot", maybe)
    r = _payment(real_app, m, key)
    assert r.status_code == 503 and r.json()["detail"] == WRITE_NOT_SAVED and r.headers["retry-after"] == "5", r.text
    assert _payments(world) == 0
    state["cancel"] = False
    again = _payment(real_app, m, key)                   # the key went back with the row: the repeat is a new payment
    assert again.status_code == 201, again.text
    assert _payments(world) == 1


def test_a2_a_cancel_while_the_answer_is_built_is_still_before_the_commit_the_commit_is_held_until_the_check_is_settled(world, fixed_today, real_app, monkeypatch):
    """``create_payment`` commits inside ``commits_held`` (issued_check.around): the REAL commit comes after ``_created``, so a cancel there leaves nothing in the database - and says so."""
    m = e1_world(world)
    key = str(uuid4())
    original = PaymentService._created

    def cancelled(self, *args, **kwargs):
        cancel(self.db)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(PaymentService, "_created", cancelled)
    r = _payment(real_app, m, key)
    assert r.status_code == 503 and r.json()["detail"] == WRITE_NOT_SAVED, r.text
    assert _payments(world) == 0


def test_a2_a_cancel_after_the_real_commit_says_saved_and_the_repeat_is_the_duplicate_of_the_first(world, fixed_today, real_app, monkeypatch):
    """The first read of the database after the real commit of the payment (the place where the notices go out) is cut by the limit."""
    from src.auth import money_effects

    m = e1_world(world)
    key = str(uuid4())
    original = money_effects.run_after_commit
    state = {"cancel": True}

    def maybe(db):
        original(db)
        if state["cancel"]:
            cancel(db)                                   # the payment is committed: a new transaction of the same request is cut

    monkeypatch.setattr(money_effects, "run_after_commit", maybe)
    r = _payment(real_app, m, key)
    assert r.status_code == 503 and r.json()["detail"] == WRITE_SAVED and r.headers["retry-after"] == "5" and r.json()["code"] == "db_timeout", r.text
    assert _payments(world) == 1                          # the payment IS in the database
    state["cancel"] = False
    again = _payment(real_app, m, key)
    assert again.status_code == 409 and "DUPLICATE_PAYMENT" in again.text, again.text       # as it was: the same key is the same payment, not a second one
    assert _payments(world) == 1


def test_a2_a_read_cancelled_after_nothing_is_the_read_text_and_a_savepoint_is_not_a_commit(world, real_app, monkeypatch):
    """A release of a savepoint is not a commit of the request: only a real commit changes the text."""
    from src.core import overload

    token = overload._COMMITS.set([])
    try:
        db = sessionmaker(create_engine(DB_URL, poolclass=NullPool, connect_args=utc_connect_args(DB_URL)), autoflush=False)()
        try:
            with db.begin_nested():
                db.execute(text("SELECT 1"))
            assert overload.committed_in_request() is False
            db.commit()
            assert overload.committed_in_request() is True
        finally:
            db.close()
    finally:
        overload._COMMITS.reset(token)


# ---- A-5: one-off and release scripts have no limits of a request ------------------------------------------------------------------------------------------------------------------


def test_a5_no_script_takes_the_engine_with_the_limits_of_a_request():
    import pathlib
    import re

    scripts = sorted(pathlib.Path("scripts").glob("*.py"))
    taken = [p.name for p in scripts if re.search(r"from src\.core\.database import[^\n]*\bengine\b", p.read_text(encoding="utf-8"))]
    taken = [name for name in taken if name != "sweep_exam_releases.py"]       # the sweep of the exam release is a job of the product: seconds, every minute - it keeps the limits
    assert taken == [], f"{taken}: a script that runs longer than a request must build its engine with make_engine(limits=False)"
    for name in ("lr_read_probe", "pay_tails_before_after", "payf_payroll_report", "payroll_basis_before_after", "w1_only_teachers_cleanup", "money_reconcile"):
        assert "make_engine(limits=False)" in pathlib.Path(f"scripts/{name}.py").read_text(encoding="utf-8"), name

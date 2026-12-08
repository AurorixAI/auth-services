"""Shared PostgreSQL fixture for the N13 P1 tests (attendance, excuses, groups).

Runs only on the disposable ``a2_auth`` database (A2_AUTH_TEST_DATABASE_URL):
SQLite silently skips anything with JSONB, so these tests never use it.
Every world gets its own organisations, so tests never see each other's rows.
"""
import os
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from src.core.db_timezone import utc_connect_args
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("SECRET_KEY", "test-secret-key-must-be-at-least-32-chars-ok")
os.environ.setdefault("JWT_SECRET_KEY", "test-jwt-secret-key-must-be-at-least-32")
os.environ.setdefault("APP_ENV", "testing")
os.environ.setdefault("DATABASE_URL", "postgresql://algo:algo@localhost:5432/algo_test")

from src.auth.schemas import (  # noqa: E402
    ReconcileMissedLessonRequest,
    StartAttendanceRequest,
)
from src.auth.ops_schemas import SaveAttendanceRequestB  # noqa: E402
from src.auth import business_clock as bc  # noqa: E402
from src.auth.service import BUSINESS_TIMEZONE, AuthService  # noqa: E402
from src.models.auth import (  # noqa: E402
    Group,
    GroupAttendance,
    Organization,
    OrganizationMember,
    Student,
    StudentGroup,
    User,
)
from tests.dbguard import is_a2_db as _is_a2_db  # noqa: E402

DB_URL = os.getenv("A2_AUTH_TEST_DATABASE_URL")
needs_pg = pytest.mark.skipif(not DB_URL, reason="Requires disposable A2 auth PostgreSQL")

# Every student of the world is enrolled long before any lesson a test builds from the real or the pinned clock.
ENROLLED_SINCE = datetime(2026, 1, 1, 6, 0)

# A 24-hour slot makes "start lesson today" independent of the wall clock.
LIVE_SLOT = "live-today"


def business_today() -> date:
    """The business day - the SAME the code under test sees (``ps.business_today``, which ``fixed_today`` freezes): a helper that builds "yesterday's lesson" from the
    real clock while the service runs on a frozen one makes a test depend on the date and the hour it runs at."""
    from src.auth import payment_status as ps

    return ps.business_today()


def make_user(db, role="teacher", name="Иван"):
    user = User(
        email=f"{uuid4()}@n13.invalid",
        password_hash="synthetic-only",
        first_name=name,
        last_name=role.capitalize(),
        role=role,
    )
    db.add(user)
    db.flush()
    return user


def make_org(db, name="N13 org"):
    org = Organization(name=name, status="active")
    db.add(org)
    db.flush()
    return org


def make_member(db, org, user, org_role):
    db.add(OrganizationMember(org_id=org.id, user_id=user.id, org_role=org_role, is_active=True))
    db.flush()


def make_group(db, org, teacher, name="Группа"):
    schedule = [
        {"id": f"s{day}", "dayOfWeek": day, "startTime": "10:00", "endTime": "11:00", "format": "offline"}
        for day in range(1, 8)
    ] + [
        {
            "id": LIVE_SLOT,
            "dayOfWeek": business_today().isoweekday(),
            "startTime": "00:00",
            "endTime": "23:59",
            "format": "offline",
        }
    ]
    group = Group(org_id=org.id, name=name, class_level=9, teacher_id=teacher.id, schedule=schedule)
    db.add(group)
    db.flush()
    return group


def make_student(db, org, group, first="Алия", last="Каримова", display_id=None):
    student = Student(
        org_id=org.id, first_name=first, last_name=last, class_level=9, group_id=group.id, display_id=display_id
    )
    db.add(student)
    db.flush()
    db.add(
        StudentGroup(
            student_id=student.id,
            group_id=group.id,
            is_active=True,
            joined_at=ENROLLED_SINCE,          # LESSONS 76: a fixed day, not «now - 60 days» (that falls inside the previous month at the end of a month and after any pinned date later)
        )
    )
    db.flush()
    return student


@pytest.fixture
def pg_session():
    assert DB_URL and _is_a2_db(DB_URL), "Use only the disposable a2_auth database"
    engine = create_engine(DB_URL, connect_args=utc_connect_args(DB_URL))
    Organization.metadata.create_all(engine)
    # autoflush=False like production (src/core/database.py): a test must flush what its next query has to see, or the code under test must
    with sessionmaker(engine, autoflush=False)() as db:
        yield db
    engine.dispose()


@pytest.fixture
def world(pg_session, monkeypatch):
    """Org with owner, admin, two teachers, a group of three students, and a second org."""
    db = pg_session
    # Cancelling a lesson would ask exam-service; it is out of scope here.
    monkeypatch.setattr(AuthService, "_sync_exam_lesson_cancellation", lambda self, **kw: None)
    org, other_org = make_org(db), make_org(db, "Foreign org")
    owner, admin = make_user(db, "owner"), make_user(db, "admin")
    teacher, teacher2 = make_user(db, "teacher", "Пётр"), make_user(db, "teacher", "Мария")
    foreign_admin = make_user(db, "admin")
    for user, role in ((owner, "owner"), (admin, "admin"), (teacher, "teacher"), (teacher2, "teacher")):
        make_member(db, org, user, role)
    make_member(db, other_org, foreign_admin, "admin")
    group = make_group(db, org, teacher)
    students = [
        make_student(db, org, group, "Алия", "Каримова", "N13-001"),
        make_student(db, org, group, "Бек", "Юсупов", "N13-002"),
        make_student(db, org, group, "Дана", "Орлова", "N13-003"),
    ]
    foreign_group = make_group(db, other_org, foreign_admin, "Чужая")
    foreign_student = make_student(db, other_org, foreign_group, "Чужой", "Ученик", "N13-900")
    db.commit()
    return SimpleNamespace(
        db=db, svc=AuthService(db), org=org, other_org=other_org, owner=owner, admin=admin,
        teacher=teacher, teacher2=teacher2, foreign_admin=foreign_admin, group=group, students=students,
        foreign_group=foreign_group, foreign_student=foreign_student,
    )


# ---- prices (ROADMAP #105): fixtures write the rows the price code reads -----------------------------

EPOCH = date(2000, 1, 1)  # "it has always been so": the valid_from of the migrated prices


def give_price(db, membership, amount, *, reason="тест", valid_from=EPOCH):
    """The individual price of a membership from ``valid_from`` (default: always); ``amount=None`` removes every
    exception of the membership - it then follows the price of its group (or has none)."""
    from src.models.auth import MembershipPriceOverride

    if amount is None:
        db.query(MembershipPriceOverride).filter_by(membership_id=membership.id).delete()
    else:
        row = db.query(MembershipPriceOverride).filter_by(membership_id=membership.id, valid_from=valid_from).first()
        if row is None:
            db.add(MembershipPriceOverride(membership_id=membership.id, amount=amount, valid_from=valid_from,
                                           reason=reason, created_at=bc.utc_now()))
        else:
            row.amount, row.reason = amount, reason
    db.commit()


def give_group_price(db, group, amount, valid_from=EPOCH, note=None):
    """The price of a group from ``valid_from`` (default: always); ``amount=None`` removes the whole history."""
    from src.models.auth import GroupPrice

    if amount is None:
        db.query(GroupPrice).filter_by(group_id=group.id).delete()
    else:
        row = db.query(GroupPrice).filter_by(group_id=group.id, valid_from=valid_from).first()
        if row is None:
            db.add(GroupPrice(group_id=group.id, amount=amount, valid_from=valid_from, note=note,
                              created_at=bc.utc_now()))
        else:
            row.amount = amount
    db.commit()


# ---- lesson helpers (go through the real service paths) --------------------


def past_lesson(offset_days=1):
    day = business_today() - timedelta(days=offset_days)
    return day, f"s{day.isoweekday()}"


def reconcile(w, offset_days=1, group=None):
    """Admin opens a missed past lesson; returns (date, lesson_id)."""
    day, lesson_id = past_lesson(offset_days)
    w.svc.reconcile_missed_group_attendance(
        str(w.org.id), str((group or w.group).id),
        StartAttendanceRequest(lessonDate=day, lessonId=lesson_id),
        reconciled_by=str(w.admin.id), is_org_admin=True, money_right=True,
    )
    return day, lesson_id


def shown_version(w, day, lesson_id, group=None):
    """The version of the lesson record the journal screen would show (None: no record yet - nothing to send)."""
    w.db.expire_all()
    row = w.db.query(GroupAttendance).filter_by(group_id=(group or w.group).id, lesson_date=str(day), lesson_id=lesson_id).first()
    return int(row.version or 1) if row else None


def save(w, day, lesson_id, records, *, status="in_progress", actor=None, is_admin=True, **extra):
    actor = actor or w.admin
    return w.svc.save_group_attendance(
        str(w.org.id), str(w.group.id),
        SaveAttendanceRequestB(
            lessonDate=day, lessonId=lesson_id, status=status,
            records={s.id: st for s, st in records},
            **{"expectedVersion": shown_version(w, day, lesson_id), **extra},           # G-11: the screen sends the version it saw
        ),
        marked_by=str(actor.id), is_org_admin=is_admin, is_org_manager=is_admin, money_right=True,
    )


def excused_lesson(w, reason="Болел, написал в Telegram", offset_days=1, complete=False, **extra):
    """A lesson where the first student is excused (pending) and the others present."""
    day, lesson_id = reconcile(w, offset_days)
    s1, s2, s3 = w.students
    records = [(s1, "excused"), (s2, "present"), (s3, "present")]
    save(w, day, lesson_id, records, status="completed" if complete else "in_progress",
         excuseReasons={s1.id: reason}, **extra)
    return day, lesson_id


# ---- HTTP client with a fixed identity -------------------------------------


def make_client(w, user=None, org="own", org_role=None, role=None):
    """TestClient where the *live* identity (what RoleChecker receives) is fixed."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import src.api.internal_router  # noqa: F401  (import order: avoids a pre-existing router cycle)
    from src.auth.attendance_excuses_router import router as excuses_router
    from src.auth.payments_router import router as payments_router
    from src.auth.payroll_router import router as payroll_router
    from src.auth.my_payroll_router import router as my_payroll_router
    from src.auth.dependencies import get_current_active_user_payload
    from src.auth.router import router as auth_router
    from src.core.database import get_db

    org_obj = w.org if org == "own" else w.other_org if org == "other" else None
    user = user or w.admin
    payload = {"sub": str(user.id), "role": role or user.role, "type": "access"}
    if org_obj is not None:
        payload["org_id"] = str(org_obj.id)
        payload["org_role"] = org_role or user.role
    app = FastAPI()
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(excuses_router, prefix="/api/v1")
    app.include_router(payments_router, prefix="/api/v1")
    app.include_router(payroll_router, prefix="/api/v1")
    app.include_router(my_payroll_router, prefix="/api/v1")        # Money-1 V8
    app.dependency_overrides[get_db] = lambda: w.db
    app.dependency_overrides[get_current_active_user_payload] = lambda: payload
    from src.auth.platform_errors import PlatformError, platform_error_handler

    app.add_exception_handler(PlatformError, platform_error_handler)  # as the real application answers (the 410 link_revoked of an invitation)
    from src.auth.payments_service import PaymentError
    from src.auth.platform_errors import payment_error_handler

    app.add_exception_handler(PaymentError, payment_error_handler)  # R3d Д1: a money refusal nobody caught is its own 403 / 4xx, as in the real application
    from sqlalchemy.exc import DataError
    from src.auth.platform_errors import bad_code_handler


    async def bad_code(request, exc):
        w.db.rollback()          # the real application has a session of its own per request (closed after the 500); the tests share ONE session: the failed transaction ends here
        return await bad_code_handler(request, exc)

    app.add_exception_handler(DataError, bad_code)  # ALGO-58: a code in an address that is not a code is a 404 (a 500 before), as in the real application
    return TestClient(app)


@pytest.fixture
def session_clock(monkeypatch):
    """Move the clock of the session logic (src/auth/user_sessions.py) forward: ``session_clock.advance(61)``."""
    from datetime import timedelta as _td

    from src.auth import user_sessions

    real_now, state = user_sessions._now, {"offset": _td()}
    monkeypatch.setattr(user_sessions, "_now", lambda: real_now() + state["offset"])

    class Clock:
        @staticmethod
        def advance(seconds):
            state["offset"] += _td(seconds=seconds)

    return Clock


# ---- PAY-2: money that makes a student paid "through" a day (the old tests said «valid_to») ------------------------


def payments_block(db, org, **block):
    """Write the payments settings of the organisation directly (no billing history: «always so»)."""
    from src.models.auth import Organization

    org = db.get(Organization, org.id)
    settings = dict(org.settings or {})
    settings["payments"] = {**settings.get("payments", {}), **block}
    org.settings = settings
    db.commit()


def ensure_billing(w, group=None, price=450_000, accounting_days_ago=75):
    """Make a group billable for a test: the accounting starts before the students joined, the group has a price
    (``price=None``: leave the prices alone)."""
    from src.auth import pricing

    db = w.db
    org = db.get(type(w.org), w.org.id)
    block = (org.settings or {}).get("payments", {}) if isinstance(org.settings, dict) else {}
    if not block.get("accounting_start_date"):
        payments_block(db, org, accounting_start_date=(business_today() - timedelta(days=accounting_days_ago)).isoformat())
    group = group or w.group
    if price is not None and not pricing.load_books(db, [group.id], []).group_price(group.id, business_today()):
        give_group_price(db, group, price)


def money_for(w, membership_id, *, through=None, lessons=None, on=None, exclude=None):
    """The smallest sum that, paid on ``on`` (default today), makes the account paid through ``through`` (calendar) or
    covers ``lessons`` lessons (lessons mode)."""
    from dataclasses import replace

    from src.auth import billing_ledger as bl
    from src.auth import ledger_service as ls

    on = on or business_today()
    loader = ls.LedgerLoader(w.db, str(w.org.id), business_today())
    loader.load_facts([membership_id])
    inp = loader.build_input(membership_id, exclude_payment=exclude)

    def enough(amount):
        credit = bl.Credit("probe", bl.PAYMENT, on, datetime(9999, 1, 1), amount)
        ledger = bl.run_ledger(replace(inp, credits=tuple(inp.credits) + (credit,)))
        if lessons is not None:
            return ledger.lessons is not None and ledger.lessons.covered >= lessons
        return ledger.covered_through is not None and ledger.covered_through >= through

    low, high = 1, 5_000_000_000
    assert enough(high), "the account cannot be paid that far (no price? the horizon?)"
    while low < high:
        mid = (low + high) // 2
        if enough(mid):
            high = mid
        else:
            low = mid + 1
    return low


def set_paid_through(w, payment, through):
    """PAY-2: make the (one) payment exactly enough to be paid through ``through`` - the same payment with another sum."""
    from src.models.auth import StudentPayment

    row = w.db.get(StudentPayment, payment["id"])
    amount = money_for(w, row.membership_id, through=through, on=row.paid_on, exclude=row.id)
    w.db.query(StudentPayment).filter_by(id=payment["id"]).update({"amount": amount})
    w.db.commit()


# ---- query counter (wave C): the ONE helper; tests compare a small centre with a big one ----------------------------------------------------------


def _engine_of(target):
    """The engine of a ``world`` (SimpleNamespace with ``.db``), of a Session or of an Engine."""
    db = getattr(target, "db", target)
    return db.get_bind() if hasattr(db, "get_bind") else db


def capture_queries(target, fn, rows=False):
    """Run ``fn()`` and return ``(statements, result)``: every SQL statement the engine executed meanwhile (text, in order).
    With ``rows=True`` each item is ``(text, number of rows the statement returned)`` - for "how much data does the path read" assertions."""
    from sqlalchemy import event

    engine = _engine_of(target)
    statements = []

    def before(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    def after(conn, cursor, statement, parameters, context, executemany):
        statements[-1] = (statement, cursor.rowcount)

    event.listen(engine, "before_cursor_execute", before)
    if rows:
        event.listen(engine, "after_cursor_execute", after)
    try:
        result = fn()
    finally:
        event.remove(engine, "before_cursor_execute", before)
        if rows:
            event.remove(engine, "after_cursor_execute", after)
    return statements, result


def count_queries(target, fn):
    """Run ``fn()`` and return ``(number of SQL statements, result)``.

    LESSONS 81: a test asserts that the number does NOT GROW with the size of the centre (a small one against 30-40 groups), not a magic "<= N".
    ``capture_queries`` gives the statements themselves for "no query touches table X" assertions."""
    statements, result = capture_queries(target, fn)
    return len(statements), result


def leave_group(db, org_id, group_id, student_id, actor_id, *, role="owner"):
    """Money-2 T15: the one real way a student leaves a group in tests - ``LeaveService.leave`` (the closing, the settlement hooks, the audit; commits)."""
    from src.auth.leave_service import LeaveService

    return LeaveService(db).leave(str(org_id), str(group_id), str(student_id), str(actor_id), role, None, money=True)

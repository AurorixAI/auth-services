"""Test isolation for the counters behind the rate limits and the login throttle.

No test may reach a real Redis (a developer machine may run one on localhost:6379, and its counters would
leak from run to run), and no in-process counter may leak from one test into the next. A test that wants
Redis behaviour installs its own client by monkeypatching ``src.core.redis_client.get_redis``.
"""
import os
import re
import sys

import pytest

os.environ.setdefault("PAYMENTS_SUMMARY_TTL", "0")  # no summary cache in tests (a test that wants it sets it)


def _own_database_per_xdist_worker():
    """``pytest -n N`` (scripts/test_fast.sh): worker ``gwK`` gets its own copy of every test database, ``<name>_gwK``, created on first use.

    Runs while pytest loads this file - before any test module reads the URLs. CI and a plain run have no ``PYTEST_XDIST_WORKER`` and are not
    touched. Whole files go to one worker (``--dist loadfile``), so the databases the migration tests create by a fixed name never meet."""
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if not worker:
        return
    import psycopg2
    from urllib.parse import urlsplit, urlunsplit

    for var in ("A2_AUTH_TEST_DATABASE_URL", "A5_AUTH_MIGRATION_TEST_DATABASE_URL", "DATABASE_URL"):
        url = os.environ.get(var)
        if not url or not re.search(r"/(a2_auth|a5_auth_migrations)$", url.split("?")[0]):
            continue                                  # an unusual URL: leave it, the guards of the tests refuse it
        parts = urlsplit(url)
        name = f"{parts.path.lstrip('/')}_{worker}"
        maintenance = urlunsplit(parts._replace(scheme="postgresql", path="/postgres"))
        conn = psycopg2.connect(maintenance)
        conn.autocommit = True
        try:
            with conn.cursor() as cursor:
                cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
                if cursor.fetchone() is None:
                    cursor.execute(f'CREATE DATABASE "{name}"')
        finally:
            conn.close()
        os.environ[var] = urlunsplit(parts._replace(path=f"/{name}"))


_own_database_per_xdist_worker()


from tests import hang_guard  # noqa: E402  (a hang is a failure with a name: see the head of the file)


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    """The real terminal (not the captured stderr): a mark of a hang must show at once."""
    writer = config.pluginmanager.get_plugin("terminalreporter")
    hang_guard.REAL_OUT = getattr(writer, "_tw", None) and getattr(writer._tw, "_file", None) or None


def _limited(item):
    return hang_guard.time_limit(hang_guard.limit_for(item), item.nodeid)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_setup(item):
    with _limited(item):
        yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    with _limited(item):
        yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item, nextitem):
    with _limited(item):
        yield


def _lock_timeout_on_every_engine():
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    event.listen(Engine, "connect", hang_guard.set_lock_timeout)


_lock_timeout_on_every_engine()



def pytest_collection_modifyitems(config, items):
    """Under pytest-xdist only: the longest test files first (measured seconds of ``.github/ci_test_durations.json``), so that a 270-second file does not start
    last and leave three workers waiting for it. Every worker sorts the same way (stable: the order inside a file and between equal weights is kept)."""
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        return
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    try:
        known = json.loads((root / ".github" / "ci_test_durations.json").read_text())
    except (OSError, ValueError):
        return
    default = sorted(known.values())[len(known) // 2] if known else 0.0

    def weight(item):
        return known.get(Path(str(item.fspath)).resolve().relative_to(root).as_posix(), default)

    items.sort(key=lambda item: -weight(item))

@pytest.fixture(autouse=True)
def _no_soft_duplicate_guard(monkeypatch):
    """Tests enter equal payments back to back; the one-minute double-click guard has its own test."""
    try:
        from src.auth import payments_service
    except Exception:  # pragma: no cover - a unit test without the application stack
        yield
        return
    monkeypatch.setattr(payments_service, "SOFT_DUPLICATE_SECONDS", 0)
    yield


@pytest.fixture(autouse=True)
def _isolated_counters(monkeypatch):
    from src.api import rate_limit
    from src.auth import login_throttle
    from src.core import redis_client

    def clear():
        rate_limit._memory_store.clear()
        rate_limit._window_store.clear()
        login_throttle._memory.clear()
        login_throttle._known.clear()

    from src.core import ledger_generation

    redis_client.reset_for_tests()
    ledger_generation.reset_for_tests()
    monkeypatch.setattr(redis_client, "get_redis", lambda: None)
    monkeypatch.setattr(redis_client, "get_redis_direct", lambda: None)
    clear()
    yield
    clear()
    redis_client.reset_for_tests()


@pytest.fixture(autouse=True)
def _legacy_slots_valid_from_the_beginning(request, monkeypatch):
    """LOGIC-B O1: a slot WITHOUT ``validFrom`` follows the day its group was created.  The fixtures of the older tests build groups
    "now" with slots that already had lessons in the past; for them the slot has always been valid.  A test that is about the legacy
    rule itself (``@pytest.mark.legacy_valid_from``) keeps the real one."""
    if request.node.get_closest_marker("legacy_valid_from"):
        yield
        return
    try:
        from src.auth import schedule_rules
    except Exception:  # pragma: no cover - a unit test without the application stack
        yield
        return
    monkeypatch.setattr(schedule_rules, "legacy_valid_from", lambda group: "2000-01-01")
    yield


def pytest_configure(config):
    config.addinivalue_line("markers", "legacy_valid_from: keep the real fallback of a slot without validFrom")
    config.addinivalue_line("markers", "payroll_basis_unset: the centre has NOT chosen the basis of the payroll (the real default); every other test has «за оплаченные уроки»")
    config.addinivalue_line("markers", "load: the result depends on the load of the machine (time, memory); not in the general run, run it alone: pytest -m load")
    config.addinivalue_line("markers", "slow: a long machine check (a few minutes; the pairs of states of a world); it stays in the general run, its own limit is set by time_limit")
    config.addinivalue_line("markers", "time_limit(seconds): the test fails with its name and the stacks of all threads when it runs longer (default 1200 s, tests/hang_guard.py)")
    config.addinivalue_line("markers", "real_bcrypt: the test is about the production cost of the password hash (12), keep it")


@pytest.fixture(autouse=True)
def _payroll_basis_is_paid_for_the_older_tests(request, monkeypatch):
    """PAYROLL-MONTH B1: a centre has NO basis of the payroll until the owner chooses it (the real default: ``None``, the payroll answers 409).  The older tests were written for the one rule
    that existed - «за оплаченные уроки» - and build centres that never chose: for them the default of the key is ``paid`` (as the data update gives it to every centre with a history, B7).  A test
    about the choice itself carries ``@pytest.mark.payroll_basis_unset`` and sees the real default."""
    if request.node.get_closest_marker("payroll_basis_unset"):
        yield
        return
    try:
        import dataclasses

        from src.auth import centre_policy
    except Exception:  # pragma: no cover - a unit test without the application stack
        yield
        return
    key = centre_policy.KEYS[centre_policy.PAYROLL_BASIS]
    monkeypatch.setitem(centre_policy.KEYS, centre_policy.PAYROLL_BASIS, dataclasses.replace(key, default=centre_policy.BASIS_PAID))
    yield


@pytest.fixture(autouse=True)
def _cheap_password_hashes(request, monkeypatch):
    """Two thirds of a database test is bcrypt: every sign-in hashes or verifies at cost 12 (0.3 s each). A test is about the behaviour, not about the
    cost, so passwords are hashed at cost 4 (the minimum) here; the production contexts are untouched, and a test that is about the production cost
    carries ``@pytest.mark.real_bcrypt``."""
    if request.node.get_closest_marker("real_bcrypt"):
        yield
        return
    try:
        from passlib.context import CryptContext

        from src.auth import service
        from src.core import security
    except Exception:  # pragma: no cover - a unit test without the application stack
        yield
        return
    cheap = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=4)
    monkeypatch.setattr(security, "_pwd_context", cheap)
    monkeypatch.setattr(service, "pwd_context", cheap)
    yield


@pytest.fixture(autouse=True)
def _exam_service_has_no_exams(monkeypatch):
    """LOGIC-B O4 / O8: ending a lesson and archiving a group ask exam-service.  No test may reach the network: by default exam-service
    answers "no exams here"; a test of the exam behaviour replaces ``exam_bridge._post`` (``tests/ops_helpers.ExamStub``)."""
    try:
        from src.auth import exam_bridge
    except Exception:  # pragma: no cover - a unit test without the application stack
        yield
        return

    def empty(path, payload):
        if path.endswith("/completion-check") or path.endswith("/archive-impact"):
            return {"ok": True, "exams": []}
        if path.endswith("/completed"):
            return {"ok": True, "released": [], "leftRunning": []}
        return {"ok": True, "releasedExamIds": []}

    monkeypatch.setattr(exam_bridge, "_post", empty)
    # W1 S8: a change of the day / time of a weekly lesson and the stop of a series ask exam-service for the exams of the future dates (``AuthService._fetch_exam_recurring_end_impact``,
    # plain httpx): by default "no exams"; a test of the exam behaviour replaces the two methods (``tests/test_w1_series_pg.py``)
    from src.auth.service import AuthService

    monkeypatch.setattr(AuthService, "_fetch_exam_recurring_end_impact", lambda self, **kw: {"can_end": True, "affected_exam_count": 0, "releasable_exam_count": 0,
                                                                                            "blocked_exam_count": 0, "exams": []})
    monkeypatch.setattr(AuthService, "_release_exam_recurring_end", lambda self, **kw: [])
    yield


_MONEY_CLOCK_FILES = re.compile(r"test_(pay|money|transfer_proration|regime|leave|billing)")


@pytest.fixture(autouse=True)
def _money_tests_have_a_clock_of_their_own(request):
    """LESSONS 212: no test of the money files reads the hour or the weekday of the machine through the business clock.  A test that did not freeze the clock itself
    (``fixed_today``, ``money1_helpers``, ``ops_helpers``, ``bc.set_clock``) stands at 12:00 Tashkent of the real day (``ALGO_RUN_CLOCK`` moves the hour of a whole stress run, as for ``fixed_today``);
    the readings advance by a microsecond, as the frozen clock of ``fixed_today`` does.  A test that sets its own clock replaces this one (``set_clock``)."""
    if not _MONEY_CLOCK_FILES.match(os.path.basename(str(request.node.fspath))):
        yield
        return
    from datetime import datetime, timedelta, timezone

    from src.auth import business_clock as bc

    if bc._clock is not None:                      # already frozen by the test or by a fixture that ran before
        yield
        return
    day = datetime.now(timezone.utc).astimezone(bc.BUSINESS_TIMEZONE).date()
    ticks = [0]

    def moment():
        ticks[0] += 1
        pay2 = sys.modules.get("tests.test_pay2_api_pg")      # ``morning`` / ``clock_at`` of the money tests move the wall time here too
        hour, minute = (int(x) for x in ((pay2.CLOCK_AT["hhmm"] if pay2 is not None else None) or os.environ.get("ALGO_RUN_CLOCK") or "12:00").split(":"))
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=bc.BUSINESS_TIMEZONE) + timedelta(microseconds=ticks[0])

    bc.set_clock(moment)
    try:
        yield
    finally:
        if bc._clock is moment:
            bc.set_clock(None)

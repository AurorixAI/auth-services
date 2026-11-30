"""A hang is a failure with a name (tests/hang_guard.py): the clock of a test, the default limit, the wait for a lock.  Why: the build of 30.11 stood an hour in one shard without a word."""
import os
import time

import pytest

from tests import hang_guard
from tests.pg_world import needs_pg

pytestmark = pytest.mark.time_limit(60)


def test_a_test_that_runs_longer_than_its_limit_fails_with_its_name_and_the_stacks(capfd):
    started = time.perf_counter()
    with pytest.raises(hang_guard.TestHang) as hung:
        with hang_guard.time_limit(1, "tests/x.py::test_waits_forever"):
            time.sleep(30)
    assert time.perf_counter() - started < 5
    assert "tests/x.py::test_waits_forever" in str(hung.value)
    assert "HANG: tests/x.py::test_waits_forever" in capfd.readouterr().err          # and the stacks of all threads went to the log


def test_a_test_inside_its_limit_is_not_touched_and_the_clock_is_off_after_it():
    import signal

    with hang_guard.time_limit(30, "x"):
        time.sleep(0.05)
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0


def test_every_test_has_a_limit_the_marker_wins_the_default_is_20_minutes(request):
    assert hang_guard.limit_for(request.node) == 60.0           # this file's marker
    assert hang_guard.DEFAULT_LIMIT == 1200


@needs_pg
def test_a_wait_for_a_lock_ends_with_an_error_not_with_a_silence(monkeypatch):
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import OperationalError

    monkeypatch.setattr(hang_guard, "LOCK_TIMEOUT_SECONDS", 1)
    engine = create_engine(os.environ["A2_AUTH_TEST_DATABASE_URL"])
    try:
        with engine.connect() as holder, engine.connect() as waiter:
            holder.execute(text("SELECT pg_advisory_lock(424242)"))
            started = time.perf_counter()
            with pytest.raises(OperationalError):
                waiter.execute(text("SELECT pg_advisory_lock(424242)"))
            assert time.perf_counter() - started < 10
            holder.execute(text("SELECT pg_advisory_unlock(424242)"))
    finally:
        engine.dispose()

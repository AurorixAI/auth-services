"""A hang is a failure with a name (tests/hang_guard.py): the clock of a test, the default limit, the wait for a lock.  Why: the build of 30.11 stood an hour in one shard without a word."""
import io
import os
import subprocess
import sys
import textwrap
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


def test_the_mark_of_a_hang_goes_at_once_to_the_real_terminal_not_to_the_captured_stderr():
    real = io.StringIO()
    with pytest.raises(hang_guard.TestHang):
        with hang_guard.time_limit(1, "tests/x.py::test_waits", out=real):
            time.sleep(30)
    lines = [line for line in real.getvalue().splitlines() if line.startswith("::error")]
    assert lines == ["::error title=pytest hang::tests/x.py::test_waits ran longer than 1 s"]


def _child(code: str, timeout: float = 30):
    script = "import sys\nsys.path.insert(0, %r)\nfrom tests import hang_guard\n" % os.getcwd() + textwrap.dedent(code)
    return subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=timeout, cwd=os.getcwd())


def test_a_hang_the_signal_cannot_reach_is_stopped_hard_with_the_name_and_the_stacks():
    started = time.perf_counter()
    done = _child("""
        import signal, time
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})       # the main thread does not hear the clock
        with hang_guard.time_limit(1, "tests/x.py::test_stuck_in_c", grace=1, out=sys.stdout):
            time.sleep(60)
        """)
    assert done.returncode == 70, (done.returncode, done.stdout, done.stderr)
    assert "::error title=pytest hang (hard stop)::tests/x.py::test_stuck_in_c ran longer than 1 s" in done.stdout
    assert "Thread" in done.stdout or "most recent call first" in done.stdout          # the stacks of all threads
    assert time.perf_counter() - started < 10


def test_a_hang_outside_the_main_thread_is_also_stopped_hard():
    done = _child("""
        import threading, time
        def work():
            with hang_guard.time_limit(1, "tests/x.py::test_in_thread", grace=1, out=sys.stdout):
                time.sleep(60)
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
        """)
    assert done.returncode == 70, (done.returncode, done.stdout, done.stderr)
    assert "hang (hard stop)::tests/x.py::test_in_thread" in done.stdout


def test_no_false_hard_stop_after_phases_that_ended_in_time():
    done = _child("""
        import time
        for n in range(3):
            with hang_guard.time_limit(1, "tests/x.py::test_fast_%d" % n, grace=1, out=sys.stdout):
                time.sleep(0.05)
        time.sleep(3)                                  # longer than limit + grace of every phase that is over
        """)
    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    assert "::error" not in done.stdout + done.stderr


def test_a_test_that_replaces_time_monotonic_inside_a_phase_does_not_stop_the_process():
    """A fresh machine of CI: the clock reads small numbers; a test (test_k2_2_reset_pg) sets ``time.monotonic`` to a faked value; the watchdog woke up by the next phase and saw «the deadline is gone» (exit 70)."""
    done = _child("""
        import time
        with hang_guard.time_limit(30, "tests/x.py::test_fakes_the_clock", grace=30, out=sys.stdout):
            real = time.monotonic
            time.monotonic = lambda: 1e12                      # far beyond any deadline read from the real clock
            try:
                with hang_guard.time_limit(30, "tests/x.py::test_the_next_phase", grace=30, out=sys.stdout):
                    pass                                       # opened and closed: the watchdog wakes up and looks at its phases
                time.sleep(0.5)
            finally:
                time.monotonic = real
        """)
    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    assert "::error" not in done.stdout + done.stderr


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

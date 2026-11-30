"""A test that hangs must fail with its own name and the stacks of all threads, not stand still until the job of the build is stopped after an hour.

* ``time_limit(seconds)`` - a signal of the clock (``SIGALRM``) in the main thread raises ``TestHang`` in the test (setup, call and teardown each get the limit).
  The default is ``DEFAULT_LIMIT`` (no honest test of this suite runs longer; the longest, a property test, is minutes); a file or a test sets its own, tighter one with
  ``@pytest.mark.time_limit(n)`` / ``pytestmark = pytest.mark.time_limit(n)``.
* ``set_lock_timeout`` - a session of Postgres of a test waits for a lock at most ``LOCK_TIMEOUT_SECONDS`` (a thread of a test that waits for a lock of a session nobody will ever
  finish is an error with the name of the lock, not a silence).
No signal where there is none (Windows) or outside the main thread: then the limit is not set, the test runs as before."""
from __future__ import annotations

import contextlib
import faulthandler
import signal
import sys
import threading

DEFAULT_LIMIT = 1200
LOCK_TIMEOUT_SECONDS = 120


class TestHang(Exception):
    __test__ = False


def limit_for(item) -> float:
    marker = item.get_closest_marker("time_limit")
    return float(marker.args[0]) if marker and marker.args else float(DEFAULT_LIMIT)


@contextlib.contextmanager
def time_limit(seconds: float, what: str):
    usable = hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()
    if not usable or seconds <= 0:
        yield
        return

    def on_alarm(signum, frame):
        sys.stderr.write(f"\n=== HANG: {what} ran longer than {seconds:g} s; stacks of all threads ===\n")
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
        raise TestHang(f"{what} ran longer than {seconds:g} s (a hang is a failure with a name)")

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def set_lock_timeout(dbapi_connection, _record) -> None:
    """``Engine`` event ``connect``: only for psycopg2; committed at once, so a rollback of a test does not take the setting back."""
    if "psycopg2" not in type(dbapi_connection).__module__:
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(f"SET lock_timeout = '{LOCK_TIMEOUT_SECONDS}s'")
    finally:
        cursor.close()
    dbapi_connection.commit()

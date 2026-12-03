"""LESSONS 212 (TRANSFER-PRORATION правка 3): the guard of ``tests/conftest.py`` - a test of the money files that froze nothing stands at 12:00 Tashkent whatever the hour of the machine is."""
from datetime import datetime, timezone

import pytest

from src.auth import business_clock as bc


@pytest.mark.time_limit(30)
@pytest.mark.parametrize("machine_hour", [0, 5, 12, 20, 23])
def test_a_test_that_froze_nothing_does_not_read_the_hour_of_the_machine(monkeypatch, machine_hour):
    # the machine says «machine_hour:30 Tashkent» (the real clock of ``business_clock`` is the aware ``datetime.now``); the guard has replaced it before the test began
    real = bc.datetime

    class Machine(real):
        @classmethod
        def now(cls, tz=None):
            return real(2026, 12, 4, machine_hour, 30, tzinfo=bc.BUSINESS_TIMEZONE).astimezone(tz or timezone.utc)

    monkeypatch.setattr(bc, "datetime", Machine)
    now = bc.business_now()
    assert (now.hour, now.minute) == (12, 0) and now.tzinfo is not None
    assert bc.business_today() == now.date() and bc.utc_now().hour == 7


@pytest.mark.time_limit(30)
def test_the_guard_leaves_a_clock_the_test_set_itself():
    moment = datetime(2026, 11, 26, 9, 0, tzinfo=bc.BUSINESS_TIMEZONE)
    bc.set_clock(lambda: moment)
    try:
        assert bc.business_now() == moment
    finally:
        bc.set_clock(None)


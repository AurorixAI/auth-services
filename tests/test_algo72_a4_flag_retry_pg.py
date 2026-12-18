"""ALGO-72 А4 (+ В11): the mark «a day off is not applied completely» is written again (up to three tries, a rollback between them, a pause of 0.2-0.5 s that the test replaces);
after the third failure one ERROR line and the same warning ``DAY_OFF_NOT_APPLIED`` to the person.  Two roads: the return of a group from the archive (``apply_to_group``) and the day off itself (``_apply``)."""
import logging
from uuid import UUID

import pytest
from sqlalchemy.exc import OperationalError

from src.auth import days_off
from src.auth.days_off import DaysOffService
from src.auth.service import AuthService
from src.models.auth import OrgDayOff
from tests.b2_helpers import API, clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.ops_helpers import client, new_group, new_slot
from tests.test_w1_days_off_pg import DAYS, Sync, give, sync, w  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(120)]


class Flaky:
    """The single write of the mark fails ``failures`` times with a lost connection, then goes on."""

    def __init__(self, monkeypatch, failures):
        self.calls, self.pauses, self.failures = 0, 0, failures
        real = DaysOffService._write_incomplete

        def once(service, day_off_id, value):
            self.calls += 1
            if self.calls <= self.failures:
                raise OperationalError("UPDATE org_days_off", {}, Exception("server closed the connection unexpectedly"))
            return real(service, day_off_id, value)

        monkeypatch.setattr(DaysOffService, "_write_incomplete", once)
        monkeypatch.setattr(days_off, "_flag_pause", lambda: setattr(self, "pauses", self.pauses + 1))


def _archived_group_and_day_off(w, monkeypatch):
    group = new_group(w.db, w.org, w.ids, "Ea", "Архивная", w.D, [new_slot("lesson-e", 3, "12:00", "13:00", "2026-10-28")])
    w.db.commit()
    assert client(w, "admin").post(f"{API}/org/groups/{group.id}/archive", json={"reason": "Пауза"}).status_code == 200
    made = client(w, "owner").post(DAYS, json={"dateFrom": "2026-10-28", "dateTo": "2026-10-28", "reason": "Хайит"}).json()
    assert made["complete"] is True

    def boom(self, *a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(DaysOffService, "_run", boom)
    return group, made


def _flag(w, made):
    w.db.expire_all()
    return w.db.query(OrgDayOff).filter_by(id=UUID(made["dayOff"]["id"])).one().incomplete


def test_the_return_of_a_group_writes_the_mark_with_the_second_try(w, monkeypatch):
    group, made = _archived_group_and_day_off(w, monkeypatch)
    flaky = Flaky(monkeypatch, failures=1)
    r = client(w, "admin").post(f"{API}/org/groups/{group.id}/restore", json={})
    assert r.status_code == 200, r.text
    assert [x["code"] for x in r.json()["warnings"]] == ["DAY_OFF_NOT_APPLIED"]
    assert (flaky.calls, flaky.pauses, _flag(w, made)) == (2, 1, True)                    # written with the second try, one pause between the tries


def test_the_return_of_a_group_after_three_failures_is_one_error_line_and_the_same_warning(w, monkeypatch, caplog):
    group, made = _archived_group_and_day_off(w, monkeypatch)
    flaky = Flaky(monkeypatch, failures=3)
    caplog.set_level(logging.ERROR)
    r = client(w, "admin").post(f"{API}/org/groups/{group.id}/restore", json={})
    assert r.status_code == 200, r.text                                                   # not 500
    assert [x["code"] for x in r.json()["warnings"]] == ["DAY_OFF_NOT_APPLIED"] and "Продолжить" in r.json()["warnings"][0]["message"]
    assert (flaky.calls, flaky.pauses, _flag(w, made)) == (3, 2, False)                   # three tries, two pauses (none after the last), the mark is not written
    lines = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.ERROR and "not written" in rec.getMessage()]
    assert len(lines) == 1 and made["dayOff"]["id"] in lines[0], lines


def test_the_day_off_itself_writes_the_mark_with_the_second_try(w, monkeypatch, sync):
    sync.mode = "down"                                                                    # the exam-service does not answer: the day off is not finished
    flaky = Flaky(monkeypatch, failures=1)
    made = give(w, "2026-10-28", reason="Хайит")
    assert made["complete"] is False and made["dayOff"]["incomplete"] is True and "обновите страницу" not in made["summary"]          # the mark is written: no words of a way out are needed
    assert (flaky.calls, flaky.pauses, _flag(w, made)) == (2, 1, True)


def test_the_day_off_itself_after_three_failures_answers_not_complete_and_writes_one_error_line(w, monkeypatch, sync, caplog):
    sync.mode = "down"
    flaky = Flaky(monkeypatch, failures=3)
    caplog.set_level(logging.ERROR)
    made = give(w, "2026-10-28", reason="Хайит")                                          # 201, not 500
    assert made["complete"] is False                                                      # the answer says «not finished» as before
    assert made["dayOff"]["incomplete"] is True                                           # Д-3 VI-7 (А4): the mark did not reach the database, the answer says what the STEP says (before: false - a way out nowhere)
    assert "обновите страницу" in made["summary"] and "«Продолжить»" in made["summary"]          # the way out is in the sentence the screen shows
    assert (flaky.calls, flaky.pauses) == (3, 2)
    assert len([rec for rec in caplog.records if rec.levelno == logging.ERROR and "not written" in rec.getMessage()]) == 1


def test_the_pause_between_the_tries_is_between_a_fifth_and_a_half_of_a_second():
    seen = []
    import time as real_time

    original = real_time.sleep
    try:
        real_time.sleep = lambda s: seen.append(s)
        for _ in range(50):
            days_off._flag_pause()
    finally:
        real_time.sleep = original
    assert len(seen) == 50 and all(0.2 <= s <= 0.5 for s in seen)


@pytest.mark.parametrize("error", [RuntimeError("something else"), ValueError("not a database failure")], ids=["RuntimeError", "ValueError"])
def test_any_other_error_than_a_lost_connection_is_not_retried_and_goes_the_old_way(w, monkeypatch, error):
    """ALGO-72 А4 (remark of the lead): only ``OperationalError`` is retried.  Any other error of the write goes up AT ONCE as before - one call, no pause, no rollback-and-retry, and no ERROR line of «not written» (it is not
    a refused database); the mark is not written."""
    calls = {"n": 0, "pauses": 0}

    def broken(service, day_off_id, value):
        calls["n"] += 1
        raise error

    monkeypatch.setattr(DaysOffService, "_write_incomplete", broken)
    monkeypatch.setattr(days_off, "_flag_pause", lambda: calls.__setitem__("pauses", calls["pauses"] + 1))
    with pytest.raises(type(error)):
        DaysOffService(AuthService(w.db))._set_incomplete(UUID(int=1), True)
    assert calls == {"n": 1, "pauses": 0}

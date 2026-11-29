"""W1 R3 (c) -> DAYOFF-1, the money side (PostgreSQL, no mocks): a hand-made «по вине центра» cancellation on a date of a day off is NOT touched by it - the deduction of the recalculation stays (read through the
ledger / the statement) when the day off is given, when a second day off covers the date and when they are voided; the reason is the author's own.  (Was: the day off turned it into a holiday and took the
deduction, voiding it gave it back - the stage walk M25 found a student's advance 495 000 -> 480 000.)"""
import pytest

from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, build_org, cancel, client, statement
from tests.test_payf_recalc_pg import kind_of, month_world, row_of

pytestmark = needs_pg
DAYS = f"{API}/org/days-off"
DAY = "2026-10-28"                                                        # Wednesday, after the frozen «today» (25.10)


def recalc_days(w, m):
    return [r["date"] for r in statement(w, m)["rows"] if r["type"] == "recalc"]


def reason_of(w, g, day, lesson):
    from src.models.auth import GroupAttendance

    w.db.expire_all()
    return w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day, lesson_id=lesson).one().cancellation_reason


def test_a_day_off_and_its_void_leave_the_centre_cancellation_and_the_deduction_as_they_are(pg_session, clock):
    w = build_org(pg_session)
    g, s, m = month_world(w, clock)
    cancel(w, g, "lesson-wed", DAY, reason="Свой повод")
    debt_cancelled = row_of(w, s)["unpaid"]
    assert recalc_days(w, m) == [DAY] and debt_cancelled < 600_000                               # the deduction exists
    plan = client(w, "owner").post(f"{DAYS}/preview", json={"dateFrom": DAY, "dateTo": DAY, "reason": "Хайит"}).json()
    assert [x["lessonId"] for x in plan["keptCentre"]] == ["lesson-wed"] and plan["convertible"] == [] and plan["blocked"] == []
    made = client(w, "owner").post(DAYS, json={"dateFrom": DAY, "dateTo": DAY, "reason": "Хайит"}).json()
    assert made["converted"] == [] and "keptCentre" not in made          # named by the preview above (FIX1 СФ6)
    assert kind_of(w, g, DAY, "lesson-wed") == "centre" and recalc_days(w, m) == [DAY] and row_of(w, s)["unpaid"] == debt_cancelled       # nothing moved
    out = client(w, "owner").post(f"{DAYS}/{made['dayOff']['id']}/void").json()
    assert [x for x in out["kept"] + out["restored"] if x["lessonId"] == "lesson-wed"] == []     # not the day off's: not in its void at all
    assert kind_of(w, g, DAY, "lesson-wed") == "centre" and reason_of(w, g, DAY, "lesson-wed") == "Свой повод"
    assert recalc_days(w, m) == [DAY] and row_of(w, s)["unpaid"] == debt_cancelled
    assert statement(w, m)["summary"]["reconciles"] is True


def test_with_a_second_covering_day_off_the_centre_cancellation_and_its_deduction_stay_until_the_end(pg_session, clock):
    w = build_org(pg_session)
    g, s, m = month_world(w, clock)
    cancel(w, g, "lesson-wed", DAY, reason="Свой повод")
    debt_cancelled = row_of(w, s)["unpaid"]
    first = client(w, "owner").post(DAYS, json={"dateFrom": DAY, "dateTo": DAY, "reason": "Первый"}).json()
    plan = client(w, "owner").post(f"{DAYS}/preview", json={"dateFrom": DAY, "dateTo": "2026-10-29", "reason": "Второй"}).json()
    assert [x["lessonId"] for x in plan["keptCentre"]] == ["lesson-wed"]          # the preview names the kept one (FIX1 СФ6: the result has no ``keptCentre``)
    second = client(w, "owner").post(DAYS, json={"dateFrom": DAY, "dateTo": "2026-10-29", "reason": "Второй"}).json()
    assert "keptCentre" not in second
    for made in (first, second):
        assert kind_of(w, g, DAY, "lesson-wed") == "centre" and recalc_days(w, m) == [DAY] and row_of(w, s)["unpaid"] == debt_cancelled
        out = client(w, "owner").post(f"{DAYS}/{made['dayOff']['id']}/void").json()
        assert [x for x in out["kept"] if x["lessonId"] == "lesson-wed"] == []
    assert kind_of(w, g, DAY, "lesson-wed") == "centre" and recalc_days(w, m) == [DAY] and row_of(w, s)["unpaid"] == debt_cancelled
    assert reason_of(w, g, DAY, "lesson-wed") == "Свой повод"

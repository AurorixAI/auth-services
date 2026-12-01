"""TEACHER-PAYROLL A: ``PayrollService.fresh_month`` -> ``(seed, lines)``; ``fresh_lines`` is its thin wrapper and the callers do not change.

World of ``test_money1v_payroll_pg``: A teaches 5 students at 250 000 a month, 50 %: one lesson = 250 000 * 50 / 100 / ... = 25 000 a student, 5 students = 125 000
(the number of ``test_v8_the_current_month_is_preliminary...``)."""
from datetime import date
from uuid import UUID

from src.auth.payroll_service import MonthSeed, PayrollService
from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, client
from tests.test_money1v_payroll_pg import _closed
from tests.test_p154_money_pg import hold

pytestmark = needs_pg


def test_fresh_month_gives_the_seed_and_the_lines_with_one_collect(pg_session, clock, monkeypatch):
    w, g, st = _closed(pg_session, clock)
    hold(w, g, "lesson-mon", "2026-11-02", {x: "present" for x in st}, start="10:00", end="11:00")
    service, org, teacher, first = PayrollService(w.db), str(w.org.id), UUID(str(w.A.id)), date(2026, 11, 1)
    calls = []
    original = service._collect
    monkeypatch.setattr(service, "_collect", lambda *a, **k: calls.append(1) or original(*a, **k))
    seed, lines = service.fresh_month(org, first, teacher)
    assert len(calls) == 1                                                          # one collecting: the seed comes with the lines, no second pass
    assert isinstance(seed, MonthSeed) and teacher in seed.teachers
    assert sum(int(l["amount"]) for l in lines) == 125_000                          # 5 students * 25 000
    assert service.fresh_lines(org, first, teacher) == lines                        # the wrapper: the same lines
    assert service.fresh_month_total(org, first, teacher) == 125_000                # the same number as the total of the owner's formula
    assert len(calls) == 3                                                          # fresh_lines and fresh_month_total collect once each


def test_fresh_month_of_a_teacher_without_lessons_is_an_empty_list_and_the_seed(pg_session, clock):
    w, g, st = _closed(pg_session, clock)
    seed, lines = PayrollService(w.db).fresh_month(str(w.org.id), date(2026, 11, 1), UUID(str(w.B.id)))
    assert lines == [] and isinstance(seed, MonthSeed)


def test_fresh_month_of_the_saved_month_carries_the_sheet_ticks(pg_session, clock):
    w, g, st = _closed(pg_session, clock)               # October is closed at 250 000: the fresh calculation of the same month is the same number
    seed, lines = PayrollService(w.db).fresh_month(str(w.org.id), date(2026, 10, 1), UUID(str(w.A.id)), sheet=_sheet(w))
    assert sum(int(l["amount"]) for l in lines) == 250_000


def _sheet(w):
    from src.models.auth import PayrollSheet
    return w.db.query(PayrollSheet).filter(PayrollSheet.teacher_id == w.A.id).one()

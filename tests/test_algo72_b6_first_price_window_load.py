"""ALGO-72 Б6 (a MEASURE, not a fix; label ``load``: out of the general run - run alone: ``pytest -m load tests/test_algo72_b6_first_price_window_load.py -s``): the window (``dry_run``) of the FIRST price of a group on a year of history.

The write of the first price of a group creates ``SheetFreeze(..., None)``: ALL the saved sheets of the centre are read twice (before and after) under the locks of the group and of its participations.  The world: 200 students
(a group «Новая» without any price - 40 students - and five groups of 32 students, each of its own teacher), 12 months (Jan - Dec 2026), in EVERY month a saved sheet of each of the five teachers = 60 saved sheets; each group
held two lessons a month (the first two of the Mon / Wed schedule) - a LOWER bound of the work of a month (a real month holds 8-9).  The window answers inside a rolled-back transaction: the time (best of three) and the number
of queries are printed (``B6-MEASURE ...``) and written to ``artifacts/money1-stage/.cache/tailsb2/b6_measure.txt``; the bound of the task is 2 s - the test records the numbers and is an expected failure above it (``xfail``: the decision to limit the
months is a separate one, by these numbers; the measured 14.12: 4.57 s, 1052 queries).
"""
import time
from datetime import date, datetime

import pytest
from sqlalchemy import event

from src.models.auth import OrganizationMember, PayrollRate, StudentGroup, User
from tests.ops_helpers import _user, build_org, client, clock, needs_pg, new_group, new_slot, new_student, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, set_payments
from tests.payroll_b1_helpers import ORG, calc, choose, hold
from tests.pg_world import give_group_price

pytestmark = [needs_pg, pytest.mark.load, pytest.mark.time_limit(3600)]
MON, WED = "lesson-mon", "lesson-wed"
OUT = "/Users/arslan/Desktop/ALGO/artifacts/money1-stage/.cache/tailsb2/b6_measure.txt"


def first_two_lessons(year, month):
    """The first Monday and the first Wednesday of the month (asked of ``date``)."""
    days = [date(year, month, d) for d in range(1, 15)]
    return [(next(d for d in days if d.weekday() == 0), MON), (next(d for d in days if d.weekday() == 2), WED)]


@pytest.mark.xfail(strict=False, reason="ALGO-72 Б6 MEASURED 14.12: 4.57 s (best of 3), 1052 queries on this LOWER-bound world - above the 2 s bound; limiting the months is a separate decision by these numbers (not fixed here)")
def test_the_window_of_the_first_price_on_a_year_of_saved_sheets(pg_session, clock):
    from decimal import Decimal

    w = build_org(pg_session)
    clock.set("2026-01-02 09:00")
    set_payments(w, accounting_start_date="2026-01-01", period_mode="calendar", billing_anchor="fixed_day", billing_day=1)
    fifth = User(id=w.ids("E"), email=f"e-{w.salt}@algo.test", password_hash="synthetic-only", first_name="Е", last_name="Пятая", role="teacher")
    pg_session.add(fifth)
    pg_session.flush()
    pg_session.add(OrganizationMember(id=w.ids("member_E"), org_id=w.org.id, user_id=fifth.id, org_role="teacher", is_active=True))
    teachers = [w.A, w.B, w.C, w.D, fifth]
    slots = [new_slot(MON, 1, "10:00", "11:00", "2025-12-01"), new_slot(WED, 3, "10:00", "11:00", "2025-12-01")]
    groups, rosters = [], []
    for i, teacher in enumerate(teachers):
        g = new_group(pg_session, w.org, w.ids, f"G{i}", f"Группа {i}", teacher, slots, max_students=40)
        give_group_price(pg_session, g, 450_000, valid_from=date(2025, 12, 1))
        groups.append(g)
        rosters.append([new_student(pg_session, w.org, w.ids, f"s{i}-{k}", f"Ученик{i}-{k}", "Тест", g, joined=datetime(2025, 12, 20, 6, 0)) for k in range(32)])
        pg_session.add(PayrollRate(org_id=w.org.id, teacher_id=teacher.id, lesson_type="group", percent=Decimal("50"), valid_from=date(2020, 1, 1), created_by=w.owner.id))
    target = new_group(pg_session, w.org, w.ids, "NEW", "Новая", w.A, [new_slot("lesson-tue", 2, "15:00", "16:00", "2025-12-01")], max_students=40)       # NO price: its first one is the write the window asks about
    for k in range(40):
        new_student(pg_session, w.org, w.ids, f"n-{k}", f"Новичок{k}", "Тест", target, joined=datetime(2025, 12, 20, 6, 0))
    pg_session.commit()
    choose(w, "held")
    for month in range(1, 13):
        for day, lesson in first_two_lessons(2026, month):
            clock.set(f"{day.isoformat()} 18:00")
            for g, people in zip(groups, rosters):
                hold(w, g, people, day.isoformat(), lesson)
    clock.set("2027-01-10 10:00")
    owner_c = client(w, "owner")
    for month in range(1, 13):
        for teacher in teachers:
            month_key = f"2026-{month:02d}"
            shown = calc(w, month_key, teacher)          # the sheet of THIS teacher (the helper ``save_sheet`` takes the revision of the first sheet of the month: wrong with five teachers)
            r = owner_c.post(f"{ORG}/payroll/sheets", json={"month": month_key, "teacher_id": str(teacher.id), "expected_fingerprint": shown["source_fingerprint"], "confirm_open_lessons": True})
            assert r.status_code == 201, (month, r.text[:200])
    owner = client(w, "owner")
    seen, best = [], None
    spy = lambda conn, cursor, statement, params, context, executemany: seen.append(statement)      # noqa: E731
    engine = pg_session.get_bind()
    for _ in range(3):
        pg_session.expire_all()
        seen.clear()
        event.listen(engine, "before_cursor_execute", spy)
        started = time.perf_counter()
        try:
            r = owner.put(f"{API}/org/groups/{target.id}/price", params={"dry_run": "true"}, json={"amount": 480_000, "valid_from": "2026-01-01", "note": "Первая цена", "confirm_unusual": True})
        finally:
            spent = time.perf_counter() - started
            event.remove(engine, "before_cursor_execute", spy)
        assert r.status_code == 200, r.text[:300]
        best = spent if best is None else min(best, spent)
    line = f"B6-MEASURE students=200 months=12 sheets=60 window_seconds_best_of_3={best:.2f} queries={len(seen)} stale_payroll_sheets={r.json()['impact'].get('stale_payroll_sheets')}"
    print(line)
    open(OUT, "w").write(line + "\n")
    assert best < 2.0, line

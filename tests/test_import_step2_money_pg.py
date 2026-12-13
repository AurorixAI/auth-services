"""ALGO-80 step 2 x the money of the entry (LESSONS 156, 157): what the import does to the start of the payment, against what the hand does in the same minute.

The world is the one of ``test_import_existing_group_money_pg``: «Общий месяц» (the 1st), 300 000 a month, the group meets Monday / Wednesday / Friday at 10:00 (13 lessons in October 2026:
Mondays 5, 12, 19, 26; Wednesdays 7, 14, 21, 28; Fridays 2, 9, 16, 23, 30), today is Wednesday 21.10.2026.

The numbers by hand (BEFORE the first run).
* 9.7 the cache of the schedule: three students come at 09:00 (before the lesson of 21.10 begins): the lessons 21, 23, 26, 28, 30 = 5 of 13 -> 300 000 * 5 / 13 = 115 384.6 -> 115 000 each, ``billing_from`` empty (he pays from the day he joins); the
  same three by hand give the same.  The cache is read ONCE for the file, so the queries of the file fall below those of the file without it.
* 10.9 a student comes at 08:00, leaves at 08:30 and comes back the same morning at 09:30 (both before the lesson of 10:00): the stay of 08:00-08:30 held no lesson, the new one from 09:30 pays for the lessons 21, 23, 26, 28, 30 = 5 of 13 =
  115 000, ``billing_from`` empty in both stays; the file and the hand leave the same marks (two stays, the same sum).
* 12.6 (a probe that DESCRIBES, it is not a rule): see the test."""
from datetime import date, datetime

import pytest
from sqlalchemy import event

from src.auth import billing_start
from src.models.auth import Group, Student, StudentGroup

from tests.money1b_helpers import MWF, account, add, clock_at, fresh_student, slot
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_import_existing_group_money_pg import first_period, import_file, stay_of, the_world
from tests.test_pay2_api_pg import API, fixed_today, owner, settings_block  # noqa: F401  (fixtures)

pytestmark = needs_pg
D = date
TODAY = D(2026, 10, 21)


def membership_of(w, student):
    w.db.expire_all()
    return w.db.query(StudentGroup).filter_by(student_id=student.id, group_id=w.group.id).all()


def count_statements(w, fn):
    seen = {"n": 0}

    def spy(conn, cursor, statement, *a):
        seen["n"] += 1

    engine = w.db.get_bind()
    event.listen(engine, "before_cursor_execute", spy)
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    return seen["n"]


def test_c1_the_cache_of_the_schedule_changes_no_number_and_saves_queries(world, fixed_today, monkeypatch):
    w = world
    the_world(w, fixed_today)
    by_hand = [fresh_student(w, f"Ручной{i}") for i in range(3)]
    for s in by_hand:
        add(w, s, at="09:00")
    rows = lambda tag: [[f"{tag}{i}", f"Имп{i}", 9, None, w.group.name] for i in range(3)]
    with clock_at("09:00"):
        warm = count_statements(w, lambda: import_file(w, [["Прогрев", "Имп", 9, None, w.group.name]]))      # the first request of a process warms its caches: not measured
        n_cache = count_statements(w, lambda: import_file(w, rows("Кэш")))
        real_first, real_start = billing_start.first_lesson_from, billing_start.accounting_start_of
        monkeypatch.setattr(billing_start, "first_lesson_from", lambda db, group, today, cache=None, moment=None: real_first(db, group, today, None, moment))
        monkeypatch.setattr(billing_start, "accounting_start_of", lambda db, org_id, cache=None: real_start(db, org_id, None))
        n_plain = count_statements(w, lambda: import_file(w, rows("Чисто")))
    monkeypatch.undo()
    assert warm > 0 and n_cache < n_plain, (n_cache, n_plain)                       # the numbers of the run are in the report of the step
    seen = []
    for tag in ("Кэш", "Чисто"):
        for i in range(3):
            m, period = stay_of(w, f"{tag}{i}")
            seen.append((period.billing_from, first_period(w, m)))
    for s in by_hand:
        (m,) = membership_of(w, s)
        seen.append((m.periods[-1].billing_from, first_period(w, m)))
    assert set(seen) == {(None, (D(2026, 10, 1), D(2026, 10, 31), 115_000))}, seen          # three ways, nine students, ONE answer
    print("QUERIES 9.7: with the cache", n_cache, "without", n_plain, "for 3 rows")


def test_c2_the_cache_does_not_outlive_the_import(world, fixed_today):
    w = world
    the_world(w, fixed_today)
    from src.auth import import_ops
    from src.auth.service import AuthService

    kept = []
    real = AuthService.__init__

    def spy(self, *a, **k):
        real(self, *a, **k)
        kept.append(self)

    AuthService.__init__ = spy
    try:
        with clock_at("09:00"):
            import_file(w, [["Импортов", "Один", 9, None, w.group.name]])
    finally:
        AuthService.__init__ = real
    assert kept and all(getattr(s, "_billing_cache", None) is None for s in kept)


def leave_by_route(w, student):
    r = owner(w).post(f"{API}/org/groups/{w.group.id}/students/{student.id}/leave", json={})
    assert r.status_code == 200, r.text


def test_r1_a_student_who_left_today_and_comes_back_by_file_is_the_same_as_one_who_comes_back_by_hand(world, fixed_today):
    w = world
    the_world(w, fixed_today)
    by_file, by_hand = fresh_student(w, "ФайлВернулся"), fresh_student(w, "РукойВернулся")
    for s in (by_file, by_hand):
        add(w, s, at="08:00")
        with clock_at("08:30"):
            leave_by_route(w, s)
    with clock_at("09:30"):
        import_file(w, [[by_file.last_name, by_file.first_name, 9, None, w.group.name]])
    add(w, by_hand, at="09:30")
    (mf,), (mh,) = membership_of(w, by_file), membership_of(w, by_hand)
    shape = lambda m: [(p.left_at is None, p.billing_from) for p in m.periods]
    assert mf.is_active and mh.is_active and shape(mf) == shape(mh) == [(False, None), (True, None)]      # the same two stays (08:00-08:30 and from 09:30), no «Оплата с» in either
    assert first_period(w, mf) == first_period(w, mh) == (D(2026, 10, 1), D(2026, 10, 31), 115_000), (first_period(w, mf), first_period(w, mh))


def test_t1_probe_the_group_made_by_a_file_gets_its_price_and_schedule_five_days_later(world, fixed_today):
    """12.6, a PROBE that describes what happens (the rule is not judged here).  The file creates «Пробная» and two students on 15.10 (Thursday, 09:00); on 20.10 (Tuesday) the owner sets the price
    300 000 (from 20.10) and the schedule Mon / Wed / Fri 10:00 (from 20.10).  The statement of a student for October is read on 21.10.  The numbers are the ACTUAL ones, noted as «characterising»."""
    w = world
    fixed_today(D(2026, 10, 15))
    settings_block(w, accounting_start_date="2026-09-01", billing_anchor="fixed_day", billing_day=1)
    from openpyxl import Workbook
    from io import BytesIO

    wb = Workbook()
    wb.remove(wb.active)
    g = wb.create_sheet("Группы")
    g.append(["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"])
    g.append(["Пробная", 9, None, 10])
    s = wb.create_sheet("Ученики")
    s.append(["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"])
    s.append(["Пробов", "Один", 9, None, "Пробная"])
    s.append(["Пробов", "Два", 9, None, "Пробная"])
    out = BytesIO()
    wb.save(out)
    with clock_at("09:00"):
        r = owner(w).post("/api/v1/auth/org/import/commit", files={"file": ("import.xlsx", out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200 and r.json()["counts"]["students_enrolled"] == 2, r.text
    w.db.expire_all()
    group = w.db.query(Group).filter_by(org_id=w.org.id, name="Пробная").one()
    members = w.db.query(StudentGroup).filter_by(group_id=group.id).all()
    before = [(m.periods[-1].billing_from, m.periods[-1].joined_at.date()) for m in members]
    fixed_today(D(2026, 10, 20))
    r = owner(w).put(f"{API}/org/groups/{group.id}/price", json={"amount": 300_000, "valid_from": "2026-10-20"})
    assert r.status_code == 200, r.text
    group.schedule = [slot("mon", 1, "2026-10-20"), slot("wed", 3, "2026-10-20"), slot("fri", 5, "2026-10-20")]
    from sqlalchemy.orm.attributes import flag_modified

    flag_modified(group, "schedule")
    w.db.commit()
    fixed_today(TODAY)
    got = []
    for m in members:
        w.db.refresh(m)
        ledger = account(w, m.id, TODAY)
        got.append((m.periods[-1].billing_from, [(x.period_start, x.period_end, x.amount, x.basis, x.lessons_in_part, x.lessons_in_period, x.price.amount) for x in ledger.segments if x.kind == "period"]))
    assert before == [(None, D(2026, 10, 15))] * 2           # at the import the group had no schedule: nothing to start from, no «Оплата с»
    assert got[0] == got[1] == PROBE_EXPECTED, got


# «characterising» (12.6; the rule is not judged here): a student who came on 15.10 into a group with no price and no schedule is charged, on 21.10, for October from the 1st to the 31st BY LESSONS:
# 300 000 * 5 / 13 = 115 384.6 -> 115 000 (``billing_ledger.py:854-860``: the numerator = the real lessons of the composition from its «validFrom» 20.10: 21, 23, 26, 28, 30 = 5;
# the denominator = the lessons of a full month by the pattern of the schedule = 13); the price of 20.10 is the price of the whole cell (price 300 000); ``billing_from`` stays empty (``billing_start.first_lesson_from`` found no lesson on 15.10).
PROBE_EXPECTED = (None, [(D(2026, 10, 1), D(2026, 10, 31), 115_000, "lessons", 5, 13, 300_000)])

"""REGIME-PREVIEW FIX2 (02.12.2026, PostgreSQL): a date that the SCHEDULE gives is never an ordinary row of the window (``artifacts/analysis/REGIME_PREVIEW_SERVER_FIX2.md``).

The find of the real centre (stage, 481038b0): a student whose package is paid and not begun (or in progress) while the centre goes «календарь → общий месяц» came out as an ordinary row with the date of the
first period «с 24.12» - the date is the day after the LAST lesson of his package by the PLAN, not by the lessons held.  The window must say «пакет в работе, дата — прогноз».

The world: today Wednesday 02.12.2026, the price 700 000, Mon/Wed/Fri (December 2026: Mon 7, 14, 21, 28; Wed 2, 9, 16, 23, 30; Fri 4, 11, 18, 25 = 13 lessons of the month; January 2027: Fri 1, Mon 4, Wed 6,
Fri 8, Mon 11, Wed 13 up to the 14th).  The lessons the group has not held count as held from today (the forecast of the book, ``money_whatif.forecast_input``).  Every number below is written from these rows (LESSONS 216, 224).
"""
from dataclasses import replace
from datetime import date

import pytest

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth import money_whatif as mw
from tests.money1b_helpers import account, set_schedule
from tests.pg_world import give_group_price, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import fixed_today, membership, seed_payment, settings_block, stay  # noqa: F401  (fixtures)
from tests.test_regime_preview_pg import COMMON_1, COMMON_15, MWF, first, nxt, preview, put

pytestmark = needs_pg
D = date
TODAY = D(2026, 12, 2)

# the history of the real centre: a calendar way, then (deferred, from 02.11) a package of 10 lessons; today's probe is the next version
H_CALENDAR_THEN_PACKAGE = [{"from": "min", "period_mode": "calendar", "billing_anchor": "payment_date"}, {"from": "2026-11-02", "defer": True, "period_mode": "lessons", "lessons_per_payment": 10}]
# the world of the spec: a package of 12, then (deferred, from 11.11) a personal month
H_PACKAGE_THEN_PERSONAL = [{"from": "min", "period_mode": "lessons", "lessons_per_payment": 12}, {"from": "2026-11-11", "defer": True, "period_mode": "calendar", "billing_anchor": "payment_date"}]
HELD_5 = (D(2026, 11, 2), D(2026, 11, 4), D(2026, 11, 6), D(2026, 11, 9), D(2026, 11, 11))


def centre_of(w, ft, history, joined, held):
    """Three students who joined on ``joined`` and paid 700 000 (one package) on that day; ``held`` lessons are held by all of them."""
    from src.models.auth import GroupAttendance

    ft(TODAY)
    settings_block(w, accounting_start_date="2026-09-01", billing_history=history, **{k: v for k, v in history[-1].items() if k in ("period_mode", "lessons_per_payment", "billing_anchor")})
    give_group_price(w.db, w.group, 700_000)
    set_schedule(w, MWF)
    for s in w.students:
        stay(w, membership(w, s), joined)
        seed_payment(w, membership(w, s), 700_000, joined)
    for day in held:
        w.db.add(GroupAttendance(org_id=w.org.id, group_id=w.group.id, lesson_date=day.isoformat(), lesson_id=f"s{day.isoweekday()}", status="completed",
                                 records={str(s.id): "present" for s in w.students}, roster_snapshot=[{"student_id": str(s.id)} for s in w.students]))
    w.db.commit()


def periods(ledger):
    return {s.period_start if not (s.by_cell and s.days) else s.days[0]: (s.days[-1] if s.days else s.period_end, s.amount) for s in ledger.segments if s.kind == "period"}


def real_book(w, day):
    return periods(account(w, membership(w).id, day))


def forecast_book(w, day):
    """The book of the day with the lessons not held counted as held from today (what the window itself says)."""
    w.db.expire_all()
    loader = ls.LedgerLoader(w.db, str(w.org.id), day)
    m = membership(w)
    loader.load_facts([m.id])
    big, _ = mw.forecast_input(loader.build_input(m.id), TODAY, day)
    return periods(bl.run_ledger(replace(big, today=day)))


def only_specials(imp, reason="package_running"):
    assert imp["sections"] == [] and imp["special_total"] == 3 and imp["special_by_reason"] == {reason: 3}, imp
    assert {sp["student_name"] for sp in imp["special"]} == {"Каримова Алия", "Орлова Дана", "Юсупов Бек"}
    return imp["special"][0]


# ============================================================================================================ 1. the package is paid and not begun: the real case


@pytest.mark.parametrize("body, to, amount, part, next_from, next_unit, rest", [
    # правка 3 (А1/А6, 03.12): a package that is PAID and NOT BEGUN is not «in progress» - nothing of the old way is left to finish, the new way acts from the day of the saving (02.12): the shared month 02.12-31.12 holds all 13 lessons of December
    # (2, 4, 7, 9, 11, 14, 16, 18, 21, 23, 25, 28, 30) = 700 000; the paid package (700 000) is money of the new way: nothing left, no debt.  The next cell is 01.01 = 700 000.  (Before the fix: a forecast line «с 24.12», the day after the last lesson of the
    # package by the PLAN.)
    (COMMON_1, "2026-12-31", 700_000, "13 уроков из 13", "2027-01-01", "за общий месяц", 0),
    # the cell 15.11-14.12 has 13 lessons (16, 18, 20, 23, 25, 27, 30, 2, 4, 7, 9, 11, 14); from 02.12: 2, 4, 7, 9, 11, 14 = 6 of 13: 700 000 x 6 / 13 = 323 077 -> 323 000; the rest of the paid package: 700 000 - 323 000 = 377 000 (an advance, kept)
    (COMMON_15, "2026-12-14", 323_000, "6 уроков из 13", "2026-12-15", "за общий месяц с 15-го числа", 377_000),
])
def test_f2_a_package_paid_and_not_begun_switches_on_the_day_of_the_saving_and_is_told_as_paid_ahead(world, fixed_today, body, to, amount, part, next_from, next_unit, rest):
    w = world
    centre_of(w, fixed_today, H_CALENDAR_THEN_PACKAGE, D(2026, 11, 16), ())
    imp = preview(w, body)
    sp = only_specials(imp, "prepaid")
    assert (sp["switch_on"], sp["switch_is_forecast"]) == ("2026-12-02", False)
    assert sp["after_first"] == first("2026-12-02", to, amount, part) and sp["after_next"] == nxt(next_from, 700_000, next_unit)
    assert sp["without"] == {"kind": "package", "package_size": 10, "amount": 700_000, "text": "пакет из 10 уроков — 700\u00a0000\u00a0сум, начнётся с первого урока"}
    assert (sp["lessons_paid_before"], sp["advance_before"], sp["advance_after"], sp["debt_after"]) == (10, 700_000, rest, 0)
    nb_money = lambda n: f"{n:,}".replace(",", "\u00a0") + "\u00a0сум"
    # the lessons 18.11 ... 02.12 (the 16.11 lesson began before the students joined at 11:00) have no mark: the sentence is told with its condition (tail 8); the numbers are those of «not marked»
    assert sp["advance_text"] == "если уроки 18.11–02.12 не отметят: оплата пакета " + nb_money(700_000) + " — в счёт нового способа, " + (f"остаток {nb_money(rest)}" if rest else "остатка нет")
    assert (imp["students_affected"], imp["unchanged_students"], imp["no_forecast_students"], imp["pending_package_students"]) == (3, 0, 0, 0) and imp["first_switch"] == imp["latest_switch"] == "2026-12-02"
    # the lesson of 02.12 (10:00) began BEFORE the saving (12:00) and has no mark: the day can still move with the mark - the window says so (А5)
    assert sp["depends_on_marks"] is True and imp["unmarked_before_students"] == 3
    # I1: the book of the saving has exactly this period (the real lessons: nothing is held yet)
    put(w, body, dry=False)
    assert real_book(w, D(2027, 2, 24))[D(2026, 12, 2)] == (D.fromisoformat(to), amount)


def test_f2_the_same_world_with_no_schedule_the_date_is_by_days_and_exact(world, fixed_today):
    # no schedule: nothing is planned and no lesson waits for a mark, the new way acts from today and the first period is counted by DAYS: 02.12-31.12 = 30 days of 31: 700 000 x 30 / 31 = 677 419 -> 677 000.
    # The date does not come from a plan, the real book has the same period; the package (700 000) was paid ahead (правка 3, А6): the line says so (``prepaid``), the rest of the money after the period 700 000 - 677 000 = 23 000
    w = world
    centre_of(w, fixed_today, H_CALENDAR_THEN_PACKAGE, D(2026, 11, 16), ())
    set_schedule(w, [])
    imp = preview(w, COMMON_1)
    sp = only_specials(imp, "prepaid")
    assert sp["switch_is_forecast"] is False and sp["switch_on"] == "2026-12-02" and sp["depends_on_marks"] is False and imp["unmarked_before_students"] == 0
    assert sp["after_first"] == first("2026-12-02", "2026-12-31", 677_000, "30 дней из 31") and (sp["advance_after"], sp["debt_after"]) == (23_000, 0)
    put(w, COMMON_1, dry=False)
    assert real_book(w, D(2027, 2, 1))[D(2026, 12, 2)] == (D(2026, 12, 31), 677_000)


# ============================================================================================================ 2. the package is in progress (the spec world: a package of 12 -> a deferred personal month -> today's probe)


@pytest.mark.parametrize("body, to, amount, part, next_unit, next_from", [
    # 12 lessons of the package: held 02.11, 04, 06, 09, 11 = 5; planned from today: 02.12, 04, 07, 09, 11, 14, 16 = 7 -> the 12th lesson is Wednesday 16.12, the new way begins 17.12.
    # Lessons of the cell 01.12-31.12 from 17.12: 18, 21, 23, 25, 28, 30 = 6 of 13: 700 000 x 6 / 13 = 323 077 -> 323 000
    (COMMON_1, "2026-12-31", 323_000, "6 уроков из 13", "за общий месяц", "2027-01-01"),
    # the cell 15.12-14.01: from 17.12: 18, 21, 23, 25, 28, 30, 01.01, 04, 06, 08, 11, 13 = 12 of 13: 700 000 x 12 / 13 = 646 154 -> 646 000
    (COMMON_15, "2027-01-14", 646_000, "12 уроков из 13", "за общий месяц с 15-го числа", "2027-01-15"),
])
def test_f2_a_package_in_progress_paid_ahead_is_a_forecast_line_for_both_probes(world, fixed_today, body, to, amount, part, next_unit, next_from):
    w = world
    centre_of(w, fixed_today, H_PACKAGE_THEN_PERSONAL, D(2026, 11, 2), HELD_5)
    imp = preview(w, body)
    sp = only_specials(imp)
    assert (sp["switch_on"], sp["switch_is_forecast"]) == ("2026-12-17", True)
    assert sp["after_first"] == first("2026-12-17", to, amount, part) and sp["after_next"] == nxt(next_from, 700_000, next_unit)
    assert imp["pending_package_students"] == 3
    put(w, body, dry=False)
    assert forecast_book(w, D(2027, 2, 24))[D(2026, 12, 17)] == (D.fromisoformat(to), amount)


# ============================================================================================================ 3. the control: a date that the book gives itself stays an exact row


def test_f2_a_date_of_a_personal_month_is_not_a_forecast(world, fixed_today):
    # package of 12 -> deferred personal month from 11.11, the students joined 02.11 and none lesson is held: the package never began, the personal month acts for them from 11.11 (period 11.11-10.12, the next
    # from 11.12) - the date does not depend on the lessons: an ordinary row, no flag.  The same new book on the real lessons has the same first period.
    w = world
    centre_of(w, fixed_today, H_PACKAGE_THEN_PERSONAL, D(2026, 11, 2), ())
    imp = preview(w, COMMON_1)
    assert imp["special"] == [] and [(sec["switch_on"], sec["students"]) for sec in imp["sections"]] == [("2026-12-11", 3)]
    assert imp["sections"][0]["rows"][0]["after_first"] == first("2026-12-11", "2026-12-31", 485_000, "9 уроков из 13")
    put(w, COMMON_1, dry=False)
    assert real_book(w, D(2027, 2, 24))[D(2026, 12, 11)] == (D(2026, 12, 31), 485_000)


# ============================================================================================================ 4. the example for the screen


def test_f2_example_file_for_the_screen(world, fixed_today):
    # one group of four, the history is «package of 12 -> (deferred from 11.11) a personal month», the probe is «общий месяц с 1-го».  Two students came on 02.11 and have no lesson held (records of the group do not
    # name them): the package never began, the personal month acts for them: an ORDINARY row, the date is the book's (see ``test_f2_a_date_of_a_personal_month_is_not_a_forecast``: 11.12, 9 lessons of 13 = 485 000).
    # The other two have five lessons held (02.11, 04, 06, 09, 11) = a package in progress; the first of them is a forecast line (the 12th lesson is 16.12: from 17.12, 6 of 13 = 323 000), the second is paused for
    # two years: the schedule gives him no lesson in 400 days -> «когда закончится пакет» (switch_on = null)
    import json
    import os
    from pathlib import Path

    from src.models.auth import GroupAttendance
    from tests.pg_world import make_student
    from tests.test_pay2_api_pg import API, owner

    w = world
    fixed_today(TODAY)
    settings_block(w, accounting_start_date="2026-09-01", billing_history=H_PACKAGE_THEN_PERSONAL, period_mode="calendar", billing_anchor="payment_date")
    give_group_price(w.db, w.group, 700_000)
    set_schedule(w, MWF)
    fourth = make_student(w.db, w.org, w.group, "Айдар", "Аликулов")
    students = [*w.students, fourth]
    for s in students:
        stay(w, membership(w, s), D(2026, 11, 2))
    holders = students[2:]
    for day in HELD_5:
        w.db.add(GroupAttendance(org_id=w.org.id, group_id=w.group.id, lesson_date=day.isoformat(), lesson_id=f"s{day.isoweekday()}", status="completed",
                                 records={str(s.id): "present" for s in holders}, roster_snapshot=[{"student_id": str(s.id)} for s in holders]))
    w.db.commit()
    for first_day, last_day in (("2026-12-03", "2027-12-03"), ("2027-12-04", "2028-12-03")):
        r = owner(w).post(f"{API}/org/memberships/{membership(w, fourth).id}/pauses", json={"first_day": first_day, "last_day": last_day})
        assert r.status_code == 201, r.text
    imp = preview(w, COMMON_1)
    by_day = {sec["switch_on"]: [n for row in sec["rows"] for n in row["student_names"]] for sec in imp["sections"]}
    assert len(by_day) == 1 and sum(map(len, by_day.values())) == 2 and imp["special_by_reason"] == {"package_running": 2}
    assert sorted((sp["switch_on"], sp["switch_is_forecast"]) for sp in imp["special"] if sp["switch_on"]) == [("2026-12-17", True)]
    assert [sp["student_name"] for sp in imp["special"] if sp["switch_on"] is None] == ["Аликулов Айдар"] and imp["no_forecast_students"] == 1 and by_day["2026-12-11"] == ["Каримова Алия", "Юсупов Бек"]
    folder = os.environ.get("REGIME_PREVIEW_EXAMPLES")
    if folder:
        Path(folder, "preview-example-package-running-calendar.json").write_text(json.dumps(imp, ensure_ascii=False, indent=2), encoding="utf-8")

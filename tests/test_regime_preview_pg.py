"""REGIME-PREVIEW (02.12.2026, PostgreSQL): the window «Изменить способ оплаты?» tells the OUTCOME of the switch - the periods and the sums of the new book against the old one - by the SAME book the saving charges (LESSONS 104, 156, 157, 221).

The world (А6 of ``artifacts/analysis/REGIME_PREVIEW_SPEC.md``): today Wednesday 02.12.2026, the price is 700 000, a personal month (the default), the students joined on 11.11.  1 December 2026 is a Tuesday, 1 January 2027 a Friday, 1 February 2027 a Monday.
Mon/Wed/Fri: December has 13 lessons (2, 4, 7, 9, 11, 14, 16, 18, 21, 23, 25, 28, 30), January 13 (1, 4, 6, 8, 11, 13, 15, 18, 20, 22, 25, 27, 29), February 12.  Tue/Thu/Sat: December has 14.
The sums are worked out by hand in the comment of each test with the rule of the book: ``prorated`` = price x lessons in the part / lessons of the whole month, rounded HALF UP to a thousand (``payment_status.prorated``)."""
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from src.auth import billing_ledger as bl
from src.models.auth import OrgMoneyAudit

from tests.money1b_helpers import account, add, clock_at, fresh_student, set_schedule, slot
from tests.pg_world import count_queries, give_group_price, give_price, make_group, make_student, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, seed_payment, settings_block, stay  # noqa: F401  (fixtures)

pytestmark = needs_pg
D = date
MWF = [slot("mon", 1, "2026-09-01"), slot("wed", 3, "2026-09-01"), slot("fri", 5, "2026-09-01")]
TTS = [slot("tue", 2, "2026-09-01"), slot("thu", 4, "2026-09-01"), slot("sat", 6, "2026-09-01")]
PERSONAL = {"period_mode": "calendar", "billing_anchor": "payment_date"}
COMMON_1 = {"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1}
COMMON_15 = {"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 15}
PACK_12 = {"period_mode": "lessons", "lessons_per_payment": 12}
PACK_8 = {"period_mode": "lessons", "lessons_per_payment": 8}
ALIYA = "Каримова Алия"


def put(w, body, *, dry=True, client=None, expect=200):
    r = (client or owner(w)).put(f"{API}/org/settings/payments", params={"dry_run": 1} if dry else {}, json=body)
    assert r.status_code == expect, r.text
    return r.json()


def preview(w, body):
    return put(w, body)["regime_impact"]


def centre(w, fixed_today, *, today=D(2026, 12, 2), schedule=MWF, price=700_000, started=D(2026, 11, 11), **block):
    """One group of three students, all in a personal month since ``started``, the price of the group, the schedule."""
    fixed_today(today)
    settings_block(w, accounting_start_date="2026-09-01", **block)
    if price is not None:
        give_group_price(w.db, w.group, price)
    set_schedule(w, schedule)
    for student in w.students:
        stay(w, membership(w, student), started)
    return membership(w)


def fact_of(impact, name=ALIYA):
    """``(where, fact)``: the row of the section that lists the student (``where`` = the day of the switch) or his special line (``where`` = the reason)."""
    for sec in impact["sections"]:
        for row in sec["rows"]:
            if name in row["student_names"]:
                return sec["switch_on"], row
    for sp in impact["special"]:
        if sp["student_name"] == name:
            return sp["reason"], sp
    raise AssertionError(f"{name} is nowhere in the answer: {json.dumps(impact, ensure_ascii=False)[:600]}")


def span(**kw):
    return {"from": kw["f"], "to": kw["t"], "amount": kw["a"], "next_charge_on": kw["n"]}


def first(f, t, a, part=""):
    return {"from": f, "to": t, "amount": a, "part_text": part}


def nxt(f, a, unit="за общий месяц"):
    return {"from": f, "amount": a, "unit_text": unit}


# ============================================================================================================ А6: the 14 rows of the table


def test_row1_personal_to_common_1_the_transition_period_is_485000_of_9_lessons_of_13(world, fixed_today):
    # period 11.11-10.12 (MWF), the switch on 11.12.  Old book: 11.12-10.01 = 700 000, the next charge 11.01.  New book: the cell 01.12-31.12 from 11.12: lessons 11, 14, 16, 18, 21, 23, 25, 28, 30 = 9 of 13
    # = 700 000 x 9 / 13 = 484 615 -> 485 000; then the cell 01.01 = 700 000.  The three students have the same outcome: ONE row, one section «11.12».
    w = world
    centre(w, fixed_today)
    imp = preview(w, COMMON_1)
    assert [(s["switch_on"], s["students"], len(s["rows"])) for s in imp["sections"]] == [("2026-12-11", 3, 1)] and imp["special"] == []
    (row,) = imp["sections"][0]["rows"]
    assert row["student_names"] == ["Каримова Алия", "Орлова Дана", "Юсупов Бек"] and row["students"] == 3 and row["group_name"] == w.group.name
    assert row["without"] == span(f="2026-12-11", t="2027-01-10", a=700_000, n="2027-01-11")
    assert row["after_first"] == first("2026-12-11", "2026-12-31", 485_000, "9 уроков из 13")
    assert row["after_next"] == nxt("2027-01-01", 700_000)
    assert (imp["students_affected"], imp["first_switch"], imp["latest_switch"], imp["partial_basis"], imp["per_lesson_changes"]) == (3, "2026-12-11", "2026-12-11", "lessons", False)
    assert (imp["all_pay_from"], imp["all_pay_day"], imp["computed_on"], imp["empty_reason"]) == ("2027-01-01", 1, "2026-12-02", None)
    assert imp["text"] == "Смена коснётся 3 учеников, с 11.12. С 01.01.2027 все платят 1-го числа."
    assert "полн" not in imp["text"] and "30 дней" not in json.dumps(imp, ensure_ascii=False)                     # the line of the old window is gone


def test_row2_the_same_on_tuesday_thursday_saturday_is_450000_of_9_lessons_of_14(world, fixed_today):
    # Tue/Thu/Sat: December has 14 lessons; from 11.12: 12, 15, 17, 19, 22, 24, 26, 29, 31 = 9 -> 700 000 x 9 / 14 = 450 000 exactly
    w = world
    centre(w, fixed_today, schedule=TTS)
    (row,) = preview(w, COMMON_1)["sections"][0]["rows"]
    assert row["after_first"] == first("2026-12-11", "2026-12-31", 450_000, "9 уроков из 14") and row["after_next"]["from"] == "2027-01-01"


def test_row3_a_period_of_25_11_switches_on_25_12_162000_of_3_lessons_of_13(world, fixed_today):
    # period 25.11-24.12, the switch 25.12; lessons 25, 28, 30 = 3 of 13 = 161 538 -> 162 000; the old book: 25.12-23.01 = 700 000, the next charge 24.01
    w = world
    centre(w, fixed_today, started=D(2026, 11, 25))
    imp = preview(w, COMMON_1)
    (row,) = imp["sections"][0]["rows"]
    assert imp["sections"][0]["switch_on"] == "2026-12-25"
    assert row["without"]["from"] == "2026-12-25" and row["without"]["amount"] == 700_000
    assert row["after_first"] == first("2026-12-25", "2026-12-31", 162_000, "3 урока из 13") and row["after_next"] == nxt("2027-01-01", 700_000)


def test_row4_common_1_to_common_15_the_cell_15_12_14_01_gives_323000_of_6_lessons_of_13(world, fixed_today):
    # a year later the same: the centre counts a shared month from the 1st; the switch is the start of the next cell, 01.01; the old book: 01.01-31.01 = 700 000, the next 01.02.
    # New book: the cell 15.12-14.01 has 13 lessons (16, 18, 21, 23, 25, 28, 30, 1, 4, 6, 8, 11, 13); the student has 01.01-14.01 = 6 -> 700 000 x 6 / 13 = 323 077 -> 323 000; then 15.01 = 700 000
    w = world
    centre(w, fixed_today, **COMMON_1)
    imp = preview(w, COMMON_15)
    (row,) = imp["sections"][0]["rows"]
    assert imp["sections"][0]["switch_on"] == "2027-01-01"
    assert row["without"] == span(f="2027-01-01", t="2027-01-31", a=700_000, n="2027-02-01")
    assert row["after_first"] == first("2027-01-01", "2027-01-14", 323_000, "6 уроков из 13")
    assert row["after_next"] == nxt("2027-01-15", 700_000, "за общий месяц с 15-го числа")
    assert imp["all_pay_from"] == "2027-01-15" and imp["all_pay_day"] == 15 and imp["text"].endswith("С 15.01.2027 все платят 15-го числа.")


def test_row5_common_1_to_personal_from_the_same_day_nothing_changes_no_row(world, fixed_today):
    # the shared month 1 -> the personal month: the chain begins on 01.01 (the start of the next cell) = the same periods, the same sums
    w = world
    centre(w, fixed_today, **COMMON_1)
    imp = preview(w, PERSONAL)
    assert (imp["unchanged_students"], imp["students_affected"], imp["sections"], imp["special"], imp["empty_reason"]) == (3, 0, [], [], "nobody_changes")
    assert imp["text"] == "Способ оплаты не изменит деньги ни у одного ученика" and imp["all_pay_from"] is None


@pytest.mark.parametrize("body, per_after, diff", [(PACK_12, 58_333, 4_487), (PACK_8, 87_500, 33_654)])
def test_row6_personal_to_a_package_the_price_of_a_lesson_is_told_no_dates(world, fixed_today, body, per_after, diff):
    # the old period 11.12-10.01 has 13 lessons: 700 000 / 13 = 53 846.15 -> 53 846.  Package 12: 700 000 / 12 = 58 333.33 -> 58 333 (+4 487, +8 %); package 8: 87 500 (+33 654, +63 %).  A package has no dates of periods
    w = world
    centre(w, fixed_today)
    imp = preview(w, body)
    (row,) = imp["sections"][0]["rows"]
    assert (row["per_lesson_before"], row["per_lesson_after"]) == (53_846, per_after) and per_after - 53_846 == diff
    assert row["without"] is None and row["after_first"] is None and row["after_next"] is None and row["package_from"] == "с первого урока после 10.12"
    assert imp["per_lesson_changes"] is True and imp["all_pay_from"] is None and imp["partial_basis"] == "none"


def test_row7_an_individual_price_of_600000_is_listed_apart_415000_then_600000(world, fixed_today):
    # 600 000 x 9 / 13 = 415 384.6 -> 415 000; then 600 000.  The student with an individual price is NOT in the general row
    w = world
    m = centre(w, fixed_today)
    give_price(w.db, m, 600_000, reason="скидка")
    imp = preview(w, COMMON_1)
    reason, sp = fact_of(imp)
    assert reason == "override_price" and sp["after_first"] == first("2026-12-11", "2026-12-31", 415_000, "9 уроков из 13") and sp["after_next"] == nxt("2027-01-01", 600_000)
    assert sp["without"]["amount"] == 600_000 and all(ALIYA not in r["student_names"] for s in imp["sections"] for r in s["rows"])
    assert (imp["special_total"], imp["students_affected"]) == (1, 3) and imp["sections"][0]["students"] == 2


def test_row8_paid_in_advance_paid_until_10_03_becomes_28_02_the_rest_215000_is_kept(world, fixed_today):
    # 2 800 000 paid for 4 periods from 11.11 (700 000 each): paid until 10.03.  New book: 11.11-10.12 700 000, 11.12-31.12 485 000, January 700 000, February 700 000 = 2 585 000 -> paid until 28.02,
    # 2 800 000 - 2 585 000 = 215 000 lie on March: not lost
    w = world
    m = centre(w, fixed_today)
    seed_payment(w, m, 2_800_000, D(2026, 11, 11))
    reason, sp = fact_of(preview(w, COMMON_1))
    assert reason == "prepaid" and (sp["paid_until_before"], sp["paid_until_after"], sp["advance_after"]) == ("2027-03-10", "2027-02-28", 215_000)
    assert sp["after_first"]["amount"] == 485_000


def test_row9_a_pause_moves_the_switch_to_31_12_and_the_first_period_is_one_day_for_nothing(world, fixed_today):
    # the pause 01.12-20.12 (20 days) prolongs the period 11.11-10.12 to 30.12; the switch is 31.12.  The old book: 31.12-30.01 = 700 000.  New: the cell 01.12-31.12 from 31.12: Thursday, no lesson -> 0; then 01.01 = 700 000
    w = world
    m = centre(w, fixed_today)
    assert owner(w).post(f"{API}/org/memberships/{m.id}/pauses", json={"first_day": "2026-12-01", "last_day": "2026-12-20"}).status_code == 201
    imp = preview(w, COMMON_1)
    reason, sp = fact_of(imp)
    assert reason == "pause" and sp["switch_on"] == "2026-12-31"
    assert sp["without"] == span(f="2026-12-31", t="2027-01-30", a=700_000, n="2027-01-31")
    assert sp["after_first"] == first("2026-12-31", "2026-12-31", 0, "0 уроков из 13") and sp["after_next"] == nxt("2027-01-01", 700_000)
    assert {s["switch_on"] for s in imp["sections"]} == {"2026-12-11"} and imp["special_total"] == 1


def test_row10_a_group_without_a_schedule_is_an_ordinary_row_by_days_21_of_31(world, fixed_today):
    # no schedule: the part is counted by days: 11.12-31.12 = 21 days of 31 -> 700 000 x 21 / 31 = 474 193.5 -> 474 000
    w = world
    centre(w, fixed_today, schedule=[])
    imp = preview(w, COMMON_1)
    (row,) = imp["sections"][0]["rows"]
    assert row["after_first"] == first("2026-12-11", "2026-12-31", 474_000, "21 день из 31") and imp["special"] == [] and imp["partial_basis"] == "days"


def test_row11_a_group_without_a_price_is_a_special_line_with_no_sums(world, fixed_today):
    w = world
    centre(w, fixed_today, price=None)
    imp = preview(w, COMMON_1)
    reason, sp = fact_of(imp)
    assert reason == "no_price" and sp["switch_on"] == "2026-12-11" and sp["without"] is None and sp["after_first"] is None and sp["after_next"] is None
    assert imp["sections"] == [] and imp["special_total"] == 3 and imp["students_affected"] == 3


def test_row12_february_642000_of_11_lessons_of_12(world, fixed_today):
    # today 20.01.2027, the period 03.01-02.02, the switch 03.02; February 2027 has 12 lessons (1, 3, 5, 8, 10, 12, 15, 17, 19, 22, 24, 26); from 03.02: 11 -> 700 000 x 11 / 12 = 641 666.7 -> 642 000;
    # the old book 03.02-02.03 = 700 000; then 01.03 = 700 000
    w = world
    centre(w, fixed_today, today=D(2027, 1, 20), started=D(2027, 1, 3))
    (row,) = preview(w, COMMON_1)["sections"][0]["rows"]
    assert row["without"] == span(f="2027-02-03", t="2027-03-02", a=700_000, n="2027-03-03")
    assert row["after_first"] == first("2027-02-03", "2027-02-28", 642_000, "11 уроков из 12") and row["after_next"] == nxt("2027-03-01", 700_000)


def test_row13_a_period_that_began_today_all_pay_from_01_02_not_from_01_01(world, fixed_today):
    # the period began today 02.12 (to 01.01): the switch 02.01.  January from the 2nd: the 1st is a lesson day (Friday) and it is not his -> 12 of 13 = 646 154 -> 646 000: NOT a full period
    # (the header must not say «С 01.01 все платят»); the next period, 01.02, is the first full one
    w = world
    centre(w, fixed_today, started=D(2026, 12, 2))
    imp = preview(w, COMMON_1)
    (row,) = imp["sections"][0]["rows"]
    assert imp["sections"][0]["switch_on"] == "2027-01-02" and row["after_first"] == first("2027-01-02", "2027-01-31", 646_000, "12 уроков из 13")
    assert (imp["all_pay_from"], imp["text"]) == ("2027-02-01", "Смена коснётся 3 учеников, с 02.01. С 01.02.2027 все платят 1-го числа.") and "01.01" not in imp["text"]


def test_row14_the_price_of_the_group_rises_on_01_01_the_first_period_is_priced_by_its_first_day(world, fixed_today):
    # 700 000 -> 800 000 from 01.01: the transition period 11.12-31.12 is priced on its FIRST day (700 000): 485 000; the next period 01.01 = 800 000
    w = world
    centre(w, fixed_today)
    give_group_price(w.db, w.group, 800_000, valid_from=D(2027, 1, 1))
    (row,) = preview(w, COMMON_1)["sections"][0]["rows"]
    assert row["without"]["amount"] == 700_000 and row["after_first"] == first("2026-12-11", "2026-12-31", 485_000, "9 уроков из 13") and row["after_next"] == nxt("2027-01-01", 800_000)


# ============================================================================================================ И1: the preview = the saving


def _case(builder):
    return pytest.param(builder, id=builder.__name__)


def c_row1(w, ft):
    return centre(w, ft), COMMON_1


def c_row2(w, ft):
    return centre(w, ft, schedule=TTS), COMMON_1


def c_row3(w, ft):
    return centre(w, ft, started=D(2026, 11, 25)), COMMON_1


def c_row4(w, ft):
    return centre(w, ft, **COMMON_1), COMMON_15


def c_row5(w, ft):
    return centre(w, ft, **COMMON_1), PERSONAL


def c_row6a(w, ft):
    return centre(w, ft), PACK_12


def c_row6b(w, ft):
    return centre(w, ft), PACK_8


def c_row7(w, ft):
    m = centre(w, ft)
    give_price(w.db, m, 600_000)
    return m, COMMON_1


def c_row8(w, ft):
    m = centre(w, ft)
    seed_payment(w, m, 2_800_000, D(2026, 11, 11))
    return m, COMMON_1


def c_row9(w, ft):
    m = centre(w, ft)
    assert owner(w).post(f"{API}/org/memberships/{m.id}/pauses", json={"first_day": "2026-12-01", "last_day": "2026-12-20"}).status_code == 201
    return m, COMMON_1


def c_row10(w, ft):
    return centre(w, ft, schedule=[]), COMMON_1


def c_row11(w, ft):
    return centre(w, ft, price=None), COMMON_1


def c_row12(w, ft):
    return centre(w, ft, today=D(2027, 1, 20), started=D(2027, 1, 3)), COMMON_1


def c_row13(w, ft):
    return centre(w, ft, started=D(2026, 12, 2)), COMMON_1


def c_row14(w, ft):
    m = centre(w, ft)
    give_group_price(w.db, w.group, 800_000, valid_from=D(2027, 1, 1))
    return m, COMMON_1


def c_future_start(w, ft):
    return centre(w, ft, started=D(2027, 1, 5)), COMMON_1


def c_forgiven_the_day_before_the_switch(w, ft):
    # today 10.12: the last day of the period 11.11-10.12 (forgiven in full today), the switch is tomorrow, 11.12
    m = centre(w, ft, today=D(2026, 12, 10))
    r = owner(w).post(f"{API}/org/memberships/{m.id}/writeoffs", json={"amount": 700_000, "reason": "болезнь, договорённость с родителем", "effective_on": "2026-12-10"})
    assert r.status_code in (200, 201), r.text
    return m, COMMON_1


CASES = [_case(f) for f in (c_row1, c_row2, c_row3, c_row4, c_row5, c_row6a, c_row6b, c_row7, c_row8, c_row9, c_row10, c_row11, c_row12, c_row13, c_row14, c_future_start, c_forgiven_the_day_before_the_switch)]


@pytest.mark.parametrize("builder", CASES)
def test_i1_after_the_real_saving_the_book_has_the_periods_and_the_sums_the_preview_told(world, fixed_today, builder):
    # the preview of every row of the table, then the REAL saving, then the account of the student by the real loader on the day-probe (the switch + 62 days): the first and the next period are those of the preview
    w = world
    m, body = builder(w, fixed_today)
    imp = preview(w, body)
    where, fact = fact_of(imp) if imp["students_affected"] else (None, None)
    old_book = None
    if fact is not None:
        old_book = account(w, m.id, date.fromisoformat(fact["switch_on"] if "switch_on" in fact and fact["switch_on"] else where) + timedelta(days=62))        # the OLD book, read BEFORE the saving
    put(w, body, dry=False)
    if fact is None:
        return
    switch = date.fromisoformat(fact["switch_on"] if "switch_on" in fact and fact["switch_on"] else where)
    led = account(w, m.id, switch + timedelta(days=62))
    if fact["after_first"] is None:                                                               # a package / no price: no dates to compare
        assert led.mode == (bl.LESSONS if body.get("period_mode") == "lessons" else led.mode)
        return
    periods = {(s.days[0] if s.by_cell and s.days else s.period_start): s for s in led.segments if s.kind == "period"}
    f, nx = fact["after_first"], fact["after_next"]
    seg = periods[date.fromisoformat(f["from"])]
    assert (seg.days[-1] if seg.days else seg.period_end, seg.amount) == (date.fromisoformat(f["to"]), f["amount"])
    assert periods[date.fromisoformat(nx["from"])].amount == nx["amount"]
    if fact["without"]:                                                                           # FIX1 п. 14: ``without`` is what the OLD book (read before the saving) charges from that day: the borders, the sum, the day of the next charge
        wo = fact["without"]
        old_periods = sorted((s for s in old_book.segments if s.kind == "period"), key=lambda s: s.period_start)
        seg_old = next(s for s in old_periods if (s.days[0] if s.by_cell and s.days else s.period_start) == date.fromisoformat(wo["from"]))
        later = next((s for s in old_periods if (s.days[0] if s.by_cell and s.days else s.period_start) > seg_old.period_end), None)
        assert (seg_old.days[-1] if seg_old.days else seg_old.period_end, seg_old.amount) == (date.fromisoformat(wo["to"]), wo["amount"])
        assert (later.period_start.isoformat() if later else None) == wo["next_charge_on"]
        assert wo["from"] <= f["from"]


# ============================================================================================================ И5: one base for the preview and the saving, in the SAME day


def history_of(w):
    w.db.expire_all()
    return w.org.settings["payments"].get("billing_history")


def book(w, m, day=D(2027, 4, 1)):
    return [(s.period_start, s.period_end, s.amount) for s in account(w, m.id, day).segments if s.kind == "period"]


def test_i5_the_second_saving_of_the_day_replaces_and_is_compared_with_the_book_as_it_is_now(world, fixed_today):
    # in the morning «общий месяц с 15-го» was saved (history: personal, 15th from today).  Now «общий месяц, 1»: it REPLACES the morning version (history after: personal, 1st), the window says so and
    # compares with the book as it is NOW (with the 15th): the student's first piece 11.12-14.12 = 2 lessons (11, 14) of 13 = 107 692 -> 108 000, next 15.12.  After: 11.12-31.12 = 485 000, as for a first saving
    w = world
    m = centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    imp = preview(w, COMMON_1)
    assert imp["replaces_today"] == "общий месяц с 15-го числа" and imp["cancel_today"] is False
    (row,) = imp["sections"][0]["rows"]
    assert row["without"] == span(f="2026-12-11", t="2026-12-14", a=108_000, n="2026-12-15") and row["after_first"] == first("2026-12-11", "2026-12-31", 485_000, "9 уроков из 13")
    put(w, COMMON_1, dry=False)
    assert [(h["from"], h["billing_day"]) for h in history_of(w)] == [("min", 1), ("2026-12-02", 1)] and history_of(w)[1]["billing_anchor"] == "fixed_day"
    seg = [s for s in account(w, m.id, D(2027, 2, 1)).segments if s.kind == "period" and s.period_start == D(2026, 12, 1)][0]
    assert (seg.days[0], seg.days[-1], seg.amount) == (D(2026, 12, 11), D(2026, 12, 31), 485_000)


def test_i5_the_replacement_keeps_the_moment_of_the_decision(world, fixed_today):
    w = world
    centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    at1 = history_of(w)[-1]["at"]
    fixed_today(D(2026, 12, 2))                      # the same day, the clock goes on
    put(w, COMMON_1, dry=False)
    assert history_of(w)[-1]["at"] == at1


def test_i5_a_student_who_came_between_the_two_savings_is_still_after_the_decision(world, fixed_today):
    # saved «общий с 15-го» (T1); then Новенький joins the group (T1 < joined); then the owner saves «общий, 1».  Between: he joins and goes by the 15th AT ONCE: 02.12-14.12 = 6 lessons of 13 = 323 077 -> 323 000.
    # The replacement keeps T1, so he goes by the 1st at once: 02.12-31.12 has 13 lessons of 13 (Dec 2, 4, 7, 9, 11, 14, ...) = 700 000 "13 уроков из 13".  The window says: «период, начатый сегодня, будет пересчитан»
    w = world
    centre(w, fixed_today)
    with clock_at("08:00"):      # the first saving is BEFORE the coming (the helper writes a student down at 09:00, before the lesson of 10:00): the newcomer joined after its moment
        put(w, COMMON_15, dry=False)
    newcomer = fresh_student(w, "Новенький")
    add(w, newcomer)
    imp = preview(w, COMMON_1)
    reason, sp = fact_of(imp, "Ученик Новенький")
    assert reason == "joined_today" and sp["without"] == span(f="2026-12-02", t="2026-12-14", a=323_000, n="2026-12-15")
    assert sp["after_first"] == first("2026-12-02", "2026-12-31", 700_000, "13 уроков из 13") and sp["switch_on"] == "2026-12-02"
    put(w, COMMON_1, dry=False)
    m = membership(w, newcomer)
    seg = next(s for s in account(w, m.id, D(2027, 2, 1)).segments if s.kind == "period")
    assert (seg.days[0], seg.days[-1], seg.amount) == (D(2026, 12, 2), D(2026, 12, 31), 700_000)         # the saved book = the window


@pytest.mark.parametrize("started, pause_days", [(D(2026, 10, 31), None), (D(2026, 11, 11), ("2026-12-01", "2026-12-20")), (D(2026, 10, 31), ("2026-12-01", "2026-12-05"))],
                         ids=["day_31", "pause", "day_31_and_pause"])
def test_i5_the_cancel_of_todays_saving_deletes_it_and_the_book_is_the_book_before_the_first_saving(world, fixed_today, started, pause_days):
    # the student of the 31st (chain 31.10, 30.11, 31.12 ...) or a student whose chain a pause moved: a twin entry with ``defer`` would restart the chain at the start of the next period (the 31st would slide
    # to the 28th for good).  The cancel DELETES today's entry: the history is again [personal from always] and the book (periods and sums, a year ahead) is that of before the first saving
    w = world
    m = centre(w, fixed_today, started=started)
    if pause_days:
        assert owner(w).post(f"{API}/org/memberships/{m.id}/pauses", json={"first_day": pause_days[0], "last_day": pause_days[1]}).status_code == 201
    before = book(w, m)
    put(w, COMMON_15, dry=False)
    assert book(w, m) != before                                                                 # the switch did change the book
    imp = preview(w, PERSONAL)
    assert imp["cancel_today"] is True and imp["replaces_today"] is None and imp["sections"] == [] and imp["special"] == []
    assert imp["text"] == "Смена, сохранённая сегодня, отменяется — ни у кого ничего не изменится" and imp["students_affected"] == 0 and imp["already_on_new_students"] == 0
    put(w, PERSONAL, dry=False)
    assert [h["from"] for h in history_of(w)] == ["min"] and "defer" not in history_of(w)[0] and book(w, m) == before            # no entry of today, no twin: the book is the one before the first saving


def test_i5_the_cancel_with_a_student_who_came_in_between_recalculates_his_period_both_branches(world, fixed_today):
    # «общий с 15-го» saved; Новенький comes (his period goes by the 15th at once: 02.12-14.12 = 323 000); the owner returns «свой месяц»: today's entry is deleted, his period 02.12-01.01 is a full personal one
    # = 700 000.  The list is NOT empty: his line «период, начатый сегодня, будет пересчитан»; the others - nothing changes
    w = world
    centre(w, fixed_today)
    with clock_at("08:00"):      # the first saving is BEFORE the coming (the helper writes a student down at 09:00, before the lesson of 10:00): the newcomer joined after its moment
        put(w, COMMON_15, dry=False)
    newcomer = fresh_student(w, "Новенький")
    add(w, newcomer)
    imp = preview(w, PERSONAL)
    # правка 3 (А3): the window of a cancel is the lines «Сейчас → После отмены» on the real lessons as of today (not the lines of a switch): the newcomer's period of the 15th (02.12-14.12: lessons 2, 4, 7, 9, 11, 14 = 6 of 13 =
    # 700 000 x 6 / 13 = 323 077 -> 323 000) becomes a full personal period 02.12-01.01 = 700 000; nobody else has a charge that differs
    assert imp["cancel_today"] is True and imp["special_total"] == 0 and imp["special"] == [] and imp["sections"] == [] and imp["students_affected"] == 1
    (row,) = imp["cancel_rows"]
    assert row["student_names"] == ["Ученик Новенький"] and row["students"] == 1 and row["group_name"] == w.group.name
    assert row["now"] == {"kind": "period", "from": "2026-12-02", "to": "2026-12-14", "amount": 323_000, "price": None, "part_text": "6 уроков из 13", "package_size": None, "state": None, "text": "02.12–14.12: 323\u00a0000\u00a0сум (6 уроков из 13)"}
    assert row["after_cancel"] == {"kind": "period", "from": "2026-12-02", "to": "2027-01-01", "amount": 700_000, "price": None, "part_text": "", "package_size": None, "state": None, "text": "02.12–01.01: 700\u00a0000\u00a0сум"}
    assert imp["text"] == "Смена, сохранённая сегодня, отменяется. У 1 ученика изменятся начисления после смены"
    put(w, PERSONAL, dry=False)
    assert [s.amount for s in account(w, membership(w, newcomer).id, D(2027, 2, 1)).segments if s.kind == "period"][0] == 700_000


def test_i5_the_cancel_without_anybody_new_is_an_empty_list(world, fixed_today):
    w = world
    centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    imp = preview(w, PERSONAL)
    assert imp["empty_reason"] == "nobody_changes" and imp["students_affected"] == 0 and imp["cancel_today"] is True


def test_return_at_half_way_to_a_third_way_both_groups_of_students(world, fixed_today):
    # «общий, 1» saved on 02.12.  On 15.12 the owner chooses a third way, «общий, 15».  X (period 11.11) is already on the shared month since 11.12 (cell 01.12-31.12, 485 000): his book changes on 01.01 (the start of
    # the next cell): the old book (shared 1) 01.01-31.01 = 700 000, the next 01.02; the new: cell 15.12-14.01 from 01.01 = 6 lessons of 13 = 323 000, then 15.01 = 700 000.
    # Y (period 25.11) has NOT begun on the shared month (his switch is 25.12): the third way replaces it at once: the old book = the pending shared 1: 25.12-31.12 = lessons 25, 28, 30 = 3 of 13 = 162 000, the next 01.01;
    # the new: the cell 15.12-14.01 from 25.12 = 25, 28, 30, 1, 4, 6, 8, 11, 13 = 9 of 13 = 484 615 -> 485 000, then 15.01
    w = world
    mx = centre(w, fixed_today)
    my = membership(w, w.students[1])
    stay(w, my, D(2026, 11, 25))
    put(w, COMMON_1, dry=False)
    fixed_today(D(2026, 12, 15))
    imp = preview(w, COMMON_15)
    _, x = fact_of(imp, "Каримова Алия")
    assert x["without"] == span(f="2027-01-01", t="2027-01-31", a=700_000, n="2027-02-01") and x["after_first"] == first("2027-01-01", "2027-01-14", 323_000, "6 уроков из 13") and x["after_next"]["from"] == "2027-01-15"
    day, y = fact_of(imp, "Юсупов Бек")
    assert day == "2026-12-25" and y["without"] == span(f="2026-12-25", t="2026-12-31", a=162_000, n="2027-01-01") and y["after_first"] == first("2026-12-25", "2027-01-14", 485_000, "9 уроков из 13")
    put(w, COMMON_15, dry=False)
    seg = next(s for s in account(w, my.id, D(2027, 3, 1)).segments if s.kind == "period" and s.period_start == D(2026, 12, 15))
    assert (seg.days[0], seg.days[-1], seg.amount) == (D(2026, 12, 25), D(2027, 1, 14), 485_000)


def test_return_to_the_old_way_after_a_part_has_moved_shows_who_is_already_on_it(world, fixed_today):
    # «общий, 1» is saved on 02.12 (everyone: 11.12), on 15.12 the owner returns to «свой месяц»: the students who are not on the shared month yet (a period of 25.11 switches on 25.12) already live by the personal
    # month - «уже действует» - and the book does not change for them in any week but the one that the pending shared month would have given
    w = world
    centre(w, fixed_today)
    stay(w, membership(w, w.students[1]), D(2026, 11, 25))
    put(w, COMMON_1, dry=False)
    fixed_today(D(2026, 12, 15))
    imp = preview(w, PERSONAL)
    assert imp["already_on_new_students"] == 1 and imp["cancel_today"] is False and imp["replaces_today"] is None


def test_a_student_whose_start_is_in_the_future_goes_by_the_new_way_from_his_first_day(world, fixed_today):
    # he joins on 05.01.2027 (Tuesday): no period has begun, the new way is his from the first day.  Old book: the personal month 05.01-04.02 = 700 000, the next charge 05.02.  New: the cell 01.01-31.01 from 05.01: Mon/Wed/Fri
    # 6, 8, 11, 13, 15, 18, 20, 22, 25, 27, 29 = 11 of 13 = 592 308 -> 592 000; then 01.02 = 700 000.  The section is dated by the first day of HIS period, 05.01
    w = world
    centre(w, fixed_today, started=D(2027, 1, 5))
    imp = preview(w, COMMON_1)
    (row,) = imp["sections"][0]["rows"]
    assert imp["sections"][0]["switch_on"] == "2027-01-05" and row["without"] == span(f="2027-01-05", t="2027-02-04", a=700_000, n="2027-02-05")
    assert row["after_first"] == first("2027-01-05", "2027-01-31", 592_000, "11 уроков из 13") and row["after_next"] == nxt("2027-02-01", 700_000)


def test_a_student_who_came_after_the_first_saving_and_left_the_same_day_leaves_no_trace_and_breaks_nothing(world, fixed_today):
    # «пакет 12» saved in the morning; Новенький joins and is taken out the same day: the stay of ONE day is removed by the leave (no stay, no book).  The window reads the memberships closed today too
    # (``_closed_today``: a stay that ends after the day the version began) and finds nothing to recount: he is nowhere, the others are listed as always
    from src.auth.leave_service import LeaveService

    w = world
    centre(w, fixed_today)
    put(w, PACK_12, dry=False)
    newcomer = fresh_student(w, "Новенький")
    add(w, newcomer)
    LeaveService(w.db).leave(str(w.org.id), str(w.group.id), str(newcomer.id), str(w.owner.id), "owner", None, money=True)
    imp = preview(w, COMMON_1)
    listed = [n for sec in imp["sections"] for r in sec["rows"] for n in r["student_names"]] + [sp["student_name"] for sp in imp["special"]]
    assert "Ученик Новенький" not in listed and imp["students_affected"] == 3 and imp["replaces_today"] == "пакет из 12 уроков"


# ============================================================================================================ the rest of А6


def test_i7_420_students_the_groups_are_made_before_the_cut_the_names_are_whole(world, fixed_today):
    # 210 students by the general rule and 210 with an individual price: one section, one row of 210 students with 210 names (nothing is cut), the special list is cut at 200 and says so
    w = world
    centre(w, fixed_today)
    group = w.group
    for i in range(417):
        s = make_student(w.db, w.org, group, f"Имя{i:03d}", f"Фамилия{i:03d}")
        stay(w, membership(w, s), D(2026, 11, 11))
    w.db.commit()
    from src.models.auth import StudentGroup

    memberships = w.db.query(StudentGroup).filter_by(group_id=group.id).order_by(StudentGroup.id).all()
    assert len(memberships) == 420
    for m in memberships[:210]:
        give_price(w.db, m, 600_000)
    imp = preview(w, COMMON_1)
    assert imp["students_affected"] == 420 and imp["special_total"] == 210 and imp["special_truncated"] is True and len(imp["special"]) == 200
    (sec,) = imp["sections"]
    (row,) = sec["rows"]
    assert sec["students"] == 210 and row["students"] == 210 and len(row["student_names"]) == 210 and row["student_names"] == sorted(row["student_names"], key=str.casefold)


def test_i7_the_number_of_queries_and_of_runs_of_the_book_do_not_grow_with_the_centre(world, fixed_today, monkeypatch):
    # the ceiling: a membership is run TWICE (before: 3, and one more of the loader) and the window asks no more of the database than before (22 statements for three students; before the pack: 23)
    w = world
    centre(w, fixed_today)
    calls = []
    real = bl.run_ledger
    monkeypatch.setattr(bl, "run_ledger", lambda inp: (calls.append(1), real(inp))[1])
    small, _ = count_queries(w, lambda: put(w, COMMON_1))
    assert len(calls) == 2 * 3 and small <= 27      # 26 -> 27: LEDGER-FREEZE В: +1 (the records of the decisions of the series, read once per loader);  25 -> 26: LEDGER-FREEZE Б2: +1 (the confirmed debts of the journal of money, read once per loader when a debt is looked at);  23 -> 25: LEDGER-FREEZE А1: +2 (the journals of the groups: when a slot was written down, the stops as written) per run of the loader
    for i in range(30):
        s = make_student(w.db, w.org, w.group, f"Имя{i:03d}", f"Фамилия{i:03d}")
        stay(w, membership(w, s), D(2026, 11, 11))
    calls.clear()
    big, _ = count_queries(w, lambda: put(w, COMMON_1))
    assert len(calls) == 2 * 33 and big <= small + 2


def test_i9_a_student_in_two_groups_is_two_rows_and_one_student(world, fixed_today):
    w = world
    centre(w, fixed_today)
    second = make_group(w.db, w.org, w.teacher, "Вторая")
    w.db.commit()
    give_group_price(w.db, second, 700_000)
    set_schedule(w, MWF, group=second)
    add(w, w.students[0], group=second)
    stay(w, membership(w, w.students[0], second), D(2026, 11, 11))
    imp = preview(w, COMMON_1)
    names = sorted(r["group_name"] for s in imp["sections"] for r in s["rows"] if ALIYA in r["student_names"])
    assert names == sorted([w.group.name, "Вторая"]) and imp["students_affected"] == 3 and imp["sections"][0]["students"] == 3


def test_empty_centre_says_so(world, fixed_today):
    from sqlalchemy import text

    w = world
    fixed_today(D(2026, 12, 2))
    settings_block(w, accounting_start_date="2026-09-01")
    w.db.execute(text("TRUNCATE student_groups CASCADE"))
    w.db.commit()
    imp = preview(w, COMMON_1)
    assert (imp["empty_reason"], imp["text"], imp["sections"], imp["students_affected"]) == ("empty_centre", "В центре ещё нет учеников и оплат — способ оплаты действует с начала учёта", [], 0)


def package_world(w, fixed_today):
    """A package of 12; five lessons held (23.11, 25.11, 27.11, 30.11, 02.12) by every student: the package is in progress."""
    fixed_today(D(2026, 12, 2))
    settings_block(w, period_mode="lessons", lessons_per_payment=12, accounting_start_date="2026-09-01", billing_history=[{"from": "min", "period_mode": "lessons", "lessons_per_payment": 12}])
    give_group_price(w.db, w.group, 700_000)
    set_schedule(w, MWF)
    from src.models.auth import GroupAttendance

    for s in w.students:
        stay(w, membership(w, s), D(2026, 11, 23))
    for day in (D(2026, 11, 23), D(2026, 11, 25), D(2026, 11, 27), D(2026, 11, 30), D(2026, 12, 2)):              # one held lesson of the group, every student present
        w.db.add(GroupAttendance(org_id=w.org.id, group_id=w.group.id, lesson_date=day.isoformat(), lesson_id=f"s{day.isoweekday()}", status="completed",
                                 records={str(s.id): "present" for s in w.students}, roster_snapshot=[{"student_id": str(s.id)} for s in w.students]))
    w.db.commit()


def test_a_package_in_progress_the_switch_is_a_forecast_by_the_schedule(world, fixed_today):
    # the 12th lesson by the schedule: after the 5 held, Dec 4, 7, 9, 11, 14, 16, 18 -> the 12th is 18.12: the new way begins ≈ 19.12.  The cell 01.12-31.12 from 19.12: lessons 21, 23, 25, 28, 30 = 5 of 13 =
    # 700 000 x 5 / 13 = 269 230.8 -> 269 000; then 01.01 = 700 000.  The sums are a FORECAST (the lessons not held count as held); the price of a lesson: a package of 12 = 58 333, a month 700 000 / 13 = 53 846
    w = world
    package_world(w, fixed_today)
    imp = preview(w, COMMON_1)
    reason, sp = fact_of(imp)
    assert reason == "package_running" and sp["switch_on"] == "2026-12-19" and sp["switch_is_forecast"] is True and sp["without"] is None
    assert sp["after_first"] == first("2026-12-19", "2026-12-31", 269_000, "5 уроков из 13") and sp["after_next"] == nxt("2027-01-01", 700_000)
    assert (sp["per_lesson_before"], sp["per_lesson_after"]) == (58_333, 53_846) and imp["pending_package_students"] == 3 and imp["all_pay_from"] is None


def test_all_students_with_a_package_in_progress_and_no_schedule_the_switch_is_unknown(world, fixed_today):
    # no schedule: nothing to forecast: the switch is «когда закончится пакет» (null); latest_switch is never 9999-12-31; the answer is calm
    w = world
    package_world(w, fixed_today)
    set_schedule(w, [])
    imp = preview(w, COMMON_1)
    assert imp["empty_reason"] == "all_packages_running" and imp["first_switch"] is None and imp["latest_switch"] is None and imp["no_forecast_students"] == 3
    assert all(sp["reason"] == "package_running" and sp["switch_on"] is None and sp["switch_is_forecast"] is False for sp in imp["special"]) and "9999" not in json.dumps(imp)
    put(w, COMMON_1, dry=False)                                                                 # the saving does not fall over, and the journal has no 9999-12-31 either
    w.db.expire_all()
    (row,) = w.db.query(OrgMoneyAudit).filter_by(org_id=w.org.id, action="billing_regime_changed").all()
    assert "9999" not in json.dumps(row.details)


# ============================================================================================================ А5: the windows of a price are no longer silent for a student on packages (П-8)


def test_a5_the_window_of_the_group_price_and_of_the_individual_price_tell_the_next_package(world, fixed_today):
    # a package of 12, five lessons held: package 1 ends 18.12 (priced 700 000 by its first lesson, frozen); package 2 begins 21.12 (21, 23, 25, 28, 30, 1, 4, 6, 8, 11, 13, 15), still before the price: 700 000; package 3
    # begins Monday 18.01 and is the FIRST whose first lesson is on or after 01.01 -> «следующий пакет: 700 000 → 800 000 сум (≈ с 18.01)».  Before the pack both windows said «деньги учеников не изменятся»
    from src.auth import payments_texts as tx

    w = world
    package_world(w, fixed_today)
    words = f"следующий пакет: {tx.num(700_000)} → {tx.money(800_000)} (≈ с 18.01)"
    c = owner(w)
    r = c.put(f"{API}/org/groups/{w.group.id}/price", params={"dry_run": 1}, json={"amount": 800_000, "valid_from": "2027-01-01"})
    assert r.status_code == 200, r.text
    money = r.json()["impact"]["money"]
    assert money["next_period_students"] == 3 and money["next_period_delta_total"] == 300_000 and money["items_total"] == 3
    one = next(i for i in money["items"] if i["student_name"] == ALIYA)
    assert one["next_period"]["period_from"] == "2027-01-18" and (one["next_period"]["amount_before"], one["next_period"]["amount_after"]) == (700_000, 800_000) and words in one["text"]
    assert "Деньги учеников не изменятся" not in money["text"]
    m = membership(w)
    r = c.put(f"{API}/org/memberships/{m.id}/price-override", params={"dry_run": 1}, json={"amount": 800_000, "valid_from": "2027-01-01", "reason": "договорённость с родителем"})
    assert r.status_code == 200, r.text
    money = r.json()["impact"]["money"]
    assert money["next_period_students"] == 1 and money["items"][0]["next_period"]["period_from"] == "2027-01-18" and words in money["items"][0]["text"]


def test_a5_a_package_that_has_begun_keeps_the_old_price_and_nothing_to_say_when_it_costs_the_same(world, fixed_today):
    # the price rises on 01.12 (before): package 1 began on 23.11 -> frozen; package 2 begins 21.12 -> 800 000: the line names 21.12.  A price that does not change the cost of the next package says nothing
    w = world
    package_world(w, fixed_today)
    c = owner(w)
    money = c.put(f"{API}/org/groups/{w.group.id}/price", params={"dry_run": 1}, json={"amount": 800_000, "valid_from": "2026-12-03"}).json()["impact"]["money"]
    assert next(i for i in money["items"] if i["student_name"] == ALIYA)["next_period"]["period_from"] == "2026-12-21"
    same = c.put(f"{API}/org/groups/{w.group.id}/price", params={"dry_run": 1}, json={"amount": 700_000, "valid_from": "2027-01-01"}).json()["impact"]["money"]
    assert same["next_period_students"] == 0


def journal(w):
    return owner(w).get(f"{API}/org/settings/payments/history").json()["items"]


def test_the_journal_says_what_the_window_said(world, fixed_today):
    # the record of the saving is the SAME answer: the summary, the sections, the special; the names - up to 50 per row and the number of the rest
    w = world
    m = centre(w, fixed_today)
    give_price(w.db, m, 600_000)
    for i in range(60):
        s = make_student(w.db, w.org, w.group, f"Имя{i:03d}", f"Фамилия{i:03d}")
        stay(w, membership(w, s), D(2026, 11, 11))
    dry = preview(w, COMMON_1)
    put(w, COMMON_1, dry=False)
    (row,) = [i for i in journal(w) if i["action"] == "billing_regime_changed"]
    d = row["details"]
    for key in ("students_affected", "unchanged_students", "already_on_new_students", "first_switch", "latest_switch", "all_pay_from", "all_pay_day", "partial_basis", "per_lesson_changes", "computed_on",
                "pending_package_students", "no_forecast_students", "replaces_today", "cancel_today", "empty_reason", "special_total", "special_truncated"):
        assert d[key] == dry[key], key
    assert row["text"].endswith(dry["text"]) and d["text"] != "" and "charged_before_total" not in d and "horizon_days" not in d
    (sec,) = d["sections"]
    (jrow,) = sec["rows"]
    assert sec["switch_on"] == "2026-12-11" and sec["students"] == dry["sections"][0]["students"] == 62 and len(jrow["student_names"]) == 50 and jrow["names_more"] == 12
    assert jrow["without"] == dry["sections"][0]["rows"][0]["without"] and jrow["after_first"] == dry["sections"][0]["rows"][0]["after_first"]
    assert d["special"] == dry["special"] and len(d["special"]) == 1


def test_the_journal_of_a_cancel_says_it_is_a_return(world, fixed_today):
    w = world
    centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    put(w, PERSONAL, dry=False)
    rows = [i for i in journal(w) if i["action"] == "billing_regime_changed"]
    assert len(rows) == 2 and rows[0]["details"]["cancel_today"] is True and rows[0]["text"] == "Смена способа оплаты, сохранённая сегодня, отменена" and "Начнёт действовать" not in rows[0]["text"]


def test_a_second_student_of_the_same_outcome_in_two_groups_is_two_rows_in_one_section(world, fixed_today):
    w = world
    centre(w, fixed_today)
    other = make_group(w.db, w.org, w.teacher, "Группа Б")
    give_group_price(w.db, other, 700_000)
    set_schedule(w, TTS, group=other)
    s = make_student(w.db, w.org, other, "Эмин", "Аббасов")
    stay(w, membership(w, s, other), D(2026, 11, 11))
    imp = preview(w, COMMON_1)
    (sec,) = imp["sections"]
    assert sec["students"] == 4 and [r["group_name"] for r in sec["rows"]] == [w.group.name, "Группа Б"] and sec["rows"][1]["after_first"]["amount"] == 450_000


# ============================================================================================================ the example for the screens (a file, only when asked)


def test_the_example_answers_for_the_screens(world, fixed_today):
    # one centre: rows 1-3 and 7-11 of the table (two groups on different days, a period of 25.11, an individual price, an advance, a pause, no schedule, no price).  Written to the folder
    # of REGIME_PREVIEW_EXAMPLES when the variable is set; always checked
    w = world
    m1 = centre(w, fixed_today)                                         # Каримова Алия: row 1; Юсупов Бек, Орлова Дана: the same
    stay(w, membership(w, w.students[2]), D(2026, 11, 25))             # Орлова Дана: row 3 (25.12)
    give_price(w.db, membership(w, w.students[1]), 600_000)            # Юсупов Бек: row 7
    prepaid = make_student(w.db, w.org, w.group, "Айдар", "Аликулов")
    stay(w, membership(w, prepaid), D(2026, 11, 11))
    seed_payment(w, membership(w, prepaid), 2_800_000, D(2026, 11, 11))      # row 8
    paused = make_student(w.db, w.org, w.group, "Бахтиёр", "Бекмуратов")
    stay(w, membership(w, paused), D(2026, 11, 11))
    assert owner(w).post(f"{API}/org/memberships/{membership(w, paused).id}/pauses", json={"first_day": "2026-12-01", "last_day": "2026-12-20"}).status_code == 201     # row 9
    seed_payment(w, membership(w, paused), 1_400_000, D(2026, 11, 11))      # FIX1 п. 4: the paused student is ALSO paid ahead: the reason stays «pause», the dates and the rest are in his line (paid until 30.01 -> 31.01)
    tts = make_group(w.db, w.org, w.teacher, "Математика 7 (вт, чт, сб)")
    free = make_group(w.db, w.org, w.teacher, "Шахматы без расписания")
    bare = make_group(w.db, w.org, w.teacher, "Группа без цены")
    w.db.commit()
    give_group_price(w.db, tts, 700_000)
    give_group_price(w.db, free, 700_000)
    set_schedule(w, TTS, group=tts)
    set_schedule(w, [], group=free)
    for group, first_name, last_name in ((tts, "Эмин", "Аббасов"), (tts, "Лола", "Рахимова"), (free, "Тимур", "Хасанов"), (bare, "Зарина", "Юлдашева")):          # rows 2, 10, 11
        s = make_student(w.db, w.org, group, first_name, last_name)
        stay(w, membership(w, s, group), D(2026, 11, 11))
    imp = preview(w, COMMON_1)
    assert m1 is not None and {s["switch_on"] for s in imp["sections"]} == {"2026-12-11", "2026-12-25"} and {sp["reason"] for sp in imp["special"]} == {"override_price", "prepaid", "pause", "no_price"}
    assert imp["students_affected"] == 9 and sum(s["students"] for s in imp["sections"]) + imp["special_total"] == 9
    folder = os.environ.get("REGIME_PREVIEW_EXAMPLES")
    if folder:
        put(w, COMMON_1, dry=False)
        (row,) = [i for i in journal(w) if i["action"] == "billing_regime_changed"]
        Path(folder, "preview-example.json").write_text(json.dumps(imp, ensure_ascii=False, indent=2), encoding="utf-8")
        Path(folder, "journal-example.json").write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")

"""REGIME-PREVIEW правка 3 (03.12.2026, PostgreSQL): «смена действует с момента сохранения» through the routes of the product - the window and the saving say the same, and a mark of a lesson that begins AFTER the saving changes nothing.

The world: a package of 10 lessons, the price 650 000 for the package AND for the shared month (the group has ONE price; the numbers of a package at another price are in ``test_billing_ledger_regime_moment``), Mon/Wed/Fri 15:00-16:00 (10:00 UTC),
December 2026: 2, 4, 7, 9, 11, 14, 16, 18, 21, 23, 25, 28, 30 (13 lessons), November: 2, 4, 6, 9, 11, 13, 16, 18, 20, 23, 25, 27, 30.  The clock of a test is ``ALGO_TEST_CLOCK`` (Tashkent ``HH:MM`` of the day).  A student who joined on a
day has his stay from 11:00 Tashkent of that day.  Every number is written from these rows (LESSONS 216, 224).
"""
import json
import os
from datetime import date, datetime
from pathlib import Path

import pytest

from src.auth import ledger_service as ls
from src.auth import regime_preview as rp
from src.models.auth import GroupAttendance, OrgMoneyAudit

from tests.money1b_helpers import add, clock_at, fresh_student, set_schedule, slot
from tests.pg_world import give_group_price, give_price, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, seed_payment, settings_block, stay  # noqa: F401  (fixtures)
from tests.test_regime_preview_fix2_pg import real_book
from tests.test_regime_preview_pg import COMMON_1, COMMON_15, PERSONAL, fact_of, first, nxt, preview, put

pytestmark = needs_pg
D = date
SLOTS = [slot("mon", 1, "2026-09-01", "15:00", "16:00"), slot("wed", 3, "2026-09-01", "15:00", "16:00"), slot("fri", 5, "2026-09-01", "15:00", "16:00")]
PACK = {"period_mode": "lessons", "lessons_per_payment": 10}
H_PACK = [{"from": "min", **PACK}]
NB = " "


def money(n):
    return f"{n:,}".replace(",", NB) + NB + "сум"


def centre(w, ft, monkeypatch, *, today, hhmm, joined, history=None, price=650_000):
    """The three students joined on ``joined``; the way is «пакет 10» (the history of the centre); the clock stands at ``hhmm`` of ``today``."""
    monkeypatch.setenv("ALGO_TEST_CLOCK", hhmm)
    ft(today)
    settings_block(w, accounting_start_date="2026-09-01", billing_history=history or H_PACK, **PACK)
    give_group_price(w.db, w.group, price)
    set_schedule(w, SLOTS)
    for s in w.students:
        stay(w, membership(w, s), joined)


def mark(w, days, students=None, status="completed", mark_="present"):
    """The lessons of ``days`` are held (a closed attendance: the students are in the roster and marked ``mark_``)."""
    chosen = students or w.students
    for day in days:
        w.db.add(GroupAttendance(org_id=w.org.id, group_id=w.group.id, lesson_date=day.isoformat(), lesson_id={1: "mon", 3: "wed", 5: "fri"}[day.isoweekday()], status=status,
                                 records={str(s.id): mark_ for s in chosen} if status == "completed" else {}, roster_snapshot=[{"student_id": str(s.id)} for s in chosen]))
    w.db.commit()


def regime_rows(w):
    w.db.expire_all()
    rows = w.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == w.org.id, OrgMoneyAudit.action == "billing_regime_changed").order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id).all()
    return [r.details for r in rows]


# ============================================================================================================ A8 № 2: Monday 07.12 10:00, nothing counted before, the lesson of 07.12 15:00 is marked in the evening


def test_a8_2_the_window_and_the_saving_agree_and_the_mark_of_the_evening_lesson_changes_nothing(world, fixed_today, monkeypatch):
    # the students joined on Saturday 05.12: there is no lesson before the saving at all.  07.12 10:00: n = 0 -> the new way (shared month from the 1st) acts from 07.12: the lessons 7, 9, 11, 14, 16, 18, 21, 23, 25, 28, 30
    # = 11 of 13: 650 000 x 11 / 13 = 550 000.  The package that has not begun is what the old way has: the words of the server (А6)
    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 12, 5))
    imp = preview(w, COMMON_1)
    assert imp["special"] == [] and imp["unmarked_before_students"] == 0
    (sec,) = imp["sections"]
    (row,) = sec["rows"]
    assert sec["switch_on"] == "2026-12-07" and row["students"] == 3 and row["depends_on_marks"] is False
    assert row["after_first"] == first("2026-12-07", "2026-12-31", 550_000, "11 уроков из 13") and row["after_next"] == nxt("2027-01-01", 650_000)
    assert row["without"] == {"kind": "package", "package_size": 10, "amount": 650_000, "text": f"пакет из 10 уроков — {money(650_000)}, начнётся с первого урока"}
    put(w, COMMON_1, dry=False)
    before = real_book(w, D(2027, 2, 1))
    assert before[D(2026, 12, 7)] == (D(2026, 12, 31), 550_000)
    # the evening: the lesson of 15:00 is marked (it began AFTER the saving at 10:00): the book is the same, to the sum
    mark(w, [D(2026, 12, 7)])
    assert real_book(w, D(2027, 2, 1)) == before


# ============================================================================================================ A8 № 1 (the late mark of a lesson before the saving moves the day) and the mark of a lesson after it does not


def test_a8_1_the_lesson_that_began_after_the_saving_is_not_asked_whenever_it_is_marked(world, fixed_today, monkeypatch):
    # Thursday 03.12 10:00, the students joined on 03.12 (11:00): no lesson before the saving (the first is Friday 04.12): n = 0 -> 03.12 whatever is marked later.  The month from 03.12: 4, 7, 9, ..., 30 = 12 of 13: 650 000 x 12 / 13 = 600 000
    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 3), hhmm="10:00", joined=D(2026, 12, 3))
    imp = preview(w, COMMON_1)
    (sec,) = imp["sections"]
    assert sec["switch_on"] == "2026-12-03" and sec["rows"][0]["after_first"] == first("2026-12-03", "2026-12-31", 600_000, "12 уроков из 13") and imp["unmarked_before_students"] == 0
    put(w, COMMON_1, dry=False)
    before = real_book(w, D(2027, 2, 1))
    assert before[D(2026, 12, 3)] == (D(2026, 12, 31), 600_000)
    mark(w, [D(2026, 12, 4), D(2026, 12, 7), D(2026, 12, 9)])
    assert real_book(w, D(2027, 2, 1)) == before


def test_a8_the_lesson_before_the_saving_without_a_mark_is_told_by_the_window_and_the_late_mark_is_an_honest_correction(world, fixed_today, monkeypatch):
    # saved on Monday 07.12 at 10:00; the students joined on Thursday 03.12 and the lesson of Friday 04.12 15:00 has NO mark: n = 0 -> 07.12: 11 of 13 = 550 000, and the window says «depends_on_marks» (A5) for the 3 students.
    # The mark of 04.12 comes later: the package has begun (lessons 4, 7, 9, 11, 14, 16, 18, 21, 23, 25 are its ten, the 10th is 25.12) -> the new way acts from 26.12; the month: 28, 30 = 2 of 13 = 650 000 x 2 / 13 = 100 000;
    # the package 650 000 (the price of the group): 750 000 in December.  (A8 № 7.)
    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 12, 3))
    imp = preview(w, COMMON_1)
    (sec,) = imp["sections"]
    (row,) = sec["rows"]
    assert (sec["switch_on"], row["students"], row["depends_on_marks"], imp["unmarked_before_students"]) == ("2026-12-07", 3, True, 3)
    assert row["after_first"] == first("2026-12-07", "2026-12-31", 550_000, "11 уроков из 13")
    put(w, COMMON_1, dry=False)
    assert real_book(w, D(2027, 2, 1))[D(2026, 12, 7)] == (D(2026, 12, 31), 550_000)
    fixed_today(D(2026, 12, 31))
    mark(w, [D(2026, 12, 4), D(2026, 12, 7), D(2026, 12, 9), D(2026, 12, 11), D(2026, 12, 14), D(2026, 12, 16), D(2026, 12, 18), D(2026, 12, 21), D(2026, 12, 23), D(2026, 12, 25)])
    w.db.expire_all()
    book = real_book(w, D(2027, 2, 1))
    assert book[D(2026, 12, 26)] == (D(2026, 12, 31), 100_000) and D(2026, 12, 7) not in book          # the new way from 26.12 (the day after the 10th lesson, 25.12)
    from tests.money1b_helpers import account

    package = [s for s in account(w, membership(w).id, D(2027, 2, 1)).segments if s.kind == "package"]
    assert [(s.days[0], s.days[-1], s.amount) for s in package] == [(D(2026, 12, 4), D(2026, 12, 25), 650_000)]


# ============================================================================================================ A8 № 4 + А6: the second package is paid, the saving is in the morning


def test_a8_4_a_second_package_paid_and_not_begun_is_money_of_the_new_way_and_the_window_says_it_in_words(world, fixed_today, monkeypatch):
    # the students joined on Thursday 12.11; 10 lessons are held before 07.12 (Fri 13.11, 16, 18, 20, 23, 25, 27, 30, 02.12, 04.12) and marked; paid: package 1 on 12.11 (650 000) and package 2 on 04.12 (650 000).
    # Saved on Monday 07.12 at 10:00: n = 10, the lesson of 07.12 15:00 begins after the saving -> the new way from 07.12: 11 of 13 = 550 000; the paid package 2 (650 000) covers it, 650 000 - 550 000 = 100 000 stay (an advance)
    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 11, 12))
    mark(w, [D(2026, 11, 13), D(2026, 11, 16), D(2026, 11, 18), D(2026, 11, 20), D(2026, 11, 23), D(2026, 11, 25), D(2026, 11, 27), D(2026, 11, 30), D(2026, 12, 2), D(2026, 12, 4)])
    for s in w.students:
        seed_payment(w, membership(w, s), 650_000, D(2026, 11, 12))
        seed_payment(w, membership(w, s), 650_000, D(2026, 12, 4))
    imp = preview(w, COMMON_1)
    assert imp["sections"] == [] and imp["special_by_reason"] == {"prepaid": 3} and imp["unmarked_before_students"] == 0
    sp = imp["special"][0]
    assert sp["switch_on"] == "2026-12-07" and sp["after_first"] == first("2026-12-07", "2026-12-31", 550_000, "11 уроков из 13")
    assert sp["without"]["text"] == f"пакет из 10 уроков — {money(650_000)}, начнётся с первого урока"
    assert (sp["lessons_paid_before"], sp["advance_before"], sp["advance_after"], sp["debt_after"]) == (10, 650_000, 100_000, 0)
    assert sp["advance_text"] == f"оплата пакета {money(650_000)} — в счёт нового способа, остаток {money(100_000)}"
    put(w, COMMON_1, dry=False)
    assert real_book(w, D(2027, 2, 1))[D(2026, 12, 7)] == (D(2026, 12, 31), 550_000)


# ============================================================================================================ A8 № 5: nine counted before, the lesson of the day is the 10th


def test_a8_5_nine_counted_before_the_window_forecasts_the_end_of_the_package_and_the_book_gives_the_next_day_after_the_mark(world, fixed_today, monkeypatch):
    # joined Monday 16.11; held and marked: 16.11, 18, 20, 23, 25, 27, 30, 02.12, 04.12 = 9.  Saved on Monday 07.12 at 10:00: the lesson of 07.12 (15:00) is the 10th of the package, it is not marked yet: «когда закончится пакет» -
    # a forecast by the schedule: 08.12.  The month from 08.12: 9, 11, 14, 16, 18, 21, 23, 25, 28, 30 = 10 of 13: 650 000 x 10 / 13 = 500 000
    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 11, 16))
    mark(w, [D(2026, 11, 16), D(2026, 11, 18), D(2026, 11, 20), D(2026, 11, 23), D(2026, 11, 25), D(2026, 11, 27), D(2026, 11, 30), D(2026, 12, 2), D(2026, 12, 4)])
    imp = preview(w, COMMON_1)
    reason, sp = fact_of(imp, "Каримова Алия")
    assert reason == "package_running" and (sp["switch_on"], sp["switch_is_forecast"]) == ("2026-12-08", True)
    assert sp["after_first"] == first("2026-12-08", "2026-12-31", 500_000, "10 уроков из 13")
    put(w, COMMON_1, dry=False)
    assert D(2026, 12, 8) not in real_book(w, D(2027, 2, 1))                    # the lesson of 07.12 is not marked: the package is open
    mark(w, [D(2026, 12, 7)])
    assert real_book(w, D(2027, 2, 1))[D(2026, 12, 8)] == (D(2026, 12, 31), 500_000)


# ============================================================================================================ А5: what is NOT a lesson that waits for a mark


def test_a5_a_lesson_that_is_cancelled_or_before_the_stay_or_on_a_pause_or_of_a_student_on_a_calendar_does_not_wait(world, fixed_today, monkeypatch):
    # saved on Monday 07.12 at 10:00.  The lesson of Friday 04.12 15:00 is the only one before the saving.  Алия joined on 03.12: it waits for her mark (a flag).  Бек joined on Saturday 05.12: the lesson began before he came - it
    # is not his.  Дана joined on 03.12 and has a pause 04.12-04.12: the lesson is on her pause.  Then the same world with the lesson CANCELLED by the centre: nobody waits.
    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 12, 3))
    alia, bek, dana = w.students[0], w.students[1], w.students[2]
    stay(w, membership(w, bek), D(2026, 12, 5))
    assert owner(w).post(f"{API}/org/memberships/{membership(w, dana).id}/pauses", json={"first_day": "2026-12-04", "last_day": "2026-12-04"}).status_code == 201
    imp = preview(w, COMMON_1)
    flagged = {name for sec in imp["sections"] for row in sec["rows"] if row["depends_on_marks"] for name in row["student_names"]} | {sp["student_name"] for sp in imp["special"] if sp["depends_on_marks"]}
    assert flagged == {"Каримова Алия"} and imp["unmarked_before_students"] == 1
    mark(w, [D(2026, 12, 4)], students=[], status="cancelled")
    imp = preview(w, COMMON_1)
    assert imp["unmarked_before_students"] == 0 and all(not row["depends_on_marks"] for sec in imp["sections"] for row in sec["rows"])


def test_a5_a_student_on_a_calendar_is_not_asked_and_nobody_waits_when_the_centre_has_no_package(world, fixed_today, monkeypatch):
    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 11, 11), history=[{"from": "min", **PERSONAL}])
    settings_block(w, period_mode="calendar", billing_anchor="payment_date")
    imp = preview(w, COMMON_15)
    assert imp["unmarked_before_students"] == 0 and all(not row["depends_on_marks"] for sec in imp["sections"] for row in sec["rows"])


# ============================================================================================================ A8 № 8: the cancel of today's saving, the lines «Сейчас → После отмены»


def test_a8_8_the_cancel_lists_the_students_whose_charges_begun_by_today_differ_and_the_book_after_is_the_book_before_the_first_saving(world, fixed_today, monkeypatch):
    # today Wednesday 02.12 (12:00), the way is a personal month (price 700 000, MWF), the three students joined on 11.11.  «Общий месяц с 15-го» is saved.  Three students come after it: Новенький (the price of the group 700 000), Второй (his
    # own price 500 000), Третий (600 000): each goes by the 15th at once: 02.12-14.12 = 6 of 13 lessons (2, 4, 7, 9, 11, 14): 700 000 x 6 / 13 = 323 077 -> 323 000; 500 000 x 6 / 13 = 230 769 -> 231 000; 600 000 x 6 / 13 = 276 923 ->
    # 277 000.  The cancel: the personal periods 02.12-01.01 in full: 700 000, 500 000, 600 000.  The three old students are not in the list (nothing of theirs changes)
    from tests.test_regime_preview_pg import centre as personal_centre

    w = world
    personal_centre(w, fixed_today)
    m0 = membership(w)
    with clock_at("08:00"):      # the saving is BEFORE the coming (the helper writes a student down at 09:00, before the lesson of 10:00): the three came after its moment
        put(w, COMMON_15, dry=False)
    comers = []
    for name, price in (("Новенький", None), ("Второй", 500_000), ("Третий", 600_000)):
        st = fresh_student(w, name)
        add(w, st)
        if price:
            give_price(w.db, membership(w, st), price)
        comers.append(st)
    imp = preview(w, PERSONAL)
    assert imp["cancel_today"] is True and imp["sections"] == [] and imp["special"] == [] and imp["students_affected"] == 3 and imp["empty_reason"] is None
    assert imp["text"] == "Смена, сохранённая сегодня, отменяется. У 3 учеников изменятся начисления после смены"
    by_name = {row["student_names"][0]: row for row in imp["cancel_rows"]}
    assert sorted(by_name) == ["Ученик Второй", "Ученик Новенький", "Ученик Третий"] and all(row["students"] == 1 for row in imp["cancel_rows"])
    for name, (now_amount, now_part, after_amount) in {"Ученик Новенький": (323_000, "6 уроков из 13", 700_000), "Ученик Второй": (231_000, "6 уроков из 13", 500_000), "Ученик Третий": (277_000, "6 уроков из 13", 600_000)}.items():
        row = by_name[name]
        assert (row["now"]["kind"], row["now"]["from"], row["now"]["to"], row["now"]["amount"], row["now"]["part_text"]) == ("period", "2026-12-02", "2026-12-14", now_amount, now_part)
        assert (row["after_cancel"]["kind"], row["after_cancel"]["from"], row["after_cancel"]["to"], row["after_cancel"]["amount"]) == ("period", "2026-12-02", "2027-01-01", after_amount)
    assert m0 is not None
    put(w, PERSONAL, dry=False)
    cancel = [d for d in regime_rows(w) if d.get("kind") == "cancel"]
    assert len(cancel) == 1 and cancel[0]["cancel_today"] is True and cancel[0]["students_affected"] == 3 and len(cancel[0]["cancel_rows"]) == 3          # the lines of the cancel are in the record of the journal
    assert {r["student_names"][0]: r["now"]["amount"] for r in cancel[0]["cancel_rows"]} == {"Ученик Новенький": 323_000, "Ученик Второй": 231_000, "Ученик Третий": 277_000}
    assert "sections" in cancel[0] and cancel[0]["text"] == rp.CANCEL_JOURNAL_TEXT
    from tests.money1b_helpers import account

    for st, amount in zip(comers, (700_000, 500_000, 600_000)):
        seg = next(s for s in account(w, membership(w, st).id, D(2027, 2, 1)).segments if s.kind == "period")
        assert (seg.days[0], seg.days[-1], seg.amount) == (D(2026, 12, 2), D(2027, 1, 1), amount)


def test_a8_8_a_newcomer_who_came_in_the_evening_after_the_lesson_of_today_has_nothing_charged_and_is_not_in_the_list_of_the_cancel(world, fixed_today):
    # the same day as above (Wednesday 02.12, the lesson of 15:00), the saving of «Общий месяц с 15-го» at 08:00; the newcomer is written down at 19:00 - AFTER the lesson of today: his first lesson is Fri 04.12, so by today the book has
    # NOTHING of his (charged 0) and the cancel has nothing to take from him: the list of the cancel is empty (the three old students are not changed either).
    from tests.money1b_helpers import account
    from tests.test_regime_preview_pg import centre as personal_centre

    w = world
    personal_centre(w, fixed_today)
    with clock_at("08:00"):
        put(w, COMMON_15, dry=False)
    late = fresh_student(w, "Вечерний")
    add(w, late, at="19:00")
    assert account(w, membership(w, late).id, D(2026, 12, 2)).charged == 0
    imp = preview(w, PERSONAL)
    assert imp["cancel_today"] is True and imp["cancel_rows"] == [] and imp["students_affected"] == 0 and imp["empty_reason"] == "nobody_changes"
    assert imp["text"] == "Смена, сохранённая сегодня, отменяется — ни у кого ничего не изменится"


def test_a8_8_the_cancel_with_nobody_changed_says_so_in_one_sentence(world, fixed_today):
    from tests.test_regime_preview_pg import centre as personal_centre

    w = world
    personal_centre(w, fixed_today)
    put(w, COMMON_15, dry=False)
    imp = preview(w, PERSONAL)
    assert imp["cancel_today"] is True and imp["cancel_rows"] == [] and imp["students_affected"] == 0 and imp["empty_reason"] == "nobody_changes"
    assert imp["text"] == "Смена, сохранённая сегодня, отменяется — ни у кого ничего не изменится"


# ============================================================================================================ A8 № 9: the replacement of today's saving - who «joined today»


def test_a8_9_a_replacement_tells_joined_today_by_the_predicate_of_the_book_not_by_the_date_of_the_period(world, fixed_today, monkeypatch):
    # today Wednesday 02.12 (12:00), a package of 10; the students joined on 11.11 and nothing is marked (n = 0).  The first saving «общий месяц с 1-го»: their NEW period begins today BECAUSE of it.  Новенький joins AFTER the first saving.
    # The second saving «общий с 15-го» replaces the first: the three old students are an ordinary row of the day 02.12 (their period of today is the first saving's, not a newcomer's); Новенький is «joined_today».
    # The cell 15.11-14.12 has 13 lessons; from 02.12: 2, 4, 7, 9, 11, 14 = 6: 650 000 x 6 / 13 = 300 000
    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 2), hhmm="12:00", joined=D(2026, 11, 11))
    put(w, COMMON_1, dry=False)
    newcomer = fresh_student(w, "Новенький")
    add(w, newcomer)
    imp = preview(w, COMMON_15)
    assert imp["replaces_today"] == "общий месяц"
    (sec,) = imp["sections"]
    (row,) = sec["rows"]
    assert sec["switch_on"] == "2026-12-02" and row["student_names"] == ["Каримова Алия", "Орлова Дана", "Юсупов Бек"] and row["after_first"] == first("2026-12-02", "2026-12-14", 300_000, "6 уроков из 13")
    assert imp["special_by_reason"] == {"joined_today": 1}
    reason, sp = fact_of(imp, "Ученик Новенький")
    assert reason == "joined_today" and sp["after_first"]["from"] == "2026-12-02"


# ============================================================================================================ A7: a saving that does not change the meaning writes none of the fields of the way


@pytest.mark.parametrize("body", [
    {"billing_day": 7, "pay_due_lessons": 2},                                                  # the day of the shared month does not act in a personal month
    {"lessons_per_payment": 12, "pay_due_lessons": 2},                                         # the size of a package does not act in a calendar way
    {"period_mode": "calendar", "billing_anchor": "payment_date", "billing_day": 9, "lessons_per_payment": 5, "pay_due_lessons": 2},       # an old tab sends everything
])
def test_a7_a_saving_without_a_change_of_meaning_does_not_write_the_hidden_fields(world, fixed_today, body):
    from tests.test_regime_preview_pg import centre as personal_centre

    w = world
    personal_centre(w, fixed_today)
    w.db.expire_all()
    keys_before = dict((w.org.settings or {}).get("payments") or {})
    put(w, body, dry=False)
    w.db.expire_all()
    block = (w.org.settings or {}).get("payments") or {}
    for field in ("billing_day", "lessons_per_payment", "period_mode", "billing_anchor"):
        assert block.get(field) == keys_before.get(field), (field, block.get(field), keys_before.get(field))
    assert block.get("pay_due_lessons") == 2                                                    # the other field of the body is written
    assert "billing_history" not in block or block["billing_history"] == keys_before.get("billing_history")


def test_a7_a_saving_that_changes_the_meaning_writes_the_fields_and_the_entry(world, fixed_today):
    from tests.test_regime_preview_pg import centre as personal_centre

    w = world
    personal_centre(w, fixed_today)
    put(w, {"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 15}, dry=False)
    w.db.expire_all()
    block = (w.org.settings or {}).get("payments") or {}
    assert (block["billing_anchor"], block["billing_day"]) == ("fixed_day", 15) and block["billing_history"][-1]["from"] == "2026-12-02" and block["billing_history"][-1]["defer"] is True


# ============================================================================================================ the example files for the screens (a file only when the folder is asked for; always checked)


def test_example_files_for_the_screens(world, fixed_today, monkeypatch):
    folder = os.environ.get("REGIME_PREVIEW_EXAMPLES")
    w = world
    # the window of the change: Алия waits for a mark (a flag), a package paid and not begun (the words and the advance)
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 12, 3))
    prepaid = fresh_student(w, "Аликулов")
    add(w, prepaid)
    stay(w, membership(w, prepaid), D(2026, 12, 3))
    seed_payment(w, membership(w, prepaid), 650_000, D(2026, 12, 3))
    imp = preview(w, COMMON_1)
    assert imp["unmarked_before_students"] == 4 and imp["sections"][0]["rows"][0]["depends_on_marks"] is True and imp["sections"][0]["rows"][0]["without"]["kind"] == "package"
    assert imp["special"][0]["reason"] == "prepaid" and imp["special"][0]["advance_text"]
    if folder:
        Path(folder, "preview-example-fix3.json").write_text(json.dumps(imp, ensure_ascii=False, indent=2), encoding="utf-8")
    # the cancel: today's saving is returned, the three come after it (one of them is paid ahead in a package)
    put(w, COMMON_1, dry=False)
    for name, price in (("Новенький", None), ("Второй", 500_000)):
        st = fresh_student(w, name)
        add(w, st)
        if price:
            give_price(w.db, membership(w, st), price)         # his own price: a line of his own
    cancel = preview(w, PACK)
    assert len(cancel["cancel_rows"]) == 2
    assert cancel["cancel_today"] is True and cancel["students_affected"] >= 1
    # the cancel of a saving to a way that is a package: the line «после отмены» is a package that begins with the first lesson
    assert any(row["after_cancel"]["kind"] == "package" and row["after_cancel"]["state"] == "not_begun" for row in cancel["cancel_rows"])
    if folder:
        Path(folder, "preview-example-cancel-fix3.json").write_text(json.dumps(cancel, ensure_ascii=False, indent=2), encoding="utf-8")
    put(w, PACK, dry=False)
    (row,) = [r for r in regime_rows(w) if r.get("kind") == "cancel"]
    assert row["cancel_rows"]
    if folder:
        text = [r for r in w.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == w.org.id, OrgMoneyAudit.action == "billing_regime_changed").order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id)][-1]
        entry = {"id": str(text.id), "at": text.occurred_at.isoformat(), "action": text.action, "text": (text.details or {}).get("text"), "details": text.details}
        Path(folder, "journal-example-cancel-fix3.json").write_text(json.dumps(entry, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


# ============================================================================================================ the tails of the code review (03.12): one source of the start of a lesson, today only for the window


def test_t1_the_order_of_hand_out_the_book_and_the_loader_read_the_same_start(world, fixed_today, monkeypatch):
    from src.auth.payments_service import PaymentService

    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 12, 3))
    loader = PaymentService(w.db)._loader(str(w.org.id))
    for day in (D(2026, 12, 7), D(2026, 12, 8)):             # a lesson day (15:00 Tashkent = 10:00 UTC) and a day without a lesson
        assert PaymentService(w.db)._scheduled_starts(w.group, day) == loader.starts_of(w.group, day)
    assert loader.starts_of(w.group, D(2026, 12, 7)) == {"mon": datetime(2026, 12, 7, 10, 0)} and loader.starts_of(w.group, D(2026, 12, 8)) == {}


def test_t3_the_start_of_the_lessons_of_today_is_asked_only_by_the_window_not_by_an_ordinary_read(world, fixed_today, monkeypatch):
    from src.auth.payments_service import PaymentService

    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 12, 3))
    mark(w, [D(2026, 12, 4), D(2026, 12, 7)])                # a counted lesson on today (the day of a saving that is not saved yet)
    asked = []
    original = ls.LedgerLoader.starts_of

    def spy(self, group, day):
        asked.append(day)
        return original(self, group, day)

    monkeypatch.setattr(ls.LedgerLoader, "starts_of", spy)
    PaymentService(w.db)._loader(str(w.org.id)).run([membership(w).id])
    assert asked == []                                       # no saved entry of today: nobody needs the start of a lesson of today
    preview(w, COMMON_1)
    assert D(2026, 12, 7) in asked                           # the window is about the saving of today


# ============================================================================================================ tail 4: «уточнится после отметки» without false flags


def flagged_names(imp):
    return {name for sec in imp["sections"] for row in sec["rows"] if row["depends_on_marks"] for name in row["student_names"]} | {sp["student_name"] for sp in imp["special"] if sp["depends_on_marks"]}


PACK_WINDOW = [D(2026, 11, 16), D(2026, 11, 18), D(2026, 11, 20), D(2026, 11, 23), D(2026, 11, 25), D(2026, 11, 27), D(2026, 11, 30), D(2026, 12, 2), D(2026, 12, 4)]


def test_t4_a_history_package_month_package_asks_only_the_lessons_of_the_package_that_acts_now(world, fixed_today, monkeypatch):
    # the history: «пакет» from the start, «свой месяц» from 26.10, «пакет» again from 16.11; the students joined on 12.10.  Saved on Monday 07.12 at 10:00.  The lessons of the month (26.10 - 13.11) and of the first package are NOT
    # lessons of the package that acts now (it began on 16.11) and nobody marked them: no flag.  The package of 16.11 has nine lessons 16.11 ... 04.12, all marked: nothing waits.
    w = world
    history = [{"from": "min", **PACK}, {"from": "2026-10-26", **PERSONAL}, {"from": "2026-11-16", **PACK}]
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 10, 12), history=history)
    mark(w, PACK_WINDOW)
    imp = preview(w, COMMON_1)
    assert imp["unmarked_before_students"] == 0 and flagged_names(imp) == set()
    # the control: the lesson of 04.12 (a lesson of the package that acts now) loses its mark - it waits, for the three
    w.db.query(GroupAttendance).filter_by(lesson_date="2026-12-04").delete()
    w.db.commit()
    imp = preview(w, COMMON_1)
    assert imp["unmarked_before_students"] == 3 and len(flagged_names(imp)) == 3


def test_t4_a_pending_change_month_to_package_while_the_student_is_in_his_month_does_not_ask_the_lessons_of_the_month(world, fixed_today, monkeypatch):
    # the history: a personal month, and a DEFERRED «пакет» from 23.11 (it waits for the end of the month of the student: 11.11 - 10.12).  The student is in his month today (07.12): its lessons are not a package's.  Nobody waits.
    w = world
    history = [{"from": "min", **PERSONAL}, {"from": "2026-11-23", "defer": True, "at": "2026-11-23T05:00:00", **PACK}]
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 11, 11), history=history)
    imp = preview(w, COMMON_1)
    assert imp["unmarked_before_students"] == 0 and flagged_names(imp) == set()


@pytest.mark.parametrize("package_from, flagged", [("2026-12-01", False), ("2026-11-16", True)], ids=["neutral_makeup", "makeup_of_a_package_lesson"])
def test_t4_a_makeup_for_a_lesson_cancelled_in_a_calendar_way_waits_for_nobody(world, fixed_today, monkeypatch, package_from, flagged):
    # Monday 23.11 (15:00) is cancelled by the centre; its make-up is Tuesday 01.12 15:00 and has no mark.  The package begins on 01.12 (the origin was paid by the calendar: the make-up spends nothing - it is neutral, ``_counted_lesson_dates``)
    # or on 16.11 (the origin is a lesson of the package: the make-up counts and waits).  The regular lessons of the package are marked.
    w = world
    history = [{"from": "min", **PERSONAL}, {"from": package_from, **PACK}]
    centre(w, fixed_today, monkeypatch, today=D(2026, 11, 23), hhmm="16:30", joined=D(2026, 11, 11), history=history)
    r = owner(w).post(f"{API}/org/groups/{w.group.id}/attendance/reconcile/cancel", json={"lessonDate": "2026-11-23", "lessonId": "mon", "cancellationReason": "Урока не было", "cancellationKind": "centre"})
    assert r.status_code == 200, r.text
    r = owner(w).post(f"{API}/org/schedule/occurrences", json={"groupId": str(w.group.id), "lessonDate": "2026-12-01", "startTime": "15:00", "endTime": "16:00", "purpose": "makeup", "madeUpLessonId": "mon", "madeUpDate": "2026-11-23"})
    assert r.status_code == 201, r.text
    monkeypatch.setenv("ALGO_TEST_CLOCK", "10:00")
    fixed_today(D(2026, 12, 7))
    mark(w, [d for d in (D(2026, 11, 16), D(2026, 11, 18), D(2026, 11, 20), D(2026, 11, 25), D(2026, 11, 27), D(2026, 11, 30), D(2026, 12, 2), D(2026, 12, 4)) if d >= D.fromisoformat(package_from)])
    imp = preview(w, COMMON_1)
    assert (imp["unmarked_before_students"] == 3) is flagged and (len(flagged_names(imp)) == 3) is flagged


def test_t6_the_side_of_a_package_has_its_own_price_and_the_amount_is_what_is_charged(world, fixed_today, monkeypatch):
    # Monday 07.12 10:00: the students joined on 05.12, «общий месяц с 1-го» is saved (the lesson of 15:00 is the new way).  In the evening (20:00) the lesson of 07.12 is marked and the saving is cancelled: the cancel gives the lesson
    # to the package of 10 (650 000): «now» = the month from 07.12, «after the cancel» = a package that has begun (1 lesson of 10): charged 650 000 / 10 = 65 000 for the one lesson held, the price of the package 650 000.
    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 12, 5))
    put(w, COMMON_1, dry=False)
    monkeypatch.setenv("ALGO_TEST_CLOCK", "20:00")
    mark(w, [D(2026, 12, 7)])
    cancel = preview(w, PACK)
    assert cancel["cancel_today"] is True and len(cancel["cancel_rows"]) == 1
    (row,) = cancel["cancel_rows"]
    side = row["after_cancel"]
    assert (side["kind"], side["state"], side["package_size"], side["amount"], side["price"]) == ("package", "running", 10, 65_000, 650_000)
    assert row["now"]["kind"] == "period" and row["now"]["price"] is None
    folder = os.environ.get("REGIME_PREVIEW_EXAMPLES")
    if folder:
        Path(folder, "preview-example-cancel-package-fix3.json").write_text(json.dumps(cancel, ensure_ascii=False, indent=2), encoding="utf-8")
    # a student who came in the morning of the day (09:00: before the lesson of 10:00 - a newcomer of the evening has no charge begun in either book and is not in the list) and has no lesson held: the package has not begun - nothing is charged (amount None), the price of the package is told
    newcomer = fresh_student(w, "Новенький")
    add(w, newcomer, at="09:00")
    rows = {r["student_names"][0]: r for r in preview(w, PACK)["cancel_rows"]}
    side = rows["Ученик Новенький"]["after_cancel"]
    assert (side["kind"], side["state"], side["amount"], side["price"]) == ("package", "not_begun", None, 650_000)


def test_t8_a_prepaid_package_that_depends_on_a_mark_is_told_with_the_condition_not_as_a_fact(world, fixed_today, monkeypatch):
    # Monday 07.12 10:00; the student joined on 03.12 and paid the package of 650 000 on 03.12; the lesson of Friday 04.12 has NO mark (A8 № 7): if it is marked, the package has begun and the window's «остаток» is not the book's.  The server
    # says the sentence WITH the condition: «если урок 04.12 не отметят: …» (the money of the sentence is that of the case «not marked»: 650 000 - 550 000 = 100 000); the plain sentence of a student whose lessons are all marked is the one of № 4 (above)
    w = world
    centre(w, fixed_today, monkeypatch, today=D(2026, 12, 7), hhmm="10:00", joined=D(2026, 12, 3))
    for s in w.students[:1]:
        seed_payment(w, membership(w, s), 650_000, D(2026, 12, 3))
    imp = preview(w, COMMON_1)
    (sp,) = [x for x in imp["special"] if x["reason"] == "prepaid"]
    assert sp["depends_on_marks"] is True
    assert sp["advance_text"] == f"если урок 04.12 не отметят: оплата пакета {money(650_000)} — в счёт нового способа, остаток {money(100_000)}"


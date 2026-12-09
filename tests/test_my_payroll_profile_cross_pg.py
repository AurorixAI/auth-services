"""TEACHER-PAYROLL В (PostgreSQL): the CROSSINGS of the profile of the teacher (LESSONS 156, 157; the probes 1-12 of the spec): the profile against every function that changes its input, the expectation counted by
hand BEFORE the run and written in the test.

Worlds: the mock (``tests/payroll_profile_world.py``: Kamol's November, today Thu 26.11.2026 12:00, Math 7 / «Азизов» / «Физика 9») and the small world of ``payroll_b1_helpers.build`` (the group «Г»,
Mon / Wed / Fri 10:00-11:30, nine students who paid 450 000 for November, the teacher A 50 %: one student at a lesson = 450 000 x 50 % / 12 = 18 750), the basis «за все проведённые уроки»."""
from datetime import date

import pytest

from tests.lesson_rules_helpers import marks_of, reconcile, save
from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, client
from tests.payroll_b1_helpers import FRI, MON, WED, build, calc, choose, hold, save_sheet
from tests.payroll_profile_world import THU, build_world
from tests.pg_world import leave_group
from tests.test_my_payroll_profile_pg import check_invariants, profile

pytestmark = [needs_pg, pytest.mark.time_limit(600)]
ORG = f"{API}/org"
LESSON = {1: MON, 3: WED, 5: FRI}


def lesson_id_of(day: str) -> str:
    return LESSON[date.fromisoformat(day).isoweekday()]


def small_world(pg_session, clock, basis="held"):
    w, g, people, members = build(pg_session, clock)
    choose(w, basis)
    return w, g, people, members


def hold_days(w, g, people, days, roster_of=None):
    for day in days:
        hold(w, g, (roster_of or {}).get(day, people), f"2026-11-{day:02d}", lesson_id_of(f"2026-11-{day:02d}"))


def block(p, name):
    (found,) = [g for g in p["groups"] if g["name"] == name]
    return found


# ================================================================================================================== 1. two periods of one participation
@pytest.mark.parametrize("basis", ["held", "paid"])
def test_p1_the_lessons_of_both_stays_of_a_student_are_paid_the_lessons_between_are_not(pg_session, clock, basis):
    """Probe 1.  A student leaves on 10.11 (after the lesson of 09.11) and returns on 20.11 (the lesson of Fri 20.11 is at 10:00: he is in it): one participation, two periods.  Lessons of the month (Mon / Wed /
    Fri): 02, 04, 06, 09 (nine in the roster), 11, 13, 16, 18 (EIGHT: he is away), 20, 23, 25 (nine again).  Places: 7 x 9 + 4 x 8 = 63 + 32 = 95; 95 x 18 750 = 1 781 250.  The lessons of both stays are in the pay,
    those between have eight places - the coverage of payments (``lesson_coverage``) counts the stays, not the dictionary of the participations."""
    w, g, people, members = small_world(pg_session, clock, basis)          # «за оплаченные»: the student paid the whole month on 01.11, so his lessons of both stays are covered - the same sum
    x = people[0]
    clock.set("2026-11-10 12:00")
    leave_group(w.db, w.org.id, g.id, x.id, w.owner.id)
    clock.set("2026-11-20 09:00")
    w.svc.add_student_to_group(str(w.org.id), str(g.id), str(x.id), mode="add", actor_id=str(w.owner.id), money_right=True)
    clock.set("2026-11-26 12:00")
    away = (11, 13, 16, 18)
    hold_days(w, g, people, (2, 4, 6, 9, 20, 23, 25))
    hold_days(w, g, people[1:], away)
    p = profile(w)
    rosters = [l["roster"] for l in block(p, "Г")["lessons"]]
    assert rosters == [9, 9, 9, 9, 8, 8, 8, 8, 9, 9, 9], rosters
    assert [l["counted"] for l in block(p, "Г")["lessons"]] == rosters and p["total"] == 1_781_250 and p["lessons_in_pay"] == 11
    assert p["total"] == calc(w)["total_amount"]
    check_invariants(p)


# ================================================================================================================== 2. a transfer between groups in the middle of the month
def test_p2_a_student_moved_between_groups_in_the_middle_of_the_month_is_paid_in_both_and_the_sum_is_the_total(pg_session, clock):
    """Probe 2.  Group «Г» (Mon / Wed / Fri) and group «Д» (Thu 10:00-11:00, 450 000, student z).  Student y of «Г» is transferred to «Д» on 10.11 12:00.  «Г»: 02, 04, 06, 09 (9), 11, 13, 16, 18, 20, 23, 25 (8):
    4 x 9 + 7 x 8 = 92 places = 1 725 000.  «Д» (Thu 05, 12, 19, 26): z alone on 05, z and y later: 1 + 3 x 2 = 7 places = 131 250.  Total 1 856 250: the blocks add up to it."""
    from datetime import datetime

    from src.models.auth import StudentGroup
    from tests.money1b_helpers import transfer
    from tests.ops_helpers import new_group, new_slot, new_student
    from tests.payf_helpers import D, pay
    from tests.pg_world import give_group_price

    w, g, people, members = small_world(pg_session, clock)
    d = new_group(w.db, w.org, w.ids, "GD", "Д", w.A, [new_slot(THU, 4, "10:00", "11:00", "2026-01-01")])
    give_group_price(w.db, d, 450_000, valid_from=D(2026, 1, 1))
    z = new_student(w.db, w.org, w.ids, "dz", "Зоров", "Тимур", d, joined=datetime(2026, 10, 20, 6, 0))
    w.db.commit()
    pay(w, w.db.query(StudentGroup).filter_by(group_id=d.id, student_id=z.id).one(), 450_000, D(2026, 11, 1))
    y = people[0]
    clock.set("2026-11-10 12:00")
    hold_days(w, g, people, (2, 4, 6, 9))          # LEDGER-FREEZE Б3: the lessons of the stay that began wait for their mark - the owner holds them BEFORE the student goes (the helper of the transfer would cancel them: «Пропущенный урок уже отменён»)
    transfer(w, y, d)
    clock.set("2026-11-26 12:00")
    hold_days(w, g, people[1:], (11, 13, 16, 18, 20, 23, 25))
    for day, roster in ((5, [z]), (12, [z, y]), (19, [z, y]), (26, [z, y])):
        hold(w, d, roster, f"2026-11-{day:02d}", THU)
    p = profile(w)
    assert (block(p, "Г")["total"], block(p, "Д")["total"], p["total"]) == (1_725_000, 131_250, 1_856_250)
    assert [l["roster"] for l in block(p, "Д")["lessons"]] == [1, 2, 2, 2] and block(p, "Г")["lessons_count"] == 11
    assert p["total"] == calc(w)["total_amount"]
    check_invariants(p)


# ================================================================================================================== 3. a replacement
def test_p3_a_replacement_the_lesson_is_in_the_pay_of_the_substitute_and_the_sum_of_the_two_profiles_does_not_change(pg_session, clock):
    """Probe 3.  The mock with the two replacements (Li held Kamol's Math of 16.11, Kamol held Li's Physics of 10.11) against the SAME month without them.  By hand, with them: Kamol 1 175 000 (his Math 975 000 +
    «Азизов» 100 000 + the Physics of Li 100 000), Li 168 750 (9 x 18 750).  Without: Kamol 1 175 000 - 100 000 + 168 750 = 1 243 750, Li 100 000.  Both ways the two profiles add up to 1 343 750.  The lesson of
    a substitute stands in HIS group with the mark «замена»; at the replaced teacher it is in «Не вошли: Провёл X»."""
    w = build_world(pg_session, clock, "held")
    a, li = profile(w, "A"), profile(w, "B")
    assert (a["total"], li["total"]) == (1_175_000, 168_750)
    assert [(g["name"], g["substitution"]) for g in li["groups"]] == [("Математика 7", True)] and block(a, "Физика 9")["substitution"] is True
    assert ("2026-11-16", "replaced", "Провёл Ли С.") in [(i["date"], i["reason_code"], i["reason_text"]) for i in a["not_counted"]]
    assert ("2026-11-10", "replaced", "Провёл Эргашев К.") in [(i["date"], i["reason_code"], i["reason_text"]) for i in li["not_counted"]]
    assert a["total"] + li["total"] == 1_343_750
    check_invariants(li)


def test_p3_the_same_month_without_the_replacements(pg_session, clock):
    w = build_world(pg_session, clock, "held", replace=False)
    a, li = profile(w, "A"), profile(w, "B")
    assert (a["total"], li["total"]) == (1_243_750, 100_000) and a["total"] + li["total"] == 1_343_750
    assert [g["substitution"] for g in a["groups"]] == [False, False] and [g["substitution"] for g in li["groups"]] == [False]
    assert not [i for i in a["not_counted"] if i["reason_code"] == "replaced"]


# ================================================================================================================== 4. an additional lesson
def test_p4_an_additional_lesson_waits_for_the_decision_then_is_not_paid_or_is_paid(pg_session, clock):
    """Probe 4.  Two additional lessons of «Азизов» on 26.11 (09:00 and 10:30), held, the student present.  No decision: both are in «Не вошли» - «Оплата урока ждёт решения центра», the sum 1 175 000 does not
    move, the note says «2 урока ждут решения об оплате».  The owner decides «не платить» (``skip``) for the first: «Без оплаты — решение центра»; «оплатить» for the second: it is in the group «Азизов» with 25 000 (one-off),
    the sum is 1 175 000 + 25 000 = 1 200 000, four lessons of the group become five."""
    w = build_world(pg_session, clock, "held")
    ids = []
    for hour_from, hour_to in (("09:00", "10:00"), ("10:30", "11:30")):
        clock.set("2026-11-26 08:00")
        r = client(w, "A").post(f"{ORG}/schedule/occurrences", json={"groupId": str(w.azizov.id), "lessonDate": "2026-11-26", "startTime": hour_from, "endTime": hour_to, "purpose": "extra", "money": "wait"})
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
        clock.set(f"2026-11-26 {hour_to[:2]}:{int(hour_to[3:]) + 5:02d}")
        reconcile(w, w.azizov, "2026-11-26", ids[-1], who="A")
        save(w, w.azizov, [w.aziz], "2026-11-26", ids[-1], who="A", marks=marks_of([w.aziz], first_present=1))
    clock.set("2026-11-26 12:00")
    p = profile(w)
    waiting = [i for i in p["not_counted"] if i["reason_code"] == "pay_undecided"]
    assert len(waiting) == 2 and all(i["reason_text"] == "Оплата урока ждёт решения центра" for i in waiting) and p["total"] == 1_175_000
    assert p["note"] == "Сумма может измениться: 1 урок без отметки, 1 отменённый урок ждёт подтверждения центра, 1 пропуск ждёт решения, 2 урока ждут решения об оплате."
    assert client(w, "owner").post(f"{ORG}/one-off-lessons/{ids[0]}/money-decision", json={"decision": "skip"}).status_code == 200
    assert client(w, "owner").post(f"{ORG}/one-off-lessons/{ids[1]}/money-decision", json={"decision": "pay"}).status_code == 200
    p = profile(w)
    assert [(i["date"], i["start"], i["reason_code"], i["reason_text"]) for i in p["not_counted"] if i["date"] == "2026-11-26"] == [("2026-11-26", "09:00", "no_pay", "Без оплаты — решение центра")]
    azizov = block(p, "Азизов")
    assert (p["total"], azizov["total"], azizov["lessons_count"]) == (1_200_000, 125_000, 5)
    assert [(l["start"], l["one_off"], l["amount"]) for l in azizov["lessons"] if l["date"] == "2026-11-26"] == [("10:30", True, 25_000)]
    assert p["total"] == calc(w)["total_amount"]


# ================================================================================================================== 5. a held lesson without students in the calculation
def test_p5_a_held_lesson_with_nobody_in_the_calculation_is_in_not_counted_and_the_sum_does_not_move(pg_session, clock):
    """Probe 5.  The lesson of Fri 20.11 (nobody opened it) is marked by the owner on 26.11 (a teacher cannot backdate a lesson where nobody came: ``NOBODY_CAME_BACKDATED``): all nine are «уважительная», the owner confirms every excuse: counted places 0.  Held lessons 12,
    lessons in the pay 11, the sum stays 1 175 000; the lesson is in «Не вошли»: «Учеников в расчёте нет»; the note no longer speaks of a lesson without a mark (1 отмена, 1 пропуск)."""
    w = build_world(pg_session, clock, "held")
    reconcile(w, w.math, "2026-11-20", "lesson-fri", who="owner")
    names = [str(s.id) for s in w.people]
    save(w, w.math, w.people, "2026-11-20", "lesson-fri", who="owner", marks={sid: "excused" for sid in names}, excuseReasons={sid: "Болеет" for sid in names})
    listed = client(w, "owner").get(f"{ORG}/attendance/excuses", params={"status": "pending", "date_from": "2026-11-20", "date_to": "2026-11-20"}).json()["items"]
    assert len(listed) == 9
    assert client(w, "owner").post(f"{ORG}/attendance/excuses/review-bulk", json={"ids": [i["id"] for i in listed], "decision": "confirmed"}).status_code == 200
    p = profile(w)
    assert (p["total"], p["lessons_held"], p["lessons_in_pay"]) == (1_175_000, 12, 11)
    assert ("2026-11-20", "no_students", "Учеников в расчёте нет", None) in [(i["date"], i["reason_code"], i["reason_text"], i["next_text"]) for i in p["not_counted"]]
    assert p["note"] == "Сумма может измениться: 1 отменённый урок ждёт подтверждения центра, 1 пропуск ждёт решения."
    check_invariants(p)


# ================================================================================================================== 6. a price that changed and a discount
def test_p6_a_price_raised_in_the_month_does_not_touch_the_period_that_is_paid_and_a_student_with_a_discount_gives_a_range_of_the_unit(pg_session, clock):
    """Probe 6.  The price of the group goes from 450 000 to 480 000 from 11.11 and one student has an individual price 300 000 all the time.  The lesson is priced by the PERIOD that carries it (LOGIC-A F1: what
    the student is charged): the shared month 01-30.11 was paid at 450 000, so the lesson of 13.11 is still 450 000 x 50 % / 12 = 18 750 (the raise is for the next period); the discount student 300 000 x 50 % /
    12 = 12 500.  Lessons Wed 04.11 and Fri 13.11: 8 x 18 750 + 12 500 = 162 500 each, 325 000; the unit is a range ``min 12 500, max 18 750``; the lessons add up to the block and to the total, and to the sum of the owner."""
    from tests.pg_world import give_group_price, give_price
    from tests.payf_helpers import D

    w, g, people, members = small_world(pg_session, clock)
    give_price(w.db, members[0], 300_000)
    give_group_price(w.db, g, 480_000, valid_from=D(2026, 11, 11))
    hold_days(w, g, people, (4, 13))
    p = profile(w)
    b = block(p, "Г")
    assert [l["amount"] for l in b["lessons"]] == [162_500, 162_500] and p["total"] == 325_000
    assert {k: v for k, v in b["unit"].items() if k != "hint"} == {"label": "За ученика на уроке", "min": 12_500, "max": 18_750}
    assert b["unit"]["hint"].startswith("Цена ученика за месяц ÷")          # П7: the «?» of the unit (the price of the student)
    assert p["total"] == calc(w)["total_amount"]
    check_invariants(p)


# ================================================================================================================== 7. saving the sheet
def test_p7_the_profile_before_and_after_the_saving_has_the_same_sums_a_mark_of_a_closed_month_is_refused_and_a_reopening_makes_it_live(pg_session, clock):
    """Probe 7.  Lessons 02, 04, 06.11 (nine present): 3 x 9 x 18 750 = 506 250.  On 02.12 the month is finished and not saved (the previous month: a live sum); the owner saves the sheet - the month is CLOSED:
    the same sums lesson by lesson, the state ``saved``.  A mark of a lesson of the closed month: 409 ``PERIOD_CLOSED``.  «Переоткрыть» - live again (``ended_unsaved``); a lesson held now moves the sum by
    168 750 (9 x 18 750)."""
    from tests.money1_helpers import reopen_now

    w, g, people, members = small_world(pg_session, clock)
    hold_days(w, g, people, (2, 4, 6))
    clock.set("2026-12-02 10:00")
    before = profile(w)
    assert (before["state"], before["total"], before["lessons_in_pay"]) == ("ended_unsaved", 506_250, 3)
    saved = save_sheet(w)
    assert saved.status_code == 201, saved.text
    after = profile(w)
    assert (after["state"], after["preliminary"], after["total"], after["lessons_in_pay"]) == ("saved", False, 506_250, 3)
    assert [(l["date"], l["amount"], l["counted"]) for l in after["groups"][0]["lessons"]] == [(l["date"], l["amount"], l["counted"]) for l in before["groups"][0]["lessons"]]
    assert (after["paid"], after["balance"]) == (0, 506_250)                                                        # the sheet exists: the numbers of the payouts exist
    clock.set("2026-12-03 09:00")                                                                                   # a student leaves AFTER the closing: the frozen money stays, the live facts of the lessons survive (no fall)
    leave_group(w.db, w.org.id, g.id, people[0].id, w.owner.id)
    gone = profile(w)
    assert (gone["state"], gone["total"], gone["lessons_in_pay"]) == ("saved", 506_250, 3)
    assert [(l["date"], l["amount"], l["counted"], l["roster"], l["present"]) for l in gone["groups"][0]["lessons"]] == [(l["date"], l["amount"], l["counted"], l["roster"], l["present"]) for l in after["groups"][0]["lessons"]]
    check_invariants(gone)
    clock.set("2026-12-02 10:30")
    refused = save(w, g, people, "2026-11-04", WED, who="owner", marks=marks_of(people), expect=409)
    assert refused.json()["detail"]["code"] == "PERIOD_CLOSED"
    clock.set("2026-12-04 11:00")                                                                                   # the reopening is LATER than the saving
    reopen_now(w.db, w.org.id, w.A.id, "2026-11", w.owner.id, "Исправление")
    live = profile(w)
    assert (live["state"], live["total"]) == ("ended_unsaved", 506_250)
    hold(w, g, people, "2026-11-09", MON)
    assert profile(w)["total"] == 675_000


# ================================================================================================================== 10. in his own favour
def test_p10_the_teacher_marks_a_lesson_inside_the_window_and_it_moves_from_not_counted_to_the_group_outside_the_window_he_cannot(pg_session, clock):
    """Probe 10.  The lesson of Fri 20.11 nobody opened.  On 30.11 it is 10 days old - outside the window of the centre (7 days): ``can_mark`` false, the words «отметку ставит администратор», and the server refuses the
    mark (403 ``LESSON_TOO_OLD``).  On 26.11 (6 days) ``can_mark`` is true; the teacher marks nine present: the lesson goes to the group «Математика 7» with 9 x 18 750 = 168 750; the sum 1 175 000 + 168 750 = 1 343 750;
    the owner sees the same number in «Рассчитать»; the note no longer speaks of a lesson without a mark."""
    w = build_world(pg_session, clock, "held")
    clock.set("2026-11-30 12:00")
    item = {i["date"]: i for i in profile(w)["not_counted"]}["2026-11-20"]
    assert (item["reason_code"], item["can_mark"], item["next_text"]) == ("unmarked", False, "отметку ставит администратор")
    refused = reconcile(w, w.math, "2026-11-20", "lesson-fri", who="A", expect=403)
    assert refused.json()["detail"]["code"] == "LESSON_TOO_OLD"
    clock.set("2026-11-26 12:00")
    item = {i["date"]: i for i in profile(w)["not_counted"]}["2026-11-20"]
    assert (item["reason_code"], item["can_mark"], item["next_text"]) == ("unmarked", True, None)
    reconcile(w, w.math, "2026-11-20", "lesson-fri", who="A")
    save(w, w.math, w.people, "2026-11-20", "lesson-fri", who="A", marks=marks_of(w.people, first_present=9))
    p = profile(w)
    assert p["total"] == 1_343_750 and p["lessons_in_pay"] == 12 and "2026-11-20" in [l["date"] for l in block(p, "Математика 7")["lessons"]]
    assert "2026-11-20" not in [i["date"] for i in p["not_counted"]] and p["note"] == "Сумма может измениться: 1 отменённый урок ждёт подтверждения центра, 1 пропуск ждёт решения."
    assert p["total"] == calc(w)["total_amount"]


# ================================================================================================================== 11. a group changed its kind of lessons
def test_p11_a_group_that_changed_its_kind_in_the_month_has_two_blocks_each_with_its_own_unit(pg_session, clock):
    """Probe 11.  The group «Г» is a group (50 %) until 10.11 and a mini-group (60 %) from 11.11.  Lessons 04, 06, 09 (group): 3 x 9 x 18 750 = 506 250, the unit 18 750; 11, 13, 16 (mini-group): the unit
    450 000 x 60 % / 12 = 22 500, 3 x 9 x 22 500 = 607 500.  Total 1 113 750.  The group gets TWO blocks, the kind is added to the name only in this case."""
    from decimal import Decimal

    from src.models.auth import PayrollRate

    w, g, people, members = small_world(pg_session, clock)
    w.db.add(PayrollRate(org_id=w.org.id, teacher_id=w.A.id, lesson_type="mini_group", percent=Decimal("60"), valid_from=date(2020, 1, 1), created_by=w.owner.id))
    w.db.commit()
    clock.set("2026-11-11 12:00")                                                                                   # the kind can be changed from a day up to today
    r = client(w, "owner").put(f"{ORG}/groups/{g.id}/lesson-type", json={"lesson_type": "mini_group", "valid_from": "2026-11-11"})
    assert r.status_code == 200, r.text
    clock.set("2026-11-26 12:00")
    hold_days(w, g, people, (4, 6, 9, 11, 13, 16))
    p = profile(w)
    assert [(b["name"], b["kind"], b["total"], b["lessons_count"], b["unit"]["min"], b["unit"]["max"]) for b in p["groups"]] == [
        ("Г · мини-группа", "mini_group", 607_500, 3, 22_500, 22_500), ("Г · группа", "group", 506_250, 3, 18_750, 18_750)]
    assert p["total"] == 1_113_750 and p["lessons_in_pay"] == 6
    check_invariants(p)


# ================================================================================================================== 12. a lesson of a closed month cannot be started, a lesson that goes now is nowhere
def test_p12_a_lesson_of_a_closed_month_cannot_be_started(pg_session, clock):
    """Probe 12 (a).  November is closed (the sheet is saved on 02.12).  The business clock stands on Mon 30.11 10:30 (the lesson of «Г» is 10:00-11:30, today): the start is refused, 409 ``PERIOD_CLOSED``, no
    journal row is written (otherwise the teacher would start a lesson whose marks nobody can save)."""
    from src.models.auth import GroupAttendance

    w, g, people, members = small_world(pg_session, clock)
    hold_days(w, g, people, (2, 4))
    clock.set("2026-12-02 10:00")
    assert save_sheet(w).status_code == 201
    clock.set("2026-11-30 10:30")
    before = w.db.query(GroupAttendance).filter(GroupAttendance.lesson_date == "2026-11-30").count()
    r = client(w, "A").post(f"{ORG}/groups/{g.id}/attendance/start", json={"lessonDate": "2026-11-30", "lessonId": MON})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PERIOD_CLOSED", r.text
    assert w.db.query(GroupAttendance).filter(GroupAttendance.lesson_date == "2026-11-30").count() == before


def test_p12_a_lesson_that_goes_now_is_in_neither_place_and_after_its_end_it_is_started_and_not_closed(pg_session, clock):
    """Probe 12 (b).  The lesson of «Азизов» of Thu 26.11 is 16:00-17:00.  At 16:30 the teacher has started it: it is in no group and not in «Не вошли» (it is going), the counters stay 11 / 4.  At 17:10 it is
    over and not closed: «Не вошли» has it - «Урок начат и не закрыт», «закройте урок в журнале» (inside the window: ``can_mark`` true).  Before it is started at 17:10 it would be «Без отметки»."""
    w = build_world(pg_session, clock, "held")
    clock.set("2026-11-26 16:30")
    r = client(w, "A").post(f"{ORG}/groups/{w.azizov.id}/attendance/start", json={"lessonDate": "2026-11-26", "lessonId": THU})
    assert r.status_code == 200, r.text
    p = profile(w)
    placed = [l["date"] for g in p["groups"] for l in g["lessons"]] + [i["date"] for i in p["not_counted"]]
    assert "2026-11-26" not in placed and (p["lessons_in_pay"], p["not_counted_count"]) == (11, 4)                  # the four of the mock (16, 20, 23, 25.11); the lesson that goes now is none of them
    clock.set("2026-11-26 17:10")
    p = profile(w)
    mine = [i for i in p["not_counted"] if i["date"] == "2026-11-26"]
    assert [(i["reason_code"], i["reason_text"], i["next_text"], i["can_mark"], i["start"], i["end"]) for i in mine] == [("in_progress", "Урок начат и не закрыт", "закройте урок в журнале", True, "16:00", "17:00")]
    assert [(i["group_name"], i["kind"], i["kind_label"]) for i in mine] == [("Азизов", "individual", "Индивидуально")]               # C-1: the kind of the group is the same word as in the block of the groups
    assert {(i["kind"], i["kind_label"]) for i in p["not_counted"] if i["group_name"] == "Математика 7"} == {("group", "Группа")}
    assert p["lessons_in_pay"] == 11 and p["not_counted_count"] == 5

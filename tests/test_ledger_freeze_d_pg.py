"""LEDGER-FREEZE, часть Д (сервер для экранов), 09.12: the scenarios by the way of a person (the routes of the product); the expectation is counted by hand.

World = that of the part В (``test_ledger_freeze_v_pg`` / ``test_ledger_freeze_g2_pg``): November 2026, «5А» Tue + Thu 15:00, 800 000, the common month, 8 lessons, the lesson of the month = 800 000 / 8 = 100 000; Alia pays 500 000
on 11.11; the Wednesday written down 14.11 «with 18.11» (18 and 25.11) is the series, «платно» = 2 x 100 000 for her."""
import pytest

from src.auth.series_decisions import HEADLINE
from tests.no_sum import without_ids
from tests.test_ledger_freeze_a_pg import D, led  # noqa: F401
from tests.test_ledger_freeze_g2_pg import alia_only, decided_paid  # noqa: F401
from tests.test_ledger_freeze_v_pg import add_series, hold, series_piece  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)
from tests.money1b_helpers import clock_at
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def day_off(w, fixed_today, day, written: D, hhmm="12:00", expect=201):
    fixed_today(written)
    with clock_at(hhmm):
        r = owner(w).post(f"{API}/org/days-off", json={"dateFrom": day, "dateTo": day, "reason": "Хайит"})
    assert r.status_code == expect, r.text
    return r.json()


def account(w, alia, g, day=D(2026, 11, 20)):
    a = led(w, alia, g, day)
    return series_piece(a), a.debt, a.charged


# ---------------------------------------------------------------------------------------------------------------- Д11: a day off does not take the charge of a lesson it did not cancel
def test_d11_1_a_held_lesson_stays_charged_when_a_day_off_is_written_for_it_afterwards(world, fixed_today):
    # hand: «платно» 14.11, 2 lessons (18, 25.11) x 100 000 = 200 000; 18.11 is held and marked (Alia); the day off of 18.11 is written 19.11 (a past day: it touches nothing) -> still 2 lessons, 200 000, the account before = after
    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    wed = next(s for s in world.db.query(__import__("src.models.auth", fromlist=["LessonSeriesDecision"]).LessonSeriesDecision).filter_by(group_id=g.id)).lesson_id
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia])
    before = account(world, alia, g, D(2026, 11, 19))
    assert before[0] == [(200_000, ["18.11", "25.11"], 200_000)]
    day_off(world, fixed_today, "2026-11-18", D(2026, 11, 19))
    assert account(world, alia, g, D(2026, 11, 19)) == before


def test_d11_2_a_day_off_written_before_a_lesson_took_it_the_input_without_the_rows_of_cancellation_too(world, fixed_today):
    # hand: the day off of 25.11 is written 20.11: the lesson of 25.11 (15:00) is cancelled by it -> 1 lesson, 100 000.  The INPUT of the book alone (the rows of the cancellation deleted by the test: the window between the record of the slot
    # and the record of the cancellations): the lesson of 25.11 is out of ``series_lessons`` by the day off itself.
    from src.auth import payment_status as ps
    from src.auth.payments_service import PaymentService
    from src.models.auth import GroupAttendance

    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    day_off(world, fixed_today, "2026-11-25", D(2026, 11, 20))
    assert account(world, alia, g, D(2026, 11, 21))[0] == [(100_000, ["18.11"], 100_000)]
    world.db.query(GroupAttendance).filter(GroupAttendance.group_id == g.id, GroupAttendance.lesson_date == "2026-11-25").delete()      # the window: the cancellation is not yet written
    world.db.commit()
    loader = PaymentService(world.db)._loader(str(world.org.id), recalc=False, terms=False)
    days = [x.day for x in loader.series_lessons(g, D(2026, 11, 1), D(2026, 11, 30))]
    assert days == [D(2026, 11, 18)]


def test_d11_3_a_day_off_written_after_the_lesson_began_does_not_take_it(world, fixed_today):
    # hand: the lesson of 18.11 began at 15:00 and was held; the day off of 18.11 is written the same day at 17:00 (after the lesson): 2 lessons, 200 000
    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    wed = world.db.query(__import__("src.models.auth", fromlist=["LessonSeriesDecision"]).LessonSeriesDecision).filter_by(group_id=g.id).one().lesson_id
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia], hhmm="16:30")
    day_off(world, fixed_today, "2026-11-18", D(2026, 11, 18), hhmm="17:00")
    assert account(world, alia, g, D(2026, 11, 19))[0] == [(200_000, ["18.11", "25.11"], 200_000)]


def test_d11_4_a_makeup_on_the_day_of_a_day_off_is_charged(world, fixed_today):
    # hand: the centre cancels Wed 18.11 and appoints a make-up Fri 20.11 15:00 (17.11 12:00); the day off of 20.11 is written 17.11 13:00: a one-off lesson is not cancelled by it (it only warns) -> 20.11 + 25.11 = 2 x 100 000
    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    wed = world.db.query(__import__("src.models.auth", fromlist=["LessonSeriesDecision"]).LessonSeriesDecision).filter_by(group_id=g.id).one().lesson_id
    fixed_today(D(2026, 11, 17))
    r = owner(world).post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": "2026-11-18", "lessonId": wed, "status": "cancelled", "records": {}, "cancellationReason": "Преподаватель заболел"})
    assert r.status_code == 200, r.text
    r = owner(world).post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2026-11-20", "startTime": "15:00", "endTime": "16:00", "purpose": "makeup", "madeUpLessonId": wed, "madeUpDate": "2026-11-18"})
    assert r.status_code in (200, 201), r.text
    day_off(world, fixed_today, "2026-11-20", D(2026, 11, 17), hhmm="13:00")
    assert [(a, d) for a, d, _ in account(world, alia, g, D(2026, 11, 18))[0]] == [(200_000, ["20.11", "25.11"])]


def test_d11_5_a_lesson_the_day_off_could_not_cancel_because_of_exams_and_that_was_held_is_charged(world, fixed_today, monkeypatch):
    # hand: exam-service refuses the cancellation of 25.11 (exams are set for it); the day off is written 20.11 and cancels nothing; the lesson is held 25.11 -> it has a row of the journal: 2 x 100 000
    from src.auth.service import AuthService

    g, alia = alia_only(world, fixed_today)
    wed = decided_paid(world, fixed_today, g, "add")
    monkeypatch.setattr(AuthService, "_sync_exam_lesson_cancellation", lambda self, **kw: (_ for _ in ()).throw(ValueError("На урок назначены экзамены")))
    day_off(world, fixed_today, "2026-11-25", D(2026, 11, 20))
    hold(world, fixed_today, g, wed, D(2026, 11, 25), owner(world), [alia])
    assert account(world, alia, g, D(2026, 11, 26))[0] == [(200_000, ["18.11", "25.11"], 200_000)]


def test_d11_6_a_day_off_that_is_taken_off_gives_the_lesson_back(world, fixed_today):
    # hand: the day off of 25.11 (written 20.11) takes the lesson: 100 000; it is voided 21.11: 200 000 again
    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    made = day_off(world, fixed_today, "2026-11-25", D(2026, 11, 20))
    assert account(world, alia, g, D(2026, 11, 21))[0] == [(100_000, ["18.11"], 100_000)]
    fixed_today(D(2026, 11, 21))
    r = owner(world).post(f"{API}/org/days-off/{made['id'] if 'id' in made else made['dayOff']['id']}/void", json={})
    assert r.status_code == 200, r.text
    assert account(world, alia, g, D(2026, 11, 22))[0] == [(200_000, ["18.11", "25.11"], 200_000)]


def test_d11_7_a_day_off_written_before_the_slot_the_probe_the_answer_and_the_account_are_one_number(world, fixed_today):
    # hand: the day off of 25.11 is written 13.11, the Wednesday is added 14.11 «платно»: the probe says 18.11 only, the answer of the adding the same, the account after the writing 1 x 100 000
    g, alia = alia_only(world, fixed_today)
    day_off(world, fixed_today, "2026-11-25", D(2026, 11, 13))
    probe = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include", dry=True)
    made = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")
    assert probe["newLessons"]["dates"] == made["newLessons"]["dates"] == ["2026-11-18"]
    assert account(world, alia, g, D(2026, 11, 15))[0] == [(100_000, ["18.11"], 100_000)]


# ---------------------------------------------------------------------------------------------------------------- Д6: «Моя зарплата» - «Ждут решения владельца»
def held_basis(w):
    c = owner(w)
    d = c.get(f"{API}/org/payroll/basis").json()
    r = c.put(f"{API}/org/payroll/basis", json={"basis": "held", "expected": {"basis": d["basis"], "pending_from": d["pending"]["from_month"] if d["pending"] else None, "change_immediate": d["change_immediate"]}})
    assert r.status_code == 200, r.text


def teacher_profile(w, month="2026-11"):
    from tests.test_ledger_freeze_a_pg import make_client  # noqa: F401
    from tests.pg_world import make_client as mk

    r = mk(w, user=w.teacher).get(f"{API}/org/me/payroll/profile", params={"month": month})
    assert r.status_code == 200, r.text
    return r.json()


def ten_students_two_outside(w, fixed_today, price=600_000, newcomers=8):
    """«5А» 600 000; two students came on 28.10 (the old stays), eight on 15.11 - AFTER the record of the Wednesday (14.11): for the eight the lesson of 18.11 is in the composition of the period, for the two it is outside it."""
    from tests.pg_world import make_client as mk
    from tests.test_ledger_freeze_a_pg import stand, student

    g = stand(w, fixed_today, price=price)
    old = [student(w, fixed_today, g, f"Старый{i}", D(2026, 10, 28)) for i in range(2)]
    wed = add_series(w, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=mk(w, user=w.teacher))["id"]
    new = [student(w, fixed_today, g, f"Новый{i}", D(2026, 11, 15)) for i in range(newcomers)]
    return g, old, new, wed


def test_d6_1_the_money_of_a_lesson_of_a_waiting_series_is_by_pairs_eight_of_ten_are_paid(world, fixed_today):
    # hand: the divisor 12, «за все проведённые», the price 600 000, no individual price, the rate 30 %: a student at a lesson = 600 000 x 30 % / 12 = 15 000.  18.11: 10 marked, for 2 the lesson is outside the period and the series waits
    # -> the line of the lesson 8 x 15 000 = 120 000; the sheet of the owner: the same 120 000 and 2 waiting marks.
    from types import SimpleNamespace

    from tests.test_payroll_pg import calc, pct

    held_basis(world)
    g, old, new, wed = ten_students_two_outside(world, fixed_today)
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), old + new)
    fixed_today(D(2026, 11, 27))
    sheet = calc(world, SimpleNamespace(label="2026-11"), percents=[pct(world, "30")], teacher_ids=[str(world.teacher.id)])["sheets"][0]
    on_wed = [m for line in sheet["lines"] for m in line["marks"] if m["date"] == "2026-11-18"]
    assert sum(1 for m in on_wed if m["state"] == "counted") == 8 and sum(1 for m in on_wed if m["state"] == "undecided") == 2
    assert sheet["total_amount"] == 120_000 and sheet["undecided_total"] == 2
    profile = teacher_profile(world)
    assert profile["total"] == 120_000


def test_d6_2_waiting_owner_is_built_from_the_marks_and_the_lesson_is_not_repeated_in_not_counted(world, fixed_today):
    # hand: the same world: ONE lesson (the unit is the lesson), 2 pairs: «Ждут решения владельца · 1», the row «ср 18.11 · 5А · 2 ученика»; the lesson is in the sum (8 pairs paid), so it is not in «Не вошли» either; the decision of the owner empties the block
    from tests.pg_world import make_client as mk
    from tests.test_ledger_freeze_v_pg import decide

    held_basis(world)
    g, old, new, wed = ten_students_two_outside(world, fixed_today)
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), old + new)
    fixed_today(D(2026, 11, 27))
    from types import SimpleNamespace
    from tests.test_payroll_pg import calc, pct
    calc(world, SimpleNamespace(label="2026-11"), percents=[pct(world, "30")], teacher_ids=[str(world.teacher.id)])
    p = teacher_profile(world)
    nb = " "
    assert p["waitingOwner"] == {"lessons": 1, "pairs": 2, "items": [{"date": "2026-11-18", "group": g.name, "students": 2, "text": f"ср 18.11 · {g.name} · 2{nb}ученика"}], "text": "Ждут решения владельца · 1"}
    assert all(i["reason_code"] != "pay_undecided" for i in (p["not_counted"] or []))
    decide(world, g, wed, students="free", payroll="include")
    assert teacher_profile(world)["waitingOwner"] is None


def test_d6_3_a_lesson_whose_pairs_all_follow_a_series_decided_not_to_include_says_no_pay_by_decision(world, fixed_today):
    # hand: only the two old students are at 18.11; the series is decided «не включать»: the lesson has no paid pair: the reason is «Без оплаты — решение центра» (it was «Учеников в расчёте нет»)
    from tests.test_ledger_freeze_v_pg import decide

    held_basis(world)
    g, old, new, wed = ten_students_two_outside(world, fixed_today, newcomers=0)
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), old)
    decide(world, g, wed, students="free", payroll="none")
    fixed_today(D(2026, 11, 27))
    from types import SimpleNamespace
    from tests.test_payroll_pg import calc, pct
    calc(world, SimpleNamespace(label="2026-11"), percents=[pct(world, "30")], teacher_ids=[str(world.teacher.id)])
    items = [i for i in teacher_profile(world)["not_counted"] or [] if i["date"] == "2026-11-18"]
    assert [(i["reason_code"], i["reason_text"]) for i in items] == [("no_pay", "Без оплаты — решение центра")], items


# ---------------------------------------------------------------------------------------------------------------- Д1: the badge of «Замены» counts the series that wait
SUMMARY = f"{API}/org/substitutions/summary"


def add_at(w, fixed_today, g, i):
    """The weekly slot number ``i`` of the teacher (a free hour of Wednesday, then of Friday: one teacher teaches all the groups of the test) is written down on 14.11 by the teacher: the decision waits."""
    from tests.pg_world import make_client as mk

    fixed_today(D(2026, 11, 14))
    weekday, valid_from, hour = (3, "2026-11-18", 6 + i) if i < 12 else (5, "2026-11-20", 6 + i - 12)
    r = mk(w, user=w.teacher).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": f"{hour:02d}:00", "endTime": f"{hour:02d}:45", "validFrom": valid_from, "format": "offline"})
    assert r.status_code == 201, r.text
    return r.json()


def test_d1_1_a_waiting_series_with_a_pair_is_in_the_badge_of_the_owner_and_not_in_the_waiting_total_of_an_administrator_without_the_right(world, fixed_today):
    # hand: the teacher adds the Wednesday 14.11 (wait / wait); Alia and Полный were written down before it: 2 pairs -> one series waits.  The owner: oneOffDecisionsTotal 1 and waitingTotal 1; an administrator without the right: oneOffDecisionsTotal 1
    # (information), waitingTotal 0 (what he has to do).  A series with no pair (nobody was in the group at the record): 0.
    from tests.pg_world import make_client as mk
    from tests.test_ledger_freeze_v_pg import alia_world

    g, alia, full = alia_world(world, fixed_today)
    add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=mk(world, user=world.teacher))
    boss, admin = owner(world).get(SUMMARY).json(), mk(world, user=world.admin).get(SUMMARY).json()
    assert (boss["oneOffDecisionsTotal"], boss["waitingTotal"]) == (1, 1)
    assert (admin["oneOffDecisionsTotal"], admin["waitingTotal"]) == (1, 0)


def test_d1_2_a_series_with_no_pair_is_not_counted_and_a_group_in_the_archive_is(world, fixed_today):
    from tests.pg_world import make_client as mk
    from tests.test_ledger_freeze_a_pg import stand, student
    from tests.test_pay_tails_archive_pg import archive
    from tests.test_ledger_freeze_v_pg import alia_world

    empty = stand(world, fixed_today, name="Пустая")
    add_at(world, fixed_today, empty, 0)
    assert owner(world).get(SUMMARY).json()["oneOffDecisionsTotal"] == 0
    late = stand(world, fixed_today, name="Поздняя")
    add_at(world, fixed_today, late, 1)
    student(world, fixed_today, late, "Поздний", D(2026, 11, 15))          # written down AFTER the record: the lesson is in the composition, no pair
    assert owner(world).get(SUMMARY).json()["oneOffDecisionsTotal"] == 0
    old = stand(world, fixed_today, name="Старая")
    old_student = student(world, fixed_today, old, "Старый", D(2026, 10, 28))
    wed_old = add_at(world, fixed_today, old, 2)["id"]
    assert owner(world).get(SUMMARY).json()["oneOffDecisionsTotal"] == 1
    from tests.test_ledger_freeze_a_pg import leave

    from tests.test_ledger_freeze_a_pg import paid

    paid(world, fixed_today, old_student, old, 800_000, D(2026, 11, 3))
    hold(world, fixed_today, old, wed_old, D(2026, 11, 18), owner(world), [old_student], hhmm="17:00")          # the lesson was held (as in the archive scenario of the part Г2)
    leave(world, fixed_today, old, old_student, D(2026, 11, 20), refund=200_000)          # 6 of 8 lessons began (3, 5, 10, 12, 17, 19.11): 600 000 charged, 200 000 go back; the lesson of 18.11 is inside the stay; the stay went on at the record (14.11) and ended later: the pair is still the series'
    archive(world, old)
    assert owner(world).get(SUMMARY).json()["oneOffDecisionsTotal"] == 1          # a group in the archive is counted: its held lessons stop the sheet all the same


def test_d1_3_the_budget_of_the_badge_does_not_grow_with_the_groups_that_have_a_record_and_no_pair(world, fixed_today):
    # hand: 1 group and 20 groups, each with a record of a series and active students written down AFTER it (no pair): the same number of queries; no book of a group is read for them
    from tests.pg_world import capture_queries, make_client as mk
    from tests.test_ledger_freeze_a_pg import stand, student

    made = []

    def many(count):
        for i in range(count):
            g = stand(world, fixed_today, name=f"Г{len(made)}")
            add_at(world, fixed_today, g, len(made))
            student(world, fixed_today, g, f"Уч{len(made)}", D(2026, 11, 15))
            made.append(g)
        fixed_today(D(2026, 11, 20))
        return capture_queries(world, lambda: owner(world).get(SUMMARY))[0]

    one = many(1)
    twenty = many(19)
    assert len(twenty) == len(one), (len(one), len(twenty))
    assert not [q for q in twenty if "FROM student_groups" in q and "lesson_series" not in q and "student_group_periods" not in q and "payments" in q]


# ---------------------------------------------------------------------------------------------------------------- Д2: the refusal of Б3 is seen in the window
def test_d2_1_the_probes_of_a_leaving_and_of_a_transfer_say_a_lesson_that_waits_for_its_mark_in_a_200(world, fixed_today):
    # hand: the package student of ``package_world`` (3 lessons marked) has the lesson Thu 12.11 15:00 that began and is not marked; 12.11 17:00 the probe of the leaving is 200 with ``lessonNotMarked`` {lesson: the lesson of 12.11, more: 0,
    # students: [one], message: the words of the refusal}; the probe of the transfer is 200 with the same field; the WRITE stays 409.  After the mark the field is null.
    from tests.money1b_helpers import clock_at
    from tests.pg_world import give_group_price, make_group
    from tests.test_ledger_freeze_b_pg import mark_present, package_world

    g, s = package_world(world, fixed_today)
    g2 = make_group(world.db, world.org, world.teacher, "Б")
    give_group_price(world.db, g2, 800_000)
    fixed_today(D(2026, 11, 12))
    with clock_at("17:00"):
        leave = owner(world).get(f"{API}/org/groups/{g.id}/students/{s.id}/leave-preview")
        moved = owner(world).post(f"{API}/org/groups/{g2.id}/students/{s.id}", params={"mode": "transfer", "dry_run": "true"}, json={"from_group_id": str(g.id)})
        written = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": []})
    assert leave.status_code == 200 and moved.status_code == 200 and written.status_code == 409
    want = {"groupId": str(g.id), "groupName": "5А", "lessonId": "lesson-thu" if False else leave.json()["lessonNotMarked"]["lesson"]["lessonId"], "lessonDate": "2026-11-12", "startTime": "15:00", "endTime": "16:00"}
    for body in (leave.json()["lessonNotMarked"], moved.json()["lessonNotMarked"]):
        assert body["lesson"] == want and body["more"] == 0 and body["message"] == "Сначала отметьте урок чт 12.11 — затем уберите ученика"
        assert [x["studentId"] for x in body["students"]] == [str(s.id)] and not any(ch.isdigit() for ch in body["message"].replace("12.11", ""))
    assert written.json()["detail"]["lesson"] == want and written.json()["detail"]["message"] == leave.json()["lessonNotMarked"]["message"]          # the window and the write say the same
    mark_present(world, g, s, D(2026, 11, 12), "lesson-thu" if False else want["lessonId"])
    with clock_at("17:00"):
        assert owner(world).get(f"{API}/org/groups/{g.id}/students/{s.id}/leave-preview").json()["lessonNotMarked"] is None


def test_d2_2_the_archive_probe_says_and_n_more_and_keeps_the_money_of_the_other_group(world, fixed_today):
    # hand: the package student has the lessons Thu 12.11 and Tue 17.11 not marked; he is also in the group «Вторая» (no lessons, 500 000 paid for it); 18.11 17:00 the probe of the archive is 200: ``lessonNotMarked`` «чт 12.11 и ещё 1»,
    # ``memberships`` has BOTH groups (the money of the second one is there: 500 000 paid -> an advance 500 000 in a group with no lessons yet... counted by the book), the write is 409.
    from tests.money1b_helpers import add, clock_at, set_schedule
    from tests.pg_world import give_group_price, make_group
    from tests.test_ledger_freeze_b_pg import package_world

    g, s = package_world(world, fixed_today, "Архив")
    second = make_group(world.db, world.org, world.teacher, "Вторая")
    give_group_price(world.db, second, 500_000)
    set_schedule(world, [], second)
    add(world, s, group=second, mode="add")
    fixed_today(D(2026, 11, 18))
    with clock_at("17:00"):
        r = owner(world).get(f"{API}/org/students/{s.id}/archive-preview")
        w = owner(world).post(f"{API}/org/students/{s.id}/archive", json={"settle": []})
    assert r.status_code == 200 and w.status_code == 409, (r.text, w.text)
    body = r.json()
    assert body["lessonNotMarked"]["message"] == "Сначала отметьте урок чт 12.11 и ещё 1 — затем уберите ученика" and body["lessonNotMarked"]["more"] == 1
    assert {m["group_name"] for m in body["memberships"]} == {"5А", "Вторая"} and all(m["money"] is not None for m in body["memberships"])


# ---------------------------------------------------------------------------------------------------------------- Д3: the block of the debt - the title with the sum, the reason in a line
def test_d3_1_the_block_of_the_money_handed_out_has_the_sum_in_the_title_and_a_reason_in_every_line(world, fixed_today):
    # hand (Б-1, Timur): the refund 500 000 on 21.11; the pause taken off 05.12 makes 600 000 charged, 200 000 may be refunded: the debt 300 000 on the same group.
    # title = text = «Появится долг 300 000 сум» (one student: no «у N учеников»); the line says «Возврат 21.11 больше, чем положено после изменения» (the DAY of the refund, not the day it was typed).
    from tests.test_ledger_freeze_b_pg import timur, void_pause

    g, s, pause = timur(world, fixed_today)
    fixed_today(D(2026, 12, 5))
    block = void_pause(world, pause, dry=True).json()["issued"]
    nb = " "
    assert block["title"] == block["text"] == f"Появится долг 300{nb}000{nb}сум"
    assert [x["reasonText"] for x in block["lines"]] == ["Возврат 21.11 больше, чем положено после изменения"]


def test_d3_2_the_title_of_several_students_and_the_reason_of_a_transfer():
    from datetime import date

    from src.auth import recalc_issued as ri

    nb = " "
    assert ri.issued_title(500_000, 1) == f"Появится долг 500{nb}000{nb}сум"
    assert ri.issued_title(500_000, 3) == f"Появится долг 500{nb}000{nb}сум у 3{nb}учеников"
    assert ri.issued_title(1_000_000, 21) == f"Появится долг 1{nb}000{nb}000{nb}сум у 21{nb}ученика"
    assert ri.reason_text("transfer", date(2026, 11, 21), "6Б") == "Перевод 21.11 в «6Б» больше, чем положено после изменения"
    assert ri.reason_text("refund", date(2026, 11, 5), None) == "Возврат 05.11 больше, чем положено после изменения"


# ---------------------------------------------------------------------------------------------------------------- Д4, Д5, Д15, Д16: the card of the series and the block «новые уроки» with the words of the server
QUEUE = f"{API}/org/one-off-decisions"
NB = " "


def waiting_card(w, who=None):
    r = (who or owner(w)).get(QUEUE)
    assert r.status_code == 200, r.text
    (item,) = [i for i in r.json()["items"] if i["kind"] == "series"]
    return item


def test_d4_1_the_card_of_a_waiting_series_carries_the_calculation_if_paid_now(world, fixed_today):
    # hand: the whole-month student 800 000 / 8 = 100 000 a lesson; Alia (500 000 of 800 000, in since 11.11) the same price of the PERIOD: the lessons 18.11 and 25.11 for both = 2 x 100 000.  Seen 16.11 (before the first lesson):
    # dates 18.11, 25.11; 2 students; «Если платно: 2 урока × 100 000 = 200 000 сум с ученика»; the tile «Платно — 100 000 за урок»; «платно» may still be chosen.
    from tests.pg_world import make_client as mk
    from tests.test_ledger_freeze_v_pg import alia_world

    g, alia, full = alia_world(world, fixed_today)
    add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=mk(world, user=world.teacher))
    fixed_today(D(2026, 11, 16))
    card = waiting_card(world)
    assert (card["dates"], card["datesText"], card["studentsTotal"], card["canMakePaid"]) == (["2026-11-18", "2026-11-25"], "ср 18.11, ср 25.11", 2, True)
    assert card["calcText"] == f"Если платно: 2{NB}урока × 100{NB}000 = 200{NB}000{NB}сум с ученика" and card["paidLabel"] == f"Платно{NB}— 100{NB}000{NB}за{NB}урок"          # the card keeps its own words (T1 does not touch them)
    # T2 (09.12): the line of the author in the server's words: added 14.11 by the teacher, 2 students touched
    from src.auth.ops_rules import short_name
    assert card["cardLine"] == f"Автор: {short_name(world.teacher)}, 14.11 · 2{NB}ученикам месяц уже начислен"
    # the role without the money gets no sum and no field (the line of the card has a number of students, no sum: it stays)
    from tests.pg_world import make_client as mk2
    plain = waiting_card(world, mk2(world, user=world.admin))
    assert not {"calcText", "paidLabel"} & set(plain) and plain["studentsTotal"] == 2 and plain["cardLine"] == card["cardLine"]


@pytest.mark.parametrize("hhmm", ["00:19", "23:30"])
def test_d4_1b_the_date_of_the_author_in_the_card_is_the_day_of_tashkent(world, fixed_today, hhmm):
    # hand: a series written on 14.11 at 00:19 Tashkent is 13.11 19:19 UTC: the card says «14.11» (the day of the centre), not «13.11»; at 23:30 Tashkent (18:30 UTC) - «14.11» too
    from tests.pg_world import make_client as mk
    from tests.test_ledger_freeze_v_pg import alia_world

    g, alia, full = alia_world(world, fixed_today)
    with clock_at(hhmm):
        add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=mk(world, user=world.teacher))
    fixed_today(D(2026, 11, 16))
    assert waiting_card(world)["cardLine"].startswith("Автор: ") and ", 14.11 · " in waiting_card(world)["cardLine"]


def test_d4_2_after_the_first_lesson_the_card_counts_from_now_says_the_past_is_free_and_the_decision_answers_the_fact(world, fixed_today):
    # hand: the first lesson 18.11 15:00 has begun; seen 19.11: the book counts the lessons from this moment: 25.11 only -> «1 урок × 100 000 = 100 000 с ученика» + «Прошедшие уроки бесплатны.»  The owner decides «платно» 19.11:
    # the answer is the FACT: «Начислено: 1 урок × 100 000 = 100 000 сум с ученика» (the card said 2 before the lesson), the account has 100 000.
    from tests.pg_world import make_client as mk
    from tests.test_ledger_freeze_v_pg import alia_world, decide

    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=mk(world, user=world.teacher))["id"]
    fixed_today(D(2026, 11, 19))
    card = waiting_card(world)
    assert card["dates"] == ["2026-11-18", "2026-11-25"] and card["calcText"] == f"Если платно: 1{NB}урок × 100{NB}000 = 100{NB}000{NB}сум с ученика. Прошедшие уроки бесплатны." and card["canMakePaid"] is True
    done = decide(world, g, wed, students="paid", payroll="include")
    assert done["newLessons"]["calcText"] == f"Начислено: 1{NB}урок × 100{NB}000 = 100{NB}000{NB}сум с ученика" and done["newLessons"]["dates"] == ["2026-11-25"]          # the fact: only the lesson that has not begun is charged
    assert series_piece(led(world, alia, g, D(2026, 11, 19))) == [(100_000, ["25.11"], 100_000)]
    # decided «платно» (the payroll waits no more): the card is gone; decided «бесплатно» has no calculation
    assert [i for i in owner(world).get(QUEUE).json()["items"] if i["kind"] == "series"] == []


def test_d4_3_free_has_no_calculation_and_paid_cannot_be_chosen_again(world, fixed_today):
    # hand: «бесплатно» chosen 14.11 (the payroll still waits): the card has NO calculation; after the first lesson began (19.11) «платно» is refused for a free series -> canMakePaid false
    from tests.pg_world import make_client as mk
    from tests.test_ledger_freeze_v_pg import alia_world, decide

    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=mk(world, user=world.teacher))["id"]
    decide(world, g, wed, students="free")
    fixed_today(D(2026, 11, 16))
    card = waiting_card(world)
    assert "calcText" not in card and card["canMakePaid"] is True and card["studentsDecision"] == "free"
    fixed_today(D(2026, 11, 19))
    assert waiting_card(world)["canMakePaid"] is False


def test_d15_the_line_of_the_calculation_when_the_lessons_or_the_prices_differ():
    from datetime import date

    from src.auth.series_decisions import calc_text, paid_label

    d18, d25 = date(2026, 11, 18), date(2026, 11, 25)
    same = [([d18, d25], [(100_000, 200_000)]), ([d18, d25], [(100_000, 200_000)])]
    assert calc_text(same, "Если платно") == f"Если платно: 2{NB}урока × 100{NB}000 = 200{NB}000{NB}сум с ученика"
    assert calc_text(same, None) == f"2{NB}урока × 100{NB}000 = 200{NB}000{NB}сум с ученика"          # T1: the block of the window of adding has no introduction
    other_count = [([d18, d25], [(100_000, 200_000)]), ([d25], [(100_000, 100_000)])]
    assert calc_text(other_count, "Если платно") == f"Если платно: всего 300{NB}000{NB}сум у 2{NB}учеников"
    assert calc_text(other_count, None) == f"всего 300{NB}000{NB}сум у 2{NB}учеников"          # the prices differ: no single figure, the words are the old ones without the introduction
    other_price = [([d18], [(100_000, 100_000)]), ([d18], [(120_000, 120_000)])]
    assert calc_text(other_price, "Начислено") == f"Начислено: всего 220{NB}000{NB}сум у 2{NB}учеников"
    assert paid_label(100_000) == f"Платно{NB}— 100{NB}000{NB}за{NB}урок" and paid_label(None) == "Платно"


def test_d5_the_headline_of_the_block_follows_the_way_of_the_centre_and_the_same_dates_flag(world, fixed_today):
    # hand (T1, 09.12): ONE title at any way of the centre «Этим ученикам месяц уже начислен — новые уроки в него не вошли»; the dates are the same for both students -> sameDates true, dayLine «ср 18.11, ср 25.11 — 2 ученика»;
    # the money role: calcText (no introduction), calcTextDay (the weekday in front), paidLabel; a teacher: no calcText / calcTextDay / paidLabel, but the words of the title and of the day line.
    from tests.pg_world import make_client as mk
    from tests.test_ledger_freeze_v_pg import alia_world

    g, alia, full = alia_world(world, fixed_today)
    probe = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include", dry=True)["newLessons"]
    assert probe["headline"] == HEADLINE and probe["sameDates"] is True and probe["dayLine"] == f"ср 18.11, ср 25.11{NB}— 2{NB}ученика"
    assert probe["calcText"] == f"2{NB}урока × 100{NB}000 = 200{NB}000{NB}сум с ученика" and probe["calcTextDay"] == f"ср: {probe['calcText']}" and probe["paidLabel"] == f"Платно{NB}— 100{NB}000{NB}за{NB}урок"
    taught = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", dry=True, who=mk(world, user=world.teacher))["newLessons"]
    assert taught["headline"] == probe["headline"] and taught["dayLine"] == probe["dayLine"] and taught["unitPrice"] is None
    assert not {"calcText", "calcTextDay", "paidLabel"} & set(taught) and "100" not in without_ids(taught).replace("2026", "")          # no sum and no field for a role without the money


@pytest.mark.parametrize("count", [1, 4, 6])
def test_d5_the_own_month_has_the_same_title_and_the_day_line_counts_the_students(world, fixed_today, count):
    # hand (T1): the way of the centre is «свой месяц» (payment_date): the title is the SAME one as in the common month; the day line says the number of students (1 ученик / 4 ученика / 6 учеников): joined 2.11 + i, each paid 800 000
    # all join 02.11 and pay 08.11: the personal period 08.11-07.12 holds the Wednesdays 18.11, 25.11 and 02.12, the same for all -> «ср 18.11, ср 25.11, ср 02.12 — N ...»; the sums of the line are those of the other tests (here only the words)
    from tests.test_ledger_freeze_a_pg import stand, student

    from tests.test_pay2_api_pg import settings_block

    g = stand(world, fixed_today)
    settings_block(world, accounting_start_date="2026-11-01", billing_anchor="payment_date")
    people = [student(world, fixed_today, g, f"Ученик{i}", D(2026, 11, 2)) for i in range(count)]
    paid_ = __import__("tests.test_ledger_freeze_a_pg", fromlist=["paid"]).paid
    for s in people:
        paid_(world, fixed_today, s, g, 800_000, D(2026, 11, 8))
    probe = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", dry=True)["newLessons"]
    word = {1: "ученик", 4: "ученика", 6: "учеников"}[count]
    assert probe["headline"] == HEADLINE and probe["students"] == count and probe["sameDates"] is True
    assert probe["dayLine"] == f"ср 18.11, ср 25.11, ср 02.12{NB}— {count}{NB}{word}"


# ---------------------------------------------------------------------------------------------------------------- Д7, Д17: the journal «Решения» - the quiet line and the text of the row of a debt
def test_d7_d17_the_row_of_a_debt_after_a_mark_has_sub_line_and_the_debt_column(world, fixed_today):
    # hand (Б-1 «отметка»): X left Thu 12.11 17:30 with 500 000 refunded; 18:00 the owner corrects the mark of 10.11 «excused» -> «absent»: the debt 100 000.  The row of the journal: sub «Отмечено после ухода ученика 12.11 — <the owner, Фамилия И.>» (review П6: no gender, no pieces through «·»),
    # line «урок 10.11» (no sum - it is the column «Долг», and no name of the kind - it is the badge), the column «Долг» 0 -> 100 000, the column «Сумма» empty (0), ``text`` as it was («Долг после отметки: отметка урока 10.11, 100 000 сум»).
    from src.auth.ops_rules import short_name
    from tests.test_ledger_freeze_b_pg import excused_world, save_marks

    g, x, y, excuse = excused_world(world, fixed_today)
    save_marks(world, g, D(2026, 11, 10), "lesson-tue" if False else __import__("tests.test_ledger_freeze_a_pg", fromlist=["TUE"]).TUE, {x: "absent", y: "present"}, who=owner(world), hhmm="18:00", reason="Справка не подтвердилась")
    fixed_today(D(2026, 11, 12))
    page = owner(world).get(f"{API}/org/payments/decisions", params={"from": "2026-11-01", "to": "2026-11-30"}).json()
    (row,) = [r for r in page["rows"] if r["kind"] == "debt_after_attendance_mark"]
    nb = " "
    assert row["sub"] == f"Отмечено после ухода ученика 12.11 — {short_name(world.owner)}" and row["line"] == "урок 10.11"
    assert (row["amount"], row["debt_before"], row["debt_after"], row["kind_label"]) == (0, 0, 100_000, "Долг после отметки")
    assert row["text"] == f"Долг после отметки: отметка урока 10.11, 100{nb}000{nb}сум"


# ---------------------------------------------------------------------------------------------------------------- Д8: a change of the way of counting does not touch «Новые уроки» (tests only: no line in the window)
def regime_put(w, body, dry=False):
    r = owner(w).put(f"{API}/org/settings/payments", params={"dry_run": "true"} if dry else None, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def v2_world(world, fixed_today):
    """World В-2: Alia (500 000, in since 11.11), «платно» 14.11 -> 18 and 25.11 x 100 000 = 200 000, the debt of the piece 200 000 with the term from 14.11."""
    from tests.test_ledger_freeze_b_pg import due_of

    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    fixed_today(D(2026, 11, 14))
    before = (series_piece(led(world, alia, g, D(2026, 11, 14))), led(world, alia, g, D(2026, 11, 14)).debt, due_of(world, alia, g, D(2026, 11, 14)))
    assert before[0] == [(200_000, ["18.11", "25.11"], 200_000)] and before[1] == 200_000
    return g, alia, before


@pytest.mark.parametrize("body", [
    {"period_mode": "lessons", "lessons_per_payment": 8},                                         # «месяц -> пакеты»
    {"period_mode": "calendar", "billing_anchor": "payment_date"},                                # «общий -> свой месяц»
])
def test_d8_a_change_of_the_way_the_next_day_keeps_the_piece_the_debt_and_the_term(world, fixed_today, body):
    # hand: the piece «Новые уроки» is 2 x 100 000 = 200 000, the debt 200 000, the term from 14.11 (the 5th day: Wed 18.11).  15.11 the way of the centre is changed: the account of the piece is the same (the series lessons that
    # fall in the running period stay a charge of their own: 200 000, the same dates), the debt is 200 000, the term is 18.11.
    from tests.test_ledger_freeze_b_pg import due_of

    g, alia, before = v2_world(world, fixed_today)
    fixed_today(D(2026, 11, 15))
    regime_put(world, body)
    after = led(world, alia, g, D(2026, 11, 15))
    piece = series_piece(after)
    assert piece == before[0] and after.debt == before[1] == 200_000, (piece, after.debt)
    assert due_of(world, alia, g, D(2026, 11, 15))[:4] == before[2][:4]          # the name, the sum to pay, the debt, the term: the same


def test_d8_the_window_of_the_change_and_the_cancel_of_todays_change_do_not_lose_the_piece(world, fixed_today):
    # hand: the same world; 15.11 a change «пакеты» is saved; the window (dry_run) of ANOTHER change the same day and the return to the old way (the change of today is taken back) compare the account with the piece:
    # the piece 200 000 stays in the account after the window and after the return; nothing is written by the window.
    g, alia, before = v2_world(world, fixed_today)
    fixed_today(D(2026, 11, 15))
    regime_put(world, {"period_mode": "lessons", "lessons_per_payment": 8})
    win = regime_put(world, {"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1}, dry=True)
    assert series_piece(led(world, alia, g, D(2026, 11, 15)))[0][0] == 200_000, win.get("regime_impact")
    regime_put(world, {"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1})              # back to the old way the same day: today's change is taken back
    back = led(world, alia, g, D(2026, 11, 15))
    assert series_piece(back) == before[0] and back.debt == before[1]


# ---------------------------------------------------------------------------------------------------------------- Д9 (ALGO-47): the left column of the window that replaces today's change is the book WITH today's saving
def jira47_world(world, fixed_today):
    """The card ALGO-47: «пакет 10» -> 12.11 the owner saves «общий месяц с 1-го» (the student has 313 000 charged for 12-30.11); the same day he opens the window of ANOTHER change."""
    from tests.test_ledger_freeze_a_pg import paid, stand, student

    g = stand(world, fixed_today, price=500_000, period_mode="lessons", lessons_per_payment=10)
    s = student(world, fixed_today, g, "Ученик", D(2026, 11, 2))
    paid(world, fixed_today, s, g, 500_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 12))
    regime_put(world, {"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1})
    assert led(world, s, g, D(2026, 11, 12)).charged == 313_000
    return g, s


def test_d9_the_second_change_of_the_day_to_package_12_compares_with_the_common_month_not_with_package_10(world, fixed_today):
    # hand: 500 000 a month; November of «5А» (Tue / Thu) has 8 lessons: «Сейчас» (common month) = 500 000 / 8 = 62 500 a lesson; after = a package of 12 = 500 000 / 12 = 41 667: -33 %.  The word was «пакет, 10 уроков»: 50 000 -> 41 667, -17 %.
    g, s = jira47_world(world, fixed_today)
    win = regime_put(world, {"period_mode": "lessons", "lessons_per_payment": 12}, dry=True)["regime_impact"]
    (row,) = [r for r in win["special"] if r["student_name"] == "Ученик Ученик"]
    assert (row["per_lesson_before"], row["per_lesson_after"], row["per_lesson_percent"], row["unit_before"], row["unit_after"]) == (62_500, 41_667, -33, "месяц, 8 уроков", "пакет, 12 уроков")
    assert win["replaces_today"] == "общий месяц"


def test_d9_the_second_change_of_the_day_to_another_day_of_the_common_month_says_what_stays_now(world, fixed_today):
    # hand: «Сейчас» = the common month of today's saving: 12-30.11, 313 000, the next charge 01.12 (it was «пакет из 10 уроков — 500 000, начнётся с первого урока»)
    g, s = jira47_world(world, fixed_today)
    win = regime_put(world, {"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 15}, dry=True)["regime_impact"]
    (row,) = [r for r in win["special"] if r["student_name"] == "Ученик Ученик"]
    assert row["without"] == {"from": "2026-11-12", "to": "2026-11-30", "amount": 313_000, "next_charge_on": "2026-12-01"}


# ---------------------------------------------------------------------------------------------------------------- Д12 (ALGO-50): ONE word for the money beyond the begun periods - on the site and in the file
def test_d12_the_statement_gives_the_advance_line_of_the_server_and_the_file_says_the_same(world, fixed_today):
    # hand: «5А» 800 000, Alia pays 900 000 on 11.11 (in since 11.11: 5 of 8 = 500 000 for November): the rest 400 000 lies beyond the begun periods: the allocation with ``bucket == "advance"`` carries ``advanceText``
    # «аванс на следующие уроки — 400 000» / «аванс на <период> — 400 000» (the student studies); after she leaves the same money is «остаток N».  The file (xlsx) has the SAME words (the second builder is gone).
    import io

    from openpyxl import load_workbook

    from tests.test_ledger_freeze_a_pg import leave, paid, stand, student

    g = stand(world, fixed_today)
    alia = student(world, fixed_today, g, "Аля", D(2026, 11, 11), pay_from="2026-11-11")
    paid(world, fixed_today, alia, g, 900_000, D(2026, 11, 11))
    fixed_today(D(2026, 11, 12))
    mid = membership(world, alia, g).id

    def lines():
        body = owner(world).get(f"{API}/org/memberships/{mid}/statement").json()
        (pay,) = [r for r in body["rows"] if r["type"] == "payment"]
        found = [a for a in pay["details"]["allocations"] if a["bucket"] == "advance"]
        assert all("advanceText" not in a for a in pay["details"]["allocations"] if a["bucket"] != "advance")
        file = owner(world).get(f"{API}/org/memberships/{mid}/statement/export", params={"format": "xlsx"})
        assert file.status_code == 200, file.text
        cells = [str(c.value) for sheet in load_workbook(io.BytesIO(file.content)).worksheets for row in sheet.iter_rows() for c in row if c.value is not None]
        return [a["advanceText"] for a in found], cells

    texts, cells = lines()
    assert len(texts) == 1 and texts[0].startswith("аванс на") and texts[0].endswith(f"— 400{NB}000") and any(texts[0].replace(NB, " ") in c.replace(NB, " ") for c in cells), (texts, cells[:40])          # the file may keep plain spaces: the words are the same
    leave(world, fixed_today, g, alia, D(2026, 11, 12), refund=None)
    texts, cells = lines()
    # hand: she leaves 12.11 16:30, after the lesson of 12.11 began: 1 lesson of 8 = 100 000 is charged, 900 000 - 100 000 = 800 000 stay: «остаток»
    assert texts == [f"остаток 800{NB}000"] and any(texts[0].replace(NB, " ") in c.replace(NB, " ") for c in cells)


# ---------------------------------------------------------------------------------------------------------------- Д13: the cancel of a SCHEDULED price and the money handed out
def test_d13_the_cancel_of_a_scheduled_price_inside_the_running_period_of_a_student_with_a_refund_does_not_move_the_account(world, fixed_today):
    # hand (the world of Б-1 without the pause): 800 000 a month, 8 lessons (Tue / Thu: 3, 5, 10, 12, 17, 19, 24, 26.11); Тимур paid 800 000 on 03.11; 20.11 the owner schedules a group price 850 000 from 25.11 and an individual price 700 000 from
    # 26.11 (both INSIDE November, the running period); 21.11 Тимур leaves: 6 lessons began (3, 5, 10, 12, 17, 19) = 6 / 8 x 800 000 = 600 000 charged, 200 000 go back (the price of a period is the price of ITS FIRST DAY: 800 000, a price that starts
    # later in the period is not in it).  22.11 both scheduled prices are cancelled: charged 600 000, debt 0, advance 0, paid until the same, before = after for both ways - the cancel changes no account: no check of the money handed out is needed.
    from tests.test_ledger_freeze_a_pg import leave, paid, stand, student

    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Тимур", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 20))
    m = membership(world, s, g)
    r = owner(world).put(f"{API}/org/groups/{g.id}/price", json={"amount": 850_000, "valid_from": "2026-11-25", "confirm_unusual": True})
    assert r.status_code == 200, r.text
    r2 = owner(world).put(f"{API}/org/memberships/{m.id}/price-override", json={"amount": 700_000, "valid_from": "2026-11-26", "reason": "По договорённости с семьёй", "confirm_unusual": True})
    assert r2.status_code == 200, r2.text
    group_row = next(x for x in r.json()["history"] if x["valid_from"] == "2026-11-25")["id"]
    own_row = next(x for x in r2.json()["history"] if x["valid_from"] == "2026-11-26")["id"]
    leave(world, fixed_today, g, s, D(2026, 11, 21), refund=200_000)
    fixed_today(D(2026, 11, 22))

    def account():
        a = led(world, s, g, D(2026, 11, 22))
        return (a.charged, a.debt, a.advance, a.paid, a.refunded, a.covered_through, [(x.kind, x.amount) for x in a.segments])

    before = account()
    assert before[:6] == (600_000, 0, 0, 800_000, 200_000, before[5])
    assert owner(world).delete(f"{API}/org/groups/{g.id}/prices/{group_row}").status_code == 200
    assert account() == before
    # a student who LEFT has no scheduled individual price any more (the leaving ends it: ``close_stay``): the row is gone, 404; the way is tested on a student who stays and has a refund (below)
    assert owner(world).delete(f"{API}/org/memberships/{m.id}/price-override/{own_row}").status_code == 404


def test_d13_the_cancel_of_a_scheduled_individual_price_of_a_student_who_stays_with_a_refund_does_not_move_the_account(world, fixed_today):
    # hand: Алия paid 1 000 000 on 03.11 (the period of November 800 000, the rest 200 000 is the advance); 12.11 150 000 of it are refunded; 13.11 the owner schedules an individual price 700 000 from 26.11 (inside the running period, the price of the
    # period is the price of its first day); 14.11 the price is cancelled: charged 800 000?, debt 0, advance 50 000 (200 000 - 150 000): before = after.
    from tests.test_ledger_freeze_a_pg import paid, stand, student

    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Алия", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 1_000_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 12))
    m = membership(world, s, g)
    r = owner(world).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 150_000, "method": "cash", "reason": "Возврат аванса"})
    assert r.status_code == 201, r.text
    fixed_today(D(2026, 11, 13))
    r2 = owner(world).put(f"{API}/org/memberships/{m.id}/price-override", json={"amount": 700_000, "valid_from": "2026-11-26", "reason": "По договорённости с семьёй", "confirm_unusual": True})
    assert r2.status_code == 200, r2.text
    own_row = next(x for x in r2.json()["history"] if x["valid_from"] == "2026-11-26")["id"]
    fixed_today(D(2026, 11, 14))

    def account():
        a = led(world, s, g, D(2026, 11, 14))
        return (a.charged, a.debt, a.advance, a.paid, a.refunded, [(x.kind, x.amount) for x in a.segments if x.begun]), a.covered_through          # the periods that have BEGUN: the next one (not begun) is priced by the scheduled price and is not an account yet

    before, through_before = account()
    assert (before[0], before[1], before[3], before[4]) == (800_000, 0, 1_000_000, 150_000)
    assert owner(world).delete(f"{API}/org/memberships/{m.id}/price-override/{own_row}").status_code == 200
    after, through_after = account()
    # the ACCOUNT of the running period (the charges, the debt, the advance, the money, the periods) is the same: a price that starts later in a running period is not in the price of that period; no debt can appear over the refund.
    # What the cancel DOES move is the day the advance reaches into the NEXT (not begun) period: 200 000 - 150 000 = 50 000 cover 2 / 700 000... days of December at the scheduled price and 1 day less at the price of the group (see the report)
    assert after == before
    assert (through_before, through_after) == (D(2026, 12, 2), D(2026, 12, 1))


# ---------------------------------------------------------------------------------------------------------------- Д14: ONE Idempotency-Key through the refusal ISSUED_DEBTS_REQUIRED
def test_d14_1_a_payment_correction_one_key_through_the_409_and_the_confirmed_repeat_one_record(world, fixed_today):
    # hand (A-3: left 12.11, 4 of 8 = 400 000 charged, paid 800 000, 400 000 refunded): the payment is corrected to 700 000: the money left 700 000 - 400 000 = 300 000 < 400 000 charged -> a debt of 100 000 over the refund.
    # The window sends ONE Idempotency-Key: the first try (no ``confirmDebts``) is 409 ``ISSUED_DEBTS_REQUIRED`` and leaves NO record under the key; the second (the same key + ``confirmDebts``) passes: ONE new payment, the old one is cancelled.
    import uuid

    from src.models.auth import StudentPayment
    from tests.test_ledger_freeze_b_pg import debts_of, leaver

    g, s = leaver(world, fixed_today)
    fixed_today(D(2026, 11, 20))
    pid = world.db.query(StudentPayment).filter_by(student_id=s.id).one().id
    key = {"Idempotency-Key": str(uuid.uuid4())}
    body = {"amount": 700_000, "paid_on": "2026-11-03", "method": "cash", "reason": "Опечатка в сумме"}
    win = owner(world).post(f"{API}/org/payments/{pid}/replace", params={"dry_run": "true"}, json=body, headers=key)
    assert win.status_code == 200 and win.json()["issued"]["total"] == 100_000, win.text          # ALGO-72 А1: the probe is 200
    first = owner(world).post(f"{API}/org/payments/{pid}/replace", json=body, headers=key)
    assert first.status_code == 409 and first.json()["detail"]["code"] == "ISSUED_DEBTS_REQUIRED", first.text
    world.db.expire_all()
    assert world.db.query(StudentPayment).filter_by(student_id=s.id).count() == 1
    second = owner(world).post(f"{API}/org/payments/{pid}/replace", json={**body, "confirmDebts": debts_of(win.json()["issued"])}, headers=key)
    assert second.status_code == 201, second.text
    world.db.expire_all()
    live = world.db.query(StudentPayment).filter(StudentPayment.student_id == s.id, StudentPayment.voided_at.is_(None)).all()
    assert [int(p.amount) for p in live] == [700_000] and world.db.query(StudentPayment).filter_by(student_id=s.id).count() == 2
    again = owner(world).post(f"{API}/org/payments/{second.json()['payment']['id']}/void", json={"reason": "проверка"})
    assert again.status_code in (200, 409)           # the account is not the question here


def test_d14_2_the_openings_batch_one_key_through_the_409_and_the_confirmed_repeat(world, fixed_today):
    # hand: the world of Б-1 for the batch: 1 200 000 paid, 400 000 refunded 04.11; an opening debt 100 000 dated 01.11 stands 100 000 over the refund.  ONE idempotency_key in the body: the first try without ``confirmDebts`` is 409 and
    # keeps NO trace under the key; the second (the same key + ``confirmDebts``) passes and the debt is 100 000 once.
    import uuid

    from tests.test_ledger_freeze_a_pg import paid, stand, student
    from tests.test_ledger_freeze_b_pg import debts_of, journal

    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Аванс", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 1_200_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 4))
    m = membership(world, s, g)
    assert owner(world).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 400_000, "method": "cash", "reason": "Вернули лишнее"}).status_code == 201
    fixed_today(D(2026, 11, 20))
    c = owner(world)
    rows = c.get(f"{API}/org/opening-balances").json()
    version = next(r["version"] for grp in rows["groups"] for r in grp["memberships"] if r["membership_id"] == str(m.id))
    items = [{"membership_id": str(m.id), "version": version, "debt_amount": 100_000, "debt_on": "2026-11-01"}]
    pre = c.post(f"{API}/org/opening-balances/batch/preview", json={"items": items, "reason": "Долг за прошлый курс"}).json()
    body = {"items": items, "reason": "Долг за прошлый курс", "digest": pre["digest"], "idempotency_key": str(uuid.uuid4())}
    first = c.post(f"{API}/org/opening-balances/batch", json=body)
    assert first.status_code == 409 and first.json()["detail"]["code"] == "ISSUED_DEBTS_REQUIRED"
    second = c.post(f"{API}/org/opening-balances/batch", json={**body, "confirmDebts": debts_of(pre["issued"])})
    assert second.status_code == 200 and second.json()["issued"]["total"] == 100_000 and led(world, s, g, D(2026, 11, 20)).debt == 100_000 and len(journal(world)) == 1
    assert second.json().get("replayed") in (False, None)


def test_d14_3_a_payment_that_is_created_has_no_debt_to_confirm_and_the_same_key_twice_is_one_record(world, fixed_today):
    # a created payment ADDS money: it cannot make a debt over the money handed out, so the 409 of this road is not reachable (the block ``issued`` of a credit is null: ``IssuedWatch`` measures the debt after against the debt before);
    # the world of Б-1 for a refund (1 200 000 paid, 400 000 refunded 04.11); 20.11 the student pays 50 000 more: ``issued`` null; the same key twice is ONE record (the second answer replays the first).
    import uuid

    from src.models.auth import StudentPayment
    from tests.test_ledger_freeze_a_pg import paid, stand, student

    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Аванс", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 1_200_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 4))
    m = membership(world, s, g)
    assert owner(world).post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 400_000, "method": "cash", "reason": "Вернули лишнее"}).status_code == 201
    fixed_today(D(2026, 11, 20))
    key = {"Idempotency-Key": str(uuid.uuid4())}
    body = {"amount": 50_000, "paid_on": "2026-11-20", "method": "cash"}
    one = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json=body, headers=key)
    two = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json=body, headers=key)
    assert one.status_code == 201 and one.json()["issued"] is None and two.status_code == 409 and two.json()["detail"]["code"] == "DUPLICATE_PAYMENT"          # the existing answer of a repeat of a record: it names the first payment
    assert two.json()["detail"]["payment_id"] == one.json()["payment"]["id"]
    world.db.expire_all()
    assert world.db.query(StudentPayment).filter_by(student_id=s.id, amount=50_000).count() == 1


def test_d11_8_the_invariant_a_day_off_changes_no_account_of_a_group_with_a_paid_series_and_a_held_lesson(world, fixed_today):
    # the invariant of the acceptance of Б (п. 1) with a group that has a PAID series and a held lesson of it: the account of the student (charged, debt, advance, paid, paid until, the sums of the periods) is the same before and
    # after a day off on the HELD lesson (18.11, written 19.11), and after a day off on the FUTURE lesson (25.11, written 20.11) it differs by exactly the lesson the day off cancels (100 000) - that is the ONE line that moves.
    from tests.test_ledger_freeze_g2_pg import snapshot

    g, alia = alia_only(world, fixed_today)
    wed = decided_paid(world, fixed_today, g, "add")
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia])
    fixed_today(D(2026, 11, 19))
    pairs = [("alia", alia, g)]
    before = snapshot(world, pairs, D(2026, 11, 19))
    day_off(world, fixed_today, "2026-11-18", D(2026, 11, 19))
    assert snapshot(world, pairs, D(2026, 11, 19)) == before
    day_off(world, fixed_today, "2026-11-25", D(2026, 11, 20))
    after = snapshot(world, pairs, D(2026, 11, 21))["alia"]
    assert (before["alia"][0], after[0]) == (before["alia"][0], before["alia"][0] - 100_000)          # charged: the future lesson of the day off is not charged any more

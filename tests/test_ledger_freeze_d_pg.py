"""LEDGER-FREEZE, часть Д (сервер для экранов), 09.12: the scenarios by the way of a person (the routes of the product); the expectation is counted by hand.

World = that of the part В (``test_ledger_freeze_v_pg`` / ``test_ledger_freeze_g2_pg``): November 2026, «5А» Tue + Thu 15:00, 800 000, the common month, 8 lessons, the lesson of the month = 800 000 / 8 = 100 000; Alia pays 500 000
on 11.11; the Wednesday written down 14.11 «with 18.11» (18 and 25.11) is the series, «платно» = 2 x 100 000 for her."""
import pytest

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

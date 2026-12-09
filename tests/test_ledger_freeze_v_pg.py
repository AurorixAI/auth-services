"""LEDGER-FREEZE В (a NEW PERMANENT SERIES in the middle of a period, ALGO-62): the scenarios В-1 .. В-15 by the way of a person - the routes of the product; the expectation is counted by hand from the calendar.

World = that of the part А (``test_ledger_freeze_a_pg``): November 2026 (1.11 is a Sunday), Tue 3, 10, 17, 24 · Wed 4, 11, 18, 25 · Thu 5, 12, 19, 26.  The group «5А» meets Tue + Thu 15:00-16:00 (the original schedule since 01.10), 800 000, the
common month (1-30.11): 8 lessons.  Alia is written down Wed 11.11 («Оплата с» 11.11): her lessons 12, 17, 19, 24, 26 = 5 of 8 = 500 000.  The Wednesday written down 14.11 «with 18.11» is NOT in the price of November of anybody who was written
down before it: its lessons 18.11 and 25.11 are the «new lessons» of the series (the students: free / paid; the teacher: include / none)."""
import json
import os
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.models.auth import LessonSeriesDecision, OrgMoneyAudit
from tests.money1b_helpers import account
from tests.ops_helpers import clock  # noqa: F401  (fixture of the world of the lessons)
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_b_pg import due_of  # noqa: F401
from tests.test_ledger_freeze_a_pg import D, THU, TUE, NOV, DEC, led, leave, no_exams, paid, part, stand, student  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def export(name: str, body) -> None:
    target = os.environ.get("LEDGER_FREEZE_V_ANSWERS_DIR")
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        (Path(target) / f"{name}.json").write_text(json.dumps(body, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def add_series(w, fixed_today, g, day, valid_from, *, who=None, students=None, payroll=None, dry=False, expect=201, weekday=3):
    """The Wednesday is added through the route on ``day`` (the journal line ``lesson_added`` is the moment of the record) and acts from ``valid_from``; ``students`` / ``payroll`` = the choice of whoever decides."""
    fixed_today(day)
    body = {"groupId": str(g.id), "dayOfWeek": weekday, "startTime": "15:00", "endTime": "16:00", "validFrom": valid_from, "format": "offline"}
    body.update({k: v for k, v in (("studentsDecision", students), ("payrollDecision", payroll)) if v is not None})
    if dry:
        body["dryRun"] = True
    r = (who or owner(w)).post(f"{API}/org/schedule/lessons", json=body)
    assert r.status_code == expect, r.text
    return r.json()


def decide(w, g, lesson, *, students=None, payroll=None, who=None, dry=False, expect=200, confirm=None):
    body = {k: v for k, v in (("students", students), ("payroll", payroll), ("confirmDebts", confirm)) if v is not None}
    r = (who or owner(w)).post(f"{API}/org/groups/{g.id}/series/{lesson}/decision", params={"dry_run": "true"} if dry else None, json=body)
    assert r.status_code == expect, r.text
    return r.json() if expect == 200 else r


def row_of(w, g, lesson):
    w.db.expire_all()
    return w.db.query(LessonSeriesDecision).filter(LessonSeriesDecision.group_id == g.id, LessonSeriesDecision.lesson_id == lesson).one_or_none()


def series_piece(ledger):
    """The pieces «Новые уроки» of a ledger: ``[(amount, the dates (day.month), unpaid)]``."""
    return [(s.amount, [f"{d.day}.{d.month}" for d in s.days], s.unpaid) for s in ledger.segments if s.kind == "series"]


def alia_world(w, fixed_today):
    """Alia pays 500 000 on 11.11 (5 of 8); a student of the whole month (Полный) pays 800 000 on 03.11."""
    g = stand(w, fixed_today)
    alia = student(w, fixed_today, g, "Аля", D(2026, 11, 11), pay_from="2026-11-11")
    full = student(w, fixed_today, g, "Полный", D(2026, 10, 28))
    paid(w, fixed_today, full, g, 800_000, D(2026, 11, 3))
    paid(w, fixed_today, alia, g, 500_000, D(2026, 11, 11))
    return g, alia, full


# ---------------------------------------------------------------------------------------------------------------- В-1 .. В-3
def test_v1_the_default_choice_free_and_not_included_the_block_names_the_dates_and_the_price(world, fixed_today):
    # hand: the owner adds the Wednesday on 14.11 «with 18.11», the default choice.  The block: the lessons 18.11 and 25.11, both students are touched, the price of a lesson = the FULL price of the month / its lessons = 800 000 / 8 = 100 000.
    g, alia, full = alia_world(world, fixed_today)
    probe = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", dry=True)
    export("v1_probe", probe)
    assert probe["dryRun"] is True and probe["newLessons"] == {"dates": ["2026-11-18", "2026-11-25"], "datesText": "ср 18.11, ср 25.11", "students": 2, "canDecide": True, "unitPrice": 100_000, "pricePerStudent": False,
                                                                 "studentsDefault": "free", "payrollDefault": "none",
                                                                 "headline": "Этим ученикам месяц уже начислен — новые уроки в него не вошли", "sameDates": True, "dayLine": "ср 18.11, ср 25.11\u00a0— 2\u00a0ученика",
                                                                 "calcText": "2\u00a0урока × 100\u00a0000 = 200\u00a0000\u00a0сум с ученика", "calcTextDay": "ср: 2\u00a0урока × 100\u00a0000 = 200\u00a0000\u00a0сум с ученика",
                                                                 "paidLabel": "Платно\u00a0— 100\u00a0000\u00a0за\u00a0урок"}          # LEDGER-FREEZE Д5 / Д15 / Д16: the new fields of the block
    assert world.db.query(LessonSeriesDecision).filter(LessonSeriesDecision.org_id == world.org.id).count() == 0           # the probe wrote nothing
    made = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")
    export("v1_created", made)
    assert made["newLessons"]["students"] == 2 and made["dryRun"] is False
    row = row_of(world, g, made["id"])
    assert (row.students, row.payroll) == ("free", "none")
    for s in (alia, full):
        after = led(world, s, g, D(2026, 11, 27))
        assert series_piece(after) == [] and after.debt == 0


def pair_states(w, day_from="2026-11", teacher=None):
    """The teacher's money of every held lesson through the way of the screen (the calculation of the month): ``{(student name, date): (state, counted)}``."""
    from types import SimpleNamespace

    from tests.test_payroll_pg import calc

    sheet = calc(w, SimpleNamespace(label=day_from), teacher_ids=[str(teacher or w.teacher.id)])["sheets"][0]
    return {(line["student_name"].split()[-1], mk["date"]): (mk["state"], mk["mark"]) for line in sheet["lines"] for mk in line["marks"]}, sheet


def hold(w, fixed_today, g, lesson, day, who, students, hhmm="18:00"):
    """The Wednesday (or a Thursday) is held: the marks of the students through the road of the screen."""
    from tests.test_ledger_freeze_b_pg import save_marks

    fixed_today(day)
    save_marks(w, g, day, lesson, {s: "present" for s in students}, who=who, hhmm=hhmm)


def test_v1_the_pairs_of_the_default_choice_are_not_paid_to_the_teacher(world, fixed_today):
    # hand: «none» -> the pairs (Alia - 18.11, Полный - 18.11) are «не платим» (no_pay), the Thursday 12.11 is paid as usual (counted)
    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")["id"]
    hold(world, fixed_today, g, THU, D(2026, 11, 12), owner(world), [alia, full])
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    fixed_today(D(2026, 11, 27))
    states, sheet = pair_states(world)
    assert states[("Аля", "2026-11-12")][0] == "counted" and states[("Аля", "2026-11-18")][0] == "no_pay" and states[("Полный", "2026-11-18")][0] == "no_pay"
    assert sheet["groups"][0]["dates"] is not None


def test_v2_paid_and_included_the_new_lessons_cost_the_full_price_of_a_lesson_the_paid_until_stays(world, fixed_today):
    # hand: Alia 500 000 (5 of 8), the whole-month student 800 000; the Wednesday 14.11 «with 18.11» «платно» + «включить»: the lesson = 800 000 / 8 = 100 000 (the FULL price of the period, not 5/8 of it); two lessons (18, 25) = 200 000 each.
    # «оплачено до» does not move (30.11 for both: the period of each is paid); the term of the new debt = from the day of the decision (14.11).
    g, alia, full = alia_world(world, fixed_today)
    before = {s: led(world, s, g, D(2026, 11, 14)).covered_through for s in (alia, full)}
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    row = row_of(world, g, wed)
    assert (row.students, row.payroll) == ("paid", "include")
    for s in (alia, full):
        after = led(world, s, g, D(2026, 11, 14))
        assert series_piece(after) == [(200_000, ["18.11", "25.11"], 200_000)] and after.debt == 200_000, series_piece(after)
        assert after.covered_through == before[s] == D(2026, 11, 30)
    name, due, debt, until, overdue = due_of(world, alia, g, D(2026, 11, 14))
    export("v2_due", {"name": name, "due": due, "debt": debt, "until": until, "overdue": overdue})
    assert (name, due, debt) == ("due", 200_000, 0) and until == D(2026, 11, 18)            # the 5th day of the term from 14.11 (as in Б-9: Sat -> Wed)
    # the pairs are paid as ordinary held lessons
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    fixed_today(D(2026, 11, 27))
    states, _ = pair_states(world)
    assert states[("Аля", "2026-11-18")][0] == "counted" and states[("Полный", "2026-11-18")][0] == "counted"
    assert (states[("Аля", "2026-11-18")][1], states[("Полный", "2026-11-18")][1]) == (1, 1)


def test_v3_a_series_added_by_the_teacher_waits_the_sheet_is_not_saved_and_one_record_of_the_owner_decides(world, fixed_today):
    # hand: the teacher adds the Wednesday 14.11 -> «wait / wait»; the lesson 18.11 is held: the pairs are «ждёт решения» (undecided), the sheet is refused (409 SERIES_NOT_DECIDED, «Сначала решите по новым урокам. Ждут решения: 1» - N = held LESSONS that wait: one lesson, two pairs);
    # the owner decides once «платно + включить» -> the pairs are paid, the sheet is saved.
    g, alia, full = alia_world(world, fixed_today)
    teacher = make_client(world, user=world.teacher)
    made = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=teacher)
    wed = made["id"]
    assert made["newLessons"] is None or made["newLessons"]["canDecide"] is False
    assert (row_of(world, g, wed).students, row_of(world, g, wed).payroll) == ("wait", "wait")
    assert series_piece(led(world, alia, g, D(2026, 11, 27))) == []                                   # nothing is charged to the students until the decision
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    fixed_today(D(2026, 11, 27))
    states, sheet = pair_states(world)
    assert states[("Аля", "2026-11-18")][0] == "undecided" and states[("Полный", "2026-11-18")][0] == "undecided"
    body = {"month": "2026-11", "teacher_id": str(world.teacher.id), "expected_fingerprint": sheet["source_fingerprint"]}
    r = owner(world).post(f"{API}/org/payroll/sheets", json=body)
    assert r.status_code == 409, r.text
    export("v3_sheet_refused", r.json())
    assert "Сначала решите по новым урокам. Ждут решения: 1" in json.dumps(r.json(), ensure_ascii=False)
    waiting = owner(world).get(f"{API}/org/one-off-decisions").json()
    export("v3_waiting", waiting)
    decide(world, g, wed, students="paid", payroll="include")
    states, sheet = pair_states(world)
    assert states[("Аля", "2026-11-18")][0] == "counted"
    r = owner(world).post(f"{API}/org/payroll/sheets", json={**body, "expected_fingerprint": sheet["source_fingerprint"]})
    assert r.status_code in (200, 201), r.text


# ---------------------------------------------------------------------------------------------------------------- В-4 .. В-9
def test_v4_a_student_who_left_before_the_second_lesson_owes_for_the_first_only(world, fixed_today):
    # hand: «платно»; the lessons 18.11 and 25.11; «Полный» leaves Fri 20.11 (16:30, after the lesson 18.11 was held and marked): the lesson 25.11 is after his stay -> 1 x 100 000.  Alia stays: 2 x 100 000.
    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    leave(world, fixed_today, g, full, D(2026, 11, 20))
    assert [(a, d) for a, d, _ in series_piece(led(world, full, g, D(2026, 11, 27)))] == [(100_000, ["18.11"])]
    assert [(a, d) for a, d, _ in series_piece(led(world, alia, g, D(2026, 11, 27)))] == [(200_000, ["18.11", "25.11"])]


def test_v5_a_cancelled_lesson_of_the_series_drops_out_and_nothing_is_deducted(world, fixed_today):
    # hand: «платно»; the centre cancels Wed 25.11 -> 1 x 100 000 (18.11); no deduction line: the lesson was not in the price of the period (recalculated 0).
    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    fixed_today(D(2026, 11, 24))
    r = owner(world).post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": "2026-11-25", "lessonId": wed, "status": "cancelled", "records": {}, "cancellationReason": "Преподаватель заболел"})
    assert r.status_code == 200, r.text
    after = led(world, full, g, D(2026, 11, 24))
    assert [(a, d) for a, d, _ in series_piece(after)] == [(100_000, ["18.11"])] and after.recalculated == 0
    assert part(after, NOV)[0] == 800_000


def test_v6_a_slot_from_the_next_month_has_no_block_but_a_record_and_is_not_among_the_waiting(world, fixed_today):
    # hand (А-13): the Wednesday 14.11 «со 02.12» is in the composition of December (its agreement is after the record): no new lessons -> no block; the record is made anyway (the decision is for the day the lessons come into a period that does not hold them), the list «ждут решения» does not show it
    g, alia, full = alia_world(world, fixed_today)
    made = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-12-02")
    assert made["newLessons"] is None
    assert row_of(world, g, made["id"]) is not None
    listed = owner(world).get(f"{API}/org/one-off-decisions").json()
    assert [i for i in listed["items"] if i.get("kind") == "series"] == []


def test_v7_a_personal_month_charges_the_four_lessons_of_the_series_and_a_period_after_the_record_has_no_row(world, fixed_today):
    # hand: «свой месяц» 900 000, the period 10.11-09.12 holds 9 lessons: a lesson = 900 000 / 9 = 100 000; the Wednesday added 14.11 «с 18.11»: 18.11, 25.11, 02.12, 09.12 = 4 x 100 000 = 400 000.  A student written down Mon 16.11 (the period from 17.11, after the record) has the Wednesday inside: no row.
    g = stand(world, fixed_today, price=900_000, start="2026-10-01", day=D(2026, 10, 1))
    settings_block(world, billing_anchor="payment_date")
    old = student(world, fixed_today, g, "Старый", D(2026, 11, 10))
    new_ = student(world, fixed_today, g, "Новый", D(2026, 11, 16))
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    old_piece = series_piece(led(world, old, g, D(2026, 11, 14)))
    assert [(a, d) for a, d, _ in old_piece] == [(400_000, ["18.11", "25.11", "2.12", "9.12"])], old_piece
    fixed_today(D(2026, 11, 16))
    assert series_piece(led(world, new_, g, D(2026, 11, 16))) == [] and row_of(world, g, wed) is not None


def test_v8_a_group_without_a_schedule_has_no_block(world, fixed_today):
    # hand: no lesson in the price of any period -> a lesson has no price (M = 0): no pieces, no block
    g = stand(world, fixed_today, slots=[])
    student(world, fixed_today, g, "Ноль", D(2026, 10, 28))
    made = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")
    assert made["newLessons"] is None


def test_v9_a_package_has_no_block(world, fixed_today):
    # hand: a package pays for lessons it holds - there are no «new lessons» of a period: the answer has no block, the lessons are charged as before
    from tests.test_ledger_freeze_b_pg import package_world

    g, s = package_world(world, fixed_today)
    made = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")
    assert made["newLessons"] is None
    assert series_piece(led(world, s, g, D(2026, 11, 14))) == []


# ---------------------------------------------------------------------------------------------------------------- В-10 .. В-15
def test_v10_a_student_inside_the_composition_is_paid_and_the_one_outside_is_not_the_pair_decides(world, fixed_today):
    # hand: the Wednesday 14.11 «с 18.11» stays «free / none».  Alia (11.11) is OUTSIDE the composition of her period -> her pair 25.11 is «не платим» (no_pay); a student written down 20.11 (A-11: the Wednesday is in his price) is an ordinary lesson of his period -> counted.
    g, alia, full = alia_world(world, fixed_today)
    add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")
    late = student(world, fixed_today, g, "Поздний", D(2026, 11, 20))
    paid(world, fixed_today, late, g, 800_000, D(2026, 11, 20))
    from src.models.auth import LessonSeriesDecision as R

    wed = world.db.query(R).filter(R.group_id == g.id).one().lesson_id
    hold(world, fixed_today, g, wed, D(2026, 11, 25), owner(world), [alia, full, late])
    fixed_today(D(2026, 11, 27))
    states, _ = pair_states(world)
    assert states[("Аля", "2026-11-25")][0] == "no_pay" and states[("Поздний", "2026-11-25")][0] == "counted"


def test_v11_a_copy_of_a_moved_or_made_up_lesson_has_the_decision_of_the_lesson_it_stands_for(world, fixed_today):
    # hand: «платно / включить»; the centre cancels Wed 18.11 and appoints a make-up Fri 20.11 15:00 for it.  The pieces: 20.11 (the make-up) + 25.11 = 2 x 100 000 (the cancelled 18.11 drops out).  Held with Alia: the pair of the make-up is paid (counted); the owner turns the payroll to «не включать» -> the SAME pair is no_pay.
    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    fixed_today(D(2026, 11, 17))
    r = owner(world).post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": "2026-11-18", "lessonId": wed, "status": "cancelled", "records": {}, "cancellationReason": "Преподаватель заболел"})
    assert r.status_code == 200, r.text
    r = owner(world).post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2026-11-20", "startTime": "15:00", "endTime": "16:00", "purpose": "makeup", "madeUpLessonId": wed, "madeUpDate": "2026-11-18"})
    assert r.status_code in (200, 201), r.text
    makeup = r.json()["id"]
    assert [(a, d) for a, d, _ in series_piece(led(world, alia, g, D(2026, 11, 18)))] == [(200_000, ["20.11", "25.11"])]
    hold(world, fixed_today, g, makeup, D(2026, 11, 20), owner(world), [alia, full])
    fixed_today(D(2026, 11, 27))
    states, _ = pair_states(world)
    assert states[("Аля", "2026-11-20")] == ("counted", 1), states
    decide(world, g, wed, payroll="none")
    states, _ = pair_states(world)
    assert states[("Аля", "2026-11-20")][0] == "no_pay"


def test_v12_free_to_paid_is_refused_after_the_first_lesson_and_allowed_before_it(world, fixed_today):
    # hand: «free» on 14.11.  Mon 16.11 (before the first lesson Wed 18.11 15:00) «платно» is allowed; back to «бесплатно» is always allowed; Wed 18.11 16:30 (the lesson began) «бесплатно -> платно» is refused, «платно -> бесплатно» is not.
    from tests.money1b_helpers import clock_at

    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")["id"]
    fixed_today(D(2026, 11, 16))
    assert decide(world, g, wed, students="paid")["students"] == "paid"
    assert decide(world, g, wed, students="free")["students"] == "free"
    fixed_today(D(2026, 11, 18))
    with clock_at("16:30"):
        r = decide(world, g, wed, students="paid", expect=409)
        export("v12_refusal", r.json())
        assert r.json()["detail"]["code"] == "SERIES_ONLY_BEFORE_FIRST_LESSON" and "Сделать уроки платными можно только до первого урока" in r.text
        assert row_of(world, g, wed).students == "free"
        assert series_piece(led(world, alia, g, D(2026, 11, 18))) == []


def test_v13_a_student_written_down_after_the_record_with_pay_from_before_it_has_the_series_in_his_price(world, fixed_today):
    # hand (А-12): the Wednesday 14.11 «с 18.11»; a student written down Mon 16.11 with «Оплата с» 01.11: the moment of the record decides (not «Оплата с»): the Wednesday is in his composition - no «new lessons», no row
    g = stand(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    s = student(world, fixed_today, g, "Ретро", D(2026, 11, 16), pay_from="2026-11-01")
    after = led(world, s, g, D(2026, 11, 27))
    assert series_piece(after) == [] and after.lesson_cover(D(2026, 11, 18), wed).outside is False


def test_v14_a_change_to_free_leaves_the_paid_sum_as_the_remainder(world, fixed_today):
    # hand: «платно»: Alia owes 200 000 and pays them (500 000 + 200 000 = 700 000).  The owner changes the series to «бесплатно» (always allowed): the piece is gone, the 200 000 stay on her account as the remainder (advance 200 000); nothing is refunded by itself.
    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    paid(world, fixed_today, alia, g, 200_000, D(2026, 11, 14))
    before = led(world, alia, g, D(2026, 11, 14))
    assert before.debt == 0 and series_piece(before) == [(200_000, ["18.11", "25.11"], 0)] and before.advance == 0
    decide(world, g, wed, students="free")
    after = led(world, alia, g, D(2026, 11, 14))
    assert series_piece(after) == [] and after.debt == 0 and after.advance == 200_000


def test_v15_a_series_that_waits_is_decided_later_the_term_runs_from_the_day_of_the_decision(world, fixed_today):
    # hand: the teacher added it 14.11 (wait); the owner decides «платно» on Fri 20.11 after the lesson 18.11 was held: the lessons that began before the decision are free: only 25.11 = 1 x 100 000; the term from 20.11 (the 5th day counting the 20th: Tue 24.11, as 14.11 -> 18.11 in В-2)
    g, alia, full = alia_world(world, fixed_today)
    teacher = make_client(world, user=world.teacher)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=teacher)["id"]
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    fixed_today(D(2026, 11, 20))
    decide(world, g, wed, students="paid", payroll="include")
    after = led(world, alia, g, D(2026, 11, 20))
    assert [(a, d) for a, d, _ in series_piece(after)] == [(100_000, ["25.11"])]
    name, due, debt, until, overdue = due_of(world, alia, g, D(2026, 11, 20))
    assert (name, due, debt) == ("due", 100_000, 0) and until == D(2026, 11, 24), (name, due, debt, until)


# ---------------------------------------------------------------------------------------------------------------- the money that was handed out, the journal, the roles
def test_v16_the_first_paid_of_a_student_who_has_left_with_a_refund_has_no_check_and_charges_him_nothing_for_what_began_before(world, fixed_today):
    # hand: the teacher added the Wednesday (wait); 18.11 is held; «Полный» (800 000 paid) leaves Fri 20.11: 3, 5, 10, 12, 17, 19 = 6 of 8 = 600 000, refund 200 000.  Sat 21.11 the owner decides «платно»: the lesson 18.11 began BEFORE the decision (free), 25.11 is after his stay ->
    # nothing is charged to him; the decision has NO check of the money handed out any more (G2 п. 7б: the piece does not exist before the moment of its decision, so it cannot make a refund «over the limit») - the answer has no ``issued``, the refund stands, his account is (600 000, 0, 0).  Alia (stays) owes 25.11 only: 1 x 100 000.
    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=make_client(world, user=world.teacher))["id"]
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    leave(world, fixed_today, g, full, D(2026, 11, 20), refund=200_000)
    fixed_today(D(2026, 11, 21))
    probe = decide(world, g, wed, students="paid", payroll="include", dry=True)
    assert "issued" not in probe and row_of(world, g, wed).students == "wait"             # the probe wrote nothing
    done = decide(world, g, wed, students="paid", payroll="include")
    assert done["students"] == "paid" and "issued" not in done
    gone = led(world, full, g, D(2026, 11, 21))
    assert series_piece(gone) == [] and (gone.charged, gone.debt, gone.advance) == (600_000, 0, 0)
    assert [(a, d) for a, d, _ in series_piece(led(world, alia, g, D(2026, 11, 21)))] == [(100_000, ["25.11"])]


def journal_of(w):
    w.db.expire_all()
    return w.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == w.org.id, OrgMoneyAudit.action == "series_decided").order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id).all()


def test_v17_every_decision_is_a_line_of_the_journal_with_who_and_from_what_to_what(world, fixed_today):
    # hand: the owner adds with «платно / включить» (line 1: wait -> paid / include is recorded as the choice at the adding); then «бесплатно» (line 2), then «не включать» (line 3); a repeat of the same choice writes nothing
    from src.auth.payments_income import MONEY_LINE_LABELS

    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    decide(world, g, wed, students="free")
    decide(world, g, wed, payroll="none")
    again = decide(world, g, wed, students="free", payroll="none")
    assert again["changed"] is False
    lines = journal_of(world)
    assert [(x.details["students"]["to"], x.details["payroll"]["to"]) for x in lines] == [("paid", "include"), ("free", "include"), ("free", "none")]
    assert all(x.actor_id == world.owner.id and x.details["actorRole"] == "owner" for x in lines)
    assert lines[1].details["students"] == {"from": "paid", "to": "free"} and MONEY_LINE_LABELS["series_decided"] == "Решение по новым урокам"
    assert lines[0].details["text"].startswith("Новые уроки по расписанию: ") and "5А" not in lines[0].details["text"]          # review П6: the group is the column of the row, the line does not name it a second time


def test_v18_the_roles_owner_admin_with_the_right_admin_without_it_teacher(world, fixed_today):
    # hand: the right to the money = the owner and the administrator with ``admin_can_manage``.  They decide and see the sums.  The administrator WITHOUT the right: 403 MONEY_RIGHT_REQUIRED, no sum in the answer, the choice in the adding is refused too; the teacher of the group adds a series that WAITS and never decides (403)
    g, alia, full = alia_world(world, fixed_today)
    admin = make_client(world, user=world.admin)
    teacher = make_client(world, user=world.teacher)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=teacher)["id"]
    assert row_of(world, g, wed).students == "wait"
    refused = [decide(world, g, wed, students="paid", who=admin, expect=403), decide(world, g, wed, students="paid", who=teacher, expect=403)]
    assert refused[0].json()["detail"]["code"] == "MONEY_RIGHT_REQUIRED"
    assert not any(ch.isdigit() for ch in refused[0].text.replace("403", ""))
    add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", who=teacher, students="paid", expect=403)
    assert row_of(world, g, wed).students == "wait" and journal_of(world) == []
    settings_block(world, admin_can_manage=True)
    done = decide(world, g, wed, students="paid", payroll="include", who=admin)
    assert (done["students"], done["payroll"]) == ("paid", "include")
    (line,) = journal_of(world)
    assert line.actor_id == world.admin.id and line.details["actorRole"] == "admin"


def test_v19_the_payroll_choice_is_refused_in_a_month_a_saved_sheet_has_closed(world, fixed_today):
    # hand: the lesson 18.11 is held «платно / включить» and the sheet of November is saved; «не включать» would change the pay of a closed month -> refused (409 PERIOD_CLOSED); the choice of the STUDENTS side is not affected
    from tests.test_payroll_pg import save

    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    fixed_today(D(2026, 12, 2))
    save(world, SimpleNamespace(label="2026-11"), confirm_open_lessons=True)
    r = decide(world, g, wed, payroll="none", expect=409)
    export("v19_closed", r.json())
    assert row_of(world, g, wed).payroll == "include"


def test_v20_the_statement_names_the_new_lessons_with_the_dates_and_the_price_of_a_lesson(world, fixed_today):
    # hand: «платно»: 2 x 100 000 = 200 000 -> the row of the statement is «Новые уроки», its sub-line «ср 18.11, ср 25.11 · 2 × 100 000»; the receipt of a payment that lands on it says «за новые уроки»
    from tests.test_pay2_api_pg import membership as member

    g, alia, full = alia_world(world, fixed_today)
    add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")
    paid(world, fixed_today, alia, g, 200_000, D(2026, 11, 14))
    st = owner(world).get(f"{API}/org/memberships/{member(world, alia, g).id}/statement")
    assert st.status_code == 200, st.text
    export("v20_statement", st.json())
    (row,) = [r for r in st.json()["rows"] if r["type"] == "charge" and r["title"] == "Новые уроки"]
    assert row["sub"] == "ср 18.11, ср 25.11 · 2 × 100\u00a0000" and row["debit"] == 200_000        # the numbers of the product are written with a no-break space
    assert "Погашено за новые уроки (ср 18.11, ср 25.11)" in json.dumps(st.json(), ensure_ascii=False)
    csv = owner(world).get(f"{API}/org/memberships/{member(world, alia, g).id}/statement/export", params={"format": "csv"})
    assert csv.status_code == 200 and "Новые уроки" in csv.text


def test_v21_the_night_explains_the_move_of_a_closed_calculation_and_of_the_paid_until_by_the_decision_of_the_series(world, fixed_today):
    # hand: «платно»; «Полный» pays 800 000, holds 18.11, leaves 20.11 (a closed calculation: 600 000 + 100 000 of the new lesson = 700 000).  The night 21.11 writes the numbers.  Sun 22.11 the owner changes the series to «бесплатно»: his charge falls to 600 000
    # and the remainder 100 000 is an advance - a move of a closed calculation; it is explained by the line of the journal of the decision: no finding I-7, no finding I-2 for him.
    from src.auth import money_reconcile as mr

    g, alia, full = alia_world(world, fixed_today)
    wed = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")["id"]
    hold(world, fixed_today, g, wed, D(2026, 11, 18), owner(world), [alia, full])
    leave(world, fixed_today, g, full, D(2026, 11, 20))
    fixed_today(D(2026, 11, 21))
    mr.run(world.db, apply=True, only=[world.org.id])
    assert led(world, full, g, D(2026, 11, 21)).charged == 700_000
    fixed_today(D(2026, 11, 22))
    decide(world, g, wed, students="free")
    assert led(world, full, g, D(2026, 11, 22)).charged == 600_000
    out = mr.run(world.db, apply=True, only=[world.org.id])
    assert [i for i in out["items"] if i["invariant"] in ("I-2", "I-7") and i["key"] == f"membership:{membership(world, full, g).id}"] == []
    assert out["items"] == [], out["items"]            # none of the other invariants (the sums of the ledger, the rows of the tables) is hurt by a piece «Новые уроки»

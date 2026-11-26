"""PAYROLL-MONTH B1 / Б4, the crossings (LESSONS 156, 157): the basis against every function that moves its input, the expectation worked out BY HAND in both bases before the call.

World W1 (``payroll_b1_helpers``): the group «Г» Mon / Wed / Fri, the shared month, 450 000, 50 %, divisor 12 -> one student at one lesson = 18 750; nine students, the ninth has not paid; today
Thu 26.11.2026 12:00.  Every test runs twice (a centre of each basis); a number that does not match is not adjusted."""
from decimal import Decimal
from datetime import date, datetime, timedelta

import pytest

from tests.lesson_rules_helpers import marks_of, reconcile, save, set_kind, teacher_cancels
from tests.payroll_b1_helpers import FRI, MON, WED, build, calc, choose, hold, line_of, month_row, ORG, clock, pg_session, needs_pg, client  # noqa: F401
from tests.payf_helpers import D, pay

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]
BASES = ("paid", "held")


def world(pg_session, clock, basis, **kw):
    kw.setdefault("payers", range(8))
    w, g, people, members = build(pg_session, clock, **kw)
    choose(w, basis)
    return w, g, people, members


# ------------------------------------------------------------------------------------------------ a substitute
@pytest.mark.parametrize("basis, estimate, pay_of_b", [
    # the substitute B has 40 % for a group: 450 000 x 40 % / 12 = 15 000 per student.  The ninth student has not paid.  The lesson of Fri 27.11 (tomorrow): the window of the owner says what B would get:
    # paid 8 x 15 000 = 120 000 (the debtor is out), held 9 x 15 000 = 135 000.  After the lesson (27.11 12:00) B has the same sum on his sheet; A has 0 for this lesson.
    ("paid", 120_000, 120_000),
    ("held", 135_000, 135_000),
])
def test_a_substitute_is_paid_by_his_rate_and_the_window_of_the_owner_says_the_same_number(pg_session, clock, basis, estimate, pay_of_b):
    from src.models.auth import PayrollRate

    w, g, people, members = world(pg_session, clock, basis)
    pg_session.add(PayrollRate(org_id=w.org.id, teacher_id=w.B.id, lesson_type="group", percent=Decimal("40"), valid_from=D(2020, 1, 1), created_by=w.owner.id))
    pg_session.commit()
    made = client(w, "A").post(f"{ORG}/substitutions", json={"lessons": [{"groupId": str(g.id), "lessonId": FRI, "lessonDate": "2026-11-27"}], "reasonCode": "sick"})
    assert made.status_code == 201, made.text
    rid = made.json()["created"][0]["id"]
    cands = client(w, "owner").get(f"{ORG}/substitutions/{rid}/candidates").json()["candidates"]
    b = next(c for c in cands if c["teacherId"] == str(w.B.id))
    assert (b["substitutePayEstimate"], b["substitutePayEstimateReason"]) == (estimate, None)
    assert client(w, "owner").post(f"{ORG}/substitutions/{rid}/decide", json={"decision": "substitute", "teacherId": str(w.B.id)}).status_code == 200
    clock.set("2026-11-27 12:00")
    reconcile(w, g, "2026-11-27", FRI, who="B")
    save(w, g, people, "2026-11-27", FRI, who="B", marks=marks_of(people, first_present=9))
    assert calc(w, teacher=w.B)["total_amount"] == pay_of_b
    assert calc(w, teacher=w.A)["total_amount"] == 0


# ------------------------------------------------------------------------------------------------ cancellations
@pytest.mark.parametrize("basis, total", [
    # Mon 16.11 and Wed 18.11 held (nine present); Fri 20.11 is cancelled by the centre, Mon 23.11 is a holiday, Wed 25.11 the teacher cancelled and it WAITS for the owner.  Cancelled lessons pay
    # nothing in either basis.  paid: 2 x 150 000 = 300 000;  held: 2 x 168 750 = 337 500;  one cancellation waits in both.
    ("paid", 300_000),
    ("held", 337_500),
])
def test_cancelled_lessons_pay_nothing_in_either_basis(pg_session, clock, basis, total):
    w, g, people, members = world(pg_session, clock, basis)
    hold(w, g, people, "2026-11-16", MON)
    hold(w, g, people, "2026-11-18", WED)
    for day, lesson in (("2026-11-20", FRI), ("2026-11-23", MON), ("2026-11-25", WED)):
        teacher_cancels(w, g, day, lesson)
    set_kind(w, g, "centre", day="2026-11-20", lesson=FRI)
    set_kind(w, g, "holiday", day="2026-11-23", lesson=MON)
    sheet = calc(w)
    assert sheet["total_amount"] == total and sheet["warnings"]["unconfirmed_cancellations"] == 1
    set_kind(w, g, "centre", day="2026-11-25", lesson=WED)                      # the last one is decided: the sum does not move
    assert calc(w)["total_amount"] == total


# ------------------------------------------------------------------------------------------------ a pause
@pytest.mark.parametrize("basis, total", [
    # Mon 09, Wed 11, Fri 13 held.  Wed 11 the first student is marked «не был» and has a PAUSE 10.11 - 12.11 (put after): the lesson of a paused day is not counted for him.
    # paid: Mon 8 paid x 18 750 = 150 000;  Wed 7 paid (the 2nd .. the 8th) x 18 750 = 131 250;  Fri 150 000 -> 431 250.
    # held: Mon 9 x 18 750 = 168 750;  Wed 8 (the 2nd .. the 9th) = 150 000;  Fri 168 750 -> 487 500.
    ("paid", 431_250),
    ("held", 487_500),
])
def test_a_pause_takes_the_lessons_of_its_days_off_in_either_basis(pg_session, clock, basis, total):
    w, g, people, members = world(pg_session, clock, basis)
    hold(w, g, people, "2026-11-09", MON)
    marks = marks_of(people, first_present=9)
    marks[str(people[0].id)] = "absent"
    hold(w, g, people, "2026-11-11", WED, marks=marks)
    hold(w, g, people, "2026-11-13", FRI)
    r = client(w, "owner").post(f"{ORG}/memberships/{members[0].id}/pauses", json={"first_day": "2026-11-10", "last_day": "2026-11-12"})
    assert r.status_code in (200, 201), r.text
    assert calc(w)["total_amount"] == total


# ------------------------------------------------------------------------------------------------ the price changes inside the month
@pytest.mark.parametrize("basis, total", [
    # the price of 450 000 becomes 480 000 from 16.11; the shared month takes the price of its FIRST day for every lesson of the period (T20): Mon 09 and Mon 23 both 18 750 per student.
    # paid: 2 x 8 x 18 750 = 300 000;  held: 2 x 9 x 18 750 = 337 500
    ("paid", 300_000),
    ("held", 337_500),
])
def test_a_price_change_in_the_middle_of_the_month_does_not_move_the_period(pg_session, clock, basis, total):
    w, g, people, members = world(pg_session, clock, basis)
    hold(w, g, people, "2026-11-09", MON)
    hold(w, g, people, "2026-11-23", MON)
    r = client(w, "owner").put(f"{ORG}/groups/{g.id}/price", json={"amount": 480_000, "valid_from": "2026-11-16"})
    assert r.status_code == 200, r.text
    assert calc(w)["total_amount"] == total


# ------------------------------------------------------------------------------------------------ an additional lesson
@pytest.mark.parametrize("basis", BASES)
def test_an_additional_lesson_waits_for_the_owner_and_then_pays_the_same_in_both_bases(pg_session, clock, basis):
    """Hand: the additional lesson (the teacher A asks, ``money = wait``) of Tue 24.11 15:00, nine present: waiting = 0 in both bases (``undecided`` 9); after the owner's «оплатить» all nine are paid at the
    price of the day (the lesson is free for the students, so nobody is «не оплачено»): 9 x 18 750 = 168 750 in both bases."""
    w, g, people, members = world(pg_session, clock, basis)
    clock.set("2026-11-24 08:00")
    made = client(w, "A").post(f"{ORG}/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": "2026-11-24", "startTime": "15:00", "endTime": "16:00", "purpose": "extra", "money": "wait"})
    assert made.status_code == 201, made.text
    lesson = made.json()["id"]
    clock.set("2026-11-24 17:00")
    reconcile(w, g, "2026-11-24", lesson, who="A")
    save(w, g, people, "2026-11-24", lesson, who="A", marks=marks_of(people, first_present=9))
    clock.set("2026-11-26 12:00")
    sheet = calc(w)
    assert sheet["total_amount"] == 0 and sheet["undecided_total"] == 9
    assert client(w, "owner").post(f"{ORG}/one-off-lessons/{lesson}/money-decision", json={"decision": "pay"}).status_code == 200
    assert calc(w)["total_amount"] == 168_750


# ------------------------------------------------------------------------------------------------ the tick «начислить»
def test_the_tick_for_an_unpaid_student_works_as_before_in_paid_and_is_refused_in_held(pg_session, clock):
    """Hand: paid: 150 000, the owner ticks the ninth student: + 18 750 = 168 750 saved.  held: the tick is refused (409 ``INCLUDE_UNPAID_UNAVAILABLE``), nothing is saved; the sheet without the tick 168 750."""
    for basis, expect in (("paid", 168_750), ("held", None)):
        w, g, people, members = world(pg_session, clock, basis)
        hold(w, g, people, "2026-11-25", WED)
        shown = calc(w)
        body = {"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": shown["source_fingerprint"], "line_overrides": [{"membership_id": str(members[8].id), "include_unpaid": True}]}
        r = client(w, "owner").post(f"{ORG}/payroll/sheets", json=body)
        if expect is None:
            assert r.status_code == 409 and r.json()["detail"]["code"] == "INCLUDE_UNPAID_UNAVAILABLE", r.text
            assert client(w, "owner").get(f"{ORG}/payroll/sheets").json() == []
            body["line_overrides"] = [{"membership_id": str(members[8].id), "include_unpaid": False}]
            r = client(w, "owner").post(f"{ORG}/payroll/sheets", json=body)
            assert r.status_code == 201 and r.json()["total_amount"] == 168_750, r.text
            # the same tick on the SAVED sheet (the patch without a recalculation): refused, the sheet is as it was
            sid = r.json()["id"]
            patched = client(w, "owner").patch(f"{ORG}/payroll/sheets/{sid}", json={"revision": 1, "line_overrides": [{"membership_id": str(members[8].id), "include_unpaid": True}]})
            assert patched.status_code == 409 and patched.json()["detail"]["code"] == "INCLUDE_UNPAID_UNAVAILABLE", patched.text
            assert client(w, "owner").get(f"{ORG}/payroll/sheets/{sid}").json()["revision"] == 1
        else:
            assert r.status_code == 201 and r.json()["total_amount"] == expect, r.text
            assert shown["total_amount"] == 150_000


# ------------------------------------------------------------------------------------------------ the debtor pays (the window of a payment)
@pytest.mark.parametrize("basis", BASES)
def test_the_debtor_pays_the_window_names_a_payroll_line_in_paid_only_and_the_sum_follows_in_paid_only(pg_session, clock, basis):
    """Hand: a draft of November is saved (26.11): paid 150 000 / held 168 750.  The ninth student pays 450 000.  paid: the answer of the payment names the sheet: fresh 168 750, changed by +18 750; held:
    no payroll line at all, the sheet is as it was and the fresh total is the same 168 750 (the payment is not an input of the payroll)."""
    w, g, people, members = world(pg_session, clock, basis)
    hold(w, g, people, "2026-11-25", WED)
    shown = calc(w)
    saved = client(w, "owner").post(f"{ORG}/payroll/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": shown["source_fingerprint"]})
    assert saved.status_code == 201 and saved.json()["total_amount"] == (150_000 if basis == "paid" else 168_750), saved.text
    r = client(w, "owner").post(f"{ORG}/memberships/{members[8].id}/payments", json={"amount": 450_000, "paid_on": "2026-11-26", "method": "cash"})
    assert r.status_code == 201, r.text
    lines = r.json()["money_effects"]["payroll"]
    if basis == "paid":
        assert [(x["freshBefore"], x["freshAfter"], x["changedBy"]) for x in lines] == [(150_000, 168_750, 18_750)]
    else:
        assert lines == []
        assert "зарплат" not in r.json()["money_effects"]["text"].lower()
    assert calc(w)["total_amount"] == 168_750
    sid = saved.json()["id"]
    got = client(w, "owner").get(f"{ORG}/payroll/sheets/{sid}").json()
    assert got["total_amount"] == (150_000 if basis == "paid" else 168_750) and got["stale"] is (basis == "paid")


# ------------------------------------------------------------------------------------------------ a closed month and a late payment
@pytest.mark.parametrize("basis", BASES)
def test_a_late_payment_after_the_month_is_closed(pg_session, clock, basis):
    """Hand: Wed 25.11 held (nine present); on 02.12 the owner saves November (it CLOSES: the open lessons are confirmed): paid 150 000 / held 168 750.  On 03.12 the ninth pays.
    paid: the fresh total 168 750 (+ 18 750): ``changed-months`` names November (1 teacher), the night check finds a drift of + 18 750.  held: the fresh total stays 168 750, ``changed-months`` is empty,
    the night check finds nothing; the saved sheet is not ``stale``."""
    from src.auth import money_reconcile as mr

    w, g, people, members = world(pg_session, clock, basis)
    hold(w, g, people, "2026-11-25", WED)
    clock.set("2026-12-02 12:00")
    shown = calc(w)
    r = client(w, "owner").post(f"{ORG}/payroll/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": shown["source_fingerprint"], "confirm_open_lessons": True})
    assert r.status_code == 201 and r.json()["total_amount"] == (150_000 if basis == "paid" else 168_750), r.text
    sid = r.json()["id"]
    clock.set("2026-12-03 12:00")
    p = client(w, "owner").post(f"{ORG}/memberships/{members[8].id}/payments", json={"amount": 450_000, "paid_on": "2026-12-03", "method": "cash"})
    assert p.status_code == 201, p.text
    assert calc(w)["total_amount"] == 168_750
    items = client(w, "owner").get(f"{ORG}/payroll/changed-months").json()["items"]
    assert items == ([{"month": "2026-11", "teachers": 1}] if basis == "paid" else [])
    found = [f for f in mr.reconcile_org(w.db, w.org.id, today=date(2026, 12, 3), snapshots=[]) if f.invariant == "I-3" and f.subject_id == sid]
    if basis == "paid":
        assert len(found) == 1
    else:
        assert found == []
    assert client(w, "owner").get(f"{ORG}/payroll/sheets/{sid}").json()["stale"] is (basis == "paid")


# ------------------------------------------------------------------------------------------------ a student leaves / is moved in the middle of the month
def invariant_one(paid_sheet: dict, held_sheet: dict, per_lesson: int = 18_750):
    """Invariant 1 of the analysis: ``held`` >= ``paid`` on the same data, and the difference is the cost of the unpaid attendances of the ``paid`` sheet: every one of them is a lesson of 450 000 x 50 % / 12."""
    unpaid = paid_sheet["unpaid_total"]
    assert held_sheet["total_amount"] - paid_sheet["total_amount"] == unpaid * per_lesson, (paid_sheet["total_amount"], held_sheet["total_amount"], unpaid)
    assert held_sheet["counted_total"] == paid_sheet["counted_total"] + unpaid and held_sheet["unpaid_total"] == 0
    return unpaid


def test_a_student_who_leaves_in_the_middle_of_the_month_lessons_before_the_leaving_are_paid_in_both_bases(pg_session, clock):
    """Hand: Mon 09.11 held with nine (the first student still in the group), on 10.11 the first student leaves (he has paid; nothing to settle), Wed 11.11 held with the other eight.  held: 9 x 18 750 =
    168 750 + 8 x 18 750 = 150 000 -> 318 750.  paid: the debtor (the ninth) is out of both lessons: Mon 8 x 18 750 = 150 000 + Wed 7 x 18 750 = 131 250 -> 281 250 (two unpaid attendances: 2 x 18 750 = 37 500 less)."""
    sheets = {}
    for basis in BASES:
        w, g, people, members = world(pg_session, clock, basis)
        clock.set("2026-11-09 12:00")
        hold(w, g, people, "2026-11-09", MON)
        clock.set("2026-11-10 12:00")
        preview = client(w, "owner").get(f"{ORG}/groups/{g.id}/students/{people[0].id}/leave-preview")
        assert preview.status_code == 200, preview.text
        left = client(w, "owner").post(f"{ORG}/groups/{g.id}/students/{people[0].id}/leave", json={"settle": []})
        assert left.status_code == 200, left.text
        clock.set("2026-11-11 12:00")
        hold(w, g, people, "2026-11-11", WED, marks=marks_of(people[1:], first_present=8))
        clock.set("2026-11-26 12:00")
        sheets[basis] = calc(w)
    assert (sheets["paid"]["total_amount"], sheets["held"]["total_amount"]) == (281_250, 318_750)
    assert invariant_one(sheets["paid"], sheets["held"]) == 2


def test_a_student_moved_to_another_group_in_the_middle_of_the_month(pg_session, clock):
    """Hand: the second group (Tue / Thu 10:00, 450 000, the same teacher).  Mon 09.11 «Г» with nine; on 10.11 the first student is MOVED to the second group; Wed 11.11 «Г» with the other eight; Tue 17.11 the
    second group with the moved student alone.  held: 9 x 18 750 = 168 750 + 8 x 18 750 = 150 000 + 1 x 18 750 = 18 750 -> 337 500 (the payment does not matter).  paid: whatever the account of the moved
    student says, the difference to ``held`` is the cost of the unpaid attendances (invariant 1), and the debtor is unpaid at least twice (Mon and Wed)."""
    from tests.ops_helpers import new_group, new_slot
    from tests.pg_world import give_group_price

    sheets = {}
    for basis in BASES:
        w, g, people, members = world(pg_session, clock, basis)
        g2 = new_group(pg_session, w.org, w.ids, "G2", "Вторая", w.A, [new_slot("lesson-tue", 2, "10:00", "11:30", "2026-01-01"), new_slot("lesson-thu", 4, "10:00", "11:30", "2026-01-01")])
        give_group_price(pg_session, g2, 450_000, valid_from=D(2026, 1, 1))
        pg_session.commit()
        clock.set("2026-11-09 12:00")
        hold(w, g, people, "2026-11-09", MON)
        clock.set("2026-11-10 12:00")
        moved = client(w, "owner").post(f"{ORG}/groups/{g2.id}/students/{people[0].id}", params={"mode": "transfer"}, json={"from_group_id": str(g.id)})
        assert moved.status_code in (200, 201), moved.text
        clock.set("2026-11-11 12:00")
        hold(w, g, people, "2026-11-11", WED, marks=marks_of(people[1:], first_present=8))
        clock.set("2026-11-17 12:00")
        hold(w, g2, [people[0]], "2026-11-17", "lesson-tue")
        clock.set("2026-11-26 12:00")
        sheets[basis] = calc(w)
    assert sheets["held"]["total_amount"] == 337_500
    assert invariant_one(sheets["paid"], sheets["held"]) >= 2


# ------------------------------------------------------------------------------------------------ the money of a student is taken back (the window of a void / a refund)
@pytest.mark.parametrize("basis", BASES)
def test_the_payment_of_a_student_is_cancelled_the_window_names_the_payroll_in_paid_only(pg_session, clock, basis):
    """Hand: Wed 25.11 held with nine, a draft of November saved: paid 8 x 18 750 = 150 000 / held 9 x 18 750 = 168 750.  The owner cancels the payment of the FIRST student (a human road: the window first -
    ``dry_run`` - then the real one).  paid: his lesson is not covered any more: fresh 131 250, the window names the sheet (changed by - 18 750).  held: nothing moves: no payroll line in the window, the fresh
    total is 168 750, the sentence does not speak about a salary."""
    from src.models.auth import StudentPayment

    w, g, people, members = world(pg_session, clock, basis)
    hold(w, g, people, "2026-11-25", WED)
    shown = calc(w)
    saved = client(w, "owner").post(f"{ORG}/payroll/sheets", json={"month": "2026-11", "teacher_id": str(w.A.id), "expected_fingerprint": shown["source_fingerprint"]})
    assert saved.status_code == 201 and saved.json()["total_amount"] == (150_000 if basis == "paid" else 168_750), saved.text
    payment = pg_session.query(StudentPayment).filter_by(membership_id=members[0].id).one()
    url = f"{ORG}/payments/{payment.id}/void"
    preview = client(w, "owner").post(url, params={"dry_run": "true"}, json={"reason": "Внесено по ошибке"})
    assert preview.status_code == 200, preview.text
    real = client(w, "owner").post(url, json={"reason": "Внесено по ошибке"})
    assert real.status_code == 200, real.text
    for answer in (preview.json(), real.json()):
        lines = answer["money_effects"]["payroll"]
        if basis == "paid":
            assert [(x["freshBefore"], x["freshAfter"], x["changedBy"]) for x in lines] == [(150_000, 131_250, -18_750)]
        else:
            assert lines == [] and "зарплат" not in answer["money_effects"]["text"].lower()
    assert calc(w)["total_amount"] == (131_250 if basis == "paid" else 168_750)

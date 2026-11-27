"""PAYROLL-MONTH B1 / Б9.7: the tests that the release B1 needs, in BOTH bases, the expectation worked out BY HAND in the comment before the call (a number that does not match is not adjusted - the
test stops).  Every action goes through the roads of the product (the screens' routes), nothing is written into the database by the test (LESSONS 135).

World W1 (``payroll_b1_helpers``): the group «Г» Mon / Wed / Fri, 450 000, the rate 50 %, the divisor 12: one student at one lesson = 450 000 x 50 % / 12 = 18 750.  Eight students (0..7) paid
on 01.11, the ninth (``people[8]``) has not.  Today Thu 26.11.2026 12:00."""
from datetime import date

import pytest

from tests.lesson_rules_helpers import marks_of, reconcile, save
from tests.payroll_b1_helpers import FRI, MON, WED, build, calc, choose, hold, save_sheet, ORG, clock, pg_session, needs_pg, client  # noqa: F401

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]
BASES = ("paid", "held")


def world(pg_session, clock, basis, **kw):
    kw.setdefault("payers", range(8))
    w, g, people, members = build(pg_session, clock, **kw)
    choose(w, basis)
    return w, g, people, members


def pay_by_road(w, member, amount: int, day: str):
    """The cashier takes the money: ``POST /memberships/{id}/payments`` (the same road as the screen)."""
    r = client(w, "owner").post(f"{ORG}/memberships/{member.id}/payments", json={"amount": amount, "paid_on": day, "method": "cash"})
    assert r.status_code == 201, r.text
    return r.json()


def total(w, month="2026-11") -> int:
    return calc(w, month)["total_amount"]


# ------------------------------------------------------------------------------------------------ the money goes back to the student
@pytest.mark.parametrize("basis, saved_total", [("paid", 150_000), ("held", 168_750)])
def test_a_refund_after_the_month_is_saved_does_not_move_the_sum_and_the_window_names_no_salary(pg_session, clock, basis, saved_total):
    """Hand: Wed 25.11 held, nine present, the draft of November saved: paid 8 x 18 750 = 150 000 / held 9 x 18 750 = 168 750.  The first student (paid) puts 450 000 more on his account (December in
    advance: nothing of it covers a lesson of November) and gets all 450 000 back.  The refund takes only the advance, so no lesson of November changes: both sums stay as they were, the sheet is not
    ``stale``, the window of the refund has no payroll line and the sentence does not speak of a salary."""
    w, g, people, members = world(pg_session, clock, basis)
    hold(w, g, people, "2026-11-25", WED)
    sheet = save_sheet(w).json()
    assert sheet["total_amount"] == saved_total
    pay_by_road(w, members[0], 450_000, "2026-11-26")
    r = client(w, "owner").post(f"{ORG}/memberships/{members[0].id}/refunds", json={"amount": 450_000, "method": "cash", "reason": "ученик ушёл"})
    assert r.status_code == 201, r.text
    effects = r.json().get("money_effects") or {}
    assert (effects.get("payroll") or []) == [] and "зарплат" not in (effects.get("text") or "").lower()
    assert total(w) == saved_total
    got = client(w, "owner").get(f"{ORG}/payroll/sheets/{sheet['id']}").json()
    assert got["total_amount"] == saved_total and got["stale"] is False


# ------------------------------------------------------------------------------------------------ an archive in the middle of the month
@pytest.mark.parametrize("basis, expected", [("paid", 281_250), ("held", 318_750)])
def test_a_student_archived_in_the_middle_of_the_month_the_lessons_before_it_are_paid(pg_session, clock, basis, expected):
    """Hand: Mon 09.11 held with nine; on 10.11 the owner ARCHIVES the first student (he has paid, nothing to settle); Wed 11.11 held with the other eight.  held: 9 x 18 750 + 8 x 18 750 = 168 750 +
    150 000 = 318 750.  paid: the debtor is out of both lessons: 8 x 18 750 + 7 x 18 750 = 150 000 + 131 250 = 281 250 (the same numbers as a student who leaves the group)."""
    w, g, people, members = world(pg_session, clock, basis)
    clock.set("2026-11-09 12:00")
    hold(w, g, people, "2026-11-09", MON)
    clock.set("2026-11-10 12:00")
    r = client(w, "owner").post(f"/api/v1/auth/org/students/{people[0].id}/archive", json={"reason": "Переехал"})
    assert r.status_code == 200, r.text
    clock.set("2026-11-11 12:00")
    hold(w, g, people, "2026-11-11", WED, marks=marks_of(people[1:], first_present=8))
    clock.set("2026-11-26 12:00")
    assert total(w) == expected


def leave_and_settle(w, g, person):
    """The owner takes a student out of the group as the screen does: the preview first, then the leaving with what the preview offered (an advance is refunded in cash)."""
    owner = client(w, "owner")
    preview = owner.get(f"{ORG}/groups/{g.id}/students/{person.id}/leave-preview").json()
    items = []
    for m in preview["memberships"]:
        money = m["money"]
        assert money["unpaid"] == 0, "a debt would need a forgiveness (it would pay the lessons of the paid basis): the world has none"
        base = {"membership_id": m["membership_id"], "expected_as_of": preview["as_of"], "expected_advance": money["advance"], "expected_unpaid": 0, "expected_refundable": money["refundable"]}
        items.append({**base, "action": "refund", "method": "cash", "reason": "Группа закрыта"} if money["refundable"] else {**base, "action": "keep"})
    left = owner.post(f"{ORG}/groups/{g.id}/students/{person.id}/leave", json={"settle": items})
    assert left.status_code == 200, left.text


@pytest.mark.parametrize("basis, expected", [("paid", 337_500), ("held", 337_500)])
def test_a_group_archived_in_the_middle_of_the_month_the_lessons_before_it_are_paid(pg_session, clock, basis, expected):
    """Hand: all nine students have paid (a debtor would have to be forgiven before the archive, and a forgiveness pays his lessons - another test).  Mon 09.11 and Wed 11.11 held with nine each; on 12.11
    the students leave the group (the product asks for it; the advance of each is refunded) and the administrator archives it (the lessons that were not held are cancelled).  Both bases: 2 x 9 x
    18 750 = 337 500.  What was held before the archive stays paid and the archive moves nothing."""
    w, g, people, members = world(pg_session, clock, basis, payers=None)
    clock.set("2026-11-09 12:00")
    hold(w, g, people, "2026-11-09", MON)
    clock.set("2026-11-11 12:00")
    hold(w, g, people, "2026-11-11", WED)
    clock.set("2026-11-12 12:00")
    blocked = client(w, "admin").post(f"/api/v1/auth/org/groups/{g.id}/archive", json={"missedLessonsAction": "cancel", "reason": "Закрыта"})
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "GROUP_ARCHIVE_BLOCKED"          # the product asks first to take the students out
    for person in people:
        leave_and_settle(w, g, person)
    r = client(w, "admin").post(f"/api/v1/auth/org/groups/{g.id}/archive", json={"missedLessonsAction": "cancel", "reason": "Закрыта"})
    assert r.status_code == 200, r.text
    clock.set("2026-11-26 12:00")
    assert total(w) == expected


# ------------------------------------------------------------------------------------------------ the basis changes there and back
def test_the_basis_paid_then_held_then_paid_each_month_by_its_own_and_the_advance_crosses_the_border(pg_session, clock):
    """Hand.  Nov: ``paid`` (first choice); Wed 25.11 held, nine present: 8 x 18 750 = 150 000; the sheet is saved, the owner pays 200 000 (an advance of 50 000: balance -50 000).  The owner asks
    ``held`` (from December): Dec ``held``; the eight payers pay December on 01.12, Wed 02.12 held, nine present: 9 x 18 750 = 168 750 (the debtor counts); the sheet of December is saved: the earlier
    advance 50 000 is used (November was saved again on 02.12, after its end: it is closed, so it hands the advance on) - target 168 750 - 50 000 = 118 750, nothing paid yet, balance 118 750.  On 02.12 the owner asks ``paid`` again (from January): Nov and Dec do not move (150 000 and
    168 750), January is ``paid``: the eight pay on 01.01, Mon 04.01.2027 held, nine present: 8 x 18 750 = 150 000 (the debtor is out).  The advance of November in the sheet of December is still 50 000."""
    w, g, people, members = build(pg_session, clock, payers=range(8))
    choose(w, "paid")
    hold(w, g, people, "2026-11-25", WED)
    nov = save_sheet(w, "2026-11").json()
    assert nov["total_amount"] == 150_000 and nov["pay_basis"] == "paid"
    body = {"amount": 200_000, "paid_on": "2026-11-26", "method": "cash"}
    window = client(w, "owner").post(f"{ORG}/payroll/sheets/{nov['id']}/payouts", json=body)           # the window first: «больше остатка на 50 000»
    assert window.status_code == 409 and window.json()["detail"]["code"] == "OVERPAY_CONFIRM_REQUIRED" and window.json()["detail"]["overpay"] == 50_000, window.text
    r = client(w, "owner").post(f"{ORG}/payroll/sheets/{nov['id']}/payouts", json={**body, "confirm_overpay": True, "overpay": 50_000})
    assert r.status_code == 201, r.text
    assert client(w, "owner").get(f"{ORG}/payroll/sheets/{nov['id']}").json()["payout"]["balance"] == -50_000
    assert choose(w, "held")["pending"]["from_month"] == "2026-12"
    clock.set("2026-12-01 12:00")
    for m in members[:8]:
        pay_by_road(w, m, 450_000, "2026-12-01")
    clock.set("2026-12-02 12:00")
    closed = save_sheet(w, "2026-11")                                   # November is saved again AFTER its end: it closes (an open month hands no advance on)
    assert closed.status_code == 201 and closed.json()["total_amount"] == 150_000, closed.text
    hold(w, g, people, "2026-12-02", WED)
    dec = save_sheet(w, "2026-12").json()
    assert (dec["total_amount"], dec["pay_basis"]) == (168_750, "held")
    state = client(w, "owner").get(f"{ORG}/payroll/sheets/{dec['id']}").json()["payout"]
    assert (state["target"], state["paid"], state["balance"], state["carry_used"]) == (118_750, 0, 118_750, 50_000)
    assert choose(w, "paid")["pending"]["from_month"] == "2027-01"
    assert (total(w, "2026-11"), total(w, "2026-12")) == (150_000, 168_750)
    assert (calc(w, "2026-11")["pay_basis"], calc(w, "2026-12")["pay_basis"]) == ("paid", "held")
    clock.set("2027-01-04 12:00")
    for m in members[:8]:
        pay_by_road(w, m, 450_000, "2027-01-01")
    hold(w, g, people, "2027-01-04", MON)
    jan = calc(w, "2027-01")
    assert (jan["pay_basis"], jan["total_amount"]) == ("paid", 150_000)
    assert (calc(w, "2026-12")["pay_basis"], total(w, "2026-12")) == ("held", 168_750)
    state = client(w, "owner").get(f"{ORG}/payroll/sheets/{dec['id']}").json()["payout"]
    assert (state["target"], state["carry_used"]) == (118_750, 50_000)


# ------------------------------------------------------------------------------------------------ a price changed backwards into a month that has a saved sheet
@pytest.mark.parametrize("basis, saved_total", [("paid", 150_000), ("held", 168_750)])
def test_a_price_changed_backwards_into_a_saved_month_is_refused_as_before(pg_session, clock, basis, saved_total):
    """Hand: Wed 25.11 held, the draft of November saved (paid 150 000 / held 168 750).  The owner sets the price 500 000 from 01.11 (backwards, the students have paid for November): the refusal that
    was before the pack - 409 ``PRICE_BACKDATE_WITH_PAYMENTS`` in BOTH bases; nothing moves: the price is 450 000, the sheet is as saved and not ``stale``, the fresh total is the saved one."""
    w, g, people, members = world(pg_session, clock, basis)
    hold(w, g, people, "2026-11-25", WED)
    sheet = save_sheet(w).json()
    assert sheet["total_amount"] == saved_total
    r = client(w, "owner").put(f"{ORG}/groups/{g.id}/price", json={"amount": 500_000, "valid_from": "2026-11-01", "confirm_unusual": True})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PRICE_BACKDATE_WITH_PAYMENTS", r.text
    got = client(w, "owner").get(f"{ORG}/payroll/sheets/{sheet['id']}").json()
    assert got["total_amount"] == saved_total and got["stale"] is False and total(w) == saved_total


# ------------------------------------------------------------------------------------------------ the debtor pays late, the other modes of the period
@pytest.mark.parametrize("basis, before, after", [("paid", 0, 75_000), ("held", 75_000, 75_000)])
def test_packages_the_late_payment_of_a_debtor_moves_paid_and_never_held(pg_session, clock, basis, before, after):
    """Hand: packages of 8 lessons at 400 000, 50 %: one lesson = 400 000 x 50 % / 8 = 25 000.  One student who has not paid; three lessons held (02.11, 04.11, 06.11).  Before the payment: paid 0 (all
    three are «не оплачено»), held 3 x 25 000 = 75 000.  He pays the package on 26.11: paid 3 x 25 000 = 75 000, held 75 000 - the same as before."""
    w, g, people, members = build(pg_session, clock, students=1, price=400_000, payers=[], block={"period_mode": "lessons", "lessons_per_payment": 8})
    choose(w, basis)
    for day, lesson in (("2026-11-02", MON), ("2026-11-04", WED), ("2026-11-06", FRI)):
        hold(w, g, people, day, lesson)
    assert total(w) == before
    pay_by_road(w, members[0], 400_000, "2026-11-26")
    assert total(w) == after


@pytest.mark.parametrize("basis, before, after", [("paid", 0, 18_750), ("held", 18_750, 18_750)])
def test_a_personal_period_the_late_payment_of_a_debtor_moves_paid_and_never_held(pg_session, clock, basis, before, after):
    """Hand: the student of his own day came on 10.11 (his period 10.11 - 09.12, 450 000), has not paid; Fri 13.11 held: 450 000 x 50 % / 12 = 18 750.  Before the payment: paid 0, held 18 750.  He pays
    450 000 on 26.11: paid 18 750, held 18 750."""
    from datetime import datetime

    w, g, people, members = build(pg_session, clock, students=1, payers=[], block={"billing_anchor": "payment_date"})
    people[0].created_at = datetime(2026, 11, 10, 6, 0)
    members[0].joined_at = datetime(2026, 11, 10, 6, 0)
    w.db.commit()
    choose(w, basis)
    hold(w, g, people, "2026-11-13", FRI)
    assert total(w) == before
    pay_by_road(w, members[0], 450_000, "2026-11-26")
    assert total(w) == after


# ------------------------------------------------------------------------------------------------ an excuse that the owner approved
@pytest.mark.parametrize("basis, expected", [("paid", 131_250), ("held", 150_000)])
def test_an_approved_excuse_is_not_paid_in_either_basis(pg_session, clock, basis, expected):
    """Hand: Wed 25.11, the first student (he paid) is «уважительная», the other eight are present; the owner approves the excuse.  The lesson of the excused student is not paid and not waiting (it is
    out of the sum in both bases).  paid: the seven payers who came, 7 x 18 750 = 131 250 (the debtor is out); held: the eight who came, 8 x 18 750 = 150 000."""
    from src.models.auth import AttendanceExcuse

    w, g, people, members = world(pg_session, clock, basis)
    reconcile(w, g, "2026-11-25", WED, who="owner")
    marks = marks_of(people, mark="present")
    marks[str(people[0].id)] = "excused"
    save(w, g, people, "2026-11-25", WED, who="owner", status="in_progress", marks=marks, excuseReasons={str(people[0].id): "Болел"})
    w.db.expire_all()
    excuse = w.db.query(AttendanceExcuse).filter_by(student_id=people[0].id).one()
    r = client(w, "owner").post(f"/api/v1/auth/org/attendance/excuses/{excuse.id}/review", json={"decision": "confirmed"})
    assert r.status_code == 200, r.text
    save(w, g, people, "2026-11-25", WED, who="owner", status="completed", marks=marks, excuseReasons={str(people[0].id): "Болел"})
    sheet = calc(w)
    assert (sheet["total_amount"], sheet["pending_excused_total"]) == (expected, 0)
    assert line_amount(sheet, people[0]) == 0


def line_amount(sheet, student) -> int:
    return next((x["amount"] for x in sheet["lines"] if x["student_id"] == str(student.id)), 0)


# ------------------------------------------------------------------------------------------------ pinned: what a change backwards does today (changes in the release B2)
@pytest.mark.parametrize("basis, saved_total, fresh_total", [("paid", 150_000, 180_000), ("held", 168_750, 202_500)])
def test_pinned_a_divisor_set_backwards_moves_the_fresh_sum_and_leaves_the_saved_sheet_stale_changes_in_b2(pg_session, clock, basis, saved_total, fresh_total):
    """PINS THE PRESENT BEHAVIOUR, changes in B2 (the saved sheet is to be kept by the owner's word).  Hand: Wed 25.11 held, the draft saved: paid 150 000 / held 168 750.  The divisor 10 from November
    (backwards): one lesson of one student = 450 000 x 50 % / 10 = 22 500.  The fresh sum: paid 8 x 22 500 = 180 000, held 9 x 22 500 = 202 500; the saved sheet stays as saved and is ``stale``."""
    w, g, people, members = world(pg_session, clock, basis)
    hold(w, g, people, "2026-11-25", WED)
    sheet = save_sheet(w).json()
    assert sheet["total_amount"] == saved_total
    r = client(w, "owner").put(f"{ORG}/payroll/settings", json={"divisor": 10, "valid_from": "2026-11"})
    assert r.status_code == 200, r.text
    got = client(w, "owner").get(f"{ORG}/payroll/sheets/{sheet['id']}").json()
    assert got["total_amount"] == saved_total and got["stale"] is True and total(w) == fresh_total


@pytest.mark.parametrize("basis, saved_total", [("paid", 150_000), ("held", 168_750)])
def test_pinned_a_pause_cannot_be_put_backwards_over_a_lesson_the_student_attended(pg_session, clock, basis, saved_total):
    """PINS THE PRESENT BEHAVIOUR.  Hand: Wed 25.11 held, nine present, the draft saved: paid 150 000 / held 168 750.  A pause on 25.11 for a student who was at that lesson is REFUSED (409
    ``PAUSE_OVERLAPS_ATTENDED``, the date is named) in both bases - so a pause cannot take a held lesson out of a saved month; nothing moves: the sheet is not ``stale``, the fresh sum is the saved one."""
    w, g, people, members = world(pg_session, clock, basis)
    hold(w, g, people, "2026-11-25", WED)
    sheet = save_sheet(w).json()
    assert sheet["total_amount"] == saved_total
    r = client(w, "owner").post(f"{ORG}/memberships/{members[0].id}/pauses", json={"first_day": "2026-11-25", "last_day": "2026-11-25"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "PAUSE_OVERLAPS_ATTENDED" and r.json()["detail"]["dates"] == ["2026-11-25"], r.text
    got = client(w, "owner").get(f"{ORG}/payroll/sheets/{sheet['id']}").json()
    assert got["total_amount"] == saved_total and got["stale"] is False and total(w) == saved_total

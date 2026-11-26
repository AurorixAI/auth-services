"""PAYROLL-MONTH B1 / Б4: the basis «за все проведённые уроки» (``held``) against «за оплаченные уроки» (``paid``): ONE rule changes - a lesson of a student who has not paid counts like any other.  The price and
the divisor come from the account (the period / the package that carries the lesson), the payment is not needed for them.  The expectation is worked out BY HAND in the comment before the call; a
number that does not match is not adjusted - the test stops.

World W1 (``payroll_b1_helpers``): the group «Г» Mon / Wed / Fri, the shared month, 450 000, the rate 50 %, the divisor 12: one student at one lesson = 450 000 x 50 % / 12 = 18 750.
The student number nine (``people[8]``) has not paid."""
import pytest

from tests.payroll_b1_helpers import FRI, MON, WED, build, calc, choose, hold, line_of, month_row, warning_codes, clock, pg_session, needs_pg, client, ORG  # noqa: F401

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]


@pytest.mark.parametrize("basis, total, counted, unpaid", [
    # one lesson, nine present, the ninth has not paid.  paid: 8 x 18 750 = 150 000 (the debtor is «не оплачено»: counted 8, unpaid 1);  held: 9 x 18 750 = 168 750 (counted 9, unpaid 0)
    ("paid", 150_000, 8, 1),
    ("held", 168_750, 9, 0),
])
def test_w1_one_debtor_the_lesson_in_both_bases(pg_session, clock, basis, total, counted, unpaid):
    w, g, people, members = build(pg_session, clock, payers=range(8))
    choose(w, basis)
    hold(w, g, people, "2026-11-25", WED)
    sheet = calc(w)
    assert (sheet["total_amount"], sheet["counted_total"], sheet["unpaid_total"]) == (total, counted, unpaid), sheet["total_amount"]
    debtor = line_of(sheet, people[8])
    assert debtor["amount"] == (0 if basis == "paid" else 18_750)
    assert (debtor["counted"], debtor["unpaid"]) == ((0, 1) if basis == "paid" else (1, 0))
    assert [m["state"] for m in debtor["marks"]] == (["unpaid"] if basis == "paid" else ["counted"])
    assert ("UNPAID_LESSONS" in warning_codes(debtor)) == (basis == "paid")
    assert (sheet["warnings"]["unpaid"], sheet["warnings"]["unpaid_students"]) == ((1, 1) if basis == "paid" else (0, 0))
    row = month_row(w)
    assert (row["warnings"]["unpaid"], row["warnings"]["unpaid_students"]) == ((1, 1) if basis == "paid" else (0, 0))
    assert all(x["amount"] == 18_750 for x in sheet["lines"] if x["student_id"] != str(people[8].id))


def test_nobody_in_debt_the_two_bases_are_equal(pg_session, clock):
    """Hand: everybody paid: 9 x 18 750 = 168 750 in both bases (the second centre is the twin)."""
    totals = []
    for basis in ("paid", "held"):
        w, g, people, members = build(pg_session, clock)
        choose(w, basis)
        hold(w, g, people, "2026-11-25", WED)
        totals.append(calc(w)["total_amount"])
    assert totals == [168_750, 168_750]


@pytest.mark.parametrize("basis", ["paid", "held"])
def test_an_individual_lesson_500000_at_60_percent_is_25000_in_both(pg_session, clock, basis):
    """Hand: individual lesson, price 500 000, the rate 60 %, divisor 12: 500 000 x 60 % / 12 = 25 000; the student paid: the same in both bases."""
    w, g, people, members = build(pg_session, clock, students=1, price=500_000, percent="60", rate_type="individual")
    r = client(w, "owner").put(f"{ORG}/groups/{g.id}/lesson-type", json={"lesson_type": "individual", "valid_from": "2026-11-01"})
    assert r.status_code == 200, r.text
    choose(w, basis)
    hold(w, g, people, "2026-11-25", WED)
    assert calc(w)["total_amount"] == 25_000


@pytest.mark.parametrize("basis, total", [
    # packages of 8 lessons, the package costs 400 000, 50 %: one lesson = 400 000 x 50 % / 8 = 25 000.  Nobody paid, TEN lessons held (Mon / Wed / Fri 02.11 .. 23.11 = 10):
    # paid: every lesson is «не оплачено» = 0;   held: 10 x 25 000 = 250 000 (the ninth and the tenth are in the next package, the price of the package is the price of its first lesson: the same 400 000)
    ("paid", 0),
    ("held", 250_000),
])
def test_packages_a_student_without_a_payment_ten_lessons(pg_session, clock, basis, total):
    w, g, people, members = build(pg_session, clock, students=1, price=400_000, payers=[], block={"period_mode": "lessons", "lessons_per_payment": 8})
    choose(w, basis)
    for day, lesson in (("2026-11-02", MON), ("2026-11-04", WED), ("2026-11-06", FRI), ("2026-11-09", MON), ("2026-11-11", WED), ("2026-11-13", FRI), ("2026-11-16", MON), ("2026-11-18", WED),
                        ("2026-11-20", FRI), ("2026-11-23", MON)):
        hold(w, g, people, day, lesson)
    sheet = calc(w)
    assert sheet["total_amount"] == total, [(m["date"] if "date" in m else m["lesson_id"], m["state"], m.get("divisor"), m.get("price")) for m in sheet["lines"][0]["marks"]]


@pytest.mark.parametrize("basis, total", [
    # packages of 8, 400 000, 50 %, NINE lessons held, one package (8 lessons) paid: paid = 8 x 25 000 = 200 000 (the ninth is in the next package, not paid);  held = 9 x 25 000 = 225 000
    ("paid", 200_000),
    ("held", 225_000),
])
def test_packages_nine_lessons_one_package_paid(pg_session, clock, basis, total):
    w, g, people, members = build(pg_session, clock, students=1, price=400_000, payers=[0], block={"period_mode": "lessons", "lessons_per_payment": 8})
    choose(w, basis)
    for day, lesson in (("2026-11-02", MON), ("2026-11-04", WED), ("2026-11-06", FRI), ("2026-11-09", MON), ("2026-11-11", WED), ("2026-11-13", FRI), ("2026-11-16", MON), ("2026-11-18", WED),
                        ("2026-11-20", FRI)):
        hold(w, g, people, day, lesson)
    assert calc(w)["total_amount"] == total


@pytest.mark.parametrize("basis, total", [
    # personal period (a student of his own day): comes 10.11 (the period starts then), 450 000, no payment, the lesson of Fri 13.11: the period of the student 10.11 - 09.12, the price of the period
    # 450 000: 450 000 x 50 % / 12 = 18 750.  paid: 0 (not paid);  held: 18 750
    ("paid", 0),
    ("held", 18_750),
])
def test_personal_period_a_student_who_came_on_the_tenth_without_a_payment(pg_session, clock, basis, total):
    from datetime import datetime

    w, g, people, members = build(pg_session, clock, students=1, payers=[], block={"billing_anchor": "payment_date"})
    people[0].created_at = datetime(2026, 11, 10, 6, 0)
    members[0].joined_at = datetime(2026, 11, 10, 6, 0)
    w.db.commit()
    choose(w, basis)
    hold(w, g, people, "2026-11-13", FRI)
    assert calc(w)["total_amount"] == total

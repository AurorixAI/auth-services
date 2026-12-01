"""PAYROLL-MONTH B1: pins of the rules the analysis (T16, T18, T22, T24) names - what the payroll does TODAY in both bases, so that a later change is a decision and not an accident.  By hand before the call.
World W1 (``payroll_b1_helpers``): the group «Г», 450 000, 50 %, divisor 12 (18 750 a student at a lesson), the ninth student has not paid."""
import pytest

from tests.lesson_rules_helpers import marks_of
from tests.payroll_b1_helpers import FRI, MON, WED, build, calc, choose, hold, ORG, clock, pg_session, needs_pg, client  # noqa: F401

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]


@pytest.mark.parametrize("basis", ["paid", "held"])
def test_the_rounding_is_one_per_line_in_both_bases(pg_session, clock, basis):
    """Hand: one student who paid, the price 100 000, 50 %, divisor 12: a lesson is 100 000 x 50 % / 12 = 4 166.67.  After ONE lesson the line is 4 167 (half up); after THREE lessons 12 500 exactly
    (3 x 4 166.67 = 12 500: the line is rounded once, not every lesson: 3 x 4 167 = 12 501 would be wrong)."""
    w, g, people, members = build(pg_session, clock, students=1, price=100_000)
    choose(w, basis)
    hold(w, g, people, "2026-11-02", MON)
    assert calc(w)["total_amount"] == 4_167
    hold(w, g, people, "2026-11-04", WED)
    hold(w, g, people, "2026-11-06", FRI)
    assert calc(w)["total_amount"] == 12_500


@pytest.mark.parametrize("basis, total", [
    # nobody came: all nine «не был».  An absence is a lesson held for the student today (the owner's rule of the payments): paid 8 x 18 750 = 150 000 (the debtor is out), held 9 x 18 750 = 168 750.
    # PINNED (question 6 of the analysis: «if nobody came, do not pay» is a rule of the centre for the next pack).
    ("paid", 150_000),
    ("held", 168_750),
])
def test_a_lesson_where_nobody_came_is_paid_as_before(pg_session, clock, basis, total):
    w, g, people, members = build(pg_session, clock, payers=range(8))
    choose(w, basis)
    hold(w, g, people, "2026-11-25", WED, present=0)
    assert calc(w)["total_amount"] == total


@pytest.mark.parametrize("basis, total", [("paid", 150_000), ("held", 168_750)])
def test_my_payroll_is_the_sum_of_the_owner_and_counts_held_lessons_not_attendances(pg_session, clock, basis, total):
    """Hand (LESSONS 104): the teacher sees the owner's number: 150 000 / 168 750 (a preview, the month is on), ``lessons_held`` = the lessons HELD (1), not the nine attendances; ``lessons_in_pay`` / the old name ``lessons_counted`` = the lessons with a sum (1 as well)."""
    w, g, people, members = build(pg_session, clock, payers=range(8))
    choose(w, basis)
    hold(w, g, people, "2026-11-25", WED)
    mine = client(w, "A").get(f"{ORG}/me/payroll", params={"month": "2026-11"}).json()
    assert (mine["total"], mine["lessons_held"], mine["lessons_in_pay"], mine["lessons_counted"], mine["pay_basis"], mine["state"]) == (total, 1, 1, 1, basis, "going") and mine["total"] == calc(w)["total_amount"]

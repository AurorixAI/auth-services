"""ALGO-72 А8 (+ В6): the WINDOW of a price (``dry_run``) tells «the month is closed» before «there are payments for the period»: the person does not tick «fixing a typo» to learn that the month is closed.
The exact measure (the real write of the window inside a rolled-back transaction, the refusal of a backdated price skipped by a flag of the write) decides: ``PERIOD_CLOSED`` only when a saved sheet of a closed month
really moves; a teacher whose pay does not depend on the price (the rule «from the price of the group») gets the old refusal.  The real write keeps its order (no change).
Hand: student 360 000 -> 300 000 from 01.11, paid 360 000, 12 lessons: 12 x 15 000 = 180 000 -> 12 x 12 500 = 150 000, the sheet of November (saved 03.12, closed) moves."""
import pytest

from tests.test_ledger_freeze_closed_sheets_pg import calc, clock, detail, group_put, make, needs_pg, override_put, pg_session, refused_as_closed, sheets, snapshot  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def refused_with_payments(r):
    assert r.status_code == 409, r.text
    d = detail(r)
    assert d["code"] == "PRICE_BACKDATE_WITH_PAYMENTS" and d["can_correct"] is True, d
    return d


@pytest.mark.parametrize("correction", [False, True], ids=["not a correction", "a correction"])
def test_payments_and_a_closed_sheet_the_window_says_closed_month_both_ways(pg_session, clock, correction):
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000)
    assert calc(w)["total_amount"] == 180_000
    was = snapshot(w, members, [g])
    refused_as_closed(override_put(w, members[0], 300_000, dry=True, correction=correction))
    assert snapshot(w, members, [g]) == was                                                  # the window writes nothing


def test_the_price_of_the_group_the_same_in_the_window(pg_session, clock):
    w, g, people, members = make(pg_session, clock, override_amount=None, paid=450_000)
    was = snapshot(w, members, [g])
    refused_as_closed(group_put(w, g, 400_000, valid_from="2026-11-01", dry=True, correction=False))
    assert snapshot(w, members, [g]) == was


def test_the_real_write_keeps_its_order_payments_first_then_the_closed_month_after_the_correction(pg_session, clock):
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000)
    was = snapshot(w, members, [g])
    refused_with_payments(override_put(w, members[0], 300_000, dry=False, correction=False))      # the order of the write is not changed
    refused_as_closed(override_put(w, members[0], 300_000, dry=False, correction=True))
    assert snapshot(w, members, [g]) == was


def test_payments_and_a_sheet_that_is_not_closed_the_old_refusal_with_payments(pg_session, clock):
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000, close=False)     # the sheet of November saved 27.11, inside the month: not closed
    refused_with_payments(override_put(w, members[0], 300_000, dry=True, correction=False))


def test_a_teacher_whose_pay_does_not_depend_on_the_price_gets_the_old_refusal_not_a_false_closed_month(pg_session, clock):
    """The rule «from the price of the group» (the pay is the same whatever the student pays): the closed sheet does not move, so the exact measure finds nothing - the refusal with payments stands (В6)."""
    w, g, people, members = make(pg_session, clock, base="group", override_amount=360_000, paid=360_000)
    assert calc(w)["total_amount"] == 225_000                                                  # 12 x 18 750 whatever the price of the student is
    refused_with_payments(override_put(w, members[0], 300_000, dry=True, correction=False))
    r = override_put(w, members[0], 300_000, dry=True, correction=True)                        # a correction goes through: nothing moves
    assert r.status_code == 200, r.text and r.json()["impact"]["stale_payroll_sheets"] == 0

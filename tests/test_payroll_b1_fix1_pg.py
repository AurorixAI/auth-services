"""PAYROLL-MONTH B1 / Б9 (the batch after the review of the server code): the rules that the review named, each with its own test, the expectation worked out BY HAND in the comment before the call.

World W1 (``payroll_b1_helpers``): the group «Г» Mon / Wed / Fri, 450 000, the rate 50 %, the divisor 12: one student at one lesson = 450 000 x 50 % / 12 = 18 750.  The student number nine
(``people[8]``) has not paid.  Today Thu 26.11.2026 12:00."""
import dataclasses

import pytest

from src.auth.payments_service import PaymentService
from tests.payroll_b1_helpers import WED, build, calc, choose, hold, line_of, clock, pg_session, needs_pg, client, ORG  # noqa: F401

pytestmark = [needs_pg, pytest.mark.payroll_basis_unset]


# ---------------------------------------------------------------------------------------------- Б9.2
@pytest.mark.parametrize("debtor_paid", [False, True])
def test_held_the_price_of_a_lesson_without_a_period_price_is_the_price_of_the_day_paid_or_not(pg_session, clock, monkeypatch, debtor_paid):
    """Б9.2.  Hand: ``held``, one lesson, nine present; the ledger has NO segment price for the lesson of the ninth student (a lesson «без сегмента счёта»: ``price`` is ``None``, the source
    ``unpriced``) - the answer of the ledger is the same whether the student has paid or not, only the flag ``paid`` differs (the payment of a debtor must not move the sum of ``held``).
    The base is then the price of the DAY (450 000): 9 x 450 000 x 50 % / 12 = 9 x 18 750 = 168 750 in both variants.  (The ledger of the product never gives ``paid`` with no price for a real
    lesson, so the answer of the coverage is replaced for this one student: the rule is about the condition, not about a way to reach it.)"""
    w, g, people, members = build(pg_session, clock, payers=range(8))
    choose(w, "held")
    hold(w, g, people, "2026-11-25", WED)
    real = PaymentService.lesson_coverage
    debtor = members[8].id

    def covers(self, org_id, membership_ids, first_day, last_day):
        out = real(self, org_id, membership_ids, first_day, last_day)
        return {k: (dataclasses.replace(v, paid=debtor_paid, price=None, cover_source="unpriced", segment_id=None) if k[0] == debtor else v) for k, v in out.items()}

    monkeypatch.setattr(PaymentService, "lesson_coverage", covers)
    sheet = calc(w)
    assert line_of(sheet, people[8])["amount"] == 18_750 and sheet["total_amount"] == 168_750

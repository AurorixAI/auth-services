"""REL-4 п.5 (PostgreSQL): the opening of the import is written to a NEW participation and no watch of the money handed out is built for it.

The reason (the checker's probe, REL-3 п.3 was wrong): the remainder of the file is written into the NEW participation, and the watch measures only the participations that were there BEFORE the action - so for the import it
never blocks.  By hand: a refund 50 000 in «Альфа» on 03.11 (money handed out), the student goes to «Бета» (a NEW participation) with an opening debt of 300 000 on 31.10, and the person who writes has NO right on the money
(``money_right=False``): the row is written (the debt stands, the participation lives) and nothing is refused - the same before and after the branch was removed; after, no ``IssuedWatch`` is even built."""
from datetime import date

import pytest

from src.auth import import_ops, issued_check
from src.auth.payments_schemas import OpeningIn
from src.auth.service import AuthService
from src.models.auth import MembershipOpeningBalance
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.rel4_import_world import Walker, at, walker  # noqa: F401  (fixtures)
pytestmark = [needs_pg, pytest.mark.time_limit(180)]


def test_an_opening_debt_written_to_a_new_participation_of_a_student_with_money_handed_out_is_written_and_builds_no_watch(walker, monkeypatch):
    z = walker
    at(3, 12)
    z.refund("A", 50_000)
    at(4, 12)
    built = []
    real = issued_check.IssuedWatch.__init__
    monkeypatch.setattr(issued_check.IssuedWatch, "__init__", lambda self, *a, **k: built.append(1) or real(self, *a, **k))
    db = z.w.db
    import_ops._add_to_group(AuthService(db), z.w.org.id, z.w.owner.id, z.ids["B"], z.sid, "add", OpeningIn(paid_until=None, debt_amount=300_000, debt_on=date(2026, 10, 31)))
    db.commit()
    db.expire_all()
    assert z.active("B")          # the row is written
    opening = db.query(MembershipOpeningBalance).filter_by(membership_id=z.m("B").id, voided_at=None).one()
    assert int(opening.debt_amount) == 300_000          # with its debt
    assert built == [], "the import built a watch of the money handed out for the opening of a new participation"

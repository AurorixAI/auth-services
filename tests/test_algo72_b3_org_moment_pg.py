"""ALGO-72 Б3: the nightly reconciliation no longer «explains» a shift of the coverage of EVERY student of a centre by the time the row of the centre was touched (``Organization.updated_at``).

Four settings that change money write their own journal line and explain the centre through ``EXPLAINS_CENTRE`` (the mode, the term of payment, the deduction for a lesson the centre cancelled, the start of the accounting);
every other write into the row of the centre (the days of «заканчивается», the term of a certificate, the rights of the administrator, the divisor of the payroll, the state of the launch, a batch of openings) changes no money
of a student and used to hide ANY unrecorded shift for the night.  The world: the calendar centre, the price 500 000 from 01.01 (the default group), payments of 450 000.

П1-1  the night 1 takes the snapshot; then the owner changes ``expiring_days`` 3 -> 5 (no journal line) and the price of the group is moved straight in the table (an unrecorded shift): the night 2 FINDS the shift of the
      payer (one I-2 finding, ``membership:<id>``); before Б3 it found nothing (the touched row of the centre «explained» it).
П1-2  the owner changes the mode of the centre by the route (the line ``billing_regime_changed`` is written): the shift that follows is explained BY THE LINE: no finding.
П1-3  a batch of openings for two memberships is applied: the shift of the coverage of those two is explained by their own openings, the third student whose payment was changed straight in the table is a finding.
      MEASURED: the batch writes the row of the centre; a shift of the gross payments is judged by the money records, not by the centre: green before and after Б3 (a control); the masked shift of the coverage is П1-1.
"""
import pytest

from src.auth import money_reconcile as mr  # noqa: F401
from tests.pg_world import ensure_billing, give_group_price, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_money1_reconcile_round_pg import mine, night
from tests.test_payments_service_pg import mid, pay, set_settings
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401  (fixture)

pytestmark = needs_pg


def test_p1_1_a_touch_of_the_row_of_the_centre_does_not_explain_an_unrecorded_shift(world, fixed_today):
    ensure_billing(world)
    s0 = world.students[0]
    pay(world, s0, amount=450_000)
    assert mine(night(world), world, "I-2") == []                                      # the first night only takes the snapshot
    set_settings(world, expiring_days=5)                                                # the row of the centre is touched, no journal line, no money of a student moves
    give_group_price(world.db, world.group, 600_000)                                    # an UNRECORDED shift: 450 000 cover fewer days at 600 000 (the price row is changed in place)
    (hit,) = mine(night(world), world, "I-2")
    assert hit["key"] == f"membership:{mid(world, s0)}"


def test_p1_2_a_change_of_the_mode_by_the_route_is_explained_by_its_line(world, fixed_today):
    ensure_billing(world)
    s0 = world.students[0]
    pay(world, s0, amount=450_000)
    night(world)
    r = owner(world).put(f"{API}/org/settings/payments", json={"billing_anchor": "fixed_day", "billing_day": 5})
    assert r.status_code == 200, r.text
    assert mine(night(world), world, "I-2") == []                                      # the line ``billing_regime_changed`` explains the centre


def test_p1_3_a_batch_of_openings_explains_its_own_memberships_not_a_fourth_one_with_a_shifted_coverage(world, fixed_today):
    from tests.test_opening_bulk_pg import apply as apply_batch, centre as opening_centre, it
    from tests.test_pay2_api_pg import membership, stay
    from tests.test_pay2_api_pg import D
    from src.models.auth import StudentPayment

    opening_centre(world)                                       # the common month from 01.11, 600 000, the schedule empty
    members = [membership(world, s) for s in world.students]
    for m in members:
        stay(world, m, D(2026, 9, 1))
    paid_member = members[2]
    pay(world, world.students[2], amount=600_000, paid_on=D(2026, 10, 21))
    night(world)                                                  # the first night: the snapshot of the three
    # the batch of openings for the FIRST TWO memberships (it touches the row of the centre: the state of the launch); the third (paid) student has his payment changed straight in the table - nothing records it
    from src.models.auth import Organization

    touched = world.db.query(Organization.updated_at).filter_by(id=world.org.id).scalar()
    apply_batch(world, [it(world, members[0], paid_until="2026-11-30"), it(world, members[1], paid_until="2026-11-30")])
    # measured: the batch DOES write the row of the centre (``updated_at`` moves): before Б3 that «explained» a shift of the COVERAGE of everybody (П1-1).  A shift of the GROSS PAYMENTS (this test: the payment changed in the
    # table) is judged by the records of money, not by the centre: it was found before Б3 too - so this scenario is a control that Б3 keeps it found and keeps the imported ones explained by their own openings
    assert world.db.query(Organization.updated_at).filter_by(id=world.org.id).scalar() != touched
    world.db.query(StudentPayment).filter_by(membership_id=paid_member.id).update({"amount": 1_200_000})
    world.db.commit()
    hits = mine(night(world), world, "I-2")
    assert [h["key"] for h in hits] == [f"membership:{paid_member.id}"], hits          # only the shifted one; the two imported ones are explained by their own openings

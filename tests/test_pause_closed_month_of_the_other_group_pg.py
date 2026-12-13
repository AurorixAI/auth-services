"""ALGO-77 В9 (to Б1.5): a pause of Б in the mode «Пакеты» moves the charge of А (the lesson of the day he left Б becomes А's, ``tests/test_single_read_equals_centre_pg.py`` С1).  When the setting of the payroll is «за оплаченные
уроки», that lesson stops being PAID for the teacher of А - a month of that teacher that a saved sheet has closed would change under it.  So the pause is judged by the closed months of the groups whose sums MOVED too, not only
of the group the pause is put in.  With the basis «за все проведённые» the pay does not depend on the money of the student: no refusal (a false one would stop the owner for nothing).  Every step is a road of the product."""
from datetime import date
from decimal import Decimal

import pytest

from src.models.auth import MembershipPause, PayrollRate
from tests.payroll_b1_helpers import choose, save_sheet
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.single_read_world import A_SLOTS_1, Cell, build_world, make_pause
from tests.test_ledger_freeze_a_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_pay2_api_pg import fixed_today  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date


def story(world, fixed_today, basis):
    """С1 up to the pause: Б (the teacher «1») counted 03.11, 05.11, 10.11 and 12.11 («не был»); the same day he was added to А (the teacher «2»), the lesson of А of 12.11 is «был»; today 16.11, he is back in Б.  The teacher «2» has a rate and
    the SHEET of November is saved on 03.12, AFTER the month (that is what closes a month, ``closed_period.state_of_sheet``); the pause is put the same day.  ``basis``: the choice of the owner for the payroll."""
    built = build_world(world, fixed_today, [Cell("pk", "manual", "none", "absent", "active")], today=16, regime="pk", a_slots=A_SLOTS_1, a_teacher=world.teacher2)
    world.db.add(PayrollRate(org_id=world.org.id, teacher_id=world.teacher2.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=world.owner.id))
    world.db.commit()
    fixed_today(D(2026, 12, 3))
    if basis == "held":
        choose(world, "held")
    r = save_sheet(world, "2026-11", teacher=world.teacher2)
    assert r.status_code in (200, 201), r.text[:300]
    return built


def live_pauses(world, built):
    world.db.expire_all()
    return world.db.query(MembershipPause).filter_by(group_id=built.b.id, voided_at=None).count()


def test_v9_basis_paid_a_pause_of_b_that_moves_a_closed_month_of_the_teacher_of_a_is_refused_and_nothing_is_written(world, fixed_today):
    """HAND: the pause of Б over 12-13.11 would make the lesson of А of 12.11 «неоплаченный» (А: charged 50 000, unpaid 50 000): with «за оплаченные уроки» the teacher «2» gets less for November, her sheet is saved - the pause is refused
    (422 ``PAUSE_LOCKED``, the pause's own word for a closed month; the teacher «1» has no saved sheet, the old check by the groups of Б alone let it through)."""
    built = story(world, fixed_today, "paid")
    r = make_pause(world, built.people[0].student, built.b, D(2026, 11, 12), D(2026, 11, 13), "10:30")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "PAUSE_LOCKED", r.text[:300]
    assert r.json()["detail"].get("month") == "2026-11", r.text[:300]
    assert live_pauses(world, built) == 0


def test_v9_basis_held_the_same_pause_goes_through(world, fixed_today):
    """With «за все проведённые» the pay of the teacher «2» for the lesson of 12.11 is the same whoever paid for it: the pause is put (a refusal would be false)."""
    built = story(world, fixed_today, "held")
    r = make_pause(world, built.people[0].student, built.b, D(2026, 11, 12), D(2026, 11, 13), "10:30")
    assert r.status_code == 201, r.text[:300]
    assert live_pauses(world, built) == 1


def test_v9_basis_paid_a_pause_that_moves_nothing_of_a_is_not_refused(world, fixed_today):
    """The control of the false refusal: a pause of Б over 11.11 (no lesson of the day, no day of leaving) changes no sum of А - the closed month of the teacher «2» is none of its business."""
    built = story(world, fixed_today, "paid")
    r = make_pause(world, built.people[0].student, built.b, D(2026, 11, 11), D(2026, 11, 11), "10:30")
    assert r.status_code == 201, r.text[:300]

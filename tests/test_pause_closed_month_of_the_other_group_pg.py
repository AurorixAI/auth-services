"""ALGO-77 В9 (to Б1.5): a pause of Б in the mode «Пакеты» moves the charge of А (the lesson of the day he left Б becomes А's, ``tests/test_single_read_equals_centre_pg.py`` С1).  When the setting of the payroll is «за оплаченные
уроки», that lesson stops being PAID for the teacher of А - a month of that teacher that a saved sheet has closed would change under it.  So the pause is judged by the closed months of the groups whose sums MOVED too, not only
of the group the pause is put in.  With the basis «за все проведённые» the pay does not depend on the money of the student: no refusal (a false one would stop the owner for nothing).  Every step is a road of the product."""
from datetime import date
from decimal import Decimal

import pytest

from src.models.auth import MembershipPause, PayrollRate
from tests.money1b_helpers import clock_at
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
    assert r.json()["detail"]["message"].endswith("Урок 12.11 переходит в группу «А»."), r.text[:400]          # ALGO-72 Д3: the sentence names the lesson and the group that gets it
    assert live_pauses(world, built) == 0


def test_v9_basis_held_the_same_pause_goes_through(world, fixed_today):
    """With «за все проведённые» the pay of the teacher «2» for the lesson of 12.11 is the same whoever paid for it: the pause is put (a refusal would be false)."""
    built = story(world, fixed_today, "held")
    saved = sheets_of(world, "2026-11")
    r = make_pause(world, built.people[0].student, built.b, D(2026, 11, 12), D(2026, 11, 13), "10:30")
    assert r.status_code == 201, r.text[:300]
    assert live_pauses(world, built) == 1
    assert saved and sheets_of(world, "2026-11") == saved          # ALGO-72 Д1: the SAVED sheet of the teacher «2» is the same after the pause (the pay does not read the money of the student)


def test_v9_basis_paid_a_pause_that_moves_nothing_of_a_is_not_refused(world, fixed_today):
    """The control of the false refusal: a pause of Б over 11.11 (no lesson of the day, no day of leaving) changes no sum of А - the closed month of the teacher «2» is none of its business."""
    built = story(world, fixed_today, "paid")
    r = make_pause(world, built.people[0].student, built.b, D(2026, 11, 11), D(2026, 11, 11), "10:30")
    assert r.status_code == 201, r.text[:300]


# ---------------------------------------------------------------------------------------------------------------------------- ALGO-72 Д1: the days that are judged are the days where the sum of А really CHANGED
def sheets_of(world, month):
    """The saved sheets of the month as the owner reads them (the revision and the lines): what the payroll of a closed month holds."""
    from tests.ops_helpers import client

    r = client(world, "owner").get("/api/v1/auth/org/payroll/sheets", params={"month": month})
    assert r.status_code == 200, r.text[:200]
    return [(x["revision"], x.get("lines")) for x in r.json()]


def story_dec(world, fixed_today, *, pause_first: bool):
    """С1 up to the pause (basis «за оплаченные уроки»); then the clock goes to the new year.  The sheet of DECEMBER of the teacher «2» (the group А) is saved on 05.01.2027 - the month is closed; the student was in А only on
    12.11 (the lesson of А of that day is the one the pause of Б moves), A had lessons in December but he had none.  ``pause_first``: the pause of Б 12.11 - 31.12 is put on 03.12, before the sheet."""
    built = build_world(world, fixed_today, [Cell("pk", "manual", "none", "absent", "active")], today=16, regime="pk", a_slots=A_SLOTS_1, a_teacher=world.teacher2)
    world.db.add(PayrollRate(org_id=world.org.id, teacher_id=world.teacher2.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=world.owner.id))
    world.db.commit()
    student = built.people[0].student
    pause_id = None
    if pause_first:
        fixed_today(D(2026, 12, 3))
        r = make_pause(world, student, built.b, D(2026, 11, 12), D(2026, 12, 31), "10:30")
        assert r.status_code == 201, r.text[:300]
        pause_id = r.json()["pause"]["id"]
    fixed_today(D(2027, 1, 5))
    r = save_sheet(world, "2026-12", teacher=world.teacher2)
    assert r.status_code in (200, 201), r.text[:300]
    return built, student, pause_id


def test_d1_a_pause_over_two_months_judges_only_the_day_that_moves_a_sum_of_a_december_closed_for_a_is_not_in_the_way(world, fixed_today):
    """HAND (the false refusal of В9): the pause of Б 12.11 - 31.12.  The only day where a sum of А changes is 12.11 (the lesson of А of that day becomes unpaid, as in the test above); December has the saved sheet of the teacher «2»
    but A's sums do not change on any December day - the pause is put (201).  Before: all the days of the pause were judged, December among them: 422 ``PAUSE_LOCKED`` for a month nothing of which moves."""
    built, student, _ = story_dec(world, fixed_today, pause_first=False)
    saved = sheets_of(world, "2026-12")
    for dry in (True, False):
        with clock_at("10:30"):
            from tests.test_pay2_api_pg import API, membership, owner

            r = owner(world).post(f"{API}/org/memberships/{membership(world, student, built.b).id}/pauses", params={"dry_run": "true"} if dry else None,
                                  json={"first_day": "2026-11-12", "last_day": "2026-12-31", "reason": "Болезнь"})
        assert r.status_code == (200 if dry else 201), (dry, r.text[:300])          # ALGO-72 Б3-3 (е): the exact codes - the window answers 200, the write 201
    assert live_pauses(world, built) == 1 and sheets_of(world, "2026-12") == saved


def test_d1_the_pause_is_still_refused_when_the_month_of_the_moved_day_is_closed_also_in_the_window(world, fixed_today):
    """The same pause with the November sheet of the teacher «2» saved (03.12): the day 12.11 moves her November - refused (422), in the window (``dry_run``) too, nothing written."""
    built = story(world, fixed_today, "paid")
    from tests.test_pay2_api_pg import API, membership, owner

    with clock_at("10:30"):
        r = owner(world).post(f"{API}/org/memberships/{membership(world, built.people[0].student, built.b).id}/pauses", params={"dry_run": "true"},
                              json={"first_day": "2026-11-12", "last_day": "2026-12-31", "reason": "Болезнь"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "PAUSE_LOCKED" and live_pauses(world, built) == 0, r.text[:300]


def test_d1_editing_a_pause_judges_the_days_that_enter_it_by_their_own_moved_sums(world, fixed_today):
    """The pause 13.11 - 31.12 moves nothing of А (the lesson of А of 12.11 is not under it).  Extended to 12.11: the day 12.11 moves her sum; December (closed for her) does not: no refusal, the sheet is the same."""
    built, student, _ = story_dec(world, fixed_today, pause_first=False)
    from tests.test_pay2_api_pg import API, membership, owner

    with clock_at("10:30"):
        made = owner(world).post(f"{API}/org/memberships/{membership(world, student, built.b).id}/pauses", json={"first_day": "2026-11-13", "last_day": "2026-12-31", "reason": "Болезнь"})
    assert made.status_code == 201, made.text[:300]
    saved = sheets_of(world, "2026-12")
    with clock_at("10:31"):
        r = owner(world).patch(f"{API}/org/pauses/{made.json()['pause']['id']}", json={"first_day": "2026-11-12", "reason": "Болезнь с 12.11"})
    assert r.status_code == 200, r.text[:300]
    assert sheets_of(world, "2026-12") == saved


def test_d1_taking_a_pause_off_gives_the_day_back_to_b_and_judges_only_that_day(world, fixed_today):
    """The pause 12.11 - 31.12 was put on 03.12; on 05.01 the December sheet of the teacher «2» is saved.  Taking the pause off gives the day 12.11 back to Б - the lesson of А of that day is paid again (her NOVEMBER, no sheet);
    December moves nothing: the cancellation goes through (before: 422 for the closed December)."""
    built, student, pause_id = story_dec(world, fixed_today, pause_first=True)
    from tests.test_pay2_api_pg import API, owner

    saved = sheets_of(world, "2026-12")
    with clock_at("10:30"):
        r = owner(world).post(f"{API}/org/pauses/{pause_id}/void", json={"reason": "Ошибка в датах"})
    assert r.status_code == 200, r.text[:300]
    assert live_pauses(world, built) == 0 and sheets_of(world, "2026-12") == saved


# ---------------------------------------------------------------------------------------------------------------------------- ALGO-72 Б3-3 (е): the closed month refuses the EDIT and the CANCEL of a pause as well
def story_paused(world, fixed_today):
    """С1 up to 16.11, then the pause of Б 12.11 - 13.11 is put (10:30, 201): the lesson of А of 12.11 is UNPAID (the pause moved it, as in ``test_v9_basis_paid_...``); on 03.12 the November sheet of the teacher «2» is saved."""
    built = build_world(world, fixed_today, [Cell("pk", "manual", "none", "absent", "active")], today=16, regime="pk", a_slots=A_SLOTS_1, a_teacher=world.teacher2)
    world.db.add(PayrollRate(org_id=world.org.id, teacher_id=world.teacher2.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=world.owner.id))
    world.db.commit()
    made = make_pause(world, built.people[0].student, built.b, D(2026, 11, 12), D(2026, 11, 13), "10:30")
    assert made.status_code == 201, made.text[:300]
    fixed_today(D(2026, 12, 3))
    r = save_sheet(world, "2026-11", teacher=world.teacher2)
    assert r.status_code in (200, 201), r.text[:300]
    return built, made.json()["pause"]["id"]


def test_b3_3_e_editing_the_pause_that_gives_the_day_back_is_refused_422_in_the_window_and_in_the_write(world, fixed_today):
    """HAND: the pause 12-13.11 shortened to 13.11 gives 12.11 back to Б: the lesson of А of that day is PAID again - her closed November changes: 422 ``PAUSE_LOCKED`` (month 2026-11), the probe and the write say the same, the pause stays 12-13.11."""
    from tests.test_pay2_api_pg import API, owner

    built, pause_id = story_paused(world, fixed_today)
    for dry in (True, False):
        r = owner(world).patch(f"{API}/org/pauses/{pause_id}", params={"dry_run": "true"} if dry else None, json={"first_day": "2026-11-13", "reason": "Болезнь"})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "PAUSE_LOCKED" and r.json()["detail"].get("month") == "2026-11", (dry, r.text[:300])
    world.db.expire_all()
    row = world.db.query(MembershipPause).filter_by(id=pause_id).one()
    assert (row.first_day, row.last_day, row.voided_at) == (D(2026, 11, 12), D(2026, 11, 13), None)


def test_b3_3_e_cancelling_the_pause_that_gives_the_day_back_is_refused_422_in_the_window_and_in_the_write(world, fixed_today):
    """The same pause taken off: the same day goes back, the same closed November: 422 ``PAUSE_LOCKED`` in the window and in the write; the pause is alive."""
    from tests.test_pay2_api_pg import API, owner

    built, pause_id = story_paused(world, fixed_today)
    for dry in (True, False):
        r = owner(world).post(f"{API}/org/pauses/{pause_id}/void", params={"dry_run": "true"} if dry else None, json={"reason": "Ошибка в датах"})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "PAUSE_LOCKED" and r.json()["detail"].get("month") == "2026-11", (dry, r.text[:300])
    assert live_pauses(world, built) == 1

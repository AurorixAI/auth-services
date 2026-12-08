"""LEDGER-FREEZE А5 (the nightly reconciliation sees a shift of a closed calculation): the check I-7 and the narrower «explained» of I-2.

(the clock stands at 20.11.2026, ``fixed_today``; the SILENT change is the way a real defect looks - a row edited in place, no record of the paths of the money)
Hand: a membership with no open stay keeps its charged / debt / advance of the night; a night that finds other numbers and NO record of the paths of the money after the last night (a payment, a mark, an excuse, a pause, a day off, the price...) is
a finding I-7; the first night after the release (the old snapshot has no numbers) only writes them; an edit of the schedule explains nothing of a closed calculation.  I-2: only the records that change the money of THIS student explain a move of his coverage - not any record of the
attendance of the group."""
from datetime import date
from uuid import uuid4

from src.auth import money_reconcile as mr
from src.models.auth import MoneyReconcileSnapshot

from tests.money1b_helpers import hold_lessons
from tests.pg_world import ensure_billing, give_group_price, leave_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_payments_service_pg import mid, pay
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401  (fixture)

pytestmark = needs_pg
ORG = uuid4()


# ------------------------------------------------------------------------------------------------------------ the pure check
def test_i7_a_closed_calculation_that_moved_is_a_finding_unless_a_record_explains_it_or_it_is_the_first_night():
    before, now = (450_000, 0, 0), (600_000, 150_000, 0)
    assert mr.check_closed(ORG, "m1", None, now, False) is None                    # the first night after the release: the old snapshot has no numbers - only written
    assert mr.check_closed(ORG, "m1", before, None, False) is None                 # not closed now (a return): not this check's
    assert mr.check_closed(ORG, "m1", before, before, False) is None               # it did not move
    assert mr.check_closed(ORG, "m1", before, now, True) is None                   # a record of the paths of the money explains it
    found = mr.check_closed(ORG, "m1", before, now, False)
    assert (found.invariant, found.subject_key, found.expected, found.actual) == ("I-7", "membership:m1", 450_000, 600_000)
    assert found.details == {"charged": [450_000, 600_000], "debt": [0, 150_000], "advance": [0, 0]} and mr.INVARIANT_TEXT["I-7"] == "закрытый расчёт изменился без записи"


def test_closed_numbers_are_kept_only_for_a_membership_with_no_open_stay():
    from types import SimpleNamespace

    ledger = SimpleNamespace(charged=450_000, debt=10, advance=0)
    assert mr.closed_numbers(ledger, [SimpleNamespace(last=None)]) is None
    assert mr.closed_numbers(ledger, [SimpleNamespace(last=date(2026, 11, 1)), SimpleNamespace(last=None)]) is None
    assert mr.closed_numbers(ledger, []) is None
    assert mr.closed_numbers(ledger, [SimpleNamespace(last=date(2026, 11, 1))]) == (450_000, 10, 0)


# ------------------------------------------------------------------------------------------------------------ the night
def closed_world(world, fixed_today):
    """The first student has paid and LEFT (a closed calculation); the other two are in the group."""
    fixed_today(date(2026, 11, 20))
    ensure_billing(world)
    s0 = world.students[0]
    pay(world, s0, amount=3_000_000)
    leave_group(world.db, world.org.id, world.group.id, s0.id, world.owner.id)
    return s0, mid(world, s0)


def i7(result):
    return [i for i in result["items"] if i["invariant"] == "I-7"]


def test_a_closed_calculation_that_moves_in_silence_is_found_and_a_record_of_the_money_explains_the_move(world, fixed_today):
    s0, m0 = closed_world(world, fixed_today)
    first = mr.run(world.db, apply=True, only=[world.org.id])
    assert i7(first) == []
    snap = world.db.query(MoneyReconcileSnapshot).filter_by(membership_id=m0).one()
    assert snap.closed_charged is not None and snap.closed_debt is not None and snap.closed_advance is not None          # the closed one keeps its numbers
    assert {s.membership_id for s in world.db.query(MoneyReconcileSnapshot).filter(MoneyReconcileSnapshot.org_id == world.org.id, MoneyReconcileSnapshot.closed_charged.is_(None)).all()} == {mid(world, s) for s in world.students[1:]}   # an open one keeps none
    quiet = mr.run(world.db, apply=True, only=[world.org.id])
    assert i7(quiet) == []                                                                                              # nothing moved
    give_group_price(world.db, world.group, 600_000)                                                                    # a price edited IN PLACE (no new row of the history): the charge of the closed stay moves, no record says why
    found = i7(mr.run(world.db, apply=True, only=[world.org.id]))
    assert [i["key"] for i in found] == [f"membership:{m0}"] and found[0]["expected"] != found[0]["actual"]
    again = mr.run(world.db, apply=True, only=[world.org.id])                                                           # the numbers of that night are the new baseline: the same finding is not new, and nothing moved since
    assert i7(again) == []


def test_a_closed_calculation_that_moved_with_a_record_of_the_money_after_the_night_is_not_a_finding_a_mark_of_another_student_is_not_a_record(world, fixed_today):
    s0, m0 = closed_world(world, fixed_today)
    mr.run(world.db, apply=True, only=[world.org.id])
    give_group_price(world.db, world.group, 600_000)                                                                    # the charge of the closed stay moves in silence
    hold_lessons(world, world.students[1], [date(2026, 11, 2)])                                                         # a mark of ANOTHER student of the group: not a record of the money of the closed one
    assert [i["key"] for i in i7(mr.run(world.db, apply=True, only=[world.org.id]))] == [f"membership:{m0}"]
    give_group_price(world.db, world.group, 700_000)                                                                    # moves again, in silence ...
    r = owner(world).post(f"{API}/org/memberships/{m0}/refunds", json={"amount": 1_000, "method": "cash", "reason": "возврат остатка"})      # ... and a refund is a record of the money of this very membership
    assert r.status_code == 201, r.text
    assert i7(mr.run(world.db, apply=True, only=[world.org.id])) == []


def test_the_first_night_after_the_release_only_writes_the_numbers_of_the_closed(world, fixed_today):
    s0, m0 = closed_world(world, fixed_today)
    mr.run(world.db, apply=True, only=[world.org.id])
    world.db.query(MoneyReconcileSnapshot).filter_by(membership_id=m0).update({"closed_charged": None, "closed_debt": None, "closed_advance": None})        # the snapshot of the night before the release
    world.db.commit()
    give_group_price(world.db, world.group, 600_000)
    first = mr.run(world.db, apply=True, only=[world.org.id])
    assert i7(first) == []                                                                                              # nothing to compare: the numbers are written
    assert world.db.query(MoneyReconcileSnapshot).filter_by(membership_id=m0).one().closed_charged is not None


# ------------------------------------------------------------------------------------------------------------ I-2: whose record explains
def i2(result):
    return [i for i in result["items"] if i["invariant"] == "I-2"]


def test_i2_a_record_of_the_attendance_of_another_student_does_not_explain_a_move_of_the_coverage_his_own_mark_does(world, fixed_today):
    fixed_today(date(2026, 11, 20))
    ensure_billing(world)
    s0, s1, _ = world.students
    pay(world, s0, amount=450_000)
    mr.run(world.db, apply=True, only=[world.org.id])
    give_group_price(world.db, world.group, 300_000)                                                                    # the coverage of the paid 450 000 moves in silence
    hold_lessons(world, s1, [date(2026, 11, 2)])                                                                         # a mark of ANOTHER student of the group (a lesson held)
    other = i2(mr.run(world.db, apply=True, only=[world.org.id]))
    assert [i["key"] for i in other] == [f"membership:{mid(world, s0)}"]                                                 # was: any record of the attendance of the group explained it
    give_group_price(world.db, world.group, 450_000)
    mine = i2(mr.run(world.db, apply=True, only=[world.org.id]))                                                         # moved back: a move again
    assert len(mine) <= 1
    give_group_price(world.db, world.group, 300_000)
    hold_lessons(world, s0, [date(2026, 11, 3)])                                                                         # HIS mark: a record of his money - explains
    assert i2(mr.run(world.db, apply=True, only=[world.org.id])) == []


def test_i2_an_edit_of_the_group_row_is_no_explanation_of_a_move_of_the_coverage(world, fixed_today):
    fixed_today(date(2026, 11, 20))
    ensure_billing(world)
    s0 = world.students[0]
    pay(world, s0, amount=450_000)
    mr.run(world.db, apply=True, only=[world.org.id])
    give_group_price(world.db, world.group, 300_000)
    world.group.name = "Переименована"                                                                                    # ``Group.updated_at`` moves: it used to explain everything
    world.db.commit()
    assert [i["key"] for i in i2(mr.run(world.db, apply=True, only=[world.org.id]))] == [f"membership:{mid(world, s0)}"]

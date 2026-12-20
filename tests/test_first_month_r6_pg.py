"""ALGO-94 / ALGO-103, round six, by the way of a person (PostgreSQL): the live worlds of the proof of Opus (``test_r5_probe``) with the sums counted by hand.  800 000, Mon / Wed / Fri, the common month from the 1st unless it is said otherwise.
The nightly reconciliation (``money_reconcile``) is run in every world: it must find nothing that the change made (I-7 of a closed participation is the only honest signal, said in the docstring where it is expected)."""
from datetime import date as D, datetime, time

import pytest

from src.auth import money_reconcile as mr
from tests.money1b_helpers import add, clock_at, fresh_student
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401
from tests.test_first_month_chain_pg import slot
from tests.test_first_month_opening_pg import opened_group, student_from
from tests.test_ledger_freeze_a_pg import led, leave, paid, stand, stopped  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401
from tests.test_pay_tails_golden_pg import get
from tests.ops_helpers import clock  # noqa: F401

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
J = lambda d: D(2027, 1, d)
F = lambda d: D(2027, 2, d)
M = lambda d: D(2027, 3, d)


def night(w):
    with clock_at("23:30"):
        return [(i["invariant"], i["expected"], i["actual"]) for i in mr.run(w.db, apply=True, only=[w.org.id])["items"]]


def test_rule3_the_return_inside_the_paid_personal_period_owes_nothing_for_both_pay_from_days(world, fixed_today):
    """Personal month, group of 15.02, paid 800 000 on 15.02 (the period 15.02 - 14.03), left 26.02 20:00, back 03.03 inside it (a pause between): debt 0 for «Оплата с» 01.02 and for 15.02 (before: 400 000 for the first)."""
    g = opened_group(world, fixed_today)
    fixed_today(J(19))
    settings_block(world, billing_anchor="payment_date")
    for name, pay_from in (("С 01.02", "2027-02-01"), ("С 15.02", "2027-02-15")):
        s = student_from(world, fixed_today, g, name, pay_from)
        paid(world, fixed_today, s, g, 800_000, F(15))
        leave(world, fixed_today, g, s, F(26), hhmm="20:00")
        fixed_today(M(3))
        with clock_at("10:00"):
            add(world, s, group=g, mode="add", pay_from="2027-03-03")
        ledger = led(world, s, g, M(5))
        assert (ledger.debt, ledger.advance) == (0, 0), (name, ledger.debt, ledger.advance)


def test_rule1_a_closed_participation_does_not_move_with_the_days_written_after_the_leaving(world, fixed_today):
    """Written 11.01 09:00: Wed 13, Fri 15, Mon 18.  Paid from 01.01, came 11.01 10:00, paid 800 000 at 10:30, left 12.01 10:00 with the whole sum back.  12.01 11:00 the days are removed (from their own dates) and Tue / Thu written:
    nothing is charged for the stay (the group had no lesson up to 12.01), no debt, no advance - before and after the rewriting (before the fix: 310 000 charged and owed after it)."""
    g = stand(world, fixed_today, price=800_000, slots=[], start="2027-01-01", day=J(5))
    ids = {}
    with clock_at("09:00"):
        for wd, vf, h in ((3, "2027-01-13", 15), (5, "2027-01-15", 16), (1, "2027-01-18", 17)):
            ids[wd] = slot(world, fixed_today, g, J(11), wd, vf, h)
    fixed_today(J(11))
    s = fresh_student(world, "Ушёл")
    with clock_at("10:00"):
        add(world, s, group=g, mode="add", pay_from="2027-01-01")
    with clock_at("10:30"):
        paid(world, fixed_today, s, g, 800_000, J(11))
    leave(world, fixed_today, g, s, J(12), hhmm="10:00", refund=800_000)
    before = led(world, s, g, J(12))
    with clock_at("11:00"):
        for wd, vf in ((3, "2027-01-13"), (5, "2027-01-15"), (1, "2027-01-18")):
            stopped(world, fixed_today, g, J(12), vf, ids[wd])
        for wd, vf, h in ((2, "2027-01-19", 15), (4, "2027-01-14", 16)):
            slot(world, fixed_today, g, J(12), wd, vf, h)
    after = led(world, s, g, J(12))
    assert [(x.charged, x.debt, x.advance) for x in (before, after)] == [(0, 0, 0), (0, 0, 0)]
    assert night(world) == []


def test_rule2_the_first_schedule_of_an_old_group_wipes_nothing_the_centre_debt_is_the_same_before_and_after(world, fixed_today):
    """No schedule since 01.10.2026; A owes from 01.10, B paid 4 x 800 000 (Oct - Jan).  09.02: A owes 5 x 800 000 = 4 000 000, B owes February = 800 000: 4 800 000 in the centre.  10.02 Mon / Wed / Fri (10.02 Wed, 12.02 Fri, 15.02 Mon) are
    written: the same 4 800 000 (before: 533 000 - the periods that are over were wiped) and the same two accounts."""
    g = stand(world, fixed_today, price=800_000, slots=[], start="2026-10-01", day=D(2026, 10, 1))
    a = student_from(world, fixed_today, g, "Должник", "2026-10-01", today=D(2026, 10, 1))
    b = student_from(world, fixed_today, g, "Платит", "2026-10-01", today=D(2026, 10, 1))
    for day in (D(2026, 10, 5), D(2026, 11, 5), D(2026, 12, 5), D(2027, 1, 5)):
        paid(world, fixed_today, b, g, 800_000, day)
    fixed_today(F(9))
    assert get(world, "/org/payments/summary")["debt_total"] == 4_800_000
    with clock_at("09:00"):
        for wd, vf, h in ((3, "2027-02-10", 15), (5, "2027-02-12", 16), (1, "2027-02-15", 17)):
            slot(world, fixed_today, g, F(10), wd, vf, h)
    fixed_today(F(10))
    assert get(world, "/org/payments/summary")["debt_total"] == 4_800_000
    assert [(led(world, x, g, F(10)).debt, led(world, x, g, F(10)).advance) for x in (a, b)] == [(4_000_000, 0), (800_000, 0)]


def test_theory_15_3_the_loader_reads_the_last_answer_of_the_group_with_the_lines_it_reads_already(world, fixed_today):
    """The journal line ``lessons_start_confirmed`` (the answer is written by ALGO-95; here the row is put in the test database, there is no route in this tree): the loader reads the date of the LAST line of the group in the same query as
    ``lesson_added`` - two lines (11.01 then 18.01) give 18.01, a group with none gives ``None``.  The counter of the queries of the group (``test_group_parts_once``) stays."""
    from src.auth import business_clock as bc
    from src.auth import ledger_service as ls
    from src.models.auth import GroupAudit

    g = stand(world, fixed_today, price=800_000, slots=[], start="2027-01-01", day=J(5))
    other = stand(world, fixed_today, name="Другая", price=800_000, slots=[], start="2027-01-01", day=J(5))
    for x, hour in ((g, 15), (other, 17)):          # a group with no weekly day has no first lesson: nothing to confirm, the loader does not even ask
        slot(world, fixed_today, x, J(5), 1, "2027-01-11", hour)
    for day, at in (("2027-01-11", J(6)), ("2027-01-18", J(7))):
        world.db.add(GroupAudit(org_id=world.org.id, group_id=g.id, actor_id=world.owner.id, actor_role="owner", action="lessons_start_confirmed", snapshot={"date": day}, created_at=bc.business_wall_to_utc(datetime.combine(at, time(10)))))
    world.db.commit()
    loader = ls.LedgerLoader(world.db, str(world.org.id), J(8))
    loader._read_schedule(g)
    loader._read_schedule(other)
    assert (loader._facts_of(g).confirmed_start, loader._facts_of(other).confirmed_start) == (J(18), None)

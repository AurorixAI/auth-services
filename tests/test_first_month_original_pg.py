"""ALGO-94 by the way of a person (PostgreSQL): the schedule of a group is written down in the evening of the first lesson (11.01.2027, 18:00 after Monday's lesson of 15:00): Monday «from 18.01», Wednesday and Friday «from 11.01».

Hand: a student from 13.01 has Wed 13, 20, 27 + Fri 15, 22, 29 + Mon 18, 25 = 8 lessons of 13 in the month (Mon 4, Wed 4, Fri 5) = 800 000 x 8 / 13 = 492 000 (it was 8 of 11 = 582 000: Monday counted from 18.01 only).
"""
from datetime import date

import pytest

from tests.money1b_helpers import add, clock_at, fresh_student
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pay_due_helpers import status_page
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import led, no_exams, part, stand, written_down  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date
JAN = D(2027, 1, 1)


def the_week_written_in_the_evening(w, fixed_today):
    g = stand(w, fixed_today, price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    with clock_at("18:00"):
        for weekday, valid_from in ((1, "2027-01-18"), (3, "2027-01-11"), (5, "2027-01-11")):
            written_down(w, fixed_today, g, D(2027, 1, 11), valid_from, weekday)
    return g


def the_student(w, fixed_today, g, day=D(2027, 1, 13)):
    fixed_today(day)
    s = fresh_student(w, "Ученик")
    add(w, s, group=g, mode="add", pay_from=day.isoformat())
    return s


def test_chain_a_the_card_and_the_payments_page_show_the_share_of_13(world, fixed_today):
    g = the_week_written_in_the_evening(world, fixed_today)
    s = the_student(world, fixed_today, g)
    fixed_today(D(2027, 1, 20))
    assert part(led(world, s, g, D(2027, 1, 20)), JAN) == (492_000, "lessons", 8, 13)
    m = membership(world, s, g)
    card = owner(world).get(f"{API}/org/memberships/{m.id}/payments/preview").json()["due"]
    assert card["unpaid"] == 492_000, card
    rows = [r for r in status_page(world, "all")["items"] if r["membership_id"] == str(m.id)]
    assert [r["unpaid"] for r in rows] == [492_000]


def test_chain_b_the_monday_of_the_first_week_is_counted_for_a_student_written_before_the_schedule(pg_session, clock):
    """The payroll (from the price of the student, 50 %, the divisor of the centre 12): the student is written at 10:00 on 11.01, the schedule at 18:00 (Mon «from 18.01», Wed / Fri «from 11.01»).  The first schedule describes
    the work the group already does, so Monday 18.01 is IN his price: the held lesson is counted, 800 000 x 50 % / 12 = 33 333, nothing waits for a decision (before: Monday was a lesson outside his price, «ждёт решения», 0)."""
    from tests.money1b_helpers import fresh_student, set_schedule
    from tests.ops_helpers import client
    from tests.payroll_b1_helpers import build, calc, choose, hold, line_of

    w, g, people, members = build(pg_session, clock, students=0, price=800_000, slots=[], block={"accounting_start_date": "2027-01-01"})
    set_schedule(w, [], g)          # the helper world brings a Mon / Wed / Fri of its own; the group of this test has no schedule until the evening of 11.01
    clock.set("2027-01-11 10:00")
    s = fresh_student(w, "Ученик")
    r = client(w, "owner").post(f"{API}/org/groups/{g.id}/students/{s.id}", params={"mode": "add"}, json={"pay_from": "2027-01-11"})
    assert r.status_code == 200, r.text
    clock.set("2027-01-11 18:00")
    ids = {}
    for weekday, valid_from in ((1, "2027-01-18"), (3, "2027-01-11"), (5, "2027-01-11")):
        r = client(w, "owner").post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": "15:00", "endTime": "16:00", "validFrom": valid_from, "format": "offline"})
        assert r.status_code == 201, r.text
        ids[weekday] = r.json()["id"]
    from tests.money1b_helpers import account
    from tests.test_pay2_api_pg import membership as _m
    choose(w, "held")
    clock.set("2027-01-18 18:00")
    hold(w, g, [s], "2027-01-18", ids[1])
    clock.set("2027-01-31 12:00")
    line = line_of(calc(w, "2027-01", w.A), s)
    assert (line["counted"], line["undecided"], line["amount"]) == (1, 0, 33_333), line

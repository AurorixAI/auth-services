"""ALGO-94, round two (FIRST_MONTH_THEORY section 13) by the way of a person (PostgreSQL): the agreement sees the schedule as it was written - a participation closed by a leaving at the moment it closed, an open one and one closed by a
transfer as it stands now; a day that never gave a lesson is not in it.  January 2027, price 800 000, the common month from the 1st; the sums are counted by hand: ``(amount, basis, lessons of the student, lessons of the month)``.
"""
from datetime import date

import pytest

from src.auth import money_reconcile as mr
from tests.money1b_helpers import add, clock_at, fresh_student
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import led, leave, no_exams, paid, part, stand, stopped, written_down  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date
JAN = D(2027, 1, 1)


def night(w):
    """The nightly reconciliation of the centre (it recounts every account and compares it with what is kept): the items it found."""
    with clock_at("23:30"):
        return mr.run(w.db, apply=True, only=[w.org.id])["items"]


def group_with_monday(w, fixed_today, name="5А"):
    g = stand(w, fixed_today, name=name, price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    with clock_at("09:00"):
        written_down(w, fixed_today, g, D(2027, 1, 11), "2027-01-11", 1)
    return g


def written_at(w, fixed_today, g, day, weekday, valid_from, hour):
    """The slot is added through the route at ``hour`` o'clock (two groups of one teacher must not meet at the same time)."""
    fixed_today(day)
    r = owner(w).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": f"{hour:02d}:00", "endTime": f"{hour + 1:02d}:00", "validFrom": valid_from, "format": "offline"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def student_left_on_the_first_day(w, fixed_today, g, refund=None):
    """Written 10:00, paid 10:30, left 20:00 of the day of the first lesson."""
    fixed_today(D(2027, 1, 11))
    s = fresh_student(w, "Ушёл")
    with clock_at("10:00"):
        add(w, s, group=g, mode="add", pay_from="2027-01-11")
    with clock_at("10:30"):
        paid(w, fixed_today, s, g, 800_000, D(2027, 1, 11))
    leave(w, fixed_today, g, s, D(2027, 1, 11), hhmm="20:00", refund=refund)
    return s


def test_chain_a_left_on_the_day_and_the_days_written_the_next_morning_do_not_move_the_closed_sum(world, fixed_today):
    """Only Monday was written when he left (the refund of 600 000 is paid out: 1 of 4 = 200 000 is kept).  Wed / Fri written next morning change nothing in his account (before: 62 000)."""
    g = group_with_monday(world, fixed_today)
    s = student_left_on_the_first_day(world, fixed_today, g, refund=600_000)
    assert part(led(world, s, g, D(2027, 1, 11)), JAN) == (200_000, "lessons", 1, 4)
    assert night(world) == []
    with clock_at("12:00"):
        for weekday, valid_from in ((3, "2027-01-13"), (5, "2027-01-15")):
            written_down(world, fixed_today, g, D(2027, 1, 12), valid_from, weekday)
    after = led(world, s, g, D(2027, 1, 12))
    assert part(after, JAN) == (200_000, "lessons", 1, 4) and (after.debt, after.advance) == (0, 0)
    assert night(world) == []


def test_chain_b_left_on_the_day_and_a_day_taken_off_the_next_morning_do_not_move_the_closed_sum(world, fixed_today):
    """Mon, Wed, Fri written 09:00; he left 20:00 (1 of 13 = 62 000); the Friday is stopped next morning «from 15.01» (no lesson of it was ever given): the closed sum stays."""
    g = stand(world, fixed_today, price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    with clock_at("09:00"):
        ids = {wd: written_down(world, fixed_today, g, D(2027, 1, 11), "2027-01-11", wd) for wd in (1, 3, 5)}
    s = student_left_on_the_first_day(world, fixed_today, g)
    assert part(led(world, s, g, D(2027, 1, 11)), JAN) == (62_000, "lessons", 1, 13)
    with clock_at("09:00"):
        stopped(world, fixed_today, g, D(2027, 1, 12), "2027-01-15", ids[5])
    assert part(led(world, s, g, D(2027, 1, 12)), JAN) == (62_000, "lessons", 1, 13)
    assert night(world) == []


def test_chain_c_transferred_out_on_the_day_and_the_days_written_the_next_morning_the_two_groups_make_one_month(world, fixed_today):
    """A transfer pays no cash out: the old group (Mon written, Wed / Fri written next morning) is by the schedule now, 1 of 13 = 62 000, the new one (Mon / Wed / Fri, from 12.01) 8 of 13 = 492 000: 554 000 together (not 692 000)."""
    a = group_with_monday(world, fixed_today, "А")
    b = stand(world, fixed_today, name="Б", price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    with clock_at("09:00"):
        for weekday in (1, 3, 5):
            written_at(world, fixed_today, b, D(2027, 1, 11), weekday, "2027-01-11", 17)
    fixed_today(D(2027, 1, 11))
    s = fresh_student(world, "Перевод")
    with clock_at("10:00"):
        add(world, s, group=a, mode="add", pay_from="2027-01-11")
    with clock_at("10:30"):
        paid(world, fixed_today, s, a, 800_000, D(2027, 1, 11))
    fixed_today(D(2027, 1, 11))
    add(world, s, group=b, mode="transfer", at="20:00", from_group_id=str(a.id))
    with clock_at("12:00"):
        for weekday, valid_from in ((3, "2027-01-13"), (5, "2027-01-15")):
            written_down(world, fixed_today, a, D(2027, 1, 12), valid_from, weekday)
    old, new = led(world, s, a, D(2027, 1, 12)), led(world, s, b, D(2027, 1, 12))
    assert (part(old, JAN), part(new, JAN)) == ((62_000, "lessons", 1, 13), (492_000, "lessons", 8, 13))
    assert part(old, JAN)[0] + part(new, JAN)[0] == 554_000
    assert night(world) == []


def test_chain_d_a_day_corrected_before_its_first_lesson_by_the_real_route_is_a_thursday_from_the_beginning(world, fixed_today):
    """Mon, Wed, Fri written 09:00 on 11.01; 09:10 the Friday is moved to Thursday «from 12.01» through the route (its first lesson would be 15.01).  A student from 13.01: Mon 18, 25 + Wed 13, 20, 27 + Thu 14, 21, 28 = 8 of 12
    (Mon 4 + Wed 4 + Thu 4) = 533 000 (before: 8 of 13 = 492 000: the month counted five Fridays)."""
    g = stand(world, fixed_today, price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    with clock_at("09:00"):
        ids = {wd: written_down(world, fixed_today, g, D(2027, 1, 11), "2027-01-11", wd) for wd in (1, 3, 5)}
    with clock_at("09:10"):
        fixed_today(D(2027, 1, 11))
        r = owner(world).put(f"{API}/org/schedule/lessons/{ids[5]}/recurrence", json={"effectiveFrom": "2027-01-12", "dayOfWeek": 4, "reason": "Опечатка в дне"})
        assert r.status_code == 200, r.text
    fixed_today(D(2027, 1, 13))
    s = fresh_student(world, "Ученик")
    with clock_at("10:00"):
        add(world, s, group=g, mode="add", pay_from="2027-01-13")
    fixed_today(D(2027, 1, 20))
    assert part(led(world, s, g, D(2027, 1, 20)), JAN) == (533_000, "lessons", 8, 12)
    assert night(world) == []

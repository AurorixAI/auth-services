"""ALGO-72 Б-IV (W1 of Г16): in the window of a LEAVING, ``LeaveMoney.refundable`` equals ``advance`` - whatever the pause (none; in the first days of the participation, where the row of the list holds a «floor» and says
«можно вернуть 0»; ahead of today), in the personal period and in the mode «Пакеты» - and ``expected_refundable = refundable`` goes through the leaving without 409 (the window of a leaving sends the number it was shown).

Hand numbers (LESSONS 137 / 144).  The common month from the 1st, 800 000, Mon + Wed, November 2026 (Mon 2 9 16 23 30, Wed 4 11 18 25), the student comes Thu 12.11 (no lesson that day), leaves the same day at 12:30:
  none                 (the row of the list: the period 744 000 - 444 000 = 300 000 advance) paid 744 000, no lesson is charged to a student who leaves on a day without a lesson -> advance 744 000, refundable 744 000
  first days 12-15     paid 444 000: the row of the list says refundable 0 (the floor: the pause alone keeps the period from beginning); the leaving closes the stay on 12.11 - no period -> advance 444 000 = refundable 444 000
  ahead 20-30          paid 444 000: the row says 266 000; the leaving: advance 444 000 = refundable 444 000
The personal period: paid 800 000, the pause 12-12.11 -> the row says refundable 0; the leaving: 800 000 = 800 000.
«Пакеты» (the group Tue + Thu, a package of 12 lessons = 600 000, the student paid 600 000 on 3.11, the lessons 3, 5, 10.11 held = 3 x 66 667 = 200 000, 29.10 is before the count; the leaving 12.11 at 12:30, before the lesson of 15:00): advance 400 000 = refundable 400 000, with a pause 12-13.11 and with a pause ahead 17-18.11 too."""
from datetime import date

import pytest

from tests.money1b_helpers import account, clock_at
from tests.pg_world import pg_session, world  # noqa: F401  (fixtures)
from tests.single_read_world import mark_many, regime_block
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, needs_pg, pay, put_pause, row_of  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_ledger_freeze_a_pg import no_exams as _ne  # noqa: F401
from tests.test_ledger_freeze_a_pg import THU, TUE, paid, stand, student
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(180)]
D = date


def leave_with_refund(w, g, s, m, want, day=D(2026, 11, 12)):
    """The window shows ``money`` of the leaving; the leaving sends ``expected_refundable`` = what was shown: no 409."""
    base = f"{API}/org/groups/{g.id}/students/{s.id}"
    with clock_at("12:30"):
        money = owner(w).get(f"{base}/leave-preview").json()["memberships"][0]["money"]
    assert money["refundable"] == money["advance"] == want, money
    action = {"membership_id": str(m.id), "action": "refund", "method": "cash", "expected_refundable": money["refundable"], "expected_advance": money["advance"]}
    with clock_at("12:30"):
        r = owner(w).post(f"{base}/leave", json={"settle": [action]})
    assert r.status_code == 200, r.text
    assert account(w, m.id, day).advance == 0          # the whole advance went back


@pytest.mark.parametrize("name, paid_sum, first, row_refundable", [
    ("none", 744_000, None, 300_000),
    ("first_days", 444_000, ("2026-11-12", "2026-11-15"), 0),
    ("ahead", 444_000, ("2026-11-20", "2026-11-30"), 266_000),
])
def test_w1_common_month_the_leaving_refundable_equals_advance(world, fixed_today, name, paid_sum, first, row_refundable):
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, paid_sum, D(2026, 11, 12))
    if first:
        put_pause(world, m, *first)
    assert account(world, m.id, D(2026, 11, 12)).refundable == row_refundable          # the row of the list (the open participation)
    leave_with_refund(world, g, s, m, paid_sum)


def test_w1_personal_period_the_leaving_refundable_equals_advance(world, fixed_today):
    g = centre(world, fixed_today, personal=True)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 800_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-12")
    assert account(world, m.id, D(2026, 11, 12)).refundable == 0
    leave_with_refund(world, g, s, m, 800_000)


@pytest.mark.parametrize("first", [None, ("2026-11-12", "2026-11-13"), ("2026-11-17", "2026-11-18")], ids=["none", "pause_now", "pause_ahead"])
def test_w1_packages_the_leaving_refundable_equals_advance(world, fixed_today, first):
    g = stand(world, fixed_today, **regime_block("pk"))
    s = student(world, fixed_today, g, "Пакет", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 600_000, D(2026, 11, 3))
    for day, lesson in ((D(2026, 10, 29), THU), (D(2026, 11, 3), TUE), (D(2026, 11, 5), THU), (D(2026, 11, 10), TUE)):
        fixed_today(day)
        mark_many(world, g, {s: "present"}, day, lesson, "17:00")
    fixed_today(D(2026, 11, 12))
    m = membership(world, s, g)
    if first:
        put_pause(world, m, *first)
    leave_with_refund(world, g, s, m, 400_000)


@pytest.mark.parametrize("name, today, first, want", [
    # the leaving LATER than the entry while a pause still holds: 17.11 is a day of the pause 12-20 - no lesson of the student was charged, the stay closes: advance 444 000 = refundable 444 000
    ("leaves_later_the_pause_holds", D(2026, 11, 17), ("2026-11-12", "2026-11-20"), 444_000),
    # the pause ended YESTERDAY (12-22.11), today Mon 23.11 has its lesson (10:00, before the leaving at 12:30): one lesson of nine is the stay's = 800 000 / 9 = 88 889 -> 89 000; 444 000 - 89 000 = 355 000
    ("pause_ended_yesterday_lesson_today", D(2026, 11, 23), ("2026-11-12", "2026-11-22"), 355_000),
], ids=["leaves_later_the_pause_holds", "pause_ended_yesterday_lesson_today"])
def test_w1_cells_of_a_later_leaving_refundable_equals_advance(world, fixed_today, name, today, first, want):
    """VI-5: the cells of the leaving that the first pack lacked - a leaving LATER than the entry while a pause holds, and «the pause ended yesterday, today a lesson»."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    put_pause(world, m, *first)
    fixed_today(today)
    leave_with_refund(world, g, s, m, want, day=today)

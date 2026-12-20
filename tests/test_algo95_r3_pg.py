"""ALGO-95 / ALGO-102, the fixes after the review of the code (ALGO95_R3_SPEC): every item is a world with numbers worked out by hand, red on 35b9aa8b.  January 2027 (1.01 is a Friday), price 800 000."""
from datetime import date

import pytest

from tests.money1b_helpers import clock_at
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import led, leave, no_exams, paid, part, stand, stopped  # noqa: F401  (fixtures)
from tests.test_lessons_start_pg import SLOTS, card, cancelled_rows, day_off, late_group, lines, put, schedule_of, student_from, summary  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date


def refund_world(world, fixed_today):
    """Mon / Fri from 04.01, a student paid 800 000, left on 12.01 and a refund of 100 000 stands in the group (so the money check holds its transaction); 20.01 (Wednesday) is a day off given earlier."""
    g = late_group(world, fixed_today, start_day=D(2027, 1, 4), written=D(2026, 12, 28), weekdays=(1, 5), hours=(15, 17))
    s = student_from(world, fixed_today, g, "Ученик", today=D(2026, 12, 28), pay_from="2027-01-04")
    paid(world, fixed_today, s, g, 800_000, D(2027, 1, 5))
    day_off(world, fixed_today, D(2027, 1, 20), on=D(2027, 1, 6))
    leave(world, fixed_today, g, s, D(2027, 1, 12), hhmm="10:00", refund=None)
    fixed_today(D(2027, 1, 12))
    with clock_at("11:00"):
        assert owner(world).post(f"{API}/org/memberships/{membership(world, s, g).id}/refunds", json={"amount": 100_000, "method": "cash", "reason": "Ушёл"}).status_code == 201
    return g, s


def test_k1_a_new_day_over_a_day_off_of_the_centre_is_written_when_the_group_holds_a_refund(world, fixed_today):
    """Wednesday 13.01 is added; Wednesday 20.01 is a day off given before: the day is written (201, 3 days in the schedule) and the lesson of 20.01 is cancelled as a holiday (it was a 500 and nothing written)."""
    g, _ = refund_world(world, fixed_today)
    fixed_today(D(2027, 1, 13))
    with clock_at("09:00"):
        r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": 3, "startTime": "18:00", "endTime": "19:00", "validFrom": "2027-01-13", "format": "offline"})
    assert r.status_code == 201, r.text
    assert len(schedule_of(world, g)) == 3 and cancelled_rows(world, g) == [("2027-01-20", "holiday")]
    assert [w["code"] for w in r.json()["warnings"]] == ["DAY_OFF_CANCELLED"]          # the sentence of the cancellation is still in the answer


def test_k1_stopping_a_day_is_written_when_the_group_holds_a_refund(world, fixed_today):
    """Friday is stopped from 20.01 (the usual road of the stop): 200 and the stop stands - the same group, the same check."""
    g, _ = refund_world(world, fixed_today)
    fixed_today(D(2027, 1, 13))
    with clock_at("09:00"):
        r = owner(world).post(f"{API}/org/schedule/lessons/{SLOTS[5]}/recurrence/end", json={"effectiveFrom": "2027-01-20", "reason": "Курс закончен", "groupId": str(g.id)})
    assert r.status_code == 200, r.text

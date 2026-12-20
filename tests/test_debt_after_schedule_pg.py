"""ALGO-102 p.2: a new weekly day and the stop of one that leave a DEBT over money already handed out write the line ``DEBT_AFTER_SCHEDULE`` («Долг после правки расписания») of the journal of money - a fact, no window, the
action is never refused.  January 2027 (Mon 4 11 18 25, Wed 6 13 20 27, Fri 1 8 15 22 29), price 800 000, the common month from the 1st; the sums are counted by hand."""
from datetime import date

import pytest

from src.models.auth import OrgMoneyAudit
from tests.money1b_helpers import add, clock_at, fresh_student
from tests.ops_helpers import clock  # noqa: F401  (fixture)
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import led, no_exams, stand  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date
LINE = "debt_after_schedule_change"


def slot(w, g, weekday, hour, at, valid_from="2027-01-11"):
    with clock_at(at):
        r = owner(w).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": f"{hour}:00", "endTime": f"{hour + 1}:00", "validFrom": valid_from, "format": "offline"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def refunded_world(w, fixed_today, first_days):
    """11.01 09:00: the schedule is written (the days of ``first_days`` = ``[(weekday, hour)]``).  12.01 (the day after): the student (pays from 12.01 - the period has begun) is added at 09:05, pays 800 000 at 09:06; the
    advance is given back at 09:08 (``refund``)."""
    g = stand(w, fixed_today, name="5А", price=800_000, slots=[], start="2027-01-01", day=D(2027, 1, 5))
    fixed_today(D(2027, 1, 11))
    ids = {wd: slot(w, g, wd, hour, "09:00") for wd, hour in first_days}
    fixed_today(D(2027, 1, 12))
    s = fresh_student(w, "Ученик")
    with clock_at("09:05"):
        add(w, s, group=g, mode="add", pay_from="2027-01-12")
    m = membership(w, s, g).id
    with clock_at("09:06"):
        assert owner(w).post(f"{API}/org/memberships/{m}/payments", json={"amount": 800_000, "paid_on": "2027-01-12", "method": "cash"}).status_code == 201
    return g, s, m, ids


def lines_of(w):
    w.db.expire_all()
    return w.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == w.org.id, OrgMoneyAudit.action == LINE).order_by(OrgMoneyAudit.occurred_at).all()


def refund(w, m, amount):
    with clock_at("09:08"):
        r = owner(w).post(f"{API}/org/memberships/{m}/refunds", json={"amount": amount, "method": "cash", "reason": "ушёл"})
    assert r.status_code == 201, r.text


def test_a_new_day_that_raises_the_sum_over_a_refund_is_a_line_not_a_refusal(world, fixed_today):
    """Mon 15:00 written on 11.01 at 09:00; the student pays from 12.01: Mon 18, 25 = 2/4 = 400 000, he paid 800 000 and was given back 400 000.  On 12.01 at 09:10 Wed is written (an original day: written on the day after the first):
    Mon 18, 25 + Wed 13, 20, 27 = 5/8 = 500 000 - a debt of 100 000 over the refund.  The day is written (201), the line says it."""
    g, s, m, ids = refunded_world(world, fixed_today, [(1, 15)])
    refund(world, m, 400_000)
    assert lines_of(world) == []
    slot(world, g, 3, 16, "09:10", "2027-01-12")
    (line,) = lines_of(world)
    assert line.details["total"] == 100_000 and line.details["membershipId"] == str(m) and line.details["groupId"] == str(g.id) and line.details["kind"] == "schedule"
    assert line.details["text"] == "Долг после правки расписания: новый день расписания, 100\u00a0000\u00a0сум" and line.actor_id == world.owner.id
    assert led(world, s, g, D(2027, 1, 31)).debt == 100_000
    with clock_at("10:00"):
        rows = owner(world).get(f"{API}/org/payments/decisions", params={"from": "2027-01-01", "to": "2027-01-31"}).json()["rows"]
    mine = [r for r in rows if r["kind"] == LINE]
    assert len(mine) == 1 and mine[0]["kind_label"] == "Долг после правки расписания" and mine[0]["debt_after"] == 100_000 and mine[0]["student_name"].startswith("Ученик")


def test_the_stop_of_a_day_that_never_gave_a_lesson_raises_the_sum_and_writes_the_line(world, fixed_today):
    """Mon / Wed / Fri written at 09:00 «from 11.01»: the student (from 12.01) has Wed 13, 20, 27 + Fri 15, 22, 29 + Mon 18, 25 = 8/13 = 492 000; he paid 800 000 and was given back 308 000.  At 09:10 Friday is stopped
    «from 13.01» (it never gave a lesson: it is no day of the group): 5/8 = 500 000 - a debt of 8 000 over the refund."""
    g, s, m, ids = refunded_world(world, fixed_today, [(1, 15), (3, 16), (5, 17)])
    assert led(world, s, g, D(2027, 1, 31)).advance == 308_000
    refund(world, m, 308_000)
    with clock_at("09:10"):
        r = owner(world).post(f"{API}/org/schedule/lessons/{ids[5]}/recurrence/end", json={"effectiveFrom": "2027-01-13", "reason": "Вписана по ошибке"})
    assert r.status_code == 200, r.text
    (line,) = lines_of(world)
    assert line.details["total"] == 8_000 and line.details["text"] == "Долг после правки расписания: остановка дня расписания с 13.01, 8\u00a0000\u00a0сум"
    assert led(world, s, g, D(2027, 1, 31)).debt == 8_000


def test_nobody_holds_handed_out_money_no_line_and_the_road_is_the_old_one(world, fixed_today):
    g, s, m, ids = refunded_world(world, fixed_today, [(1, 15)])          # paid 800 000, nothing given back
    slot(world, g, 3, 16, "09:10", "2027-01-12")
    assert lines_of(world) == [] and led(world, s, g, D(2027, 1, 31)).debt == 0


def test_an_administrator_without_the_money_right_writes_the_day_too_the_line_is_written_and_nobody_is_asked(world, fixed_today):
    """A fact is never refused: the administrator without the right adds the day (201), the debt of 100 000 is in the journal of money, his answer carries no sum."""
    from tests.pg_world import make_client

    g, s, m, ids = refunded_world(world, fixed_today, [(1, 15)])
    refund(world, m, 400_000)
    with clock_at("09:10"):
        r = make_client(world, user=world.admin).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": 3, "startTime": "16:00", "endTime": "17:00", "validFrom": "2027-01-12", "format": "offline"})
    assert r.status_code == 201 and "100000" not in r.text and "100 000" not in r.text, r.text
    (line,) = lines_of(world)
    assert line.details["total"] == 100_000 and line.actor_id == world.admin.id and line.details["actorRole"] == "admin"

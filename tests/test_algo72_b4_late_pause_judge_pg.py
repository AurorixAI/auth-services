"""ALGO-72 Б-IV (Г13 + Г14) through the routes of the product (PostgreSQL): «the judge of the day of a refund» (``bl.stood_input``) takes ALL the pauses of the participation with their present dates, and the cancellation of a
pause refuses a growth of the excess that the block of confirmation cannot express.

World (hand-counted, LESSONS 137 and 144): the common month from the 1st, 800 000 a month, the group meets Mon + Wed.  November 2026 (1.11 is a Sunday): Mon 2 9 16 23 30, Wed 4 11 18 25 = 9 lessons.  The student is
written down Thu 12.11 (no lesson that day), pays 444 000 that day: the lessons 16, 18, 23, 25, 30 = 5 of 9 = 800 000 x 5 / 9 = 444 444 -> 444 000.

THE PAUSE AHEAD (Г14-1, Г13 case 3): on 12.11 the pause 20-30.11 takes the lessons 23, 25, 30 -> 16, 18 stay = 2 of 9 = 177 778 -> 178 000; refundable 444 000 - 178 000 = 266 000; the refund 266 000 that day is LEGAL (the
product asks for it, the window shows 266 000).  What stays on the account: 444 000 - 266 000 = 178 000 = the price of the period.  The judge of the day 12.11 must see the pause (it is there NOW): the excess 0.
Every row below is a pause action after that refund, on «today» 12.11 and on 17.11 (the judge is dated by the refund, 12.11, both ways: the sums do not depend on «today»):
  cancel the pause           the lessons 16, 18, 23, 25, 30 = 444 000 -> refundable 0 -> excess 266 000, the debt grows by 266 000 as well -> the BLOCK 266 000 (with the confirmation: the debt 266 000)
  shorten from the END 20-25  16, 18, 30 = 3 of 9 = 266 667 -> 267 000 -> refundable 177 000 -> excess 89 000 -> REFUSED 89 000
  shift forward 25-30         16, 18, 23 = 3 of 9 -> 267 000 -> excess 89 000 -> REFUSED 89 000
  shorten from the START 24-30  16, 18, 23 = 3 of 9 -> 267 000 -> excess 89 000 -> REFUSED 89 000
  shift back 18-28            16, 30 = 2 of 9 -> 178 000 -> excess 0 -> passes (charged 178 000, advance 0)
  lengthen 18-30              16 = 1 of 9 = 88 889 -> 89 000 -> refundable 355 000 -> excess 0 -> passes (charged 89 000, advance 444 000 - 266 000 - 89 000 = 89 000)

TWO PAUSES (Г14-2): 12-15.11 (no lesson) + 16-30.11 (all the lessons): no period, refundable 444 000, the refund 444 000 is legal.  Cancelling the second one on 13.11: the period begins 16.11 (the pause 12-15 holds it
till then) -> TODAY (13.11) the debt is 0, but the excess is 444 000 (the floor of the pause 12-15 is 444 000: refundable 0) -> the block cannot say it -> REFUSED 444 000.

Г13 cases (1) and (2): the table of ``test_algo72_b3_pause_refund_chain_pg`` (the four rows that were strict-xfail).  Г14-3 (a KNOWN limitation, not fixed): a leaving AFTER the refund cuts the pause and the judge opens the stay
again.
"""
from datetime import date

import pytest

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from tests.money1b_helpers import account, clock_at
from tests.pg_world import pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, needs_pg, pay, put_pause, refund  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_algo72_b3_pause_refund_chain_pg import BREAKS, NEEDS, assert_refused, code, create, over_now, patch, paused, start, void
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(180)]
D = date
AHEAD = ("2026-11-20", "2026-11-30")
# (action, outcome, the sum of the refusal / the block, charged after, advance after)
AHEAD_ROWS = [
    ("void", "block", 266_000, 444_000, 0),
    ("short_end", "refuse", 89_000, None, None),
    ("shift_fwd", "refuse", 89_000, None, None),
    ("short_start", "refuse", 89_000, None, None),
    ("shift_back", "ok", 0, 178_000, 0),
    ("extend", "ok", 0, 89_000, 89_000),
]
AHEAD_NEW = {"short_end": ("2026-11-20", "2026-11-25"), "shift_fwd": ("2026-11-25", "2026-11-30"), "short_start": ("2026-11-24", "2026-11-30"),
             "shift_back": ("2026-11-18", "2026-11-28"), "extend": ("2026-11-18", "2026-11-30")}


@pytest.mark.parametrize("today", [D(2026, 11, 12), D(2026, 11, 17)], ids=lambda d: f"today{d.day}")
@pytest.mark.parametrize("action, outcome, amount, charged, advance", AHEAD_ROWS, ids=[r[0] for r in AHEAD_ROWS])
def test_g14_1_the_pause_ahead_after_the_refund_x_the_action(world, fixed_today, today, action, outcome, amount, charged, advance):
    g, s, m, pid = start(world, fixed_today, first=("2026-11-20", "2026-11-30"))
    assert account(world, m.id, D(2026, 11, 12)).refundable == 266_000          # the window «Вернуть» shows 266 000 for a pause ahead
    refund(world, m, 266_000, expected=266_000, expect=201)
    fixed_today(today)
    assert paused(world, m) == [AHEAD]
    if action == "void":
        call = lambda dry=False, confirm=None: void(world, pid, dry=dry, confirm=confirm)          # noqa: E731
    else:
        call = lambda dry=False: patch(world, pid, *AHEAD_NEW[action], dry=dry)          # noqa: E731
    before = paused(world, m)
    if outcome == "ok":
        for dry in (True, False):
            r = call(dry)
            assert r.status_code == 200, (dry, r.text)
            assert not r.json().get("issued")
        led = account(world, m.id, today)
        assert (led.charged, led.debt, led.advance) == (charged, 0, advance)
        assert over_now(world, m, today) == 0
    elif outcome == "refuse":
        for dry in (True, False):
            assert_refused(call(dry), amount)
        assert paused(world, m) == before
        assert over_now(world, m, today) == 0
    else:
        probe = call(True)
        assert probe.status_code == 200 and probe.json()["issued"]["total"] == amount, probe.text
        r = call(False)
        assert r.status_code == 409 and code(r) == NEEDS and r.json()["detail"]["issued"]["total"] == amount, r.text
        assert paused(world, m) == before
        done = call(False, confirm=[{"membershipId": d["membershipId"], "debt": d["debt"]} for d in probe.json()["issued"]["debts"]])
        assert done.status_code == 200, done.text
        led = account(world, m.id, today)
        assert (led.charged, led.debt, led.advance) == (charged, amount, advance)          # the debt is confirmed: 444 000 - (444 000 - 266 000) = 266 000


def test_g13_3_the_refund_that_the_product_allows_is_not_an_excess_the_same_day(world, fixed_today):
    """The refund of the pause ahead: legal today, and the judge of that day sees the pause (the excess 0 right after the write; the code before: 266 000)."""
    g, s, m, pid = start(world, fixed_today, first=("2026-11-20", "2026-11-30"))
    refund(world, m, 266_000, expected=266_000, expect=201)
    assert over_now(world, m, D(2026, 11, 12)) == 0
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.charged, led.debt, led.advance, led.refundable) == (178_000, 0, 0, 0)
    assert refund(world, m, 1_000, dry=True).status_code in (409, 422)          # nothing more may leave


def test_g14_2_two_pauses_cancelling_the_second_after_the_whole_refund_is_refused_with_444_000(world, fixed_today):
    g, s, m, pid = start(world, fixed_today, first=("2026-11-12", "2026-11-15"))
    second = put_pause(world, m, "2026-11-16", "2026-11-30")["pause"]["id"]
    assert account(world, m.id, D(2026, 11, 12)).refundable == 444_000
    refund(world, m, 444_000, expected=444_000, expect=201)
    fixed_today(D(2026, 11, 13))
    assert account(world, m.id, D(2026, 11, 13)).debt == 0
    for dry in (True, False):
        r = void(world, second, dry=dry)
        assert_refused(r, 444_000)
    assert paused(world, m) == [("2026-11-12", "2026-11-15"), ("2026-11-16", "2026-11-30")]
    fixed_today(D(2026, 11, 16))
    led = account(world, m.id, D(2026, 11, 16))
    assert (led.charged, led.debt, led.advance) == (0, 0, 0)          # the pauses stand: no period, no debt - the refusal kept it so
    # a confirmation does not open the way (the refusal has no block to confirm), and the pause that comes BEFORE is free: nothing handed out depends on it
    fixed_today(D(2026, 11, 13))
    r = void(world, second, confirm=[])
    assert r.status_code == 409 and code(r) == BREAKS, r.text


def test_g13_two_pauses_one_before_and_one_after_the_day_of_the_refund_no_lessons_no_excess(world, fixed_today):
    """12-13.11 (before / on the day) + 14-30.11 (after the day): no lesson is billable, the refund 444 000 is legal, the judge of 12.11 (all the pauses) finds no excess."""
    g, s, m, pid = start(world, fixed_today, first=("2026-11-12", "2026-11-13"))
    put_pause(world, m, "2026-11-14", "2026-11-30")
    assert account(world, m.id, D(2026, 11, 12)).refundable == 444_000
    refund(world, m, 444_000, expected=444_000, expect=201)
    assert over_now(world, m, D(2026, 11, 12)) == 0
    fixed_today(D(2026, 11, 20))
    led = account(world, m.id, D(2026, 11, 20))
    assert (led.charged, led.debt, led.advance) == (0, 0, 0)


def test_g14_3_a_leaving_after_the_refund_cuts_the_pause_and_the_judge_opens_the_stay_again_a_KNOWN_limitation(world, fixed_today):
    """Г14-3, NOT fixed in this release (ALGO-87): the pause 12-30.11, the refund 444 000 on 12.11 (legal: no lesson), the leaving on 17.11 cuts the pause to 12-17.11 and the stay is closed on 17.11; the judge of
    the day 12.11 sees the stay open and the pause cut: the lessons 18, 23, 25, 30 = 4 of 9 x 800 000 = 355 556 -> 356 000 «return» although the debt is 0 (the stay ended, nothing is charged after 17.11).  The number is
    pinned so that a change of the judge is seen; the night reconciliation of the leavers with a pause must stay off while this stands."""
    g, s, m, pid = start(world, fixed_today, first=("2026-11-12", "2026-11-30"))
    refund(world, m, 444_000, expected=444_000, expect=201)
    fixed_today(D(2026, 11, 17))
    with clock_at("09:00"):
        r = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(m.id), "action": "keep"}]})
    assert r.status_code == 200, r.text
    assert account(world, m.id, D(2026, 11, 17)).debt == 0
    assert over_now(world, m, D(2026, 11, 17)) == 356_000

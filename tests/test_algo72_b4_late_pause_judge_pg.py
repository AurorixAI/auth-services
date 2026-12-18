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
from tests.test_algo72_b3_pause_refund_chain_pg import NEEDS, code, create, over_now, patch, paused, start, void
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(180)]
D = date
AHEAD = ("2026-11-20", "2026-11-30")
# (action, outcome, the sum of the refusal / the block, charged after, advance after)
AHEAD_ROWS = [
    ("void", "block", 266_000, 444_000, 0),
    ("short_end", "block", 89_000, 267_000, 0),
    ("shift_fwd", "block", 89_000, 267_000, 0),
    ("short_start", "block", 89_000, 267_000, 0),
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
        call = lambda dry=False, confirm=None: patch(world, pid, *AHEAD_NEW[action], dry=dry, confirm=confirm)          # noqa: E731
    before = paused(world, m)
    if outcome == "ok":
        for dry in (True, False):
            r = call(dry)
            assert r.status_code == 200, (dry, r.text)
            assert not r.json().get("issued")
        led = account(world, m.id, today)
        assert (led.charged, led.debt, led.advance) == (charged, 0, advance)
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
    assert refund(world, m, 1_000, dry=True).status_code == 422          # nothing more may leave


def test_g14_2_two_pauses_cancelling_the_second_after_the_whole_refund_asks_444_000_from_16_11(world, fixed_today):
    """Was: refused 409 PAUSE_BREAKS_REFUND with 444 000 («без этой паузы …»).  Now (Д-2а, table 5.2): the window says 444 000; nothing is written without the list; the confirmed cancel passes and the debt comes 16.11."""
    g, s, m, pid = start(world, fixed_today, first=("2026-11-12", "2026-11-15"))
    second = put_pause(world, m, "2026-11-16", "2026-11-30")["pause"]["id"]
    assert account(world, m.id, D(2026, 11, 12)).refundable == 444_000
    refund(world, m, 444_000, expected=444_000, expect=201)
    fixed_today(D(2026, 11, 13))
    assert account(world, m.id, D(2026, 11, 13)).debt == 0
    probe = void(world, second, dry=True)
    assert probe.status_code == 200 and probe.json()["issued"]["total"] == 444_000, probe.text
    r = void(world, second, confirm=[])
    assert r.status_code == 409 and code(r) == NEEDS and r.json()["detail"]["issued"]["total"] == 444_000, r.text          # an empty list confirms nothing
    assert paused(world, m) == [("2026-11-12", "2026-11-15"), ("2026-11-16", "2026-11-30")]
    done = void(world, second, confirm=[{"membershipId": d["membershipId"], "debt": d["debt"]} for d in probe.json()["issued"]["debts"]])
    assert done.status_code == 200, done.text
    fixed_today(D(2026, 11, 16))
    led = account(world, m.id, D(2026, 11, 16))
    assert (led.charged, led.debt) == (444_000, 444_000)          # the period begins 16.11: the debt is the sum of the window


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
    assert over_now(world, m, D(2026, 11, 17)) == 0          # MONEY-ISSUED Д-1.2: the judge does not open the stay again (was 356 000, the KNOWN limitation of Г14-3): a participation that ended after the refund stays ended


# ---------------------------------------------------------------------------------------- Г14-4 (а): the property over the worlds of the machine check
from collections import defaultdict  # noqa: E402

from types import SimpleNamespace  # noqa: E402

from src.models.auth import Group, MembershipPause, StudentGroup  # noqa: E402
from src.auth.payments_service import PaymentService  # noqa: E402
from tests.single_read_world import build_world, centre_entries, pairs_by_regime  # noqa: E402

PINNED_COUNTS: dict = {
    ('cm', 12, True): (2, 0),
    ('cm', 13, False): (5, 0),
    ('cm', 16, False): (7, 1),
    ('cm', 16, True): (3, 0),
    ('cm2pk', 16, False): (4, 0),
    ('cm2pk', 16, True): (7, 0),
    ('pk', 12, False): (3, 0),
    ('pk', 12, True): (4, 0),
    ('pk', 13, False): (5, 0),
    ('pk', 13, True): (3, 0),
    ('pk', 16, False): (14, 0),
    ('pk', 16, True): (18, 2),
    ('pk2cm', 16, False): (18, 1),
    ('pk2cm', 16, True): (20, 2),
    ('pp', 12, False): (1, 0),
    ('pp', 12, True): (2, 0),
    ('pp', 13, True): (1, 0),
    ('pp', 16, False): (2, 0),
    ('pp', 16, True): (2, 0),
}          # key -> (refunds of the whole «можно вернуть» accepted, of them with a pause AHEAD of today), measured in Д-3 (VI-5): every refund is 201 (asserted), the counter is a check
WORLDS = defaultdict(list)
for _c in pairs_by_regime():
    WORLDS[(_c.regime, _c.today, _c.a2)].append(_c)


@pytest.mark.slow
@pytest.mark.parametrize("key", sorted(WORLDS), ids=lambda k: f"{k[0]}-d{k[1]}-{'two' if k[2] else 'one'}")
def test_g14_4a_a_refund_the_product_accepts_leaves_no_excess_right_after_the_write(world, fixed_today, key):
    """Г14-4 (а): in every world of the machine check, a refund of the whole «можно вернуть» of a participation that the product ACCEPTS leaves ``outflows_over_limit`` of that participation at 0 right after the write
    (the refund is the first member of ``refund_limit`` of its own day, so the judge of that day and the product agree).  The counter (the number of accepted refunds and of those with a pause AHEAD of «today») is
    printed and held above a threshold by ``test_g14_4a_the_worlds_hold_pauses_ahead_so_the_counter_is_not_empty``."""
    regime, today, _a2 = key
    built = build_world(world, fixed_today, WORLDS[key], today=today, regime=regime)
    org = str(world.org.id)
    day = built.today
    ref = centre_entries(PaymentService(world.db), org, day)          # the participations the centre lists (the ones that can be refunded)
    taken = ahead = 0
    for mid, entry in sorted(ref.items(), key=lambda kv: str(kv[0])):
        limit = entry.ledger.refundable
        if limit <= 0:
            continue
        pauses = world.db.query(MembershipPause).filter(MembershipPause.membership_id == mid, MembershipPause.voided_at.is_(None)).all()
        with clock_at("23:30"):          # MONEY-ISSUED Д-1: the judge reads the MOMENT of a refund; the clock of a real centre does not go back, and the world was built up to 17:40 (a leaving, a transfer): the refund comes after them
            r = owner(world).post(f"{API}/org/memberships/{mid}/refunds", json={"amount": limit, "method": "cash", "reason": "проверка", "expected_refundable": limit})
        assert r.status_code == 201, f"{key}: {mid}: the refund of the whole «можно вернуть» {limit} was refused with {r.status_code} {r.text[:160]} - a defect, not a skip"          # Д-3 VI-5
        taken += 1
        ahead += any(p.first_day > day for p in pauses)
        assert over_now(world, SimpleNamespace(id=mid), day) == 0, f"{key}: {mid}: a refund of {limit} was accepted and stands above the limit"
    assert (taken, ahead) == PINNED_COUNTS[key], (key, taken, ahead)          # Д-3 VI-5: the counter is a check, not a print


def test_g14_4a_the_worlds_hold_pauses_ahead_so_the_counter_is_not_empty():
    """Г14-4 (а): the property above is worth something only while the worlds HOLD a pause that begins after «today»: the accepted refunds with such a pause are COUNTED by the property test (pinned above) and their number is at least
    5 here - a check, not a print (VI-5); the cells of the worlds that hold such a pause are counted too."""
    cells = [c for v in WORLDS.values() for c in v]
    assert sum(c.pause == "after" and c.bst == "active" for c in cells) >= 5
    assert set(PINNED_COUNTS) == set(WORLDS) and sum(ahead for _taken, ahead in PINNED_COUNTS.values()) >= 5, sum(ahead for _taken, ahead in PINNED_COUNTS.values())


def test_g14_5_two_payments_the_pause_ahead_the_refund_then_cancelling_one_payment_is_refused(world, fixed_today):
    """Г14-5: two payments of 222 000 (444 000), the pause ahead 20-30.11, the refund 266 000 (legal: 444 000 - 178 000).  Cancelling ONE payment: paid 222 000, the period 178 000, refundable 44 000, the refund stands 222 000
    above it; the debt: 178 000 - (222 000 - 266 000) = 222 000 -> the code REFUSES (VOID_BREAKS_REFUND, a hard refusal of the payment path; the same before and after the Б-IV rule)."""
    g, s, m, pid = start(world, fixed_today, paid=222_000, first=AHEAD)
    pay(world, m, 222_000, D(2026, 11, 12))
    refund(world, m, 266_000, expected=266_000, expect=201)
    from src.models.auth import StudentPayment
    world.db.expire_all()
    first = world.db.query(StudentPayment).filter_by(membership_id=m.id, voided_at=None).order_by(StudentPayment.created_at).first()
    url = f"{API}/org/payments/{first.id}/void"
    for params in ({"dry_run": "true"}, {}):          # FINDING (the spec said «block 222 000»): the cancellation of a PAYMENT has its own, harder rule - the refusal is 409 VOID_BREAKS_REFUND, on the probe and on the write
        r = owner(world).post(url, params=params, json={"reason": "ошибка"})
        assert r.status_code == 409 and code(r) == "VOID_BREAKS_REFUND", r.text
    world.db.expire_all()
    assert world.db.query(StudentPayment).filter_by(membership_id=m.id, voided_at=None).count() == 2          # nothing was cancelled
    assert over_now(world, m, D(2026, 11, 12)) == 0

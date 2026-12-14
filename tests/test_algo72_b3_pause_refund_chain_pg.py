"""ALGO-72 Б3-1 (the pack Б-III) through the routes of the product (PostgreSQL): a pause written AFTER a refund (created, edited, taken off) must not leave the money handed out above «можно вернуть» - the measure is the
GROWTH OF THE EXCESS of the refunds (``bl.outflows_over_limit``, the floor of the pause included), not the growth of the charge or the debt «today».

World (hand-counted, LESSONS 137 and 144): the common month from the 1st, 800 000 a month, the group meets Mon + Wed 10:00.  November 2026 (1.11 is a Sunday): Mon 2 9 16 23 30, Wed 4 11 18 25 = 9 lessons.
The student is written down Thu 12.11 (no lesson that day), «today» is 12.11, he pays 444 000 that day: the lessons 16, 18, 23, 25, 30 = 5 of 9 = 800 000 x 5 / 9 = 444 444 -> 444 000.
A pause takes lessons out of the price: 12-20.11 takes 16, 18 -> 3 lessons = 266 667 -> 267 000 (the period begins 21.11); 12-25.11 takes 16, 18, 23, 25 -> 1 lesson = 88 889 -> 89 000; 12-30.11 takes all: no period;
12-12.11 and 12-15.11 take no lesson: 5 lessons = 444 000, the period begins 13.11 / 16.11 (the FLOOR: while a pause alone keeps the period from beginning, its sum is not «можно вернуть»).
  pause 12-30.11  -> refundable 444 000;   pause 12-20.11 -> 444 000 - 267 000 = 177 000;   pause 12-25.11 -> 444 000 - 89 000 = 355 000;   pause 12-12.11 or 12-15.11 -> 444 000 - 444 000 = 0.

The two walks round the aim of Б2 (the opinion of the full check of Opus on e4104f6), each a chain of two legal steps:
  OBHOD-1  the pause 12-30.11, the refund 444 000 (legal: no period), the pause edited to 12-12.11: the period begins 13.11 with 444 000, the money for it is already given back: the excess 444 000 (the debt on 16.11: 444 000);
  OBHOD-2  the pause 12-20.11, the refund 177 000 (legal), the pause edited to 12-15.11: the period 444 000 begins 16.11, the account holds 444 000 - 177 000 = 267 000: the debt 177 000 on 16.11.
  The measure «the charge of TODAY grew» sees neither (12.11: the period has not begun: 0 -> 0).  The measure «the excess of the refunds grew» sees both: 0 -> 444 000 and 0 -> 177 000.

The table (LESSONS 269 п.1) - the action with the pause x the money already handed out; every row is a test (the expectation in numbers is in ``ROWS``):
  create the pause 12-12.11 (a second payment of 300 000 lies as an advance: 744 000 paid)   refund none / 150 000 (part) / 300 000 (all, = refundable)  -> passes, the excess 0
  lengthen 12-20 -> 12-25.11 (refundable 177 000 -> 355 000)                               refund none / 88 000 / 177 000 -> passes
  shorten from the START 12-30 -> 14-30.11 (12.11 and 13.11 are payable again, no lesson there: the charge 0)  refund none / 222 000 / 444 000 -> passes
  shorten from the END 12-30 -> 12-20.11 (refundable 444 000 -> 177 000)                  none passes; 222 000: 222 000 - 177 000 = 45 000 over -> refused 45 000; 444 000: 444 000 - 177 000 = 267 000 -> refused 267 000
  shift 12-20 -> 14-22.11 (12.11 is payable: the period begins 12.11, the lessons 16, 18 are still in the pause: 267 000, refundable 177 000)  none / 88 000 / 177 000 -> passes
  take the pause 12-30.11 off (the period 444 000 begins 12.11, refundable 0)             none passes; 222 000 -> block 222 000; 444 000 -> block 444 000 (a debt after the confirmation: the same sums)
"""
from datetime import date

import pytest

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth import payment_status as ps
from src.models.auth import MembershipPause, OrgMoneyAudit, StudentRefund
from tests.money1b_helpers import account
from tests.pg_world import pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, needs_pg, pay, put_pause, refund, row_of  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(120)]
D = date
NB = " "
BREAKS = "PAUSE_BREAKS_REFUND"
NEEDS = "ISSUED_DEBTS_REQUIRED"


def paused(w, m):
    w.db.expire_all()
    return sorted((p.first_day.isoformat(), p.last_day.isoformat()) for p in w.db.query(MembershipPause).filter_by(membership_id=m.id, voided_at=None).all())


def over_now(w, m, day):
    """The excess of the refunds over «можно вернуть» in the world of the account as it is (the very judge of the night)."""
    w.db.expire_all()
    loader = ls.LedgerLoader(w.db, str(w.org.id), day)
    loader.load_facts([m.id])
    return sum(x.over for x in bl.outflows_over_limit(loader.build_input(m.id)))


def start(w, fixed_today, *, paid=444_000, first=None):
    g = centre(w, fixed_today)
    s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    pay(w, m, paid, D(2026, 11, 12))
    pause_id = put_pause(w, m, *first)["pause"]["id"] if first else None
    return g, s, m, pause_id


def patch(w, pause_id, first, last, *, dry=False):
    return owner(w).patch(f"{API}/org/pauses/{pause_id}", params={"dry_run": "true"} if dry else {}, json={"first_day": first, "last_day": last, "reason": "Болезнь"})


def create(w, m, first, last, *, dry=False):
    return owner(w).post(f"{API}/org/memberships/{m.id}/pauses", params={"dry_run": "true"} if dry else {}, json={"first_day": first, "last_day": last, "reason": "Болезнь"})


def void(w, pause_id, *, dry=False, confirm=None):
    body = {"reason": "ошибка"}
    if confirm is not None:
        body["confirmDebts"] = confirm
    return owner(w).post(f"{API}/org/pauses/{pause_id}/void", params={"dry_run": "true"} if dry else {}, json=body)


def code(r):
    d = r.json().get("detail")
    return d.get("code") if isinstance(d, dict) else d


def assert_refused(r, amount):
    assert r.status_code == 409 and code(r) == BREAKS, r.text
    text = r.json()["detail"]["message"] if "message" in r.json()["detail"] else str(r.json()["detail"])
    assert f"{amount // 1000}{NB}{amount % 1000:03d}{NB}сум" in text, text          # the refusal names the sum
    assert "уже возвращены" in text


# ---------------------------------------------------------------------------------------- the two walks of Opus
def test_obhod_1_the_pause_30_cut_to_the_first_day_after_the_whole_refund_is_refused_with_444_000(world, fixed_today):
    g, s, m, pid = start(world, fixed_today, first=("2026-11-12", "2026-11-30"))
    assert account(world, m.id, D(2026, 11, 12)).refundable == 444_000          # no period: the whole payment can go back
    refund(world, m, 444_000, expected=444_000, expect=201)
    for dry in (True, False):
        r = patch(world, pid, "2026-11-12", "2026-11-12", dry=dry)
        print("OBHOD-1 dry" if dry else "OBHOD-1 write", r.status_code, code(r), str(r.json())[:300])
        assert_refused(r, 444_000)
    assert paused(world, m) == [("2026-11-12", "2026-11-30")]          # nothing written
    fixed_today(D(2026, 11, 16))
    led = account(world, m.id, D(2026, 11, 16))
    assert (led.charged, led.debt, led.advance) == (0, 0, 0)          # the pause stands as it was: 16.11 no period, no debt
    assert over_now(world, m, D(2026, 11, 16)) == 0


def test_obhod_2_the_pause_20_cut_to_15_after_the_refund_177_000_is_refused_with_177_000(world, fixed_today):
    g, s, m, pid = start(world, fixed_today, first=("2026-11-12", "2026-11-20"))
    refund(world, m, 177_000, expected=177_000, expect=201)
    for dry in (True, False):
        r = patch(world, pid, "2026-11-12", "2026-11-15", dry=dry)
        print("OBHOD-2 dry" if dry else "OBHOD-2 write", r.status_code, code(r), str(r.json())[:300])
        assert_refused(r, 177_000)
    assert paused(world, m) == [("2026-11-12", "2026-11-20")]
    fixed_today(D(2026, 11, 16))
    led = account(world, m.id, D(2026, 11, 16))
    assert (led.charged, led.debt, led.advance) == (0, 0, 267_000)          # 16.11: the pause stands, 21.11 the period 267 000 begins: nothing owed
    # the way out the text names: take the refund back, then the pause may be cut (the debt is then 0: 444 000 paid)
    fixed_today(D(2026, 11, 12))
    refund_id = world.db.query(StudentRefund).filter_by(membership_id=m.id, voided_at=None).one().id
    r = owner(world).post(f"{API}/org/refunds/{refund_id}/void", json={"reason": "ошибка"})
    assert r.status_code in (200, 201), r.text
    assert patch(world, pid, "2026-11-12", "2026-11-15").status_code == 200
    fixed_today(D(2026, 11, 16))
    led = account(world, m.id, D(2026, 11, 16))
    assert (led.charged, led.debt, led.advance) == (444_000, 0, 0)


@pytest.mark.parametrize("today", [D(2026, 11, 12), D(2026, 11, 14)])
def test_cancel_after_the_whole_refund_blocks_444_000(world, fixed_today, today):
    g, s, m, pid = start(world, fixed_today, first=("2026-11-12", "2026-11-30"))
    refund(world, m, 444_000, expected=444_000, expect=201)
    fixed_today(today)
    assert void(world, pid, dry=True).json()["issued"]["total"] == 444_000
    r = void(world, pid)
    assert r.status_code == 409 and code(r) == NEEDS and r.json()["detail"]["issued"]["total"] == 444_000, r.text
    assert paused(world, m) == [("2026-11-12", "2026-11-30")]


# ---------------------------------------------------------------------------------------- the table: action x the money handed out
ROWS = [
    # (action, kind, expected outcome, the sum of the refusal / the block, advance after at 12.11, charged after at 12.11)
    ("create", "none", "ok", 0, 744_000, 0), ("create", "part", "ok", 0, 594_000, 0), ("create", "all", "ok", 0, 444_000, 0),
    ("extend", "none", "ok", 0, 444_000, 0), ("extend", "part", "ok", 0, 356_000, 0), ("extend", "all", "ok", 0, 267_000, 0),
    ("short_start", "none", "ok", 0, 444_000, 0), ("short_start", "part", "ok", 0, 222_000, 0), ("short_start", "all", "ok", 0, 0, 0),
    ("short_end", "none", "ok", 0, 444_000, 0), ("short_end", "part", "refuse", 45_000, None, None), ("short_end", "all", "refuse", 267_000, None, None),
    ("shift", "none", "ok", 0, 177_000, 267_000), ("shift", "part", "ok", 0, 89_000, 267_000), ("shift", "all", "ok", 0, 0, 267_000),
    ("void", "none", "ok", 0, 0, 444_000), ("void", "part", "block", 222_000, None, None), ("void", "all", "block", 444_000, None, None),
]
P0 = {"create": None, "extend": ("2026-11-12", "2026-11-20"), "short_start": ("2026-11-12", "2026-11-30"), "short_end": ("2026-11-12", "2026-11-30"), "shift": ("2026-11-12", "2026-11-20"), "void": ("2026-11-12", "2026-11-30")}
NEW = {"create": ("2026-11-12", "2026-11-12"), "extend": ("2026-11-12", "2026-11-25"), "short_start": ("2026-11-14", "2026-11-30"), "short_end": ("2026-11-12", "2026-11-20"), "shift": ("2026-11-14", "2026-11-22")}
GIVEN = {"create": {"none": 0, "part": 150_000, "all": 300_000}, "void": {"none": 0, "part": 222_000, "all": 444_000}, "short_start": {"none": 0, "part": 222_000, "all": 444_000},
         "short_end": {"none": 0, "part": 222_000, "all": 444_000}, "extend": {"none": 0, "part": 88_000, "all": 177_000}, "shift": {"none": 0, "part": 88_000, "all": 177_000}}


FALSE_REFUSAL = pytest.mark.xfail(strict=True, reason="FINDING Б3-1: by hand nothing is lost (the lessons 16.. stay in the pause, the charge today is 0 / 267 000 and the account holds it), but the judge of the refund's own day "
                                  "(``stood_input``) does not know a pause that begins AFTER that day (14.11 > 12.11): it counts the period 444 000 as begun and the refund as over the limit - the same judge the night uses; "
                                  "the rule refuses the edit with the excess (the sum in the words: 222 000 / 444 000 / 88 000 / 177 000)")
ROW_MARKS = {("short_start", "part"), ("short_start", "all"), ("shift", "part"), ("shift", "all")}


@pytest.mark.parametrize("action, kind, outcome, amount, advance, charged",
                         [pytest.param(*r, id=f"{r[0]}-{r[1]}", marks=[FALSE_REFUSAL] if (r[0], r[1]) in ROW_MARKS else []) for r in ROWS])
def test_the_table_action_x_money_handed_out(world, fixed_today, action, kind, outcome, amount, advance, charged):
    g, s, m, pid = start(world, fixed_today, paid=744_000 if action == "create" else 444_000, first=P0[action])
    given = GIVEN[action][kind]
    if given:
        refund(world, m, given, expect=201)          # the refund is judged by the real rule: the numbers above are what the pause allows
    assert over_now(world, m, D(2026, 11, 12)) == 0
    if action == "create":
        call = lambda dry=False: create(world, m, *NEW[action], dry=dry)          # noqa: E731
    elif action == "void":
        call = lambda dry=False, confirm=None: void(world, pid, dry=dry, confirm=confirm)          # noqa: E731
    else:
        call = lambda dry=False: patch(world, pid, *NEW[action], dry=dry)          # noqa: E731
    before = paused(world, m)
    if outcome == "ok":
        for dry in (True, False):
            r = call(dry)
            assert r.status_code in (200, 201), (dry, r.text)
            assert not r.json().get("issued")
        led = account(world, m.id, D(2026, 11, 12))
        assert (led.advance, led.charged, led.debt) == (advance, charged, 0)
        assert over_now(world, m, D(2026, 11, 12)) == 0
    elif outcome == "refuse":
        for dry in (True, False):
            assert_refused(call(dry), amount)
        assert paused(world, m) == before
        assert over_now(world, m, D(2026, 11, 12)) == 0
    else:
        probe = call(True)
        assert probe.status_code == 200 and probe.json()["issued"]["total"] == amount, probe.text
        r = call(False)
        assert r.status_code == 409 and code(r) == NEEDS and r.json()["detail"]["issued"]["total"] == amount, r.text
        assert paused(world, m) == before
        done = call(False, confirm=[{"membershipId": d["membershipId"], "debt": d["debt"]} for d in probe.json()["issued"]["debts"]])
        assert done.status_code == 200, done.text
        led = account(world, m.id, D(2026, 11, 12))
        assert (led.charged, led.debt) == (444_000, amount)


# ---------------------------------------------------------------------------------------- cases that must NOT be refused
def test_lengthening_and_a_pause_of_a_participation_without_refunds_pass_as_before(world, fixed_today):
    g, s, m, pid = start(world, fixed_today, first=("2026-11-12", "2026-11-20"))
    assert patch(world, pid, "2026-11-12", "2026-11-12").status_code == 200          # nothing was given back: the edit that moves the period to 13.11 is free
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.advance, led.refundable, led.debt) == (444_000, 0, 0)

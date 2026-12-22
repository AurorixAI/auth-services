"""ALGO-72 Б-VI (Г20 + Г21): ONE rule of the confirmation of a debt over the money handed out, for every road under the watch (PostgreSQL, the routes of the product, hand-counted numbers - LESSONS 137, 144, 269).

THE RULE (21.1): the block of confirmation takes the whole NET GROWTH of the excess of the money handed out over «можно вернуть» (the sum of the excesses after minus before; an excess that only moves from one refund to
another is not a growth), NOT the growth of the debt «today».  A debt that appears later is in the block too: the block says how much of it is «сейчас» (``now``, the growth of the debt today) and how much «позже»
(``totalLater``).  No refusal «позже» exists: the confirmed line stands (``recalc_issued.standing``) for as much as the account owes on the day, so a future debt does not stand until the period begins.

World (the common month from the 1st, 800 000 a month, the group meets Mon + Wed 10:00, November 2026: Mon 2 9 16 23 30, Wed 4 11 18 25 = 9 lessons; the student comes Thu 12.11 - no lesson that day):
  from 12.11 the lessons 16 18 23 25 30 = 5 of 9 = 800 000 x 5 / 9 = 444 444 -> 444 000.
  LATER (the period has not begun): payments 300 000 + 144 000 on 12.11, the pause 12-20.11 takes 16 and 18 -> billable 23 25 30 = 3 of 9 = 266 667 -> 267 000 (the period begins 21.11), refundable 444 000 - 267 000 = 177 000,
          the refund 177 000 (legal).  On 13.11: charged 0, debt 0, advance 267 000.
  NOW (the period is going): payments 444 000 + 300 000 on 12.11, no pause: charged 444 000 from 12.11, refundable 744 000 - 444 000 = 300 000, the refund 300 000 (legal).  On 13.11: charged 444 000, debt 0, advance 0.
The action x the world (every row: the probe says the block, the write without the confirmation is 409 ISSUED_DEBTS_REQUIRED and writes nothing, the write with it passes and the books stand):
  void the payment 144 000 (LATER)       paid 300 000: refundable 300 000 - 267 000 = 33 000; the refund 177 000 stands 144 000 above; debt today 0 -> block 144 000 = 0 now + 144 000 later; 21.11 the debt 144 000
  void the payment 300 000 (NOW)         paid 444 000: refundable 0; excess 300 000; debt today 444 000 - (444 000 - 300 000) = 300 000 -> 300 000 now + 0 later
  replace 144 000 by 100 000 (LATER)     paid 400 000: refundable 133 000; excess 44 000 -> 0 + 44 000;   replace 300 000 by 100 000 (NOW): paid 544 000: refundable 100 000; excess 200 000 -> 200 000 + 0
  the price of the group 800 000 -> 900 000 from 01.11 (LATER)   3 of 9 x 900 000 = 300 000; refundable 144 000; excess 33 000 -> 0 + 33 000;   (NOW) 5 of 9 x 900 000 = 500 000; refundable 244 000; excess 56 000 -> 56 000 + 0
  the price of the student 900 000 from 12.11: the same numbers as the group price
  an opening debt 100 000 dated 01.11 (LATER)   the account of 12.11 owes 267 000 + 100 000: refundable 77 000; excess 100 000; the debt today is covered by the money (267 000 left over 100 000) -> 0 + 100 000; (NOW) charge 544 000, refundable 200 000, excess 100 000, debt today 544 000 - 444 000 = 100 000 -> 100 000 + 0
  the day off taken off (LATER)  the pause 12-20, the day off 23.11 cancels the lesson 23.11: 25 30 = 2 of 9 = 177 778 -> 178 000 (the lesson 23.11 is a deduction of 89 000), refundable 444 000 - 178 000 = 266 000, the refund 266 000;
                                 the day off is taken off: the lesson 23.11 counts again: 267 000, refundable 177 000, excess 89 000 -> 0 + 89 000
"""
import json
from datetime import date

import pytest

from src.auth import money_reconcile as mr
from src.auth import recalc_issued as ri
from src.models.auth import MembershipPause, OrgMoneyAudit, StudentPayment
from tests.no_sum import without_ids
from tests.money1b_helpers import account, clock_at
from tests.money_issued_helpers import standing_days_of
from tests.pg_world import make_client, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, needs_pg, pay, put_pause, refund  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_algo72_b3_pause_refund_chain_pg import code, over_now, paused
from tests.test_algo72_b5_forgiveness_watch_pg import stands
from tests.test_ledger_freeze_b_pg import dated_price, set_price
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]
D = date
NB = "\u00a0"
NEEDS = "ISSUED_DEBTS_REQUIRED"
LATER_DAY = D(2026, 11, 21)          # the first day of the period of the pause 12-20.11
SPLIT_SHIPPED = True          # Д-2б 2.10: the fields ``now`` / ``later`` of the block and of every row (``laterFrom``: the day the rest becomes a debt)
LINES = ("debt_confirmed_after_correction", "debt_after_attendance_mark", "debt_confirmed_undone", "recalc_removed_with_debt")


# ----------------------------------------------------------------------------------------------------------------- the two worlds
def later_world(w, fixed_today, *, name="Аля", g=None):
    """LATER: payments 300 000 + 144 000, the pause 12-20.11, the refund 177 000, «today» 13.11 (see the module)."""
    g = g or centre(w, fixed_today)
    s = enrol(w, fixed_today, g, name)
    m = membership(w, s, g)
    pay(w, m, 300_000, D(2026, 11, 12))
    pay(w, m, 144_000, D(2026, 11, 12))
    put_pause(w, m, "2026-11-12", "2026-11-20")
    refund(w, m, 177_000, expected=177_000, expect=201)
    fixed_today(D(2026, 11, 13))
    led = account(w, m.id, D(2026, 11, 13))
    assert (led.charged, led.debt, led.advance) == (0, 0, 267_000) and over_now(w, m, D(2026, 11, 13)) == 0
    return g, s, m


def now_world(w, fixed_today, *, name="Аля", g=None):
    """NOW: payments 444 000 + 300 000, no pause, the refund 300 000, «today» 13.11."""
    g = g or centre(w, fixed_today)
    s = enrol(w, fixed_today, g, name)
    m = membership(w, s, g)
    pay(w, m, 444_000, D(2026, 11, 12))
    pay(w, m, 300_000, D(2026, 11, 12))
    refund(w, m, 300_000, expected=300_000, expect=201)
    fixed_today(D(2026, 11, 13))
    led = account(w, m.id, D(2026, 11, 13))
    assert (led.charged, led.debt, led.advance) == (444_000, 0, 0) and over_now(w, m, D(2026, 11, 13)) == 0
    return g, s, m


def over_world(w, m, day):
    """The excess of the money handed out in the world the WATCH reads (the deductions of the centre counted: ``worlds_of`` with the recalculation) - the number the block is made of."""
    from src.auth import billing_ledger as bl

    w.db.expire_all()
    world_of = ri.worlds_of(w.db, w.org.id, [m.id], transfers=True)[str(m.id)]
    return sum(x.over for x in bl.outflows_over_limit(world_of.inp))


def payment_id(w, m, amount):
    w.db.expire_all()
    (row,) = [p for p in w.db.query(StudentPayment).filter_by(membership_id=m.id, voided_at=None).all() if p.amount == amount]
    return row.id


def journal(w, *actions):
    w.db.expire_all()
    return w.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == w.org.id, OrgMoneyAudit.action.in_(actions or LINES)).order_by(OrgMoneyAudit.occurred_at, OrgMoneyAudit.id).all()


def confirm_of(block):
    return [{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]]


def parts_of_title(block):
    """UZ-С5: the title is made of the two parts the screen shows apart - the head (the sum) and, when a part of the debt is held, the cause (why it appears) - joined by «: ».  Every answer that carries the block says them."""
    head, cause = block["titleHead"], block["titleCause"]
    assert head and head.startswith("Появится долг") and block["title"] == block["text"] == (head if cause is None else f"{head}: {cause}"), block
    assert (cause is None) == (block["later"] == 0), ("the cause is there exactly when a part of the debt is held", block)
    return head, cause


def expect_block(call, total, now, later, ok, needs=NEEDS):
    """THE shape of a row: the probe (200) names the block ``total`` = ``now`` + ``later``; the write without the confirmation is 409 ISSUED_DEBTS_REQUIRED with the same block; the write with it passes with ``ok``."""
    probe = call(True)
    assert probe.status_code == 200, probe.text
    block = probe.json()["issued"]
    assert block is not None and block["total"] == total, ("the block of the probe", block)
    parts_of_title(block)
    if SPLIT_SHIPPED:          # Д-2б 2.10: the sum, the confirmation and the books are the rule of Д-2а; the words «сейчас / позже» of the block are the pack Д-2б
        assert (block["now"], block["later"]) == (now, later), ("the split now / later", block)
        assert all(r["now"] + r["later"] == r["debt"] for r in block["lines"])
    refused = call(False)
    assert refused.status_code == 409 and code(refused) == needs and refused.json()["detail"]["issued"]["total"] == total, refused.text
    assert parts_of_title(refused.json()["detail"]["issued"]) == parts_of_title(block)          # the 409 says the same words as the probe
    done = call(False, confirm_of(block))
    assert done.status_code == ok, done.text
    assert done.json()["issued"]["total"] == total
    parts_of_title(done.json()["issued"])
    return block


def alive(w, m):
    """What the records of the membership say that is ALIVE (the journal less «снято»)."""
    w.db.expire_all()
    return sum(line.debt for line in ri.confirmed_lines(w.db, w.org.id).get(str(m.id), []))


def books(w, s, g, m, *, today, debt_today, debt_on_day=None, day=None):
    """The books after a confirmed write: the debt of «today», the debt on the day the period begins, the excess (it stays: the money is given back), and nothing stands unconfirmed (the night finds nothing)."""
    led = account(w, m.id, today)
    assert led.debt == debt_today, ("the debt today", led.debt)
    assert stands(w, s, g)[0] == 0, "the night would find a debt that stands and is not confirmed"
    if debt_on_day is not None:
        assert account(w, m.id, day).debt == debt_on_day, ("the debt on the day the period begins", account(w, m.id, day).debt)


def void_payment(w, pid, *, dry=False, confirm=None):
    body = {"reason": "Внесено по ошибке", **({"confirmDebts": confirm} if confirm is not None else {})}
    return owner(w).post(f"{API}/org/payments/{pid}/void", params={"dry_run": "true"} if dry else {}, json=body)


def replace_payment(w, pid, amount, *, dry=False, confirm=None):
    body = {"amount": amount, "paid_on": "2026-11-12", "method": "cash", "reason": "Опечатка в сумме", **({"confirmDebts": confirm} if confirm is not None else {})}
    return owner(w).post(f"{API}/org/payments/{pid}/replace", params={"dry_run": "true"} if dry else {}, json=body)


# ----------------------------------------------------------------------------------------------------------------- void / replace / restore a payment
def test_void_payment_later_period_not_begun_block_144_000_later(world, fixed_today):
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    fixed_today(LATER_DAY)
    books(world, s, g, m, today=LATER_DAY, debt_today=144_000)
    assert over_now(world, m, LATER_DAY) == 144_000          # the money stays given back: the debt is the family's, the line is the owner's decision


def test_void_payment_now_period_going_block_300_000_now(world, fixed_today):
    g, s, m = now_world(world, fixed_today)
    pid = payment_id(world, m, 300_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 300_000, 300_000, 0, ok=200)
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=300_000)


def test_replace_payment_smaller_later_block_44_000_later(world, fixed_today):
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: replace_payment(world, pid, 100_000, dry=dry, confirm=confirm), 44_000, 0, 44_000, ok=201)
    fixed_today(LATER_DAY)
    books(world, s, g, m, today=LATER_DAY, debt_today=44_000)


def test_replace_payment_smaller_now_block_200_000_now(world, fixed_today):
    g, s, m = now_world(world, fixed_today)
    pid = payment_id(world, m, 300_000)
    expect_block(lambda dry=False, confirm=None: replace_payment(world, pid, 100_000, dry=dry, confirm=confirm), 200_000, 200_000, 0, ok=201)
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=200_000)


def test_restore_payment_adds_money_no_block_in_both_worlds(world, fixed_today):
    """A restored payment adds money: the excess cannot grow.  Measured on the LATER world: 144 000 cancelled BEFORE the refund (paid 300 000: refundable 33 000, the refund 33 000), then restored: refundable 177 000 - nothing to confirm."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 300_000, D(2026, 11, 12))
    pay(world, m, 144_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    pid = payment_id(world, m, 144_000)
    assert void_payment(world, pid).status_code == 200
    refund(world, m, 33_000, expected=33_000, expect=201)
    fixed_today(D(2026, 11, 13))
    body = {"reason": "Вернули платёж"}
    probe = owner(world).post(f"{API}/org/payments/{pid}/restore", params={"dry_run": "true"}, json=body)
    assert probe.status_code == 200 and probe.json()["issued"] is None, probe.text
    done = owner(world).post(f"{API}/org/payments/{pid}/restore", json=body)
    assert done.status_code == 201 and done.json()["issued"] is None, done.text
    assert over_now(world, m, D(2026, 11, 13)) == 0 and journal(world) == []


# ----------------------------------------------------------------------------------------------------------------- the price of the group / of the student
def group_price(w, g, amount, *, dry=False, confirm=None):
    body = {"amount": amount, "valid_from": "2026-10-01", "note": "Исправление цены", "correction": True, "correction_reason": "Опечатка в цене", **({"confirmDebts": confirm} if confirm is not None else {})}
    return owner(w).put(f"{API}/org/groups/{g.id}/price", params={"dry_run": "true"} if dry else None, json=body)


def person_price(w, m, amount, *, dry=False, confirm=None):
    body = {"amount": amount, "valid_from": "2026-11-12", "reason": "Договорённость с семьёй", **({"confirmDebts": confirm} if confirm is not None else {})}
    return owner(w).put(f"{API}/org/memberships/{m.id}/price-override", params={"dry_run": "true"} if dry else None, json=body)


def dated(w, g):
    dated_price(w, g)          # the price of the group is a row of its own date, so that the route can CORRECT it


def test_group_price_later_block_33_000_later(world, fixed_today):
    g = centre(world, fixed_today)
    dated(world, g)
    g, s, m = later_world(world, fixed_today, g=g)
    expect_block(lambda dry=False, confirm=None: group_price(world, g, 900_000, dry=dry, confirm=confirm), 33_000, 0, 33_000, ok=200)
    fixed_today(LATER_DAY)
    books(world, s, g, m, today=LATER_DAY, debt_today=33_000)


def test_group_price_now_a_typo_correction_asks_56_000_now(world, fixed_today):
    """The row «цена группы задним числом», period going (the old test said «refused 409 PRICE_BACKDATE_WITH_PAYMENTS»; it was red already on the head of Д-1: the route is sent ``correction: true`` - «исправляю опечатку» -
    and goes on to the window, which is the theory's row).  Hand: 5 of 9 x 900 000 = 500 000 against the money 744 000 - 300 000 = 444 000: the debt of today 56 000 and the excess of the refund 56 000 (refundable 744 000 -
    500 000 = 244 000 against 300 000 given): the window says 56 000, the write without the confirmation is 409 and writes nothing, with it - passes."""
    g = centre(world, fixed_today)
    dated(world, g)
    g, s, m = now_world(world, fixed_today, g=g)
    expect_block(lambda dry=False, confirm=None: group_price(world, g, 900_000, dry=dry, confirm=confirm), 56_000, 56_000, 0, ok=200)
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=56_000)


def test_person_price_later_block_33_000_later(world, fixed_today):
    g, s, m = later_world(world, fixed_today)
    expect_block(lambda dry=False, confirm=None: person_price(world, m, 900_000, dry=dry, confirm=confirm), 33_000, 0, 33_000, ok=200)
    fixed_today(LATER_DAY)
    books(world, s, g, m, today=LATER_DAY, debt_today=33_000)


def test_person_price_now_is_refused_by_the_older_hard_rule_no_block(world, fixed_today):
    """MEASURED: the price of the student corrected backwards over a period that is going and PAID is refused 409 PRICE_BACKDATE_WITH_PAYMENTS (the rule of А8, older than the check): the NOW world never reaches the block."""
    g, s, m = now_world(world, fixed_today)
    for dry in (True, False):
        r = person_price(world, m, 900_000, dry=dry)
        assert r.status_code == 409 and code(r) == "PRICE_BACKDATE_WITH_PAYMENTS", r.text
    assert journal(world) == []


# ----------------------------------------------------------------------------------------------------------------- openings
def opening(w, m, *, dry=False, confirm=None, amount=100_000):
    body = {"debt_amount": amount, "debt_on": "2026-11-01", "reason": "Долг за прошлый курс", **({"confirmDebts": confirm} if confirm is not None else {})}
    return owner(w).put(f"{API}/org/memberships/{m.id}/opening-balance", params={"dry_run": "true"} if dry else None, json=body)


def test_opening_debt_later_block_100_000_later(world, fixed_today):
    g, s, m = later_world(world, fixed_today)
    expect_block(lambda dry=False, confirm=None: opening(world, m, dry=dry, confirm=confirm), 100_000, 0, 100_000, ok=200)
    fixed_today(LATER_DAY)
    books(world, s, g, m, today=LATER_DAY, debt_today=100_000)


def test_opening_debt_now_block_100_000_now(world, fixed_today):
    g, s, m = now_world(world, fixed_today)
    expect_block(lambda dry=False, confirm=None: opening(world, m, dry=dry, confirm=confirm), 100_000, 100_000, 0, ok=200)
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=100_000)


def test_opening_batch_later_block_100_000_later(world, fixed_today):
    import uuid

    g, s, m = later_world(world, fixed_today)
    c = owner(world)
    rows = c.get(f"{API}/org/opening-balances").json()
    version = next(r["version"] for grp in rows["groups"] for r in grp["memberships"] if r["membership_id"] == str(m.id))
    items = [{"membership_id": str(m.id), "version": version, "debt_amount": 100_000, "debt_on": "2026-11-01"}]
    pre = c.post(f"{API}/org/opening-balances/batch/preview", json={"items": items, "reason": "Долг за прошлый курс"})
    assert pre.status_code == 200, pre.text
    block = pre.json()["issued"]
    assert block is not None and block["total"] == 100_000, block
    assert not SPLIT_SHIPPED or (block["now"], block["later"], block["laterFrom"]) == (0, 100_000, "2026-11-21"), block          # Д-2б 2.10
    body = {"items": items, "reason": "Долг за прошлый курс", "digest": pre.json()["digest"], "idempotency_key": str(uuid.uuid4())}
    r = c.post(f"{API}/org/opening-balances/batch", json=body)
    assert r.status_code == 409 and code(r) == NEEDS, r.text
    r = c.post(f"{API}/org/opening-balances/batch", json={**body, "idempotency_key": str(uuid.uuid4()), "confirmDebts": confirm_of(block)})
    assert r.status_code == 200 and r.json()["issued"]["total"] == 100_000, r.text
    fixed_today(LATER_DAY)
    books(world, s, g, m, today=LATER_DAY, debt_today=100_000)


def test_opening_batch_two_students_one_block_with_both(world, fixed_today):
    """The MASS action (21.3 в): the batch of openings for TWO students of one group, each in the LATER state (100 000 + 100 000): ONE block, two lines, 200 000 = 0 now + 200 000 later, ONE confirmation; compared per student."""
    import uuid

    g, s1, m1 = later_world(world, fixed_today, name="Аля")
    fixed_today(D(2026, 11, 12))
    s2 = enrol(world, fixed_today, g, "Боря")
    m2 = membership(world, s2, g)
    pay(world, m2, 300_000, D(2026, 11, 12))
    pay(world, m2, 144_000, D(2026, 11, 12))
    put_pause(world, m2, "2026-11-12", "2026-11-20")
    refund(world, m2, 177_000, expected=177_000, expect=201)
    fixed_today(D(2026, 11, 13))
    c = owner(world)
    rows = c.get(f"{API}/org/opening-balances").json()
    versions = {r["membership_id"]: r["version"] for grp in rows["groups"] for r in grp["memberships"]}
    items = [{"membership_id": str(m.id), "version": versions[str(m.id)], "debt_amount": 100_000, "debt_on": "2026-11-01"} for m in (m1, m2)]
    pre = c.post(f"{API}/org/opening-balances/batch/preview", json={"items": items, "reason": "Долг за прошлый курс"})
    block = pre.json()["issued"]
    assert block["students"] == 2 and block["total"] == 200_000 and len(block["lines"]) == 2, block
    assert not SPLIT_SHIPPED or (block["now"], block["later"], block["laterFrom"]) == (0, 200_000, "2026-11-21") and all(r["laterFrom"] == "2026-11-21" and r["periodText"] is None for r in block["lines"]), block          # Д-2б 2.10
    assert sorted(d["debt"] for d in block["debts"]) == [100_000, 100_000]
    body = {"items": items, "reason": "Долг за прошлый курс", "digest": pre.json()["digest"], "idempotency_key": str(uuid.uuid4())}
    r = c.post(f"{API}/org/opening-balances/batch", json={**body, "confirmDebts": confirm_of(block)})
    assert r.status_code == 200 and r.json()["issued"]["total"] == 200_000, r.text
    fixed_today(LATER_DAY)
    assert account(world, m1.id, LATER_DAY).debt == 100_000 and account(world, m2.id, LATER_DAY).debt == 100_000


def test_opening_void_cannot_grow_the_excess_no_block(world, fixed_today):
    """The void of an opening DEBT takes a charge away: the excess cannot grow (measured: the opening 100 000 is confirmed, then voided - no new block, no new line)."""
    g, s, m = later_world(world, fixed_today)
    block = opening(world, m, dry=True).json()["issued"]
    done = opening(world, m, confirm=confirm_of(block))
    assert done.status_code == 200, done.text
    opening_id = done.json()["opening"]["id"]
    r = owner(world).post(f"{API}/org/opening-balances/{opening_id}/void", json={"reason": "Внесено по ошибке"})
    assert r.status_code == 200 and r.json()["issued"] is None, r.text
    assert over_now(world, m, D(2026, 11, 13)) == 0


# ----------------------------------------------------------------------------------------------------------------- the start of the accounting, a payment-less road
def test_start_of_accounting_earlier_changes_no_account_no_block(world, fixed_today):
    """Measured: the start 01.11 -> 01.10 moves no charge of a student who came 12.11 (the start of his stay decides): the block is none in the window and in the write, nothing is written."""
    g, s, m = later_world(world, fixed_today)
    c = owner(world)
    win = c.put(f"{API}/org/settings/payments", params={"dry_run": "true"}, json={"accounting_start_date": "2026-10-01"})
    assert win.status_code == 200 and win.json()["issued"] is None, win.text
    r = c.put(f"{API}/org/settings/payments", json={"accounting_start_date": "2026-10-01"})
    assert r.status_code == 200 and r.json()["issued"] is None, r.text
    assert over_now(world, m, D(2026, 11, 13)) == 0 and journal(world) == []


# ----------------------------------------------------------------------------------------------------------------- the day off, the return of a lesson, the kind of a cancellation (21.2)
def centre_recalc(w):
    r = owner(w).put(f"{API}/org/settings/payments", json={"centre_cancel_recalc": True})
    assert r.status_code == 200, r.text


def cancel_future(w, g, day, *, kind="centre"):
    from tests.payf_helpers import cancel

    cancel(w, g, "mon", day, kind=kind)


def restore_lesson(w, g, day, *, dry=False, confirm=None, who=None):
    body = {"lessonDate": day, "lessonId": "mon", "reason": "Урок был", "expectedKind": "centre", "dryRun": dry, **({"confirmDebts": confirm} if confirm is not None else {})}
    return (who or owner(w)).post(f"{API}/org/groups/{g.id}/lessons/restore", json=body)


def restore_call(w, g, day):
    return lambda dry=False, confirm=None: restore_lesson(w, g, day, dry=dry, confirm=confirm)


def lesson_world(w, fixed_today):
    """THE WORLD OF THE SECOND WATCHER.  Payments 744 000 on 12.11, no pause; the lesson of Mon 23.11 is cancelled IN ADVANCE by the centre with a recalculation (the setting is on; 800 000 / 9 = 88 889 -> 89 000 of deduction):
    charged 444 000 - 89 000 = 355 000, refundable 744 000 - 355 000 = 389 000 (the product says so), the refund 389 000 on 12.11.  On 14.11 the family pays 89 000 more (the payment is AFTER the refund: the judge of the day of the
    refund does not see it): charged 444 000 less the deduction 89 000 (``recalculated``), money 744 000 - 389 000 + 89 000 = 444 000: advance 89 000, debt 0.
    THE LESSON IS RETURNED TO THE SCHEDULE (or its kind changes to «праздник»): the deduction goes, charged 444 000, refundable 744 000 - 444 000 = 300 000 against the 389 000 given: the EXCESS GROWS by 89 000 (judge of 12.11),
    the debt of TODAY does not (the money of 14.11 covers it: 444 000 - 444 000 = 0).  The check by the growth of the debt (3b532d9) sees nothing: 201 and no trace; the rule of 21.1 says the whole 89 000: 0 now + 89 000 later.
    (The example of Г21 - the pause 12-20 + a refund of 266 000 on 13.11 - cannot be built: the product allows 177 000 on 13.11, the floor of the pause does not count the deduction; the deduction counts when the period
    begins - 21.11.  Reported.)"""
    g = centre(w, fixed_today)
    centre_recalc(w)
    s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    pay(w, m, 744_000, D(2026, 11, 12))
    cancel_future(w, g, "2026-11-23")
    assert account(w, m.id, D(2026, 11, 12)).refundable == 389_000
    refund(w, m, 389_000, expected=389_000, expect=201)
    fixed_today(D(2026, 11, 14))
    pay(w, m, 89_000, D(2026, 11, 14))
    led = account(w, m.id, D(2026, 11, 14))
    assert (led.charged, led.recalculated, led.debt, led.advance) == (444_000, 89_000, 0, 89_000) and over_world(w, m, D(2026, 11, 14)) == 0
    return g, s, m


def test_lesson_return_over_money_the_family_paid_after_the_refund_asks_nothing_then_the_cancel_of_that_payment_asks_89_000(world, fixed_today):
    """Д-2а П2 (the old test asked 89 000 at the return itself; the final rule: the growth of what the account OWES decides).  The return of the lesson raises the charge by 89 000, but the money of 14.11 (89 000, after the
    refund) covers it: owed 0 -> 0, the excess of the refund (89 000) is not asked yet - «непризнанное превышение спросит первое действие, которое создаст долг».  The SECOND step - the cancel of that payment - owes 89 000
    and asks them: 89 000, the excess of the refund of 12.11, one line of the journal."""
    g, s, m = lesson_world(world, fixed_today)
    probe = restore_lesson(world, g, "2026-11-23", dry=True)
    assert probe.status_code == 200 and probe.json().get("issued") is None, probe.text
    done = restore_lesson(world, g, "2026-11-23")
    assert done.status_code == 200 and done.json().get("issued") is None, done.text
    led = account(world, m.id, D(2026, 11, 14))
    assert (led.charged, led.debt, led.advance) == (444_000, 0, 0) and over_world(world, m, D(2026, 11, 14)) == 89_000 and journal(world, "recalc_removed_with_debt", "debt_confirmed_after_correction") == []
    pid = payment_id(world, m, 89_000)
    block = expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 89_000, 89_000, 0, ok=200)
    assert block["students"] == 1
    (line,) = journal(world, "debt_confirmed_after_correction")
    assert line.details["total"] == 89_000 and account(world, m.id, D(2026, 11, 14)).debt == 89_000 and stands(world, s, g) == (0, 89_000)


def owing_world(w, fixed_today):
    """The world of the lesson WITHOUT the payment of 14.11: the return of the lesson raises the debt by 89 000 today too."""
    g = centre(w, fixed_today)
    centre_recalc(w)
    s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    pay(w, m, 744_000, D(2026, 11, 12))
    cancel_future(w, g, "2026-11-23")
    refund(w, m, 389_000, expected=389_000, expect=201)
    fixed_today(D(2026, 11, 14))
    return g, s, m


def test_lesson_return_when_the_debt_of_today_grows_too_now_part(world, fixed_today):
    """The same world WITHOUT the payment of 14.11: the debt grows by 89 000 today too: 89 000 now + 0 later (the old answer stands)."""
    g, s, m = owing_world(world, fixed_today)
    expect_block(restore_call(world, g, "2026-11-23"), 89_000, 89_000, 0, ok=200, needs="RECALC_DEBTS_REQUIRED")
    books(world, s, g, m, today=D(2026, 11, 14), debt_today=89_000)
    (line,) = journal(world, "debt_confirmed_after_correction")          # Д-2а 2.3: the kind of the record is ONE (``recalc_removed_with_debt`` is not written any more); the lesson and its group are in the line
    assert (line.details["total"], line.details["lessonId"], line.details["lessonDate"], line.details["lessonGroupId"]) == (89_000, "mon", "2026-11-23", str(g.id)) and journal(world, "recalc_removed_with_debt") == []


def test_kind_change_over_money_the_family_paid_after_the_refund_asks_nothing(world, fixed_today):
    """The same world through the CHANGE OF THE KIND «по вине центра -> праздник» (cancellation-kind): the deduction goes, owed 0 -> 0 (the money of 14.11 covers 89 000): nothing is asked (the final rule, see the test of
    the return); the same world WITHOUT the payment of 14.11 asks 89 000 at the change itself (``test_lesson_return_when_the_debt_of_today_grows_too_now_part`` is the return, this is the kind)."""
    g, s, m = lesson_world(world, fixed_today)

    def call(dry=False, confirm=None):
        body = {"lessonDate": "2026-11-23", "lessonId": "mon", "cancellationKind": "holiday", "expectedKind": "centre", "reason": "Это был праздник", **({"confirmDebts": confirm} if confirm is not None else {})}
        return owner(world).put(f"{API}/org/groups/{g.id}/attendance/cancellation-kind", params={"dry_run": "true"} if dry else None, json=body)

    probe = call(dry=True)
    assert probe.status_code == 200 and probe.json().get("issued") is None, probe.text
    done = call()
    assert done.status_code == 200, done.text
    assert account(world, m.id, D(2026, 11, 14)).charged == 444_000 and journal(world, "recalc_removed_with_debt", "debt_confirmed_after_correction") == []


def test_kind_change_when_the_account_owes_after_it_asks_89_000_and_writes_one_line(world, fixed_today):
    """The kind of the cancellation changes to «праздник» with NO payment after the refund: owed 0 -> 89 000, the excess 89 000: the window asks 89 000 (the words of the family ``RECALC_*``), the line of the journal is
    ``debt_confirmed_after_correction`` with the lesson (``lessonId`` / ``lessonDate``) and the group of the lesson (``lessonGroupId``), the group of the line is the group of the DEBT."""
    g = centre(world, fixed_today)
    centre_recalc(world)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 744_000, D(2026, 11, 12))
    cancel_future(world, g, "2026-11-23")
    refund(world, m, 389_000, expected=389_000, expect=201)
    fixed_today(D(2026, 11, 14))

    def call(dry=False, confirm=None):
        body = {"lessonDate": "2026-11-23", "lessonId": "mon", "cancellationKind": "holiday", "expectedKind": "centre", "reason": "Это был праздник", **({"confirmDebts": confirm} if confirm is not None else {})}
        return owner(world).put(f"{API}/org/groups/{g.id}/attendance/cancellation-kind", params={"dry_run": "true"} if dry else None, json=body)

    probe = call(dry=True)
    assert probe.status_code == 200 and probe.json()["issued"]["total"] == 89_000, probe.text
    refused = call()
    assert refused.status_code == 409 and code(refused) == "RECALC_DEBTS_REQUIRED" and refused.json()["detail"]["issued"]["total"] == 89_000, refused.text
    assert call(confirm=confirm_of(probe.json()["issued"])).status_code == 200          # the answer of this road carries no ``issued`` (the confirmed list is in the journal)
    (line,) = journal(world, "debt_confirmed_after_correction")
    assert (line.details["total"], line.details["lessonId"], line.details["lessonDate"], line.details["lessonGroupId"], line.details["groupId"]) == (89_000, "mon", "2026-11-23", str(g.id), str(g.id))
    books(world, s, g, m, today=D(2026, 11, 14), debt_today=89_000)


def test_lesson_return_role_without_the_right_is_refused_without_a_sum(world, fixed_today):
    """An administrator WITHOUT the right of the money returns the lesson (in the world where the return owes 89 000): the refusal (window and write) is the code of the road with NO number (and no block), the lesson stays cancelled."""
    g, s, m = owing_world(world, fixed_today)
    admin = make_client(world, user=world.admin)
    for dry in (True, False):
        r = restore_lesson(world, g, "2026-11-23", dry=dry, who=admin)
        assert r.status_code == 409 and code(r) == "RECALC_ISSUED_NEEDS_MONEY_RIGHT", r.text
        assert "89" not in without_ids(r.json()) and "issued" not in r.json()["detail"], r.text
    assert account(world, m.id, D(2026, 11, 14)).recalculated == 89_000


def test_day_off_void_changes_no_account_in_the_common_month_no_block(world, fixed_today):
    """MEASURED: in the common month a day off takes no deduction (the lesson is not a «по вине центра» cancellation): its cancellation gives the account no growth - no block, ``issued`` is none (LATER world: the pause 12-20)."""
    g, s, m = later_world(world, fixed_today)
    fixed_today(D(2026, 11, 12))
    made = owner(world).post(f"{API}/org/days-off", json={"dateFrom": "2026-11-23", "dateTo": "2026-11-23", "reason": "Хайит"})
    assert made.status_code == 201, made.text
    before = account(world, m.id, D(2026, 11, 21))
    fixed_today(D(2026, 11, 13))
    probe = day_off_call(world, made.json()["dayOff"]["id"])(True)
    assert probe.status_code == 200 and probe.json().get("issued") is None, probe.text
    done = day_off_call(world, made.json()["dayOff"]["id"])(False)
    assert done.status_code == 200 and done.json().get("issued") is None, done.text
    after = account(world, m.id, D(2026, 11, 21))
    assert (after.charged, after.debt, after.advance) == (before.charged, before.debt, before.advance) and over_world(world, m, D(2026, 11, 13)) == 0


def day_off_call(w, day_off_id):
    def call(dry=False, confirm=None):
        body = {"reason": "Выходной отменён", **({"confirmDebts": confirm} if confirm is not None else {})}
        return owner(w).post(f"{API}/org/days-off/{day_off_id}/void", params={"dry_run": "true"} if dry else {}, json=body)
    return call


# ----------------------------------------------------------------------------------------------------------------- the debt that comes later: what the next writes do with its line (the named risk)
def test_a_line_of_a_future_debt_follows_the_money_that_comes_and_stands_when_the_period_begins(world, fixed_today):
    """Д-2а П5 (the old test said «no line is taken back by a write that followed»; the final rule: a record ACTS for the least of its sum, the excess of its refund and what the account OWES - the money that comes lowers
    what is owed, so the part it covers is taken back at once, and never «sleeps»).  LATER world, the payment 144 000 is cancelled and confirmed (the record 144 000, owed 144 000, the debt of today 0).  A payment of 10 000 on
    14.11 lowers owed to 134 000: ONE line «снято» 10 000 (before 144 000 -> after 134 000); a payment of 5 000 on 15.11: «снято» 5 000; ``standing_days`` keeps the record for what is left.  21.11 the period begins: the debt
    144 000 - 15 000 = 129 000 is owed, the record stands on all of it: the night finds nothing."""
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    first = journal(world, "debt_confirmed_after_correction")
    assert len(first) == 1 and first[0].details["total"] == 144_000
    assert alive(world, m) == 144_000          # (the day of the record is read at the end, where the period has begun and the record stands)
    taken = 0
    for day, amount in ((D(2026, 11, 14), 10_000), (D(2026, 11, 15), 5_000)):
        fixed_today(day)
        r = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": amount, "paid_on": day.isoformat(), "method": "cash"})
        assert r.status_code == 201, r.text
        assert r.json()["issued"] is None
        lines = journal(world, "debt_confirmed_undone")
        assert (lines[-1].details["debt"], lines[-1].details["before"], lines[-1].details["after"]) == (amount, 144_000 - taken, 144_000 - taken - amount)
        taken += amount
        assert sum(u.details["debt"] for u in lines) == taken, "the money that came takes back exactly its part of the record"
        assert alive(world, m) == 144_000 - taken
    fixed_today(LATER_DAY)
    assert standing_days_of(world, m) == [(D(2026, 11, 13), 144_000 - taken)], "the record keeps the day of its confirmation and stands on what is left"
    world.db.expire_all()
    led = account(world, m.id, LATER_DAY)
    assert led.debt == 129_000          # 267 000 - (300 000 + 10 000 + 5 000 - 177 000 = 138 000) = 129 000
    assert stands(world, s, g) == (0, 129_000)          # the record stands on all of it (129 000 of its 144 000 are alive): the night finds nothing


def test_a_future_line_stands_once_and_is_taken_back_once_on_the_right_sum_after_the_payment(world, fixed_today):
    """21.11 the debt 144 000 appears (the line stands 144 000); the family pays 100 000 on 22.11 -> the debt 44 000: the line is taken back ONCE, for 100 000 (before 144 000 -> after 44 000), the remaining 44 000 stand; one more
    payment of 44 000 takes back the last 44 000; the journal has exactly these two «снят» lines and the debt is 0."""
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    fixed_today(LATER_DAY)
    assert stands(world, s, g) == (0, 144_000)
    fixed_today(D(2026, 11, 22))
    r = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 100_000, "paid_on": "2026-11-22", "method": "cash"})
    assert r.status_code == 201, r.text
    (undo,) = journal(world, "debt_confirmed_undone")
    assert (undo.details["debt"], undo.details["before"], undo.details["after"]) == (100_000, 144_000, 44_000)
    assert stands(world, s, g) == (0, 44_000)
    fixed_today(D(2026, 11, 23))
    r = owner(world).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": 44_000, "paid_on": "2026-11-23", "method": "cash"})
    assert r.status_code == 201, r.text
    assert sorted((u.details["debt"], u.details["before"], u.details["after"]) for u in journal(world, "debt_confirmed_undone")) == [(44_000, 44_000, 0), (100_000, 144_000, 44_000)]
    assert stands(world, s, g) == (0, 0) and account(world, m.id, D(2026, 11, 23)).debt == 0


def test_the_night_reconciliation_understands_a_future_line_no_finding(world, fixed_today):
    """The night (``money_reconcile``) reads the standing line: on 13.11 (the debt is not owed yet) and on 21.11 (owed and confirmed) it has NO finding and no ``stands`` of the membership."""
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    for day in (D(2026, 11, 13), LATER_DAY):
        fixed_today(day)
        world.db.expire_all()
        info = []
        found = mr.reconcile_org(world.db, world.org.id, today=day, snapshots=[], info=info)
        mine = [f for f in [*found, *info] if f.subject_key.startswith(f"membership:{m.id}")]
        assert [f for f in mine if f.details.get("what") == mr.INFO_ISSUED and f.details.get("stands")] == [], (day, [f.subject_key for f in mine])
        assert stands(world, s, g)[0] == 0, day          # the very arithmetic of the night (``check_issued`` with the standing sum): a membership with a pause is skipped by the night itself, so the pure check is run here
        assert [f for f in found if f.invariant in ("I-1", "I-2") and f.subject_key.startswith(f"membership:{m.id}")] == [], day


def test_the_statement_shows_the_future_line_on_the_day_it_became_a_debt(world, fixed_today):
    """The statement (``references``): on 13.11 there is no line (the debt is not owed); on 21.11 the line says 144 000 (a line of the journal dated 13.11 - the day of the decision; the day the debt came is the day the line is SEEN)."""
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)

    def lines():
        return owner(world).get(f"{API}/org/memberships/{m.id}/statement").json().get("references", [])

    assert lines() == []          # 13.11: nothing is owed: no line of a debt
    fixed_today(LATER_DAY)
    (line,) = lines()
    assert line["amount"] == 144_000 and f"144{NB}000" in line["text"], line


def test_the_term_of_a_future_part_runs_from_the_day_it_became_a_debt(world, fixed_today):
    """The term (``pay_due._renew``): the part 144 000 of the confirmation of 13.11 became a debt on 21.11 (the period begins): «к оплате» for the term of the centre FROM 21.11, not «просрочено» from 13.11.  The setting of the term is
    5 days: counted from the FIRST LESSON of the period (1.5), not from 21.11: the pause 12-20.11, the lessons Mon / Wed, the first lesson after the pause is Mon 23.11; 23, 24, 25, 26, 27 -> «к оплате до» Fri 27.11
    (hand count, the acceptance of Д-2а; «21.11 + 5» would be 25.11 and 26.11 is given by no rule).  The record does not bring the term nearer (П6): an ordinary unpaid month of the same world has the same term, 27.11."""
    g, s, m = later_world(world, fixed_today)
    settings_block(world, pay_due_days=5)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    from src.auth import ledger_service as ls

    def due(day):
        world.db.expire_all()
        (entry,) = ls.LedgerLoader(world.db, str(world.org.id), day).run([m.id])
        d = entry.due
        return (d.name, d.due_amount, d.debt_amount, d.due_until, d.overdue_days)

    assert due(LATER_DAY) == ("due", 144_000, 0, D(2026, 11, 27), 0)
    assert due(D(2026, 11, 26)) == ("due", 144_000, 0, D(2026, 11, 27), 0)
    assert due(D(2026, 11, 27)) == ("due", 144_000, 0, D(2026, 11, 27), 0)
    assert due(D(2026, 11, 28)) == ("debt", 0, 144_000, None, 1)
    # the same world, an ordinary unpaid month (no money, no record): its term is the SAME day, the record did not bring it nearer
    s2 = enrol(world, fixed_today, g, "Боря")
    m2 = membership(world, s2, g)
    put_pause(world, m2, "2026-11-12", "2026-11-20")
    fixed_today(D(2026, 11, 13))
    world.db.expire_all()
    (e2,) = ls.LedgerLoader(world.db, str(world.org.id), LATER_DAY).run([m2.id])
    assert e2.due.due_until == D(2026, 11, 27), (e2.due.name, e2.due.due_until)


def test_advance_ahead_december_paid_then_the_cancel_of_the_small_payment_asks_nothing_the_cancel_of_the_big_one_asks_144_000(world, fixed_today):
    """AN ADVANCE AHEAD (table 5.2, rows 4-5).  LATER world + 800 000 paid 13.11 (free money 0 -> 800 000).  The cancel of the payment 144 000: free 800 000 -> 656 000, owed 0 -> 0: NO window (an advance 656 000 stays).
    The cancel of the payment 800 000 afterwards: free 656 000 -> -144 000: the window asks 144 000 (the excess of the refund of 12.11), the debt comes 21.11 with the period; the line stands from the day of the decision."""
    g, s, m = later_world(world, fixed_today)
    settings_block(world, pay_due_days=5)
    pay(world, m, 800_000, D(2026, 11, 13))
    pid = payment_id(world, m, 144_000)
    probe = void_payment(world, pid, dry=True)
    assert probe.status_code == 200 and probe.json()["issued"] is None, probe.text
    done = void_payment(world, pid)
    assert done.status_code == 200 and done.json()["issued"] is None and journal(world) == [], done.text
    assert account(world, m.id, LATER_DAY).advance == 656_000 and account(world, m.id, LATER_DAY).debt == 0
    big_id = payment_id(world, m, 800_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, big_id, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    assert account(world, m.id, D(2026, 11, 20)).debt == 0 and account(world, m.id, LATER_DAY).debt == 144_000
    fixed_today(LATER_DAY)
    assert stands(world, s, g) == (0, 144_000)


# ----------------------------------------------------------------------------------------------------------------- the Tashkent day boundary, the role without the right
@pytest.mark.parametrize("day, hhmm, now, later", [(D(2026, 11, 20), "23:59", 0, 144_000), (D(2026, 11, 21), "00:01", 144_000, 0)], ids=["20.11 23:59 later", "21.11 00:01 now"])
def test_the_boundary_of_the_day_of_tashkent(world, fixed_today, day, hhmm, now, later):
    """The pause 12-20.11: the period begins 21.11.  23:59 of the 20th the debt is still not owed (0 now + 144 000 later); 00:01 of the 21st it is (144 000 now)."""
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    fixed_today(day)
    with clock_at(hhmm):
        expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, now, later, ok=200)


def test_a_role_without_the_right_gets_the_refusal_without_a_sum_on_the_later_road(world, fixed_today):
    """An administrator WITHOUT the right of money cuts the pause 12-20 to 12-15 after the refund 177 000 (the excess 177 000, the debt comes 16.11 - LATER): the road of a pause is the money right's (the route itself,
    403 «Нет доступа к оплатам»): the window and the write are refused with NO number, nothing written.  (The refusal of ``ISSUED_NEEDS_MONEY_RIGHT`` itself is on the roads open to a role without the right: the return of
    a lesson, the adding of a student - ``test_lesson_return_role_without_the_right...`` and the tests of Д-2а.)"""
    g, s, m = later_world(world, fixed_today)
    world.db.expire_all()
    pause_id = world.db.query(MembershipPause.id).filter_by(membership_id=m.id, voided_at=None).scalar()
    admin = make_client(world, user=world.admin)
    for dry in (True, False):
        r = admin.patch(f"{API}/org/pauses/{pause_id}", params={"dry_run": "true"} if dry else {}, json={"first_day": "2026-11-12", "last_day": "2026-11-15", "reason": "Болезнь"})
        assert r.status_code == 403, r.text
        assert "177" not in without_ids(r.json()), r.text
    assert paused(world, m) == [("2026-11-12", "2026-11-20")]


# ----------------------------------------------------------------------------------------------------------------- the pause (the three roads go by the same rule; the old tests of the refusal are rewritten with the code)
def _pause_id(w, m):
    w.db.expire_all()
    return w.db.query(MembershipPause.id).filter_by(membership_id=m.id, voided_at=None).scalar()


def test_pause_cut_to_15_later_block_177_000_later(world, fixed_today):
    """LATER world, the pause 12-20 cut to 12-15: the period 444 000 begins 16.11, refundable 444 000 - 444 000 = 0 (floor), excess 177 000, nothing owed on 13.11: block 177 000 = 0 now + 177 000 later (3b532d9: refusal PAUSE_BREAKS_REFUND)."""
    g, s, m = later_world(world, fixed_today)
    pid = _pause_id(world, m)

    def call(dry=False, confirm=None):
        body = {"first_day": "2026-11-12", "last_day": "2026-11-15", "reason": "Болезнь", **({"confirmDebts": confirm} if confirm is not None else {})}
        return owner(world).patch(f"{API}/org/pauses/{pid}", params={"dry_run": "true"} if dry else {}, json=body)

    expect_block(call, 177_000, 0, 177_000, ok=200)
    fixed_today(D(2026, 11, 16))
    books(world, s, g, m, today=D(2026, 11, 16), debt_today=177_000)


def test_pause_cancelled_now_block_177_000_now(world, fixed_today):
    """LATER world, the pause 12-20 taken off: the period 444 000 is going from 12.11: debt today 444 000 - 267 000 = 177 000: block 177 000 = 177 000 now + 0 later."""
    g, s, m = later_world(world, fixed_today)
    pid = _pause_id(world, m)

    def call(dry=False, confirm=None):
        body = {"reason": "Пауза была по ошибке", **({"confirmDebts": confirm} if confirm is not None else {})}
        return owner(world).post(f"{API}/org/pauses/{pid}/void", params={"dry_run": "true"} if dry else {}, json=body)

    expect_block(call, 177_000, 177_000, 0, ok=200)
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=177_000)

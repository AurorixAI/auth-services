"""ALGO-72 Б2 + В1 + В2 through the routes of the product (PostgreSQL): a pause on the FIRST day of a stay does not make the payment of the period returnable; the row says so in words.

World: the centre counts the common month from the 1st (or, in the second world, the personal period from the day of the payment), the group «5А» meets Mon + Wed 10:00 (LESSONS 137), 800 000 a month.
November 2026 (1.11 is a Sunday): Mon 2 9 16 23 30, Wed 4 11 18 25 = 9 lessons; Thu 12.11 has none.  The student is written down Thu 12.11 and pays 444 000 that day: the lessons 16, 18, 23, 25, 30 = 5 of 9
= 800 000 x 5 / 9 = 444 444 -> 444 000.

П15-1  pause 12.11 - 12.11 (no lesson lost, the sum stays 444 000): the period has not begun on 12.11 -> advance 444 000, ``refundable`` 0 (the floor), a refund of 444 000 is refused, the window gets the words
       «Период уже идёт: пауза только сдвинула его первый день, поэтому сейчас вернуть нечего. При уходе ученика из группы аванс возвращается целиком.»; 13.11: the period began, charged 444 000 = the payment, debt 0 (nothing was handed out).
П15-3  pause 12.11 - 20.11 (the lessons 16, 18 inside): billable 21 - 30.11, the lessons 23, 25, 30 = 3 of 9 = 266 667 -> 267 000; refundable 444 000 - 267 000 = 177 000: 177 000 goes, 178 000 is refused with the number 177 000;
       after it the account holds 267 000 = the sum of the period: refundable 0; 21.11 charged 267 000, debt 0.
П15-4  the personal period 800 000 paid 12.11, the pause 12.11: advance 800 000, refundable 0, the refund of 800 000 is refused; 13.11: debt 0.
П15-6  the pause 12 - 20.11 with the refund 177 000 that is allowed: taking the pause off would begin the period with a debt of 177 000: the product refuses it (as before Б2).
"""
from datetime import date

import pytest

from src.auth.service import AuthService
from src.models.auth import OrgMoneyAudit, StudentRefund
from tests.money1b_helpers import account, add, fresh_student, set_schedule, slot
from tests.pg_world import ensure_billing, give_group_price, make_client, make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401  (fixtures)
from tests.pay_due_helpers import status_page

pytestmark = needs_pg
D = date
MON_WED = [slot("mon", 1, "2026-10-01"), slot("wed", 3, "2026-10-01")]


def lines3(row):
    """MONEY-ISSUED Д-2б 2.12 (instead of the words ``refundable_text``): the three lines of the window «Вернуть деньги» - (the account, the money kept for the period after the pause, what can go back) and the lessons the kept money is for (count, first, last)."""
    return (row["account"], row["kept"], row["refundable"]), (row["kept_lessons"], row["kept_from"], row["kept_to"])


@pytest.fixture(autouse=True)
def no_exams(monkeypatch):
    monkeypatch.setattr(AuthService, "_fetch_exam_recurring_end_impact", lambda s, **kw: {"can_end": True, "affected_exam_count": 0, "releasable_exam_count": 0, "blocked_exam_count": 0, "exams": []})
    monkeypatch.setattr(AuthService, "_release_exam_recurring_end", lambda s, **kw: [])


def centre(w, fixed_today, *, personal=False, name="5А"):
    fixed_today(D(2026, 11, 2))
    if personal:
        settings_block(w, accounting_start_date="2026-11-01", billing_anchor="payment_date")
    else:
        settings_block(w, accounting_start_date="2026-11-01", billing_anchor="fixed_day", billing_day=1)
    g = make_group(w.db, w.org, w.teacher, name)
    give_group_price(w.db, g, 800_000)
    set_schedule(w, MON_WED, g)
    set_schedule(w, [], w.group)
    ensure_billing(w, g, price=None)
    return g


def enrol(w, fixed_today, g, name="Аля", day=D(2026, 11, 12)):
    fixed_today(day)
    s = fresh_student(w, name)
    add(w, s, group=g, mode="add", pay_from=day.isoformat())          # «Оплата с» = the day he came (by default it is the day of his first lesson)
    return s


def pay(w, m, amount, day):
    r = owner(w).post(f"{API}/org/memberships/{m.id}/payments", json={"amount": amount, "paid_on": day.isoformat(), "method": "cash"})
    assert r.status_code == 201, r.text


def put_pause(w, m, first, last, expect=201):
    r = owner(w).post(f"{API}/org/memberships/{m.id}/pauses", json={"first_day": first, "last_day": last, "reason": "Болезнь"})
    assert r.status_code == expect, r.text
    return r.json()


def refund(w, m, amount, *, dry=False, expected=None, expect=None):
    body = {"amount": amount, "method": "cash", "reason": "ученик не придёт"}
    if expected is not None:
        body["expected_refundable"] = expected
    r = owner(w).post(f"{API}/org/memberships/{m.id}/refunds", params={"dry_run": "true"} if dry else {}, json=body)
    assert expect is None or r.status_code == expect, r.text
    return r


def row_of(w, m):
    page = status_page(w, "advance")
    (row,) = [x for x in page["items"] if x["membership_id"] == str(m.id)]
    return row


def test_p15_1_the_pause_of_the_first_day_the_row_the_refund_and_the_next_day(world, fixed_today):
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    # without the pause: the period began, nothing to give back (П15-2)
    assert account(world, m.id, D(2026, 11, 12)).refundable == 0
    put_pause(world, m, "2026-11-12", "2026-11-12")
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.charged, led.debt, led.advance, led.refundable) == (0, 0, 444_000, 0)
    row = row_of(world, m)
    # by hand: the pause is the day 12.11, the period begins 13.11 and costs 5 lessons (16, 18, 23, 25, 30) = 444 000: free 444 - 444 = 0; kept = 444 000 - 0 = 444 000 for 5 lessons 16.11 - 30.11
    assert (row["advance"], row["refundable"]) == (444_000, 0) and lines3(row) == ((444_000, 444_000, 0), (5, "2026-11-16", "2026-11-30"))
    # the refund of the whole advance: refused with the number 0, in the probe and in the record; nothing is written
    for dry in (True, False):
        r = refund(world, m, 444_000, dry=dry, expected=0, expect=422)
        assert r.json()["detail"]["code"] == "REFUND_EXCEEDS_ADVANCE" and r.json()["detail"]["refundable"] == 0
    assert world.db.query(StudentRefund).filter_by(membership_id=m.id).count() == 0
    # the window that still sends the ADVANCE it saw gets «сумма изменилась», not a refund
    assert refund(world, m, 444_000, expected=444_000).status_code == 409
    # 13.11: the pause is over by itself, the period began: charged 444 000 = paid: no debt
    fixed_today(D(2026, 11, 13))
    led = account(world, m.id, D(2026, 11, 13))
    assert (led.charged, led.debt, led.advance) == (444_000, 0, 0)


def test_p15_3_the_pause_that_takes_lessons_away_177_000_goes_178_000_does_not(world, fixed_today):
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    row = row_of(world, m)
    assert (row["advance"], row["refundable"]) == (444_000, 177_000) 
    # by hand: the period after the pause 12-20 has 3 lessons (23, 25, 30) = 267 000: free 444 - 267 = 177; kept = 444 - 177 = 267 000 for 3 lessons 23.11 - 30.11 (the three lines: 444 000, 267 000, 177 000 add up)
    assert lines3(row) == ((444_000, 267_000, 177_000), (3, "2026-11-23", "2026-11-30"))
    over = refund(world, m, 178_000, dry=True, expected=177_000, expect=422).json()["detail"]
    assert over["code"] == "REFUND_EXCEEDS_ADVANCE" and over["refundable"] == 177_000
    ok = refund(world, m, 177_000, expected=177_000, expect=201).json()
    assert ok["advance_before"] == 444_000 and ok["advance_after"] == 267_000
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.charged, led.advance, led.refundable) == (0, 267_000, 0)
    assert lines3(row_of(world, m)) == ((267_000, 267_000, 0), (3, "2026-11-23", "2026-11-30"))          # after the refund 177 000: the account 267 000, all of it kept for the 3 lessons, nothing can go back
    fixed_today(D(2026, 11, 21))
    led = account(world, m.id, D(2026, 11, 21))
    assert (led.charged, led.debt, led.advance) == (267_000, 0, 0)


def test_p15_6_taking_the_pause_off_after_the_allowed_refund_is_still_refused(world, fixed_today):
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    pause_id = put_pause(world, m, "2026-11-12", "2026-11-20")["pause"]["id"]
    refund(world, m, 177_000, expected=177_000, expect=201)
    # without the pause the period began on 12.11 (444 000) and the account holds 267 000: a debt of 177 000 over the money handed out - the product ASKS (409 ISSUED_DEBTS_REQUIRED with the sum 177 000), the pause stays
    r = owner(world).post(f"{API}/org/pauses/{pause_id}/void", json={"reason": "ошибка"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "ISSUED_DEBTS_REQUIRED", r.text
    block = r.json()["detail"]["issued"]
    assert block["total"] == 177_000 and [d["debt"] for d in block["debts"]] == [177_000], block
    assert account(world, m.id, D(2026, 11, 12)).advance == 267_000       # the pause is alive
    # with the confirmation of that very list: the pause is off, the debt 177 000 stands (444 000 charged - 267 000 held) and the journal says who confirmed it
    done = owner(world).post(f"{API}/org/pauses/{pause_id}/void", json={"reason": "ошибка", "confirmDebts": [{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]]})
    assert done.status_code == 200, done.text
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.charged, led.debt, led.advance) == (444_000, 177_000, 0)
    world.db.expire_all()
    lines = world.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == world.org.id, OrgMoneyAudit.action == "debt_confirmed_after_correction").all()
    assert [x.details["total"] for x in lines] == [177_000] and lines[0].details["what"].endswith("снята")


def test_p15_4_the_personal_period_the_refund_of_800_000_is_refused(world, fixed_today):
    g = centre(world, fixed_today, personal=True)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 800_000, D(2026, 11, 12))
    assert account(world, m.id, D(2026, 11, 12)).refundable == 0           # the period 12.11 - 11.12 began
    put_pause(world, m, "2026-11-12", "2026-11-12")
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.charged, led.advance, led.refundable) == (0, 800_000, 0)
    # by hand: the personal period is a whole 800 000 (not counted by lessons): the account 800 000, all kept.  Д-4 п.6: the group HAS a schedule (Mon + Wed), the period 13.11 - 12.12 has the lessons Mon 16, 23, 30.11, 7.12 and
    # Wed 18, 25.11, 2, 9.12 = 8 (Mon 14.12 lies after it): «Останется на 8 уроков, с 16.11 по 09.12»
    assert lines3(row_of(world, m)) == ((800_000, 800_000, 0), (8, "2026-11-16", "2026-12-09"))
    r = refund(world, m, 800_000, expected=0, expect=422)
    assert r.json()["detail"]["refundable"] == 0
    fixed_today(D(2026, 11, 13))
    led = account(world, m.id, D(2026, 11, 13))
    assert (led.charged, led.debt, led.advance) == (800_000, 0, 0)       # the period 13.11 - 12.12 began


def test_the_pause_of_the_first_day_x_a_leaving_the_whole_payment_goes_back_with_the_leaving(world, fixed_today):
    # the student who LEAVES on 12.11 is gone: no period was ever charged, 444 000 are his money, the leaving gives it back (unchanged by Б2); the old account is empty after it
    from tests.test_ledger_freeze_a_pg import leave

    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-12")
    leave(world, fixed_today, g, s, D(2026, 11, 12), hhmm="12:30", refund=444_000)
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.charged, led.debt, led.advance) == (0, 0, 0)
    fixed_today(D(2026, 11, 20))
    led = account(world, m.id, D(2026, 11, 20))
    assert (led.charged, led.debt, led.advance) == (0, 0, 0)


def test_the_pause_of_the_first_day_x_a_transfer_the_whole_payment_travels(world, fixed_today):
    # the transfer of 12.11 carries what can leave the old account that day: the stay of one day is wholly a pause day, no period: 444 000 (unchanged by Б2); the old account is empty after it
    g = centre(world, fixed_today)
    g2 = make_group(world.db, world.org, world.teacher, "6Б")
    give_group_price(world.db, g2, 800_000)
    set_schedule(world, [slot("tue", 2, "2026-10-01", "15:00", "16:00"), slot("thu", 4, "2026-10-01", "15:00", "16:00")], g2)
    ensure_billing(world, g2, price=None)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-12")
    add(world, s, group=g2, mode="transfer")
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.transferred_out, led.debt, led.advance) == (444_000, 0, 0)

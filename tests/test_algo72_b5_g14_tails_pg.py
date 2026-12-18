"""ALGO-72 Б-V (the tails of Г14) through the routes of the product (PostgreSQL): the judge of the day of a refund (``bl.stood_input``) takes ALL the pauses with their present dates - what that means for the personal
period (Г14-4 б), for «Пакеты» (Г14-5), for a transfer with a moved pause, and for a debt that was confirmed before a pause ahead was put.  Hand numbers (LESSONS 137 / 144); the group meets Mon + Wed
(«Пакеты»: Tue + Thu); November 2026: Mon 2 9 16 23 30, Wed 4 11 18 25, Thu 12 has no lesson; December 2026: Wed 2 9 16 23 30, Mon 7 14 21 28.

Г14-4 б  THE PERSONAL PERIOD + a lesson cancelled by the centre + a pause that begins AFTER the day of the refund.  The student comes Thu 12.11 and pays 800 000: the period 12.11 - 11.12 (30 days) holds the lessons
         16 18 23 25 30.11 and 2 7 9.12 = 8 -> a lesson is 800 000 / 8 = 100 000.  The centre cancels the lesson of 16.11 (the centre deducts what it cancelled): on 18.11 the advance is 100 000 = refundable
         100 000; the refund 100 000 is legal (advance 0 after it).  A pause 19-22.11 (Thu-Sun: NO lesson is lost) begins after the day of the refund, but a pause EXTENDS the personal period: 12.11 - 15.12, the lesson
         of Mon 14.12 comes into it -> 9 lessons, a lesson is 800 000 / 9 = 88 889 -> 89 000; the deduction for the cancelled lesson falls to 89 000: refundable 89 000 against the 100 000 that are gone -> the excess
         100 000 - 89 000 = 11 000.  The judge that looked only at the pauses that BEGIN by the day of the refund (``p.first <= as_of``) saw 0 before and after; the judge of the product sees the pause (it is there NOW)
         and the window asks 11 000 (Д-2а: it was the refusal PAUSE_BREAKS_REFUND with 11 000): nothing is written without the list.
Г14-5 а  «ПАКЕТЫ» + a late pause: a package of 12 lessons = 800 000 (the price of the group; a lesson 66 667), the student paid 600 000 on 3.11, the lessons 3, 5, 10.11 held (Tue + Thu) = 3 x 66 667 = 200 000 charged,
         advance 600 000 - 200 000 = 400 000 = refundable 400 000; the refund 400 000 -> advance 0.  A pause 17-18.11 changes no charge (a package charges the lessons HELD): refundable 0 before and after, excess 0, the pause goes through (201).
Г14-5 б  A TRANSFER with a MOVED pause: pause 20-30.11 moved to 25-30.11 on 12.11, the student pays 444 000 that day and is moved to another group the same day: the stay in the old group is one day without a lesson
         -> no period was charged, the whole 444 000 travels (transferred out 444 000, debt 0, advance 0), the moved pause leaves no excess.
Г14-5 в  A CONFIRMED DEBT, then a pause AHEAD: 444 000 paid 12.11, the pause 12-20.11 (the lessons 16, 18 inside: refundable 177 000), the refund 177 000, taking the pause off (confirmed: the debt 177 000 =
         444 000 - 267 000) - the statement carries the line «... 177 000» (``standing`` 177 000).  Then the pause AHEAD 23-30.11 takes the lessons 23, 25, 30 away: 16, 18 stay = 2/9 of 800 000 = 177 778 -> 178 000
         charged; held 444 000 - 177 000 = 267 000 -> advance 89 000, debt 0: the confirmed debt no longer acts (``standing`` 0, the line is gone from the statement), the journal keeps the line.
"""
from datetime import date

import pytest

from src.auth.schemas import ReconcileMissedLessonRequest
from src.models.auth import OrgMoneyAudit
from tests.money1b_helpers import account
from tests.pg_world import give_group_price, make_group, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, needs_pg, pay, put_pause, refund  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_algo72_b3_pause_refund_chain_pg import NB, code, create, over_now, patch, paused, void
from tests.test_ledger_freeze_a_pg import THU, TUE, paid, stand, student
from tests.single_read_world import mark_many, regime_block
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(180)]
D = date


def test_g14_4b_personal_period_centre_cancel_and_a_late_pause_the_excess_11_000_is_asked_in_a_window(world, fixed_today):
    g = centre(world, fixed_today, personal=True)
    assert owner(world).put(f"{API}/org/settings/payments", json={"centre_cancel_recalc": True}).status_code == 200
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 800_000, D(2026, 11, 12))
    assert account(world, m.id, D(2026, 11, 12)).refundable == 0
    fixed_today(D(2026, 11, 18))
    world.svc.cancel_missed_group_attendance(str(world.org.id), str(g.id), ReconcileMissedLessonRequest(lessonDate=D(2026, 11, 16), lessonId="mon", cancellationReason="Нет света", cancellationKind="centre"),
                                             cancelled_by=str(world.admin.id), is_org_admin=True, is_org_manager=True, money_right=True)
    led = account(world, m.id, D(2026, 11, 18))
    assert (led.advance, led.refundable) == (100_000, 100_000)          # 800 000 / 8 lessons
    refund(world, m, 100_000, expected=100_000, expect=201)
    led = account(world, m.id, D(2026, 11, 18))
    assert (led.advance, led.debt, led.refundable) == (0, 0, 0) and over_now(world, m, D(2026, 11, 18)) == 0
    probe = create(world, m, "2026-11-19", "2026-11-22", dry=True)
    assert probe.status_code == 200 and probe.json()["issued"]["total"] == 11_000, probe.text          # 100 000 - 800 000 / 9 (89 000): the pause moves the personal period, the deduction of the cancelled lesson falls by 11 000
    r = create(world, m, "2026-11-19", "2026-11-22")
    assert r.status_code == 409 and code(r) == "ISSUED_DEBTS_REQUIRED" and r.json()["detail"]["issued"]["total"] == 11_000, r.text
    assert paused(world, m) == []
    done = owner(world).post(f"{API}/org/memberships/{m.id}/pauses", json={"first_day": "2026-11-19", "last_day": "2026-11-22", "reason": "Болезнь",
                                                                            "confirmDebts": [{"membershipId": d["membershipId"], "debt": d["debt"]} for d in probe.json()["issued"]["debts"]]})
    assert done.status_code == 201, done.text
    led = account(world, m.id, D(2026, 11, 18))
    assert led.debt == 11_000


def test_g14_5_packages_a_late_pause_changes_no_excess(world, fixed_today):
    g = stand(world, fixed_today, **regime_block("pk"))
    s = student(world, fixed_today, g, "Пакет", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 600_000, D(2026, 11, 3))
    for day, lesson in ((D(2026, 11, 3), TUE), (D(2026, 11, 5), THU), (D(2026, 11, 10), TUE)):
        fixed_today(day)
        mark_many(world, g, {s: "present"}, day, lesson, "17:00")
    fixed_today(D(2026, 11, 12))
    m = membership(world, s, g)
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.charged, led.advance, led.refundable) == (200_000, 400_000, 400_000)          # 3 held lessons x 66 667
    refund(world, m, 400_000, expected=400_000, expect=201)
    assert over_now(world, m, D(2026, 11, 12)) == 0
    r = put_pause(world, m, "2026-11-17", "2026-11-18")
    assert paused(world, m) == [("2026-11-17", "2026-11-18")] and r["pause"]["first_day"] == "2026-11-17"
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.charged, led.debt, led.advance, led.refundable) == (200_000, 0, 0, 0) and over_now(world, m, D(2026, 11, 12)) == 0


def test_g14_5_a_transfer_with_a_moved_pause_carries_the_whole_payment_and_leaves_no_excess(world, fixed_today):
    from tests.money1b_helpers import slot, set_schedule
    from tests.pg_world import ensure_billing
    g = centre(world, fixed_today)
    g2 = make_group(world.db, world.org, world.teacher, "6Б")
    give_group_price(world.db, g2, 800_000)
    set_schedule(world, [slot("tue", 2, "2026-10-01", "15:00", "16:00"), slot("thu", 4, "2026-10-01", "15:00", "16:00")], g2)
    ensure_billing(world, g2, price=None)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    pause_id = put_pause(world, m, "2026-11-20", "2026-11-30")["pause"]["id"]
    moved = patch(world, pause_id, "2026-11-25", "2026-11-30")
    assert moved.status_code == 200, moved.text
    assert paused(world, m) == [("2026-11-25", "2026-11-30")]
    from src.auth.service import AuthService  # noqa: F401
    from tests.money1b_helpers import add
    add(world, s, group=g2, mode="transfer")
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.transferred_out, led.debt, led.advance) == (444_000, 0, 0)
    assert over_now(world, m, D(2026, 11, 12)) == 0


def test_g14_5_a_confirmed_debt_then_a_pause_ahead_standing_and_the_line_of_the_statement(world, fixed_today):
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    pause_id = put_pause(world, m, "2026-11-12", "2026-11-20")["pause"]["id"]
    refund(world, m, 177_000, expected=177_000, expect=201)
    block = void(world, pause_id).json()["detail"]["issued"]
    done = void(world, pause_id, confirm=[{"membershipId": d["membershipId"], "debt": d["debt"]} for d in block["debts"]])
    assert done.status_code == 200, done.text
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.charged, led.debt, led.advance) == (444_000, 177_000, 0)

    def lines():
        return owner(world).get(f"{API}/org/memberships/{m.id}/statement").json().get("references", [])

    (line,) = lines()
    assert line["amount"] == 177_000 and f"177{NB}000" in line["text"], line          # standing 177 000
    r = create(world, m, "2026-11-23", "2026-11-30")
    assert r.status_code == 201, r.text
    led = account(world, m.id, D(2026, 11, 12))
    assert (led.charged, led.debt, led.advance) == (178_000, 0, 89_000)          # 2/9 of 800 000; held 444 000 - 177 000 = 267 000
    assert lines() == [] and over_now(world, m, D(2026, 11, 12)) == 0          # standing 0: the debt does not act any more
    world.db.expire_all()
    assert world.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == world.org.id, OrgMoneyAudit.action == "debt_confirmed_after_correction").count() == 1          # the journal keeps its line

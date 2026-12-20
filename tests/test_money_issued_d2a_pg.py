"""MONEY-ISSUED Д-2а (the pack «Правило, записи, старые пути»): the rule of ``MONEY_ISSUED_THEORY.md`` П1-П11 through the routes of the product (PostgreSQL), the expectation counted by hand BEFORE the call.

World (LESSONS 137, 144): «Общий месяц» from the 1st, 800 000 a month, Mon + Wed 10:00, November 2026: Mon 2 9 16 23 30, Wed 4 11 18 25 = 9 lessons; the student comes Thu 12.11 -> 16 18 23 25 30 = 5 of 9 = 444 000; three lessons
(23, 25, 30) = 267 000; two = 178 000; one = 89 000.  «Свободные деньги» = coverage - charged in the account of WAITING (a period a pause holds counts as begun); the window asks the LEAST of (the growth of what the account
OWES, the UNRECOGNISED excess of the refunds).  The words «сейчас / позже» of the block are the pack Д-2б.

Rows of the table 5.2 that this file walks (the others: ``test_algo72_b6_issued_rule_pg`` - void / replace / price / pause cut / pause void, the second watchers; the schedule rows are the pack Д-Р, the new roads are Д-2б).
"""
import json
import threading
from datetime import date

import pytest

from src.auth import issued_check
from src.auth import recalc_issued as ri
from src.models.auth import MembershipPause, StudentPayment, StudentRefund
from tests.no_sum import without_ids
from tests.money1b_helpers import account
from tests.money_issued_helpers import standing_days_of
from tests.pg_world import make_client, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, needs_pg, pay, put_pause, refund  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_algo72_b3_pause_refund_chain_pg import code, over_now
from tests.test_algo72_b5_forgiveness_watch_pg import stands
from tests.test_algo72_b6_issued_rule_pg import (LATER_DAY, books, cancel_future, centre_recalc, confirm_of, expect_block, journal, later_world, over_world, payment_id, restore_lesson, void_payment)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]
D = date
DEBT = "debt_confirmed_after_correction"
UNDONE = "debt_confirmed_undone"
MARK = "debt_after_attendance_mark"


# ----------------------------------------------------------------------------------------------------------------- instruments
def pause_id(w, m):
    w.db.expire_all()
    return w.db.query(MembershipPause.id).filter_by(membership_id=m.id, voided_at=None).order_by(MembershipPause.first_day).first()[0]


def pause_patch(w, pid, first, last):
    def call(dry=False, confirm=None):
        body = {"first_day": first, "last_day": last, "reason": "Болезнь", **({"confirmDebts": confirm} if confirm is not None else {})}
        return owner(w).patch(f"{API}/org/pauses/{pid}", params={"dry_run": "true"} if dry else {}, json=body)
    return call


def pause_void(w, pid):
    def call(dry=False, confirm=None):
        body = {"reason": "Пауза была по ошибке", **({"confirmDebts": confirm} if confirm is not None else {})}
        return owner(w).post(f"{API}/org/pauses/{pid}/void", params={"dry_run": "true"} if dry else {}, json=body)
    return call


def part_key(entry, return_of=""):
    """The key of a part of a record (Д-1.6): record | outflow | returnOf."""
    return f"{entry.id}|{entry.details['students'][0]['outflowId']}|{return_of}"


def live_sum(w, m):
    """What the records of the membership say that is ALIVE (the journal less «снято»)."""
    w.db.expire_all()
    return sum(line.debt for line in ri.confirmed_lines(w.db, w.org.id).get(str(m.id), []))


def acting_sum(w, m):
    """What of them ACTS now (the least of the sum, the excess of the refund, ``owed``)."""
    w.db.expire_all()
    (world_of,) = ri.worlds_of(w.db, w.org.id, [m.id], transfers=True).values()
    lines = ri.confirmed_lines(w.db, w.org.id).get(str(m.id), [])
    return sum(part for _line, part in ri.standing(w.db, lines, world_of.inp, world_of.debt, world_of.ledger, acting=True))


def owed_on(w, m, day):
    w.db.expire_all()
    (world_of,) = ri.worlds_of(w.db, w.org.id, [m.id], transfers=True).values()
    return world_of.owed


def week_world(w, fixed_today, *, pauses=(("2026-11-12", "2026-11-30"),), paid=444_000, refund_sum=444_000, name="Аля", g=None):
    """Payment ``paid`` on 12.11, the pauses, the refund of ``refund_sum`` the same day (legal: the held period counts as begun: free money = paid - charged), then «today» is 13.11."""
    g = g or centre(w, fixed_today)
    s = enrol(w, fixed_today, g, name)
    m = membership(w, s, g)
    pay(w, m, paid, D(2026, 11, 12))
    for first, last in pauses:
        put_pause(w, m, first, last)
    refund(w, m, refund_sum, expected=refund_sum, expect=201)
    fixed_today(D(2026, 11, 13))
    return g, s, m


# ----------------------------------------------------------------------------------------------------------------- table 5.2, rows that b6 does not walk
def test_row_01_pause_12_30_refund_444_then_the_pause_cut_to_12_12_asks_444_from_13_11(world, fixed_today):
    """Free money 0 -> -444 000 (the pause 12-30 held the whole period: 444 000 - 0 charged = 444 000 returnable; the pause 12-12 lets 16 18 23 25 30 count: owed 444 000), unrecognised 444 000: the window says 444 000, the
    debt comes 13.11 (today)."""
    g, s, m = week_world(world, fixed_today)
    pid = pause_id(world, m)
    assert owed_on(world, m, D(2026, 11, 13)) == 0
    expect_block(pause_patch(world, pid, "2026-11-12", "2026-11-12"), 444_000, 444_000, 0, ok=200)
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=444_000)
    (line,) = journal(world, DEBT)
    assert line.details["total"] == 444_000 and over_now(world, m, D(2026, 11, 13)) == 444_000


def test_row_04_and_05_the_advance_ahead_covers_the_cancel_of_the_small_payment_not_the_cancel_of_the_big_one(world, fixed_today):
    """Rows «... -> внесли 800 -> отмена 144» (free 800 000 -> 656 000: NO window, an advance 656 000) and «... -> отмена 800» (free 656 000 -> -144 000: 144 000 from 21.11)."""
    g, s, m = later_world(world, fixed_today)
    pay(world, m, 800_000, D(2026, 11, 13))
    pid = payment_id(world, m, 144_000)
    r = void_payment(world, pid)
    assert r.status_code == 200 and r.json()["issued"] is None and journal(world) == [] and account(world, m.id, D(2026, 11, 13)).debt == 0
    big = payment_id(world, m, 800_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, big, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    fixed_today(LATER_DAY)
    assert account(world, m.id, LATER_DAY).debt == 144_000 and stands(world, s, g) == (0, 144_000)


def test_row_06_a_record_144_the_family_paid_144_the_payment_is_cancelled_the_new_record_keeps_the_day_of_the_old_one(world, fixed_today):
    """П10: «внёс и отменил» does not zero the term.  Record 144 000 on 13.11; 14.11 the family pays 144 000 (owed 0: the record does not act - «снято» 144 000 is written AT ONCE); 15.11 that payment is cancelled: the
    window asks 144 000 again, the new line is the old part coming back: ``returnOf`` = the old record, ``since`` = 13.11 (the first confirmation), exactly ONE live record of 144 000."""
    g, s, m = later_world(world, fixed_today)
    first = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, first, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    (old,) = journal(world, DEBT)
    fixed_today(D(2026, 11, 14))
    pay(world, m, 144_000, D(2026, 11, 14))
    (gone,) = journal(world, UNDONE)
    assert (gone.details["debt"], gone.details["before"], gone.details["after"], gone.details["of"]) == (144_000, 144_000, 0, str(old.id)) and live_sum(world, m) == 0
    fixed_today(D(2026, 11, 15))
    second = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, second, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    new = [line for line in journal(world, DEBT) if line.id != old.id]
    assert len(new) == 1
    (st,) = new[0].details["students"]
    assert (st["debt"], st["since"], st["returnOf"]) == (144_000, "2026-11-13", part_key(old)), st
    assert live_sum(world, m) == 144_000 and acting_sum(world, m) == 144_000
    fixed_today(LATER_DAY)          # the period the pause held begins: the record stands on the debt of today (the term reads it only then)
    days = standing_days_of(world, m)
    assert days == [(D(2026, 11, 13), 144_000)], days          # one live record of 144 000, the day of the FIRST confirmation


def test_row_07_the_family_paid_89_after_the_refund_the_action_on_89_asks_nothing(world, fixed_today):
    """«Семья доплатила 89 после возврата → действие на 89»: free 89 -> 0, owed does not grow: no window, no line (the excess of the refund is not recognised - the NEXT action that owes will ask)."""
    g, s, m = later_world(world, fixed_today)
    pay(world, m, 89_000, D(2026, 11, 13))
    pid = payment_id(world, m, 89_000)
    probe = void_payment(world, pid, dry=True)
    assert probe.status_code == 200 and probe.json()["issued"] is None, probe.text
    done = void_payment(world, pid)
    assert done.status_code == 200 and done.json()["issued"] is None and journal(world) == []
    assert over_world(world, m, D(2026, 11, 13)) == 0 and account(world, m.id, D(2026, 11, 13)).debt == 0


def test_row_08_a_leaving_and_its_cancel_the_same_day_then_the_pause_cut_asks_177_000_from_16_11(world, fixed_today):
    """Pause 12-20, refund 177 000 (the refund BEFORE the leaving).  13.11 the student is removed and brought back the same day (the cancel of the leaving: nothing changes, nothing is asked); then the pause is cut to 12-15:
    free 0 -> -177 000, the window says 177 000, the debt comes 16.11."""
    g, s, m = later_world(world, fixed_today)
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(m.id), "action": "keep"}]})
    assert r.status_code == 200, r.text
    back = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}", params={"mode": "add"}, json={})
    assert back.status_code == 200 and (back.json().get("leave_undo") or {}).get("undone") is True and back.json().get("issued") is None, back.text
    assert journal(world) == []
    pid = pause_id(world, m)
    expect_block(pause_patch(world, pid, "2026-11-12", "2026-11-15"), 177_000, 0, 177_000, ok=200)
    fixed_today(D(2026, 11, 16))
    assert account(world, m.id, D(2026, 11, 16)).debt == 177_000


def _ahead_world(w, fixed_today):
    """Pause AHEAD 20-30: the lessons 16 and 18 are before it (2 = 178 000), refundable 444 000 - 178 000 = 266 000, the refund 266 000 legal on 12.11; «today» 13.11: charged 178 000, advance 0."""
    g = centre(w, fixed_today)
    s = enrol(w, fixed_today, g)
    m = membership(w, s, g)
    pay(w, m, 444_000, D(2026, 11, 12))
    put_pause(w, m, "2026-11-20", "2026-11-30")
    refund(w, m, 266_000, expected=266_000, expect=201)
    fixed_today(D(2026, 11, 13))
    return g, s, m


def test_row_09_pause_ahead_20_30_refund_266_then_the_pause_is_cancelled_asks_266_000_now(world, fixed_today):
    """Free 0 -> -266 000: the whole period 444 000 is going now: the debt of today 444 000 - (444 000 - 266 000) = 266 000: the window says 266 000 (now)."""
    g, s, m = _ahead_world(world, fixed_today)
    expect_block(pause_void(world, pause_id(world, m)), 266_000, 266_000, 0, ok=200)
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=266_000)


def test_row_10_pause_ahead_20_30_refund_266_then_the_pause_is_cut_to_20_25_asks_89_000_now(world, fixed_today):
    """The pause 20-25 takes 23 and 25: 16 18 30 = 3 = 267 000 (the lesson 30 comes back): free 0 -> -89 000 (267 000 - 178 000): the window says 89 000."""
    g, s, m = _ahead_world(world, fixed_today)
    expect_block(pause_patch(world, pause_id(world, m), "2026-11-20", "2026-11-25"), 89_000, 89_000, 0, ok=200)
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=89_000)


def test_row_11_two_pauses_12_15_and_16_30_refund_444_then_the_second_is_cancelled_asks_444_000_from_16_11(world, fixed_today):
    """The pauses hold the whole month: free 444 000 (nothing charged), the refund 444 000 legal; the second pause (16-30) taken off: 16 18 23 25 30 count from 16.11: free 0 -> -444 000; the window says 444 000, the debt comes 16.11."""
    g, s, m = week_world(world, fixed_today, pauses=(("2026-11-12", "2026-11-15"), ("2026-11-16", "2026-11-30")))
    w = world
    w.db.expire_all()
    second = w.db.query(MembershipPause.id).filter_by(membership_id=m.id, voided_at=None, first_day=D(2026, 11, 16)).scalar()
    expect_block(pause_void(world, second), 444_000, 0, 444_000, ok=200)
    fixed_today(D(2026, 11, 16))
    assert account(world, m.id, D(2026, 11, 16)).debt == 444_000


def test_row_16_the_personal_period_two_payments_pause_from_the_first_day_refund_800_cancel_one_payment_asks_800_000_from_21_11(world, fixed_today):
    """«Личный период»: payments 800 000 + 800 000, the pause 12-20 from the first day, the refund 800 000 (free 1 600 000 - 800 000 - 800 000 held = 0 after it); the cancel of one payment: free 0 -> -800 000, the window says 800 000,
    the debt comes 21.11 (the first period begins)."""
    g = centre(world, fixed_today, personal=True)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 800_000, D(2026, 11, 12))
    pay(world, m, 800_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    refund(world, m, 800_000, expected=800_000, expect=201)
    fixed_today(D(2026, 11, 13))
    world.db.expire_all()
    pid = world.db.query(StudentPayment).filter_by(membership_id=m.id, voided_at=None).order_by(StudentPayment.created_at.desc()).first().id          # the two payments are equal: the later one
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 800_000, 0, 800_000, ok=200)
    fixed_today(LATER_DAY)
    assert account(world, m.id, LATER_DAY).debt == 800_000


@pytest.mark.parametrize("first, last, name", [("2026-11-13", "2026-11-20", "moved to a day without a lesson"), ("2026-11-12", "2026-11-25", "made longer")])
def test_row_17_a_pause_moved_to_days_without_lessons_or_made_longer_asks_nothing(world, fixed_today, first, last, name):
    """Pause 12-20, refund 177 000 (the lessons 16 and 18 are inside).  The pause 13-20 holds the same two lessons; 12-25 holds four: the charge does not grow (the period is the same or SMALLER): owed does not grow: no window."""
    g, s, m = later_world(world, fixed_today)
    call = pause_patch(world, pause_id(world, m), first, last)
    probe = call(dry=True)
    assert probe.status_code == 200 and probe.json()["issued"] is None, (name, probe.text)
    done = call()
    assert done.status_code == 200 and done.json()["issued"] is None and journal(world) == [], (name, done.text)
    assert over_now(world, m, D(2026, 11, 13)) == 0


def test_row_18_pause_12_30_refund_444_a_leaving_17_11_a_return_in_december_asks_nothing(world, fixed_today):
    """The leaving closes the stay (owed 0), the ordinary return in December is a NEW stay: a new service, no window (theory 7.1)."""
    g, s, m = week_world(world, fixed_today)
    fixed_today(D(2026, 11, 17))
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(m.id), "action": "keep"}]})
    assert r.status_code == 200, r.text
    fixed_today(D(2026, 12, 1))
    back = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}", params={"mode": "add"}, json={})
    assert back.status_code == 200 and not (back.json().get("leave_undo") or {}).get("undone") and back.json().get("issued") is None, back.text
    assert journal(world) == []


# ----------------------------------------------------------------------------------------------------------------- the rule itself
@pytest.mark.parametrize("extra", [1_000, 89_000])
def test_a_growth_of_1_000_is_asked_like_a_growth_of_89_000(world, fixed_today, extra):
    """There is no threshold: the family pays ``extra`` after the refund of the same sum (free 0 -> ``extra`` -> refund -> 0), then the payment is cancelled: owed ``extra``, the excess ``extra``: the window asks ``extra``."""
    g, s, m = later_world(world, fixed_today)
    pay(world, m, extra, D(2026, 11, 13))
    refund(world, m, extra, expected=extra, expect=201)
    pid = payment_id(world, m, extra)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), extra, 0, extra, ok=200)
    (line,) = journal(world, DEBT)
    assert line.details["total"] == extra


def test_c4_the_same_actions_in_two_orders_give_one_sum_of_records_and_one_term(world, fixed_today):
    """Two actions of the LATER world: the cancel of the payment 144 000 and the cut of the pause to 12-15 (the excess of the refund becomes 177 000).  Order A: 144 000, then 33 000; order B: 177 000, then NOTHING (the
    cancel of the payment adds no excess above the 177 000 that is already recognised).  Both: the records sum to 177 000 and stand from 13.11."""
    results = {}
    for order, name in (("ab", "Аля"), ("ba", "Боря")):
        fixed_today(D(2026, 11, 12))
        g, s, m = later_world(world, fixed_today, name=name, g=None if order == "ab" else results["g"])
        results["g"] = g
        pid, pause = payment_id(world, m, 144_000), pause_id(world, m)
        void = lambda dry=False, confirm=None, pid=pid: void_payment(world, pid, dry=dry, confirm=confirm)          # noqa: E731
        cut = pause_patch(world, pause, "2026-11-12", "2026-11-15")
        first, second = (void, cut) if order == "ab" else (cut, void)
        expected = (144_000, 33_000) if order == "ab" else (177_000, None)
        expect_block(first, expected[0], 0, expected[0], ok=200)
        if expected[1] is not None:
            expect_block(second, expected[1], 0, expected[1], ok=200)
        else:
            probe = second(True)
            assert probe.status_code == 200 and probe.json()["issued"] is None, probe.text
            assert second().status_code == 200
        sums_now = live_sum(world, m)
        fixed_today(LATER_DAY)
        results[order] = (sums_now, standing_days_of(world, m))
    sums = {order: results[order][0] for order in ("ab", "ba")}
    by_day = {order: {} for order in ("ab", "ba")}
    for order in ("ab", "ba"):
        for day, total in results[order][1]:
            by_day[order][day] = by_day[order].get(day, 0) + total
    assert sums == {"ab": 177_000, "ba": 177_000}, sums
    assert by_day["ab"] == by_day["ba"] == {D(2026, 11, 13): 177_000}, by_day


# ----------------------------------------------------------------------------------------------------------------- sleeping records
def test_sleeping_01_the_leaving_takes_the_record_back_and_an_unpaid_period_after_the_return_does_not_wake_it(world, fixed_today):
    """Record 144 000 (LATER world); 13.11 the student is removed: the stay is closed, owed 0 - ``снято`` 144 000 is written in the transaction of the leaving; 16.11 he is added again (an ordinary return, a new stay);
    21.11 and later the account owes (the new period is not paid) - the statement shows NO line of the old record and nothing of it acts."""
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    assert live_sum(world, m) == 144_000
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(m.id), "action": "keep"}]})
    assert r.status_code == 200, r.text
    (gone,) = journal(world, UNDONE)
    assert (gone.details["debt"], gone.details["after"]) == (144_000, 0) and live_sum(world, m) == 0
    fixed_today(D(2026, 11, 16))
    back = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}", params={"mode": "add"}, json={})
    assert back.status_code == 200, back.text
    fixed_today(D(2026, 11, 24))
    assert owner(world).get(f"{API}/org/memberships/{m.id}/statement").json().get("references", []) == []
    assert acting_sum(world, m) == 0


def test_sleeping_02_a_cancelled_lesson_lowers_the_record_and_the_lesson_given_back_raises_it_again(world, fixed_today):
    """The deduction 89 000 of the lesson 23.11 (cancelled in advance by the centre) lowers what the account owes: the record 144 000 acts for 55 000 - ``снято`` 89 000 is written AT ONCE (it does not wait for somebody
    else's debt); the lesson given back owes 89 000 again and asks them (the excess 144 000 less the record that acts 55 000 = 89 000): the live record is 144 000 again."""
    g = centre(world, fixed_today)
    centre_recalc(world)
    g, s, m = later_world(world, fixed_today, g=g)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    cancel_future(world, g, "2026-11-23")
    assert (live_sum(world, m), acting_sum(world, m)) == (55_000, 55_000), "the record follows what the account owes"
    (gone,) = journal(world, UNDONE)
    assert (gone.details["debt"], gone.details["before"], gone.details["after"]) == (89_000, 144_000, 55_000)
    probe = restore_lesson(world, g, "2026-11-23", dry=True)
    assert probe.status_code == 200 and probe.json()["issued"]["total"] == 89_000, probe.text
    refused = restore_lesson(world, g, "2026-11-23")
    assert refused.status_code == 409 and code(refused) == "RECALC_DEBTS_REQUIRED"
    done = restore_lesson(world, g, "2026-11-23", confirm=confirm_of(probe.json()["issued"]))
    assert done.status_code == 200, done.text
    assert live_sum(world, m) == 144_000 and acting_sum(world, m) == 144_000


def test_sleeping_03_the_cancel_of_a_refund_takes_the_record_back(world, fixed_today):
    """The refund that the record stands on is cancelled: its excess is gone, the record does not act: ``снято`` 144 000 in the transaction of the cancel."""
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    world.db.expire_all()
    rid = world.db.query(StudentRefund.id).filter_by(membership_id=m.id, voided_at=None).scalar()
    r = owner(world).post(f"{API}/org/refunds/{rid}/void", json={"reason": "Ошибка кассы"})
    assert r.status_code == 200, r.text
    (gone,) = journal(world, UNDONE)
    assert (gone.details["debt"], gone.details["after"]) == (144_000, 0) and live_sum(world, m) == 0


# ----------------------------------------------------------------------------------------------------------------- the mark: two requests
def test_the_second_request_of_the_panel_completes_the_lesson_and_the_mark_is_watched(world, fixed_today):
    """2.5: the road of a teacher is TWO requests - the marks (``in_progress``), then «Завершить» with the SAME marks.  Packages 800 000 for 8 lessons (100 000 each): the lessons 3.11, 5.11 held (200 000 spent),
    the lesson 10.11 SAVED in progress; 11.11 the refund 600 000 (800 000 - 200 000, legal); the second request completes 10.11: 300 000 spent, 800 000 - 600 000 - 300 000 = -100 000: the debt 100 000 over the refund
    (the judge of 11.11 sees 10.11 as held: refundable 500 000).  The first request writes NO line; the second writes ONE line «после отметки» of 100 000 (a mark is a fact: no window, no refusal)."""
    from tests.test_ledger_freeze_a_pg import TUE, THU, paid, stand, student
    from tests.test_ledger_freeze_b_pg import save_marks

    g = stand(world, fixed_today, period_mode="lessons", lessons_per_payment=8)
    x = student(world, fixed_today, g, "Х", D(2026, 11, 2))
    paid(world, fixed_today, x, g, 800_000, D(2026, 11, 3))
    boss = owner(world)
    for day, lesson in ((D(2026, 11, 3), TUE), (D(2026, 11, 5), THU)):
        fixed_today(day)
        save_marks(world, g, day, lesson, {x: "present"}, who=boss, hhmm="17:00")
    fixed_today(D(2026, 11, 10))
    save_marks(world, g, D(2026, 11, 10), TUE, {x: "present"}, who=boss, hhmm="17:00", status="in_progress")
    fixed_today(D(2026, 11, 11))
    m = membership(world, x, g)
    r = boss.post(f"{API}/org/memberships/{m.id}/refunds", json={"amount": 600_000, "method": "cash", "reason": "Вернули за неиспользованные"})
    assert r.status_code == 201, r.text
    assert journal(world, MARK) == []
    save_marks(world, g, D(2026, 11, 10), TUE, {x: "present"}, who=boss, hhmm="18:00", status="completed")
    (line,) = journal(world, MARK)
    assert line.details["total"] == 100_000 and line.details["mark"]["lessonDate"] == "2026-11-10" and account(world, m.id, D(2026, 11, 11)).debt == 100_000


# ----------------------------------------------------------------------------------------------------------------- the cancel of a leaving
def _leave_world(w, fixed_today):
    """LATER world: the student is removed 13.11 (keep): the stay is closed."""
    g, s, m = later_world(w, fixed_today)
    leave = owner(w).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(m.id), "action": "keep"}]})
    assert leave.status_code == 200, leave.text
    return g, s, m


def add_back(w, g, s, *, dry=False, confirm=None, who=None):
    body = {"confirmDebts": confirm} if confirm is not None else {}
    return (who or owner(w)).post(f"{API}/org/groups/{g.id}/students/{s.id}", params={"mode": "add", **({"dry_run": "true"} if dry else {})}, json=body)


def test_leave_undo_01_a_refund_in_any_group_after_the_leaving_forbids_the_cancel_and_names_the_group(world, fixed_today):
    """The refund after the leaving was made in the SECOND group of the student: the cancel of the leaving of the first is forbidden (the old rule looked at this group only), the words name the group."""
    g, s, m = later_world(world, fixed_today)
    other = centre(world, fixed_today, name="6Б")
    fixed_today(D(2026, 11, 13))
    r = owner(world).post(f"{API}/org/groups/{other.id}/students/{s.id}", params={"mode": "add"}, json={})
    assert r.status_code == 200, r.text
    m2 = membership(world, s, other)
    pay(world, m2, 100_000, D(2026, 11, 13))
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(m.id), "action": "keep"}]})
    assert r.status_code == 200, r.text
    r = owner(world).post(f"{API}/org/memberships/{m2.id}/refunds", json={"amount": 50_000, "method": "cash", "reason": "Вернули"})
    assert r.status_code == 201, r.text
    dry = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}", params={"mode": "add", "dry_run": "true"}, json={})
    assert dry.status_code == 200, dry.text
    undo = dry.json()["leave_undo"]
    assert undo["undone"] is False and "вернули аванс" in undo["text"] and "«6Б»" in undo["text"], undo


def test_leave_undo_02_the_payment_cancelled_after_the_leaving_the_cancel_of_the_leaving_brings_the_debt_back_and_asks(world, fixed_today):
    """Row «уход → отмена оплаты → отмена ухода».  LATER world, the student is removed 13.11, THEN the payment 144 000 is cancelled (the stay is closed: nothing is owed, nothing is asked).  The cancel of the leaving brings
    the stay back with its debt: owed 0 -> 144 000, the excess of the refund 144 000: the window of the single adding asks 144 000, the write without the list is 409, with it passes and writes ONE line; an administrator
    WITHOUT the right of the money is refused with NO number (window and write)."""
    g, s, m = _leave_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    quiet = void_payment(world, pid)
    assert quiet.status_code == 200 and quiet.json()["issued"] is None and journal(world) == [], quiet.text
    admin = make_client(world, user=world.admin)
    for dry in (True, False):
        r = add_back(world, g, s, dry=dry, who=admin)
        assert r.status_code == 409 and code(r) == "ISSUED_NEEDS_MONEY_RIGHT", r.text
        assert "144" not in without_ids(r.json()) and "issued" not in r.json()["detail"], r.text
    probe = add_back(world, g, s, dry=True)
    assert probe.status_code == 200 and probe.json()["issued"]["total"] == 144_000, probe.text
    refused = add_back(world, g, s)
    assert refused.status_code == 409 and code(refused) == "ISSUED_DEBTS_REQUIRED" and refused.json()["detail"]["issued"]["total"] == 144_000, refused.text
    done = add_back(world, g, s, confirm=confirm_of(probe.json()["issued"]))
    assert done.status_code == 200 and done.json()["leave_undo"]["undone"] is True and done.json()["issued"]["total"] == 144_000, done.text
    (line,) = journal(world, DEBT)
    assert line.details["total"] == 144_000 and live_sum(world, m) == 144_000


def test_leave_undo_04_a_record_the_leaving_and_its_cancel_the_record_comes_back_with_its_first_day(world, fixed_today):
    """Row «запись → уход → отмена».  Record 144 000 on 13.11; the leaving takes it back («снято» 144 000); the cancel of the leaving brings the stay back and asks 144 000 AGAIN: the new line is the old part returning
    (``returnOf`` = the old record, ``since`` = 13.11) - ONE live record, the day of the first confirmation."""
    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    (old,) = journal(world, DEBT)
    leave = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(m.id), "action": "keep"}]})
    assert leave.status_code == 200, leave.text
    assert live_sum(world, m) == 0
    probe = add_back(world, g, s, dry=True)
    assert probe.status_code == 200 and probe.json()["issued"]["total"] == 144_000, probe.text
    done = add_back(world, g, s, confirm=confirm_of(probe.json()["issued"]))
    assert done.status_code == 200 and done.json()["leave_undo"]["undone"] is True, done.text
    (new,) = [line for line in journal(world, DEBT) if line.id != old.id]
    (st,) = new.details["students"]
    assert (st["debt"], st["since"], st["returnOf"]) == (144_000, "2026-11-13", part_key(old)) and live_sum(world, m) == 144_000
    fixed_today(LATER_DAY)
    assert standing_days_of(world, m) == [(D(2026, 11, 13), 144_000)]


def test_leave_undo_03_a_bulk_request_refuses_the_row_with_a_code_and_writes_the_others(world, fixed_today):
    """«Пачка» (bulk) measures nothing: the row of a student whose leaving of today would be cancelled over money handed out is refused ``LEAVE_UNDO_SINGLE_ONLY`` («добавьте ученика отдельно»); the other two rows are written."""
    g, s, m = _leave_world(world, fixed_today)
    others = []
    for name in ("Боря", "Вика"):
        fixed_today(D(2026, 11, 13))
        others.append(enrol(world, fixed_today, g, name, day=D(2026, 11, 13)))
    for st in others:          # two new students are in the group; they leave and the group is the target again
        r = owner(world).post(f"{API}/org/groups/{g.id}/students/{st.id}/leave", json={})
        assert r.status_code == 200, r.text
    r = owner(world).post(f"{API}/org/groups/{g.id}/students/bulk", params={"mode": "add"}, json={"student_ids": [str(s.id), *[str(x.id) for x in others]]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["added"] == 2 and body["skipped"] == 1, body
    (skipped,) = body["skipped_details"]
    assert skipped["student_id"] == str(s.id) and skipped["code"] == "LEAVE_UNDO_SINGLE_ONLY", skipped


# ----------------------------------------------------------------------------------------------------------------- the stale list and the concurrent write
def test_the_stale_list_is_refused_with_the_fresh_one_and_nothing_is_written(world, fixed_today):
    """The window of the pause cut says 177 000 (the list L1).  Meanwhile the payment 144 000 is cancelled and confirmed (the excess is recognised: 144 000).  The cut with L1 is now 177 000 - 144 000 = 33 000: 409
    ``ISSUED_DEBTS_CHANGED`` with the FRESH block (33 000), the pause is not changed, no new line."""
    g, s, m = later_world(world, fixed_today)
    pid, pause = payment_id(world, m, 144_000), pause_id(world, m)
    cut = pause_patch(world, pause, "2026-11-12", "2026-11-15")
    stale = cut(dry=True).json()["issued"]
    assert stale["total"] == 177_000
    expect_block(lambda dry=False, confirm=None: void_payment(world, pid, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    lines_before = len(journal(world))
    r = cut(confirm=confirm_of(stale))
    assert r.status_code == 409 and code(r) == "ISSUED_DEBTS_CHANGED" and r.json()["detail"]["issued"]["total"] == 33_000, r.text
    world.db.expire_all()
    assert world.db.query(MembershipPause).filter_by(id=pause).one().last_day == D(2026, 11, 20) and len(journal(world)) == lines_before


def test_a_refund_that_comes_while_the_pause_change_holds_the_locks_waits_and_is_judged_by_the_new_account(world, fixed_today, monkeypatch):
    """Two threads.  The change of the pause 12-20 -> 12-15 (A) takes the locks of the group and the memberships and WAITS (a hook after the locks); the refund 177 000 (B) of the same student waits for the lock; A commits: the
    refund is judged by the NEW account (the period 444 000 begins 16.11: nothing returnable) and is REFUSED, nothing written.  Without the lock the refund would pass and the family would owe 177 000 over money handed out."""
    from sqlalchemy.orm import Session

    from src.auth.logica_service import PauseService
    from src.auth.payments_service import PaymentError
    from tests.test_payment_carry_over_pg import run_in_thread, wait_until_blocked

    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    put_pause(world, m, "2026-11-12", "2026-11-20")
    fixed_today(D(2026, 11, 13))
    pause = pause_id(world, m)
    engine = world.db.get_bind()
    locked, release = threading.Event(), threading.Event()
    real = ri.lock_memberships

    def hooked(db, group_id):
        real(db, group_id)
        if not locked.is_set():
            locked.set()
            assert release.wait(60)

    monkeypatch.setattr(ri, "lock_memberships", hooked)

    def change(session):
        from src.auth.payments_schemas import PausePatch

        watch = issued_check.IssuedWatch(session, str(world.org.id), actor_id=str(world.owner.id), money_right=True, memberships=[m.id], what="пауза изменена", source={"kind": "pause"})
        return watch.around(lambda: PauseService(session).patch(str(world.org.id), pause, str(world.owner.id), PausePatch(first_day=D(2026, 11, 12), last_day=D(2026, 11, 15), reason="Болезнь"), dry_run=False, money=True, owner=True, actor_role="owner"))()

    def take_back(session):
        from src.auth.payments_service import PaymentService

        return PaymentService(session).create_refund(str(world.org.id), m.id, str(world.owner.id), amount=177_000, method="cash", reason="Вернули", note=None, actor_role="owner")

    ta, oa = run_in_thread(engine, change)
    assert locked.wait(60), oa
    tb, ob = run_in_thread(engine, take_back)
    wait_until_blocked(engine)
    assert tb.is_alive()
    release.set()
    for t in (ta, tb):
        t.join(timeout=60)
    assert not ta.is_alive() and not tb.is_alive()
    assert "error" not in oa, oa.get("error")
    assert isinstance(ob.get("error"), PaymentError), ob
    world.db.expire_all()
    assert world.db.query(MembershipPause).filter_by(id=pause).one().last_day == D(2026, 11, 15)
    assert world.db.query(StudentRefund).filter_by(membership_id=m.id).count() == 0 and over_now(world, m, D(2026, 11, 13)) == 0 and journal(world) == []


# ----------------------------------------------------------------------------------------------------------------- no money handed out = no accounts
RUNS_PINNED = 15          # measured: the runs of ``billing_ledger.run_ledger`` of one confirmed cancel of a payment over a record
QUERIES_PINNED = 107          # (ALGO-101, was 105: the answer carries the row of the payments, its line «Оплата с» reads the stays and the corrections - two queries a page, whatever the number of rows)  the statements of ONE «поставить паузу» for a group of 6 students nobody refunded: measured: 106 on the head e113ba8 (before), 105 here (after); see the answer of the pack


def test_a_student_without_money_handed_out_costs_the_check_no_account_and_the_statements_are_pinned(world, fixed_today, monkeypatch):
    """«Охват без выданных денег» (2.2): a pause for a student nobody refunded - the check (``IssuedWatch``) runs NO account (``worlds_of`` and the read of the journal of money are never called) and the number of the
    statements of the whole road is pinned (a group of 6, one of them gets the pause)."""
    from sqlalchemy import event

    g = centre(world, fixed_today)
    people = [enrol(world, fixed_today, g, f"Ученик{i}") for i in range(6)]
    ms = [membership(world, p, g) for p in people]
    for m in ms:
        pay(world, m, 444_000, D(2026, 11, 12))

    def forbidden(*args, **kwargs):
        raise AssertionError("an account was run for a student with no money handed out")

    monkeypatch.setattr(ri, "worlds_of", forbidden)
    monkeypatch.setattr(ri, "confirmed_lines", forbidden)
    engine = world.db.get_bind()
    seen = []
    listener = lambda conn, cursor, statement, parameters, context, executemany: seen.append(statement)          # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        r = owner(world).post(f"{API}/org/memberships/{ms[0].id}/pauses", json={"first_day": "2026-11-13", "last_day": "2026-11-15", "reason": "Болезнь"})
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert r.status_code == 201, r.text
    assert not any("org_money_audit" in q for q in seen if q.lstrip().upper().startswith("SELECT") and "FROM org_money_audit" in q and "details" in q and "debt" in q.lower() and "action IN" in q), "the journal of the confirmed debts was read"
    assert len(seen) == QUERIES_PINNED, ("statements of the road", len(seen))


# ----------------------------------------------------------------------------------------------------------------- the import
def test_leave_undo_05_a_file_of_three_rows_one_of_them_a_leaving_of_today_over_money_handed_out_two_written_one_skipped(world, fixed_today):
    """2.6: the import measures nothing.  The file has three rows for the group «5А»: two new students and the student who was removed TODAY and holds money handed out (the cancel of his leaving would bring a debt back):
    the two are written, the third is SKIPPED with the code ``LEAVE_UNDO_SINGLE_ONLY`` (and does not stop the file); the student is still not in the group."""
    from io import BytesIO

    from openpyxl import Workbook

    from src.models.auth import Student, StudentGroup

    g, s, m = _leave_world(world, fixed_today)
    world.db.expire_all()
    left = world.db.query(Student).filter_by(id=s.id).one()
    wb = Workbook()
    wb.remove(wb.active)
    wb.create_sheet("Группы").append(["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"])
    sheet = wb.create_sheet("Ученики")
    sheet.append(["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"])
    sheet.append(["Новиков", "Ильдар", 7, None, g.name, None, None, None, None])
    sheet.append([left.last_name, left.first_name, left.class_level or 7, left.student_phone, g.name, None, None, None, None])
    sheet.append(["Орлова", "Мадина", 7, None, g.name, None, None, None, None])
    out = BytesIO()
    wb.save(out)
    from tests.import_q_helpers import answer_with, send, settle

    decisions, pv = settle(world, out.getvalue(), answer_with("student"))          # the contract of the import: the check -> the answer with the key and the token -> the write
    assert pv["counts"]["students_enrolled"] == 2 and [x["code"] for x in pv["skipped"]] == ["LEAVE_UNDO_SINGLE_ONLY"], pv["counts"]          # REL-2 п.2: the CHECK says it too
    r = send(world, "commit", out.getvalue(), decisions)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["counts"]["students_enrolled"] == 2, body["counts"]
    (skipped,) = [x for x in body["skipped"] if x["code"] == "LEAVE_UNDO_SINGLE_ONLY"]
    assert skipped["row"] == 3, skipped
    world.db.expire_all()
    assert world.db.query(StudentGroup).filter_by(student_id=s.id, group_id=g.id, is_active=True).count() == 0


# ----------------------------------------------------------------------------------------------------------------- the scope (П8) and the order of the writes (2.3)
def test_the_scope_of_an_action_in_one_group_reads_every_participation_of_the_student_that_holds_money(world, fixed_today):
    """П8 / 2.2: a pause in group A reads the account of the student in group B too when B holds money handed out (a refund): ``IssuedWatch.start`` has BOTH participations in ``was``; a student of the same group nobody
    refunded is not read at all (no refund, no transfer - no account).  The other group is only READ: the locks are those of the group of the action."""
    g = centre(world, fixed_today)
    other = centre(world, fixed_today, name="6Б")
    fixed_today(D(2026, 11, 12))
    s = enrol(world, fixed_today, g)
    quiet = enrol(world, fixed_today, g, "Тихий")
    owner(world).post(f"{API}/org/groups/{other.id}/students/{s.id}", params={"mode": "add"}, json={})
    m_a, m_b = membership(world, s, g), membership(world, s, other)
    for m in (m_a, m_b):
        pay(world, m, 800_000, D(2026, 11, 12))
        refund(world, m, 100_000, expected=None, expect=201)
    pay(world, membership(world, quiet, g), 444_000, D(2026, 11, 12))
    watch = issued_check.IssuedWatch(world.db, world.org.id, actor_id=world.owner.id, money_right=True, memberships=[m_a.id], what="пауза", source={})
    try:
        watch.start(lock=False)
        assert set(watch.was) == {str(m_a.id), str(m_b.id)}, sorted(watch.was)
    finally:
        world.db.rollback()
    by_group = issued_check.IssuedWatch(world.db, world.org.id, actor_id=world.owner.id, money_right=True, groups=[g.id], what="урок", source={}).start(lock=False)
    assert set(by_group.was) == {str(m_a.id), str(m_b.id)}, "a student nobody refunded is not read; the other group of the refunded student is"


def test_a_part_that_did_not_act_before_the_action_is_taken_back_before_the_new_line_so_the_day_stays(world, fixed_today, monkeypatch):
    """2.3 step 1.  The state that old data or a road without the retirement leaves (here made by holding the retirement back once): the record 144 000 does not act (the family paid it), but is still alive.  The next
    action that owes 144 000 takes the dormant part back FIRST - and the new line is that part coming back (``returnOf``, ``since`` = the day of the first record), ONE live record.  If the new line were written first,
    the day would be lost."""
    g, s, m = later_world(world, fixed_today)
    first = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, first, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    (old,) = journal(world, DEBT)
    fixed_today(D(2026, 11, 14))
    with monkeypatch.context() as hold:
        hold.setattr(issued_check.IssuedWatch, "_retire_after", lambda self: None)
        pay(world, m, 144_000, D(2026, 11, 14))
    assert journal(world, UNDONE) == [] and live_sum(world, m) == 144_000 and acting_sum(world, m) == 0, "the record is dormant: alive and not acting"
    fixed_today(D(2026, 11, 17))
    second = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, second, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    (new,) = [line for line in journal(world, DEBT) if line.id != old.id]
    (st,) = new.details["students"]
    assert (st["since"], st["returnOf"]) == ("2026-11-13", part_key(old)), st
    fixed_today(LATER_DAY)
    assert live_sum(world, m) == 144_000 and standing_days_of(world, m) == [(D(2026, 11, 13), 144_000)]


def test_a_record_of_two_parts_with_two_days_taken_back_whole_comes_back_part_by_part_each_under_its_own_first_day(world, fixed_today):
    """Д-1.6 in the writer (1.): 13.11 the record E1 = 144 000; 14.11 the family pays 144 000 (E1 is taken back); 15.11 the pause is cut to 12-15: 177 000 = the part of E1 coming back (since 13.11) + a NEW part 33 000
    (15.11): ONE record of two parts with two days.  16.11 the family pays 177 000: both parts are taken back, each by its part.  The cancel of that payment owes 177 000 again: the SAME two parts, 144 000 under 13.11
    and 33 000 under 15.11 (not both under the day of the last one); the live sum is 177 000 again."""
    g, s, m = later_world(world, fixed_today)
    first = payment_id(world, m, 144_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, first, dry=dry, confirm=confirm), 144_000, 0, 144_000, ok=200)
    (e1,) = journal(world, DEBT)
    fixed_today(D(2026, 11, 14))
    pay(world, m, 144_000, D(2026, 11, 14))
    fixed_today(D(2026, 11, 15))
    expect_block(pause_patch(world, pause_id(world, m), "2026-11-12", "2026-11-15"), 177_000, 0, 177_000, ok=200)
    (e2,) = [x for x in journal(world, DEBT) if x.id != e1.id]
    assert sorted((st["debt"], st["since"] if st.get("returnOf") else "new") for st in e2.details["students"]) == [(33_000, "new"), (144_000, "2026-11-13")]
    fixed_today(D(2026, 11, 16))
    pay(world, m, 177_000, D(2026, 11, 16))
    assert live_sum(world, m) == 0
    again = payment_id(world, m, 177_000)
    expect_block(lambda dry=False, confirm=None: void_payment(world, again, dry=dry, confirm=confirm), 177_000, 177_000, 0, ok=200)
    (e3,) = [x for x in journal(world, DEBT) if x.id not in (e1.id, e2.id)]
    got = sorted((st["debt"], st["since"], st["returnOf"]) for st in e3.details["students"])
    assert got == sorted([(144_000, "2026-11-13", part_key(e2, part_key(e1))), (33_000, "2026-11-15", part_key(e2))]), got
    fixed_today(LATER_DAY)
    assert live_sum(world, m) == 177_000 and standing_days_of(world, m) == [(D(2026, 11, 13), 144_000), (D(2026, 11, 15), 33_000)]


def test_the_chain_enrol_pay_pause_refund_all_a_mistaken_leaving_and_its_cancel_then_the_pause_cut_asks_the_whole_444_000(world, fixed_today):
    """3. The chain of the theory through the routes: the student comes 12.11, pays 444 000, the pause 12-30, the refund of ALL 444 000; a MISTAKEN leaving 13.11 and its cancel the same day (allowed by 2.6: no refund
    after the leaving, the single adding, nothing is asked); then the pause is cut to 12-12: the window says the whole 444 000 and the debt comes 13.11."""
    g, s, m = week_world(world, fixed_today)
    leave = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(m.id), "action": "keep"}]})
    assert leave.status_code == 200, leave.text
    back = add_back(world, g, s)
    assert back.status_code == 200 and back.json()["leave_undo"]["undone"] is True and back.json().get("issued") is None, back.text
    assert journal(world) == [] and owed_on(world, m, D(2026, 11, 13)) == 0
    expect_block(pause_patch(world, pause_id(world, m), "2026-11-12", "2026-11-12"), 444_000, 444_000, 0, ok=200)
    books(world, s, g, m, today=D(2026, 11, 13), debt_today=444_000)


def test_the_number_of_account_runs_of_one_action_is_pinned(world, fixed_today, monkeypatch):
    """2.: ``standing`` never runs an account itself (the caller passes the one it has).  The runs of ``billing_ledger.run_ledger`` of ONE cancel of a payment over a record (LATER world, 144 000) are counted and pinned."""
    from src.auth import billing_ledger as bl

    g, s, m = later_world(world, fixed_today)
    pid = payment_id(world, m, 144_000)
    confirm = confirm_of(void_payment(world, pid, dry=True).json()["issued"])
    real, runs = bl.run_ledger, []
    monkeypatch.setattr(bl, "run_ledger", lambda *a, **k: (runs.append(1), real(*a, **k))[1])
    r = void_payment(world, pid, confirm=confirm)
    assert r.status_code == 200, r.text
    assert len(runs) == RUNS_PINNED, ("runs of the account", len(runs))

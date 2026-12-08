"""TRANSFER-PRORATION А9 (03.12.2026, PostgreSQL): a leaving / a transfer in the middle of «свой месяц» is paid by LESSONS (the lessons that BEGAN before the moment of the leaving), the new group begins with its first
lesson from the moment of the transfer, the window and the record say the same, and the answer explains the sum of a transfer.  Through the routes of the product (the clock of a test is ``ops_helpers.clock``, Tashkent wall time).

The world (LESSONS 224: every number is written from these rows, by hand).  The price is 700 000 a month for both groups; the student joined on Wed 11.11.2026 (the clock 11:00): his personal period is 11.11 - 10.12 (30 days).
* group A, Mon / Wed / Fri 18:00 - the lessons of the period: 11 13 16 18 20 23 25 27 30 November, 2 4 7 9 December = 13;
* group B, Tue / Thu / Sat 18:00 - 12 14 17 19 21 24 26 28 November, 1 3 5 8 10 December = 13;
* the variant «10:00»: the Wednesday lesson of A is at 10:00 (Mon / Fri 18:00 + Wed 10:00; the same 13 dates);
* the variant «два урока»: Monday 10:00 and 16:00 (Mon 10:00, Mon 16:00).
A share is the price x lessons / 13 in whole thousands: 6/13 = 323 077 -> 323 000, 7/13 = 376 923 -> 377 000, 9/13 = 484 615 -> 485 000, 10/13 = 538 462 -> 538 000, 15/30 = 350 000.
"""
from datetime import date, datetime

import pytest

from src.models.auth import MembershipTransfer, StudentGroup

from tests.money1b_helpers import account
from tests.ops_helpers import clock, needs_pg, new_group, new_slot, new_student, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, D, build_org, cancel, client, set_payments, statement
from tests.pg_world import give_group_price

pytestmark = needs_pg

NB = "\u00a0"        # the thousands of the dictionary are separated by a non-breaking space
BALANCE_CHANGED = "Сумма изменилась, откройте окно заново"        # the one refusal of a window (``leave_service.BALANCE_CHANGED_TEXT``; the spec says «Пока окно было открыто…» - not the text of the code: see the report)


def slots(days, start="18:00", end="19:00", prefix="x"):
    return [new_slot(f"{prefix}{dow}", dow, start, end, "2026-09-01") for dow in days]


MWF = slots((1, 3, 5), prefix="a")
TTS = slots((2, 4, 6), prefix="b")
MWF_WED_10 = [new_slot("a1", 1, "18:00", "19:00", "2026-09-01"), new_slot("a3", 3, "10:00", "11:00", "2026-09-01"), new_slot("a5", 5, "18:00", "19:00", "2026-09-01")]
TWO_LESSONS = [new_slot("m10", 1, "10:00", "11:00", "2026-09-01"), new_slot("m16", 1, "16:00", "17:00", "2026-09-01")]


def world3(w, clock, *, a=MWF, b=TTS, price=700_000, pay_on="2026-12-01", paid=700_000, joined=datetime(2026, 11, 11, 6, 0), **block):
    """The centre of the table: groups A and B (700 000 each), the student in A since Wed 11.11 11:00; ``paid`` (a payment of the owner dated ``pay_on``).  Returns ``(A, B, student, membership in A)``."""
    clock.set("2026-11-11 11:00")
    set_payments(w, accounting_start_date="2026-10-01", **block)
    ga = new_group(w.db, w.org, w.ids, "A", "Лицей-А", w.A, a)
    gb = new_group(w.db, w.org, w.ids, "B", "Лицей-Б", w.B, b)
    s = new_student(w.db, w.org, w.ids, "s1", "Джалилова", "Мадина", ga, joined=joined)          # 11:00 Tashkent
    give_group_price(w.db, ga, price, valid_from=D(2026, 1, 1))
    give_group_price(w.db, gb, price, valid_from=D(2026, 1, 1))
    w.db.commit()
    m = member(w, s, ga)
    if paid:
        clock.set(f"{pay_on} 12:00")
        r = client(w, "owner").post(f"{API}/org/memberships/{m.id}/payments", json={"amount": paid, "paid_on": pay_on, "method": "cash"})
        assert r.status_code == 201, r.text
    return ga, gb, s, m


def member(w, s, g):
    w.db.expire_all()
    return w.db.query(StudentGroup).filter_by(student_id=s.id, group_id=g.id).one()


def transfer(w, s, a, b, *, dry=False, expect=200, **extra):
    r = client(w, "owner").post(f"{API}/org/groups/{b.id}/students/{s.id}", params={"mode": "transfer", **({"dry_run": "true"} if dry else {})}, json={"from_group_id": str(a.id), **extra})
    assert r.status_code == expect, r.text
    return r.json()


def leave_window(w, s, g):
    r = client(w, "owner").get(f"{API}/org/groups/{g.id}/students/{s.id}/leave-preview")
    assert r.status_code == 200, r.text
    (item,) = r.json()["memberships"]
    return item["money"]


def leave(w, s, g, *, expect=200, **item):
    from tests.waiting_lessons import resolve

    resolve(w)          # LEDGER-FREEZE Б3: the lessons that wait for a mark are resolved by the owner first (the old world never marked them)
    body = {"settle": [{"membership_id": str(member(w, s, g).id), "action": "keep", **item}]}
    r = client(w, "owner").post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json=body)
    assert r.status_code == expect, r.text
    return r.json()


def book(w, clock, s, g):
    """The account of the membership as the book reads it now: ``(ledger, first period)``."""
    led = account(w, member(w, s, g).id, clock.today)
    return led, next((x for x in led.segments if x.kind == "period"), None)


# ============================================================================================================ № 1, 2, 3: a transfer in the middle of the personal month


def test_a9_1_transfer_on_wednesday_before_the_lesson_old_9_of_13_new_group_begins_with_thursday(pg_session, clock):
    # 02.12 08:43: the lessons of A that began before: 11 13 16 18 20 23 25 27 30 November = 9 of 13 -> 700 000 x 9 / 13 = 485 000; carried 700 000 - 485 000 = 215 000.  B: its first lesson from the moment is Thu 03.12 18:00: the period is
    # 03.12 - 02.01, 700 000 - 215 000 = 485 000 to pay (it begins 03.12: nothing is charged yet).
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, seg.basis, seg.lessons_in_part, seg.lessons_in_period) == (485_000, "lessons", 9, 13)
    assert (old.charged, old.transferred_out, old.advance, old.debt) == (485_000, 215_000, 0, 0)
    new, nseg = book(w, clock, s, b)
    assert (new.first_billable, nseg.period_start, nseg.period_end, nseg.amount, nseg.money, nseg.unpaid) == (D(2026, 12, 3), D(2026, 12, 3), D(2027, 1, 2), 700_000, 215_000, 485_000)


def test_a9_2_transfer_on_wednesday_after_the_lesson_old_10_of_13(pg_session, clock):
    # 02.12 20:00: the lesson of 02.12 18:00 began before the moment: 10 of 13 -> 538 000; carried 162 000; B from Thu 03.12 18:00.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-02 20:00")
    transfer(w, s, a, b)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (538_000, 10, 13)
    assert (old.charged, old.transferred_out) == (538_000, 162_000)
    new, nseg = book(w, clock, s, b)
    assert (new.first_billable, nseg.period_start, nseg.money, nseg.unpaid) == (D(2026, 12, 3), D(2026, 12, 3), 162_000, 538_000)


def test_a9_3_the_new_group_has_a_lesson_on_the_day_of_the_transfer_after_the_moment_it_is_charged_from_it(pg_session, clock):
    # B2 = Tue / Thu / Sat 18:00 + Wed 19:00.  02.12 08:43: the first lesson of B2 from the moment is Wed 02.12 19:00 -> the new period begins 02.12 (not 03.12: the lesson is not free).  A: 9 of 13 -> 485 000, as in № 1.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, b=TTS + [new_slot("b3", 3, "19:00", "20:00", "2026-09-01")])
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, old.transferred_out) == (485_000, 215_000)
    new, nseg = book(w, clock, s, b)
    assert (new.first_billable, nseg.period_start, nseg.amount, nseg.money) == (D(2026, 12, 2), D(2026, 12, 2), 700_000, 215_000)


# ============================================================================================================ № 4, 5: the leaving, the window and the record


@pytest.mark.parametrize("hhmm, lessons, charge, advance", [("08:00", 6, 323_000, 377_000), ("20:00", 7, 377_000, 323_000)])
def test_a9_4_leaving_on_wednesday_25_11_before_and_after_the_lesson_the_window_is_the_record(pg_session, clock, hhmm, lessons, charge, advance):
    # 25.11 08:00: the lessons that began before: 11 13 16 18 20 23 = 6 of 13 -> 323 000 (the advance 700 000 - 323 000 = 377 000); 20:00: + the lesson of 25.11 18:00 = 7 of 13 -> 377 000 (advance 323 000).  The window = the record.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12")
    clock.set(f"2026-11-25 {hhmm}")
    window = leave_window(w, s, a)
    assert (window["charged_after_leave"], window["advance"]) == (charge, advance)
    leave(w, s, a, expected_advance=window["advance"], expected_unpaid=window["unpaid"], expected_as_of="2026-11-25")
    old, seg = book(w, clock, s, a)
    assert (seg.lessons_in_part, seg.lessons_in_period, old.charged, old.advance) == (lessons, 13, charge, advance)


def test_a9_5_a_lesson_began_between_the_window_and_the_record_is_409_and_the_repeat_is_7_of_13(pg_session, clock):
    # the window 25.11 17:59 says 6 of 13 (charge 323 000, advance 377 000); the lesson 18:00 begins; the record 18:01 would be 7 of 13 (advance 323 000): 409, the fresh numbers, nothing written; the repeat with them goes through.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12")
    clock.set("2026-11-25 17:59")
    window = leave_window(w, s, a)
    assert (window["charged_after_leave"], window["advance"]) == (323_000, 377_000)
    clock.set("2026-11-25 18:01")
    r = leave(w, s, a, expect=409, expected_advance=window["advance"], expected_unpaid=window["unpaid"], expected_as_of="2026-11-25")
    assert r["detail"]["code"] == "BALANCE_CHANGED" and r["detail"]["message"] == BALANCE_CHANGED
    assert r["detail"]["fresh"][0]["advance"] == 323_000
    assert member(w, s, a).is_active                                           # nothing written
    leave(w, s, a, expected_advance=323_000, expected_unpaid=0, expected_as_of="2026-11-25")
    old, seg = book(w, clock, s, a)
    assert (seg.lessons_in_part, old.charged, old.advance) == (7, 377_000, 323_000)


# ============================================================================================================ № 6, 7, 11: a pause, no schedule, a schedule that changed after the leaving


@pytest.mark.parametrize("sched, lessons", [(MWF, "mon wed fri"), (TTS, "tue thu sat")])
def test_a9_6_a_pause_the_denominator_is_the_lessons_of_the_whole_period_without_the_pause(pg_session, clock, sched, lessons):
    # the pause 20.11 - 30.11 (11 days that are not study days): the period is 11.11 - 21.12 (9 days in November + 21 in December = 30; the cut ends at the leaving 05.12).  Leaving Sat 05.12 08:00.
    # Mon / Wed / Fri: before the moment 11 13 16 18 November, 2 4 December = 6; after: 7 9 11 14 16 18 21 December = 7 -> 6 of 13 -> 323 000.
    # Tue / Thu / Sat: before 12 14 17 19 November, 1 3 December = 6 (the lesson Sat 05.12 18:00 is AFTER the moment 08:00); after: 5 8 10 12 15 17 19 December = 7 -> 6 of 13 -> 323 000.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=sched, paid=0)
    clock.set("2026-11-12 12:00")
    r = client(w, "owner").post(f"{API}/org/memberships/{ma.id}/pauses", json={"first_day": "2026-11-20", "last_day": "2026-11-30", "reason": "Болезнь"})
    assert r.status_code == 201, r.text
    clock.set("2026-12-05 08:00")
    window = leave_window(w, s, a)
    leave(w, s, a, expected_unpaid=window["unpaid"], expected_as_of="2026-12-05")
    old, seg = book(w, clock, s, a)
    assert (seg.lessons_in_part, seg.lessons_in_period, seg.amount, seg.nominal_days, seg.days[-1]) == (6, 13, 323_000, 30, D(2026, 12, 5)), lessons
    assert old.charged == 323_000


def test_a9_7_a_group_without_a_schedule_is_by_days(pg_session, clock):
    # no lessons at all: 11.11 - 25.11 = 15 days of 30 -> 350 000
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=[], pay_on="2026-11-12")
    clock.set("2026-11-25 08:00")
    leave(w, s, a)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, seg.basis, len(seg.days), seg.nominal_days) == (350_000, "days", 15, 30)


def test_a9_11_the_schedule_changed_after_the_leaving_moves_neither_the_numerator_nor_the_denominator(pg_session, clock):
    # leaving 25.11 08:00 on Mon / Wed / Fri -> 6 of 13 = 323 000.  Then (26.11) the slots are closed from 01.12 and Tue / Thu / Sat are made from 01.12: the sum of the closed leaving is the same (the template of the day of the leaving).
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12")
    clock.set("2026-11-25 08:00")
    leave(w, s, a)
    assert book(w, clock, s, a)[1].amount == 323_000
    clock.set("2026-11-26 12:00")
    c = client(w, "owner")
    for lesson in ("a1", "a3", "a5"):
        r = c.post(f"{API}/org/schedule/lessons/{lesson}/recurrence/end", json={"effectiveFrom": "2026-12-01", "reason": "Новое расписание", "groupId": str(a.id)})
        assert r.status_code == 200, r.text
    for dow in (2, 4, 6):
        r = c.post(f"{API}/org/schedule/lessons", json={"groupId": str(a.id), "dayOfWeek": dow, "startTime": "18:00", "endTime": "19:00", "validFrom": "2026-12-01"})
        assert r.status_code == 201, r.text
    clock.set("2026-12-02 12:00")
    seg = book(w, clock, s, a)[1]
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (323_000, 6, 13)


# ============================================================================================================ № 8, 9, 10: the centre cancelled a lesson, the window against the record


def recalc_on(w, clock):
    clock.set("2026-11-12 13:00")
    r = client(w, "owner").put(f"{API}/org/settings/payments", json={"centre_cancel_recalc": True})
    assert r.status_code == 200 and r.json()["centre_cancel_recalc"] is True, r.text


def test_a9_8_the_lesson_of_the_day_of_the_transfer_cancelled_by_the_centre_is_not_in_the_share_nothing_is_deducted(pg_session, clock):
    # the variant «10:00»: Wed 02.12 10:00 is cancelled by the centre (the deduction is on).  Transfer 02.12 08:43: the lesson began AFTER the moment: it is not among the 9 lessons of the old group -> 485 000, no deduction; carried 215 000.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=MWF_WED_10, pay_on="2026-11-12")
    recalc_on(w, clock)
    clock.set("2026-12-02 08:00")
    cancel(w, a, "a3", "2026-12-02")
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, seg.lessons_in_part, old.recalculated, old.charged, old.transferred_out) == (485_000, 9, 0, 485_000, 215_000)


def test_a9_9_a_lesson_cancelled_before_the_transfer_is_deducted_at_the_price_of_a_lesson_of_the_full_period(pg_session, clock):
    # Wed 18.11 18:00 is cancelled by the centre (the deduction is on); it still counts as a lesson: 9 of 13 = 485 000; a lesson costs 700 000 / 13 = 53 846 -> 54 000.  Kept 485 000 - 54 000 = 431 000; carried 700 000 - 431 000 = 269 000.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12")
    recalc_on(w, clock)
    clock.set("2026-11-18 08:00")
    cancel(w, a, "a3", "2026-11-18")
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, seg.lessons_in_part, old.recalculated, old.transferred_out) == (485_000, 9, 54_000, 269_000)
    assert old.charged - old.recalculated == 431_000


def test_a9_10_a_lesson_began_between_the_window_and_the_confirmation_of_a_transfer_is_409_the_repeat_is_the_new_sum(pg_session, clock):
    # the variant «10:00» (Wed 02.12 10:00).  The window 09:59: 9 lessons began -> carried 700 000 - 485 000 = 215 000.  The confirmation 10:01: the lesson began -> 10 of 13 = 538 000 -> carried 162 000: 409, nothing written; the repeat with 162 000 goes through.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=MWF_WED_10)

    def carried(answer):
        return next(int(n["amount"]) for n in answer["carried"] if n.get("code") == "payment_carried_over")

    clock.set("2026-12-02 09:59")
    window = transfer(w, s, a, b, dry=True)
    assert carried(window) == 215_000
    clock.set("2026-12-02 10:01")
    r = transfer(w, s, a, b, expect=409, expected_carried=215_000)
    assert r["detail"]["code"] == "BALANCE_CHANGED" and r["detail"]["carried"] == 162_000 and r["detail"]["message"] == BALANCE_CHANGED
    assert member(w, s, a).is_active and w.db.query(MembershipTransfer).filter_by(student_id=s.id).count() == 0
    transfer(w, s, a, b, expected_carried=162_000)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, seg.lessons_in_part, old.transferred_out) == (538_000, 10, 162_000)


# ============================================================================================================ № 12, 13, 14: two lessons a day, a return, two transfers in one day


def test_a9_12_two_lessons_a_day_the_morning_one_is_the_old_groups_the_afternoon_one_the_new_groups(pg_session, clock):
    # the price 800 000; A = Monday 10:00 and 16:00: the Mondays of 11.11 - 10.12 are 16 23 30 November, 7 December = 8 lessons.  B = Monday 16:00.  Transfer Mon 23.11 12:00: the lessons of A that began before: 16.11 (2) + 23.11 10:00 = 3 of 8
    # -> 800 000 x 3 / 8 = 300 000; carried 500 000.  The first lesson of B from the moment: Mon 23.11 16:00 -> the new period begins 23.11: no lesson is free, none is paid twice.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=TWO_LESSONS, b=[new_slot("b1", 1, "16:00", "17:00", "2026-09-01")], price=800_000, paid=800_000, pay_on="2026-11-12")
    clock.set("2026-11-23 12:00")
    transfer(w, s, a, b)
    old, seg = book(w, clock, s, a)
    assert (seg.lessons_in_part, seg.lessons_in_period, seg.amount, old.transferred_out) == (3, 8, 300_000, 500_000)
    new, nseg = book(w, clock, s, b)
    assert (new.first_billable, nseg.period_start, nseg.money) == (D(2026, 11, 23), D(2026, 11, 23), 500_000)


def test_a9_13_left_and_came_back_inside_the_period_is_one_period_with_no_double_payment(pg_session, clock):
    # left Wed 25.11 08:00, back Mon 30.11 12:00: the days between (26 - 29.11: 4 days) extend the period of 11.11 by 4 days: 11.11 - 14.12, charged ONCE 700 000 (not 6 of 13 + a second month).
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12")
    clock.set("2026-11-25 08:00")
    leave(w, s, a)
    clock.set("2026-11-30 12:00")
    r = client(w, "owner").post(f"{API}/org/groups/{a.id}/students/{s.id}", params={"mode": "add"}, json={})
    assert r.status_code == 200, r.text
    led = account(w, member(w, s, a).id, clock.today)
    periods = [x for x in led.segments if x.kind == "period"]
    assert [(x.period_start, x.period_end, x.amount) for x in periods] == [(D(2026, 11, 11), D(2026, 12, 14), 700_000)]
    assert (led.charged, led.debt, led.advance) == (700_000, 0, 0)


def test_a9_14_two_transfers_in_one_day_the_middle_group_charges_nothing_the_money_reaches_the_last(pg_session, clock):
    # A -> B 02.12 08:43, B -> C 02.12 08:50; B has no lesson on Wednesday: no lesson began between the two moments, so B is a stay of no day and charges 0.  A: 9 of 13 = 485 000, 215 000 go to B and on to C whole.  C: its first lesson
    # from the moment is Thu 03.12 18:00.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    c = new_group(w.db, w.org, w.ids, "C", "Лицей-В", w.C, TTS)
    give_group_price(w.db, c, 700_000, valid_from=D(2026, 1, 1))
    w.db.commit()
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    clock.set("2026-12-02 08:50")
    transfer(w, s, b, c)
    assert book(w, clock, s, a)[0].transferred_out == 215_000 and book(w, clock, s, a)[0].charged == 485_000
    mid, mseg = book(w, clock, s, b)
    assert (mid.charged, mid.transferred_in, mid.transferred_out, mseg) == (0, 215_000, 215_000, None)
    last, lseg = book(w, clock, s, c)
    assert (last.first_billable, lseg.period_start, lseg.money, lseg.unpaid) == (D(2026, 12, 3), D(2026, 12, 3), 215_000, 485_000)


# ============================================================================================================ № 15, 16, 17: the coverage, an arrival and an at once leaving, the common month


def test_a9_15_paid_until_and_the_pay_of_the_teacher_follow_the_lessons_of_the_share(pg_session, clock):
    # the leaving 02.12 08:43: 9 of 13 = 485 000; 242 500 are paid: 242 500 x 9 / 485 000 = 4.5 -> 4 lessons are covered (11 13 16 18 November): «оплачено до» is the day of the 4th lesson, Wed 18.11 (not a day counted by the calendar);
    # the lessons 20 23 25 27 30 November and 2 December are not paid (the pay of the teacher «по оплаченным» sees 4 paid lessons of the 9).
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12", paid=242_500)
    clock.set("2026-12-02 08:43")
    leave(w, s, a)
    led, seg = book(w, clock, s, a)
    assert (seg.amount, seg.covered_days, seg.covered_through, led.covered_through) == (485_000, 4, D(2026, 11, 18), D(2026, 11, 18))
    lessons = [D(2026, 11, d) for d in (11, 13, 16, 18, 20, 23, 25, 27, 30)] + [D(2026, 12, 2)]
    assert [led.lesson_paid(d) for d in lessons] == [True] * 4 + [False] * 6
    assert statement(w, member(w, s, a))["summary"]["paid_until"] == "2026-11-18"


def test_a9_16_a_student_who_came_on_tuesday_and_left_on_wednesday_before_the_lesson_pays_nothing(pg_session, clock):
    # joined Tue 24.11 12:00: the first lesson from the moment is Wed 25.11 18:00 -> the period 25.11 - 24.12 (13 lessons: 25 27 30 November, 2 4 7 9 11 14 16 18 21 23 December).  Left Wed 25.11 08:00: no lesson began -> 0 of 13 = 0 sum.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=0)
    from tests.money1b_helpers import fresh_student

    clock.set("2026-11-24 12:00")
    new = fresh_student(w, "Новичок")
    r = client(w, "owner").post(f"{API}/org/groups/{a.id}/students/{new.id}", params={"mode": "add"}, json={})
    assert r.status_code == 200, r.text
    assert member(w, new, a).periods[0].billing_from == D(2026, 11, 25)
    clock.set("2026-11-25 08:00")
    leave(w, new, a)
    led, seg = book(w, clock, new, a)
    assert (seg.period_start, seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (D(2026, 11, 25), 0, 0, 13)
    assert "0 уроков из 13" in seg.days_text and led.charged == 0


@pytest.mark.parametrize("hhmm, lessons, charge", [("08:00", 6, 323_000), ("20:00", 7, 377_000)])
def test_a9_17_the_common_month_a_leaving_on_a_lesson_day_before_and_after_the_lesson(pg_session, clock, hhmm, lessons, charge):
    # the shared month from the 1st: the cell of November has 13 lessons of A (Mon 2 9 16 23 30, Wed 4 11 18 25, Fri 6 13 20 27); the student came 11.11 (the lessons 11 13 16 18 20 23 25 27 30 are his).  Leaving Wed 25.11: before 18:00
    # -> 11 13 16 18 20 23 = 6 of 13 = 323 000; after -> 7 of 13 = 377 000.  The window is the record.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12", period_mode="calendar", billing_anchor="fixed_day", billing_day=1)
    clock.set(f"2026-11-25 {hhmm}")
    window = leave_window(w, s, a)
    assert window["charged_after_leave"] == charge
    leave(w, s, a, expected_advance=window["advance"], expected_unpaid=window["unpaid"], expected_as_of="2026-11-25")
    led, seg = book(w, clock, s, a)
    assert (seg.lessons_in_part, seg.lessons_in_period, seg.amount, led.charged) == (lessons, 13, charge, charge)


# ============================================================================================================ № 18: the chains - a forgiveness, «оплачено до», a refund before the transfer, a change of the way that is not yet in force


def test_a9_18a_forgiveness_x_transfer_the_forgiveness_is_used_only_as_far_as_the_cut_period_needs_it(pg_session, clock):
    # paid 400 000 (12.11), 300 000 forgiven (20.11: the debt of the whole period 700 000 - 400 000 = 300 000 is forgiven).  Transfer 02.12 08:43: the period is cut to 9 of 13 = 485 000: the money covers 400 000, the forgiveness is USED
    # only for the 85 000 that are left (the rest, 215 000, is thrown away: an advance is money only); debt 0, advance 0 -> carried 0 (not 700 000 - 485 000 = 215 000: that would hand over a forgiveness as money).
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12", paid=400_000)
    clock.set("2026-11-20 12:00")
    r = client(w, "owner").post(f"{API}/org/memberships/{ma.id}/writeoffs", json={"amount": 300_000, "reason": "договорённость с родителем", "effective_on": "2026-11-20"})
    assert r.status_code == 201, r.text
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, old.charged, old.written_off, old.debt, old.advance, old.transferred_out) == (485_000, 485_000, 85_000, 0, 0, 0)
    new, nseg = book(w, clock, s, b)
    assert (new.transferred_in, new.charged, nseg) == (0, 0, None)           # nothing came: B has no money and its period (from 03.12) is not in the book yet


def test_a9_18b_paid_until_x_transfer_the_days_paid_without_money_go_with_the_student_and_the_new_group_charges_after_them(pg_session, clock):
    # the notebook of the centre: A is «оплачено до 20.12» (no money).  A charges nothing before 21.12, the transfer on 02.12 carries no money (0) and the days (until 20.12) to B: B charges from 21.12 (not from its first lesson 03.12).
    from tests.money1b_helpers import opening_until

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=0)
    opening_until(w, ma, D(2026, 12, 20))
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    old, seg = book(w, clock, s, a)
    assert (old.charged, old.transferred_out) == (0, 0) and seg is None
    new, nseg = book(w, clock, s, b)
    assert (new.first_billable, new.covered_through) == (D(2026, 12, 21), D(2026, 12, 20))


def test_a9_18c_a_refund_before_the_transfer_the_carried_sum_is_the_money_that_is_left(pg_session, clock):
    # paid 900 000 on 01.12 (the period 700 000 is covered, 200 000 are an advance), 200 000 are refunded the same day.  Transfer 02.12 08:43: 9 of 13 = 485 000; the money that is left 900 000 - 200 000 = 700 000 -> carried 215 000 (as in № 1).
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=900_000)
    r = client(w, "owner").post(f"{API}/org/memberships/{ma.id}/refunds", json={"amount": 200_000, "method": "cash", "reason": "лишнее"})
    assert r.status_code in (200, 201), r.text
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, old.refunded, old.transferred_out, old.advance) == (485_000, 200_000, 215_000, 0)
    new, nseg = book(w, clock, s, b)
    assert (nseg.money, nseg.unpaid) == (215_000, 485_000)


def test_a9_18d_a_transfer_while_a_change_of_the_way_is_not_yet_in_force_old_side_by_the_old_way_new_side_by_the_new(pg_session, clock):
    # 01.12 the centre chooses the shared month from the 1st (it acts from the START OF THE NEXT PERIOD of each student: A's personal period 11.11 - 10.12 goes on in the old way).  Transfer 02.12 08:43: A = 9 of 13 = 485 000 (carried 215 000).
    # B: the student comes AFTER the saving: he has no running period, the shared month acts at once: the cell of December has 14 lessons (Tue 1 8 15 22 29, Thu 3 10 17 24 31, Sat 5 12 19 26), his are from Thu 03.12: 13 of 14 -> 700 000 x 13 / 14 = 650 000;
    # 650 000 - 215 000 = 435 000 to pay.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-01 12:30")
    r = client(w, "owner").put(f"{API}/org/settings/payments", json={"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1})
    assert r.status_code == 200, r.text
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period, old.transferred_out) == (485_000, 9, 13, 215_000)
    new, nseg = book(w, clock, s, b)
    assert (nseg.period_start, nseg.amount, nseg.lessons_in_part, nseg.lessons_in_period, nseg.money, nseg.unpaid) == (D(2026, 12, 1), 650_000, 13, 14, 215_000, 435_000)


# ============================================================================================================ А8: how the sum of a transfer is made


def test_a8_the_window_and_both_statements_explain_the_sum_of_a_transfer_in_the_words_of_the_server(pg_session, clock):
    # № 1: 02.12 08:43, A -> B.  paid 700 000, kept 485 000 (9 of 13 of 700 000), carried 215 000 = paid - kept = the sum of the link.
    import json
    import os

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-02 08:43")
    window = transfer(w, s, a, b, dry=True)
    (inside,) = window["transfer_explained"]
    assert (inside["paid_amount"], inside["kept_amount"], inside["carried_amount"], inside["lessons_in_part"], inside["lessons_in_period"], inside["part_amount"], inside["price"]) == (700_000, 485_000, 215_000, 9, 13, 485_000, 700_000)
    done = transfer(w, s, a, b)
    assert done["transfer_explained"] == window["transfer_explained"] and done["transfer_explained"][0]["carried_amount"] == 215_000
    link = w.db.query(MembershipTransfer).filter_by(student_id=s.id).one()
    out = statement(w, member(w, s, a))
    (row_out,) = [r for r in out["rows"] if r["type"] == "transfer_out"]
    assert row_out["sub"] is None and "sub" not in row_out["details"]["transfer"]                      # Ф8: the old group has no quiet line, and the words live in one field (the row's ``sub``)
    assert row_out["outflow"] == 215_000 == row_out["details"]["transfer"]["carried_amount"] == row_out["details"]["transfer"]["paid_amount"] - row_out["details"]["transfer"]["kept_amount"]
    (cut,) = [r for r in out["rows"] if r["type"] == "charge"]
    assert cut["sub"] == f"за 9 уроков из 13 · цена периода 700{NB}000" and cut["details"]["segment"]["days_text"] is None and cut["title"] == "Стоимость 11.11–02.12"      # Ф7: the share once
    inn = statement(w, member(w, s, b))
    (row_in,) = [r for r in inn["rows"] if r["type"] == "transfer_in"]
    assert row_in["sub"] == f"оплачено 700{NB}000 · за 9 уроков из 13 начислено 485{NB}000 · перешло 215{NB}000" and row_in["credit"] == 215_000
    assert link.at is not None
    target = os.environ.get("DUMP_TRANSFER_EXAMPLES")
    if target:
        for name, body in (("statement-transfer-out.json", {"row": row_out, "charge_row": cut}), ("statement-transfer-in.json", {"row": row_in}), ("transfer-preview.json", {"transfer_explained": window["transfer_explained"], "carried": window["carried"], "effects": window.get("effects")})):
            with open(os.path.join(target, name), "w", encoding="utf-8") as f:
                json.dump(body, f, ensure_ascii=False, indent=1, default=str)


# ============================================================================================================ FIX1: the edges of a period, the day of the coming, the one-day stay, the words of the window


def period_of(led, start):
    (seg,) = [x for x in led.segments if x.kind == "period" and x.period_start == start]
    return seg


@pytest.mark.parametrize("hhmm, lessons, charge, advance", [("08:00", 12, 646_000, 54_000), ("20:00", 13, 700_000, 0)])
def test_f1_leaving_on_the_last_day_of_the_personal_period_is_cut_by_the_moment_not_the_full_price(pg_session, clock, hhmm, lessons, charge, advance):
    # Tue / Thu / Sat 18:00, the period 11.11 - 10.12: 12 14 17 19 21 24 26 28 November, 1 3 5 8 10 December = 13 lessons.  Leaving Thu 10.12 08:00: 12 began before = 12 of 13 -> 700 000 x 12 / 13 = 646 153 -> 646 000 (54 000 left);
    # 20:00: the lesson of 18:00 began -> 13 of 13 = 700 000.  The window = the record.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=TTS)
    clock.set(f"2026-12-10 {hhmm}")
    window = leave_window(w, s, a)
    assert (window["charged_after_leave"], window["advance"]) == (charge, advance)
    leave(w, s, a, expected_advance=window["advance"], expected_unpaid=window["unpaid"], expected_as_of="2026-12-10")
    old, seg = book(w, clock, s, a)
    assert (seg.lessons_in_part, seg.lessons_in_period, seg.amount, old.advance) == (lessons, 13, charge, advance)


def test_f1_the_common_month_a_transfer_on_the_last_day_of_the_cell_before_the_last_lesson(pg_session, clock):
    # December Tue / Thu / Sat 18:00 = 14 lessons (1 3 5 8 10 12 15 17 19 22 24 26 29 31).  Transfer Thu 31.12 08:00: 13 began before -> 13 of 14 = 700 000 x 13 / 14 = 650 000 exactly (it was the full 700 000).
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=TTS, period_mode="calendar", billing_anchor="fixed_day", billing_day=1)
    clock.set("2026-12-31 08:00")
    transfer(w, s, a, b)
    led, _ = book(w, clock, s, a)
    seg = period_of(led, D(2026, 12, 1))
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (650_000, 13, 14)


def test_f1_the_common_month_a_stay_opened_by_a_transfer_on_the_first_day_of_the_cell_does_not_take_the_lesson_before_the_moment(pg_session, clock):
    # B: Tue 10:00 + Tue 18:00 + Thu 18:00 + Sat 18:00: December Tuesdays 1 8 15 22 29 twice (10), Thursdays 3 10 17 24 31 (5), Saturdays 5 12 19 26 (4) = 19 lessons.  Transfer Tue 01.12 12:00 (the first day of the cell): the lesson 10:00 of 01.12
    # began before the moment (A's), the one of 18:00 is B's -> 18 of 19 = 700 000 x 18 / 19 = 663 158 -> 663 000 (it was the full 700 000).
    w = build_org(pg_session)
    two_tuesdays = [new_slot("bt10", 2, "10:00", "11:00", "2026-09-01"), new_slot("bt18", 2, "18:00", "19:00", "2026-09-01"), new_slot("bth", 4, "18:00", "19:00", "2026-09-01"), new_slot("bsa", 6, "18:00", "19:00", "2026-09-01")]
    a, b, s, ma = world3(w, clock, b=two_tuesdays, period_mode="calendar", billing_anchor="fixed_day", billing_day=1)
    clock.set("2026-12-01 12:00")
    transfer(w, s, a, b)
    led, _ = book(w, clock, s, b)
    seg = period_of(led, D(2026, 12, 1))
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (663_000, 18, 19)


def test_f2_a_student_who_comes_after_the_lesson_of_today_is_charged_from_the_next_lesson_the_common_month(pg_session, clock):
    # December Mon / Wed / Fri 18:00 = 13 lessons (2 4 7 9 11 14 16 18 21 23 25 28 30).  Added Wed 02.12 19:30: the lesson of 18:00 began before him -> the first lesson is Fri 04.12: 12 of 13 = 646 153 -> 646 000.  The window «Оплата с» offers 04.12.
    from tests.money1b_helpers import fresh_student

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, period_mode="calendar", billing_anchor="fixed_day", billing_day=1, paid=0)
    clock.set("2026-12-02 19:30")
    new = fresh_student(w, "Новичок")
    r = client(w, "owner").get(f"{API}/org/groups/{a.id}/pay-from-default")
    assert r.status_code == 200 and r.json()["default_pay_from"] == "2026-12-04", r.text
    r = client(w, "owner").post(f"{API}/org/groups/{a.id}/students/{new.id}", params={"mode": "add"}, json={})
    assert r.status_code == 200, r.text
    assert r.json()["billing"]["pay_from"] == "2026-12-04"
    led, _ = book(w, clock, new, a)
    seg = period_of(led, D(2026, 12, 1))
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (646_000, 12, 13)


def test_f2_a_student_who_comes_after_the_lesson_of_today_the_personal_month_begins_with_the_next_lesson(pg_session, clock):
    from tests.money1b_helpers import fresh_student

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=0)
    clock.set("2026-12-02 19:30")
    new = fresh_student(w, "Новичок")
    r = client(w, "owner").post(f"{API}/org/groups/{a.id}/students/{new.id}", params={"mode": "add"}, json={})
    assert r.status_code == 200, r.text
    assert member(w, new, a).periods[0].billing_from == D(2026, 12, 4)
    led, _ = book(w, clock, new, a)
    assert led.first_billable == D(2026, 12, 4) and led.charged == 0          # the period 04.12 - 02.01 has not begun: nothing is charged yet


def test_f3_there_and_back_on_one_day_the_stay_in_the_middle_group_is_charged_by_the_mark_only(pg_session, clock):
    # B has Wed 09:00.  02.12 08:43 A -> B, 15:00 B -> A (the leaving of A is cancelled: the same stay).  The lesson of B began (09:00) between the two moments, but nobody was marked at it: B charges nothing, A has no debt.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, b=TTS + [new_slot("b3", 3, "09:00", "10:00", "2026-09-01")])
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    clock.set("2026-12-02 15:00")
    done = transfer(w, s, b, a)
    assert done["leave_undo"] is not None and done["leave_undo"]["undone"] is True
    mid, mother = book(w, clock, s, b)[0], book(w, clock, s, a)[0]
    assert (mid.charged, mid.debt) == (0, 0)
    assert (mother.debt, mother.charged) == (0, 700_000) and member(w, s, a).is_active


def test_f3_there_and_back_with_the_mark_the_lesson_is_the_stay_of_the_middle_group(pg_session, clock):
    from tests.lesson_rules_helpers import marks_of, reconcile, save

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, b=TTS + [new_slot("b3", 3, "09:00", "10:00", "2026-09-01")])
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    clock.set("2026-12-02 15:00")
    transfer(w, s, b, a)
    reconcile(w, b, "2026-12-02", "b3", who="owner")
    save(w, b, [s], "2026-12-02", "b3", who="owner", marks=marks_of([s], first_present=1))
    assert book(w, clock, s, b)[0].charged > 0          # the mark makes it a day of the stay (the sum is the one of the by-the-lessons share of that stay)


def test_f4_a_stay_of_one_day_is_judged_by_the_lessons_between_its_moments_in_the_book_and_in_the_table_of_the_openings(pg_session, clock):
    # A -> B 08:43 (B has Wed 09:00) -> C 15:00: B's stay of one day holds the lesson of 09:00 (no mark needed): the full loader and the loader of the table of the openings (``load_marks`` only) read the same stay.
    from src.auth import ledger_service as ls
    from src.auth import membership_periods

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, b=TTS + [new_slot("b3", 3, "09:00", "10:00", "2026-09-01")])
    c = new_group(w.db, w.org, w.ids, "C", "Лицей-В", w.A, slots((1, 3, 5), prefix="c"))
    w.db.commit()
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    clock.set("2026-12-02 15:00")
    transfer(w, s, b, c)
    mb = member(w, s, b)
    full = ls.LedgerLoader(w.db, str(w.org.id), clock.today)
    full.load_facts([mb.id])
    periods = membership_periods.periods_by_membership(w.db, [mb.id])
    table = ls.LedgerLoader(w.db, str(w.org.id), clock.today, ls.load_settings(w.db, str(w.org.id)))
    table.load_marks([(mb, b)], periods)
    stays_table = ls.stays_of_membership(mb, periods[mb.id], table.marked_of(mb.id))
    assert [(x.first, x.last) for x in full.stays[mb.id]] == [(x.first, x.last) for x in stays_table] == [(D(2026, 12, 2), D(2026, 12, 2))]


def f5_world(w, clock):
    """A's Mon / Wed / Fri slots are closed from 01.12 (edited 26.11), Tue / Thu / Sat begin 05.12: the day Wed 02.12 has no template."""
    a, b, s, ma = world3(w, clock)
    clock.set("2026-11-26 12:00")
    c = client(w, "owner")
    for lesson in ("a1", "a3", "a5"):
        r = c.post(f"{API}/org/schedule/lessons/{lesson}/recurrence/end", json={"effectiveFrom": "2026-12-01", "reason": "Новое расписание", "groupId": str(a.id)})
        assert r.status_code == 200, r.text
    for dow in (2, 4, 6):
        r = c.post(f"{API}/org/schedule/lessons", json={"groupId": str(a.id), "dayOfWeek": dow, "startTime": "18:00", "endTime": "19:00", "validFrom": "2026-12-05"})
        assert r.status_code == 201, r.text
    return a, b, s, ma


def test_f5_the_day_of_the_leaving_has_no_weekly_slots_the_rest_is_the_lessons_of_the_last_template_before_it(pg_session, clock):
    # П3: A's Mon / Wed / Fri slots are closed from 01.12, Tue / Thu / Sat begin 05.12 (edited 26.11); leaving Wed 02.12 08:00: no template of that day.  9 began before (11 13 16 18 20 23 25 27 30 November); the rest is the LAST template
    # that acted before the day (Mon / Wed / Fri of 30.11): 02.12 (18:00, after the moment) 04.12 07.12 09.12 = 4 -> 9 of 13 = 700 000 x 9 / 13 = 484 615 -> 485 000 (it was 9 of 9 = the full 700 000, then 9 of 12 by the schedule as it is now).
    w = build_org(pg_session)
    a, b, s, ma = f5_world(w, clock)
    clock.set("2026-12-02 08:00")
    leave(w, s, a)
    old, seg = book(w, clock, s, a)
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (485_000, 9, 13)


def test_f5_a_slot_added_after_the_leaving_moves_neither_part_of_the_share(pg_session, clock):
    w = build_org(pg_session)
    a, b, s, ma = f5_world(w, clock)
    clock.set("2026-12-02 08:00")
    leave(w, s, a)
    assert book(w, clock, s, a)[1].amount == 485_000
    clock.set("2026-12-03 12:00")
    r = client(w, "owner").post(f"{API}/org/schedule/lessons", json={"groupId": str(a.id), "dayOfWeek": 7, "startTime": "18:00", "endTime": "19:00", "validFrom": "2026-12-06"})
    assert r.status_code == 201, r.text
    seg = book(w, clock, s, a)[1]
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (485_000, 9, 13)


def test_f5_no_lesson_of_the_stay_inside_it_the_share_is_zero_not_by_days(pg_session, clock):
    # the Mon / Wed / Fri slots of A are closed from 11.11 (the day he joined), Tue / Thu / Sat begin 05.12: no template acted on 02.12 or on any day of the period before it, and the stay has no lesson either:
    # LEDGER-FREEZE А1 (the rule of the composition, accepted 08.12): the composition of the period is the schedule as it was WRITTEN when the period was agreed (11.11: the Mon / Wed / Fri slots are already stopped, the
    # Tue / Thu / Sat ones are written 05.12 - after the agreement - so they are outside); what is left is the 3 lessons of the stay's own days that the schedule still had (M = 3).  Not a single lesson of them lies inside
    # the stay 11.11 - 02.12 (the student has had none): 0 of 3 -> 700 000 x 0 / 3 = 0, by the LESSONS.  The student received no lesson - there is nothing to pay for (it was 22 days of 30 = 513 000 "by days", the
    # rule that the composition replaced: «by days» is only for a period with no composition at all).
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-11-10 12:00")
    c = client(w, "owner")
    for lesson in ("a1", "a3", "a5"):
        r = c.post(f"{API}/org/schedule/lessons/{lesson}/recurrence/end", json={"effectiveFrom": "2026-11-11", "reason": "Новое расписание", "groupId": str(a.id)})
        assert r.status_code == 200, r.text
    for dow in (2, 4, 6):
        r = c.post(f"{API}/org/schedule/lessons", json={"groupId": str(a.id), "dayOfWeek": dow, "startTime": "18:00", "endTime": "19:00", "validFrom": "2026-12-05"})
        assert r.status_code == 201, r.text
    clock.set("2026-12-02 08:00")
    leave(w, s, a)
    seg = book(w, clock, s, a)[1]
    assert (seg.basis, seg.amount, seg.lessons_in_part, seg.lessons_in_period) == ("lessons", 0, 0, 3)


def test_f6_a_pay_from_chosen_today_goes_with_the_student_to_the_group_of_a_transfer_on_the_same_day(pg_session, clock):
    from tests.money1b_helpers import fresh_student

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=0)
    clock.set("2026-12-02 09:00")
    new = fresh_student(w, "Новичок")
    r = client(w, "owner").post(f"{API}/org/groups/{a.id}/students/{new.id}", params={"mode": "add"}, json={"pay_from": "2026-12-15"})
    assert r.status_code == 200, r.text
    clock.set("2026-12-02 10:00")
    transfer(w, new, a, b)
    assert member(w, new, b).periods[-1].billing_from == D(2026, 12, 15)


def test_f9_a_membership_closed_by_a_transfer_says_moved_a_leaving_says_left(pg_session, clock):
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-02 08:43")
    transfer(w, s, a, b)
    summary = statement(w, member(w, s, a))["summary"]
    assert (summary["state_text"], summary["state_sub"]) == ("Расчёт закрыт", "переведён 02.12")


def test_f9_a_leaving_says_left(pg_session, clock):
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12")
    clock.set("2026-11-25 08:00")
    leave(w, s, a)
    assert statement(w, member(w, s, a))["summary"]["state_sub"] == "ушёл 25.11"


def test_f10_the_window_of_a_transfer_says_one_line_by_the_day_the_new_group_first_charges(pg_session, clock):
    # 02.12 08:43 A -> B: B's first lesson from the moment is Thu 03.12; its period 03.12 - 02.01 costs 700 000; 215 000 came: 485 000 to pay.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock)
    clock.set("2026-12-02 08:43")
    window = transfer(w, s, a, b, dry=True)
    lines = [x["message"] for x in window["warnings"] if x["code"] == "transfer_balance_after"]
    assert lines == [f"В «Лицей-Б» с 03.12: 700{NB}000, к оплате 485{NB}000"]
    assert "Со следующего дня" not in str(window) and "начнётся с" not in str(window.get("others"))
    assert window["recalc"]["lines"][0]["basis_text"].startswith("пересчёт по день перевода · 9 уроков из 13")


def test_f10_a_transfer_with_no_payment_says_the_whole_charge_is_to_pay_and_names_no_empty_move(pg_session, clock):
    # nothing paid: nothing to carry; B charges 700 000 from 03.12: to pay 700 000.  F11: the window does not say «Переносить нечего» next to the debt that stays («Останется долг»).
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=0)
    clock.set("2026-12-02 08:43")
    window = transfer(w, s, a, b, dry=True)
    lines = [x["message"] for x in window["warnings"] if x["code"] == "transfer_balance_after"]
    assert lines == [f"В «Лицей-Б» с 03.12: 700{NB}000, к оплате 700{NB}000"]
    texts = str(window["effects"])
    assert "Переносить нечего" not in texts and "Останется долг" in texts, texts


def test_f10_the_window_of_a_leaving_still_says_the_day_of_the_leaving(pg_session, clock):
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12")
    clock.set("2026-11-25 08:00")
    r = client(w, "owner").get(f"{API}/org/groups/{a.id}/students/{s.id}/leave-preview")
    assert r.status_code == 200, r.text
    assert "по день ухода" in str(r.json()) or r.json()["memberships"][0].get("recalc") is None


@pytest.mark.parametrize("hhmm", ["08:00", "20:00"])
def test_a_refund_of_an_advance_is_the_same_before_and_after_the_lesson_of_the_day(pg_session, clock, hhmm):
    # paid 1 400 000 (two months), charged 700 000 (the period begun): 700 000 are the advance whenever on 02.12 the refund is asked - before or after the lesson of 18:00; 700 001 is over the limit at both hours.
    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=1_400_000)
    clock.set(f"2026-12-02 {hhmm}")
    owner = client(w, "owner")
    over = owner.post(f"{API}/org/memberships/{ma.id}/refunds", json={"amount": 700_001, "method": "cash", "reason": "Возврат"})
    assert over.status_code in (409, 422), over.text
    ok = owner.post(f"{API}/org/memberships/{ma.id}/refunds", json={"amount": 700_000, "method": "cash", "reason": "Возврат"})
    assert ok.status_code == 201, ok.text


# ============================================================================================================ examples of the answers for the mock-up and the screens (only when DUMP_TRANSFER_EXAMPLES is set)


def test_a8_examples_of_the_answers_of_the_server_for_the_screens(pg_session, clock):
    # the world of the table А9: № 4 (leaving 25.11 08:00), № 7 (no schedule, leaving 25.11), № 10 (the refusal «a lesson began»), a transfer 02.12 08:43 without any payment.  Written only for the mock-up; the checks are of the numbers.
    import json
    import os

    target = os.environ.get("DUMP_TRANSFER_EXAMPLES")
    if not target:
        pytest.skip("examples are written only on request")

    def dump(name, body):
        with open(os.path.join(target, name), "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False, indent=1, default=str)

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, pay_on="2026-11-12")
    clock.set("2026-11-25 08:00")
    window = leave_window(w, s, a)
    leave(w, s, a, expected_advance=window["advance"], expected_unpaid=window["unpaid"], expected_as_of="2026-11-25")
    assert window["charged_after_leave"] == 323_000
    dump("statement-leave.json", {"window": window, "statement": statement(w, member(w, s, a))})

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=[], pay_on="2026-11-12")
    clock.set("2026-11-25 08:00")
    leave(w, s, a)
    st = statement(w, member(w, s, a))
    assert book(w, clock, s, a)[1].amount == 350_000
    dump("statement-no-schedule.json", {"statement": st})

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, a=MWF_WED_10)
    clock.set("2026-12-02 09:59")
    window = transfer(w, s, a, b, dry=True)
    clock.set("2026-12-02 10:01")
    r = transfer(w, s, a, b, expect=409, expected_carried=215_000)
    assert r["detail"]["carried"] == 162_000
    dump("transfer-409.json", {"window_0959": window, "refusal_1001": r})

    w = build_org(pg_session)
    a, b, s, ma = world3(w, clock, paid=0)
    clock.set("2026-12-02 08:43")
    window = transfer(w, s, a, b, dry=True)
    done = transfer(w, s, a, b)
    dump("transfer-unpaid.json", {"window": window, "done": done, "statement_old": statement(w, member(w, s, a)), "statement_new": statement(w, member(w, s, b))})


def test_a_saved_sheet_of_the_payroll_does_not_change_when_a_student_leaves_by_the_new_share(pg_session, clock):
    # PAYROLL: the sheet of November is saved on 26.11 (the owner paid, one lesson held); then a student leaves (his share is cut by lessons now): the SAVED sheet is the same, to the sum (a closed sheet is a fact).
    from tests.payroll_b1_helpers import MON, ORG, build, choose, hold, save_sheet

    w, g, people, members = build(pg_session, clock)
    choose(w, "paid")
    hold(w, g, people, "2026-11-02", MON)
    saved = save_sheet(w)
    assert saved.status_code in (200, 201), saved.text
    owner = client(w, "owner")
    before = owner.get(f"{ORG}/payroll/sheets", params={"month": "2026-11"}).json()
    assert before and before[0]["total_amount"] > 0, before
    r = owner.post(f"{API}/org/groups/{g.id}/students/{people[0].id}/leave", json={})
    assert r.status_code == 200, r.text
    after = owner.get(f"{ORG}/payroll/sheets", params={"month": "2026-11"}).json()
    assert [(x["teacher_id"], x["total_amount"], x.get("revision")) for x in after] == [(x["teacher_id"], x["total_amount"], x.get("revision")) for x in before]

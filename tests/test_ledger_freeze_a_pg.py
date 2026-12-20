"""LEDGER-FREEZE А2 (the core of the account, ALGO-53): the scenarios А-1 .. А-14 by the way of a person - the routes of the product, the real loader; the expectation is counted by hand from the calendar.

World (November 2026, 1.11 is a Sunday): Tue 3, 10, 17, 24 · Wed 4, 11, 18, 25 · Thu 5, 12, 19, 26.  Group «5А»: Tue + Thu 15:00-16:00 (the original schedule since 01.10), 800 000, the common month (1-30.11).  A slot that is
written down AFTER the moment of the agreement of a period (the later of the start of the period and the moment the student was written down) is not in the price of that period: the share stays what it was (the rule Р2).
The lessons of a student are counted at the clock of the test (12:00 of the day; a student is written down at 09:00, ``add``), so the lesson of 15:00 of the day of a leaving is his unless the leaving is at 10:00."""
from datetime import date

import pytest

from src.auth.service import AuthService
from tests.money1b_helpers import account, add, clock_at, fresh_student, set_schedule, slot
from tests.pg_world import ensure_billing, give_group_price, make_client, make_group, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_payments_service_pg import pay
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401  (fixture)

pytestmark = needs_pg
D = date
TUE, WED, THU = "s2", "s3", "s4"
TT = [slot(TUE, 2, "2026-10-01", "15:00", "16:00"), slot(THU, 4, "2026-10-01", "15:00", "16:00")]


@pytest.fixture(autouse=True)
def no_exams(monkeypatch):
    """A stop or a new version of a series asks exam-service for the exams of the dates: none in these worlds."""
    monkeypatch.setattr(AuthService, "_fetch_exam_recurring_end_impact", lambda s, **kw: {"can_end": True, "affected_exam_count": 0, "releasable_exam_count": 0, "blocked_exam_count": 0, "exams": []})
    monkeypatch.setattr(AuthService, "_release_exam_recurring_end", lambda s, **kw: [])


def stand(w, fixed_today, *, name="5А", price=800_000, slots=TT, start="2026-11-01", day=D(2026, 10, 28), **block):
    """The centre counts the common month from the 1st, the group has a price and the original schedule; ``day`` is the day the world is made."""
    fixed_today(day)
    settings_block(w, accounting_start_date=start, billing_anchor="fixed_day", billing_day=1, **block)
    g = make_group(w.db, w.org, w.teacher, name)
    give_group_price(w.db, g, price)
    set_schedule(w, slots, g)
    set_schedule(w, [], w.group)          # the default group of the world meets every day: it would block the teacher
    ensure_billing(w, g, price=None)
    return g


def student(w, fixed_today, g, name, day, **params):
    """A student is written down in ``g`` on ``day`` (09:00)."""
    fixed_today(day)
    s = fresh_student(w, name)
    add(w, s, group=g, mode="add", **params)
    return s


def written_down(w, fixed_today, g, day, valid_from, weekday=3):
    """The slot is added through the route on ``day`` (the journal line ``lesson_added`` is the moment of the record) and acts from ``valid_from``."""
    fixed_today(day)
    r = owner(w).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": weekday, "startTime": "15:00", "endTime": "16:00", "validFrom": valid_from, "format": "offline"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def stopped(w, fixed_today, g, day, from_day, lesson=THU):
    fixed_today(day)
    r = owner(w).post(f"{API}/org/schedule/lessons/{lesson}/recurrence/end", json={"effectiveFrom": from_day, "reason": "Курс закончен", "groupId": str(g.id)})
    assert r.status_code == 200, r.text


def paid(w, fixed_today, s, g, amount, day):
    """The payment is made on its own day (a payment cannot be dated in the future)."""
    fixed_today(day)
    pay(w, s, g, amount=amount, paid_on=day)


def led(w, s, g, day):
    return account(w, membership(w, s, g).id, day)


def part(ledger, start):
    """The period (cell) of the ledger that starts on ``start``: ``(amount, basis, lessons of the student, lessons of the period)``."""
    (seg,) = [x for x in ledger.segments if x.kind == "period" and x.period_start == start]
    return (seg.amount, seg.basis, seg.lessons_in_part, seg.lessons_in_period)


def leave(w, fixed_today, g, s, day, hhmm="16:30", refund=None):
    """The student leaves ``g`` on ``day`` at ``hhmm``; ``refund``: the whole refundable sum goes back."""
    fixed_today(day)
    base = f"{API}/org/groups/{g.id}/students/{s.id}"
    with clock_at(hhmm):
        mem = owner(w).get(f"{base}/leave-preview").json()["memberships"][0]
    action = {"membership_id": str(membership(w, s, g).id), "action": "keep"}
    if refund:
        action = {**action, "action": "refund", "expected_refundable": mem["money"]["refundable"], "method": "cash"}
        assert mem["money"]["refundable"] == refund, mem["money"]
    with clock_at(hhmm):
        r = owner(w).post(f"{base}/leave", json={"settle": [action]})
    assert r.status_code == 200, r.text


NOV = D(2026, 11, 1)
DEC = D(2026, 12, 1)


# ---------------------------------------------------------------------------------------------------------------- А-1 .. А-4
def test_a1_a_slot_added_after_the_agreement_does_not_change_the_price_of_the_period(world, fixed_today):
    # hand: Alia is written down Wed 11.11 («Оплата с» 11.11), pays 500 000.  Her lessons: Thu 12, Tue 17, Thu 19, Tue 24, Thu 26 = 5 of 8 = 800 000 x 5/8 = 500 000.  The Wednesday written down 14.11 (from 18.11: 18, 25) is not in her price.
    g = stand(world, fixed_today)
    alia = student(world, fixed_today, g, "Аля", D(2026, 11, 11), pay_from="2026-11-11")
    paid(world, fixed_today, alia, g, 500_000, D(2026, 11, 11))
    assert part(led(world, alia, g, D(2026, 11, 12)), NOV) == (500_000, "lessons", 5, 8)
    wed = written_down(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")
    for day in (D(2026, 11, 14), D(2026, 11, 20), D(2026, 11, 27)):
        after = led(world, alia, g, day)
        assert part(after, NOV) == (500_000, "lessons", 5, 8) and (after.charged, after.debt, after.advance) == (500_000, 0, 0), day          # was: 7 of 10 = 560 000, a debt of 60 000
    assert [after.lesson_cover(D(2026, 11, d), wed).outside for d in (18, 25)] == [True, True] and after.lesson_cover(D(2026, 11, 19), THU).outside is False          # the seam: the Wednesday is outside her price


def test_a2_a_student_of_the_whole_month_pays_the_price_of_the_month_the_added_slot_changes_nothing(world, fixed_today):
    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Полный", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    written_down(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")
    after = led(world, s, g, D(2026, 11, 27))
    assert part(after, NOV)[:2] == (800_000, "full") and (after.charged, after.debt, after.advance) == (800_000, 0, 0)


def test_a3_a_leaving_after_the_lesson_costs_four_of_eight_before_and_after_a_slot_is_added_and_a_slot_is_stopped(world, fixed_today):
    # hand: 800 000 paid; he leaves Thu 12.11 at 16:30 (after the lesson): 3, 5, 10, 12 = 4 of 8 = 400 000, 400 000 are refunded.  Then the Wednesday (14.11) and a stop of Thursday (from 20.11): nothing about the closed account moves.
    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Ушёл", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    leave(world, fixed_today, g, s, D(2026, 11, 12), refund=400_000)
    want = (400_000, 0, 0)
    assert part(led(world, s, g, D(2026, 11, 13)), NOV) == (400_000, "lessons", 4, 8)
    for step in (lambda: written_down(world, fixed_today, g, D(2026, 11, 14), "2026-11-18"), lambda: stopped(world, fixed_today, g, D(2026, 11, 16), "2026-11-20")):
        step()
        after = led(world, s, g, D(2026, 11, 27))
        assert part(after, NOV) == (400_000, "lessons", 4, 8) and (after.charged, after.debt, after.advance) == want       # was: 4 of 10 = 320 000, a false advance of 80 000


def test_a4_the_price_of_a_deducted_lesson_stays_100_000_when_a_slot_is_added(world, fixed_today):
    # hand: paid 800 000; the centre cancels Tue 10.11 with a recalculation: 800 000 / 8 = 100 000 is deducted and refunded.  Then the Wednesday is added: the deduction is 100 000 still (was 800 000 / 10 = 80 000, a debt of 20 000).
    g = stand(world, fixed_today, recalc_history=[{"from": "min", "on": True}])
    s = student(world, fixed_today, g, "Вычет", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    fixed_today(D(2026, 11, 9))
    r = owner(world).post(f"{API}/org/groups/{g.id}/attendance", json={"lessonDate": "2026-11-10", "lessonId": TUE, "status": "cancelled", "records": {}, "cancellationReason": "Преподаватель заболел"})
    assert r.status_code == 200, r.text
    fixed_today(D(2026, 11, 11))
    before = led(world, s, g, D(2026, 11, 11))
    assert (before.recalculated, before.advance, before.debt) == (100_000, 100_000, 0)
    r = owner(world).post(f"{API}/org/memberships/{membership(world, s, g).id}/refunds", json={"amount": 100_000, "method": "cash", "reason": "возврат за отмену"})
    assert r.status_code == 201, r.text
    written_down(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")
    after = led(world, s, g, D(2026, 11, 14))
    assert (after.recalculated, after.advance, after.debt, after.charged) == (100_000, 0, 0, 800_000)


# ---------------------------------------------------------------------------------------------------------------- А-5 .. А-7
def test_a5_a_stop_written_after_the_agreement_does_not_move_the_denominator(world, fixed_today):
    # hand: a stop of Thursday from 20.11 is written down 02.11 - after the agreement of the whole month (01.11).  He leaves 12.11 after the lesson: 3, 5, 10, 12 = 4 of 8 = 400 000 (was 4 of 7 = 457 000).
    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Полный", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    stopped(world, fixed_today, g, D(2026, 11, 2), "2026-11-20")
    leave(world, fixed_today, g, s, D(2026, 11, 12), refund=400_000)
    assert part(led(world, s, g, D(2026, 11, 13)), NOV) == (400_000, "lessons", 4, 8)


def test_a6_a_stop_written_before_the_agreement_is_in_the_denominator(world, fixed_today):
    # hand: the same stop (written 02.11).  A new student is written down Mon 23.11: Tue 3, 10, 17, 24 + Thu 5, 12, 19 (before the stop) = 7; his lesson Tue 24.11 = 1 of 7 = 114 000 (not 1 of 4 = 200 000).
    g = stand(world, fixed_today)
    stopped(world, fixed_today, g, D(2026, 11, 2), "2026-11-20")
    s = student(world, fixed_today, g, "Новый", D(2026, 11, 23))
    paid(world, fixed_today, s, g, 114_000, D(2026, 11, 23))
    leave(world, fixed_today, g, s, D(2026, 11, 24), refund=None)
    assert part(led(world, s, g, D(2026, 11, 25)), NOV) == (114_000, "lessons", 1, 7)


def test_a7_a_move_of_a_day_is_the_same_slot_the_denominator_is_the_view_at_the_agreement(world, fixed_today):
    # hand: Tuesday becomes Wednesday from 16.11 (written 12.11, after Alia's agreement of 11.11).  Alia: M = Tue 3, 10, 17, 24 + Thu = 8; her lessons Thu 12, Wed 18, Thu 19, Wed 25, Thu 26 = 5 = 500 000; no lesson is «outside».
    g = stand(world, fixed_today)
    alia = student(world, fixed_today, g, "Аля", D(2026, 11, 11), pay_from="2026-11-11")
    paid(world, fixed_today, alia, g, 500_000, D(2026, 11, 11))
    fixed_today(D(2026, 11, 12))
    r = owner(world).put(f"{API}/org/schedule/lessons/{TUE}/recurrence", json={"effectiveFrom": "2026-11-16", "dayOfWeek": 3, "startTime": "15:00", "endTime": "16:00", "reason": "Перенос дня", "groupId": str(g.id)})
    assert r.status_code == 200, r.text
    after = led(world, alia, g, D(2026, 11, 27))
    assert part(after, NOV) == (500_000, "lessons", 5, 8) and (after.debt, after.advance) == (0, 0)
    assert [after.lesson_cover(D(2026, 11, d), TUE).outside for d in (18, 25)] == [False, False] and after.lesson_cover(D(2026, 11, 19), THU).outside is False


# ---------------------------------------------------------------------------------------------------------------- А-8, А-9
def test_a8_the_first_schedule_of_a_group_without_one_does_not_turn_a_closed_stay_into_lessons(world, fixed_today):
    # hand: group «Н» has no schedule, 800 000.  U1 is written down 03.11, pays 800 000, is taken out 12.11: by days 10 of 30 = 267 000, 533 000 are refunded.  13.11 the group gets its first schedule (Tue + Thu).
    # U1 (closed before it was written down): 267 000 still, no advance.  U2 («Оплата с» 01.11, still in the group): the whole month 800 000, no lessons «outside».
    g = stand(world, fixed_today, name="Н", slots=[])
    u1 = student(world, fixed_today, g, "У1", D(2026, 11, 3))
    u2 = student(world, fixed_today, g, "У2", D(2026, 11, 2), pay_from="2026-11-01")
    paid(world, fixed_today, u1, g, 800_000, D(2026, 11, 3))
    paid(world, fixed_today, u2, g, 800_000, D(2026, 11, 3))
    leave(world, fixed_today, g, u1, D(2026, 11, 12), refund=533_000)
    assert part(led(world, u1, g, D(2026, 11, 13)), NOV) == (267_000, "days", None, None)
    fixed_today(D(2026, 11, 13))
    for weekday in (2, 4):
        written_down(world, fixed_today, g, D(2026, 11, 13), "2026-11-13", weekday)
    first = led(world, u1, g, D(2026, 11, 27))
    assert part(first, NOV)[:2] == (267_000, "days") and (first.charged, first.debt, first.advance) == (267_000, 0, 0)       # was: by lessons 0 -> a false advance of 267 000
    second = led(world, u2, g, D(2026, 11, 27))
    # R6 (rule 15.1 / 8): was: the whole month 800 000, no advance (U2 «Оплата с» 01.11) -> now: the month is still running when the first schedule is written (13.11), so it is counted by lessons from the opening: Tue 17, 24 + Thu 19, 26 = 4 of 8
    # (Tue 3, 10, 17, 24 + Thu 5, 12, 19, 26) = 400 000, and the 400 000 left of the 800 000 paid is an advance -> why: the owner's decision «the month of the opening is counted by lessons»; the whole price comes back with the answer «Группа занималась».  U1 (closed) is unchanged
    assert part(second, NOV)[:3] == (400_000, "lessons", 4) and (second.debt, second.advance) == (0, 400_000)


def test_a9_the_original_schedule_written_in_the_month_of_the_connection_counts_in_full(world, fixed_today):
    # hand: group «К»: Monday from 15.10 and Wednesday from 16.10 are ONE (the original) schedule.  October 2026 (1.10 - Thursday): Mon 5, 12, 19, 26 + Wed 7, 14, 21, 28 = 8.  «Оплата с» 15.10: 19, 21, 26, 28 = 4 of 8 = 400 000.
    g = stand(world, fixed_today, name="К", slots=[slot("mon", 1, "2026-10-15", "15:00", "16:00"), slot("wed", 3, "2026-10-16", "15:00", "16:00")], start="2026-10-01", day=D(2026, 10, 15))
    s = student(world, fixed_today, g, "Октябрь", D(2026, 10, 15), pay_from="2026-10-15")
    assert part(led(world, s, g, D(2026, 10, 30)), D(2026, 10, 1)) == (400_000, "lessons", 4, 8)


# ---------------------------------------------------------------------------------------------------------------- А-10 .. А-14
def test_a10_a_personal_month_leaving_counts_five_of_nine_whatever_the_added_slot(world, fixed_today):
    # hand: «свой месяц», 900 000, Tue + Thu.  The period of the student 10.11-09.12: Tue 10, 17, 24, 1, 8 + Thu 12, 19, 26, 3 = 9.  The Wednesday is added 14.11 (from 18.11).  He leaves 26.11 at 10:00 (before the lesson): 10, 12, 17, 19, 24 = 5 of 9 = 500 000.
    g = stand(world, fixed_today, price=900_000, start="2026-10-01", day=D(2026, 10, 1))
    settings_block(world, billing_anchor="payment_date")
    s = student(world, fixed_today, g, "Свой", D(2026, 11, 10))
    written_down(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")
    leave(world, fixed_today, g, s, D(2026, 11, 26), hhmm="10:00")
    (seg,) = [x for x in led(world, s, g, D(2026, 11, 27)).segments if x.kind == "period"]
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (500_000, 5, 9)                  # was: 7 of 13 = 485 000


def test_a11_a_student_written_down_after_the_slot_has_it_in_the_denominator(world, fixed_today):
    # hand: the Wednesday is added 14.11 (from 18.11).  A student written down 20.11: the agreement 20.11, the Wednesday is in: M = 8 + Wed 18, 25 = 10; he leaves 26.11 after the lesson: 24, 25, 26 = 3 of 10 = 240 000.
    g = stand(world, fixed_today)
    wed = written_down(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")
    s = student(world, fixed_today, g, "После", D(2026, 11, 20))
    leave(world, fixed_today, g, s, D(2026, 11, 26))
    after = led(world, s, g, D(2026, 11, 27))
    assert part(after, NOV) == (240_000, "lessons", 3, 10)
    assert after.lesson_cover(D(2026, 11, 25), wed).outside is False


def test_a12_the_moment_of_the_record_decides_not_the_day_of_pay_from(world, fixed_today):
    # hand: the Wednesday is added 14.11 (from 18.11); a student is written down 20.11 with «Оплата с» 11.11: the agreement is 20.11 - the Wednesday is in: M = 10; N = 12, 17, 18, 19, 24, 25, 26 = 7 = 560 000.
    g = stand(world, fixed_today)
    written_down(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")
    s = student(world, fixed_today, g, "Ретро", D(2026, 11, 20), pay_from="2026-11-11")
    assert part(led(world, s, g, D(2026, 11, 27)), NOV) == (560_000, "lessons", 7, 10)


def test_a13_a_slot_with_a_later_start_is_in_the_next_month_whose_agreement_is_after_it(world, fixed_today):
    # hand: the Wednesday is added 14.11 «со 02.12».  November does not change; December 2026 (1.12 - Tuesday): Tue 1, 8, 15, 22, 29 + Wed 2, 9, 16, 23, 30 + Thu 3, 10, 17, 24, 31 = 15: the whole month 800 000; a student who leaves 03.12 after the lesson: 1, 2, 3 = 3 of 15 = 160 000.
    g = stand(world, fixed_today)
    whole = student(world, fixed_today, g, "Полный", D(2026, 10, 28))
    gone = student(world, fixed_today, g, "Ушёл", D(2026, 10, 28))
    written_down(world, fixed_today, g, D(2026, 11, 14), "2026-12-02")
    leave(world, fixed_today, g, gone, D(2026, 12, 3))
    assert part(led(world, whole, g, D(2026, 12, 4)), NOV)[:2] == (800_000, "full") and part(led(world, whole, g, D(2026, 12, 4)), DEC)[:2] == (800_000, "full")
    assert part(led(world, gone, g, D(2026, 12, 4)), DEC) == (160_000, "lessons", 3, 15)


def test_a14_a_personal_month_that_began_after_the_slot_was_added_has_it_in_the_price(world, fixed_today):
    # hand: «свой месяц» 900 000; the Wednesday is added 14.11 (from 18.11); written down Mon 16.11, the period of the student begins with his first lesson Tue 17.11 (17.11-16.12; the agreement 17.11 - after the record): Tue 17, 24, 1, 8, 15 + Wed 18, 25, 2, 9, 16 + Thu 19, 26, 3, 10 = 14;
    # he leaves 26.11 after the lesson: 17, 18, 19, 24, 25, 26 = 6 of 14 = 900 000 x 6/14 = 385 714 -> 386 000.
    g = stand(world, fixed_today, price=900_000, start="2026-10-01", day=D(2026, 10, 1))
    settings_block(world, billing_anchor="payment_date")
    wed = written_down(world, fixed_today, g, D(2026, 11, 14), "2026-11-18")
    s = student(world, fixed_today, g, "Свой", D(2026, 11, 16))
    leave(world, fixed_today, g, s, D(2026, 11, 26))
    after = led(world, s, g, D(2026, 11, 27))
    (seg,) = [x for x in after.segments if x.kind == "period"]
    assert (seg.amount, seg.lessons_in_part, seg.lessons_in_period) == (386_000, 6, 14)
    assert after.lesson_cover(D(2026, 11, 18), wed).outside is False


# ---------------------------------------------------------------------------------------------------------------- the seam of А1.7 (until the decision of a series, part В)
def test_the_seam_a_held_lesson_outside_the_price_of_the_student_waits_for_a_decision_in_the_payroll_and_costs_him_nothing(world, fixed_today):
    # hand: Alia (T 11.11) pays 500 000 = 5 of 8; the Wednesday 18.11 written down 14.11 is outside her price.  Both lessons are held with her present: Thu 12.11 is paid by the ordinary rule, Wed 18.11 is «ждёт решения» (``undecided``) -
    # nothing is charged to her for it, nothing is paid to the teacher for it until a decision.
    from types import SimpleNamespace

    from src.auth.payments_service import PaymentService
    from tests.test_payroll_pg import calc, lesson

    g = stand(world, fixed_today)
    alia = student(world, fixed_today, g, "Аля", D(2026, 11, 11), pay_from="2026-11-11")
    paid(world, fixed_today, alia, g, 500_000, D(2026, 11, 11))
    # LEDGER-FREEZE В3: the seam of the part А is replaced by the DECISION of the series: the owner's own choice is recorded at once (the default: not paid, see В-1), a series added by the TEACHER waits (``wait``) - the state this test is about
    fixed_today(D(2026, 11, 14))
    r = make_client(world, user=world.teacher).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": 3, "startTime": "15:00", "endTime": "16:00", "validFrom": "2026-11-18", "format": "offline"})
    assert r.status_code == 201, r.text
    wed = r.json()["id"]
    fixed_today(D(2026, 11, 27))
    lesson(world, D(2026, 11, 12), {alia: "present"}, group=g, lesson_id=THU)
    lesson(world, D(2026, 11, 18), {alia: "present"}, group=g, lesson_id=wed)
    m = membership(world, alia, g)
    cover = PaymentService(world.db).lesson_coverage(str(world.org.id), [m.id], D(2026, 11, 1), D(2026, 11, 30))
    assert cover[(m.id, D(2026, 11, 12), THU)].outside is False and cover[(m.id, D(2026, 11, 18), wed)].outside is True
    sheet = calc(world, SimpleNamespace(label="2026-11"), teacher_ids=[str(world.teacher.id)])["sheets"][0]
    states = {(mk["date"], mk["lesson_id"]): mk["state"] for line in sheet["lines"] for mk in line["marks"]}
    assert states[("2026-11-18", wed)] == "undecided" and states[("2026-11-12", THU)] != "undecided"
    assert led(world, alia, g, D(2026, 11, 27)).charged == 500_000                                            # the student is charged nothing for the Wednesday

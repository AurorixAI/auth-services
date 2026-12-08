"""LEDGER-FREEZE, пачка Г2 (деньги части В, тупики и цена списка, доработки части Б): the scenarios by the way of a person (the routes of the product); the expectation is counted by hand from the calendar.

World = that of the part В (``test_ledger_freeze_v_pg``): November 2026 (1.11 is a Sunday), «5А» Tue + Thu 15:00, 800 000, the common month, 8 lessons, the lesson of the month = 800 000 / 8 = 100 000.  Alia is written down Wed 11.11:
5 of 8 = 500 000.  The Wednesday written down 14.11 «with 18.11» (18, 25.11) is the series; «платно» = 2 x 100 000 = 200 000 for Alia."""
import pytest

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth import money_reconcile as mr
from src.auth import pay_tails_report as report
from tests.money1b_helpers import clock_at
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_a_pg import D, THU, TUE, led, leave, no_exams, paid, stand, student  # noqa: F401
from tests.test_ledger_freeze_b_pg import due_of  # noqa: F401
from tests.test_ledger_freeze_v_pg import add_series, decide, hold, pair_states, row_of, series_piece
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)
from tests.test_pay_tails_money_pg import forgive

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def alia_only(w, fixed_today, pay=500_000):
    g = stand(w, fixed_today)
    alia = student(w, fixed_today, g, "Аля", D(2026, 11, 11), pay_from="2026-11-11")
    paid(w, fixed_today, alia, g, pay, D(2026, 11, 11))
    return g, alia


def decided_paid(w, fixed_today, g, entry, hhmm="15:00", day=D(2026, 11, 14)):
    """The series is made «платно» on ``day`` at ``hhmm`` by one of the two ways: the window of adding (``add``) or the decision after a free adding (``decide``)."""
    if entry == "add":
        with clock_at(hhmm):
            return add_series(w, fixed_today, g, day, "2026-11-18", students="paid", payroll="include")["id"]
    lesson = add_series(w, fixed_today, g, day, "2026-11-18")["id"]
    with clock_at(hhmm):
        out = decide(w, g, lesson, students="paid", payroll="include")
    assert "issued" not in out
    return lesson


# ---------------------------------------------------------------------------------------------------------------- п. 6: прощение до первого урока
def test_g2_6_a_forgiveness_after_the_decision_lies_on_the_new_lessons_before_the_first_lesson(world, fixed_today):
    # hand: decision 14.11 15:00 «платно»: the piece 2 x 100 000 = 200 000 is a debt from the decision (first lesson 18.11).  The forgiveness of 15.11 on 200 000 lies on it: debt 0, forgiven 200 000.  100 000 -> debt 100 000.
    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    fixed_today(D(2026, 11, 15))
    forgive(world, alia, g, 200_000)
    after = led(world, alia, g, D(2026, 11, 15))
    assert (after.debt, after.written_off) == (0, 200_000) and series_piece(after) == [(200_000, ["18.11", "25.11"], 0)]


def test_g2_6_a_smaller_forgiveness_leaves_the_rest_of_the_debt(world, fixed_today):
    g, alia = alia_only(world, fixed_today)
    decided_paid(world, fixed_today, g, "add")
    fixed_today(D(2026, 11, 15))
    forgive(world, alia, g, 100_000)
    after = led(world, alia, g, D(2026, 11, 15))
    assert (after.debt, after.written_off) == (100_000, 100_000)


def test_g2_6_a_forgiveness_of_the_period_entered_before_the_decision_does_not_lie_on_the_piece(world, fixed_today):
    # hand: Alia pays 300 000 of 500 000 (debt 200 000); the forgiveness of 200 000 on 14.11 10:00 covers the PERIOD; the decision at 15:00 of the same day: the piece 200 000 stays a debt, nothing of the forgiveness is moved to it.
    g, alia = alia_only(world, fixed_today, pay=300_000)
    fixed_today(D(2026, 11, 14))
    with clock_at("10:00"):
        forgive(world, alia, g, 200_000)
    decided_paid(world, fixed_today, g, "add")
    after = led(world, alia, g, D(2026, 11, 14))
    assert (after.debt, after.written_off) == (200_000, 200_000) and series_piece(after) == [(200_000, ["18.11", "25.11"], 200_000)]


def test_g2_6_paid_free_paid_before_the_first_lesson_a_forgiveness_between_does_not_lie_on_the_new_piece(world, fixed_today):
    # hand: «платно» 14.11, forgiveness 15.11 on 200 000 (debt 0), «бесплатно» 16.11, «платно» 17.11: the forgiveness is older than the new charge -> it lies nowhere: debt 200 000, forgiven 0, the term from 17.11 (+4 = 21.11)
    g, alia = alia_only(world, fixed_today)
    lesson = decided_paid(world, fixed_today, g, "add")
    fixed_today(D(2026, 11, 15))
    forgive(world, alia, g, 200_000)
    fixed_today(D(2026, 11, 16))
    decide(world, g, lesson, students="free")
    mid = led(world, alia, g, D(2026, 11, 16))
    assert (mid.debt, series_piece(mid)) == (0, [])
    fixed_today(D(2026, 11, 17))
    decide(world, g, lesson, students="paid")
    after = led(world, alia, g, D(2026, 11, 17))
    assert (after.debt, after.written_off, after.advance) == (200_000, 0, 0)
    assert due_of(world, alia, g, D(2026, 11, 17)) == ("due", 200_000, 0, D(2026, 11, 21), 0)


# ---------------------------------------------------------------------------------------------------------------- п. 7: возврат до решения
def refund_at(w, fixed_today, alia, g, amount, day, hhmm, *, effective_on=None, expect=201):
    fixed_today(day)
    body = {"amount": amount, "method": "cash", "reason": "ученик просит"}
    if effective_on:
        body["effective_on"] = effective_on.isoformat()
    with clock_at(hhmm):
        r = owner(w).post(f"{API}/org/memberships/{membership(w, alia, g).id}/refunds", json=body)
    assert r.status_code == expect, r.text
    return r


def nothing_over(w, alia, g, day):
    w.db.expire_all()
    (entry,) = ls.LedgerLoader(w.db, str(w.org.id), day).run([membership(w, alia, g).id])
    assert bl.outflows_over_limit(entry.inp) == ()
    assert report.dump(w.db, [w.org.id], day)["refunds_over_limit"] == []
    out = mr.run(w.db, apply=True, only=[w.org.id])
    assert [i for i in out["items"] if i["invariant"] in ("I-2", "I-7")] == [], out["items"]


@pytest.mark.parametrize("entry", ["add", "decide"])
def test_g2_7_case1_a_refund_before_the_day_of_the_decision_is_not_spoiled_by_it(world, fixed_today, entry):
    # hand: Alia pays 700 000 (period 500 000 + advance 200 000); refund 200 000 Fri 13.11; «платно» Sat 14.11 15:00: the world of 13.11 has NO piece -> over 0; she owes 200 000 from 14.11, the term 18.11; the night and the report are silent
    g, alia = alia_only(world, fixed_today, pay=700_000)
    refund_at(world, fixed_today, alia, g, 200_000, D(2026, 11, 13), "12:00")
    decided_paid(world, fixed_today, g, entry)
    fixed_today(D(2026, 11, 14))
    after = led(world, alia, g, D(2026, 11, 14))
    assert after.debt == 200_000 and series_piece(after) == [(200_000, ["18.11", "25.11"], 200_000)]
    assert due_of(world, alia, g, D(2026, 11, 14)) == ("due", 200_000, 0, D(2026, 11, 18), 0)
    nothing_over(world, alia, g, D(2026, 11, 14))


@pytest.mark.parametrize("entry", ["add", "decide"])
def test_g2_7_case2_a_refund_of_the_same_day_before_the_moment_of_the_decision(world, fixed_today, entry):
    # hand: refund 200 000 on 14.11 at 10:00, «платно» the same day at 15:00: by MOMENTS the refund is earlier -> over 0, no block, debt 200 000
    g, alia = alia_only(world, fixed_today, pay=700_000)
    refund_at(world, fixed_today, alia, g, 200_000, D(2026, 11, 14), "10:00")
    decided_paid(world, fixed_today, g, entry)
    fixed_today(D(2026, 11, 14))
    assert led(world, alia, g, D(2026, 11, 14)).debt == 200_000
    nothing_over(world, alia, g, D(2026, 11, 14))


def test_g2_7_case3_a_refund_after_the_decision_is_judged_with_the_piece(world, fixed_today):
    # hand: «платно» 14.11 15:00, Alia 700 000 paid = 500 000 + 200 000 of the piece: can be returned 700 000 - 700 000 = 0 -> the refund 14.11 16:00 is refused
    g, alia = alia_only(world, fixed_today, pay=700_000)
    decided_paid(world, fixed_today, g, "add")
    r = refund_at(world, fixed_today, alia, g, 200_000, D(2026, 11, 14), "16:00", expect=422)
    assert r.json()["detail"]["code"] == "REFUND_EXCEEDS_ADVANCE" and r.json()["detail"]["refundable"] == 0


def test_g2_7_case4_a_refund_dated_before_the_decision_but_entered_after_it_is_refused(world, fixed_today):
    # hand: «платно» 14.11; a refund dated 12.11 entered 16.11: what can be returned at the entry = 700 000 - 700 000 = 0 -> refused
    g, alia = alia_only(world, fixed_today, pay=700_000)
    decided_paid(world, fixed_today, g, "add")
    r = refund_at(world, fixed_today, alia, g, 200_000, D(2026, 11, 16), "12:00", effective_on=D(2026, 11, 12), expect=422)
    assert r.json()["detail"]["code"] == "REFUND_EXCEEDS_ADVANCE" and r.json()["detail"]["refundable"] == 0


# ---------------------------------------------------------------------------------------------------------------- п. 8: выходной во входе книги
def test_g2_8_a_day_off_written_beforehand_is_not_in_the_block_nor_in_the_account(world, fixed_today):
    # hand: the day off of 25.11 is written first; the Wednesday 14.11 «платно»: the block names 18.11 only (1 lesson), the account after the writing has 1 x 100 000 - one number in both
    g, alia = alia_only(world, fixed_today)
    fixed_today(D(2026, 11, 13))
    r = owner(world).post(f"{API}/org/days-off", json={"dateFrom": "2026-11-25", "dateTo": "2026-11-25", "reason": "Хайит"})
    assert r.status_code == 201, r.text
    probe = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include", dry=True)
    assert probe["newLessons"]["dates"] == ["2026-11-18"] and probe["newLessons"]["datesText"] == "ср 18.11"
    made = add_series(world, fixed_today, g, D(2026, 11, 14), "2026-11-18", students="paid", payroll="include")
    assert made["newLessons"]["dates"] == ["2026-11-18"]
    after = led(world, alia, g, D(2026, 11, 14))
    assert series_piece(after) == [(100_000, ["18.11"], 100_000)]

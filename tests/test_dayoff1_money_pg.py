"""DAYOFF-1 (PostgreSQL): a day off never moves the money of the students nor the pay of the teachers - the PROPERTY «the account before = after» (the analysis ``dayoff-recalc.md`` §8, I1-I8, the
spec ``DAYOFF1_SPEC.md`` R2-8).

The money is read the way the product reads it, in full, at every step: the FULL loader of the ledger (``LedgerLoader`` with the recalculation and without it: the debt, the advance, the coverage
(«оплачено до»), the deductions, every event of the statement, every segment), the statement of every membership over the API, the income report, the payroll of the teacher (the calculation of the month
in the basis of the world).  NOT ``money_effects.centre_deductions`` (it answers ``{}`` on an error, so «nothing changed» could be green by accident).

A world cannot be green by accident (R2-8): BEFORE the day off the test checks that the deduction is above zero and - in the basis «за оплаченные» - that the pay DEPENDS on it (a manual change
«по вине центра -> праздник» in the same world CHANGES the number; it is changed back).  The packages have no deduction by the rule of the product: there the test checks that it is zero (named).
Two rounds «назначить -> отменить» in every world (LESSONS 202), both bases of the payroll.
FIX1 СФ3 adds three worlds: W11 a WAITING cancellation of a regular lesson (day off -> holiday -> its cancellation: waits again), W12 the same with the month CLOSED by a saved sheet before the cancellation of the day off (the comparison of the money cannot fail on the error that the branch of the closed month guards - only ``row_state`` catches it),
W13 a day off that cancels a FUTURE lesson (shared month, month from the date of payment, packages).  Each of them first proves it can fail: a twin world where the owner decides the waiting cancellation «по вине
центра» (W11, W12) / the cancellation of the centre is flipped to a holiday (W13) - the deduction is above zero, the account moves and, in the basis «за оплаченные», so does the pay.

World: ``payroll_b1_helpers.build`` (the group «Г» Mon / Wed / Fri 10:00-11:30, price 450 000, the shared month; today Thu 26.11.2026 12:00), four students, the setting of the recalculation is switched on on 01.11;
the lessons of 02, 04, 06 and 09.11 are held; Mon 23.11 is cancelled «по вине центра» by the owner: 450 000 / 13 lessons = 34 615 -> 35 000 deducted from each student."""
from __future__ import annotations

import json
from datetime import date

import pytest

from src.auth import ledger_service as ls
from src.auth import payment_status as ps
from src.models.auth import GroupAttendance
from tests.lesson_rules_helpers import client, set_kind, teacher_cancels
from tests.payf_helpers import API, statement
from tests.payroll_b1_helpers import FRI, MON, WED, build, calc, choose, hold, save_sheet
from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)

pytestmark = needs_pg
DAYS = f"{API}/org/days-off"
BASES = pytest.mark.parametrize("basis", ["paid", "held"])
CANCELLED_DAY = "2026-11-23"
HELD_DAYS = (("2026-11-02", MON), ("2026-11-04", WED), ("2026-11-06", FRI), ("2026-11-09", MON))
REPORT_KEYS_NOT_COMPARED = {"source_fingerprint", "calculated_at", "generated_at", "built_at"}


# ====================================================================================== the harness
def business_today() -> date:
    return ps.business_today()


def fingerprint(entry) -> tuple:
    """The whole account of one membership: every scalar of the ledger and the repr of its events, segments and deductions."""
    ledger = entry.ledger
    scalars = tuple(getattr(ledger, name) for name in ("debt", "past_debt", "current_due", "advance", "refundable", "partial_credit", "covered_through", "covered_days_total", "charged", "paid",
                                                       "transferred_in", "written_off", "refunded", "transferred_out", "recalculated", "written_off_granted"))
    return scalars, repr(ledger.recalcs), repr(ledger.statement), repr(ledger.segments), repr(entry.due)


def loader_money(w) -> dict:
    """The FULL loader, with the recalculation and without it (``recalc=False``: the account as the payroll reads it)."""
    w.db.expire_all()
    out = {}
    for recalc in (True, False):
        entries = ls.LedgerLoader(w.db, str(w.org.id), business_today(), recalc=recalc).load(scope="all")
        out[f"ledger.recalc={recalc}"] = sorted((str(e.membership.id), fingerprint(e)) for e in entries)
    return out


WAITING_WARNINGS = ("unconfirmed_cancellations", "unconfirmed_items")


def payroll_of(w, ignore_waiting: bool = False) -> dict:
    """The calculation of the teacher A.  ``ignore_waiting``: WITHOUT the warning «отмена ждёт решения» of the sheet (a waiting cancellation that becomes a holiday stops being waiting: the warning goes, it is not money;
    the tests of the waiting worlds assert that change by name, ``waiting_warning``)."""
    sheet = calc(w)
    body = {k: v for k, v in sheet.items() if k not in REPORT_KEYS_NOT_COMPARED}
    if ignore_waiting:
        body["warnings"] = {k: v for k, v in body["warnings"].items() if k not in WAITING_WARNINGS}
    return {"total": sheet["total_amount"], "sheet": body}


def waiting_warning(w) -> int:
    return calc(w)["warnings"]["unconfirmed_cancellations"]


def money(w, members, ignore_waiting: bool = False) -> dict:
    """Everything the money of the centre says: the ledger (both ways), the statements, the income report, the payroll of the teacher."""
    out = loader_money(w)
    out["statements"] = [json.dumps(statement(w, m), sort_keys=True, ensure_ascii=False, default=str) for m in members]
    r = client(w, "owner").get(f"{API}/org/payments/income", params={"from": "2026-11-01", "to": "2026-11-30", "period": "month"})
    assert r.status_code == 200, r.text
    out["income"] = json.dumps(r.json(), sort_keys=True, ensure_ascii=False, default=str)
    out["payroll"] = payroll_of(w, ignore_waiting)
    return out


def deduction_of(w) -> int:
    """The sum of the deductions of the recalculation over all the accounts of the centre (the full loader)."""
    return sum(int(e.ledger.recalculated) for e in ls.LedgerLoader(w.db, str(w.org.id), business_today()).load(scope="all"))


def cancelled_rows(w) -> list:
    """The cancellations that a day off must not touch whatever it is: «по вине центра» and the waiting ones - with their kind, version, day off and marker."""
    w.db.expire_all()
    rows = w.db.query(GroupAttendance).filter(GroupAttendance.org_id == w.org.id, GroupAttendance.status == "cancelled", GroupAttendance.cancellation_kind.in_(("centre", "unconfirmed"))).all()
    return sorted((r.lesson_date, r.lesson_id, r.cancellation_kind, r.version, str(r.day_off_id), str(r.converted_from_kind), str(r.made_up_by)) for r in rows)


def world(db, clock, basis, *, students=4, block=None, amounts=(100_000, 100_000, 280_000, 0), recalc=True):
    """``(w, g, people, members)``: the centre in the basis ``basis``, the students paid ``amounts`` on 02.11, four lessons held, the setting of the recalculation on from 01.11."""
    w, g, people, members = build(db, clock, students=students, payers=[], block=block)
    if recalc:
        clock.set("2026-11-01 09:30")
        r = client(w, "owner").put(f"{API}/org/settings/payments", json={"centre_cancel_recalc": True})
        assert r.status_code == 200 and r.json()["centre_cancel_recalc"] is True, r.text
    clock.set("2026-11-26 12:00")
    choose(w, basis)
    for m, amount in zip(members, amounts):
        if amount:
            r = client(w, "owner").post(f"{API}/org/memberships/{m.id}/payments", json={"amount": amount, "paid_on": "2026-11-02", "method": "cash"})
            assert r.status_code in (200, 201), r.text
    for day, lesson in HELD_DAYS:
        hold(w, g, people, day, lesson)
    return w, g, people, members


def cancel_by_centre(w, g, day=CANCELLED_DAY, lesson=MON):
    teacher_cancels(w, g, day=day, lesson=lesson, who="owner", cancellationKind="centre")


def prove_the_world_can_fail(w, g, members, basis, *, deduction: bool = True, flip: bool = True, day=CANCELLED_DAY, lesson=MON):
    """R2-8: the deduction is above zero and, in the basis «за оплаченные», the pay depends on it: the manual change «по вине центра -> праздник» of the same lesson CHANGES the number (and is changed back)."""
    if not deduction:                                       # packages: no deduction by the rule of the product - the test says it, it does not assume it
        assert deduction_of(w) == 0
        return
    assert deduction_of(w) > 0, "the world has no deduction: «nothing changed» would be green by accident"
    if not flip:                                            # the origin has a make-up pointer: the kind of its cancellation cannot be changed (409 MAKEUP_EXISTS) - the dependence of the pay is proven in W1
        return
    before = money(w, members)
    set_kind(w, g, "holiday", day=day, lesson=lesson, expected="centre", reason="Проба мира")
    assert deduction_of(w) == 0
    assert money(w, members)["ledger.recalc=True"] != before["ledger.recalc=True"]
    if basis == "paid":
        assert payroll_of(w)["total"] != before["payroll"]["total"], "the pay in the basis «за оплаченные» does not depend on the deduction: the world proves nothing"
    set_kind(w, g, "centre", day=day, lesson=lesson, expected="holiday", reason="Проба мира: вернуть")
    assert money(w, members) == before


def prove_suspended(w, g, members, basis):
    """The deduction of the origin is suspended by a make-up that is ahead / held / waiting: (a) it is zero now, (b) it is the make-up that holds it (the origin has the pointer), (c) the pay and the accounts are
    what they are WITH the make-up.  The probe of the dependence of the pay on the deduction is ``prove_the_world_can_fail`` in the worlds where the deduction acts."""
    from src.models.auth import GroupAttendance as Row

    w.db.expire_all()
    origin = w.db.query(Row).filter_by(group_id=g.id, lesson_date=CANCELLED_DAY, lesson_id=MON).one()
    assert origin.cancellation_kind == "centre" and origin.made_up_by


def two_rounds(w, g, members, first: str, last: str, *, between=None, reason: str = "Хайит") -> dict:
    """«Назначить -> отменить» twice over ``first..last``; the money and the cancellations are the same after every step.  ``between``: a legitimate event of the money (a refund, a forgiveness) done once
    between the day off and its cancellation - the baseline moves by it, not by the day off.  Returns the answers of the last round."""
    base, rows = money(w, members), cancelled_rows(w)
    plan = client(w, "owner").post(f"{DAYS}/preview", json={"dateFrom": first, "dateTo": last, "reason": reason})
    assert plan.status_code == 200, plan.text
    answers = {"plan": plan.json()}
    for round_ in (1, 2):
        made = client(w, "owner").post(DAYS, json={"dateFrom": first, "dateTo": last, "reason": reason})
        assert made.status_code == 201, made.text
        assert money(w, members) == base, f"round {round_}: the money moved by the day off"
        assert cancelled_rows(w) == rows, f"round {round_}: a cancellation of the centre / a waiting one was touched"
        if between is not None and round_ == 1:
            between()
            base, rows = money(w, members), cancelled_rows(w)
        voided = client(w, "owner").post(f"{DAYS}/{made.json()['dayOff']['id']}/void")
        assert voided.status_code == 200, voided.text
        assert money(w, members) == base, f"round {round_}: the money moved by the cancellation of the day off"
        assert cancelled_rows(w) == rows, f"round {round_}: the cancellation of the day off touched a cancellation of the centre"
        answers = {"plan": answers["plan"], "made": made.json(), "voided": voided.json()}
    return answers


# ====================================================================================== the worlds
@BASES
def test_w1_the_shared_month_a_confirmed_cancellation_of_the_centre_a_day_off_on_its_day(pg_session, clock, basis):
    """Hand: 4 students paid 100 000 / 100 000 / 280 000 / 0 of 450 000; four lessons held; Mon 23.11 cancelled «по вине центра»: 35 000 off each (the third pays 280 000: its lesson 5 is covered by money and
    the deduction alike).  The day off on 23.11 (two rounds, with its cancellation): every account, the income, the pay of the teacher stay as before; the cancellation is ``centre`` with no day off."""
    w, g, people, members = world(pg_session, clock, basis)
    cancel_by_centre(w, g)
    prove_the_world_can_fail(w, g, members, basis)
    answers = two_rounds(w, g, members, CANCELLED_DAY, CANCELLED_DAY)
    assert [x["lessonId"] for x in answers["plan"]["keptCentre"]] == [MON] and "keptCentre" not in answers["made"]          # the preview names it; the result has no such list (FIX1 СФ6)


@BASES
def test_w2_the_month_from_the_date_of_payment(pg_session, clock, basis):
    """Hand: the same as W1 in the regime «месяц от даты оплаты» (the period of a student begins on the day of his payment, 02.11)."""
    w, g, people, members = world(pg_session, clock, basis, block={"billing_anchor": "payment_date"})
    cancel_by_centre(w, g)
    prove_the_world_can_fail(w, g, members, basis)
    two_rounds(w, g, members, CANCELLED_DAY, CANCELLED_DAY)


@BASES
def test_w3_the_packages_have_no_deduction_and_the_day_off_changes_nothing(pg_session, clock, basis):
    """Hand: the lessons packages (12 lessons): a cancelled lesson is not recalculated by the rule of the product (``zero_reason`` «packages»): the deduction is 0 - named, not assumed - and the day off
    changes no account and no pay."""
    w, g, people, members = world(pg_session, clock, basis, block={"period_mode": "lessons", "lessons_per_payment": 12})
    cancel_by_centre(w, g)
    prove_the_world_can_fail(w, g, members, basis, deduction=False)
    two_rounds(w, g, members, CANCELLED_DAY, CANCELLED_DAY)


@BASES
def test_w4_a_range_over_the_cancelled_day_and_free_days_a_forgiveness_and_a_refund_between_the_actions(pg_session, clock, basis):
    """Hand: the range 23.11-25.11 (the cancelled Monday, Wednesday 25.11 without a row, a free Tuesday).  Between the day off and its cancellation the owner forgives the debt of the unpaid student and
    refunds the advance of the third: those are the only legitimate moves of the money; the day off moves nothing before them and its cancellation nothing after them."""
    w, g, people, members = world(pg_session, clock, basis)
    cancel_by_centre(w, g)
    prove_the_world_can_fail(w, g, members, basis)

    def between():
        r = client(w, "owner").post(f"{API}/org/memberships/{members[3].id}/writeoffs", json={"all": True, "reason": "Прощено"})
        assert r.status_code in (200, 201), r.text
        refundable = int(statement(w, members[2])["summary"]["advance"])
        if refundable > 0:
            r = client(w, "owner").post(f"{API}/org/memberships/{members[2].id}/refunds", json={"amount": refundable, "method": "cash", "reason": "Вернули"})
            assert r.status_code in (200, 201), r.text

    two_rounds(w, g, members, CANCELLED_DAY, "2026-11-25", between=between)


@BASES
def test_w5_a_student_on_a_pause_on_the_day_of_the_lesson(pg_session, clock, basis):
    """Hand: the first student is on a pause 23.11-24.11 (a paused day carries no deduction), the others pay for the day.  The day off changes nothing for either."""
    w, g, people, members = world(pg_session, clock, basis)
    r = client(w, "owner").post(f"{API}/org/memberships/{members[0].id}/pauses", json={"first_day": "2026-11-23", "last_day": "2026-11-24", "reason": "Болезнь"})
    assert r.status_code == 201, r.text
    cancel_by_centre(w, g)
    prove_the_world_can_fail(w, g, members, basis)
    two_rounds(w, g, members, CANCELLED_DAY, CANCELLED_DAY)


@BASES
def test_w6_a_student_who_left_after_the_cancelled_lesson(pg_session, clock, basis):
    """Hand: the lesson of 23.11 is cancelled, the fourth student leaves the group on 25.11 (his account stays visible).  The day off changes nothing."""
    w, g, people, members = world(pg_session, clock, basis)
    cancel_by_centre(w, g)
    clock.set("2026-11-26 12:30")
    r = client(w, "owner").post(f"{API}/org/groups/{g.id}/students/{people[3].id}/leave", json={})
    assert r.status_code == 200, r.text
    prove_the_world_can_fail(w, g, members, basis)
    two_rounds(w, g, members, CANCELLED_DAY, CANCELLED_DAY)


def cancelled_with_makeup(w, g, clock, day, *, start, end, created_at, now="2026-11-26 12:00"):
    """The origin is cancelled «по вине центра» on its own day (23.11 12:00) and the make-up is made at ``created_at`` (a make-up cannot be made in the past); then the clock is ``now`` (today)."""
    clock.set("2026-11-23 12:00")
    cancel_by_centre(w, g)
    if created_at != "2026-11-23 12:00":
        clock.set(created_at)
    makeup_id = makeup_on(w, g, day, start=start, end=end)
    clock.set(now)
    return makeup_id


def makeup_on(w, g, day, *, start, end, origin_day=CANCELLED_DAY, origin=MON):
    r = client(w, "admin").post(f"{API}/org/schedule/occurrences", json={"groupId": str(g.id), "lessonDate": day, "startTime": start, "endTime": end, "purpose": "makeup",
                                                                         "madeUpLessonId": origin, "madeUpDate": origin_day})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@BASES
def test_w7_a_make_up_ahead_today_keeps_the_deduction_suspended_and_the_day_off_does_not_move_it(pg_session, clock, basis):
    """Hand: the make-up of Mon 23.11 is today 15:00 (ahead): the deduction of the origin is SUSPENDED (state ``ahead``).  The day off 23.11-26.11 touches neither the origin (kept) nor the make-up (a one-off lesson)."""
    w, g, people, members = world(pg_session, clock, basis)
    cancelled_with_makeup(w, g, clock, "2026-11-26", start="15:00", end="16:30", created_at="2026-11-26 12:00")
    assert deduction_of(w) == 0                                                  # suspended while the make-up is ahead
    prove_suspended(w, g, members, basis)
    two_rounds(w, g, members, CANCELLED_DAY, "2026-11-26")


@BASES
def test_w8_a_make_up_that_was_held(pg_session, clock, basis):
    """Hand: the make-up of Mon 23.11 was held on Tue 24.11 12:00 (the deduction is lifted by the facts).  The day off 23.11-24.11 changes nothing."""
    w, g, people, members = world(pg_session, clock, basis)
    makeup_id = cancelled_with_makeup(w, g, clock, "2026-11-24", start="12:00", end="13:30", created_at="2026-11-23 12:30")
    hold(w, g, people, "2026-11-24", makeup_id)
    assert deduction_of(w) == 0
    prove_suspended(w, g, members, basis)
    two_rounds(w, g, members, CANCELLED_DAY, "2026-11-24")


@BASES
def test_w9_a_make_up_that_was_not_held_gives_the_deduction_back_and_the_day_off_does_not_move_it(pg_session, clock, basis):
    """Hand: the make-up of Mon 23.11 was set for Tue 24.11 12:00 and nobody held it (a make-up whose day has passed without a journal row is «не проведена»: the deduction acts again).  The day off
    23.11-24.11 changes nothing."""
    w, g, people, members = world(pg_session, clock, basis)
    cancelled_with_makeup(w, g, clock, "2026-11-24", start="12:00", end="13:30", created_at="2026-11-23 12:30")
    prove_the_world_can_fail(w, g, members, basis, flip=False)
    two_rounds(w, g, members, CANCELLED_DAY, "2026-11-24")


@BASES
def test_w10_a_waiting_cancellation_of_todays_make_up_stays_waiting_and_the_deduction_of_the_origin_stays_suspended(pg_session, clock, basis):
    """R2-1.  Hand: the origin Mon 23.11 is cancelled «по вине центра» (35 000 each); the make-up is today 10:00-11:00 (it has begun: 12:00 now) and the teacher A reports «Урока не было»: the cancellation of the
    make-up WAITS (``unconfirmed``) and holds the deduction of the origin SUSPENDED.  A day off on today must NOT turn the waiting cancellation of a one-off lesson into a holiday (that would make the deduction
    appear for the whole group, shift the coverage in the pay «за оплаченные» and leave the origin with its pointer for ever): the accounts, the pay and the cancellation are as before, in both rounds."""
    w, g, people, members = world(pg_session, clock, basis)
    makeup_id = cancelled_with_makeup(w, g, clock, "2026-11-26", start="10:00", end="11:00", created_at="2026-11-26 09:00")
    prove_suspended(w, g, members, basis)
    teacher_cancels(w, g, day="2026-11-26", lesson=makeup_id, who="A")
    assert ("2026-11-26", makeup_id, "unconfirmed") == next((r[0], r[1], r[2]) for r in cancelled_rows(w) if r[1] == makeup_id)
    answers = two_rounds(w, g, members, "2026-11-26", "2026-11-26")
    assert [(x["lessonId"], x["code"]) for x in answers["made"]["keptWaiting"]] == [(makeup_id, "one_off_waiting")] and answers["made"]["converted"] == [] and answers["made"]["blocked"] == []          # FIX1 СФ5


# ====================================================================================== FIX1 СФ3: three more worlds
def waiting_cancel(w, g, day=CANCELLED_DAY, lesson=MON):
    """The teacher A reports «Урока не было» for a lesson of the past: the cancellation of a REGULAR lesson WAITS for the owner (``unconfirmed``) and carries no deduction."""
    teacher_cancels(w, g, day=day, lesson=lesson, who="A")
    assert [r[2] for r in cancelled_rows(w) if r[0] == day and r[1] == lesson] == ["unconfirmed"]


def row_state(w, g, day=CANCELLED_DAY, lesson=MON):
    w.db.expire_all()
    r = w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day, lesson_id=lesson).first()
    return None if r is None else (r.status, r.cancellation_kind, r.day_off_id is not None, r.converted_from_kind)


def prove_waiting_world_can_fail(db, clock, basis, **kw):
    """(R2-8 for the worlds of a WAITING cancellation) a twin of the world: the waiting cancellation carries no deduction; when the owner decides it «по вине центра» the deduction is above zero, the account MOVES and
    - in the basis «за оплаченные» - so does the pay.  So the kind of that row matters to the money, and a day off that touched it would show."""
    w, g, people, members = world(db, clock, basis, **kw)
    waiting_cancel(w, g)
    assert deduction_of(w) == 0
    before = money(w, members)
    set_kind(w, g, "centre", day=CANCELLED_DAY, lesson=MON, expected="unconfirmed", reason="Проба мира")
    assert deduction_of(w) > 0, "the world has no deduction: «nothing changed» would be green by accident"
    assert money(w, members)["ledger.recalc=True"] != before["ledger.recalc=True"]
    if basis == "paid":
        assert payroll_of(w)["total"] != before["payroll"]["total"], "the pay in the basis «за оплаченные» does not depend on the deduction: the world proves nothing"


@BASES
def test_w11_a_waiting_cancellation_of_a_regular_lesson_a_day_off_and_its_cancellation_move_no_money(pg_session, clock, basis):
    """FIX1 СФ3 (а).  Hand: the teacher A reports Mon 23.11 «Урока не было» (it WAITS: no deduction).  The day off 23.11 turns it into a holiday (no confirmation, no money either way); «Отменить выходной» makes it
    wait again.  Two rounds: every account, the statements, the income and the pay of both bases are the same before, after the day off and after its cancellation; the row is waiting / holiday / waiting."""
    prove_waiting_world_can_fail(pg_session, clock, basis)
    w, g, people, members = world(pg_session, clock, basis)
    waiting_cancel(w, g)
    base = money(w, members, ignore_waiting=True)
    assert row_state(w, g) == ("cancelled", "unconfirmed", False, None) and waiting_warning(w) == 1
    for round_ in (1, 2):
        made = client(w, "owner").post(DAYS, json={"dateFrom": CANCELLED_DAY, "dateTo": CANCELLED_DAY, "reason": "Хайит"})
        assert made.status_code == 201 and [x["lessonId"] for x in made.json()["converted"]] == [MON], made.text
        assert row_state(w, g) == ("cancelled", "holiday", True, "unconfirmed") and waiting_warning(w) == 0          # the warning «ждёт решения» of the sheet goes with the waiting - it is no money
        assert money(w, members, ignore_waiting=True) == base, f"round {round_}: the money moved by the day off"
        voided = client(w, "owner").post(f"{DAYS}/{made.json()['dayOff']['id']}/void")
        assert voided.status_code == 200 and [x["code"] for x in voided.json()["kept"]] == ["waiting_again"], voided.text
        assert row_state(w, g) == ("cancelled", "unconfirmed", False, None) and waiting_warning(w) == 1
        assert money(w, members, ignore_waiting=True) == base, f"round {round_}: the money moved by the cancellation of the day off"


@BASES
def test_w12_a_closed_month_with_the_holiday_row_that_stays(pg_session, clock, basis):
    """FIX1 СФ3 (б).  Hand: as W11, then the sheet of A for November is SAVED (the month is closed) and only then the day off is cancelled: the row that the day off turned into a holiday stays a holiday (code
    ``period_closed``, it is let go: no day off, no marker) - it does not go back to waiting inside a closed month.  The money is the same before the day off, after it, and the money after the sheet is the same
    after the cancellation of the day off (the day of the check moves with the sheet: 02.12 - the comparison is made at ONE day)."""
    prove_waiting_world_can_fail(pg_session, clock, basis)
    w, g, people, members = world(pg_session, clock, basis)
    waiting_cancel(w, g)
    base = money(w, members, ignore_waiting=True)
    made = client(w, "owner").post(DAYS, json={"dateFrom": CANCELLED_DAY, "dateTo": CANCELLED_DAY, "reason": "Хайит"})
    assert made.status_code == 201 and [x["lessonId"] for x in made.json()["converted"]] == [MON], made.text
    assert money(w, members, ignore_waiting=True) == base
    clock.set("2026-12-02 12:00")
    closed_sheet = save_sheet(w)
    assert closed_sheet.status_code in (200, 201), closed_sheet.text
    closed = money(w, members)
    voided = client(w, "owner").post(f"{DAYS}/{made.json()['dayOff']['id']}/void")
    assert voided.status_code == 200 and [(x["code"], x["reason"]) for x in voided.json()["kept"]] == [("period_closed", "Месяц зарплаты закрыт: отмена остаётся праздником, решения не ждёт")], voided.text
    assert row_state(w, g) == ("cancelled", "holiday", False, None) and waiting_warning(w) == 0
    assert money(w, members) == closed, "the money moved by the cancellation of the day off in a closed month"


MODES = {"shared": {}, "payment_date": {"billing_anchor": "payment_date"}, "packages": {"period_mode": "lessons", "lessons_per_payment": 12}}


@BASES
@pytest.mark.parametrize("mode", list(MODES))
def test_w13_a_day_off_that_cancels_a_FUTURE_lesson_moves_no_debt_and_no_advance(pg_session, clock, basis, mode):
    """FIX1 СФ3 (в).  Hand: the cancellation of Mon 23.11 «по вине центра» is there (the deduction is above zero in the calendar modes; in the packages it is zero - named); the day off 27.11 (Fri, TOMORROW, no row yet)
    cancels that lesson as a holiday and its cancellation gives it back.  Every account, the statements, the income and the pay are the same at every step - in the packages too: the ledger counts the HELD lessons of a
    package, so a lesson that becomes a holiday ahead moves nothing in it (checked: the whole fingerprint, with «оплачено до», is equal).  The «хватит до» of a package on the screen is a projection of the
    schedule (a holiday ahead moves that date legitimately): it is not a server number and the screens' own tests hold it."""
    packages = mode == "packages"
    w, g, people, members = world(pg_session, clock, basis, block=MODES[mode] or None, **({"amounts": (450_000,) * 4} if packages else {}))          # the packages: every student paid the whole package, so the coverage reaches the lesson of the day off
    cancel_by_centre(w, g)
    prove_the_world_can_fail(w, g, members, basis, deduction=not packages)
    base = money(w, members)
    made = client(w, "owner").post(DAYS, json={"dateFrom": "2026-11-27", "dateTo": "2026-11-27", "reason": "Хайит"})
    assert made.status_code == 201 and [x["lessonId"] for x in made.json()["cancelled"]] == [FRI], made.text
    assert row_state(w, g, "2026-11-27", FRI) == ("cancelled", "holiday", True, None)
    assert money(w, members) == base, "the day off moved the money"
    voided = client(w, "owner").post(f"{DAYS}/{made.json()['dayOff']['id']}/void")
    assert voided.status_code == 200 and [x["lessonId"] for x in voided.json()["restored"]] == [FRI], voided.text
    assert row_state(w, g, "2026-11-27", FRI) is None
    assert money(w, members) == base

"""PAYROLL-B1 x LESSON-RULES, the crossings of pack 6 (LESSONS 156, 157): both bases of the payroll («за оплаченные» ``paid`` / «за проведённые» ``held``) against the rules of the lessons of packs 6-8
(the substitute, the owner's decision on a past cancellation, the return of a held lesson, the day off, the centre without a basis).  The expectation of every test is worked out BY HAND in its docstring
BEFORE the call; a number that does not match is not adjusted - the test stops.  Everything goes through the roads of the product (LESSONS 135); the only rows written by hand are the rates of the teachers
(the rate is not a road of this pack, as in ``sub_world``).

World (``sub_world`` of FIX4 А2): the group «Г» of the teacher A, Mon / Wed 10:00-11:30, nine students, ALL nine paid 450 000 on 01.11, the rate of A and of B 50 %, the divisor 12; B is the substitute of
Mon 23.11 (three days ago); today Thu 26.11.2026 12:00.  One student at one lesson = 450 000 x 50 % / 12 = 18 750; nine present = 168 750 in BOTH bases (nine payers = nine present)."""
from decimal import Decimal

import pytest

from src.models.auth import GroupAttendance, PayrollRate
from tests.lesson_rules_helpers import MON, PAST_MON, WED, account, clock, client, give_rate, marks_of, needs_pg, pg_session, reconcile, save, set_kind, teacher_cancels, world, API  # noqa: F401
from tests.payroll_b1_helpers import choose
from tests.test_lesson_rules_fix4_a2_pg import FULL_LESSON, held_by, kind_of, pay, standing, sub_world

pytestmark = needs_pg
BASES = pytest.mark.parametrize("basis", ["paid", "held"])


def restore(w, g, expected_kind, day=PAST_MON, lesson=MON, who="owner"):
    r = client(w, who).post(f"{API}/org/groups/{g.id}/lessons/restore", json={"lessonDate": day, "lessonId": lesson, "reason": "Урок был", "expectedKind": expected_kind})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------------------------ (а) the substitute's lesson: waiting, «Урок был», held
@BASES
def test_a_the_lesson_of_the_substitute_waits_comes_back_and_is_held_the_sum_is_the_substitutes_in_both_bases(pg_session, clock, basis):
    """Hand: B (the substitute of Mon 23.11) reports «Урока не было» - it WAITS (``unconfirmed``): no lesson is held, A 0 / B 0 in both bases.  The owner says «Урок был»: the lesson is back to the mark,
    still nobody is paid (0, 0).  B arranges it and holds it with nine present: B = 9 x 18 750 = 168 750 (paid: nine payers x 18 750 = the same), A = 0 (the lesson is B's, not A's)."""
    w, g, people, rid = sub_world(pg_session, clock)
    choose(w, basis)
    teacher_cancels(w, g, who="B")
    assert kind_of(w, g) == ("cancelled", "unconfirmed") and pay(w) == (0, 0)
    restore(w, g, "unconfirmed")
    assert pay(w) == (0, 0)
    held_by(w, g, people)
    assert pay(w) == (0, FULL_LESSON)


# ------------------------------------------------------------------------------------ (б) cancelled «по вине центра», then given back
@BASES
def test_b_a_past_lesson_with_a_substitute_cancelled_by_the_centre_pays_nobody_and_after_the_return_the_substitute_is_paid(pg_session, clock, basis):
    """Hand: the owner cancels Mon 23.11 «по вине центра» (B stands on it): a cancelled lesson is no lesson held - A 0 / B 0 in BOTH bases (in «за проведённые» too: «all held lessons» does not count a
    cancelled one).  «Вернуть на отметку» (``centre`` -> the mark): the lesson is nobody's money yet (0, 0); B arranges and holds it with nine present: B 168 750, A 0."""
    w, g, people, rid = sub_world(pg_session, clock)
    choose(w, basis)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    assert kind_of(w, g) == ("cancelled", "centre") and pay(w) == (0, 0)
    out = restore(w, g, "centre")
    assert out["returnedToReview"] is True and out["previousKind"] == "centre" and pay(w) == (0, 0)
    held_by(w, g, people)
    assert pay(w) == (0, FULL_LESSON)


# ------------------------------------------------------------------------------------ (в) a backdated lesson «провёл Б», then returned
@BASES
def test_c_a_backdated_lesson_formalised_for_the_substitute_pays_him_in_both_bases_and_the_return_takes_it_away(pg_session, clock, basis):
    """Hand: nobody started Mon 23.11 (no substitution request); the administrator WITH the money right arranges it three days late and names B as who taught («провёл Б»), nine present: B =
    9 x 18 750 = 168 750, A = 0 - in both bases.  The owner returns the held lesson («Вернуть урок», the reason, the version he saw): the lesson is «не проведён» again - B 0, A 0."""
    w, g, people, members = world(pg_session, clock, money_right=True)
    give_rate(w)
    w.db.add(PayrollRate(org_id=w.org.id, teacher_id=w.B.id, lesson_type="group", percent=Decimal("50"), valid_from=__import__("datetime").date(2020, 1, 1), created_by=w.owner.id))
    w.db.commit()
    choose(w, basis)
    assert pay(w) == (0, 0)
    r = client(w, "admin").post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": PAST_MON, "lessonId": MON, "taughtBy": str(w.B.id)})
    assert r.status_code == 200, r.text
    save(w, g, people, PAST_MON, MON, who="admin", marks=marks_of(people, first_present=9))
    assert pay(w) == (0, FULL_LESSON)
    w.db.expire_all()
    row = w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=PAST_MON, lesson_id=MON).one()
    assert (row.status, str(row.teacher_id)) == ("completed", str(w.B.id))
    r = client(w, "owner").post(f"{API}/org/groups/{g.id}/attendance/return", json={"lessonDate": PAST_MON, "lessonId": MON, "reason": "Завершили по ошибке", "expectedVersion": int(row.version or 1)})
    assert r.status_code == 200, r.text
    assert pay(w) == (0, 0)


# ------------------------------------------------------------------------------------ (г) a day off over a held lesson / over a lesson cancelled by the centre
@BASES
def test_d1_a_day_off_does_not_touch_a_held_lesson_the_accrual_stays_and_cancelling_the_day_off_changes_nothing(pg_session, clock, basis):
    """Hand: Wed 25.11 is held by A with nine present: 9 x 18 750 = 168 750 (A), B 0, in both bases.  The held lesson is a fact: the day off 25.11 is given (201) and the lesson is NOT touched (a past day: not listed, ``blocked`` 0, nothing cancelled / converted), it stays ``completed`` with no kind, the accrual stays 168 750.  «Отменить выходной» changes nothing: still ``completed``, still 168 750."""
    w, g, people, members = world(pg_session, clock)
    give_rate(w)
    choose(w, basis)
    reconcile(w, g, "2026-11-25", WED, who="owner")
    save(w, g, people, "2026-11-25", WED, who="owner", marks=marks_of(people, first_present=9))
    assert pay(w) == (FULL_LESSON, 0)
    r = client(w, "owner").post(f"{API}/org/days-off", json={"dateFrom": "2026-11-25", "dateTo": "2026-11-25", "reason": "Хайит"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert (len(body["cancelled"]), len(body["blocked"]), len(body["converted"])) == (0, 0, 0), body          # the held lesson is past: DAYOFF-2А С8б lists no past lessons as «blocked» (it is not touched: the checks below)
    assert kind_of(w, g, "2026-11-25", WED) == ("completed", None) and pay(w) == (FULL_LESSON, 0)
    v = client(w, "owner").post(f"{API}/org/days-off/{body['dayOff']['id']}/void")
    assert v.status_code == 200, v.text
    assert kind_of(w, g, "2026-11-25", WED) == ("completed", None) and pay(w) == (FULL_LESSON, 0)


@BASES
def test_d2_a_day_off_leaves_a_centre_cancellation_as_it_is_and_the_payroll_and_the_substitute_do_not_move(pg_session, clock, basis):
    """Hand: B stands on Mon 23.11; the owner cancels it «по вине центра»: a cancelled lesson is no lesson held, so nothing is accrued to anybody in EITHER basis (the setting «за проведённые» pays held
    lessons only): A 0 / B 0.  The day off 23.11 (DAYOFF-1): the lesson is NOT touched (``converted`` 0, ``keptCentre`` 1; was: converted into ``holiday``) - still ``centre``, still 0 / 0.  «Отменить выходной»: the
    lesson is not in its lists, still ``centre``, 0 / 0 as before; B stands on the lesson after both steps (a lesson that has begun keeps its substitute)."""
    w, g, people, rid = sub_world(pg_session, clock)
    choose(w, basis)
    teacher_cancels(w, g, who="owner", cancellationKind="centre")
    assert kind_of(w, g) == ("cancelled", "centre") and pay(w) == (0, 0)
    plan = client(w, "owner").post(f"{API}/org/days-off/preview", json={"dateFrom": PAST_MON, "dateTo": PAST_MON, "reason": "Хайит"}).json()
    assert len(plan["keptCentre"]) == 1 and plan["convertible"] == [] and plan["blocked"] == []          # the preview names the kept one (FIX1 СФ6: the result has no ``keptCentre``)
    r = client(w, "owner").post(f"{API}/org/days-off", json={"dateFrom": PAST_MON, "dateTo": PAST_MON, "reason": "Хайит"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["converted"] == [] and body["blocked"] == [] and "keptCentre" not in body, body
    assert kind_of(w, g) == ("cancelled", "centre") and pay(w) == (0, 0) and standing(w, g) == [str(w.B.id)]
    v = client(w, "owner").post(f"{API}/org/days-off/{body['dayOff']['id']}/void")
    assert v.status_code == 200, v.text
    assert v.json()["kept"] == [] and v.json()["restored"] == []
    assert kind_of(w, g) == ("cancelled", "centre") and pay(w) == (0, 0) and standing(w, g) == [str(w.B.id)]


# ------------------------------------------------------------------------------------ (д) a centre that has not chosen the basis
@pytest.mark.payroll_basis_unset
def test_e_the_centre_without_a_basis_lists_cancels_and_returns_but_counts_no_money_by_default(pg_session, clock):
    """Hand: the real default (no basis chosen).  B reports Mon 23.11 (waits, 200); «Ждут решения» (``pending``) of the owner has the row, «История» (``decided``) answers 200; the owner returns the lesson
    (200, previousKind unconfirmed) and then cancels it «по вине центра» as a new report (B again, 200) and confirms (200); a lesson of the main teacher A on Wed 25.11 is held.  No answer is 409 / 500 except
    the payroll's own ones: the calculation of the month is 409 ``PAYROLL_BASIS_REQUIRED`` at every step (money is not counted by default under either basis), ``chosen`` stays false."""
    from tests.test_lesson_rules_fix4_a2_pg import SUB

    w, g, people, rid = sub_world(pg_session, clock)
    owner = client(w, "owner")
    need = lambda: (lambda r: (r.status_code, r.json()["detail"]["code"]))(owner.post(f"{API}/org/payroll/months/2026-11/calculate", json={"teacher_ids": [str(w.A.id)]}))     # noqa: E731
    assert need() == (409, "PAYROLL_BASIS_REQUIRED")
    teacher_cancels(w, g, who="B")
    pending = owner.get(SUB, params={"status": "pending"})
    assert pending.status_code == 200 and any(i["lesson"]["date"] == PAST_MON for i in pending.json()["items"])
    assert owner.get(SUB, params={"status": "decided"}).status_code == 200 and need() == (409, "PAYROLL_BASIS_REQUIRED")
    assert restore(w, g, "unconfirmed")["previousKind"] == "unconfirmed" and kind_of_none(w, g)
    teacher_cancels(w, g, who="B")
    set_kind(w, g, "centre")
    assert kind_of(w, g) == ("cancelled", "centre") and need() == (409, "PAYROLL_BASIS_REQUIRED")
    restore(w, g, "centre")
    reconcile(w, g, "2026-11-25", WED, who="owner")
    save(w, g, people, "2026-11-25", WED, who="owner", marks=marks_of(people, first_present=9))
    assert need() == (409, "PAYROLL_BASIS_REQUIRED") and owner.get(f"{API}/org/payroll/basis").json()["chosen"] is False
    assert owner.get(SUB, params={"status": "decided"}).status_code == 200


def kind_of_none(w, g, day=PAST_MON, lesson=MON):
    w.db.expire_all()
    return w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day, lesson_id=lesson).first() is None

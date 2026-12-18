"""MONEY-ISSUED Д-Р (ALGO-88): «Расписание не меняет начатый период» - the routes of the product (PostgreSQL); the expectation is counted by hand from the calendar (LESSONS 137, 144).

World: «Общий месяц» from the 1st, 800 000, Mon + Wed 10:00, November 2026: Mon 2 9 16 23 30, Wed 4 11 18 25 = 9 lessons.  A student who enters Thu 12.11 has Mon 16 23 30 + Wed 18 25 = 5 of 9 = 444 444 -> 444 000.
Р1: the lessons of a started period are the lessons of the schedule AS IT WAS WRITTEN when the period was agreed (the journal of the schedule); the day of a weekday changed later moves neither the number
of the lessons nor the sum; only a stop of a weekly lesson takes lessons away; a participation closed inside the period takes the smaller of the real and the agreed lessons.
Р2: a weekly lesson cannot be taken off a date that the centre cancelled with a deduction inside a started (or paused-held) period."""
from datetime import date, timedelta

import pytest

from src.auth import billing_ledger as bl
from src.auth import ledger_service as ls
from src.auth.service import AuthService
from tests.money1b_helpers import account, add, clock_at, fresh_student
from tests.pg_world import make_client, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, needs_pg, pay, put_pause, refund  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_algo72_b3_pause_refund_chain_pg import code
from tests.test_algo72_b6_issued_rule_pg import centre_recalc
from tests.test_pay2_api_pg import API, fixed_today, membership, owner, settings_block  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
D = date


def snap(w, m, day):
    """The numbers of one participation on ``day`` by the REAL loader: charged / debt / advance, the deduction, the excess of the judge of the refunds."""
    w.db.expire_all()
    loader = ls.LedgerLoader(w.db, str(w.org.id), day)
    loader.load_facts([m.id])
    inp = loader.build_input(m.id)
    led = bl.run_ledger(inp)
    return {"charged": led.charged, "debt": led.debt, "advance": led.advance, "recalc": led.recalculated, "over": sum(x.over for x in bl.outflows_over_limit(inp))}


def period(w, m, day, start):
    """``(amount, lessons of the student, lessons of the period)`` of the period that begins on ``start``."""
    (seg,) = [s for s in account(w, m.id, day).segments if s.kind == "period" and s.period_start == start]
    return seg.amount, seg.lessons_in_part, seg.lessons_in_period


def revise(w, slot, dow, day, *, who="teacher", g=None, extra=None):
    client = make_client(w, user={"teacher": w.teacher, "admin": w.admin, "owner": w.owner}[who])
    return client.put(f"{API}/org/schedule/lessons/{slot}/recurrence", json={"effectiveFrom": day, "dayOfWeek": dow, "reason": "Перенос дня", **({"groupId": str(g.id)} if g else {}), **(extra or {})})


def stop(w, slot, day, g, *, who="teacher"):
    client = make_client(w, user={"teacher": w.teacher, "admin": w.admin, "owner": w.owner}[who])
    return client.post(f"{API}/org/schedule/lessons/{slot}/recurrence/end", json={"effectiveFrom": day, "reason": "Курс закончен", "groupId": str(g.id)})


def refunded_student(w, ft):
    """Alia enters 12.11, pays 444 000 + 800 000 on 12.11, 13.11 the refund 800 000 (legal: 1 244 000 - 444 000); 14.11 is today (the pause-free world of M4)."""
    g = centre(w, ft)
    s = enrol(w, ft, g)
    m = membership(w, s, g)
    pay(w, m, 444_000, D(2026, 11, 12))
    pay(w, m, 800_000, D(2026, 11, 12))
    ft(D(2026, 11, 13))
    refund(w, m, 800_000, expected=800_000, expect=201)
    ft(D(2026, 11, 14))
    return g, s, m


# -------------------------------------------------------------------------------------------------------------- Р1: the day of a weekday does not move a started period
EDITS = {
    "wed_to_fri_26": [("wed", 5, "2026-11-26")],
    "mon_to_tue_25": [("mon", 2, "2026-11-25")],           # Mon 30.11 leaves for Tue 01.12: a lesson goes out of the month
    "wed_fri_and_back_same_date": [("wed", 5, "2026-11-26"), ("wed", 3, "2026-11-26")],
    "wed_fri_and_back_later": [("wed", 5, "2026-11-26"), ("wed", 3, "2026-12-02")],
}


@pytest.mark.parametrize("refunded", [True, False])
@pytest.mark.parametrize("edit", list(EDITS))
def test_dr_1_a_started_period_of_a_student_who_came_mid_month_is_444_before_and_after_a_change_of_the_day(world, fixed_today, edit, refunded):
    """444 000 -> 444 000 -> 444 000 (the theory: it was 533 000 for Wed -> Fri, 356 000 for Mon -> Tue); with the refund no debt and no excess of the judge appear; the same at 27.11 and 30.11."""
    if refunded:
        g, s, m = refunded_student(world, fixed_today)
    else:
        g = centre(world, fixed_today)
        s = enrol(world, fixed_today, g)
        m = membership(world, s, g)
        pay(world, m, 444_000, D(2026, 11, 12))
        fixed_today(D(2026, 11, 14))
    before = snap(world, m, D(2026, 11, 14))
    assert before["charged"] == 444_000
    for slot, dow, day in EDITS[edit]:
        assert revise(world, slot, dow, day).status_code == 200
    for on in (D(2026, 11, 14), D(2026, 11, 27), D(2026, 11, 30)):
        after = snap(world, m, on)
        assert (after["charged"], after["debt"] if refunded or on != D(2026, 11, 14) else 0, after["over"]) == (444_000, 0, 0), (edit, on, after)
    assert period(world, m, D(2026, 11, 30), D(2026, 11, 1)) == (444_000, 5, 9)


def test_dr_2_the_student_of_the_whole_month_keeps_800_000_after_a_change_of_the_day(world, fixed_today):
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g, name="Борис", day=D(2026, 11, 2))
    m = membership(world, s, g)
    pay(world, m, 800_000, D(2026, 11, 2))
    fixed_today(D(2026, 11, 14))
    for slot, dow, day in (("wed", 5, "2026-11-26"), ("mon", 2, "2026-11-25")):
        assert revise(world, slot, dow, day).status_code == 200
    assert snap(world, m, D(2026, 11, 30)) == {"charged": 800_000, "debt": 0, "advance": 0, "recalc": 0, "over": 0}


def test_dr_3_a_correction_of_the_same_date_after_the_agreement_changes_neither_the_lessons_nor_the_whole(world, fixed_today):
    """10.11 Mon -> Tue from 23.11 (Mon 2 9 16, Tue 24, Wed 4 11 18 25 = 8 lessons); 12.11 Alia comes: Mon 16 + Tue 24 + Wed 18 25 = 4 of 8 = 400 000.  20.11 the same date is written back to Monday (the row is rewritten
    in place: now Mon 16 23 30 + Wed 18 25 = 5 of 9 = 444 000, 44 000 from nowhere): 400 000 = 400 000, 4 of 8."""
    g = centre(world, fixed_today)
    fixed_today(D(2026, 11, 10))
    assert revise(world, "mon", 2, "2026-11-23").status_code == 200
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 400_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 14))
    assert period(world, m, D(2026, 11, 14), D(2026, 11, 1)) == (400_000, 4, 8)
    fixed_today(D(2026, 11, 20))
    assert revise(world, "mon", 1, "2026-11-23").status_code == 200
    assert period(world, m, D(2026, 11, 20), D(2026, 11, 1)) == (400_000, 4, 8)
    assert period(world, m, D(2026, 11, 30), D(2026, 11, 1)) == (400_000, 4, 8)


@pytest.mark.parametrize("day,lessons,charged", [("2026-11-25", 4, 356_000), ("2026-11-18", 3, 267_000)])
def test_dr_4_a_stop_of_a_weekly_lesson_takes_lessons_away_and_an_earlier_stop_takes_more(world, fixed_today, day, lessons, charged):
    """Alia (12.11): Mon 16 23 30 + Wed 18 25 = 5.  The Wednesday stops from 25.11: Wed 25 goes -> 4 of 9 = 355 556 -> 356 000; from 18.11: Wed 18 25 go -> 3 of 9 = 267 000.  The denominator stays 9."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 14))
    assert stop(world, "wed", day, g).status_code == 200
    assert period(world, m, D(2026, 11, 14), D(2026, 11, 1)) == (charged, lessons, 9)
    assert period(world, m, D(2026, 11, 30), D(2026, 11, 1)) == (charged, lessons, 9)


def test_dr_4b_an_earlier_stop_after_a_later_one_still_only_lowers(world, fixed_today):
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 14))
    assert stop(world, "wed", "2026-11-25", g).status_code == 200
    first = period(world, m, D(2026, 11, 14), D(2026, 11, 1))
    fixed_today(D(2026, 11, 15))
    assert stop(world, "wed", "2026-11-18", g).status_code == 200
    second = period(world, m, D(2026, 11, 15), D(2026, 11, 1))
    assert (first, second) == ((356_000, 4, 9), (267_000, 3, 9))


# -------------------------------------------------------------------------------------------------------------- Р1: a leaving inside the period and a leaving long after it
def _leave(w, g, s, m, day, ft, hhmm="12:30"):
    ft(day)
    with clock_at(hhmm):
        r = owner(w).post(f"{API}/org/groups/{g.id}/students/{s.id}/leave", json={"settle": [{"membership_id": str(m.id), "action": "keep"}]})
    assert r.status_code == 200, r.text


def _after_the_change(w, ft, leave_on, hhmm="12:30"):
    g = centre(w, ft)
    s = enrol(w, ft, g)
    m = membership(w, s, g)
    pay(w, m, 444_000, D(2026, 11, 12))
    ft(D(2026, 11, 14))
    assert revise(w, "mon", 2, "2026-11-25").status_code == 200          # Mon 30.11 -> Tue 01.12
    _leave(w, g, s, m, leave_on, ft, hhmm)
    return m


def test_dr_5_leaving_30_11_after_a_change_of_the_day_takes_the_lessons_he_had_4_of_9_356(world, fixed_today):
    """The leaving at 12:30 is INSIDE the period (the last day 30.11 is the last day of November; the Monday lesson of 10:00 had begun: the agreed lessons are 5): the smaller of the real (Mon 16 23, Wed 18 25 = 4) and the agreed (5) lessons: 4 of 9 = 355 556 -> 356 000."""
    m = _after_the_change(world, fixed_today, D(2026, 11, 30))
    assert period(world, m, D(2026, 11, 30), D(2026, 11, 1)) == (356_000, 4, 9)


def test_dr_6_leaving_15_03_does_not_move_november_444_the_coverage_and_the_paid_through_stay(world, fixed_today):
    """The leaving in March closes the participation long after November: November stays the agreed 5 of 9 = 444 000 (the sign is the last stay in the period, not the moment of the leaving)."""
    m = _after_the_change(world, fixed_today, D(2027, 3, 15))
    assert period(world, m, D(2027, 3, 15), D(2026, 11, 1)) == (444_000, 5, 9)


# -------------------------------------------------------------------------------------------------------------- Р1: the personal period agrees BEFORE the pause
def _personal_world(w, ft):
    g = centre(w, ft, personal=True)
    centre_recalc(w)
    s = enrol(w, ft, g)
    m = membership(w, s, g)
    pay(w, m, 800_000, D(2026, 11, 12))
    put_pause(w, m, "2026-11-12", "2026-11-20")
    return g, s, m


def test_dr_7_personal_period_with_a_pause_from_the_first_day_a_slot_written_in_the_pause_does_not_make_the_deduction_cheaper_100_not_67(world, fixed_today):
    """The period begins 21.11 after the pause 12-20.11: 21.11-20.12 = Mon 23 30 7 14 + Wed 25 2 9 16 = 8 lessons -> a lesson cancelled by the centre costs 800 000 / 8 = 100 000.  16.11 (in the pause) a Friday is
    written down from 17.11 (Fri 27 4 11 18 = four more: 12 lessons -> 66 667 -> 67 000 if the agreement were made on 21.11): the agreement is that of the FIRST day (12.11, before the pause): 100 000."""
    g, s, m = _personal_world(world, fixed_today)
    fixed_today(D(2026, 11, 16))
    r = make_client(world, user=world.teacher).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": 5, "startTime": "15:00", "endTime": "16:00", "validFrom": "2026-11-17", "format": "offline"})
    assert r.status_code == 201, r.text
    from tests.payf_helpers import cancel

    cancel(world, g, "mon", "2026-11-23", kind="centre")
    fixed_today(D(2026, 11, 22))          # the period began 21.11: the deduction is counted
    assert snap(world, m, D(2026, 11, 22))["recalc"] == 100_000


def test_dr_8_personal_period_with_a_pause_from_the_first_day_a_change_of_the_day_in_the_pause_leaves_the_deduction(world, fixed_today):
    g, s, m = _personal_world(world, fixed_today)
    fixed_today(D(2026, 11, 14))
    from tests.payf_helpers import cancel

    cancel(world, g, "mon", "2026-11-30", kind="centre")
    assert snap(world, m, D(2026, 11, 14))["recalc"] == 0          # the period is held by the pause: no deduction yet
    assert revise(world, "wed", 5, "2026-11-25").status_code == 200          # a Wednesday-lesson goes to Friday while the period is held by the pause
    fixed_today(D(2026, 11, 22))
    assert snap(world, m, D(2026, 11, 22))["recalc"] == 100_000


# -------------------------------------------------------------------------------------------------------------- Р1: «Новые уроки»
def test_dr_9_new_lessons_of_a_paid_series_stay_two_times_89_when_the_series_changes_its_day(world, fixed_today):
    """The student of the whole month (02.11).  16.11 a second Wednesday (15:00) is written down from 18.11 and the owner decides «платно»: Wed 18, 25 = 2 lessons x (800 000 / 9 = 88 889 -> 89 000) = 178 000.
    17.11 the teacher moves THE NEW series Wed -> Fri from 26.11 (Fri 27 appears): the lessons by the schedule of the decision are still two: 178 000 (not 267 000)."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g, name="Борис", day=D(2026, 11, 2))
    m = membership(world, s, g)
    pay(world, m, 800_000, D(2026, 11, 2))
    fixed_today(D(2026, 11, 16))
    r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(g.id), "dayOfWeek": 3, "startTime": "15:00", "endTime": "16:00", "validFrom": "2026-11-18", "format": "offline", "studentsDecision": "paid"})
    assert r.status_code == 201, r.text
    new_id = r.json()["id"]

    def pieces(day):
        return [(x.amount, [f"{d.day}.{d.month}" for d in x.days]) for x in account(world, m.id, day).segments if x.kind == "series"]

    assert pieces(D(2026, 11, 17)) == [(178_000, ["18.11", "25.11"])]
    fixed_today(D(2026, 11, 17))
    assert revise(world, new_id, 5, "2026-11-26", who="owner", g=g).status_code == 200
    assert pieces(D(2026, 11, 30)) == [(178_000, ["18.11", "25.11"])]


# -------------------------------------------------------------------------------------------------------------- Р1: the units (the dates, the number and what the money covers are ONE set)
def _nov(w, m, day):
    (seg,) = [x for x in account(w, m.id, day).segments if x.kind == "period" and x.period_start == D(2026, 11, 1)]
    return seg


def test_dr_18_the_dates_the_number_and_the_units_of_a_started_period_are_one_set_after_a_change_of_the_day(world, fixed_today):
    """Alia (12.11): the agreed lessons Mon 16 23 30, Wed 18 25.  Wed -> Fri from 26.11 adds the real Friday 27: the units are the five agreed dates, ``len(units) == lessons_in_part == 5``, the dates of the share are the same."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 14))
    assert revise(world, "wed", 5, "2026-11-26").status_code == 200
    seg = _nov(world, m, D(2026, 11, 30))
    want = (D(2026, 11, 16), D(2026, 11, 18), D(2026, 11, 23), D(2026, 11, 25), D(2026, 11, 30))
    assert (seg.units, tuple(seg.lesson_dates or ()), seg.lessons_in_part, len(seg.units)) == (want, want, 5, 5)


@pytest.mark.parametrize("paid,expect", [(356_000, (True, True, False, False)), (444_000, (True, True, True, True))])
def test_dr_19_the_money_of_the_teacher_the_lessons_27_and_30_11_are_covered_by_their_place_among_the_agreed_dates(world, fixed_today, paid, expect):
    """The teacher is paid by the lessons the family has paid (``Ledger.lesson_paid``).  Alia pays 4 of the 5 agreed lessons (356 000 covers four units of 88 800) or all 5 (444 000); Wed -> Fri from 26.11.  The real lessons
    Fri 27.11 and Mon 30.11 both stand after the four agreed dates Mon 16, Wed 18, Mon 23, Wed 25: their place is the fifth: unpaid at 4 of 5, paid at 5 of 5 (the lesson of 25.11 is paid in both)."""
    g = centre(world, fixed_today)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, paid, D(2026, 11, 12))
    fixed_today(D(2026, 11, 14))
    assert revise(world, "wed", 5, "2026-11-26").status_code == 200
    led = account(world, m.id, D(2026, 11, 30))
    assert (led.lesson_paid(D(2026, 11, 18)), led.lesson_paid(D(2026, 11, 25)), led.lesson_paid(D(2026, 11, 27)), led.lesson_paid(D(2026, 11, 30))) == expect


def test_dr_20_the_archive_of_the_group_is_taken_off_the_agreed_lessons_7_of_9_622(world, fixed_today):
    """The group is archived 03.11 and restored 10.11 (Wed 4 and Mon 9 fall into the archive: 7 lessons are given: Mon 2 16 23 30, Wed 11 18 25).  Alia is written down 20.11 with «Оплата с 02.11»: 7 of 9 = 622 222 -> 622 000, the
    same as the real lessons (the agreed lessons do not count the lessons of the archive either)."""
    g = centre(world, fixed_today)
    fixed_today(D(2026, 11, 3))
    admin = make_client(world, user=world.admin)
    assert admin.post(f"{API}/org/groups/{g.id}/archive", json={"reason": "Каникулы группы"}).status_code == 200
    fixed_today(D(2026, 11, 10))
    assert admin.post(f"{API}/org/groups/{g.id}/restore", json={}).status_code == 200
    fixed_today(D(2026, 11, 20))
    s = fresh_student(world, "Аля")
    add(world, s, group=g, mode="add", pay_from="2026-11-02")
    m = membership(world, s, g)
    pay(world, m, 622_000, D(2026, 11, 20))
    assert period(world, m, D(2026, 11, 20), D(2026, 11, 1)) == (622_000, 7, 9)
    fixed_today(D(2026, 11, 21))
    assert revise(world, "wed", 5, "2026-11-26").status_code == 200
    assert period(world, m, D(2026, 11, 30), D(2026, 11, 1)) == (622_000, 7, 9)


def test_dr_21_a_cancel_row_on_a_date_the_lesson_no_longer_has_after_an_earlier_change_of_the_day_does_not_stop_a_later_change(world, fixed_today, bridge):
    """Wed 09.12 is cancelled by the centre (the row stays); Wed -> Fri from 26.11 passes (09.12 is in the December cell that has not begun).  On 02.12 the December cell has begun; Fri -> Tue from 04.12 takes the lesson off
    every Friday: the date 09.12 (Wednesday) had no lesson already before the change - the old row is not checked: the change passes."""
    g = centre(world, fixed_today)
    centre_recalc(world)
    s = enrol(world, fixed_today, g, name="Борис", day=D(2026, 11, 2))
    m = membership(world, s, g)
    pay(world, m, 800_000, D(2026, 11, 2))
    fixed_today(D(2026, 11, 20))
    from tests.payf_helpers import cancel

    cancel(world, g, "wed", "2026-12-09", kind="centre")
    assert revise(world, "wed", 5, "2026-11-26").status_code == 200
    fixed_today(D(2026, 12, 2))
    r = revise(world, "wed", 2, "2026-12-04")
    assert r.status_code == 200, r.text


# -------------------------------------------------------------------------------------------------------------- Р2
@pytest.fixture
def bridge(monkeypatch):
    """The bridge to the exams: a counter of the calls (a refusal of Р2 stands BEFORE it)."""
    calls = []

    def fetch(self, **kw):
        calls.append(kw)
        return {"can_end": True, "affected_exam_count": 0, "releasable_exam_count": 0, "blocked_exam_count": 0, "exams": []}

    monkeypatch.setattr(AuthService, "_fetch_exam_recurring_end_impact", fetch)
    return calls


def _r2_world(w, ft, *, cancel_on="2026-11-25"):
    g = centre(w, ft)
    centre_recalc(w)
    s = enrol(w, ft, g, name="Борис", day=D(2026, 11, 2))
    m = membership(w, s, g)
    pay(w, m, 800_000, D(2026, 11, 2))
    ft(D(2026, 11, 20))
    from tests.payf_helpers import cancel

    cancel(w, g, "wed", cancel_on, kind="centre")
    assert snap(w, m, D(2026, 11, 20))["recalc"] == 89_000
    return g, s, m


def _refused(r):
    return r.status_code, code(r)


@pytest.mark.parametrize("who", ["teacher", "admin"])
def test_dr_10_a_change_of_the_day_from_a_date_the_centre_cancelled_with_a_deduction_is_refused_before_the_bridge(world, fixed_today, bridge, who):
    g, s, m = _r2_world(world, fixed_today)
    r = revise(world, "wed", 5, "2026-11-25", who=who)
    assert _refused(r) == (409, "CENTRE_CANCELLED_AHEAD"), r.text
    assert "25.11" in r.text and bridge == [] and r.json()["detail"]["allowedFrom"] == "2026-11-26"          # Д-2б 2.10: the day the screen puts into the field
    assert snap(world, m, D(2026, 11, 20))["recalc"] == 89_000
    r = revise(world, "wed", 5, "2026-11-26", who=who)
    assert r.status_code == 200, r.text
    assert snap(world, m, D(2026, 11, 20))["recalc"] == 89_000 and len(bridge) == 1


@pytest.mark.parametrize("who", ["teacher", "admin"])
def test_dr_11_a_stop_from_a_date_the_centre_cancelled_with_a_deduction_is_refused_before_the_bridge(world, fixed_today, bridge, who):
    g, s, m = _r2_world(world, fixed_today)
    r = stop(world, "wed", "2026-11-25", g, who=who)
    assert _refused(r) == (409, "CENTRE_CANCELLED_AHEAD"), r.text
    assert bridge == [] and snap(world, m, D(2026, 11, 20))["recalc"] == 89_000 and r.json()["detail"]["allowedFrom"] == "2026-11-26"
    assert stop(world, "wed", "2026-11-26", g, who=who).status_code == 200
    assert snap(world, m, D(2026, 11, 20))["recalc"] == 89_000


def test_dr_12_the_time_and_the_room_change_from_24_11_passes_the_lesson_stays_on_its_dates(world, fixed_today, bridge):
    g, s, m = _r2_world(world, fixed_today)
    client = make_client(world, user=world.teacher)
    r = client.put(f"{API}/org/schedule/lessons/wed/recurrence", json={"effectiveFrom": "2026-11-24", "startTime": "11:00", "endTime": "12:00", "reason": "Другое время"})
    assert r.status_code == 200, r.text
    assert snap(world, m, D(2026, 11, 20))["recalc"] == 89_000


def test_dr_13_a_cancel_of_16_12_does_not_stop_a_change_from_26_11_and_december_is_free_for_a_change_of_the_time(world, fixed_today, bridge):
    """16.12 is in the December cell that has not begun: the change Wed -> Fri from 26.11 passes; the date 16.12 had no Wednesday lesson after it, so a change of the time in December passes as well."""
    g = centre(world, fixed_today)
    centre_recalc(world)
    s = enrol(world, fixed_today, g, name="Борис", day=D(2026, 11, 2))
    m = membership(world, s, g)
    pay(world, m, 800_000, D(2026, 11, 2))
    fixed_today(D(2026, 11, 20))
    from tests.payf_helpers import cancel

    cancel(world, g, "wed", "2026-12-16", kind="centre")
    assert revise(world, "wed", 5, "2026-11-26").status_code == 200
    fixed_today(D(2026, 12, 2))
    r = make_client(world, user=world.teacher).put(f"{API}/org/schedule/lessons/wed/recurrence", json={"effectiveFrom": "2026-12-05", "startTime": "11:00", "endTime": "12:00", "reason": "Другое время"})
    assert r.status_code == 200, r.text


def test_dr_14_without_the_deduction_or_in_packages_nothing_is_refused(world, fixed_today, bridge):
    g = centre(world, fixed_today)          # the deduction is OFF (the default)
    s = enrol(world, fixed_today, g, name="Борис", day=D(2026, 11, 2))
    m = membership(world, s, g)
    pay(world, m, 800_000, D(2026, 11, 2))
    fixed_today(D(2026, 11, 20))
    from tests.payf_helpers import cancel

    cancel(world, g, "wed", "2026-11-25", kind="centre")
    assert revise(world, "wed", 5, "2026-11-25").status_code == 200


def test_dr_15_a_period_held_by_a_pause_refuses_too(world, fixed_today, bridge):
    """The personal period of a student with the pause 12-20.11 from the first day is held: it begins 21.11 and lasts to 20.12.  A cancel of Mon 07.12 by the centre lies inside it: Mon -> Tue from 30.11 is refused,
    from 08.12 it passes."""
    g, s, m = _personal_world(world, fixed_today)
    fixed_today(D(2026, 11, 14))
    from tests.payf_helpers import cancel

    cancel(world, g, "mon", "2026-12-07", kind="centre")
    r = revise(world, "mon", 2, "2026-11-30")
    assert _refused(r) == (409, "CENTRE_CANCELLED_AHEAD"), r.text
    assert bridge == [] and r.json()["detail"]["allowedFrom"] == "2026-12-08"
    assert revise(world, "mon", 2, "2026-12-08").status_code == 200


def test_dr_16_the_probe_of_the_effect_gives_the_same_refusal(world, fixed_today, bridge):
    g, s, m = _r2_world(world, fixed_today)
    r = owner(world).get(f"{API}/org/schedule/lessons/wed/recurrence/end-impact", params={"effective_from": "2026-11-25"})
    assert _refused(r) == (409, "CENTRE_CANCELLED_AHEAD"), r.text
    assert r.json()["detail"]["allowedFrom"] == "2026-11-26"


# -------------------------------------------------------------------------------------------------------------- the property
@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5, 6])
def test_dr_17_property_a_random_row_of_edits_never_raises_a_started_period_a_stop_only_lowers_the_deductions_never_fall(world, fixed_today, seed):
    """A random row of edits of the weekly lessons (the day, the time, back and forth, the same date again, an earlier stop): after every edit that CHANGED the schedule the charge of the started November is not higher than before
    (a change of the day / the time: EQUAL; a stop: not higher), the deductions are not lower.  The number of the edits that changed the schedule is counted exactly."""
    import random

    rng = random.Random(seed)
    g = centre(world, fixed_today)
    centre_recalc(world)
    s = enrol(world, fixed_today, g)
    m = membership(world, s, g)
    pay(world, m, 444_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 14))
    from tests.payf_helpers import cancel

    cancel(world, g, "wed", "2026-11-18", kind="centre")          # 18.11 is in the stay of Alia: the deduction 89 000 is promised
    base = snap(world, m, D(2026, 11, 14))
    stopped = set()
    applied = refused = 0
    prev = base
    for step in range(12):
        slot = rng.choice(["mon", "wed"])
        if slot in stopped:
            continue
        kind = rng.choice(["day", "day", "time", "back", "stop"])
        day = (D(2026, 11, 15) + timedelta(days=rng.randint(0, 15))).isoformat()
        if kind == "stop":
            r = stop(world, slot, day, g)
        elif kind == "time":
            r = make_client(world, user=world.teacher).put(f"{API}/org/schedule/lessons/{slot}/recurrence", json={"effectiveFrom": day, "startTime": f"{rng.randint(8, 18):02d}:00", "endTime": "19:30", "reason": "Время"})
        else:
            r = revise(world, slot, rng.choice([1, 2, 3, 4, 5]) if kind == "day" else (1 if slot == "mon" else 3), day)
        assert r.status_code in (200, 400, 409), r.text
        if r.status_code != 200:
            refused += code(r) == "CENTRE_CANCELLED_AHEAD"
            continue
        applied += 1
        if kind == "stop":
            stopped.add(slot)
        now = snap(world, m, D(2026, 11, 14))
        assert now["recalc"] >= prev["recalc"], (seed, step, kind, day, prev, now)
        assert now["charged"] <= prev["charged"] if kind == "stop" else now["charged"] == prev["charged"], (seed, step, kind, slot, day, prev, now)
        prev = now
    assert (applied, refused) == {1: (6, 1), 2: (3, 0), 3: (2, 0), 4: (10, 1), 5: (9, 1), 6: (5, 2)}[seed]          # the edits that CHANGED the schedule, and those Р2 refused (the rest: a stop already planned, a busy teacher)
    assert prev["charged"] <= base["charged"]

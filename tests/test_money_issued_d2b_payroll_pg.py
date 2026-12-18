"""MONEY-ISSUED Д-2б (Д-Р, 2.8): the pay of the teacher through the route of the calculation when the day of a weekly lesson was changed in the middle of the month (PostgreSQL).

World (hand-counted, LESSONS 137, 144): the group «Г» Mon 10:00 + Wed 10:00 (two days a week), price 450 000, the shared month, the teacher A 50 % with the divisor 12 (one student at one lesson = 450 000 x 50 % / 12 = 18 750),
the basis «за оплаченные» (``paid``).  November 2026: Mon 2 9 16 23 30, Wed 4 11 18 25 = 9 lessons.  The student comes Thu 12.11: the agreed lessons are Mon 16 23 30 + Wed 18 25 = 5 of 9 = 450 000 x 5 / 9 = 250 000 (50 000
a lesson).  14.11 the teacher moves Wed -> Fri from 26.11: the real lessons of the month are Mon 16 23 30, Wed 18 25, Fri 27 = SIX, the agreed ones stay five (Д-Р Р1).  The lessons 16, 18, 23, 25, 27, 30 are held.
The money covers the agreed lessons in order; a real lesson outside the agreed dates is covered by its PLACE among them: Fri 27 and Mon 30 both stand after the four dates 16, 18, 23, 25 - their place is the fifth."""
from datetime import datetime

import pytest

from tests.payroll_b1_helpers import ORG, WED, build, calc, choose, hold, line_of
from tests.ops_helpers import client, clock, needs_pg, new_slot, pg_session  # noqa: F401
from tests.payf_helpers import D
from tests.ops_helpers import new_student
from src.models.auth import StudentGroup
from tests.payroll_b1_helpers import MON

pytestmark = [needs_pg, pytest.mark.time_limit(300)]

HELD = [("2026-11-16", MON), ("2026-11-18", WED), ("2026-11-23", MON), ("2026-11-25", WED), ("2026-11-27", WED), ("2026-11-30", MON)]


def pay_by_route(w, member, amount, day):
    r = client(w, "owner").post(f"/api/v1/auth/org/memberships/{member.id}/payments", json={"amount": amount, "paid_on": day, "method": "cash"})
    assert r.status_code == 201, r.text


def november(pg_session, clock, paid: int):
    slots = [new_slot(MON, 1, "10:00", "11:30", "2026-01-01"), new_slot(WED, 3, "10:00", "11:30", "2026-01-01")]
    w, g, _none, _members = build(pg_session, clock, students=0, slots=slots)
    choose(w, "paid")
    student = new_student(w.db, w.org, w.ids, "late", "Поздний", "Тест", g, joined=datetime(2026, 11, 12, 6, 0))
    w.db.commit()
    member = w.db.query(StudentGroup).filter_by(group_id=g.id, student_id=student.id).one()
    clock.set("2026-11-12 12:00")
    pay_by_route(w, member, paid, "2026-11-12")
    clock.set("2026-11-14 12:00")
    r = client(w, "A").put(f"/api/v1/auth/org/schedule/lessons/{WED}/recurrence", json={"effectiveFrom": "2026-11-26", "dayOfWeek": 5, "reason": "Перенос дня"})
    assert r.status_code == 200, r.text
    clock.set("2026-11-30 20:00")
    for day, lesson in HELD:
        hold(w, g, [student], day, lesson)
    return w, student


@pytest.mark.parametrize("paid, counted, unpaid, amount", [
    # 4 of 5: 200 000 = four units of 50 000 -> the lessons 16, 18, 23, 25 are paid; Fri 27 and Mon 30 (place 5) are not: 4 x 18 750 = 75 000, «Не оплачено уроков: 2»
    (200_000, 4, 2, 75_000),
    # 5 of 5: 250 000 = all five units -> both lessons of the fifth place are paid: 6 x 18 750 = 112 500 (the real lessons are six, the money covers them: the teacher loses nothing by the move of the day)
    (250_000, 6, 0, 112_500)])
def test_the_pay_of_the_teacher_after_wed_to_fri_lessons_27_and_30_11_are_covered_by_their_place(pg_session, clock, paid, counted, unpaid, amount):
    w, student = november(pg_session, clock, paid)
    sheet = calc(w, "2026-11")
    line = line_of(sheet, student)
    assert (line["counted"], line["unpaid"], line["amount"]) == (counted, unpaid, amount), line
    messages = [x["message"] for x in line["warnings"] if x["code"] == "UNPAID_LESSONS"]
    assert messages == ([f"Не оплачено уроков: {unpaid}"] if unpaid else [])

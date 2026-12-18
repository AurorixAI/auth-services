"""ALGO-72 Б3-5 (characterising, ALGO-86): the mode «Пакеты», a lesson that BEGAN after the moment the student left, a mark «был» offered for the leaver -> what the student is charged and what the teacher is paid.

World (``test_ledger_freeze_a_pg`` + the package regime of ``single_read_world``): November 2026 (1.11 is a Sunday), the group «5А» Tue + Thu 15:00 (LESSONS 137), a package of 12 lessons costs 800 000 (66 667 a lesson), the
centre counts from 1.11, the teacher has 50 % for the lessons of a group, the divisor 12.  «Уходит» and «Остаётся» (28.10) pay 600 000 on 03.11; the lessons Thu 29.10, Tue 3, Thu 5, Tue 10 are marked «был» for both.
Thu 12.11 at 12:00 «Уходит» is taken out (the lesson of 15:00 has not begun); at 17:00 the teacher saves the marks of the lesson of 12.11.
HAND: the lessons of the package counted from 1.11 while he was in: 3, 5, 10 = 3 x 66 667 = 200 000 -> charged 200 000, advance 600 000 - 200 000 = 400 000.  The lesson of 12.11 began AFTER he left: a mark for him is refused
(400, «В журнал передан ученик, которого не было в составе начатого урока») - nothing is charged to him and nothing is paid to the teacher for him.  The marks of the one who stays: 4 lessons = 266 667 -> 267 000.
Teacher (per student and lesson 800 000 x 50 % / 12 = 33 333): «Уходит» 3 x 33 333 = 100 000, «Остаётся» 4 x 33 333 = 133 333; the sheet 233 333.  The money is right: no finding."""
from datetime import date
from decimal import Decimal

import pytest

from src.models.auth import GroupAttendance, PayrollRate
from tests.money1b_helpers import account, clock_at
from tests.payroll_b1_helpers import calc
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.single_read_world import mark_many, regime_block
from tests.test_ledger_freeze_a_pg import D, THU, TUE, no_exams, paid, stand, student  # noqa: F401
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def test_a_lesson_that_began_after_the_leaving_charges_the_leaver_nothing_and_pays_the_teacher_nothing_for_him(world, fixed_today):
    g = stand(world, fixed_today, **regime_block("pk"))
    world.db.add(PayrollRate(org_id=world.org.id, teacher_id=world.teacher.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=world.owner.id))
    world.db.commit()
    gone, stay = student(world, fixed_today, g, "Уходит", D(2026, 10, 28)), student(world, fixed_today, g, "Остаётся", D(2026, 10, 28))
    for who in (gone, stay):
        paid(world, fixed_today, who, g, 600_000, D(2026, 11, 3))
    for day, lesson in ((D(2026, 10, 29), THU), (D(2026, 11, 3), TUE), (D(2026, 11, 5), THU), (D(2026, 11, 10), TUE)):
        fixed_today(day)
        mark_many(world, g, {gone: "present", stay: "present"}, day, lesson, "17:00")
    fixed_today(D(2026, 11, 12))
    with clock_at("12:00"):
        r = owner(world).post(f"{API}/org/groups/{g.id}/students/{gone.id}/leave", json={"settle": [{"membership_id": str(membership(world, gone, g).id), "action": "keep"}]})
        assert r.status_code == 200, r.text
    led = account(world, membership(world, gone, g).id, D(2026, 11, 12))
    assert (led.charged, led.debt, led.advance) == (200_000, 0, 400_000)
    with clock_at("17:00"):
        assert owner(world).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": "2026-11-12", "lessonId": THU}).status_code == 200
        world.db.expire_all()
        row = world.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date="2026-11-12", lesson_id=THU).first()
        body = {"lessonDate": "2026-11-12", "lessonId": THU, "status": "completed", "records": {str(gone.id): "present", str(stay.id): "present"}, "expectedVersion": int(row.version or 1)}
        r = owner(world).post(f"{API}/org/groups/{g.id}/attendance", json=body)
        assert r.status_code == 400 and r.json()["detail"] == "В журнал передан ученик, которого не было в составе начатого урока", r.text
        body["records"] = {str(stay.id): "present"}
        assert owner(world).post(f"{API}/org/groups/{g.id}/attendance", json=body).status_code == 200
    assert account(world, membership(world, gone, g).id, D(2026, 11, 12)).charged == 200_000          # the refused mark changed nothing
    stays = account(world, membership(world, stay, g).id, D(2026, 11, 12))
    assert (stays.charged, stays.debt, stays.advance) == (267_000, 0, 333_000)
    fixed_today(D(2026, 11, 30))
    sheet = calc(world, "2026-11", teacher=world.teacher)
    by = {x["student_name"]: x["amount"] for x in sheet["lines"]}
    assert by == {"Ученик Уходит": 100_000, "Ученик Остаётся": 133_333} and sheet["total_amount"] == 233_333

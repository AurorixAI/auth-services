"""The world of the owner's mock of PAYROLL-MONTH (``artifacts/design-payroll-month``), November 2026, built through the roads of the product day by day (the clock stands on the day of each lesson), for the
test of the numbers and for the export of the real answers (Б8).

The centre «Алго Тест», the owner «Валиев Рустам», the teacher «Эргашев Камол» (50 % for a group, 60 % for an individual lesson, the divisor 12), the teacher «Ли Сергей» (the substitute, 50 %), the
group «Математика 7» (Mon / Fri 17:00-18:00, nine students, 450 000 a month: one student at a lesson = 450 000 x 50 % / 12 = 18 750), the individual group «Азизов» (Wed 16:00-17:00, 500 000: a lesson
= 500 000 x 60 % / 12 = 25 000).  The ninth student of the group (``Жураев Санжар``) paid only 75 000 on 01.11 - the ledger covers the days of the shared month until 05.11 for it (the lesson of 02.11 is
paid, the ones from 06.11 are not).

By hand, Kamol's November on Thu 26.11 (the same table as the mock):
    Mon 02.11 Math          9 present, all paid                                        168 750 both
    Wed 04.11 Azizov        1 present                                                   25 000 both
    Fri 06.11 Math          9 present, the ninth not paid                  paid 150 000, held 168 750
    Mon 09.11 Math          8 present (the ninth is on a pause 09-10.11, not counted)  150 000 both
    Wed 11.11 Azizov                                                                    25 000 both
    Fri 13.11 Math          9 present, the ninth not paid                  paid 150 000, held 168 750
    Mon 16.11 Math          a SUBSTITUTE (Ли С.) held it: not Kamol's                    0
    Wed 18.11 Azizov                                                                    25 000 both
    Fri 20.11 Math          nobody opened it (an open lesson)                              0
    Mon 23.11 Math          the teacher cancelled, waits for the owner                    0
    Tue 24.11 Azizov extra  the owner decided «оплатить» on 26.11                        25 000 both
    Thu 26.11 Azizov extra  nobody came, the payment waits for the owner                   0
    paid: Math 168 750 + 150 000 + 150 000 + 150 000 = 618 750, Azizov 4 x 25 000 = 100 000 -> 718 750
    held: Math 168 750 + 168 750 + 150 000 + 168 750 = 656 250, Azizov 100 000                -> 756 250  (37 500 more: 2 x 18 750 of the ninth student)"""
from __future__ import annotations

from decimal import Decimal
from datetime import date, datetime

from src.models.auth import PayrollRate, StudentGroup

from tests.lesson_rules_helpers import marks_of, reconcile, save, teacher_cancels
from tests.ops_helpers import client, new_group, new_slot, new_student
from tests.payroll_b1_helpers import basis_body
from tests.payf_helpers import API, D, build_org, pay, set_payments
from tests.pg_world import give_group_price

ORG = f"{API}/org"
MON, FRI, WED = "lesson-mon", "lesson-fri", "lesson-wed"
NAMES = [("Абдуллаев", "Азиз"), ("Бекова", "Мадина"), ("Валиев", "Тимур"), ("Гафурова", "Лола"), ("Давронов", "Санжар"), ("Ерматова", "Нодира"), ("Исмоилов", "Бобур"), ("Каримова", "Зарина"),
         ("Жураев", "Санжар")]
PAID_TOTAL, HELD_TOTAL = 718_750, 756_250


def build_mock(db, clock, basis: str):
    """``(w, math, azizov, people, members, aziz_student)``: the world up to the morning of 01.11 (the payments), the basis chosen; the days are lived by ``live_november``."""
    w = build_org(db)
    w.clock = clock
    for user, last, first in ((w.A, "Эргашев", "Камол"), (w.B, "Ли", "Сергей"), (w.owner, "Валиев", "Рустам"), (w.admin, "Каримова", "Дилноза")):
        user.last_name, user.first_name = last, first
    set_payments(w, accounting_start_date="2026-11-01", period_mode="calendar", billing_anchor="fixed_day", billing_day=1)
    clock.set("2026-11-01 09:00")
    math = new_group(db, w.org, w.ids, "GM", "Математика 7", w.A, [new_slot(MON, 1, "17:00", "18:00", "2026-01-01"), new_slot(FRI, 5, "17:00", "18:00", "2026-01-01")])
    azizov = new_group(db, w.org, w.ids, "GA", "Азизов (индивидуально)", w.A, [new_slot(WED, 3, "16:00", "17:00", "2026-01-01")])
    give_group_price(db, math, 450_000, valid_from=D(2026, 1, 1))
    give_group_price(db, azizov, 500_000, valid_from=D(2026, 1, 1))
    people = [new_student(db, w.org, w.ids, f"m{i}", last, first, math, joined=datetime(2026, 10, 20, 6, 0)) for i, (last, first) in enumerate(NAMES)]
    aziz = new_student(db, w.org, w.ids, "az", "Азизов", "Фарход", azizov, joined=datetime(2026, 10, 20, 6, 0))
    db.add_all([PayrollRate(org_id=w.org.id, teacher_id=w.A.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=w.owner.id),
                PayrollRate(org_id=w.org.id, teacher_id=w.A.id, lesson_type="individual", percent=Decimal("60"), valid_from=D(2020, 1, 1), created_by=w.owner.id),
                PayrollRate(org_id=w.org.id, teacher_id=w.B.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=w.owner.id)])
    db.commit()
    members = [db.query(StudentGroup).filter_by(group_id=math.id, student_id=s.id).one() for s in people]
    aziz_member = db.query(StudentGroup).filter_by(group_id=azizov.id, student_id=aziz.id).one()
    for i, m in enumerate(members):
        pay(w, m, 75_000 if i == 8 else 450_000, D(2026, 11, 1))
    pay(w, aziz_member, 500_000, D(2026, 11, 1))
    r = client(w, "owner").put(f"{ORG}/groups/{azizov.id}/lesson-type", json={"lesson_type": "individual", "valid_from": "2026-11-01"})
    assert r.status_code == 200, r.text
    r = client(w, "owner").put(f"{ORG}/payroll/basis", json=basis_body(client(w, "owner"), basis))
    assert r.status_code == 200, r.text
    return w, math, azizov, people, members, aziz


def lesson(w, group, people, day: str, lesson_id: str, *, who: str = "A", present: int = None, marks=None, at: str = "18:30"):
    """The lesson of ``day`` is held on its evening, the way the teacher does it: open («Оформить»), mark, save."""
    w.clock.set(f"{day} {at}")
    reconcile(w, group, day, lesson_id, who=who)
    save(w, group, people, day, lesson_id, who=who, marks=marks if marks is not None else marks_of(people, first_present=len(people) if present is None else present))


def live_november(w, math, azizov, people, members, aziz):
    """Live the days of the table above; the clock ends on Thu 26.11.2026 12:00."""
    clock = w.clock
    lesson(w, math, people, "2026-11-02", MON)
    lesson(w, azizov, [aziz], "2026-11-04", WED, at="17:30")
    lesson(w, math, people, "2026-11-06", FRI)
    marks = marks_of(people, first_present=8)                                    # the first eight present, the ninth «не был»
    lesson(w, math, people, "2026-11-09", MON, marks=marks)
    r = client(w, "owner").post(f"{ORG}/memberships/{members[8].id}/pauses", json={"first_day": "2026-11-09", "last_day": "2026-11-10"})
    assert r.status_code in (200, 201), r.text
    lesson(w, azizov, [aziz], "2026-11-11", WED, at="17:30")
    lesson(w, math, people, "2026-11-13", FRI)
    clock.set("2026-11-16 09:00")
    made = client(w, "A").post(f"{ORG}/substitutions", json={"lessons": [{"groupId": str(math.id), "lessonId": MON, "lessonDate": "2026-11-16"}], "reasonCode": "sick"})
    assert made.status_code == 201, made.text
    rid = made.json()["created"][0]["id"]
    assert client(w, "owner").post(f"{ORG}/substitutions/{rid}/decide", json={"decision": "substitute", "teacherId": str(w.B.id)}).status_code == 200
    lesson(w, math, people, "2026-11-16", MON, who="B")
    lesson(w, azizov, [aziz], "2026-11-18", WED, at="17:30")
    clock.set("2026-11-20 10:00")                                                # the lesson of Wed 25.11 is moved to Fri 27.11 (the mock: «перенесён»): it is not an open lesson of the month
    moved = client(w, "owner").post(f"{ORG}/groups/{azizov.id}/lesson-move", json={"lessonId": WED, "lessonDate": "2026-11-25", "newDate": "2026-11-27", "startTime": "16:00", "endTime": "17:00", "reason": "Перенос по просьбе ученика"})
    assert moved.status_code == 200, moved.text
    clock.set("2026-11-23 18:30")
    teacher_cancels(w, math, "2026-11-23", MON, who="A", reason="Отключили свет")
    clock.set("2026-11-24 08:00")
    extra = client(w, "A").post(f"{ORG}/schedule/occurrences", json={"groupId": str(azizov.id), "lessonDate": "2026-11-24", "startTime": "15:00", "endTime": "16:00", "purpose": "extra", "money": "wait"})
    assert extra.status_code == 201, extra.text
    extra_id = extra.json()["id"]
    lesson(w, azizov, [aziz], "2026-11-24", extra_id, at="17:30")
    clock.set("2026-11-26 08:00")
    second = client(w, "A").post(f"{ORG}/schedule/occurrences", json={"groupId": str(azizov.id), "lessonDate": "2026-11-26", "startTime": "09:00", "endTime": "10:00", "purpose": "extra", "money": "wait"})
    assert second.status_code == 201, second.text
    lesson(w, azizov, [aziz], "2026-11-26", second.json()["id"], marks={str(aziz.id): "absent"}, at="11:00")
    clock.set("2026-11-26 12:00")
    r = client(w, "owner").post(f"{ORG}/one-off-lessons/{extra_id}/money-decision", json={"decision": "pay"})
    assert r.status_code == 200, r.text
    return {"extra_paid": extra_id, "extra_waiting": second.json()["id"]}

"""The world of the mock of TEACHER-PAYROLL (``artifacts/design-teacher-payroll``) as data of a server test: November 2026, today Thu 26.11 12:00, built day by day through the roads of the product
(the clock stands on the day of each lesson; a lesson = «Оформить» + save; excuses, substitutions, a move, a cancellation and the decision about an additional lesson are the handlers of the product).

Teacher ``A`` = «Эргашев Камол» (50 % for a group, 60 % for an individual lesson, the divisor 12), teacher ``B`` = «Ли Сергей» (50 %).  Every student paid the whole November on 01.11.
By hand (one student at one lesson):

    Math 7 (``GM``, Mon / Wed / Fri 17:00-18:00 from 03.11, 9 students x 450 000):  450 000 x 50 % / 12 = 18 750
        Wed 04.11  9 present                                                  9 counted
        Fri 06.11  8 present, ``u`` absent without a reason                   9 counted  (+1 «пропуск без причины»)
        Mon 09.11  7 present, ``p`` excused (the centre has not decided),
                   ``c1`` excused (confirmed)                                 8 counted  (+1 «ждёт решения»)
        Wed 11.11  9 present                                                  9 counted
        Fri 13.11  9 present                                                  9 counted
        Wed 18.11  8 present, ``c2`` excused (confirmed)                      8 counted
        -> 54 places, 50 present, 52 counted = 975 000                                        (not mine: Mon 16.11 Li held it, Fri 20.11 nobody opened it,
                                                                                                Mon 23.11 I cancelled and the centre has not decided, Wed 25.11 moved to Fri 27.11)
    «Азизов» (``GA``, individual, Thu 16:00-17:00, 500 000): 500 000 x 60 % / 12 = 25 000
        Thu 05.11, 19.11 present; Thu 12.11 absent without a reason (counted); Tue 24.11 an additional lesson (the owner pays it on 26.11), present
        -> 4 places, 3 present, 4 counted = 100 000
    «Физика 9» (``GP``, teacher B, Tue 12:00-13:00, 5 students x 480 000): 480 000 x 50 % / 12 = 20 000
        Tue 10.11 Kamol replaces Li: 5 present, 5 counted = 100 000
    the month: 1 175 000, 11 lessons (6 + 4 + 1), 4 places not in the pay.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional

from src.models.auth import PayrollRate, StudentGroup

from tests.lesson_rules_helpers import marks_of, reconcile, save, teacher_cancels
from tests.ops_helpers import client, new_group, new_slot, new_student
from tests.payf_helpers import API, D, build_org, pay, set_payments
from tests.payroll_b1_helpers import basis_body
from tests.pg_world import give_group_price, leave_group

ORG = f"{API}/org"
MON, TUE, WED, THU, FRI = "lesson-mon", "lesson-tue", "lesson-wed", "lesson-thu", "lesson-fri"
NAMES = [("Абдуллаев", "Азиз"), ("Бекова", "Мадина"), ("Валиев", "Тимур"), ("Гафурова", "Лола"), ("Давронов", "Санжар"), ("Ерматов", "Умид"), ("Жалилова", "Нигора"), ("Закиров", "Шохрух"), ("Исмаилова", "Дилдора")]
PHYSICS = [("Каримов", "Бобур"), ("Лутфуллаев", "Азамат"), ("Мирзаева", "Сабина"), ("Назаров", "Жасур"), ("Орипова", "Мохира")]
TOTAL, MATH, AZIZOV, PHYSICS_SUM = 1_175_000, 975_000, 100_000, 100_000


def day_lesson(w, group, people, day: str, lesson_id: str, *, who: str = "A", marks=None, at: str = "18:30", reasons=None):
    """The lesson of ``day`` held on its evening the way the teacher does it: open («Оформить»), mark, save (the same as ``payroll_b1_mock.lesson``, with the reasons of the excused marks)."""
    w.clock.set(f"{day} {at}")
    reconcile(w, group, day, lesson_id, who=who)
    save(w, group, people, day, lesson_id, who=who, marks=marks if marks is not None else marks_of(people, first_present=len(people)), **({"excuseReasons": reasons} if reasons else {}))


def build_world(db, clock, basis: Optional[str] = "held", *, unpaid_tail: bool = False, day_off: bool = False, archive: bool = False, replace: bool = True, decide_extra: bool = True) -> SimpleNamespace:
    """``w`` with ``w.math`` ``w.azizov`` ``w.physics`` (groups), ``w.people`` (the nine of Math: ``u`` = [8], ``p`` = [7], ``c1`` = [6], ``c2`` = [5]), ``w.aziz``, ``w.phys``, ``w.extra_id`` (the paid additional lesson).
    ``replace=False``: nobody is replaced (Li holds his Physics of 10.11, Kamol his Math of 16.11) - the same month without the two replacements.
    ``unpaid_tail``: the FIRST of Math paid 210 000 on 01.11 (ALGO-103, was 255 000 = 17 days of a whole month: the group opened on Wed 04.11, so November is counted by lessons - 12 of 13 = 415 000, a lesson 34 583): 6 lessons, 04 06 09 11 13 16.11, are paid, the lesson of 18.11 is the only one nobody paid for (a calendar
    payment covers a PREFIX of days, so one unpaid lesson of a student is always the last of his lessons - the mock's «неоплаченный 06.11» cannot be made by the roads of the product)."""
    w = build_org(db)
    w.clock = clock
    for user, last, first in ((w.A, "Эргашев", "Камол"), (w.B, "Ли", "Сергей"), (w.owner, "Валиев", "Рустам"), (w.admin, "Каримова", "Дилноза")):
        user.last_name, user.first_name = last, first
    set_payments(w, accounting_start_date="2026-11-01", period_mode="calendar", billing_anchor="fixed_day", billing_day=1)
    clock.set("2026-11-01 09:00")
    start = "2026-11-03"
    w.math = new_group(db, w.org, w.ids, "GM", "Математика 7", w.A, [new_slot(MON, 1, "17:00", "18:00", start), new_slot(WED, 3, "17:00", "18:00", start), new_slot(FRI, 5, "17:00", "18:00", start)])
    w.azizov = new_group(db, w.org, w.ids, "GA", "Азизов", w.A, [new_slot(THU, 4, "16:00", "17:00", start)])
    w.physics = new_group(db, w.org, w.ids, "GP", "Физика 9", w.B, [new_slot(TUE, 2, "12:00", "13:00", start)])
    for group, price in ((w.math, 450_000), (w.azizov, 500_000), (w.physics, 480_000)):
        give_group_price(db, group, price, valid_from=D(2026, 1, 1))
    w.people = [new_student(db, w.org, w.ids, f"m{i}", last, first, w.math, joined=datetime(2026, 10, 20, 6, 0)) for i, (last, first) in enumerate(NAMES)]
    w.aziz = new_student(db, w.org, w.ids, "az", "Азизов", "Фарход", w.azizov, joined=datetime(2026, 10, 20, 6, 0))
    w.phys = [new_student(db, w.org, w.ids, f"ph{i}", last, first, w.physics, joined=datetime(2026, 10, 20, 6, 0)) for i, (last, first) in enumerate(PHYSICS)]
    db.add_all([PayrollRate(org_id=w.org.id, teacher_id=w.A.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=w.owner.id),
                PayrollRate(org_id=w.org.id, teacher_id=w.A.id, lesson_type="individual", percent=Decimal("60"), valid_from=D(2020, 1, 1), created_by=w.owner.id),
                PayrollRate(org_id=w.org.id, teacher_id=w.B.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=w.owner.id)])
    db.commit()
    for group, people, price in ((w.math, w.people, 450_000), (w.azizov, [w.aziz], 500_000), (w.physics, w.phys, 480_000)):
        for i, student in enumerate(people):
            member = db.query(StudentGroup).filter_by(group_id=group.id, student_id=student.id).one()
            if unpaid_tail and group is w.math and i == 0:
                pay(w, member, 210_000, D(2026, 11, 1))
            else:
                pay(w, member, price, D(2026, 11, 1))
    owner = client(w, "owner")
    r = owner.put(f"{ORG}/groups/{w.azizov.id}/lesson-type", json={"lesson_type": "individual", "valid_from": "2026-11-01"})
    assert r.status_code == 200, r.text
    if basis is not None:                                  # None: the centre has not chosen what it pays for (the door of the payroll answers 409)
        r = owner.put(f"{ORG}/payroll/basis", json=basis_body(owner, basis))
        assert r.status_code == 200, r.text
    live(w, day_off=day_off, replace=replace, decide_extra=decide_extra)
    if archive:                                          # the individual group is archived on the last day: its held lessons stay held
        w.clock.set("2026-11-26 12:30")
        leave_group(w.db, w.org.id, w.azizov.id, w.aziz.id, w.owner.id)
        mine = [x for x in client(w, "owner").get(f"{ORG}/students/{w.aziz.id}/memberships").json() if x["group_id"] == str(w.azizov.id)]
        if mine and mine[0]["advance"]:                       # TRANSFER-PRORATION: the lesson of 26.11 16:00 began AFTER the leaving (12:30): he does not pay it, his advance is returned (an advance blocks the archive of the group)
            r = client(w, "owner").post(f"{ORG}/memberships/{mine[0]['membership_id']}/refunds", json={"amount": mine[0]["advance"], "method": "cash", "reason": "ушёл из группы"})
            assert r.status_code == 201, r.text
        r = client(w, "owner").post(f"{ORG}/groups/{w.azizov.id}/archive", json={"missedLessonsAction": "cancel", "reason": "Закрыта"})
        assert r.status_code == 200, r.text
    return w


def _ask_for_substitute(w, who: str, group, lesson_id: str, day: str, substitute) -> None:
    made = client(w, who).post(f"{ORG}/substitutions", json={"lessons": [{"groupId": str(group.id), "lessonId": lesson_id, "lessonDate": day}], "reasonCode": "sick"})
    assert made.status_code == 201, made.text
    rid = made.json()["created"][0]["id"]
    r = client(w, "owner").post(f"{ORG}/substitutions/{rid}/decide", json={"decision": "substitute", "teacherId": str(substitute.id)})
    assert r.status_code == 200, r.text


def _confirm_excuse(w, student, day: str) -> None:
    """The owner confirms the excuse of ``student`` of the lesson of ``day`` (the list of excuses, then the decision)."""
    listed = client(w, "owner").get(f"{ORG}/attendance/excuses", params={"status": "pending", "date_from": day, "date_to": day})
    assert listed.status_code == 200, listed.text
    (item,) = [it for it in listed.json()["items"] if it["student"]["id"] == str(student.id)]
    assert client(w, "owner").post(f"{ORG}/attendance/excuses/{item['id']}/review", json={"decision": "confirmed"}).status_code == 200


def live(w, *, day_off: bool = False, replace: bool = True, decide_extra: bool = True) -> None:
    """The days of the table in the docstring; the clock ends on Thu 26.11.2026 12:00."""
    clock, p, math = w.clock, w.people, w.math
    u, pend, c1, c2 = p[8], p[7], p[6], p[5]
    day_lesson(w, math, p, "2026-11-04", WED)
    day_lesson(w, w.azizov, [w.aziz], "2026-11-05", THU, at="17:30")
    day_lesson(w, math, p, "2026-11-06", FRI, marks={**marks_of(p, first_present=9), str(u.id): "absent"})
    clock.set("2026-11-09 09:00")
    if replace:
        _ask_for_substitute(w, "B", w.physics, TUE, "2026-11-10", w.A)
    day_lesson(w, math, p, "2026-11-09", MON, marks={**marks_of(p, first_present=9), str(pend.id): "excused", str(c1.id): "excused"},
               reasons={str(pend.id): "Болела", str(c1.id): "Болел"})
    _confirm_excuse(w, c1, "2026-11-09")
    day_lesson(w, w.physics, w.phys, "2026-11-10", TUE, who="A" if replace else "B", at="13:30")
    day_lesson(w, math, p, "2026-11-11", WED)
    day_lesson(w, w.azizov, [w.aziz], "2026-11-12", THU, at="17:30", marks={str(w.aziz.id): "absent"})
    day_lesson(w, math, p, "2026-11-13", FRI)
    clock.set("2026-11-16 09:00")
    if replace:
        _ask_for_substitute(w, "A", math, MON, "2026-11-16", w.B)
    day_lesson(w, math, p, "2026-11-16", MON, who="B" if replace else "A")
    day_lesson(w, math, p, "2026-11-18", WED, marks={**marks_of(p, first_present=9), str(c2.id): "excused"}, reasons={str(c2.id): "Болел"})
    _confirm_excuse(w, c2, "2026-11-18")
    day_lesson(w, w.azizov, [w.aziz], "2026-11-19", THU, at="17:30")
    clock.set("2026-11-20 10:00")                                                # Fri 20.11 nobody opens (or the centre gives a day off); Wed 25.11 is moved to Fri 27.11
    if day_off:
        r = client(w, "owner").post(f"{ORG}/days-off", json={"dateFrom": "2026-11-20", "dateTo": "2026-11-20", "reason": "Хайит"})
        assert r.status_code == 201, r.text
    moved = client(w, "owner").post(f"{ORG}/groups/{math.id}/lesson-move", json={"lessonId": WED, "lessonDate": "2026-11-25", "newDate": "2026-11-27", "startTime": "12:00", "endTime": "13:00", "reason": "Перенос по просьбе группы"})
    assert moved.status_code == 200, moved.text
    clock.set("2026-11-23 18:30")
    teacher_cancels(w, math, "2026-11-23", MON, who="A", reason="Отключили свет")
    clock.set("2026-11-24 08:00")
    extra = client(w, "A").post(f"{ORG}/schedule/occurrences", json={"groupId": str(w.azizov.id), "lessonDate": "2026-11-24", "startTime": "15:00", "endTime": "16:00", "purpose": "extra", "money": "wait"})
    assert extra.status_code == 201, extra.text
    w.extra_id = extra.json()["id"]
    day_lesson(w, w.azizov, [w.aziz], "2026-11-24", w.extra_id, at="17:30")
    clock.set("2026-11-26 12:00")
    if decide_extra:                                      # False: the additional lesson of 24.11 is held and its money is NOT decided (the lesson waits for the centre: ``pay_undecided``)
        r = client(w, "owner").post(f"{ORG}/one-off-lessons/{w.extra_id}/money-decision", json={"decision": "pay"})
        assert r.status_code == 200, r.text

"""Builders of the PAYROLL-MONTH B1 tests (PostgreSQL): the world W1 of the analysis §8 / the spec, in the human way: the owner chooses the basis, the teacher's lessons are marked through the screen's
roads, a student pays through the payment road, the owner looks at the sheet through the calculation.

The world W1 (today Thu 26.11.2026 12:00): the group «Г», three lessons a week (Mon / Wed / Fri 10:00-11:30), the shared month (day 1), the accounting starts 01.11, the price 450 000, the teacher «A» has
50 % for the lessons of a group, the divisor of the centre is 12.  By hand one student at one lesson pays the teacher 450 000 x 50 % / 12 = 18 750."""
from __future__ import annotations

from decimal import Decimal
from datetime import datetime
from typing import List

from src.models.auth import PayrollRate, StudentGroup

from tests.lesson_rules_helpers import marks_of, reconcile, save
from tests.ops_helpers import clock, client, needs_pg, new_group, new_slot, new_student, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, D, build_org, pay, set_payments
from tests.pg_world import give_group_price

MON, WED, FRI = "lesson-mon", "lesson-wed", "lesson-fri"
ORG = f"{API}/org"
PERCENT = "50"


def build(db, clock, *, students: int = 9, price: int = 450_000, payers=None, block=None, slots=None, group_name: str = "Г", percent: str = PERCENT, rate_type: str = "group"):
    """``(w, group, people, members)``: the centre, the group (3 days a week), ``students`` students who came on 20.10, ``payers`` (indexes; default: all) paid ``price`` on 01.11; the rate of the
    teacher A.  The basis is NOT chosen here."""
    w = build_org(db)
    set_payments(w, **{"accounting_start_date": "2026-11-01", "period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1, **(block or {})})
    clock.set("2026-11-01 09:00")
    slots = slots or [new_slot(MON, 1, "10:00", "11:30", "2026-01-01"), new_slot(WED, 3, "10:00", "11:30", "2026-01-01"), new_slot(FRI, 5, "10:00", "11:30", "2026-01-01")]
    group = new_group(db, w.org, w.ids, "GL", group_name, w.A, slots)
    if price is not None:                                  # review П1: ``price=None`` - a group WITHOUT a price (its first price is a write of the test)
        give_group_price(db, group, price, valid_from=D(2026, 1, 1))
    people = [new_student(db, w.org, w.ids, f"n{i}", f"Ученик{i + 1}", "Тест", group, joined=datetime(2026, 10, 20, 6, 0)) for i in range(students)]
    db.commit()
    members = [db.query(StudentGroup).filter_by(group_id=group.id, student_id=s.id).one() for s in people]
    for i, m in enumerate(members):
        if payers is None or i in payers:
            pay(w, m, price, D(2026, 11, 1))
    db.add(PayrollRate(org_id=w.org.id, teacher_id=w.A.id, lesson_type=rate_type, percent=Decimal(percent), valid_from=D(2020, 1, 1), created_by=w.owner.id))
    db.commit()
    clock.set("2026-11-26 12:00")
    return w, group, people, members


def basis_body(c, basis: str) -> dict:
    """The body of ``PUT /org/payroll/basis`` the way the screen sends it: the choice and what the owner SAW (``expected``: the answer of the reading ``GET`` - the value in force, the waiting month, «сразу»)."""
    d = c.get(f"{ORG}/payroll/basis").json()
    return {"basis": basis, "expected": {"basis": d["basis"], "pending_from": d["pending"]["from_month"] if d["pending"] else None, "change_immediate": d["change_immediate"]}}


def choose(w, basis: str, expect: int = 200):
    owner = client(w, "owner")
    r = owner.put(f"{ORG}/payroll/basis", json=basis_body(owner, basis))
    assert r.status_code == expect, r.text
    return r.json()


def hold(w, group, people, day: str, lesson: str, *, present: int = None, marks=None):
    """The lesson is held and marked as the screen does it: the owner opens it («Оформить») and saves the marks (all present by default)."""
    reconcile(w, group, day, lesson, who="owner")
    save(w, group, people, day, lesson, who="owner", marks=marks if marks is not None else marks_of(people, first_present=len(people) if present is None else present))


def calc(w, month: str = "2026-11", teacher=None) -> dict:
    """The calculation of the teacher A (the preview of the sheet) - the first sheet of the answer."""
    r = client(w, "owner").post(f"{ORG}/payroll/months/{month}/calculate", json={"teacher_ids": [str((teacher or w.A).id)]})
    assert r.status_code == 200, r.text
    return r.json()["sheets"][0]


def save_sheet(w, month: str = "2026-11", teacher=None):
    """The owner saves the sheet of the teacher A for the month as the screen does: the preview he looked at (its fingerprint), and the revision he saw when a sheet is there already.  Returns the response."""
    owner, teacher = client(w, "owner"), teacher or w.A
    shown = calc(w, month, teacher)
    body = {"month": month, "teacher_id": str(teacher.id), "expected_fingerprint": shown["source_fingerprint"], "confirm_open_lessons": True}
    existing = owner.get(f"{ORG}/payroll/sheets", params={"month": month}).json()
    if existing:
        body["revision"] = existing[0]["revision"]
    return owner.post(f"{ORG}/payroll/sheets", json=body)


def month_row(w, month: str = "2026-11", teacher=None) -> dict:
    r = client(w, "owner").get(f"{ORG}/payroll/months/{month}")
    assert r.status_code == 200, r.text
    return next(t for t in r.json()["teachers"] if t["teacher_id"] == str((teacher or w.A).id))


def line_of(sheet: dict, student) -> dict:
    return next(x for x in sheet["lines"] if x["student_id"] == str(student.id))


def warning_codes(line: dict) -> List[str]:
    return [x["code"] for x in line["warnings"]]

"""ALGO-72 Б3 (the remark of the lead on А8): a CLOSED sheet that is NOT the one the price moves - of ANOTHER teacher, or of ANOTHER month - gives no false ``PERIOD_CLOSED``: the window and the write keep the old refusal
(409 ``PRICE_BACKDATE_WITH_PAYMENTS``), and a correction goes through (nothing closed moves).

World of ``test_algo72_a8_closed_before_backdate_pg`` (hand there): the group «Г» of the teacher A, Mon / Wed / Fri, November 2026, the student with the individual price 360 000 from 01.11 pays 360 000; the sheet of
November of A is saved 27.11 (inside the month: NOT closed).  Then:
  * the teacher B has his own group, his own student and his own sheet of November saved 03.12 (CLOSED); the price of A's student 360 000 -> 300 000 from 01.11 moves only A's sheet (not closed): the old refusal;
  * the sheet of OCTOBER of A (the lessons 21.10 and 23.10 held, saved 03.12: closed) is not the month 01.11 touches: the old refusal.
"""
from datetime import datetime
from decimal import Decimal

import pytest

from src.models.auth import PayrollRate, StudentGroup
from tests.ops_helpers import new_group, new_slot, new_student
from tests.payf_helpers import pay
from tests.payroll_b1_helpers import FRI, ORG, WED, calc as calc_of, client, hold, save_sheet
from tests.pg_world import give_group_price
from tests.test_algo72_a8_closed_before_backdate_pg import refused_with_payments
from tests.test_ledger_freeze_closed_sheets_pg import D, calc, clock, make, needs_pg, override_put, pg_session, sheets, snapshot  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def other_teacher_closed(w, clock):
    slot = new_slot("lesson-b-mon", 1, "14:00", "15:30", "2026-01-01")
    gb = new_group(w.db, w.org, w.ids, "GB", "Б-класс", w.B, [slot])
    give_group_price(w.db, gb, 450_000, valid_from=D(2026, 1, 1))
    sb = new_student(w.db, w.org, w.ids, "nb0", "Другой", "Ученик", gb, joined=datetime(2026, 10, 20, 6, 0))
    w.db.add(PayrollRate(org_id=w.org.id, teacher_id=w.B.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=w.owner.id))
    w.db.commit()
    mb = w.db.query(StudentGroup).filter_by(group_id=gb.id, student_id=sb.id).one()
    pay(w, mb, 450_000, D(2026, 11, 1))
    clock.set("2026-11-27 19:00")
    for day in ("2026-11-02", "2026-11-09", "2026-11-16", "2026-11-23"):
        hold(w, gb, [sb], day, "lesson-b-mon")
    clock.set("2026-12-03 11:00")
    shown = calc_of(w, "2026-11", w.B)          # the first sheet of B: no revision (save_sheet of the helpers would take the revision of A's sheet of the same month)
    r = client(w, "owner").post(f"{ORG}/payroll/sheets", json={"month": "2026-11", "teacher_id": str(w.B.id), "expected_fingerprint": shown["source_fingerprint"], "confirm_open_lessons": True})
    assert r.status_code == 201, r.text
    return gb, mb


def test_the_closed_sheet_of_another_teacher_is_not_the_one_the_price_moves(pg_session, clock):
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000, close=False)
    gb, mb = other_teacher_closed(w, clock)
    mine = [(s["teacher_id"], s["stale"]) for s in sheets(w) if s["teacher_id"] == str(w.A.id)]
    assert len(mine) == 1 and len(sheets(w)) == 2          # the sheet of A (open) and the CLOSED sheet of B
    was = snapshot(w, members, [g, gb])
    refused_with_payments(override_put(w, members[0], 300_000, dry=True, correction=False))          # the window: the old refusal, not PERIOD_CLOSED of B
    refused_with_payments(override_put(w, members[0], 300_000, dry=False, correction=False))         # the write: the same
    r = override_put(w, members[0], 300_000, dry=True, correction=True)                              # a correction: A's sheet is open, B's does not move
    assert r.status_code == 200, r.text
    assert snapshot(w, members, [g, gb]) == was


def test_the_closed_sheet_of_another_month_is_not_the_month_the_price_moves(pg_session, clock):
    w, g, people, members = make(pg_session, clock, override_amount=360_000, paid=360_000, close=False)
    clock.set("2026-10-26 12:00")
    hold(w, g, people, "2026-10-21", WED)
    hold(w, g, people, "2026-10-23", FRI)
    clock.set("2026-12-03 10:00")
    r = save_sheet(w, "2026-10")
    assert r.status_code == 201, r.text          # October is over: this sheet is CLOSED
    was = snapshot(w, members, [g])
    refused_with_payments(override_put(w, members[0], 300_000, dry=True, correction=False))
    refused_with_payments(override_put(w, members[0], 300_000, dry=False, correction=False))
    r = override_put(w, members[0], 300_000, dry=True, correction=True)
    assert r.status_code == 200, r.text
    assert snapshot(w, members, [g]) == was

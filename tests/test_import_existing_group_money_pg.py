"""ALGO-78 x the start of the payment (LESSONS 156, 157): a student the import puts into a group that already exists is charged EXACTLY like one added by hand to the
same group in the same minute - the same «Оплата с» (``billing_from``), the same first period and the same sum - at two moments of the day of a lesson.

The world: «Общий месяц» (the 1st), the price 300 000 a month, the group meets Monday / Wednesday / Friday at 10:00 (``MWF``).  Today is Wednesday 21.10.2026.

The numbers by hand (BEFORE the first run).  October 2026: Mondays 5, 12, 19, 26; Wednesdays 7, 14, 21, 28; Fridays 2, 9, 16, 23, 30 = 4 + 4 + 5 = 13 lessons in the cell 01.10-31.10.
* A, 09:00 (before the lesson of 21.10 begins): the student comes for the lessons 21, 23, 26, 28, 30 = 5 of 13: 300 000 * 5 / 13 = 115 384.6, to the thousand = 115 000; he is charged from
  the day he joins, nothing is stored in ``billing_from``;  the cell 01.10 - 31.10 (the segment keeps the start of the cell; the part is in the sum).
* B, 13:00 (the lesson of 21.10 began at 10:00 and is closed): the lessons 23, 26, 28, 30 = 4 of 13: 300 000 * 4 / 13 = 92 307.7, to the thousand = 92 000; ``billing_from`` = 23.10;
  the same cell.
* C, 09:00 with «оплачено до 25.10»: the first day to pay for is 26.10: the lessons 26, 28, 30 = 3 of 13: 300 000 * 3 / 13 = 69 230.8, to the thousand = 69 000; the same cell."""
import json

from tests.import_q_helpers import answer_with, put_answer, required_rows
from datetime import date, datetime
from io import BytesIO

from openpyxl import Workbook

from src.models.auth import GroupAttendance, MembershipOpeningBalance, Student, StudentGroup

from tests.money1b_helpers import MWF, account, add, clock_at, fresh_student, set_schedule
from tests.pg_world import give_group_price, make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import fixed_today, owner, settings_block  # noqa: F401  (fixtures)

pytestmark = needs_pg
D = date
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TODAY = D(2026, 10, 21)
OCT_LESSONS = [D(2026, 10, d) for d in (2, 5, 7, 9, 12, 14, 16, 19)]          # held before today (Mon / Wed / Fri)


def import_file(w, rows):
    wb = Workbook()
    wb.remove(wb.active)
    g = wb.create_sheet("Группы")
    g.append(["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"])           # no row: the group exists
    s = wb.create_sheet("Ученики")
    s.append(["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"])
    for row in rows:
        s.append(row)
    out = BytesIO()
    wb.save(out)
    c, files = owner(w), {"file": ("import.xlsx", out.getvalue(), MIME)}
    decisions = {"plan_token": "", "answers": {}}
    rule = answer_with("student", "add")
    for _round in range(3):      # a namesake in the centre (a student who left and comes back): the answer «yes, it is he» to every row of the list, the way a screen repeats the preview
        body = c.post("/api/v1/auth/org/import/preview", files=files, data={"decisions": json.dumps(decisions)}).json()
        decisions["plan_token"] = body["plan_token"]
        for e in required_rows(body):
            put_answer(decisions, e["row"], key=e["row_key"], **rule(e))
    r = c.post("/api/v1/auth/org/import/commit", files=files, data={"decisions": json.dumps(decisions)})
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["counts"]["students_enrolled"] == len(rows), r.text
    return r.json()


def stay_of(w, last_name):
    w.db.expire_all()
    student = w.db.query(Student).filter_by(org_id=w.org.id, last_name=last_name).one()
    (m,) = w.db.query(StudentGroup).filter_by(student_id=student.id, group_id=w.group.id).all()
    return m, m.periods[-1]


def first_period(w, m):
    ledger = account(w, m.id, TODAY)
    (seg,) = [x for x in ledger.segments if x.kind == "period"]
    return (seg.period_start, seg.period_end, seg.amount)


def the_world(w, fixed_today):
    fixed_today(TODAY)
    settings_block(w, accounting_start_date="2026-09-01", billing_anchor="fixed_day", billing_day=1)
    give_group_price(w.db, w.group, 300_000, valid_from=D(2026, 1, 1))
    set_schedule(w, MWF)
    for day in OCT_LESSONS:          # the lessons of the month that are over: the group has a history
        lid = {1: "mon", 3: "wed", 5: "fri"}[day.isoweekday()]
        w.db.add(GroupAttendance(org_id=w.org.id, group_id=w.group.id, lesson_date=day.isoformat(), lesson_id=lid, status="completed",
                                 records={str(s.id): "present" for s in w.students}, roster_snapshot=[{"student_id": str(s.id)} for s in w.students]))
    w.db.commit()


def test_a_before_the_lesson_of_today_the_import_and_the_adding_by_hand_charge_the_same(world, fixed_today):
    w = world
    the_world(w, fixed_today)
    by_hand = fresh_student(w, "РучнойА")
    with clock_at("09:00"):
        import_file(w, [["Импортов", "ИмпортА", 9, None, w.group.name]])
    add(w, by_hand, at="09:00")
    mi, pi = stay_of(w, "Импортов")
    w.db.expire_all()
    mh = w.db.query(StudentGroup).filter_by(student_id=by_hand.id, group_id=w.group.id).one()
    ph = mh.periods[-1]
    assert pi.billing_from == ph.billing_from is None                                      # he is charged from the day he joins
    assert (pi.joined_at.date(), ph.joined_at.date()) == (TODAY, TODAY)
    assert first_period(w, mi) == first_period(w, mh) == (D(2026, 10, 1), D(2026, 10, 31), 115_000)


def test_b_after_the_lesson_of_today_is_closed_both_pay_from_the_next_lesson(world, fixed_today):
    w = world
    the_world(w, fixed_today)
    w.db.add(GroupAttendance(org_id=w.org.id, group_id=w.group.id, lesson_date="2026-10-21", lesson_id="wed", status="completed",
                             records={str(s.id): "present" for s in w.students}, roster_snapshot=[{"student_id": str(s.id)} for s in w.students]))
    w.db.commit()
    by_hand = fresh_student(w, "РучнойБ")
    with clock_at("13:00"):
        import_file(w, [["Импортов", "ИмпортБ", 9, None, w.group.name]])
    add(w, by_hand, at="13:00")
    mi, pi = stay_of(w, "Импортов")
    w.db.expire_all()
    mh = w.db.query(StudentGroup).filter_by(student_id=by_hand.id, group_id=w.group.id).one()
    ph = mh.periods[-1]
    assert pi.billing_from == ph.billing_from == D(2026, 10, 23)
    assert first_period(w, mi) == first_period(w, mh) == (D(2026, 10, 1), D(2026, 10, 31), 92_000)


def test_c_a_student_with_paid_until_is_charged_the_same_as_one_added_by_hand_with_the_same_opening(world, fixed_today):
    w = world
    the_world(w, fixed_today)
    by_hand = fresh_student(w, "РучнойВ")
    with clock_at("09:00"):
        import_file(w, [["Импортов", "ИмпортВ", 9, None, w.group.name, None, D(2026, 10, 25)]])
    add(w, by_hand, at="09:00", opening_balance={"paid_until": "2026-10-25"})
    mi, pi = stay_of(w, "Импортов")
    w.db.expire_all()
    mh = w.db.query(StudentGroup).filter_by(student_id=by_hand.id, group_id=w.group.id).one()
    ph = mh.periods[-1]
    assert pi.billing_from == ph.billing_from
    openings = {o.membership_id: o for o in w.db.query(MembershipOpeningBalance).filter(MembershipOpeningBalance.membership_id.in_([mi.id, mh.id]), MembershipOpeningBalance.voided_at.is_(None))}
    assert (openings[mi.id].paid_until, openings[mi.id].source) == (D(2026, 10, 25), "import") and openings[mh.id].paid_until == D(2026, 10, 25)
    assert first_period(w, mi) == first_period(w, mh) == (D(2026, 10, 1), D(2026, 10, 31), 69_000)

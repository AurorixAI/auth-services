"""ALGO-80 step 4 x the money of the SECOND group (LESSONS 156, 157): a student the import adds to a second group (``add``) is charged EXACTLY like one added there by hand in the same minute, in the three modes of
payment, and the money of his first group is not touched.

The world: the price of the second group 300 000 a month, it meets Monday / Wednesday / Friday at 10:00 (``MWF``); today is Wednesday 21.10.2026, the moment 09:00 (before the lesson of the day).  October 2026:
Mondays 5, 12, 19, 26; Wednesdays 7, 14, 21, 28; Fridays 2, 9, 16, 23, 30 = 4 + 4 + 5 = 13 lessons.
The numbers by hand (BEFORE the first run):
* «Общий месяц» (a calendar month from the 1st): he comes for the lessons 21, 23, 26, 28, 30 = 5 of 13: 300 000 * 5 / 13 = 115 384.6, to the thousand = 115 000; the cell 01.10 - 31.10; nothing in ``billing_from``.
* «Личный период» (the month runs from the day he joins): the period 21.10 - 20.11 (a full month), charged whole: 300 000.
* «Пакеты уроков» (12 lessons a package): one lesson = 300 000 / 12 = 25 000; after the lessons of 21.10 and 23.10 are held: 2 * 25 000 = 50 000.
The money of the first group: the paid month, the stay and the sum due of it are the same before and after (the second group is another stay: nothing is moved, nothing is carried)."""
import json
from datetime import date
from io import BytesIO

import pytest
from openpyxl import Workbook

from src.models.auth import GroupAttendance, Student, StudentGroup

from tests.import_book_cache import same_file
from tests.import_q_helpers import answer_with, empty, put_answer, required_rows
from tests.money1b_helpers import MWF, account, add, clock_at, set_schedule
from tests.pg_world import give_group_price, make_group, make_student, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import fixed_today, owner, settings_block  # noqa: F401  (fixtures)

pytestmark = needs_pg
D = date
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
API = "/api/v1/auth"
TODAY = D(2026, 10, 21)
OCT_LESSONS = [D(2026, 10, d) for d in (2, 5, 7, 9, 12, 14, 16, 19)]
MODES = {
    "common_month": {"period_mode": "calendar", "billing_anchor": "fixed_day", "billing_day": 1},
    "personal_period": {"period_mode": "calendar", "billing_anchor": "payment_date"},
    "packages": {"period_mode": "lessons", "lessons_per_payment": 12},
}


@same_file
def book(rows):
    wb = Workbook()
    wb.remove(wb.active)
    wb.create_sheet("Группы").append(["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"])
    s = wb.create_sheet("Ученики")
    s.append(["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"])
    for row in rows:
        s.append(row)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def import_all(w, rows):
    """The file through the preview, the answer «yes, add him to the group of the file» to every row of the list (rule 1 + rule 5), the write."""
    data = book(rows)
    c = owner(w)
    files = {"file": ("import.xlsx", data, MIME)}
    decisions = empty()
    for _round in range(3):
        body = c.post(f"{API}/org/import/preview", files=files, data={"decisions": json.dumps(decisions)}).json()
        decisions["plan_token"] = body["plan_token"]
        for e in required_rows(body):
            assert e["view"] == "short"
            put_answer(decisions, e["row"], key=e["row_key"], second_group=e["second"]["options"][0]["key"])
    assert not required_rows(body)
    r = c.post(f"{API}/org/import/commit", files=files, data={"decisions": json.dumps(decisions)})
    assert r.status_code == 200 and r.json()["ok"] is True, r.text
    return r.json()


def the_world(w, fixed_today, mode):
    fixed_today(TODAY)
    settings_block(w, accounting_start_date="2026-09-01", **MODES[mode])
    give_group_price(w.db, w.group, 300_000, valid_from=D(2026, 1, 1))
    set_schedule(w, MWF)
    second = make_group(w.db, w.org, w.teacher, "Вторая группа")
    w.db.commit()
    give_group_price(w.db, second, 300_000, valid_from=D(2026, 1, 1))
    set_schedule(w, MWF, group=second)
    for day in OCT_LESSONS:
        lid = {1: "mon", 3: "wed", 5: "fri"}[day.isoweekday()]
        w.db.add(GroupAttendance(org_id=w.org.id, group_id=second.id, lesson_date=day.isoformat(), lesson_id=lid, status="completed", records={}, roster_snapshot=[]))
    imported = make_student(w.db, w.org, w.group, "Икс", "Импортов")
    by_hand = make_student(w.db, w.org, w.group, "Игрек", "Ручной")
    imported.student_phone, by_hand.student_phone = "+998 90 123 45 67", "+998 90 765 43 21"
    w.db.commit()
    return second, imported, by_hand


def membership(w, student, group):
    w.db.expire_all()
    return w.db.query(StudentGroup).filter_by(student_id=student.id, group_id=group.id).one()


def segments(w, m, today=TODAY):
    """Every segment of the account of a stay, as it is: ``(kind, start, end, amount)``."""
    return [(x.kind, x.period_start, x.period_end, x.amount) for x in account(w, m.id, today).segments]


def both_ways(w, fixed_today, mode):
    """Import the second group of one student and add the other by hand, the same minute; returns the two memberships of the SECOND group and the money of the first group of both (before, after)."""
    second, imported, by_hand = the_world(w, fixed_today, mode)
    first_before = {s.id: (membership(w, s, w.group).id, segments(w, membership(w, s, w.group))) for s in (imported, by_hand)}
    with clock_at("09:00"):
        import_all(w, [["Импортов", "Икс", 9, "90 123 45 67", second.name]])
    add(w, by_hand, mode="add", group=second, at="09:00")
    mi, mh = membership(w, imported, second), membership(w, by_hand, second)
    first_after = {s.id: (membership(w, s, w.group).id, segments(w, membership(w, s, w.group))) for s in (imported, by_hand)}
    assert first_after == first_before                      # the first group: the same stay, the same period, the same sum
    return second, imported, by_hand, mi, mh


def test_a_common_month_the_second_group_is_charged_as_by_hand(world, fixed_today):
    w = world
    second, imported, by_hand, mi, mh = both_ways(w, fixed_today, "common_month")
    assert mi.periods[-1].billing_from == mh.periods[-1].billing_from is None
    assert segments(w, mi) == segments(w, mh) == [("period", D(2026, 10, 1), D(2026, 10, 31), 115_000)], segments(w, mi)
    w.db.expire_all()
    assert w.db.get(Student, imported.id).group_id == w.group.id          # the main group stays the first one


def test_b_personal_period_the_second_group_is_charged_as_by_hand(world, fixed_today):
    w = world
    second, imported, by_hand, mi, mh = both_ways(w, fixed_today, "personal_period")
    assert mi.periods[-1].billing_from == mh.periods[-1].billing_from
    assert segments(w, mi) == segments(w, mh) == [("period", D(2026, 10, 21), D(2026, 11, 20), 300_000)], segments(w, mi)


def test_c_packages_the_second_group_is_charged_as_by_hand(world, fixed_today):
    w = world
    second, imported, by_hand, mi, mh = both_ways(w, fixed_today, "packages")
    assert mi.periods[-1].billing_from == mh.periods[-1].billing_from
    for day in (D(2026, 10, 21), D(2026, 10, 23)):      # two lessons of the package are held, both students were there
        w.db.add(GroupAttendance(org_id=w.org.id, group_id=second.id, lesson_date=day.isoformat(), lesson_id={3: "wed", 5: "fri"}[day.isoweekday()], status="completed",
                                 records={str(x.id): "present" for x in (imported, by_hand)}, roster_snapshot=[{"student_id": str(x.id)} for x in (imported, by_hand)]))
    w.db.commit()
    assert segments(w, mi, D(2026, 10, 23)) == segments(w, mh, D(2026, 10, 23)) and sum(seg[3] for seg in segments(w, mi, D(2026, 10, 23))) == 50_000, segments(w, mi, D(2026, 10, 23))


# ------------------------------------------------------------------------------------------------------------------ the return of a student who left today (16.5, 20.5 з)
# The world of ``test_money2_transfer_a_pg``: three groups with a lesson every day, calendar months from the 1st, 300 000 / 400 000 / 500 000 a month; today Friday 20.11.2026, 12:00 (the lesson of 10:00 is over).
from tests.test_money2_transfer_a_pg import groups3, snap  # noqa: E402
from tests.test_payments_service_pg import pay  # noqa: E402
from tests.test_pay2_api_pg import membership as membership_of, stay  # noqa: E402

TODAY2 = D(2026, 11, 20)


def run_import(w, rows, rule):
    """The file, the answers of the rows of the list by ``rule`` (``answer_with``), the write; returns ``(preview with the answers, the write)``."""
    data = book(rows)
    c = owner(w)
    files = {"file": ("import.xlsx", data, MIME)}
    decisions = empty()
    for _round in range(4):
        body = c.post(f"{API}/org/import/preview", files=files, data={"decisions": json.dumps(decisions)}).json()
        decisions["plan_token"] = body["plan_token"]
        for e in required_rows(body):
            put_answer(decisions, e["row"], key=e["row_key"], **rule(e))
    r = c.post(f"{API}/org/import/commit", files=files, data={"decisions": json.dumps(decisions)})
    assert r.status_code == 200 and r.json()["ok"] is True, r.text
    return body, r.json()


def two_students_of_a(w, fixed_today):
    a, b, c = groups3(w, fixed_today, TODAY2)
    s0, s1 = w.students[0], w.students[1]
    s0.student_phone, s1.student_phone = "+998 90 123 45 67", "+998 90 765 43 21"
    w.db.commit()
    for s in (s0, s1):
        stay(w, membership_of(w, s, a), D(2026, 11, 2))
        pay(w, s, a, amount=300_000)
    return a, b, c, s0, s1


def leave(w, group, student, settle=None):
    r = owner(w).post(f"{API}/org/groups/{group.id}/students/{student.id}/leave", json={"settle": settle} if settle else {})
    assert r.status_code == 200, r.text


def test_r1_left_today_and_back_by_file_is_the_leave_cancelled_like_the_manual_return(world, fixed_today):
    """He left today and nothing was done with his money after it: the return cancels the leaving (``leave_undo``).  The file says so in the line of the row; the statement after the file equals the one after the
    manual adding of the other student, the same minute.  By hand: paid 300 000 for November (the calendar month 01.11-30.11, the stay since 02.11) - the return changes nothing: the same statement as before he left."""
    w = world
    a, b, c, s0, s1 = two_students_of_a(w, fixed_today)
    before = (snap(w, s0, a), snap(w, s1, a))
    leave(w, a, s0)
    leave(w, a, s1)
    assert snap(w, s0, a) != before[0]
    pv, cm = run_import(w, [[s0.last_name, s0.first_name, 9, "90 123 45 67", a.name]], answer_with())
    add(w, s1, group=a, mode="add")
    assert [i["message"] for i in pv["issues"] if i["code"] == "RETURN_TO_GROUP"] == ["ушёл из группы сегодня — уход отменим, вернётся как был"] and required_rows(pv) == []
    assert snap(w, s0, a) == snap(w, s1, a) == before[0] == before[1]


def test_r2_a_refund_after_the_leaving_keeps_the_leave_and_the_file_returns_him_as_the_manual_adding_does(world, fixed_today):
    """He left today and the advance was REFUNDED: the leaving is not cancelled, he is enrolled in the ordinary way.  The line of the row says so; the result equals the manual adding of the other student in the same state.
    By hand: 300 000 paid for November, the refund of the unused part at the leaving; the new stay starts from the next lesson (21.11, a lesson every day): 10 days of 30 = 300 000 * 10 / 30 = 100 000 for 21-30.11."""
    w = world
    a, b, c, s0, s1 = two_students_of_a(w, fixed_today)
    for s in (s0, s1):
        leave(w, a, s, [{"membership_id": str(membership_of(w, s, a).id), "action": "refund", "method": "cash"}])
    pv, cm = run_import(w, [[s0.last_name, s0.first_name, 9, "90 123 45 67", a.name]], answer_with())
    add(w, s1, group=a, mode="add")
    assert [i["message"] for i in pv["issues"] if i["code"] == "RETURN_TO_GROUP"] == [
        "ушёл из группы сегодня, но уход не отменяется (после ухода был возврат аванса, прощение долга или перевод) — оплата с ближайшего занятия"]
    assert snap(w, s0, a) == snap(w, s1, a)
    m = membership_of(w, s0, a)
    assert [(p.billing_from) for p in m.periods][-1] == D(2026, 11, 21) == [(p.billing_from) for p in membership_of(w, s1, a).periods][-1]      # pays from the next lesson


def test_r3_moved_out_of_the_group_today_is_a_short_row_with_its_own_words_and_adding_again_is_the_manual_add(world, fixed_today):
    """He was MOVED from A to B today; the file puts him in A again (his phone is there): rule 1 + rule 5, a short row «Он уже ходит в «B». Сегодня его перевели из «A» в «B». Добавить и в «A»?».  «Да» = the adding by hand
    (mode add) of the other student in the same state: both are in A and B now."""
    w = world
    a, b, c, s0, s1 = two_students_of_a(w, fixed_today)
    for s in (s0, s1):
        add(w, s, group=b, mode="transfer", from_group_id=str(a.id))
    body = owner(w).post(f"{API}/org/import/preview", files={"file": ("import.xlsx", book([[s0.last_name, s0.first_name, 9, "90 123 45 67", a.name]]), MIME)}).json()
    (e,) = body["review"]
    assert e["view"] == "short" and e["second"]["question"] == f"Он уже ходит в «{b.name}». Сегодня его перевели из «{a.name}» в «{b.name}». Добавить и в «{a.name}»?" and [o["key"].split(":")[0] for o in e["second"]["options"]] == ["add", "skip"]
    run_import(w, [[s0.last_name, s0.first_name, 9, "90 123 45 67", a.name]], answer_with(second="add"))
    add(w, s1, group=a, mode="add")
    assert membership_of(w, s0, a).is_active and membership_of(w, s0, b).is_active and snap(w, s0, a) == snap(w, s1, a) and snap(w, s0, b) == snap(w, s1, b)
    pv, cm = run_import(w, [[s0.last_name, s0.first_name, 9, "90 123 45 67", c.name]], answer_with(second="skip"))      # another group of the file: the ordinary second group
    assert [s["code"] for s in cm["skipped"]] == ["SECOND_GROUP_DECLINED"]


def test_r3_the_same_for_a_student_whose_name_alone_is_known(world, fixed_today):
    """No phone in the file: «is it he?» first, then the second choice of the same row with the same words about the transfer of today."""
    w = world
    a, b, c, s0, s1 = two_students_of_a(w, fixed_today)
    add(w, s0, group=b, mode="transfer", from_group_id=str(a.id))
    s0.student_phone = None
    w.db.commit()
    data = book([[s0.last_name, s0.first_name, 9, None, a.name]])
    first = owner(w).post(f"{API}/org/import/preview", files={"file": ("import.xlsx", data, MIME)}).json()
    d = put_answer(empty(), 2, key=first["review"][0]["row_key"], who=f"student:{s0.id}")      # the key of the row on the list the person answered on
    body = owner(w).post(f"{API}/org/import/preview", files={"file": ("import.xlsx", data, MIME)}, data={"decisions": json.dumps(d)}).json()
    (e,) = body["review"]
    assert e["view"] == "compare" and e["second"]["question"] == f"Он уже ходит в «{b.name}». Сегодня его перевели из «{a.name}» в «{b.name}». Добавить и в «{a.name}»?"


# ------------------------------------------------------------------------------------------------------------------ 41.2: «Добавить всех N» of the second step is the same adding as the answer of the row
def import_by_actions(w, rows):
    """The file without phones: the row is a comparison row; the person presses the actions of the preview - «Это они», then «Добавить всех N» - and writes."""
    data = book(rows)
    c = owner(w)
    files = {"file": ("import.xlsx", data, MIME)}
    decisions = empty()
    for label in ("Это они", "Добавить всех 1"):
        body = c.post(f"{API}/org/import/preview", files=files, data={"decisions": json.dumps(decisions)}).json()
        decisions["plan_token"] = body["plan_token"]
        (sit,) = body["situations"]
        action = next(a for a in sit["actions"] if a["label"] == label)
        for row, ans in action["answers"].items():
            put_answer(decisions, int(row), **{k: v for k, v in ans.items() if v is not None})
    body = c.post(f"{API}/org/import/preview", files=files, data={"decisions": json.dumps(decisions)}).json()
    assert not required_rows(body)
    r = c.post(f"{API}/org/import/commit", files=files, data={"decisions": json.dumps({**decisions, "plan_token": body["plan_token"]})})
    assert r.status_code == 200 and r.json()["ok"] is True, r.text


@pytest.mark.parametrize("mode,expected", [("common_month", [("period", D(2026, 10, 1), D(2026, 10, 31), 115_000)]), ("personal_period", [("period", D(2026, 10, 21), D(2026, 11, 20), 300_000)])])
def test_d_the_mass_add_of_the_second_step_is_charged_as_by_hand(world, fixed_today, mode, expected):
    w = world
    second, imported, by_hand = the_world(w, fixed_today, mode)
    imported.student_phone = by_hand.student_phone = None      # no phones: the row of the file is only like the student, the person says «Это они» and «Добавить всех»
    w.db.commit()
    before = segments(w, membership(w, imported, w.group))
    with clock_at("09:00"):
        import_by_actions(w, [["Импортов", "Икс", 9, None, second.name]])
    add(w, by_hand, mode="add", group=second, at="09:00")
    mi, mh = membership(w, imported, second), membership(w, by_hand, second)
    assert segments(w, mi) == segments(w, mh) == expected and mi.periods[-1].billing_from == mh.periods[-1].billing_from
    assert segments(w, membership(w, imported, w.group)) == before

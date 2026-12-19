"""ALGO-78 - the import into a group that already exists (no row on the sheet «Группы»).

The matrix of the spec (section 5 + 8.7) row by row: the PREVIEW and the WRITE say the same (counters AND the pairs «row, code» of the skipped rows), the DATABASE holds
what they say (the active memberships), a group is found by ONE key (case, ё, no-break and repeated spaces), two ACTIVE groups with one key stop the file, a group with an
open lesson skips the row, a row error never names a class of an exception.  The money of the entry (the same start of the payment as an adding by hand) is in
``test_import_existing_group_money_pg.py``."""
from datetime import date, datetime

import pytest
from openpyxl import Workbook
from io import BytesIO
from sqlalchemy import event

from src.auth import import_ops
from src.models.auth import Group, GroupAttendance, MembershipOpeningBalance, Student, StudentGroup

from tests.import_book_cache import same_file
from tests.import_q_helpers import answer_with, both_q

from tests.ops_helpers import (  # noqa: F401  (fixtures)
    build_d0, clock, client, needs_pg, new_group, new_student, pg_session,
)

pytestmark = needs_pg
IMP = "/api/v1/auth/org/import"
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
GH = ["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"]
SH = ["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"]


@pytest.fixture
def w(pg_session, clock):
    clock.set("2026-10-21 14:00")
    world = build_d0(pg_session)
    arch = new_group(pg_session, world.org, world.ids, "G5v", "5-В", None, [], class_level=5)
    arch.status = "archived"
    pg_session.commit()
    return world


@same_file
def book(groups, students):
    wb = Workbook()
    wb.remove(wb.active)
    g = wb.create_sheet("Группы")
    g.append(GH)
    for row in groups:
        g.append(row)
    s = wb.create_sheet("Ученики")
    s.append(SH)
    for row in students:
        s.append(row + [None] * (len(SH) - len(row)))
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def post(w, kind, data, who="admin"):
    return client(w, who).post(f"{IMP}/{kind}", files={"file": ("import.xlsx", data, MIME)})


def active_memberships(w):
    w.db.expire_all()
    return w.db.query(StudentGroup).join(Group, Group.id == StudentGroup.group_id).filter(Group.org_id == w.org.id, StudentGroup.is_active.is_(True)).count()


def pairs(items):
    return sorted((s["row"], s["code"]) for s in items)


def both(w, data, who="admin"):
    """Preview, then write the SAME file: the two must say the same thing (counters and the pairs «row, code»), and the new active memberships of the database
    are exactly the students the write reports as enrolled.  Returns ``(preview, commit)`` as JSON."""
    before = active_memberships(w)
    pv = post(w, "preview", data, who)
    assert pv.status_code == 200, pv.text
    assert active_memberships(w) == before                                    # a preview writes nothing
    token = {"plan_token": pv.json()["plan_token"], "answers": {}, "overrides": {}}      # what the screen sends: the token of the preview it showed (21.7: no token stops a plan with «counted as the same»)
    cm = client(w, who).post(f"{IMP}/commit", files={"file": ("import.xlsx", data, MIME)}, data={"decisions": __import__("json").dumps(token)})
    assert cm.status_code == 200, cm.text
    pv, cm = pv.json(), cm.json()
    assert pv["ok"] is True and cm["ok"] is True, (pv, cm)
    for field in ("students_new", "students_enrolled", "students_skipped", "students_unchanged", "openings"):
        assert pv["counts"][field] == cm["counts"][field], (field, pv["counts"], cm["counts"])
    assert pairs(pv["skipped"]) == pairs(cm["skipped"])
    for answer in (pv, cm):      # 9.8: every row with data is exactly one of: written, already there, skipped
        c = answer["counts"]
        assert c["students_total"] == c["students_enrolled"] + c["students_unchanged"] + c["students_skipped"], c
    assert pv["counts"]["students_total"] == cm["counts"]["students_total"]
    assert active_memberships(w) == before + cm["counts"]["students_enrolled"]
    return pv, cm


def in_group(w, last, group):
    w.db.expire_all()
    student = w.db.query(Student).filter_by(org_id=w.org.id, last_name=last).first()
    if student is None:
        return None
    return w.db.query(StudentGroup).filter_by(student_id=student.id, group_id=group.id, is_active=True).count()


# ------------------------------------------------------------------------------------------------------------------ the matrix (spec 5)
def test_m1_new_student_into_an_active_group_without_a_row_on_the_sheet(w):
    """Row 1: the file has no sheet of groups at all; 7-Б exists -> the student is created and is in it (this used to be «добавлено 0 / KeyError»)."""
    pv, cm = both(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б"]]))
    assert pv["counts"]["students_enrolled"] == 1 and pv["counts"]["students_new"] == 1 and pv["skipped"] == []
    assert in_group(w, "Новиков", w.G2) == 1
    assert [s["message"] for s in cm["skipped"]] == []


def test_m2_new_student_with_an_opening_balance_into_an_existing_group(w):
    """Row 2: the opening balance of a new student goes in through the same row (money on): +1 opening in the preview, the row of the opening is written with source import."""
    pv, cm = both(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б", None, date(2026, 10, 31)]]), who="owner")
    assert pv["counts"]["openings"] == 1 and cm["counts"]["openings"] == 1
    w.db.expire_all()
    (o,) = w.db.query(MembershipOpeningBalance).filter_by(org_id=w.org.id, voided_at=None).all()
    assert (o.paid_until, o.source) == (date(2026, 10, 31), "import") and w.db.get(StudentGroup, o.membership_id).group_id == w.G2.id


def test_m3_a_student_of_the_centre_without_a_group_is_enrolled_and_gets_no_opening(w):
    """Row 3: he exists (no group) -> enrolled, the opening is NOT written (the warning says so, as before)."""
    new_student(w.db, w.org, w.ids, "free", "Свободов", "Фарид", None, status="new")
    w.db.commit()
    pv, cm, _ = both_q(w, book([], [["Свободов", "Фарид", 9, None, "7-Б", None, date(2026, 10, 31)]]), answer_with("student", "add"), who="owner")      # no phone on either side: the row of the list «Это он или новый?» (rule 4), the answer «yes»
    assert pv["counts"]["students_enrolled"] == 1 and pv["counts"]["students_new"] == 0 and pv["counts"]["openings"] == 0
    assert any(i["message"] == "В файле у него указаны оплата или долг — для уже существующего ученика они не запишутся. Внесите в его карточке" for i in pv["issues"])
    assert in_group(w, "Свободов", w.G2) == 1
    w.db.expire_all()
    assert w.db.query(MembershipOpeningBalance).filter_by(org_id=w.org.id).count() == 0


def test_m4_already_in_this_group(w):
    pv, cm = both(w, book([], [[w.s4.last_name, w.s4.first_name, 7, None, "7-Б"]]))
    assert pairs(cm["skipped"]) == [(2, "ALREADY_IN_GROUP")] and cm["counts"]["students_unchanged"] == 1 and cm["counts"]["students_enrolled"] == 0


def test_m5_in_another_group(w):
    """Row 5: the name and the phone are his - rule 1 and rule 5: a row of the list «Добавить и в эту группу?»; the answer «no» is SECOND_GROUP_DECLINED (a transfer is never made by a file)."""
    pv, cm, _ = both_q(w, book([], [[w.s6.last_name, w.s6.first_name, 8, w.s6.student_phone, "7-Б"]]), answer_with(second="skip"))
    assert pairs(cm["skipped"]) == [(2, "SECOND_GROUP_DECLINED")]
    w.db.expire_all()
    rows = w.db.query(StudentGroup).filter_by(student_id=w.s6.id, is_active=True).all()
    assert [r.group_id for r in rows] == [w.G3.id]                                                                  # Азиз stays in 8-В, 7-Б got nobody new


def test_m6_no_seats_left(w):
    pv, cm = both(w, book([], [["Лишний", "Ученик", 9, None, "9-А"]]))
    assert pairs(cm["skipped"]) == [(2, "GROUP_FULL")] and in_group(w, "Лишний", w.G1) is None                      # nobody was created behind a refusal


def test_m7_archived_group(w):
    pv, cm = both(w, book([], [["Архивов", "Ученик", 5, None, "5-В"]]))
    assert pairs(cm["skipped"]) == [(2, "GROUP_ARCHIVED")] and in_group(w, "Архивов", w.G1) is None


def test_m8_a_group_that_does_not_exist_stops_the_file(w):
    before = w.db.query(Student).filter_by(org_id=w.org.id).count()
    for kind in ("preview", "commit"):
        out = post(w, kind, book([], [["Никто", "Ученик", 7, None, "Нет такой"], ["Новиков", "Ильдар", 7, None, "7-Б"]])).json()
        assert out["ok"] is False and [(i["sheet"], i["row"], i["field"]) for i in out["issues"]] == [("Ученики", 2, "Группа")]
    assert w.db.query(Student).filter_by(org_id=w.org.id).count() == before


def test_m9_two_active_groups_with_one_name_stop_the_file_on_both_sheets(w):
    """Row «две активные с одним именем»: with and without the row of the sheet; the text names the way out."""
    new_group(w.db, w.org, w.ids, "dup1", "Дубль", w.A, [])
    new_group(w.db, w.org, w.ids, "dup2", "дубль ", w.A, [])
    w.db.commit()
    expected = "В центре несколько активных групп с названием «Дубль». Переименуйте одну из них или отправьте лишнюю в архив."
    for kind in ("preview", "commit"):
        out = post(w, kind, book([], [["Новиков", "Ильдар", 7, None, "Дубль"]])).json()
        assert out["ok"] is False and [(i["sheet"], i["row"], i["field"], i["message"]) for i in out["issues"]] == [("Ученики", 2, "Группа", expected)]
        out = post(w, kind, book([["Дубль", 7, None, None]], [["Новиков", "Ильдар", 7, None, "Дубль"]])).json()
        assert out["ok"] is False and sorted((i["sheet"], i["row"]) for i in out["issues"]) == [("Группы", 2), ("Ученики", 2)]
        assert all(i["message"] == expected for i in out["issues"])
    assert in_group(w, "Новиков", w.G2) is None and w.db.query(Student).filter_by(org_id=w.org.id, last_name="Новиков").count() == 0


def test_m10_an_active_and_an_archived_group_with_one_name_the_active_one_is_taken(w):
    old = new_group(w.db, w.org, w.ids, "old", "Двойник", w.A, [], created=datetime(2026, 1, 1))
    old.status = "archived"
    live = new_group(w.db, w.org, w.ids, "live", "Двойник", w.A, [])
    w.db.commit()
    both(w, book([["Двойник", 7, None, None]], [["Новиков", "Ильдар", 7, None, "Двойник"]]))
    assert in_group(w, "Новиков", live) == 1 and in_group(w, "Новиков", old) == 0


def test_m11_one_file_a_group_to_create_and_a_group_that_exists(w):
    pv, cm = both(w, book([["6-Д", 6, None, None]], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Шестов", "Тимур", 6, None, "6-Д"]]))
    assert pv["counts"]["students_enrolled"] == 2 and pv["counts"]["groups_new"] == 1 and len(cm["created_groups"]) == 1
    created = w.db.get(Group, cm["created_groups"][0]["id"])
    assert in_group(w, "Новиков", w.G2) == 1 and in_group(w, "Шестов", created) == 1 and in_group(w, "Шестов", w.G2) == 0


def test_m12_regression_the_group_is_named_on_the_sheet_and_exists(w):
    pv, cm = both(w, book([["7-Б", 7, None, None]], [["Новиков", "Ильдар", 7, None, "7-Б"]]))
    assert pv["counts"]["groups_existing"] == 1 and cm["created_groups"] == [] and in_group(w, "Новиков", w.G2) == 1


# ------------------------------------------------------------------------------------------------------------------ the names of groups (8.7 a, b)
def test_n1_case_and_repeated_spaces_name_one_group(w):
    base = new_group(w.db, w.org, w.ids, "ga", "Группа А", w.A, [])
    w.db.commit()
    groups_before = w.db.query(Group).filter_by(org_id=w.org.id).count()
    pv, cm = both(w, book([["группа а", 7, None, None]], [["Новиков", "Ильдар", 7, None, "ГРУППА  А"], ["Нбсп", "Ученик", 7, None, " группа а "]]))
    assert cm["created_groups"] == [] and w.db.query(Group).filter_by(org_id=w.org.id).count() == groups_before
    assert in_group(w, "Новиков", base) == 1 and in_group(w, "Нбсп", base) == 1


def test_n2_yo_is_ye(w):
    base = new_group(w.db, w.org, w.ids, "gs", "Счётная", w.A, [])
    w.db.commit()
    both(w, book([], [["Новиков", "Ильдар", 7, None, "Счетная"]]))
    assert in_group(w, "Новиков", base) == 1


def test_n3_a_group_created_by_the_file_keeps_its_name_with_the_edges_cut(w):
    pv, cm = both(w, book([["  Новая группа "]], [["Новиков", "Ильдар", 7, None, "новая  ГРУППА"]]))
    assert [g["name"] for g in cm["created_groups"]] == ["Новая группа"]


# ------------------------------------------------------------------------------------------------------------------ a lesson is open (8.5, 8.7 в)
def open_lesson(w, group, day="2026-10-21", lesson_id="lesson-open"):
    w.db.add(GroupAttendance(org_id=w.org.id, group_id=group.id, teacher_id=w.A.id, lesson_date=day, lesson_id=lesson_id, status="in_progress", records={},
                             roster_snapshot=[], started_at=datetime(2026, 10, 21, 9, 0)))
    w.db.commit()


def test_l1_a_group_with_an_open_lesson_skips_the_row_and_the_rest_of_the_file_is_written(w):
    open_lesson(w, w.G2)
    text = "В группе «7\u2011Б» идёт урок — загрузите файл после урока."
    pv, cm = both(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Восьмов", "Тимур", 8, None, "8-В"], [w.s4.last_name, w.s4.first_name, 7, None, "7-Б"],
                               [w.s6.last_name, w.s6.first_name, 8, w.s6.student_phone, "7-Б"]]))
    assert pairs(cm["skipped"]) == [(2, "LESSON_IN_PROGRESS"), (4, "ALREADY_IN_GROUP"), (5, "LESSON_IN_PROGRESS")]       # already in the group first, then the lesson; a student of another group is not asked about a group that takes nobody now (16.3 Б)
    assert [s["message"] for s in cm["skipped"] if s["code"] == "LESSON_IN_PROGRESS"] == [text, text]      # rows 2 and 5
    assert in_group(w, "Новиков", w.G2) is None and in_group(w, "Восьмов", w.G3) == 1
    assert cm["counts"]["students_enrolled"] == 1


def test_l2_a_lesson_of_the_group_that_is_not_in_the_file_changes_nothing(w):
    open_lesson(w, w.G1)
    both(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б"]]))
    assert in_group(w, "Новиков", w.G2) == 1


# ------------------------------------------------------------------------------------------------------------------ races between the plan and the write (8.8 a, b)
def test_r1_the_group_went_to_the_archive_between_the_plan_and_the_write(w, monkeypatch):
    real = import_ops.build_plan

    def plan_then_archive(*a, **k):
        plan = real(*a, **k)
        w.db.query(Group).filter_by(id=w.G2.id).update({"status": "archived"})
        w.db.commit()
        return plan

    monkeypatch.setattr(import_ops, "build_plan", plan_then_archive)
    out = post(w, "commit", book([], [["Новиков", "Ильдар", 7, None, "7-Б"]])).json()
    assert out["ok"] is True and pairs(out["skipped"]) == [(2, "GROUP_ARCHIVED")] and out["counts"]["students_enrolled"] == 0
    assert in_group(w, "Новиков", w.G2) is None


def test_r2_a_lesson_was_opened_between_the_plan_and_the_write(w, monkeypatch):
    real = import_ops.build_plan

    def plan_then_open(*a, **k):
        plan = real(*a, **k)
        open_lesson(w, w.G2)
        return plan

    monkeypatch.setattr(import_ops, "build_plan", plan_then_open)
    out = post(w, "commit", book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Восьмов", "Тимур", 8, None, "8-В"]])).json()
    assert out["ok"] is True and pairs(out["skipped"]) == [(2, "LESSON_IN_PROGRESS")] and out["counts"]["students_enrolled"] == 1
    assert out["skipped"][0]["message"] == "В группе «7\u2011Б» идёт урок — загрузите файл после урока."
    assert in_group(w, "Новиков", w.G2) is None and in_group(w, "Восьмов", w.G3) == 1


# ------------------------------------------------------------------------------------------------------------------ no silent failures (3.2, 3.4, 8.2)
def test_e1_a_row_error_never_names_a_class_of_an_exception(w, monkeypatch):
    from src.auth.service import AuthService

    def boom(self, *a, **k):
        raise KeyError("secret_column")

    monkeypatch.setattr(AuthService, "add_student_to_group", boom)
    out = post(w, "commit", book([], [["Новиков", "Ильдар", 7, None, "7-Б"]])).json()
    (skip,) = out["skipped"]
    assert skip["code"] == "ROW_ERROR" and skip["message"] == "Строку не удалось обработать: внутренняя ошибка"
    assert "Error" not in skip["message"] and "Exception" not in skip["message"] and "secret_column" not in skip["message"]


def test_e2_a_plan_row_without_a_group_stops_the_file_before_any_write(w, monkeypatch):
    real = import_ops.build_plan

    def plan_without_group(*a, **k):
        plan = real(*a, **k)
        plan.students[1]["group_id"] = None
        plan.students[1]["key"] = "no-such-key"
        return plan

    monkeypatch.setattr(import_ops, "build_plan", plan_without_group)
    groups_before = w.db.query(Group).filter_by(org_id=w.org.id).count()
    students_before = w.db.query(Student).filter_by(org_id=w.org.id).count()
    out = post(w, "commit", book([["6-Д", 6, None, None]], [["Шестов", "Тимур", 6, None, "6-Д"], ["Новиков", "Ильдар", 7, None, "7-Б"]])).json()
    assert out["ok"] is False and out["issues"][0]["message"] == "Импорт не выполнен: не удалось определить группу для строки\u00a03. Загрузите файл снова."
    w.db.expire_all()
    assert w.db.query(Group).filter_by(org_id=w.org.id).count() == groups_before and w.db.query(Student).filter_by(org_id=w.org.id).count() == students_before


# ------------------------------------------------------------------------------------------------------------------ intersections
def test_i1_without_the_right_to_money_the_opening_is_not_written_and_the_row_is(w):
    pv = post(w, "preview", book([], [["Новиков", "Ильдар", 7, None, "7-Б", None, date(2026, 10, 31)]])).json()
    cm = post(w, "commit", book([], [["Новиков", "Ильдар", 7, None, "7-Б", None, date(2026, 10, 31)]])).json()
    assert pv["counts"]["openings"] == cm["counts"]["openings"] == 0 and cm["counts"]["students_enrolled"] == 1
    for answer in (pv, cm):      # 12.7: ONE line for the file (no line per row), with the way out
        lines = [i for i in answer["issues"] if i["code"] == "OPENINGS_IGNORED"]
        assert len(lines) == 1 and lines[0]["level"] == "warning"
        assert "у вас нет права на деньги" in lines[0]["message"] and "«Остатки на начало»" in lines[0]["message"]
    w.db.expire_all()
    assert in_group(w, "Новиков", w.G2) == 1 and w.db.query(MembershipOpeningBalance).filter_by(org_id=w.org.id).count() == 0


# ------------------------------------------------------------------------------------------------------------------ the budget of queries (256)
def counted(w, kind, data):
    statements = {"n": 0}

    def spy(conn, cursor, statement, *a):
        statements["n"] += 1

    engine = w.db.get_bind()
    event.listen(engine, "before_cursor_execute", spy)
    try:
        r = post(w, kind, data)
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    assert r.status_code == 200 and r.json()["ok"] is True, r.text
    return statements["n"], r.json()


def students_of(n, prefix, group):
    return [[f"{prefix}{i:03d}", "Ученик", 7, None, group] for i in range(n)]


def test_b1_the_number_of_queries_does_not_grow_with_the_rows_beyond_what_a_row_costs_already(w):
    """Preview: constant in the number of rows.  Write: the price of a row of an EXISTING group (no sheet row) is not above the price of a row of the same group named on the
    sheet (the old path) - the fix adds no query per row (10 and 50 rows compared)."""
    big = new_group(w.db, w.org, w.ids, "big", "Большая", w.A, [], max_students=100)
    other = new_group(w.db, w.org, w.ids, "big2", "Большая-2", w.A, [], max_students=100)
    w.db.commit()
    counted(w, "preview", book([], students_of(1, "Пре", "Большая")))                      # the first request of a process warms its caches: not measured
    p10, _ = counted(w, "preview", book([], students_of(10, "Пре", "Большая")))
    p50, _ = counted(w, "preview", book([], students_of(50, "Пре", "Большая")))
    assert p50 == p10, (p10, p50)
    c10, o10 = counted(w, "commit", book([], students_of(10, "Нов", "Большая")))
    c50, o50 = counted(w, "commit", book([], students_of(50, "Нов50", "Большая")))
    assert o10["counts"]["students_enrolled"] == 10 and o50["counts"]["students_enrolled"] == 50
    s10, _ = counted(w, "commit", book([["Большая-2", 7, None, None]], students_of(10, "Лис", "Большая-2")))
    s50, _ = counted(w, "commit", book([["Большая-2", 7, None, None]], students_of(50, "Лис50", "Большая-2")))
    per_row_new, per_row_sheet = (c50 - c10) / 40, (s50 - s10) / 40
    assert per_row_new <= per_row_sheet, (per_row_new, per_row_sheet)


# ------------------------------------------------------------------------------------------------------------------ the instruction of the template (3.5, 8.6)
def test_t1_the_instruction_says_that_a_group_may_already_exist_and_where_the_payment_starts():
    from src.auth import import_service as legacy

    text = " ".join(legacy.INSTRUCTION_PARAGRAPHS)
    assert "«Группа» — название из вкладки «Группы» или группы, которая уже есть в центре" in text
    assert "В группе с расписанием оплата ученика начинается с ближайшего занятия; оплаченное раньше или долг укажите в колонках «Оплачено до (дата)», «Долг, сум» и «Долг на дату»." in text
    for column in ("Оплачено до (дата)", "Долг, сум", "Долг на дату"):
        assert column in legacy.COLS_STUDENTS

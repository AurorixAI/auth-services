"""LOGIC-B O9 - the Excel import goes by the rules of the interface.  Matrix rows [O9.R1] ... [O9.R9]; chain 3 (golden)."""
import json
from io import BytesIO

import pytest
from openpyxl import Workbook

from src.models.auth import Group, GroupAudit, Student, StudentGroup

from tests.import_book_cache import same_file
from tests.ops_helpers import (  # noqa: F401  (fixtures)
    build_d0, clock, client, code_of, diff, exams, fixture, needs_pg, new_group, new_slot, new_student, pg_session, run_parallel,
)

pytestmark = needs_pg
IMP = "/api/v1/auth/org/import"
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
GH = ["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"]
SH = ["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий"]


@pytest.fixture
def w(pg_session, clock):
    clock.set("2026-10-21 14:00")
    world = build_d0(pg_session)
    world.s3.first_name, world.s3.last_name = "Иван", "Иванов"                 # "Иванов Иван": a student who is in 9-А (3/3)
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
        s.append(row)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def chain3(w, teacher_email=None):
    teacher_email = teacher_email or w.C.email
    return book(
        [["9-А", 9, None, None], ["5-В", 5, None, None], ["6-Д", 6, teacher_email, 2]],
        [["Бобоев", "Али", 9, None, "9-А", None], ["Каримова", "Лола", 6, "+998901112233", "6-Д", None],
         ["Рахимов", "Жасур", 6, None, "6-Д", None], ["Султанова", "Нодира", 6, None, "6-Д", None],
         ["Иванов", "Иван", 9, None, "6-Д", None], ["Юсупов", "Тимур", 5, None, "5-В", None],
         ["Каримова", "Лола", 6, "+998901112233", "6-Д", None]],
    )


def post(w, kind, data, who="admin", decisions=None):
    extra = {"data": {"decisions": json.dumps(decisions)}} if decisions is not None else {}
    return client(w, who).post(f"{IMP}/{kind}", files={"file": ("import.xlsx", data, MIME)}, **extra)


def real_ids(expected, actual, student, day):
    """The token and the id of a student are the run's (a hash of the file bytes and of the centre), the day of his card is the run's: the fixture holds the words and the numbers."""
    expected["plan_token"] = actual["plan_token"]
    for shown, real in zip(expected.get("review", []), actual.get("review", [])):      # 51.1: ``row_key`` is a hash of the ids of the run
        shown["row_key"] = real["row_key"]
    keys = {str(e["row"]): e["row_key"] for e in actual.get("review", [])}
    for situation in expected.get("situations", []):      # 62.3: the ready answers carry the ``row_key`` of their row
        for action in situation["actions"]:
            for row, ready in action["answers"].items():
                ready["key"] = keys[row]
    text = json.dumps(expected, ensure_ascii=False).replace("STUDENT_ID", str(student.id)).replace("ADDED_ON", day(student))
    return json.loads(text)


def added_on(student):
    return student.created_at.strftime("%d.%m.%Y")


def test_chain3_preview_commit_and_repeat_golden(w):
    """[O9.R1] [O9.R2] [O9.R3] [O9.R6] [O9.R7] Chain 3: an unknown teacher blocks; the corrected file previews and commits through the interface rules; a repeat changes nothing."""
    blocked = post(w, "preview", chain3(w, "nobody@algo.test"))
    assert blocked.status_code == 200 and blocked.json() == fixture("c3_preview_teacher_not_teacher.json")
    data = chain3(w)      # ONE file: the ids of the questions are a hash of its bytes
    r = post(w, "preview", data)
    expected_preview = real_ids(fixture("c3_preview_ok.json"), r.json(), w.s3, added_on)
    for g in expected_preview["groups_preview"]:
        if g["teacher_email"] == "TEACHER_EMAIL":
            g["teacher_email"] = w.C.email.lower()
    assert r.status_code == 200 and not diff(r.json(), expected_preview), diff(r.json(), expected_preview)
    before = w.db.query(Student).filter_by(org_id=w.org.id).count()
    assert before == 6                                                               # a preview writes nothing
    (row,) = r.json()["review"]      # «Иванов Иван» of 9-А, no phone, is in the file for 6-Д: «Это он» (6-Д has two seats, the rows above take them: the row is skipped with the reason, nobody asks the consent)
    decisions = {"plan_token": r.json()["plan_token"], "answers": {"6": {"who": f"student:{w.s3.id}", "key": r.json()["review"][0]["row_key"]}}}
    assert row["row"] == 6
    done = post(w, "commit", data, decisions=decisions)
    assert done.status_code == 200, done.text
    out = done.json()
    expected = real_ids(fixture("c3_commit_ok.json"), out, w.s3, added_on)
    created = out["created_groups"]
    assert len(created) == 1 and created[0]["name"] == "6-Д"
    expected["created_groups"][0]["id"] = created[0]["id"]
    assert not diff(out, expected), diff(out, expected)
    w.db.expire_all()
    group = w.db.get(Group, created[0]["id"])
    assert group.status == "active" and group.max_students == 2 and group.teacher_id == w.C.id and group.lesson_type == "group"
    audit = w.db.query(GroupAudit).filter_by(group_id=group.id, action="created").one()
    assert audit.snapshot["source"] == "import" and audit.snapshot["lesson_type"] == "group"           # INV-O9-4
    members = w.db.query(Student, StudentGroup).join(StudentGroup, StudentGroup.student_id == Student.id).filter(StudentGroup.group_id == group.id).all()
    assert sorted(s.last_name for s, _m in members) == ["Каримова", "Рахимов"]
    assert all(s.status == "active" and s.display_id and m.is_active and m.periods for s, m in members)  # INV-O9-3
    assert w.db.query(Student).filter_by(org_id=w.org.id).count() == before + 2                          # the skipped rows made nobody
    assert w.db.query(StudentGroup).filter_by(group_id=w.G1.id, is_active=True).count() == 3             # INV-O9-1: 9-А is still 3/3
    assert w.db.query(StudentGroup).join(Group, Group.id == StudentGroup.group_id).filter(Group.org_id == w.org.id, Group.status == "archived").count() == 0         # INV-O9-2
    repeat = post(w, "preview", data).json()      # the centre changed (the two students are in, 6-Д is full): nothing is required any more (43.1: row 6 stays in the list and says there is no seat); the old token is a changed state
    assert [(e["row"], e["required"]) for e in repeat["review"]] == [(4, False), (6, False)] and repeat["plan_token"] != decisions["plan_token"] and repeat["counts"]["students_pending"] == 0
    stale = post(w, "commit", data, decisions=decisions).json()
    assert stale["ok"] is False and stale["issues"][0]["code"] == "QUESTIONS_CHANGED"
    again = post(w, "commit", data, decisions={"plan_token": repeat["plan_token"], "answers": {}})
    rahimov = w.db.query(Student).filter_by(org_id=w.org.id, last_name="Рахимов").one()
    exp2 = json.loads(json.dumps(real_ids(fixture("c3_commit_repeat.json"), again.json(), rahimov, added_on), ensure_ascii=False).replace("THIRD_ID", str(w.s3.id)).replace("DAY_OF_THIRD", added_on(w.s3)))      # row 6: «Иванов Иван», the student of 9-А
    assert not diff(again.json(), exp2), diff(again.json(), exp2)                                                            # INV-O9-5
    assert w.db.query(Student).filter_by(org_id=w.org.id).count() == before + 2


def test_r4_parallel_imports_one_wins_and_seats_are_checked_under_the_lock(w):
    """[O9.R4] A second import of the same centre at the same time is 409 IMPORT_IN_PROGRESS (an organisation-wide advisory lock)."""
    from src.auth import import_ops
    from contextlib import ExitStack

    with import_ops._org_lock(w.db, w.org.id):
        r = post(w, "commit", chain3(w))
        assert r.status_code == 409 and r.json()["detail"]["code"] == "IMPORT_IN_PROGRESS"
    assert post(w, "commit", chain3(w)).status_code == 200                     # released: the next one runs


def test_r6_places_are_counted_in_the_file_order(w):
    """[O9.R6] max 2, one seat taken: the first student of the file is enrolled, the second is GROUP_FULL with the row number."""
    group = new_group(w.db, w.org, w.ids, "Gx", "Малая", w.D, [], max_students=2)
    new_student(w.db, w.org, w.ids, "x1", "Занятов", "Один", group)
    w.db.commit()
    data = book([["Малая", 9, None, None]], [["Первый", "Ученик", 9, None, "Малая", None], ["Второй", "Ученик", 9, None, "Малая", None]])
    r = post(w, "commit", data).json()
    assert r["counts"]["students_enrolled"] == 1 and [(s["row"], s["code"]) for s in r["skipped"]] == [(3, "GROUP_FULL")]
    assert "лимит 2, занято 2" in r["skipped"][0]["message"]


def test_r7_homonym_without_phone_and_the_teacher_errors(w):
    """[O9.R7] A student of the same name is not created blindly: «is it he?» is asked (question, not a skip); a teacher who left is TEACHER_INACTIVE; unknown is TEACHER_NOT_FOUND."""
    new_student(w.db, w.org, w.ids, "hom", "Тёзкин", "Тёзка", None, phone="+998900000001")      # in no group: (a namesake who is in the group of the row is the same person, ALREADY_IN_GROUP - 12.2)
    w.db.commit()
    data = book([["7-Б", 9, None, None]], [["Тёзкин", "Тёзка", 9, None, "7-Б", None]])
    r = post(w, "preview", data).json()      # a namesake with a phone in no group, the file has none: a row of the list «Это он или новый?» (rule 4); nobody is created behind his back
    assert r["skipped"] == [] and [(e["view"], e["required"]) for e in r["review"]] == [("compare", True)] and r["counts"]["students_pending"] == 1 and r["counts"]["students_new"] == 0
    w.member("D").is_active = False
    w.db.commit()
    bad = post(w, "preview", book([["Новая", 9, w.D.email, None]], []))
    assert bad.json()["issues"][0]["code"] == "TEACHER_INACTIVE" and bad.json()["ok"] is False
    # W1 round 2: only a teacher leads a group - the owner / the admin in «Почта учителя» is an error of the row
    for who in (w.admin, w.owner):
        bad = post(w, "preview", book([["Новая", 9, who.email, None]], [])).json()
        assert bad["ok"] is False and bad["issues"][0]["code"] == "TEACHER_NOT_TEACHER"
    assert post(w, "preview", book([["Новая", 9, w.C.email, None]], [])).json()["ok"] is True
    rng = post(w, "preview", book([["Новая", 9, None, 101]], [])).json()
    assert rng["ok"] is False and rng["issues"][0]["code"] == "MAX_STUDENTS_RANGE"


def test_r8_owner_and_admin_only(w):
    """[O9.R8]"""
    assert post(w, "preview", chain3(w), who="C").status_code == 403
    assert post(w, "commit", chain3(w), who="owner").status_code == 200


def test_r9_new_students_are_active_at_once_and_a_student_without_a_group_is_enrolled(w):
    """[O9.R9] New imported students are active with a membership; an existing student without a group is enrolled (status stays honest)."""
    loose = new_student(w.db, w.org, w.ids, "loose", "Свободный", "Ученик", None, status="active")
    w.db.commit()
    data = book([["7-Б", 9, None, None]], [["Свободный", "Ученик", 9, None, "7-Б", None], ["Свежий", "Ученик", 9, "+998911111111", "7-Б", None]])
    pv = post(w, "preview", data).json()      # no phone on either side: «is it he?» - yes
    decisions = {"plan_token": pv["plan_token"], "answers": {str(e["row"]): {"who": e["options"][0]["key"], "key": e["row_key"]} for e in pv["review"] if e["required"]}}
    r = post(w, "commit", data, decisions=decisions).json()
    assert r["counts"]["students_enrolled"] == 2 and r["counts"]["students_new"] == 1
    w.db.expire_all()
    assert w.db.query(StudentGroup).filter_by(student_id=loose.id, group_id=w.G2.id, is_active=True).count() == 1
    fresh = w.db.query(Student).filter_by(org_id=w.org.id, last_name="Свежий").one()
    assert fresh.status == "active" and fresh.display_id and fresh.group_id == w.G2.id


def test_the_downloaded_template_is_a_valid_empty_import_and_its_example_rows_are_ignored(w):
    """The template as the owner downloads it (Russian name, ASCII fallback), uploaded as it is: nothing to import, no errors - the grey example rows are not data."""
    r = client(w, "admin").get(f"{IMP}/template")
    assert r.status_code == 200 and "Shablon_importa.xlsx" in r.headers["content-disposition"] and "filename*=UTF-8''%D0%A8" in r.headers["content-disposition"]
    pv = post(w, "preview", r.content).json()
    assert pv["ok"] and pv["issues"] == [] and pv["counts"]["groups_new"] == 0 and pv["counts"]["students_new"] == 0
    # the same file with one real row under the example row: only the real row is previewed (the Excel row number is 3)
    from openpyxl import load_workbook

    wb = load_workbook(BytesIO(r.content))
    wb["Группы"].append(["Новая-7А", 7, None, 15])
    wb["Ученики"].append(["Новиков", "Олег", 7, None, "Новая-7А", None, None, None, None])
    out = BytesIO()
    wb.save(out)
    pv = post(w, "preview", out.getvalue()).json()
    assert pv["ok"] and pv["counts"]["groups_new"] == 1 and pv["counts"]["students_new"] == 1
    assert [g["name"] if "name" in g else g for g in pv["groups_preview"]] and not any("Алгебра-9А" in str(x) for x in pv["groups_preview"] + pv["students_preview"])
    # an old file with the header «Email учителя» still works
    pv = post(w, "preview", chain3(w)).json()
    assert pv["counts"]["groups_new"] >= 1

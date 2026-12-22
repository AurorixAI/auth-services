"""UZ-P5 (ALGO-113): the import of students in the two languages, through the routes of the product (PostgreSQL).

The invariant: the same data written into a Russian and into an Uzbek template gives ONE plan - the same groups, students, openings, issues - whatever language the person works in
(only ``plan_token`` differs: it holds the hash of the file).  The tests switch the language of the request on (``X-Lang`` + the switch of the texts) and read the answers of the real routes."""
import io
import json

import pytest
from openpyxl import load_workbook

from src.core.request_lang import RequestLanguage
from src.models.auth import Group, MembershipOpeningBalance, Student, StudentGroup

from tests import uz_p5_books as bk
from tests.test_uz_p5_excel import STUDENTS as _STUDENTS
from tests.test_import_existing_group_pg import IMP, MIME, active_memberships, w  # noqa: F401  (fixture w)
from tests.ops_helpers import build_d0, clock, client, needs_pg, pg_session  # noqa: F401

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
NEW_NAMES = {"Усмонова": ("Нурматова", "Саида"), "Каримов": ("Исломов", "Бахтиёр"), "Рашидова": ("Хасанова", "Дилноза"), "Ахмедов": ("Тошматов", "Ойбек")}   # nobody of the world has these names (a namesake is a question of the plan, not of this test)
STUDENTS = [[*NEW_NAMES[r[0]], *r[2:]] for r in _STUDENTS]
GROUPS = [["Алгебра-9А", 9, None, 25], ["Геометрия-7Б", 7, None, 20]]          # no teacher by e-mail: the teachers of the world have their own addresses


@pytest.fixture(autouse=True)
def texts_on(monkeypatch, w, clock):
    monkeypatch.setenv("ALGO_UZ_TEXTS", "1")             # the switch of the Uzbek texts (the language of a request is read at the call)
    clock.set("2026-12-03 12:00")                        # Thursday: the opening of the example (paid until 31.12, a debt on 30.11) lies in the right range of the day of the enrolment


def person(w, who, lang):
    c = client(w, who)
    c.app.add_middleware(RequestLanguage)
    c.headers.update({"X-Lang": lang})
    return c


def post(w, kind, data, lang="ru", who="owner", form=None):
    return person(w, who, lang).post(f"{IMP}/{kind}", files={"file": ("import.xlsx", data, MIME)}, data=form)


def plan_of(response):
    assert response.status_code == 200, response.text
    body = response.json()
    body.pop("plan_token")
    return body


@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_2_the_same_data_in_a_russian_and_an_uzbek_template_is_one_plan_in_either_language_of_the_person(w, lang):
    ru = bk.import_book(GROUPS, STUDENTS)
    uz = bk.translate(ru)
    before = active_memberships(w)
    a, b = plan_of(post(w, "preview", ru, lang)), plan_of(post(w, "preview", uz, lang))
    assert a == b and a["ok"] is True, a["issues"]
    assert a["counts"]["groups_new"] == 2 and a["counts"]["students_new"] == 4 and a["counts"]["openings"] == 3, a["counts"]       # 2 groups, 4 students; paid / debt / both (the fourth has none)
    assert active_memberships(w) == before                                                                                             # a preview writes nothing
    assert [p["name"] for p in a["groups_preview"]] == ["Алгебра-9А", "Геометрия-7Б"]


def test_2_the_uzbek_file_writes_the_same_centre_as_the_russian_one(w):
    """Commit the Uzbek file: the groups, the people and the three openings are what the Russian file writes (read back from the database)."""
    uz = bk.translate(bk.import_book(GROUPS, STUDENTS))
    pv = post(w, "preview", uz, "uz")
    token = json.dumps({"plan_token": pv.json()["plan_token"], "answers": {}, "overrides": {}})
    cm = post(w, "commit", uz, "uz", form={"decisions": token})
    assert cm.status_code == 200 and cm.json()["ok"] is True and cm.json()["counts"]["students_new"] == 4 and cm.json()["counts"]["openings"] == 3, cm.text[:400]
    w.db.expire_all()
    names = {s.last_name: s for s in w.db.query(Student).filter(Student.org_id == w.org.id, Student.last_name.in_([r[0] for r in STUDENTS])).all()}
    assert sorted(names) == ["Исломов", "Нурматова", "Тошматов", "Хасанова"]
    openings = {}
    for o in w.db.query(MembershipOpeningBalance).filter_by(org_id=w.org.id, voided_at=None).all():
        m = w.db.get(StudentGroup, o.membership_id)
        openings[w.db.get(Student, m.student_id).last_name] = (o.paid_until, o.debt_amount, o.debt_on)
    assert sorted(openings) == ["Исломов", "Нурматова", "Хасанова"] and openings["Исломов"][1] == 450_000 and openings["Хасанова"][1] == 300_000
    assert str(openings["Нурматова"][0]) == "2026-12-31" and openings["Нурматова"][1] is None
    assert {g.name for g in w.db.query(Group).filter(Group.org_id == w.org.id).all()} >= {"Алгебра-9А", "Геометрия-7Б"}


@pytest.mark.parametrize("lang", ["ru", "uz"])
def test_1_an_untouched_uzbek_template_imports_nothing_the_example_is_not_a_student(w, lang):
    from tests.uz_p5_files import ru_template

    uz = bk.translate(ru_template())
    pv = plan_of(post(w, "preview", uz, lang))
    assert pv["ok"] is True and pv["counts"]["students_total"] == 0 and pv["counts"]["groups_new"] == 0 and pv["issues"] == []
    assert pv["groups_preview"] == [] and pv["students_preview"] == []


def test_4_a_column_with_data_that_nobody_reads_is_a_warning_on_the_line_zero_that_does_not_stop_the_file(w):
    rows = [r + [None] * (len(bk.SH) - len(r)) + ["500 000"] for r in STUDENTS]
    data = bk.import_book(GROUPS, rows, sh=bk.SH + ["Qarz"])
    pv = plan_of(post(w, "preview", data, "ru"))
    (warn,) = [i for i in pv["issues"] if i["code"] == "COLUMN_UNKNOWN"]
    assert (warn["sheet"], warn["row"], warn["field"], warn["level"]) == ("Ученики", 0, "Колонка", "warning")
    assert warn["message"] == "Колонка «Qarz» (J) не узнана — её данные не загружены" and pv["ok"] is True
    assert [i for i in plan_of(post(w, "preview", bk.import_book(GROUPS, STUDENTS), "ru"))["issues"] if i["code"] == "COLUMN_UNKNOWN"] == []


def test_5_two_sheets_or_two_columns_of_one_meaning_are_a_422_with_a_text_that_names_both(w):
    ru = bk.import_book(GROUPS, STUDENTS)
    wb = load_workbook(io.BytesIO(ru))
    wb.copy_worksheet(wb["Группы"]).title = "Guruhlar"
    out = io.BytesIO()
    wb.save(out)
    for lang in ("ru", "uz"):
        r = post(w, "preview", out.getvalue(), lang)
        assert r.status_code == 422 and r.json()["detail"] == "В файле две вкладки с группами: «Группы» и «Guruhlar». Оставьте одну"
    r = post(w, "commit", bk.import_book(GROUPS, STUDENTS, sh=bk.SH + ["Qarz, soʻm"]), "uz")
    assert r.status_code == 422 and r.json()["detail"] == "В листе «Oʻquvchilar» колонка «Долг, сум» (H) и колонка «Qarz, soʻm» (J) — одно и то же поле. Оставьте одну из них"
    r = post(w, "preview", bk.import_book(GROUPS, STUDENTS, sh=bk.SH + ["Qarz, soʻm"]), "ru")
    assert r.status_code == 422 and r.json()["detail"].startswith("В листе «Ученики» колонка «Долг, сум» (H)")


def test_the_template_is_downloaded_in_the_language_of_the_person_and_reads_back_empty(w):
    ru = person(w, "owner", "ru").get(f"{IMP}/template")
    uz = person(w, "owner", "uz").get(f"{IMP}/template")
    assert ru.status_code == uz.status_code == 200
    assert load_workbook(io.BytesIO(ru.content)).sheetnames == ["Инструкция", "Группы", "Ученики"]
    assert load_workbook(io.BytesIO(uz.content)).sheetnames == ["Yoʻriqnoma", "Guruhlar", "Oʻquvchilar"]
    for r, lang in ((ru, "ru"), (uz, "uz")):
        for crossed in ("ru", "uz"):
            pv = plan_of(post(w, "preview", r.content, crossed))             # the file of one language is read by a person of the other
            assert pv["ok"] is True and pv["counts"]["students_total"] == 0 and pv["groups_preview"] == [], (lang, crossed)

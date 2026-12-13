"""POST /org/students (SPEC 25.1, 26.6): as before ALGO-80 plus the author (``created_by``); the page «Новый ученик» asks nothing about a name or a phone - it never refuses a match, writes no line in the journal
and has no hint of the centre: the question «the same student or another one» lives in the import only."""
import pytest

from src.models.auth import Student, StudentAudit

from tests.ops_helpers import (  # noqa: F401  (fixtures)
    build_d0, clock, client, needs_pg, new_group, new_student, pg_session,
)

pytestmark = needs_pg
API = "/api/v1/auth/org"


@pytest.fixture
def w(pg_session, clock):
    clock.set("2026-10-21 14:00")
    world = build_d0(pg_session)
    math8 = new_group(world.db, world.org, world.ids, "m8", "Математика 8", world.A, [], class_level=8)
    new_student(world.db, world.org, world.ids, "dj", "Каримов", "Джамшид", math8, class_level=8, phone="+998 90 123 45 67")
    world.db.commit()
    return world


# ------------------------------------------------------------------------------------------------------------------ POST /org/students
def create(w, who="admin", **fields):
    body = {"first_name": "Джамшид", "last_name": "Каримов", "class_level": 7, "student_phone": "+998 99 000 00 00", **fields}
    return client(w, who).post(f"{API}/students", json=body)


def count(w):
    w.db.expire_all()
    return w.db.query(Student).filter_by(org_id=w.org.id).count()


def test_n11_a_name_alone_does_not_stop_the_creation_and_leaves_no_line_in_the_journal(w):
    before = count(w)
    r = create(w)
    assert r.status_code == 201 and count(w) == before + 1
    w.db.expire_all()
    assert w.db.query(StudentAudit).filter_by(student_id=r.json()["id"]).count() == 0
    latin = create(w, first_name="Jamshid", last_name="Karimov", student_phone="+998 91 000 00 01")
    assert latin.status_code == 201 and count(w) == before + 2 and w.db.query(StudentAudit).filter_by(student_id=latin.json()["id"]).count() == 0


def test_n11_a_full_match_is_created_too_the_server_does_not_refuse(w):
    before = count(w)
    r = create(w, student_phone="90 123 45 67")
    assert r.status_code == 201 and count(w) == before + 1
    w.db.expire_all()
    assert w.db.query(StudentAudit).filter_by(student_id=r.json()["id"]).count() == 0 and "confirm_other" not in r.text


def test_n13_the_author_is_the_one_who_created_in_his_own_role(w):
    r = create(w)
    assert r.status_code == 201
    w.db.expire_all()
    assert w.db.get(Student, r.json()["id"]).created_by == w.admin.id
    again = create(w, who="owner")
    assert again.status_code == 201 and w.db.get(Student, again.json()["id"]).created_by == w.owner.id


def test_n14_a_student_whose_name_is_free_is_created_as_before_with_the_author_and_without_a_journal_line(w):
    r = create(w, first_name="Совсем", last_name="Новый")
    assert r.status_code == 201
    w.db.expire_all()
    student = w.db.get(Student, r.json()["id"])
    assert student.created_by == w.admin.id and w.db.query(StudentAudit).filter_by(student_id=student.id).count() == 0
    r2 = create(w, first_name="Совсем", last_name="Новый")      # now the name IS there: the second one is created as well
    assert r2.status_code == 201 and w.db.query(StudentAudit).filter_by(student_id=r2.json()["id"]).count() == 0


def test_n15_a_teacher_cannot_create_and_nothing_is_written(w):
    before = count(w)
    r = create(w, who="A")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "STAFF_ROLE_REQUIRED" and count(w) == before


def test_n16_there_is_no_route_of_matches_any_more(w):
    assert client(w, "admin").get(f"{API}/students/matches", params={"full_name": "Джамшид Каримов"}).status_code in (404, 405, 422)      # not a route: the path is read as a student id

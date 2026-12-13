"""ALGO-80 step 4, C-A, point 17 (SPEC 17, 20.9, 20.10): the page «Новый ученик» asks who in the centre has this name (``GET /org/students/matches``), and the server itself
refuses to create a student whose name is already there without ``confirm_other`` (409 ``STUDENT_NAME_MATCH``); a confirmed creation leaves its line in the journal of the card."""
import pytest

from src.models.auth import Student, StudentAudit, StudentGroup

from tests.ops_helpers import (  # noqa: F401  (fixtures)
    build_d0, clock, client, needs_pg, new_group, new_student, pg_session,
)

pytestmark = needs_pg
API = "/api/v1/auth/org"
NOTE = "Создан при совпадении имени с существующим учеником"


@pytest.fixture
def w(pg_session, clock):
    clock.set("2026-10-21 14:00")
    world = build_d0(pg_session)
    math8 = new_group(world.db, world.org, world.ids, "m8", "Математика 8", world.A, [], class_level=8)
    chem8 = new_group(world.db, world.org, world.ids, "c8", "Химия 8", world.A, [], class_level=8)
    new_student(world.db, world.org, world.ids, "dj", "Каримов", "Джамшид", math8, class_level=8, phone="+998 90 123 45 67")
    new_student(world.db, world.org, world.ids, "two", "Юсупова", "Мадина", math8, phone="+998 93 111 22 33")
    both = new_student(world.db, world.org, world.ids, "two2", "Юсупова", "Мадина", chem8, phone=None)
    world.db.add(StudentGroup(student_id=both.id, group_id=math8.id, is_active=True))      # a second live group: «Математика 8» and «Химия 8»
    new_student(world.db, world.org, world.ids, "lola", "Каримова", "Лола", None, phone="+998 90 777 88 99", status="new")
    world.db.commit()
    return world


def matches(w, who="admin", **params):
    return client(w, who).get(f"{API}/students/matches", params=params)


def names(answer):
    return sorted(c["full_name"] for c in answer["candidates"])


# ------------------------------------------------------------------------------------------------------------------ GET /org/students/matches
def test_n1_a_name_without_a_phone_is_a_candidate_not_an_exact_match(w):
    r = matches(w, full_name="Джамшид Каримов", phone="")
    assert r.status_code == 200
    body = r.json()
    assert names(body) == ["Каримов Джамшид"] and body["exact"] is False and body["phone_shared"] == []
    c = body["candidates"][0]
    assert (c["groups"], c["class_level"], c["archived"], c["phone_match"], c["created_on"]) == (["Математика 8"], 8, False, False, c["created_on"]) and len(c["created_on"]) == 10


def test_n2_the_name_in_latin_or_another_order_and_the_same_phone_is_exact_however_the_phone_is_typed(w):
    for name in ("Karimov Jamshid", "Каримов Джамшид", "ДЖАМШИД каримов"):
        for phone in ("+998901234567", "90 123 45 67", "8 90 123 45 67"):
            body = matches(w, full_name=name, phone=phone).json()
            assert names(body) == ["Каримов Джамшид"] and body["exact"] is True and body["candidates"][0]["phone_match"] is True, (name, phone)


def test_n3_another_phone_with_the_same_name_stays_a_candidate_without_exact(w):
    body = matches(w, full_name="Джамшид Каримов", phone="+998 99 000 00 00").json()
    assert names(body) == ["Каримов Джамшид"] and body["exact"] is False


def test_n4_two_students_with_one_name_are_two_candidates_with_all_their_live_groups_by_the_alphabet(w):
    body = matches(w, full_name="Мадина Юсупова", phone="").json()
    assert len(body["candidates"]) == 2
    assert sorted(tuple(c["groups"]) for c in body["candidates"]) == [("Математика 8",), ("Математика 8", "Химия 8")]


def test_n5_extra_words_make_a_candidate_only_with_the_same_phone(w):
    assert matches(w, full_name="Каримов Джамшид Рустам угли", phone="").json()["candidates"] == []
    body = matches(w, full_name="Karimov Jamshid o'g'li", phone="90 123 45 67").json()
    assert names(body) == ["Каримов Джамшид"] and body["exact"] is False and body["candidates"][0]["phone_match"] is True      # 21.8: extra words + the same phone is a candidate, never exact


def test_n6_a_phone_of_another_name_is_a_calm_line(w):
    body = matches(w, full_name="Мадина Каримова", phone="+998 90 123 45 67").json()
    assert body["candidates"] == [] and body["exact"] is False
    assert body["phone_shared"] == [{"full_name": "Каримов Джамшид", "groups": ["Математика 8"]}]


def test_n7_a_student_without_a_group_and_an_archived_one_are_shown_as_they_are(w):
    body = matches(w, full_name="Лола Каримова", phone="").json()
    assert body["candidates"][0]["groups"] == [] and body["candidates"][0]["archived_group"] is None and body["candidates"][0]["archived"] is False
    lola = w.db.query(Student).filter_by(org_id=w.org.id, last_name="Каримова").one()
    lola.status = "archived"
    w.db.commit()
    assert matches(w, full_name="Лола Каримова", phone="").json()["candidates"][0]["archived"] is True


def test_n8_the_last_archived_group_is_named_when_there_is_no_live_one(w):
    gone = new_group(w.db, w.org, w.ids, "old", "Старая", w.A, [], class_level=7)
    gone.status = "archived"
    lola = w.db.query(Student).filter_by(org_id=w.org.id, last_name="Каримова").one()
    w.db.add(StudentGroup(student_id=lola.id, group_id=gone.id, is_active=False))
    w.db.commit()
    assert matches(w, full_name="Лола Каримова", phone="").json()["candidates"][0]["archived_group"] == "Старая"


def test_n9_nobody_and_empty_input(w):
    assert matches(w, full_name="Никто Нетакой", phone="").json() == {"candidates": [], "exact": False, "phone_shared": []}
    assert matches(w, full_name="", phone="").json() == {"candidates": [], "exact": False, "phone_shared": []}


def test_n10_the_rights_are_those_of_creating_a_student(w):
    assert matches(w, "owner", full_name="Джамшид Каримов").status_code == 200
    denied = matches(w, "A", full_name="Джамшид Каримов")
    assert denied.status_code == 403 and denied.json()["detail"]["code"] == "STAFF_ROLE_REQUIRED"


# ------------------------------------------------------------------------------------------------------------------ POST /org/students
def create(w, who="admin", **fields):
    body = {"first_name": "Джамшид", "last_name": "Каримов", "class_level": 7, "student_phone": "+998 99 000 00 00", **fields}
    return client(w, who).post(f"{API}/students", json=body)


def count(w):
    w.db.expire_all()
    return w.db.query(Student).filter_by(org_id=w.org.id).count()


def test_n11_a_name_alone_does_not_stop_the_creation_and_leaves_no_line_in_the_journal(w):
    """23.1: a new student comes to the centre and the flow is not slowed down: the same name with another phone (or Latin, or no phone) is created at once."""
    before = count(w)
    r = create(w)
    assert r.status_code == 201 and count(w) == before + 1
    w.db.expire_all()
    assert w.db.query(StudentAudit).filter_by(student_id=r.json()["id"]).count() == 0
    latin = create(w, first_name="Jamshid", last_name="Karimov", student_phone="+998 91 000 00 01")
    assert latin.status_code == 201 and count(w) == before + 2 and w.db.query(StudentAudit).filter_by(student_id=latin.json()["id"]).count() == 0
    assert matches(w, full_name="Джамшид Каримов", phone="").json()["candidates"] != []      # the hint of the page still sees them


def test_n11_the_full_match_is_refused_without_the_confirmation_and_nothing_is_created(w):
    before = count(w)
    r = create(w, student_phone="90 123 45 67")
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "STUDENT_NAME_MATCH" and detail["exact"] is True
    assert [c["full_name"] for c in detail["candidates"]] == ["Каримов Джамшид"] and detail["candidates"][0]["groups"] == ["Математика 8"]
    assert count(w) == before
    latin = create(w, first_name="Jamshid", last_name="Karimov", student_phone="+998 90 123 45 67")      # the same name in Latin and the same phone: the same refusal
    assert latin.status_code == 409 and count(w) == before


def test_n12_the_exact_match_says_so(w):
    r = create(w, student_phone="90 123 45 67")
    assert r.status_code == 409 and r.json()["detail"]["exact"] is True


def test_n13_the_confirmation_creates_the_student_with_the_author_and_a_line_in_the_journal(w):
    before = count(w)
    r = create(w, student_phone="90 123 45 67", confirm_other=True)
    assert r.status_code == 201 and count(w) == before + 1
    w.db.expire_all()
    student = w.db.get(Student, r.json()["id"])
    assert student.created_by == w.admin.id
    (row,) = w.db.query(StudentAudit).filter_by(student_id=student.id).all()
    assert (row.action, row.changes, row.actor_id, row.actor_role) == ("created_name_match", {"note": NOTE}, w.admin.id, "admin")
    again = create(w, who="owner", student_phone="90 123 45 67", confirm_other=True)      # a second namesake: the owner is the author, the owner's role in the journal
    assert again.status_code == 201
    assert w.db.query(StudentAudit).filter_by(student_id=again.json()["id"]).one().actor_role == "owner"


def test_n14_a_student_whose_name_is_free_is_created_as_before_with_the_author_and_without_a_journal_line(w):
    r = create(w, first_name="Совсем", last_name="Новый")
    assert r.status_code == 201
    w.db.expire_all()
    student = w.db.get(Student, r.json()["id"])
    assert student.created_by == w.admin.id and w.db.query(StudentAudit).filter_by(student_id=student.id).count() == 0
    r2 = create(w, first_name="Совсем", last_name="Новый", confirm_other=True)      # now the name IS there: the confirmation creates the second one
    assert r2.status_code == 201 and w.db.query(StudentAudit).filter_by(student_id=r2.json()["id"]).count() == 1


def test_n15_a_teacher_cannot_create_and_nothing_is_written(w):
    before = count(w)
    r = create(w, who="A", confirm_other=True)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "STAFF_ROLE_REQUIRED" and count(w) == before

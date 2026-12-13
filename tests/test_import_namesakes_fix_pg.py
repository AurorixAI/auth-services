"""ALGO-80 step 4, SPEC 21 (the fixes after the code check): no silent double, no silent merge of two people, no row of the file lost.

World D0 as in ``test_import_questions_pg.py`` (today Wed 21.10.2026 14:00): 8-В holds Каримов Азиз with +998 90 111 22 00; 7-Б holds Ахмедов Тимур and Рашидова Малика with no phones."""
import pytest

from tests.import_q_helpers import OTHER, SAME, both_q, by_kind, open_questions, preview, settle
from tests.test_import_existing_group_pg import book, needs_pg, pairs, pg_session, w, clock  # noqa: F401
from tests.test_import_questions_pg import live_groups, people, stranger


def azizes(w):
    return [s for s in people(w, "Каримов") if s.first_name == "Азиз"]

pytestmark = needs_pg


# ------------------------------------------------------------------------------------------------------------------ 21.1: the same name, different phones
@pytest.mark.parametrize("groups", [("7-Б", "7-Б"), ("7-Б", "8-В")])
def test_21_1_one_name_two_different_phones_is_asked_not_two_students_in_silence(w, groups):
    data = book([], [["Новиков", "Ильдар", 7, "+998 90 123 45 67", groups[0]], ["Новиков", "Ильдар", 7, "+998 93 000 00 11", groups[1]]])
    body = preview(w, data)
    (q,) = body["questions"]
    assert q["kind"] == "file_pair" and q["rows"] == [2, 3] and body["counts"]["students_pending"] == 2 and body["counts"]["students_new"] == 0
    assert [c["text"] for c in q["compare"]] == [f"{groups[0]} · +998\u00a090\u00a0123\u00a045\u00a067", f"{groups[1]} · +998\u00a093\u00a0000\u00a000\u00a011"]
    assert preview(w, data)["plan_token"] == body["plan_token"]
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"choice": "different"}))
    assert len(people(w, "Новиков")) == 2 and cm["counts"]["students_new"] == 2
    pv, cm, _ = both_q(w, book([], [["Орлов", "Руслан", 7, "+998 90 123 45 68", groups[0]], ["Орлов", "Руслан", 7, "+998 93 000 00 22", groups[1]]]), by_kind(file_pair={"choice": "same"}))
    assert len(people(w, "Орлов")) == 1 and cm["counts"]["students_new"] == 1
    if groups[0] == groups[1]:
        assert pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE")] and live_groups(w, "Орлов") == ["7-Б"]
    else:
        assert live_groups(w, "Орлов") == ["7-Б", "8-В"]


def test_21_1_equal_phones_stay_one_student_without_a_question(w):
    data = book([], [["Новиков", "Ильдар", 7, "+998 90 123 45 67", "7-Б"], ["Новиков", "Ильдар", 7, "90 123 45 67", "8-В"]])
    pv, cm, _ = both_q(w, data, by_kind())
    assert pv["questions"] == [] and len(people(w, "Новиков")) == 1 and live_groups(w, "Новиков") == ["7-Б", "8-В"]


# ------------------------------------------------------------------------------------------------------------------ 21.2: the row without a phone BEFORE the confirmed row
def test_21_2_a_row_without_a_phone_above_the_confirmed_row_of_the_same_group_is_asked_not_a_silent_new_student(w):
    data = book([], [["Каримов", "Азиз", 8, None, "8-В"], ["Каримов", "Азиз", 8, "90 111 22 00", "8-В"]])
    body = preview(w, data)
    (q,) = body["questions"]
    assert q["kind"] == "file_pair" and q["rows"] == [2, 3] and body["counts"]["students_new"] == 0 and body["counts"]["students_pending"] == 1
    assert len(azizes(w)) == 1
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"choice": "same"}))      # the same student: the row without a phone is a repeat
    assert len(azizes(w)) == 1 and (2, "DUPLICATE_IN_FILE") in pairs(cm["skipped"]) and cm["counts"]["students_new"] == 0
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"choice": "different"}))      # another student of the same name: a card of his own
    assert len(azizes(w)) == 2 and cm["counts"]["students_new"] == 1


def test_21_2_the_same_in_the_other_order_is_asked_the_same(w):
    data = book([], [["Каримов", "Азиз", 8, "90 111 22 00", "8-В"], ["Каримов", "Азиз", 8, None, "8-В"]])
    (q,) = preview(w, data)["questions"]
    assert q["kind"] == "file_pair" and q["rows"] == [2, 3]


# ------------------------------------------------------------------------------------------------------------------ 21.3: «another student» does not hold the candidate
def test_21_3_a_row_switched_to_another_student_leaves_the_candidate_to_the_next_row_of_the_name(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"]])
    first = preview(w, data)
    assert [p["row"] for p in first["presumed"]] == [2] and [q["kind"] for q in first["questions"]] == ["file_pair"]      # row 2 holds him, row 3 is asked about the pair
    body = preview(w, data, {"plan_token": "", "answers": {}, "overrides": {"2": "other"}})
    assert [p["row"] for p in body["presumed"]] == [2, 3] and body["questions"] == []      # row 3 is counted as the student of the group (and can be switched in its turn)
    assert [p["state_text"] for p in body["presumed"]] == ["— создадим новую карточку", ""]
    assert body["counts"]["students_new"] == 1 and body["counts"]["students_unchanged"] == 1 and body["counts"]["students_pending"] == 0
    pv, cm, _ = both_q(w, data, by_kind(), overrides={"2": "other"})
    assert [s.first_name for s in people(w, "Ахмедов")].count("Тимур") == 2 and pairs(cm["skipped"]) == [(3, "ALREADY_IN_GROUP")]


# ------------------------------------------------------------------------------------------------------------------ 21.5: the soft key is a candidate, the strict key with the phone is the proof
def test_21_5_a_student_of_the_centre_with_the_soft_equal_name_and_the_same_phone_is_asked_not_confirmed(w):
    stranger(w, "e1", "Каримов", "Ёркин", None, "+998 90 555 44 33")      # the brother with the phone of the mother
    data = book([], [["Каримов", "Эркин", 7, "90 555 44 33", "7-Б"]])
    body = preview(w, data)
    (q,) = body["questions"]
    assert q["kind"] == "identity" and body["counts"]["students_pending"] == 1 and body["counts"]["students_enrolled"] == 0
    pv, cm, _ = both_q(w, data, by_kind(identity=OTHER))
    assert cm["counts"]["students_new"] == 1 and len([s for s in people(w, "Каримов") if s.first_name in ("Ёркин", "Эркин")]) == 2
    pv, cm, _ = both_q(w, book([], [["Каримов", "Ёркин", 7, "90 555 44 33", "8-В"]]), by_kind())      # the same letters: confirmed, no question
    assert pv["questions"] == [] and cm["counts"]["students_new"] == 0


def test_21_5_two_rows_of_the_soft_equal_names_with_one_family_phone_are_asked_not_one_student(w):
    data = book([], [["Орлов", "Ёркин", 7, "+998 90 123 45 67", "7-Б"], ["Орлов", "Эркин", 7, "+998 90 123 45 67", "8-В"]])
    (q,) = preview(w, data)["questions"]
    assert q["kind"] == "file_pair" and q["rows"] == [2, 3]
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"choice": "different"}))
    assert len(people(w, "Орлов")) == 2
    pv, cm, _ = both_q(w, book([], [["Рахимов", "Ёркин", 7, "+998 90 123 45 99", "7-Б"], ["Рахимов", "Ёркин", 7, "90 123 45 99", "8-В"]]), by_kind())      # the same letters and phone: one student
    assert pv["questions"] == [] and len(people(w, "Рахимов")) == 1


def test_21_5_the_page_new_student_does_not_call_the_soft_equal_name_exact(w):
    from tests.ops_helpers import client
    stranger(w, "e2", "Ёлкина", "Мария", None, "+998 90 777 66 55")
    for name, exact in (("Елкина Мария", False), ("Ёлкина Мария", True), ("Мария Ёлкина", True)):
        body = client(w, "admin").get("/api/v1/auth/org/students/matches", params={"full_name": name, "phone": "90 777 66 55"}).json()
        assert [c["full_name"] for c in body["candidates"]] == ["Ёлкина Мария"] and body["exact"] is exact, (name, body["exact"])
    created = client(w, "admin").post("/api/v1/auth/org/students", json={"first_name": "Мария", "last_name": "Елкина", "student_phone": "+998 90 777 66 55", "class_level": 7})
    assert created.status_code == 409 and created.json()["detail"]["exact"] is False

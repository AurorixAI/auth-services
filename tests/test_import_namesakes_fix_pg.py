"""ALGO-80 step 4, SPEC 21 (the fixes after the code check): no silent double, no silent merge of two people, no row of the file lost.

World D0 as in ``test_import_questions_pg.py`` (today Wed 21.10.2026 14:00): 8-В holds Каримов Азиз with +998 90 111 22 00; 7-Б holds Ахмедов Тимур and Рашидова Малика with no phones."""
import pytest

from tests.import_q_helpers import OTHER, SAME, both_q, by_kind, open_questions, preview, send, settle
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
    assert created.status_code == 201      # 23.1: the soft-equal name with the same phone is not a full match - the page does not stop
    again = client(w, "admin").post("/api/v1/auth/org/students", json={"first_name": "Мария", "last_name": "Ёлкина", "student_phone": "+998 90 777 66 55", "class_level": 7})
    assert again.status_code == 409 and again.json()["detail"]["exact"] is True      # the same letters and the same phone: stopped


# ------------------------------------------------------------------------------------------------------------------ 21.6: a lesson, a seat or the archive do not change the ids and the token
def test_21_6_a_lesson_opened_between_the_preview_and_the_write_skips_the_rows_of_that_group_and_writes_the_rest(w):
    from tests.test_import_existing_group_pg import open_lesson

    stranger(w, "t", "Тимуров", "Ренат", w.G1, "+998 93 777 66 55")      # in 9-А
    stranger(w, "x", "Свободов", "Фарид", None, None)      # no groups, no phone: a card
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"], ["Тимуров", "Ренат", 8, "93 777 66 55", "8-В"], ["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"],
                     ["Новиков", "Ильдар", 7, None, "8-В"]])
    token_open = preview(w, data)["plan_token"]
    decisions, pv = settle(w, data, by_kind(second_group_bulk={"choice": "all"}, identity=SAME))
    assert pv["counts"]["students_enrolled"] == 4
    open_lesson(w, w.G2)      # the lesson of 7-Б begins after the preview, before «Подтвердить»
    during = preview(w, data)
    assert during["plan_token"] == token_open and [q["kind"] for q in during["questions"]] == ["second_group_bulk"]      # the card of the row in 7-Б is not shown: nothing can be done there; the token is the same
    assert [i["rows"] if "rows" in i else i["row"] for i in during["skipped"]] == [2, 4]
    cm = send(w, "commit", data, decisions).json()
    assert cm["ok"] is True, cm["issues"]
    assert pairs(cm["skipped"]) == [(2, "LESSON_IN_PROGRESS"), (4, "LESSON_IN_PROGRESS")] and cm["counts"]["students_enrolled"] == 2
    assert live_groups(w, "Тимуров") == ["8-В", "9-А"] and live_groups(w, "Новиков") == ["8-В"] and live_groups(w, "Каримов", "Азиз") == ["8-В"] and live_groups(w, "Свободов") == []


def test_21_6_the_same_for_a_seat_that_is_taken_and_for_the_archive(w):
    stranger(w, "t", "Тимуров", "Ренат", w.G3, "+998 93 777 66 55")
    data = book([], [["Тимуров", "Ренат", 8, "93 777 66 55", "9-А"], ["Каримов", "Азиз", 8, "+998901112200", "7-Б"]])      # 9-А is full (3 of 3)
    free = preview(w, book([], [["Тимуров", "Ренат", 8, "93 777 66 55", "7-Б"], ["Каримов", "Азиз", 8, "+998901112200", "7-Б"]]))
    assert [q["kind"] for q in free["questions"]] == ["second_group_bulk"] and free["questions"][0]["rows"] == [2, 3]
    body = preview(w, data)
    assert [q["kind"] for q in body["questions"]] == ["second_group_bulk"] and body["questions"][0]["rows"] == [3]
    assert [(s["row"], s["code"]) for s in body["skipped"]] == [(2, "GROUP_FULL")]
    decisions, _ = settle(w, data, by_kind(second_group_bulk={"choice": "by_one", "selected_rows": [2, 3]}))      # row 2 was selected when the seat was free; it is skipped with the reason, not «changed»
    cm = send(w, "commit", data, decisions).json()
    assert cm["ok"] is True and pairs(cm["skipped"]) == [(2, "GROUP_FULL")] and cm["counts"]["students_enrolled"] == 1


# ------------------------------------------------------------------------------------------------------------------ 21.7: dependent questions and the token
def test_21_7_a_changed_common_answer_removes_the_dependent_pair_and_its_old_answer_is_ignored_with_the_new_token(w):
    stranger(w, "n", "Назаров", "Шохрух", w.G1, None)      # in 9-А, no phone
    data = book([], [["Назаров", "Шохрух", 9, None, "7-Б"], ["Назаров", "Шохрух", 9, None, "7-Б"]])
    decisions = {"plan_token": "", "answers": {}, "overrides": {}}
    body = preview(w, data, decisions)
    (bulk,) = body["questions"]
    assert bulk["kind"] == "identity_bulk"
    decisions["answers"][bulk["id"]] = {"choice": "other"}      # «other students»: the two rows of one name in 7-Б are a pair now
    body = preview(w, data, decisions)
    (pair,) = [q for q in body["questions"] if q["kind"] == "file_pair"]
    decisions["answers"][pair["id"]] = {"choice": "same"}
    assert preview(w, data, decisions)["counts"]["students_pending"] == 0
    decisions["answers"][bulk["id"]] = {"choice": "add"}      # the person changed his mind: the pair is not asked any more
    body = preview(w, data, decisions)
    assert [q["kind"] for q in body["questions"]] == ["identity_bulk"] and pair["id"] in decisions["answers"]
    assert not [i for i in body["issues"] if i["code"] == "QUESTIONS_CHANGED"]      # the preview does not warn about the extra answer
    decisions["plan_token"] = body["plan_token"]
    before = len(people(w, "Назаров"))
    cm = send(w, "commit", data, decisions).json()
    assert cm["ok"] is True and cm["counts"]["students_new"] == 0 and len(people(w, "Назаров")) == before
    assert live_groups(w, "Назаров") == ["7-Б", "9-А"] and pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE")]


def test_21_7_an_empty_token_stops_a_plan_with_questions_or_presumed_rows_and_not_a_plain_file(w):
    plain = book([], [["Новиков", "Ильдар", 7, None, "8-В"]])
    cm = send(w, "commit", plain).json()
    assert cm["ok"] is True and cm["counts"]["students_new"] == 1      # nothing is asked: no token needed (the old clients and scripts)
    presumed = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"]])
    r = send(w, "commit", presumed, {"plan_token": "", "answers": {}, "overrides": {}}).json()
    assert r["ok"] is False and r["issues"][0]["code"] == "QUESTIONS_CHANGED" and r["plan_token"] != ""


# ------------------------------------------------------------------------------------------------------------------ 21.9: the lock of two creations of one name
def test_21_9_the_creation_takes_the_lock_of_the_name_before_it_looks_at_the_candidates(w):
    from sqlalchemy import event

    from tests.ops_helpers import client

    seen = []
    engine = w.db.get_bind()

    def spy(_conn, _cursor, statement, _params, _context, _many):
        if "pg_advisory_xact_lock" in statement:
            seen.append("lock")
        elif "FROM students" in statement and "students.org_id" in statement and "first_name" in statement and "student_phone" in statement and "class_level" in statement and "created_at" in statement and not seen:
            seen.append("candidates-before-lock")

    event.listen(engine, "before_cursor_execute", spy)
    try:
        r = client(w, "admin").post("/api/v1/auth/org/students", json={"first_name": "Тимур", "last_name": "Ларионов", "class_level": 7, "student_phone": "+998 90 321 00 11"})
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    assert r.status_code == 201, r.text
    assert seen and seen[0] == "lock", seen


# ------------------------------------------------------------------------------------------------------------------ 21.10: the queries of the preview do not grow with the leaves of today
def _queries_of_preview_with_leavers_today(w, n):
    from sqlalchemy import event

    from tests.ops_helpers import client

    names = [("Ушедшев", f"Имя{chr(1040 + i)}") for i in range(n)]
    for i, (last, first) in enumerate(names):
        s = stranger(w, f"u{n}-{i}", last, first, None, None)
        assert client(w, "admin").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{s.id}").status_code == 200, "added"
        assert client(w, "admin").delete(f"/api/v1/auth/org/groups/{w.G2.id}/students/{s.id}").status_code == 200, "left today"
    data = book([], [[last, first, 7, None, "7-Б"] for last, first in names])
    counter = []
    engine = w.db.get_bind()

    def spy(*_a):
        counter.append(1)

    event.listen(engine, "before_cursor_execute", spy)
    try:
        body = preview(w, data)
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    assert body["counts"]["students_pending"] == n and len(open_questions(body)) == n      # every one of them is a card: the student left 7-Б today and he has no phone
    return len(counter)


def test_21_10_the_queries_of_the_preview_do_not_grow_with_the_students_who_left_today(w):
    """Before: ~10.7 queries per student (the transfer check and ``would_undo`` were asked again by every card, line and text: 35 for 3, 131 for 12).  Now ``return_kind`` is asked once per (student, group), the
    transfers of all the stays are ONE query; what is left per student who left today is the 4 reads of ``leave_undo.would_undo`` itself (the rule of the money, not touched here)."""
    few, many = _queries_of_preview_with_leavers_today(w, 3), _queries_of_preview_with_leavers_today(w, 12)
    assert many - few <= 4 * (12 - 3), (few, many)


# ------------------------------------------------------------------------------------------------------------------ 21.11: the words «обе» only where there are two groups
def test_21_11_the_second_step_with_two_earlier_groups_and_the_common_question_say_every_group(w):
    from tests.ops_helpers import client

    from tests.ops_helpers import new_group

    fourth = new_group(w.db, w.org, w.ids, "g4", "Д-4", w.A, [], max_students=10)
    w.db.commit()
    x = stranger(w, "x", "Двугруппов", "Фарид", w.G3, None)
    assert client(w, "admin").post(f"/api/v1/auth/org/groups/{fourth.id}/students/{x.id}", params={"mode": "add"}, json={}).status_code == 200
    body = preview(w, book([], [["Двугруппов", "Фарид", 9, "+998 90 123 45 67", "7-Б"]]))
    (q,) = body["questions"]
    (step,) = q["second_steps"]
    assert step["question"] == "Он уже ходит в «8-В», «Д-4». Добавить его и в «7-Б»?"
    assert [o["label"] for o in step["options"]] == ["Да — будет ходить и в «7-Б»; платить будет за каждую группу", "Нет — оставить как есть"]
    assert "обе" not in q["result_lines"]["same:add"] and "обе" not in q["summary"]["same:add"]
    stranger(w, "y", "Одногруппов", "Азиз", w.G3, None)
    bulk = preview(w, book([], [["Одногруппов", "Азиз", 9, None, "7-Б"]]))
    (b,) = bulk["questions"]
    assert b["kind"] == "identity_bulk" and b["options"][0]["label"] == "Да, это они — будут ходить и в группы из файла; платить будут за каждую группу"
    assert not [o for o in b["options"] if "обе" in o["label"]]


# ------------------------------------------------------------------------------------------------------------------ 21.12: «the group has no price» = not a single row of its history
def test_21_12_no_price_is_no_row_at_all_and_a_price_that_starts_later_is_a_price():
    from datetime import date
    from uuid import uuid4

    from src.auth.pricing import GroupBook, PriceBooks, group_has_no_price

    bare, later, free, old = uuid4(), uuid4(), uuid4(), uuid4()
    books = PriceBooks({later: GroupBook([(date(2099, 1, 1), 500_000)]), free: GroupBook([(date(2020, 1, 1), 0)]), old: GroupBook([(date(2000, 1, 1), 1), (date(2026, 1, 1), 2)])}, {})
    assert [group_has_no_price(books, g) for g in (bare, later, free, old)] == [True, False, False, False]

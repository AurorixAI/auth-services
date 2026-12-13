"""ALGO-80 step 4, SPEC 26 (the last pack): ONE set of the rows of one soft name, the cancelled switch, the strict key and «e» at the start of a word, the lesson that closed between the preview and the write.

World D0 as in ``test_import_questions_pg.py`` (today Wed 21.10.2026 14:00): 7-Б holds Ахмедов Тимур and Рашидова Малика with no phones, 8-В holds Каримов Азиз with +998 90 111 22 00, 9-А is full."""
import pytest

from tests.import_q_helpers import OTHER, active_memberships, both_q, by_kind, preview, send, settle
from tests.test_import_existing_group_pg import book, needs_pg, pairs, pg_session, w, clock  # noqa: F401
from tests.test_import_questions_pg import live_groups, people, stranger

pytestmark = needs_pg


def apart(q):
    """The answer «every row of the question is another student»."""
    return {"partition": [[r] for r in q["rows"]]}


# ------------------------------------------------------------------------------------------------------------------ 26.1: ONE set of the rows of a name
def test_26_1_the_scenario_row_3_and_row_4_of_the_same_name_are_never_two_new_cards_in_silence(w):
    """S (Ахмедов Тимур, no phone) is in 7-Б.  Row 2 (7-Б) is «counted as the same»; row 3 (7-Б) is the second row of the name; row 4 (8-В) is answered «other students» in the common question.
    Rows 3 and 4 may be ONE new student or two: that is asked, in the same question as the row 2 (the anchor)."""
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"]])
    decisions, pv = settle(w, data, by_kind(identity_bulk=OTHER, file_pair=apart))
    questions = [q for q in pv["questions"] if q["kind"] == "file_pair"]
    assert [q["rows"] for q in questions] == [[2, 3, 4]]      # ONE question for the whole name: the anchor (row 2) and both rows that may become a new student
    assert pv["counts"]["students_pending"] == 0 and pv["counts"]["students_new"] == 2
    before = len(people(w, "Ахмедов"))
    cm = send(w, "commit", data, decisions).json()
    assert cm["ok"] is True and len(people(w, "Ахмедов")) == before + 2      # the person said «three different students»: two new cards (the row 2 is the student of the group)


def test_26_1_the_scenario_rows_3_and_4_are_one_new_student_when_the_person_says_so(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"]])
    pv, cm, _ = both_q(w, data, by_kind(identity_bulk=OTHER, file_pair={"partition": [[2], [3, 4]]}))
    timurs = [s for s in people(w, "Ахмедов") if s.first_name == "Тимур"]
    assert len(timurs) == 2 and cm["counts"]["students_new"] == 1      # S + ONE new student who goes to both groups
    assert live_groups(w, "Ахмедов", "Тимур") == ["7-Б", "7-Б", "8-В"]      # S in 7-Б; the new student in 7-Б and 8-В


def two_anchors(w):
    """One name has a student of the centre in each of two groups (7-Б and 8-В, no phones); the file has two rows of the name in each group."""
    stranger(w, "t2", "Ахмедов", "Тимур", w.G3, None)
    return book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"], ["Ахмедов", "Тимур", 7, None, "8-В"]])


def test_26_1_two_anchors_in_two_groups_and_a_second_row_in_each_are_one_question_and_the_second_rows_may_be_one_new_student(w):
    data = two_anchors(w)
    body = preview(w, data)
    assert [(q["kind"], q["rows"]) for q in body["questions"]] == [("file_pair", [2, 3, 4, 5])] and body["counts"]["students_new"] == 0
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"partition": [[2], [3, 5], [4]]}))
    assert cm["counts"]["students_new"] == 1 and live_groups(w, "Ахмедов", "Тимур") == ["7-Б", "7-Б", "8-В", "8-В"]


def test_26_1_two_anchors_each_second_row_is_the_repeat_of_its_own_student(w):
    pv, cm, _ = both_q(w, two_anchors(w), by_kind(file_pair={"partition": [[2, 3], [4, 5]]}))
    assert cm["counts"]["students_new"] == 0 and pairs(cm["skipped"]) == [(2, "ALREADY_IN_GROUP"), (3, "DUPLICATE_IN_FILE"), (4, "ALREADY_IN_GROUP"), (5, "DUPLICATE_IN_FILE")]


def test_26_1_a_student_of_the_centre_of_one_group_is_never_the_same_as_a_row_of_another_group(w):
    """Row 4 (8-В) said «another student» about the student of 7-Б; the question does not offer him as «the same» to it, and an answer that joins them is QUESTIONS_INVALID (27.2), nothing is written."""
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"]])
    decisions, pv = settle(w, data, by_kind(identity_bulk=OTHER, file_pair=apart))
    (q,) = [q for q in pv["questions"] if q["kind"] == "file_pair"]
    assert [o["key"] for o in q["row_choices"][1]["options"]] == ["same_as:3", "other"]      # row 4: another student, or the same as row 3; never «the same as row 2» (the student of 7-Б)
    before = active_memberships(w)
    bad = {**decisions, "answers": {**decisions["answers"], q["id"]: {"partition": [[2, 4], [3]]}}}
    r = send(w, "commit", data, bad).json()
    assert r["ok"] is False and r["issues"][0]["code"] == "QUESTIONS_INVALID" and r["issues"][0]["message"] == "Строки 2 и 4 не могут быть одним учеником. Выберите другой вариант" and active_memberships(w) == before


# ------------------------------------------------------------------------------------------------------------------ 26.2: a cancelled switch does not make the write loop
def test_26_2_giving_a_row_back_does_not_make_the_switch_of_the_neighbour_a_changed_question(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"]])
    both = preview(w, data, {"plan_token": "", "answers": {}, "overrides": {"2": "other", "3": "other"}})
    assert both["presumed"] == [] and [q["rows"] for q in both["questions"]] == [[2, 3]]      # both are «another student»: the pair of two new rows is asked
    back = {"plan_token": "", "answers": {}, "overrides": {"3": "other"}}      # the person gives row 2 back: row 3 is a second row, its switch has nothing to switch
    body = preview(w, data, back)
    assert body["ok"] is True and [p["row"] for p in body["presumed"]] == [2] and [q["rows"] for q in body["questions"]] == [[2, 3]]
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"choice": "different"}), overrides={"3": "other"})
    assert cm["ok"] is True and cm["counts"]["students_new"] == 1


def test_26_2_a_switch_of_a_row_that_is_not_in_the_file_or_has_no_candidate_is_still_a_changed_question(w):
    data = book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"]])
    token = preview(w, data)["plan_token"]      # the REAL token of the preview: only the switch is what stops the write
    for key in ("9", "2"):      # row 9 is not in the file; row 2 is a name nobody of the centre has
        before = active_memberships(w)
        r = send(w, "commit", data, {"plan_token": token, "answers": {}, "overrides": {key: "other"}}).json()
        assert r["ok"] is False and r["issues"][0]["code"] == "QUESTIONS_CHANGED" and active_memberships(w) == before, key


# ------------------------------------------------------------------------------------------------------------------ 26.3: «e» at the start of a word is «э» in the strict key
def test_26_3_a_latin_erkin_with_the_same_phone_is_the_student_of_the_centre_and_a_cyrillic_erkin_with_the_letter_e_is_asked(w):
    stranger(w, "er", "Каримов", "Эркин", None, "+998 90 555 44 33")
    pv, cm, _ = both_q(w, book([], [["Karimov", "Erkin", 9, "90 555 44 33", "7-Б"]]), by_kind())
    assert pv["questions"] == [] and cm["counts"]["students_enrolled"] == 1 and cm["counts"]["students_new"] == 0 and len(people(w, "Каримов")) == 3      # 3 = Алишер, Азиз, Эркин
    stranger(w, "er2", "Юнусов", "Эркин", None, "+998 90 777 66 55")
    body = preview(w, book([], [["Юнусов", "Еркин", 9, "90 777 66 55", "7-Б"]]))
    assert [q["kind"] for q in body["questions"]] == ["identity"]      # the soft key finds him, the strict key does not confirm: a question, never a silent enrolment


# ------------------------------------------------------------------------------------------------------------------ 26.4: the words (no «обе» where a student may have more than one earlier group)
def test_26_4_the_common_question_and_the_line_of_the_choice_say_each_group_not_both(w):
    from tests.import_q_helpers import by_kind as _unused  # noqa: F401
    stranger(w, "t", "Тимуров", "Ренат", w.G3, "+998 93 777 66 55")
    one = preview(w, book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"]]))
    (q1,) = one["questions"]
    assert [o["label"] for o in q1["options"]] == ["Да — будет ходить и в группу из файла; платить будет за каждую группу", "Нет, не добавлять"]
    many = preview(w, book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"], ["Тимуров", "Ренат", 8, "93 777 66 55", "7-Б"], ["Каримов", "Алишер", 8, None, "7-Б"]]))
    (q,) = [x for x in many["questions"] if x["kind"] == "second_group_bulk"]
    assert q["options"][0]["label"] == "Да, всех — каждый будет ходить и в группу из файла; платить будет за каждую группу"
    texts = [o["label"] for o in q["options"]] + list(q["summary"].values())
    chosen = preview(w, book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"], ["Тимуров", "Ренат", 8, "93 777 66 55", "7-Б"]]),
                     {"plan_token": "", "answers": {}, "overrides": {}})
    (qb,) = chosen["questions"]
    by_one = preview(w, book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"], ["Тимуров", "Ренат", 8, "93 777 66 55", "7-Б"]]),
                     {"plan_token": chosen["plan_token"], "answers": {qb["id"]: {"choice": "by_one", "selected_rows": [2, 3]}}, "overrides": {}})
    state = by_one["questions"][0]["state_text"]
    assert state == "Выбрано 2 из 2 — двое будут ходить и в группу из файла; платить будут за каждую группу"
    assert not [t for t in texts + [state] if "обе" in t.lower()]


def test_26_4_the_card_of_the_transfer_of_today_names_every_current_group_and_the_refusal_is_keep_as_is(w):
    from tests.ops_helpers import client, new_group

    fourth = new_group(w.db, w.org, w.ids, "g4", "Д-4", w.A, [], max_students=10)
    w.db.commit()
    moved = client(w, "owner").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.s6.id}", params={"mode": "transfer"}, json={"from_group_id": str(w.G3.id)})
    assert moved.status_code == 200, moved.text
    assert client(w, "admin").post(f"/api/v1/auth/org/groups/{fourth.id}/students/{w.s6.id}", params={"mode": "add"}, json={}).status_code == 200
    body = preview(w, book([], [["Каримов", "Азиз", 8, "+998901112200", "8-В"]]))
    (q,) = body["questions"]
    assert q["question"] == "Сегодня его перевели из «8-В» в «7-Б», «Д-4». Добавить снова в «8-В»?"
    assert [o["label"] for o in q["options"]] == ["Да — будет ходить и в «8-В»; платить будет за каждую группу", "Нет — оставить как есть"]
    assert "обе" not in " ".join(list(q["result_lines"].values()) + list(q["summary"].values()))


def test_26_4_an_empty_token_has_its_own_words_and_the_same_code(w):
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"]])
    before = active_memberships(w)
    r = send(w, "commit", data, {"plan_token": "", "answers": {}, "overrides": {}}).json()
    assert r["ok"] is False and [(i["code"], i["message"]) for i in r["issues"]] == [("QUESTIONS_CHANGED", "Сначала проверьте файл ещё раз: ответы на вопросы не получены")]
    assert active_memberships(w) == before
    r = send(w, "commit", data, {"plan_token": "wrong", "answers": {}, "overrides": {}}).json()      # a wrong token stays «the data changed»
    assert [(i["code"], i["message"]) for i in r["issues"]] == [("QUESTIONS_CHANGED", "Данные в центре изменились — ответьте ещё раз")]


# ------------------------------------------------------------------------------------------------------------------ 26.5: no ``would_undo`` for a student moved out of the group today
def test_26_5_would_undo_is_not_asked_for_a_student_moved_out_of_the_group_today(w, monkeypatch):
    from src.auth import import_people, leave_undo
    from tests.ops_helpers import client

    moved = client(w, "owner").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.s6.id}", params={"mode": "transfer"}, json={"from_group_id": str(w.G3.id)})
    assert moved.status_code == 200, moved.text
    asked = []
    real = leave_undo.would_undo
    monkeypatch.setattr(import_people.leave_undo, "would_undo", lambda *a, **k: asked.append(a) or real(*a, **k))
    body = preview(w, book([], [["Каримов", "Азиз", 8, "+998901112200", "8-В"]]))
    assert [q["kind"] for q in body["questions"]] == ["identity"] and asked == []      # the card «Сегодня его перевели…» needs no answer of ``would_undo``
    asked.clear()
    stranger(w, "q", "Уходов", "Ильхом", w.G3, "+998 90 600 70 80")
    from tests.ops_helpers import client as _c
    assert _c(w, "admin").delete(f"/api/v1/auth/org/groups/{w.G3.id}/students/{people(w, 'Уходов')[0].id}").status_code in (200, 204)
    preview(w, book([], [["Уходов", "Ильхом", 8, "90 600 70 80", "8-В"]]))
    assert len(asked) == 1      # a student who LEFT today (not moved) still asks it, once


# ------------------------------------------------------------------------------------------------------------------ 26.7: the rest
def test_26_7_three_groups_one_anchor_and_a_second_row_in_each_other_group_are_one_question_and_may_be_one_new_student(w):
    """Row 2 (7-Б) is the anchor, row 3 (7-Б) the second row; rows 4 (8-В) and 5 (Д-4) answered «other students».  Rows 3, 4, 5 may be ONE student in three groups; the anchor is never offered to rows 4 and 5."""
    from tests.ops_helpers import new_group

    new_group(w.db, w.org, w.ids, "g4", "Д-4", w.A, [], max_students=10)
    w.db.commit()
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"], ["Ахмедов", "Тимур", 7, None, "Д-4"]])
    decisions, pv = settle(w, data, by_kind(identity_bulk=OTHER, file_pair=apart))
    (q,) = [x for x in pv["questions"] if x["kind"] == "file_pair"]
    assert q["rows"] == [2, 3, 4, 5]
    assert [o["key"] for o in q["row_choices"][1]["options"]] == ["same_as:3", "other"] and [o["key"] for o in q["row_choices"][2]["options"]] == ["same_as:3", "other", "same_as:4"]
    pv, cm, _ = both_q(w, data, by_kind(identity_bulk=OTHER, file_pair={"partition": [[2], [3, 4, 5]]}))
    assert cm["counts"]["students_new"] == 1 and live_groups(w, "Ахмедов", "Тимур") == ["7-Б", "7-Б", "8-В", "Д-4"]
    assert pairs(cm["skipped"]) == [(2, "ALREADY_IN_GROUP")]


def test_26_7_a_card_hidden_by_a_lesson_at_the_preview_appears_when_the_lesson_has_closed_and_the_write_stops_with_the_pending_question(w):
    from datetime import datetime  # noqa: F401
    from src.models.auth import GroupAttendance
    from tests.test_import_existing_group_pg import open_lesson

    stranger(w, "x", "Свободов", "Фарид", None, None)      # no groups, no phone: the row with a phone is a card
    data = book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"]])
    open_lesson(w, w.G2)      # the lesson of 7-Б is open at the preview: nothing can be done in this group - no card on the screen
    body = preview(w, data)
    assert body["questions"] == [] and body["counts"]["students_pending"] == 0 and [(s["row"], s["code"]) for s in body["skipped"]] == [(2, "LESSON_IN_PROGRESS")]
    decisions = {"plan_token": body["plan_token"], "answers": {}, "overrides": {}}
    w.db.expire_all()
    for lesson in w.db.query(GroupAttendance).filter_by(group_id=w.G2.id).all():      # the lesson is closed before «Подтвердить»
        lesson.status = "completed"
    w.db.commit()
    before = active_memberships(w)
    r = send(w, "commit", data, decisions).json()
    assert r["ok"] is False and [(i["code"], i["message"]) for i in r["issues"]] == [("QUESTIONS_PENDING", "Ответьте на все вопросы по файлу — ничего не записано")]
    assert [q["kind"] for q in r["questions"]] == ["identity"] and r["counts"]["students_pending"] == 1 and active_memberships(w) == before      # the card is shown now, nothing is written


def test_26_1_two_second_rows_with_ONE_phone_in_two_anchored_groups_are_asked_not_merged_in_silence(w):
    """The second rows of the name carry one phone, one is in 7-Б and one in 8-В, each group holds a student of that name (no phone): each may be the student of its group - asked, never merged."""
    stranger(w, "t2", "Ахмедов", "Тимур", w.G3, None)
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, "+998 90 123 45 67", "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"], ["Ахмедов", "Тимур", 7, "90 123 45 67", "8-В"]])
    body = preview(w, data)
    assert [(q["kind"], q["rows"]) for q in body["questions"]] == [("file_pair", [2, 3, 4, 5])] and body["counts"]["students_new"] == 0
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"partition": [[2], [3, 5], [4]]}))
    assert cm["counts"]["students_new"] == 1 and live_groups(w, "Ахмедов", "Тимур") == ["7-Б", "7-Б", "8-В", "8-В"]

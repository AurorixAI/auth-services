"""ALGO-80 step 4, SPEC 27 (the micro pack): the rows that differ by an extra word with ONE phone, the contradictory answer of a set of three, several students of the centre of one name, the common question and
two rows of one name in a group, the anchors in ``file_pair``.

World D0 as in ``test_import_questions_pg.py`` (today Wed 21.10.2026 14:00): 7-Б holds Ахмедов Тимур and Рашидова Малика with no phones, 8-В holds Каримов Азиз with +998 90 111 22 00."""
import pytest

from tests.ops_helpers import new_group
from tests.import_q_helpers import OTHER, active_memberships, both_q, by_kind, preview, send, settle
from tests.test_import_existing_group_pg import book, needs_pg, pg_session, w, clock  # noqa: F401
from tests.test_import_questions_pg import people, stranger

pytestmark = needs_pg
PHONE = "+998 90 777 88 99"


# ------------------------------------------------------------------------------------------------------------------ 27.1: an extra word and one phone are one question, never two cards in silence
@pytest.mark.parametrize("groups", [("7-Б", "8-В"), ("7-Б", "7-Б")])
def test_27_1_rows_that_differ_by_a_patronymic_with_one_phone_in_an_empty_centre_are_one_question(w, groups):
    data = book([], [["Саидов", "Бобур", 7, PHONE, groups[0]], ["Саидов", "Бобур Рустамович", 7, PHONE, groups[1]]])
    body = preview(w, data)
    assert [(q["kind"], q["rows"]) for q in body["questions"]] == [("file_pair", [2, 3])]
    assert body["counts"]["students_pending"] == 2 and body["counts"]["students_new"] == 0
    before = active_memberships(w)
    cm = send(w, "commit", data, {"plan_token": body["plan_token"], "answers": {}, "overrides": {}}).json()      # a write without the answer writes nothing
    assert cm["ok"] is False and cm["issues"][0]["code"] == "QUESTIONS_PENDING" and active_memberships(w) == before and people(w, "Саидов") == []


def test_27_1_the_answer_one_student_makes_one_card(w):
    data = book([], [["Саидов", "Бобур", 7, PHONE, "7-Б"], ["Саидов", "Бобур Рустамович", 7, PHONE, "8-В"]])
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"choice": "same"}))
    assert len(people(w, "Саидов")) == 1 and cm["counts"]["students_new"] == 1


def test_27_1_the_answer_different_makes_two_cards(w):
    data = book([], [["Саидов", "Бобур", 7, PHONE, "7-Б"], ["Саидов", "Бобур Рустамович", 7, PHONE, "8-В"]])
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"choice": "different"}))
    assert len(people(w, "Саидов")) == 2 and cm["counts"]["students_new"] == 2


def test_27_1_with_a_student_of_the_centre_of_the_short_name_and_another_phone_the_two_rows_are_still_one_question(w):
    """The centre has Саидов Бобур with another phone: row 2 is asked about him (a card); answered «another student», it and row 3 (the long name, the phone of row 2) are ONE pair question."""
    stranger(w, "sb", "Саидов", "Бобур", None, "+998 91 000 00 01")
    data = book([], [["Саидов", "Бобур", 7, PHONE, "7-Б"], ["Саидов", "Бобур Рустамович", 7, PHONE, "8-В"]])
    decisions, pv = settle(w, data, by_kind(identity=OTHER, file_pair={"choice": "same"}))
    assert [q["rows"] for q in pv["questions"] if q["kind"] == "file_pair"] == [[2, 3]] and pv["counts"]["students_pending"] == 0


# ------------------------------------------------------------------------------------------------------------------ 27.2: a chain of answers that the rule forbids
def chain_world(w):
    """Row 2 holds the student of 7-Б (the anchor), row 3 is a second row of 7-Б, row 4 is a row of 8-В: row 4 may be «the same as 3» when asked about alone, never in a chain through the anchor."""
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"]])
    decisions, pv = settle(w, data, by_kind(identity_bulk=OTHER, file_pair=lambda q: {"partition": [[r] for r in q["rows"]]}))
    (q,) = [q for q in pv["questions"] if q["kind"] == "file_pair"]
    return data, decisions, q["id"]


def row_keys(body, row):
    (q,) = [q for q in body["questions"] if q["kind"] == "file_pair"]
    return [o["key"] for c in q["row_choices"] if c["row"] == row for o in c["options"]]


def with_answer(decisions, qid, partition):
    return {**decisions, "answers": {**decisions["answers"], qid: {"partition": partition}}}


def test_27_2_a_row_is_not_offered_a_variant_that_makes_a_forbidden_student_with_the_answers_already_given(w):
    data, decisions, qid = chain_world(w)
    assert row_keys(preview(w, data, with_answer(decisions, qid, [])), 4) == ["same_as:3", "other"]      # nothing answered: as in 26.1
    draft = preview(w, data, with_answer(decisions, qid, [[2, 3]]))      # row 3 is answered «the same as 2»
    assert row_keys(draft, 4) == ["other"] and not any(i["code"].startswith("QUESTIONS_") for i in draft["issues"])
    assert [q["answered"] for q in draft["questions"] if q["kind"] == "file_pair"] == [False] and draft["counts"]["students_pending"] == 2


def test_27_2_the_rows_that_follow_a_row_travel_with_it(w):
    data, decisions, qid = chain_world(w)
    body = preview(w, data, with_answer(decisions, qid, [[3, 4]]))      # rows 3 and 4 are one student: row 3 cannot be «the same as 2» (row 4 would join the anchor)
    assert row_keys(body, 3) == ["other"] and "same_as:3" in row_keys(body, 4)


def test_27_2_the_answered_question_keeps_the_chosen_variants(w):
    data, decisions, qid = chain_world(w)
    body = preview(w, data, with_answer(decisions, qid, [[2, 3], [4]]))
    assert row_keys(body, 3) == ["same_as:2", "other"] and row_keys(body, 4) == ["other"]


@pytest.mark.parametrize("partition,rows", [([[2, 3, 4]], (2, 4)), ([[2, 4], [3]], (2, 4))])
def test_27_2_a_whole_answer_with_a_forbidden_student_is_questions_invalid_and_writes_nothing(w, partition, rows):
    data, decisions, qid = chain_world(w)
    bad = with_answer(decisions, qid, partition)
    shown = preview(w, data, bad)
    assert [(i["code"], i["level"]) for i in shown["issues"] if i["code"].startswith("QUESTIONS_")] == [("QUESTIONS_INVALID", "warning")]
    before, cards = active_memberships(w), len(people(w, "Ахмедов"))
    r = send(w, "commit", data, bad).json()
    assert r["ok"] is False and [(i["code"], i["message"]) for i in r["issues"]] == [("QUESTIONS_INVALID", f"Строки {rows[0]} и {rows[1]} не могут быть одним учеником. Выберите другой вариант")]
    assert active_memberships(w) == before and len(people(w, "Ахмедов")) == cards and r["counts"]["students_pending"] == 2
    assert any(q["kind"] == "file_pair" for q in r["questions"])      # the questions come back, the person answers again


def test_27_2_two_anchors_in_one_student_name_both_rows(w):
    stranger(w, "t2", "Ахмедов", "Тимур", w.G3, None)
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"], ["Ахмедов", "Тимур", 7, None, "8-В"]])
    body = preview(w, data)
    (q,) = body["questions"]
    r = send(w, "commit", data, {"plan_token": body["plan_token"], "answers": {q["id"]: {"partition": [[2, 4], [3, 5]]}}, "overrides": {}}).json()
    assert [(i["code"], i["message"]) for i in r["issues"]][0][0] == "QUESTIONS_INVALID" and "Строки 2 и 4" in r["issues"][0]["message"]


# ------------------------------------------------------------------------------------------------------------------ 27.3: two students of the centre of one name in the group, the phone does not tell them apart
def twins(w):
    return stranger(w, "t2", "Ахмедов", "Тимур", w.G2, None)      # the second Ахмедов Тимур in 7-Б (the first is of the world)


def test_27_3_two_students_of_the_name_in_the_group_are_a_card_with_a_choice_never_the_first_by_date(w):
    twins(w)
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"]])
    body = preview(w, data)
    assert body["presumed"] == [] and [(q["kind"], q["rows"]) for q in body["questions"]] == [("identity", [2])] and body["counts"]["students_pending"] == 1
    (q,) = body["questions"]
    assert len(q["options"]) == 3 and q["options"][-1]["key"] == "other" and q["question"] == "Это кто-то из них?"
    assert len(q["compare"]) == 3      # the row of the file and both students of the centre


def test_27_3_the_chosen_student_is_the_one_who_stays_and_another_student_is_a_new_card(w):
    twin = twins(w)
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"]])
    before = len(people(w, "Ахмедов"))
    pv, cm, _ = both_q(w, data, by_kind(identity=lambda q: {"choice": str(twin.id)}))
    assert pv["counts"]["students_new"] == 0 and cm["counts"]["students_unchanged"] == 1 and len(people(w, "Ахмедов")) == before
    pv, cm, _ = both_q(w, data, by_kind(identity=OTHER))
    assert cm["counts"]["students_new"] == 1 and len(people(w, "Ахмедов")) == before + 1


def test_27_3_one_student_of_the_name_in_the_group_is_still_counted_as_the_same_without_a_question(w):
    body = preview(w, book([], [["Ахмедов", "Тимур", 7, None, "7-Б"]]))
    assert [p["row"] for p in body["presumed"]] == [2] and body["questions"] == []


def test_27_3_as_many_rows_as_students_of_the_name_in_the_group_ask_nothing_a_repeat_of_the_file(w):
    twins(w)
    body = preview(w, book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"]]))
    assert body["questions"] == [] and [p["row"] for p in body["presumed"]] == [2, 3] and body["counts"]["students_pending"] == 0


# ------------------------------------------------------------------------------------------------------------------ 27.4: the common question never takes a second row of one name of one group
def bulk_world(w):
    return stranger(w, "yu", "Юсупов", "Алишер", w.G3, None)      # in 8-В, no phone


def test_27_4_a_second_row_of_the_name_of_a_group_is_a_card_of_its_own_not_a_member_of_the_common_question(w):
    bulk_world(w)
    data = book([], [["Юсупов", "Алишер", 7, None, "7-Б"], ["Юсупов", "Алишер", 7, None, "7-Б"]])
    body = preview(w, data)
    kinds = sorted((q["kind"], tuple(q["rows"])) for q in body["questions"])
    assert kinds == [("identity", (3,)), ("identity_bulk", (2,))] and body["counts"]["students_pending"] == 2


def test_27_4_the_answer_yes_these_are_they_does_not_turn_the_second_row_into_a_silent_duplicate(w):
    bulk_world(w)
    data = book([], [["Юсупов", "Алишер", 7, None, "7-Б"], ["Юсупов", "Алишер", 7, None, "7-Б"]])
    first = preview(w, data)
    (bulk,) = [q for q in first["questions"] if q["kind"] == "identity_bulk"]
    decisions = {"plan_token": first["plan_token"], "answers": {bulk["id"]: {"choice": "add"}}, "overrides": {}}
    pv = preview(w, data, decisions)
    assert pv["counts"]["students_pending"] == 1      # the card of row 3 still waits: the common answer did not decide it
    before = active_memberships(w)
    r = send(w, "commit", data, decisions).json()
    assert r["ok"] is False and r["issues"][0]["code"] == "QUESTIONS_PENDING" and active_memberships(w) == before
    cards = len(people(w, "Юсупов"))
    pv, cm, _ = both_q(w, data, by_kind(identity_bulk={"choice": "add"}, identity=OTHER))      # the person says row 3 is another student: a new card, nothing lost
    assert cm["counts"]["students_new"] == 1 and cm["counts"]["students_enrolled"] == 2 and len(people(w, "Юсупов")) == cards + 1


def test_27_4_rows_of_one_name_in_different_groups_stay_in_the_common_question(w):
    bulk_world(w)
    new_group(w.db, w.org, w.ids, "g10", "10-Г", w.A, [])
    w.db.commit()
    body = preview(w, book([], [["Юсупов", "Алишер", 7, None, "7-Б"], ["Юсупов", "Алишер", 7, None, "10-Г"]]))
    assert [(q["kind"], q["rows"]) for q in body["questions"]] == [("identity_bulk", [2, 3])]


# ------------------------------------------------------------------------------------------------------------------ 27.5: the anchors of a file_pair
def test_27_5_an_anchor_has_no_row_to_choose_and_is_named_by_the_centre_not_by_a_row_of_the_file(w):
    stranger(w, "t2", "Ахмедов", "Тимур", w.G3, None)
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"], ["Ахмедов", "Тимур", 7, None, "8-В"]])
    (q,) = preview(w, data)["questions"]
    assert q["rows"] == [2, 3, 4, 5] and [c["row"] for c in q["row_choices"]] == [3, 5]      # the anchors (rows 2 and 4) are not asked about, only the rows of the file that may be them
    lines = {(c["label"], c["text"].split(" · ")[0]) for c in q["compare"]}
    assert lines == {("В центре", "7-Б"), ("В центре", "8-В"), ("Строка 3", "7-Б"), ("Строка 5", "8-В")}
    assert [o["label"] for o in q["row_choices"][0]["options"]] == ["Тот же, что ученик центра — 7-Б", "Другой ученик"]
    assert [o["joins_row"] for o in q["row_choices"][0]["options"]] == [2, None]      # the row of the anchor is still what the answer names


def test_27_5_a_pair_without_an_anchor_keeps_its_lines_by_rows(w):
    (q,) = preview(w, book([], [["Новиков", "Ильдар", 7, "+998 90 123 45 67", "7-Б"], ["Новиков", "Ильдар", 7, None, "8-В"]]))["questions"]
    assert [c["label"] for c in q["compare"]] == ["Строка 2", "Строка 3"]

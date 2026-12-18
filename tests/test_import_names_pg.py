"""ALGO-78 S-V5 (IMPORT_NAMES_THEORY §5, §6; SPEC 70.1): the names written otherwise at the import, through the SAME handles a screen uses (the preview with the answers, then the write), and the mass buttons that must not join two children.

World D0 (``build_d0``): 9-А (3 of 3, full), 7-Б, 8-В (Каримов Азиз +998 90 111 22 00, class 8), 5-В in the archive.  The cards of the tests are made with ``stranger`` (the cards of a centre), the files with ``book``."""
import pytest

from src.models.auth import Student

from tests.ops_helpers import new_group
from tests.import_q_helpers import answer_with, both_q, empty, preview, put_answer, row_keys, send
from tests.test_import_existing_group_pg import book, clock, in_group, needs_pg, pairs, pg_session, w  # noqa: F401  (fixtures and helpers of the matrix)
from tests.test_import_matches_pg import P1, P2, live_groups, people, row_of, stranger

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


def situation(body, key):
    return next((s for s in body["situations"] if s["key"] == key), None)


def action(body, key, label):
    s = situation(body, key)
    return next((a for a in s["actions"] if a["label"] == label), None) if s else None


def pressed(w, data, body, key, label):
    """The person presses a mass button: its ready answers go back to the server with the plan token; returns the new preview (and the decisions)."""
    d = empty()
    d["plan_token"] = body["plan_token"]
    for row, answer in action(body, key, label)["answers"].items():
        put_answer(d, int(row), **answer)
    return preview(w, data, d), d


# ------------------------------------------------------------------------------------------------------------------ §6: what changes for the people
def test_s6_written_otherwise_without_a_phone_is_a_question_with_both_writings_not_a_silent_new_student(w):
    stranger(w, "x", "Исламов", "Шахрух", None, None)
    pv = preview(w, book([], [["Islomov", "Shohruh", 9, None, "7-Б"]]))
    (e,) = pv["review"]
    assert (e["view"], e["situation"], e["situation_title"], e["required"], e["chosen"]) == ("compare", "similar_spelling", "Похожий ученик есть, имя написано иначе", True, None)
    assert e["full_name"] == "Islomov Shohruh" and e["similar"][0]["text"].startswith("Исламов Шахрух")      # both writings stand side by side
    assert [o["key"].split(":")[0] for o in e["options"]] == ["student", "new"]
    _pv, cm, _d = both_q(w, book([], [["Islomov", "Shohruh", 9, None, "7-Б"]]), answer_with("student"))
    assert len(people(w, "Исламов")) == 1 and live_groups(w, "Исламов") == ["7-Б"] and cm["counts"]["students_new"] == 0
    _pv, cm, _d = both_q(w, book([], [["Islomov", "Shohruh", 9, None, "8-В"]]), answer_with("new"))
    assert len(people(w, "Islomov")) == 1 and cm["counts"]["students_new"] == 1


def test_s6_the_same_with_an_equal_phone_is_a_question_not_a_new_student_with_a_yellow_line(w):
    stranger(w, "x", "Исламов", "Шахрух", None, P1)
    pv = preview(w, book([], [["Islomov", "Shohruh", 9, "90 555 44 33", "7-Б"]]))
    (e,) = pv["review"]
    assert e["situation"] == "similar_spelling" and e["required"] and e["chosen"] is None and pv["counts"]["students_new"] == 0


def test_s6_a_patronymic_on_one_side_only_is_a_question(w):
    stranger(w, "x", "Каримов", "Фарход", None, None)
    pv = preview(w, book([], [["Karimov", "Farhod Rustam o'g'li", 9, None, "7-Б"]]))
    (e,) = pv["review"]
    assert e["situation"] == "similar_spelling" and e["chosen"] is None


def test_s6_the_student_is_in_the_group_already_the_question_has_no_default_and_he_is_there_after_the_answer(w):
    stranger(w, "x", "Исламов", "Шахрух", w.G2, None)
    data = book([], [["Islomov", "Shohruh", 9, None, "7-Б"]])
    pv = preview(w, data)
    (e,) = pv["review"]
    assert e["chosen"] is None and e["chosen_by"] is None and e["required"] and e["situation"] == "similar_spelling" and pv["counts"]["students_pending"] == 1
    _pv, cm, _d = both_q(w, data, answer_with("student"))
    assert pairs(cm["skipped"]) == [(2, "ALREADY_IN_GROUP")] and cm["counts"]["students_new"] == 0 and len(people(w, "Исламов")) == 1


def test_s6_the_group_is_full_and_the_student_is_in_it_the_answer_is_not_needed_and_the_words_say_he_is_there(w):
    data = book([], [["Qorimov", "Alisher", 9, None, "9-А"]])      # 9-А: 3 of 3, Каримов Алишер is in it
    pv = preview(w, data)
    assert pv["counts"]["students_pending"] == 0 and pv["counts"]["students_new"] == 0 and pv["ok"] is True
    (e,) = pv["review"]
    assert e["required"] is False and e["result"] == "Похожий ученик уже в группе; новых группа сейчас не принимает"
    (skip,) = pv["skipped"]
    assert skip["row"] == 2 and skip["message"] == "Похожий ученик уже в группе; новых группа сейчас не принимает"
    d = empty()
    put_answer(d, 2, key=e["row_key"], who=option_student(e))
    again = preview(w, data, d)
    assert pairs(again["skipped"]) == [(2, "ALREADY_IN_GROUP")]      # «Это он» = «уже в группе»


def option_student(e):
    return next(o["key"] for o in e["options"] if o["key"].startswith("student:"))


def test_s6_the_twins_of_one_family_with_one_phone_are_two_children_as_before(w):
    stranger(w, "x", "Каримов", "Хасан", None, P1)
    pv, cm, _ = both_q(w, book([], [["Каримов", "Хусан", 9, "90 555 44 33", "7-Б"]]))
    assert pv["review"] == [] and cm["counts"]["students_new"] == 1


def test_s6_two_writings_of_one_child_in_the_file_are_a_question_the_same_as_row_n(w):
    data = book([], [["Исламов", "Шахрух", 9, None, "7-Б"], ["Islomov", "Shohruh", 9, None, "8-В"]])
    pv = preview(w, data)
    (e,) = pv["review"]
    assert (e["row"], e["situation"], e["chosen"]) == (3, "similar_row", None) and [o["key"] for o in e["options"]] == ["row:2", "new"]
    _pv, cm, _d = both_q(w, data, answer_with("row"))
    assert cm["counts"]["students_new"] == 1 and live_groups(w, "Исламов") == ["7-Б", "8-В"]


def test_s6_200_in_latin_against_200_russian_cards_the_button_closes_them_all_and_no_new_card_is_made(w):
    last = "Абдуллаев Бекмуратов Валиев Гафуров Дадабоев Ержанов Жураев Зокиров Исмоилов Каюмов".split()
    first = "Азиз Бахтиёр Вали Гулом Дилшод Эркин Жасур Зафар Икром Камол Ломон Мансур Нодир Олим Парвиз Рустам Сардор Тимур Умид Фарход".split()
    latin = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s",
             "т": "t", "у": "u", "ф": "f", "х": "x", "ч": "ch", "ш": "sh", "э": "e", "ю": "yu", "я": "ya"}
    to_latin = lambda t: "".join(latin.get(c.lower(), c) for c in t).capitalize()
    pairs_of = [(last[i % 10], first[i // 10]) for i in range(200)]
    for i, (l, f) in enumerate(pairs_of):
        stranger(w, f"b{i}", l, f, None, None)
    data = book([["Большая-1", 9, None, 100], ["Большая-2", 9, None, 100]], [[to_latin(l), to_latin(f), 9, None, f"Большая-{1 + i // 100}"] for i, (l, f) in enumerate(pairs_of)])
    before = w.db.query(Student).filter_by(org_id=w.org.id).count()
    pv = preview(w, data)
    assert pv["counts"]["students_pending"] == 200 and pv["counts"]["students_new"] == 0
    asked = sum(x["count"] for x in pv["situations"] if x["key"] in ("similar", "similar_spelling"))
    assert asked == 200
    d = _decisions_of(w, data)      # the person presses «Это они» on every list until nothing is left to take
    left = preview(w, data, d)
    assert left["counts"]["students_pending"] == 0 and left["counts"]["students_new"] == 0
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is True and cm["counts"]["students_new"] == 0 and cm["counts"]["students_enrolled"] == 200 and w.db.query(Student).filter_by(org_id=w.org.id).count() == before


def _decisions_of(w, data):
    """Presses «Это они» on every list until nothing is left to take; returns the decisions that carry all the answers."""
    d = empty()
    for _ in range(6):
        body = preview(w, data, d)
        d["plan_token"] = body["plan_token"]
        taken = False
        for key in ("similar", "similar_spelling"):
            a = action(body, key, "Это они")
            if a:
                for row, answer in a["answers"].items():
                    put_answer(d, int(row), **answer)
                taken = True
        if not taken:
            return d
    return d


# ------------------------------------------------------------------------------------------------------------------ §5: the mass buttons do not join two children
def test_s5_two_namesakes_one_card_the_button_takes_neither(w):
    stranger(w, "x", "Исламов", "Шахрух", None, None)
    pv = preview(w, book([], [["Islomov", "Shohruh", 9, None, "7-Б"], ["Islomov", "Shohruh", 9, None, "7-Б"]]))
    assert action(pv, "similar_spelling", "Это они") is None
    assert action(pv, "similar_spelling", "Новые ученики")["scope_text"] == "Для всех 2:"


def test_s5_a_confirmed_row_beside_it_the_button_does_not_take_the_row(w):
    stranger(w, "x", "Исламов", "Шахрух", None, P1)
    pv = preview(w, book([], [["Исламов", "Шахрух", 9, "90 555 44 33", "7-Б"], ["Islomov", "Shohruh", 9, None, "7-Б"]]))      # row 2 is HE by the phone (rule 1)
    assert [e["row"] for e in pv["review"]] == [3] and action(pv, "similar_spelling", "Это они") is None


def test_s5_a_row_already_in_the_group_beside_it_the_button_does_not_take_the_row(w):
    stranger(w, "x", "Исламов", "Шахрух", w.G2, None)
    pv = preview(w, book([], [["Исламов", "Шахрух", 9, None, "7-Б"], ["Islomov", "Shohruh", 9, None, "8-В"]]))      # row 2 is «already in the group» by the default
    assert action(pv, "similar_spelling", "Это они") is None and action(pv, "similar", "Это они") is None


def test_s5_the_phones_contradict_the_button_does_not_take_the_row(w):
    stranger(w, "x", "Исламов", "Шахрух", None, P1)
    pv = preview(w, book([], [["Islomov", "Shohruh", 9, "90 555 44 34", "7-Б"]]))
    assert row_of(pv, 2)["situation"] == "similar_spelling" and action(pv, "similar_spelling", "Это они") is None
    assert P2


def test_s5_a_phone_missing_on_one_side_does_not_contradict(w):
    stranger(w, "x", "Исламов", "Шахрух", None, P1)
    pv = preview(w, book([], [["Islomov", "Shohruh", 9, None, "7-Б"]]))
    assert action(pv, "similar_spelling", "Это они")["scope_text"] == "Для всех 1:"


@pytest.mark.parametrize("card,row,taken", [(5, 9, False), (9, 5, False), (5, 6, True), (9, 10, True), (5, 5, True)])
def test_s5_the_class_differs_by_more_than_one_the_button_does_not_take_the_row(w, card, row, taken):
    stranger(w, "x", "Исламов", "Шахрух", None, None, class_level=card)
    pv = preview(w, book([], [["Islomov", "Shohruh", row, None, "7-Б"]]))
    assert (action(pv, "similar_spelling", "Это они") is not None) is taken


def test_s5_an_archived_namesake_the_button_does_not_take_the_row(w):
    stranger(w, "x", "Исламов", "Шахрух", None, None)
    stranger(w, "y", "Исламов", "Шахрух", None, None, status="archived")
    pv = preview(w, book([], [["Islomov", "Shohruh", 9, None, "7-Б"]]))
    assert action(pv, "similar_spelling", "Это они") is None


def test_s5_a_guess_is_never_taken_by_the_button_one_by_one_only(w):
    stranger(w, "x", "Сабиров", "Азиз", None, None)      # the ONLY card alike to the row: nothing but the degree («by a guess») keeps the button off the row
    pv = preview(w, book([], [["Сабиров", "Азизжон", 9, None, "7-Б"]]))
    assert row_of(pv, 2)["situation"] == "similar_spelling" and action(pv, "similar_spelling", "Это они") is None
    assert action(pv, "similar_spelling", "Новые ученики") is not None


def test_s5_alike_only_through_a_third_row_is_not_taken(w):
    stranger(w, "x", "Каримов", "Азизжон", None, None)
    pv = preview(w, book([], [["Karimov", "Aziz", 9, None, "7-Б"], ["Karimov", "Azizbek", 9, None, "8-В"]]))      # row 3 ~ row 2 ~ the card; row 3 is not alike to the card itself
    taken = (action(pv, "similar_spelling", "Это они") or {"answers": {}})["answers"]
    assert "3" not in taken and "2" not in taken      # row 2 is alike to the card by a guess only


def test_s5_a_manual_answer_is_never_overwritten_by_a_button(w):
    stranger(w, "x", "Исламов", "Шахрух", None, None)
    stranger(w, "y", "Рахимов", "Жасур", None, None)
    data = book([], [["Islomov", "Shohruh", 9, None, "7-Б"], ["Rohimov", "Jasur", 9, None, "7-Б"]])
    pv = preview(w, data)
    d = empty()
    d["plan_token"] = pv["plan_token"]
    put_answer(d, 2, key=row_of(pv, 2)["row_key"], who="new")
    pv = preview(w, data, d)
    same, fresh = action(pv, "similar_spelling", "Это они"), action(pv, "similar_spelling", "Новые ученики")
    assert list(same["answers"]) == ["3"] and same["scope_text"] == "Для 1 из 2:"
    assert list(fresh["answers"]) == ["3"] and fresh["scope_text"] == "Для 1 из 2:"
    assert row_of(pv, 2)["chosen"] == "new" and row_of(pv, 2)["chosen_by"] == "answer"


def test_s5_one_child_in_two_groups_of_the_file_both_rows_are_taken_and_he_gets_both_groups(w):
    stranger(w, "x", "Исламов", "Шахрух", None, None)
    data = book([], [["Islomov", "Shohruh", 9, None, "7-Б"], ["Islomov", "Shohruh", 9, None, "8-В"]])
    pv = preview(w, data)
    assert sorted(action(pv, "similar_spelling", "Это они")["answers"]) == ["2", "3"]
    again, d = pressed(w, data, pv, "similar_spelling", "Это они")
    assert again["counts"]["students_pending"] == 0
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is True and cm["counts"]["students_new"] == 0 and live_groups(w, "Исламов") == ["7-Б", "8-В"] and len(people(w, "Исламов")) == 1


def test_s5_the_same_rows_button_one_group_none_two_groups_taken(w):
    pv = preview(w, book([], [["Исламов", "Шахрух", 9, None, "7-Б"], ["Islomov", "Shohruh", 9, None, "7-Б"]]))
    assert row_of(pv, 3)["situation"] == "similar_row" and action(pv, "similar_row", "Это одни и те же") is None
    data = book([], [["Исламов", "Шахрух", 9, None, "7-Б"], ["Islomov", "Shohruh", 9, None, "8-В"]])
    pv = preview(w, data)
    assert list(action(pv, "similar_row", "Это одни и те же")["answers"]) == ["3"]
    cm = send(w, "commit", data, pressed(w, data, pv, "similar_row", "Это одни и те же")[1]).json()
    assert cm["ok"] is True and cm["counts"]["students_new"] == 1


def test_s5_the_same_rows_button_a_third_row_alike_to_one_of_them_stops_it(w):
    pv = preview(w, book([], [["Исламов", "Шахрух", 9, None, "7-Б"], ["Islomov", "Shohruh", 9, None, "8-В"], ["Islomov", "Shohruh", 9, None, "9-А"]]))
    assert action(pv, "similar_row", "Это одни и те же") is None      # one exact outcome: the third row is alike to one of the two, so the button is gone
    assert [(e["row"], e["situation"], e["required"]) for e in pv["review"]] == [(3, "similar_row", True), (4, "similar_row", False)]


# ------------------------------------------------------------------------------------------------------------------ SPEC 69.1 / 70.1 (4): the words of the two active groups with one name do not depend on the order of creation
def test_s4_the_text_of_two_active_groups_with_one_name_names_the_same_one_in_any_order_of_creation(w):
    from tests.test_import_existing_group_pg import post
    new_group(w.db, w.org, w.ids, "dup2", "дубль ", w.A, [])      # the lower-case one is made FIRST
    new_group(w.db, w.org, w.ids, "dup1", "Дубль", w.A, [])
    w.db.commit()
    out = post(w, "preview", book([], [["Новиков", "Ильдар", 9, None, "Дубль"]])).json()
    assert [i["message"] for i in out["issues"]] == ["В центре несколько активных групп с названием «Дубль». Переименуйте одну из них или отправьте лишнюю в архив."]


# ------------------------------------------------------------------------------------------------------------------ S-V6 73.1: an EQUAL strict key is never «not alike» (theory §3), through the handles of the screen
FOUR = [("Поляков", "Иван", "Polyakov", "Ivan"), ("Гулямов", "Азиз", "Gulyamov", "Aziz"), ("Саидов", "Нилюфар", "Saidov", "Nilyufar"), ("Любимов", "Анвар", "Lyubimov", "Anvar")]


@pytest.mark.parametrize("ru_last,ru_first,la_last,la_first", FOUR)
def test_s61_the_same_phone_and_a_card_in_another_group_is_the_question_of_the_second_group_not_a_new_student(w, ru_last, ru_first, la_last, la_first):
    stranger(w, "x", ru_last, ru_first, w.G3, P1)
    data = book([], [[la_last, la_first, 9, "90 555 44 33", "7-Б"]])
    pv = preview(w, data)
    (e,) = pv["review"]
    assert e["situation"] == "second_group" and e["view"] == "short" and e["required"] and e["chosen"] is None and pv["counts"]["students_new"] == 0, e["situation"]
    _pv, cm, _d = both_q(w, data, answer_with("student", second="add"))
    assert len(people(w, ru_last)) == 1 and len(people(w, la_last)) == 0 and cm["counts"]["students_new"] == 0 and live_groups(w, ru_last) == ["7-Б", "8-В"]


@pytest.mark.parametrize("ru_last,ru_first,la_last,la_first", FOUR)
def test_s61_without_a_phone_it_is_a_question_not_a_silent_new_student(w, ru_last, ru_first, la_last, la_first):
    stranger(w, "x", ru_last, ru_first, None, None)
    data = book([], [[la_last, la_first, 9, None, "7-Б"]])
    pv = preview(w, data)
    (e,) = pv["review"]
    assert e["situation"] == "similar" and e["required"] and e["chosen"] is None and pv["counts"]["students_new"] == 0
    _pv, cm, _d = both_q(w, data, answer_with("student"))
    assert len(people(w, ru_last)) == 1 and cm["counts"]["students_new"] == 0 and live_groups(w, ru_last) == ["7-Б"]


# ------------------------------------------------------------------------------------------------------------------ S-V6 73.4: «one child in two groups» is judged against the student (or the row) the button puts them on
def test_s64_a_row_of_another_group_that_contradicts_the_student_is_not_the_same_child_the_button_takes_neither(w):
    stranger(w, "x", "Исламов", "Шахрух", w.G3, P1)
    data = book([], [["Islomov", "Shohruh", 9, None, "7-Б"], ["Islomov", "Shohruh", 9, "90 555 44 34", "8-В"]])      # the second row has the phone P2: not the child of the card with P1
    pv = preview(w, data)
    answers = (action(pv, "similar_spelling", "Это они") or {"answers": {}})["answers"]
    assert answers == {}, answers
    data = book([], [["Islomov", "Shohruh", 9, None, "7-Б"], ["Islomov", "Shohruh", 9, "90 555 44 33", "8-В"]])      # the same phone P1: one child in two groups, both rows are taken
    pv = preview(w, data)
    assert sorted(action(pv, "similar_spelling", "Это они")["answers"]) == ["2", "3"]


# ------------------------------------------------------------------------------------------------------------------ S-V6 73.5: «Похожий уже в группе» is for a SPELLING only; a guess is the plain «нет мест»
def test_s65_a_group_that_is_full_and_a_student_in_it_alike_only_by_a_guess_is_the_plain_no_seats(w):
    data = book([], [["Каримов", "Алишержон", 9, None, "9-А"]])      # 9-А is 3 of 3, Каримов Алишер is in it: the ending -жон on one side is a GUESS
    pv = preview(w, data)
    messages = {s["message"] for s in pv["skipped"]}
    assert messages and "Похожий ученик уже в группе; новых группа сейчас не принимает" not in messages and any("нет мест" in m for m in messages), messages

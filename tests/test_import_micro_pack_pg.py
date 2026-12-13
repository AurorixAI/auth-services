"""ALGO-80 step 4, SPEC 27 (the micro pack): the rows that differ by an extra word with ONE phone, the contradictory answer of a set of three, several students of the centre of one name, the common question and
two rows of one name in a group, the anchors in ``file_pair``.

World D0 as in ``test_import_questions_pg.py`` (today Wed 21.10.2026 14:00): 7-Б holds Ахмедов Тимур and Рашидова Малика with no phones, 8-В holds Каримов Азиз with +998 90 111 22 00."""
import pytest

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

"""ALGO-80 step 5 (SPEC 29, 30, 32, 34): the check of the matches of the import - the rules 1-5 and the default, cell by cell, the repeat of a file, the second file of «another subject», the three refusals of the write.

World D0 (today Wed 21.10.2026 14:00): 9-А (3 of 3, nobody has a phone), 7-Б (Ахмедов Тимур, Рашидова Малика, no phones), 8-В (Каримов Азиз, +998 90 111 22 00), 5-В in the archive.
Every test runs the file through the preview, answers the rows of ``review`` the way a screen would (the preview repeated with ``decisions``) and writes - ``both_q`` checks «preview + answers = write»."""
from datetime import date, datetime, timedelta

import pytest

from src.models.auth import Group, Student, StudentAudit, StudentGroup

from tests.import_q_helpers import answer_with, both_q, empty, preview, put_answer, send, settle
from tests.ops_helpers import client, new_group, new_student  # noqa: F401
from tests.test_import_existing_group_pg import (  # noqa: F401  (fixtures and helpers of the matrix)
    active_memberships, book, build_d0, clock, in_group, needs_pg, open_lesson, pairs, pg_session, post, w,
)

pytestmark = needs_pg
P1 = "+998 90 555 44 33"
P2 = "+998 90 555 44 34"


def live_groups(w, last, first=None):
    w.db.expire_all()
    q = w.db.query(Group.name).join(StudentGroup, StudentGroup.group_id == Group.id).join(Student, Student.id == StudentGroup.student_id).filter(
        Student.org_id == w.org.id, Student.last_name == last, StudentGroup.is_active.is_(True))
    if first:
        q = q.filter(Student.first_name == first)
    return sorted(name for (name,) in q.all())


def people(w, last):
    w.db.expire_all()
    return w.db.query(Student).filter_by(org_id=w.org.id, last_name=last).order_by(Student.created_at, Student.id).all()


def journal(w, student):
    w.db.expire_all()
    return [a.action for a in w.db.query(StudentAudit).filter_by(student_id=student.id).order_by(StudentAudit.created_at).all()]


def stranger(w, key, last, first, group=None, phone=None, **kw):
    """A student of the centre; the cards are added one minute after another, so that their order (by the day of the card) is the order of the calls, not of random ids."""
    s = new_student(w.db, w.org, w.ids, key, last, first, group, phone=phone, **kw)
    w._cards = getattr(w, "_cards", 0) + 1
    s.created_at = datetime(2026, 9, 1, 3, 0) + timedelta(minutes=w._cards)
    w.db.commit()
    return s


def row_of(body, n):
    return next(e for e in body["review"] if e["row"] == n)


# ------------------------------------------------------------------------------------------------------------------ rule 1: the same strict key and the same phone
def test_r1_one_student_of_the_centre_with_the_same_name_and_phone_is_he_without_a_question(w):
    stranger(w, "x", "Рахимов", "Жасур", None, P1)
    pv, cm, _ = both_q(w, book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б"]]))
    assert pv["review"] == [] and cm["counts"]["students_enrolled"] == 1 and cm["counts"]["students_new"] == 0 and live_groups(w, "Рахимов") == ["7-Б"]


def test_r1_he_is_already_in_the_group_nothing_is_written_and_nothing_is_asked(w):
    stranger(w, "x", "Рахимов", "Жасур", w.G2, P1)
    pv, cm, _ = both_q(w, book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б"]]))
    assert pv["review"] == [] and pairs(cm["skipped"]) == [(2, "ALREADY_IN_GROUP")]


def test_r1_a_student_in_other_groups_is_a_short_row_and_rule_5_asks_the_second_group(w):
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"]])
    pv = preview(w, data)
    (e,) = pv["review"]
    assert (e["view"], e["required"], e["chosen"], e["situation"], e["situation_title"]) == ("short", True, None, "second_group", "Уже ходят в другие группы")
    assert e["file_line"] == "8-В → 7-Б" and e["second"]["question"] == "Он уже ходит в «8-В». Добавить и в «7-Б»?" and [o["label"] for o in e["second"]["options"]] == ["Добавить", "Не добавлять"]
    assert pv["counts"]["students_pending"] == 1 and pv["counts"]["students_enrolled"] == 0
    assert pv["situations"][0]["note"] == "Каждый, кого добавите, будет ходить в обе свои группы и платить за каждую"
    _pv, cm, _d = both_q(w, data, answer_with(second="skip"))
    assert pairs(cm["skipped"]) == [(2, "SECOND_GROUP_DECLINED")] and live_groups(w, "Каримов", "Азиз") == ["8-В"]
    _pv, cm, _d = both_q(w, data, answer_with(second="add"))
    assert cm["counts"]["students_enrolled"] == 1 and live_groups(w, "Каримов", "Азиз") == ["7-Б", "8-В"]


def test_r1_two_live_students_with_the_same_name_and_phone_are_asked_between_them(w):
    stranger(w, "x1", "Рахимов", "Жасур", None, P1)
    stranger(w, "x2", "Рахимов", "Жасур", None, P1)
    pv = preview(w, book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б"]]))
    (e,) = pv["review"]
    assert e["view"] == "compare" and e["required"] and e["chosen"] is None and [o["key"].split(":")[0] for o in e["options"]] == ["student", "student", "new"]
    assert len({o["label"] for o in e["options"]}) == 3 and all(o["label"].startswith("Это он — В центре") for o in e["options"][:2])
    assert [s["label"] for s in e["similar"]] == ["В центре 1", "В центре 2"]


def test_r1_only_an_archived_student_is_he_and_the_row_is_not_added(w):
    stranger(w, "x", "Рахимов", "Жасур", None, P1, status="archived")
    pv, cm, _ = both_q(w, book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б"]]))
    assert pv["review"] == [] and pairs(cm["skipped"]) == [(2, "STUDENT_ARCHIVED")] and len(people(w, "Рахимов")) == 1


# ------------------------------------------------------------------------------------------------------------------ rule 2: the same strict key and phone above in the file
def test_r2_a_second_row_of_the_same_person_in_one_group_is_a_repeat(w):
    pv, cm, _ = both_q(w, book([], [["Новиков", "Ильдар", 7, P1, "7-Б"], ["Новиков", "Ильдар", 7, "90 555 44 33", "7-Б"]]))
    assert pv["review"] == [] and pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE")] and cm["counts"]["students_new"] == 1


def test_r2_the_same_person_in_two_groups_is_one_new_student_without_a_question(w):
    pv, cm, _ = both_q(w, book([], [["Новиков", "Ильдар", 7, P1, "7-Б"], ["Новиков", "Ильдар", 7, "90 555 44 33", "8-В"]]))
    assert pv["review"] == [] and cm["counts"]["students_new"] == 1 and cm["counts"]["students_enrolled"] == 2 and live_groups(w, "Новиков") == ["7-Б", "8-В"]
    assert [i["code"] for i in pv["issues"] if i["code"] == "TWO_GROUPS_IN_FILE"] == ["TWO_GROUPS_IN_FILE"]


def test_r2_a_student_of_the_centre_without_groups_in_two_groups_of_the_file_needs_the_consent_for_the_second(w):
    x = stranger(w, "x", "Рахимов", "Жасур", None, P1)
    data = book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б"], ["Рахимов", "Жасур", 9, "90 555 44 33", "8-В"]])
    pv = preview(w, data)
    (e,) = pv["review"]      # the first row is the enrolment (no question), the second is the consent (34.4)
    assert e["row"] == 3 and e["view"] == "short" and e["second"]["question"] == "Он уже ходит в «7-Б». Добавить и в «8-В»? В файле он указан в группах «7-Б», «8-В»." and pv["counts"]["students_pending"] == 1
    _pv, cm, _d = both_q(w, data, answer_with(second="skip"))
    assert pairs(cm["skipped"]) == [(3, "SECOND_GROUP_DECLINED")] and live_groups(w, "Рахимов") == ["7-Б"]
    _pv, cm, _d = both_q(w, data, answer_with(second="add"))
    assert live_groups(w, "Рахимов") == ["7-Б", "8-В"] and cm["counts"]["students_enrolled"] == 1


# ------------------------------------------------------------------------------------------------------------------ rule 3: nobody similar
def test_r3_nobody_of_this_name_is_a_new_student_without_a_question(w):
    pv, cm, _ = both_q(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б"]]))
    assert pv["review"] == [] and pv["situations"] == [] and cm["counts"]["students_new"] == 1


# ------------------------------------------------------------------------------------------------------------------ rule 4: similar, not confirmed
def test_r4_the_name_of_a_student_of_the_centre_without_a_phone_is_asked_and_both_answers_work(w):
    x = stranger(w, "x", "Свободов", "Фарид", None, None)
    data = book([], [["Свободов", "Фарид", 9, None, "7-Б"]])
    pv = preview(w, data)
    (e,) = pv["review"]
    assert e["view"] == "compare" and e["required"] and e["chosen"] is None and e["chosen_by"] is None and e["situation_title"] == "Похожий ученик уже есть в центре"
    assert [o["label"] for o in e["options"]] == ["Это он", "Новый ученик"] and e["question"] == "Это он или новый ученик?" and e["file_line"] == "телефон не указан · 9 класс"
    assert e["similar"][0]["label"] == "В центре" and e["similar"][0]["text"].startswith("без группы · телефон не указан")
    assert pv["counts"]["students_pending"] == 1 and pv["counts"]["students_enrolled"] == 0
    _pv, cm, d = both_q(w, data, answer_with("student"))
    assert cm["counts"]["students_new"] == 0 and live_groups(w, "Свободов") == ["7-Б"] and journal(w, x) == ["import_same_student"]
    stranger(w, "y", "Орлов", "Тимур", None, None)
    _pv, cm, d = both_q(w, book([], [["Орлов", "Тимур", 9, None, "7-Б"]]), answer_with("new"))
    assert len(people(w, "Орлов")) == 2 and cm["counts"]["students_new"] == 1
    assert "import_other_student" in journal(w, people(w, "Орлов")[1])


def test_r4_a_row_above_is_offered_and_the_answer_makes_one_student_or_two(w):
    data = book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Новиков", "Ильдар", 7, None, "8-В"]])
    pv = preview(w, data)
    (e,) = pv["review"]      # row 2 is the first of the name: new, no question; row 3 is asked
    assert e["row"] == 3 and e["situation"] == "similar_row" and [o["key"] for o in e["options"]] == ["row:2", "new"] and e["options"][0]["label"] == "Тот же, что строка 2"
    assert e["similar"][0]["label"] == "Строка 2"
    _pv, cm, _d = both_q(w, data, answer_with("row"))
    assert len(people(w, "Новиков")) == 1 and live_groups(w, "Новиков") == ["7-Б", "8-В"] and cm["counts"]["students_new"] == 1
    other = book([], [["Петров", "Иван", 7, None, "7-Б"], ["Петров", "Иван", 7, None, "8-В"]])
    _pv, cm, _d = both_q(w, other, answer_with("new"))
    assert len(people(w, "Петров")) == 2 and cm["counts"]["students_new"] == 2      # «Новый ученик» for the second row: a card each


def test_r4_the_same_name_in_one_group_twice_is_answered_as_a_repeat_or_as_two_students(w):
    data = book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]])
    assert row_of(preview(w, data, put_answer(empty(), 3, who="row:2")), 3)["result"] == "Повтор — эту строку не учитываем"
    pv, cm, _ = both_q(w, data, answer_with("row"))
    assert pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE")] and len(people(w, "Новиков")) == 1
    stranger(w, "x", "Свободов", "Фарид", None, None)
    twice = book([], [["Свободов", "Фарид", 9, None, "7-Б"], ["Свободов", "Фарид", 9, None, "7-Б"]])
    d = put_answer(put_answer(empty(), 2, who=f"student:{people(w, 'Свободов')[0].id}"), 3, who="row:2")
    shown = preview(w, twice, d)
    assert row_of(shown, 2)["result"] == "Добавим в «7-Б». Строка 3 — повтор, не учитываем." and pairs(shown["skipped"]) == [(3, "DUPLICATE_IN_FILE")]


def test_r4_extra_words_with_the_same_phone_are_a_question_and_the_name_of_the_student_is_shown(w):
    stranger(w, "x", "Саидов", "Азиз", None, P1)
    data = book([], [["Саидов", "Азиз Рустамович", 9, "90 555 44 33", "7-Б"]])
    (e,) = preview(w, data)["review"]
    assert e["options"][0]["label"] == "Это он" and e["similar"][0]["text"].startswith("Саидов Азиз · ")
    both_q(w, data, answer_with("new"))
    assert len(people(w, "Саидов")) == 2


def test_r4_yo_and_e_with_one_phone_is_a_candidate_never_a_confirmation(w):
    stranger(w, "x", "Семенов", "Петр", None, P1)
    (e,) = preview(w, book([], [["Семёнов", "Пётр", 9, "90 555 44 33", "7-Б"]]))["review"]
    assert e["required"] and e["chosen"] is None      # equal phones do not make it the default: the student is not in the group yet


def test_r4_a_latin_erkin_with_the_same_phone_is_the_student_and_a_cyrillic_erkin_with_the_letter_e_is_asked(w):
    stranger(w, "x", "Каримов", "Эркин", None, P1)
    pv = preview(w, book([], [["Karimov", "Erkin", 7, "90 555 44 33", "7-Б"], ["Каримов", "Еркин", 7, "90 555 44 33", "8-В"]]))
    assert [e["row"] for e in pv["review"]] == [3] and pv["counts"]["students_enrolled"] == 1      # row 2: the strict key of «Erkin» is «Эркин» - rule 1; row 3: «Еркин» is a candidate only


def test_r4_an_archived_student_is_an_option_with_its_own_words_and_the_row_is_not_added(w):
    stranger(w, "x", "Свободов", "Фарид", None, None, status="archived")
    data = book([], [["Свободов", "Фарид", 9, None, "7-Б"]])
    (e,) = preview(w, data)["review"]
    assert [o["label"] for o in e["options"]] == ["Это он — он в архиве, верните его в карточке", "Новый ученик"]
    _pv, cm, _d = both_q(w, data, answer_with("student"))
    assert pairs(cm["skipped"]) == [(2, "STUDENT_ARCHIVED")] and cm["review"][0]["result"] == "Он в архиве. Верните его из архива в карточке — сейчас не добавляем"


def test_r4_two_similar_students_are_told_apart_by_their_groups_and_then_by_a_number(w):
    stranger(w, "a", "Орлов", "Тимур", w.G2, None)
    stranger(w, "b", "Орлов", "Тимур", w.G1, None)
    (e,) = preview(w, book([], [["Орлов", "Тимур", 9, None, "8-В"]]))["review"]
    assert [o["label"] for o in e["options"]] == ["Это он — из группы «7-Б»", "Это он — из группы «9-А»", "Новый ученик"]
    stranger(w, "c", "Юсупов", "Алим", w.G2, None)
    stranger(w, "d", "Юсупов", "Алим", w.G2, "+998 90 000 00 01")
    (e,) = preview(w, book([], [["Юсупов", "Алим", 9, None, "8-В"]]))["review"]
    assert e["options"][0]["label"].startswith("Это он — В центре 1 (") and e["options"][1]["label"].startswith("Это он — В центре 2 (")


# ------------------------------------------------------------------------------------------------------------------ the default
def test_d_one_similar_student_already_in_the_group_is_the_default_and_the_repeat_asks_nothing(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"]])
    pv = preview(w, data)
    (e,) = pv["review"]
    assert (e["chosen"], e["chosen_by"], e["required"], e["situation"], e["situation_title"]) == (f"student:{w.s4.id}", "default", False, "already_here", "Уже в этой группе: 1 — повторно не добавляем")
    assert pv["counts"]["students_pending"] == 0 and pv["counts"]["students_unchanged"] == 1 and e["result"] == "Уже в этой группе — повторно не добавляем"
    cm = send(w, "commit", data).json()      # no token and only a default row: the write goes on and writes nothing
    assert cm["ok"] is True and pairs(cm["skipped"]) == [(2, "ALREADY_IN_GROUP")]


def test_d_the_default_can_be_changed_to_a_new_student(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"]])
    d = put_answer(empty(), 2, who="new")
    pv = preview(w, data, d)
    (e,) = pv["review"]
    assert e["chosen"] == "new" and e["chosen_by"] == "answer" and e["result"] == "Создадим новую карточку. В группе будет два ученика с одинаковым именем; на экзамене они вводят свой ID ученика"
    d["plan_token"] = pv["plan_token"]
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is True and cm["counts"]["students_new"] == 1 and len(people(w, "Ахмедов")) == 2


def test_d_the_same_file_again_asks_nothing_when_the_first_upload_made_the_card_without_a_phone(w):
    data = book([], [["Новиков", "Ильдар", 7, None, "7-Б"]])
    both_q(w, data)
    again = preview(w, data)
    assert [e["required"] for e in again["review"]] == [False] and again["counts"]["students_pending"] == 0 and again["counts"]["students_unchanged"] == 1


@pytest.mark.parametrize("why", ["phones_differ", "two_in_the_group", "another_row_in_the_group", "he_is_in_another_group"])
def test_d_no_default_when(w, why):
    if why == "phones_differ":
        stranger(w, "x", "Орлов", "Тимур", w.G2, P1)
        rows = [["Орлов", "Тимур", 7, P2, "7-Б"]]
    elif why == "two_in_the_group":
        stranger(w, "x", "Орлов", "Тимур", w.G2, None)
        stranger(w, "y", "Орлов", "Тимур", w.G2, None)
        rows = [["Орлов", "Тимур", 7, None, "7-Б"]]
    elif why == "another_row_in_the_group":
        stranger(w, "x", "Орлов", "Тимур", w.G2, None)
        rows = [["Орлов", "Тимур", 7, None, "7-Б"], ["Орлов", "Тимур", 7, None, "7-Б"]]
    else:
        stranger(w, "x", "Орлов", "Тимур", w.G3, None)
        rows = [["Орлов", "Тимур", 7, None, "7-Б"]]
    body = preview(w, book([], rows))
    assert body["review"] and all(e["chosen_by"] is None for e in body["review"]) and body["counts"]["students_pending"] >= 1


def test_d_the_default_beats_a_full_group_and_an_open_lesson(w):
    pv = preview(w, book([], [["Каримов", "Алишер", 9, None, "9-А"]]))      # 9-А is full, Алишер is in it
    assert [(e["chosen_by"], e["required"]) for e in pv["review"]] == [("default", False)] and pairs(pv["skipped"]) == [(2, "ALREADY_IN_GROUP")]
    open_lesson(w, w.G2)
    pv = preview(w, book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Рахимов", "Жасур", 9, None, "7-Б"]]))
    assert pairs(pv["skipped"]) == [(2, "ALREADY_IN_GROUP"), (3, "LESSON_IN_PROGRESS")]


def test_d_a_row_that_would_be_asked_but_its_group_cannot_take_it_is_not_asked_and_not_offered(w):
    stranger(w, "x", "Орлов", "Тимур", None, None)
    pv = preview(w, book([], [["Орлов", "Тимур", 9, None, "9-А"], ["Орлов", "Тимур", 9, None, "7-Б"]]))      # 9-А is full
    assert pairs(pv["skipped"]) == [(2, "GROUP_FULL")]
    assert [e["row"] for e in pv["review"]] == [3] and [o["key"].split(":")[0] for o in pv["review"][0]["options"]] == ["student", "new"]      # row 2 is not offered as «строка 2»


# ------------------------------------------------------------------------------------------------------------------ rule 5 by the final person
def test_r5_a_new_student_in_two_groups_of_the_file_is_no_question_and_a_student_with_a_group_is(w):
    pv = preview(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Новиков", "Ильдар", 7, None, "8-В"]]))
    assert [e["row"] for e in pv["review"]] == [3]      # only the pair question, no second-group question for a NEW person
    d = put_answer(empty(), 3, who="row:2")
    after = preview(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Новиков", "Ильдар", 7, None, "8-В"]]), d)
    assert after["review"][0]["second"] is None and after["counts"]["students_pending"] == 0


def test_r5_the_consent_is_bound_to_the_student_and_an_answer_for_another_is_invalid(w):
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"]])
    pv = preview(w, data)
    d = put_answer(empty(), 2, second_group=f"add:{w.s4.id}")
    d["plan_token"] = pv["plan_token"]
    shown = preview(w, data, d)["review"][0]
    assert shown["second"]["chosen"] is None and shown["required"] and shown["result"] == "Ответ на строку 2 не подходит. Выберите вариант из списка"      # the preview: no choice and the words, not a refusal
    before = active_memberships(w)
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is False and cm["issues"][0]["code"] == "QUESTIONS_INVALID" and cm["issues"][0]["message"] == "Ответ на строку 2 не подходит. Выберите вариант из списка" and active_memberships(w) == before


def test_r5_he_was_moved_out_of_the_group_today_and_the_question_says_so(w):
    moved = client(w, "owner").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.s6.id}", params={"mode": "transfer"}, json={"from_group_id": str(w.G3.id)})
    assert moved.status_code == 200, moved.text
    (e,) = preview(w, book([], [["Каримов", "Азиз", 8, "+998901112200", "8-В"]]))["review"]
    assert e["second"]["question"] == "Он уже ходит в «7-Б». Сегодня его перевели из «8-В» в «7-Б». Добавить и в «8-В»?"


# ------------------------------------------------------------------------------------------------------------------ the second file of «another subject» and the actions of the situations
def test_a_second_file_for_another_subject_is_one_situation_and_its_actions_answer_every_row(w):
    names = [("Ахмедов", "Тимур"), ("Рашидова", "Малика")]
    data = book([], [[a, b, 7, None, "8-В"] for a, b in names])
    pv = preview(w, data)
    assert {e["situation"] for e in pv["review"]} == {"similar"} and pv["situations"][0]["count"] == 2 and [a["label"] for a in pv["situations"][0]["actions"]] == ["Это они", "Новые ученики"]
    assert pv["situations"][0]["actions"][0]["scope_text"] == "Для всех 2:"
    d = empty()
    for row, ans in pv["situations"][0]["actions"][0]["answers"].items():
        put_answer(d, int(row), **{k: v for k, v in ans.items() if v is not None})
    after = preview(w, data, d)
    assert [e["chosen"] for e in after["review"]] == [f"student:{w.s4.id}", f"student:{w.s5.id}"] and all(e["second"] is not None and e["required"] for e in after["review"])
    pv, cm, _ = both_q(w, data, answer_with("student", "add"))
    assert live_groups(w, "Ахмедов") == ["7-Б", "8-В"] and live_groups(w, "Рашидова") == ["7-Б", "8-В"]


def test_a_second_file_with_phones_is_the_situation_of_the_second_group_and_add_all_answers_every_row(w):
    stranger(w, "a", "Рахимов", "Азиз", w.G2, P1)
    stranger(w, "b", "Рашидов", "Тимур", w.G3, P2)
    data = book([], [["Рахимов", "Азиз", 7, P1, "9-А"], ["Рашидов", "Тимур", 7, P2, "7-Б"]])
    pv = preview(w, data)
    (s,) = pv["situations"]
    assert s["key"] == "second_group" and [a["label"] for a in s["actions"]] == ["Не добавлять никого", "Добавить всех 1"]      # 9-А is full: row 2 is skipped at once (nobody is asked about a group that cannot take him), only row 3 is asked
    assert s["count"] == 1
    d = empty()
    for row, ans in s["actions"][1]["answers"].items():
        put_answer(d, int(row), **{k: v for k, v in ans.items() if v is not None})
    d["plan_token"] = pv["plan_token"]
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is True and live_groups(w, "Рашидов") == ["7-Б", "8-В"]


# ------------------------------------------------------------------------------------------------------------------ the three refusals of the write
def test_f_a_write_without_the_answers_writes_nothing_and_gives_the_list(w):
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"], ["Новиков", "Ильдар", 7, None, "8-В"]])
    pv = preview(w, data)
    before = active_memberships(w)
    cm = send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {}}).json()
    assert cm["ok"] is False and cm["issues"][0]["code"] == "QUESTIONS_PENDING" and cm["counts"]["students_pending"] == 1 and [e["row"] for e in cm["review"] if e["required"]] == [2]
    assert active_memberships(w) == before and cm["plan_token"] == pv["plan_token"]


def test_f_the_centre_changed_between_the_preview_and_the_write(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "8-В"]])
    d = put_answer(empty(), 2, who=f"student:{w.s4.id}", second_group=f"add:{w.s4.id}")
    pv = preview(w, data, d)
    d["plan_token"] = pv["plan_token"]
    assert pv["counts"]["students_pending"] == 0
    stranger(w, "late", "Ахмедов", "Тимур", w.G1, None)      # another student of the name appeared
    before = active_memberships(w)
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is False and cm["issues"][0]["code"] == "QUESTIONS_CHANGED" and cm["issues"][0]["message"] == "Данные в центре изменились — ответьте ещё раз" and active_memberships(w) == before
    assert len(cm["review"][0]["options"]) == 3      # the list as it is now: two students and «new»


def test_f_a_token_of_another_file_and_an_empty_token_have_their_words(w):
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"]])
    other = preview(w, book([], [["Новиков", "Ильдар", 7, None, "8-В"]]))
    cm = send(w, "commit", data, {"plan_token": other["plan_token"], "answers": {}}).json()
    assert cm["issues"][0]["code"] == "QUESTIONS_CHANGED" and cm["issues"][0]["message"] == "Данные в центре изменились — ответьте ещё раз"
    cm = send(w, "commit", data, {"plan_token": "", "answers": {}}).json()
    assert cm["issues"][0]["code"] == "QUESTIONS_CHANGED" and cm["issues"][0]["message"] == "Сначала проверьте файл ещё раз: ответы на вопросы не получены"
    plain = send(w, "commit", book([], [["Новиков", "Ильдар", 7, None, "8-В"]])).json()
    assert plain["ok"] is True      # a file with no row in the list needs no token


def test_f_the_day_changed_between_the_preview_and_the_write(w, clock):
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"]])
    d = put_answer(empty(), 2, second_group=f"add:{w.s6.id}")
    d["plan_token"] = preview(w, data, d)["plan_token"]
    clock.set("2026-10-22 14:00")
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is False and cm["issues"][0]["code"] == "QUESTIONS_CHANGED"


def test_f_an_answer_that_is_not_an_option_of_its_row_is_invalid_and_writes_nothing(w):
    stranger(w, "x", "Свободов", "Фарид", None, None)
    data = book([], [["Свободов", "Фарид", 9, None, "7-Б"]])
    pv = preview(w, data)
    d = put_answer(empty(), 2, who="row:7")
    d["plan_token"] = pv["plan_token"]
    shown = preview(w, data, d)["review"][0]
    assert shown["chosen"] is None and shown["required"] and shown["result"] == "Ответ на строку 2 не подходит. Выберите вариант из списка"
    before = active_memberships(w)
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is False and cm["issues"][0]["code"] == "QUESTIONS_INVALID" and active_memberships(w) == before
    d = put_answer(d, 2, who="new")      # an answer to a row that is not in the list is ignored
    put_answer(d, 9, who="new")
    assert send(w, "commit", data, d).json()["ok"] is True


# ------------------------------------------------------------------------------------------------------------------ the rest of the rules of the plan, kept from step 4
def test_g_the_phone_of_another_name_is_a_calm_line(w):
    stranger(w, "bro", "Юсупов", "Бекзод", w.G1, "+998 90 000 00 77")
    pv = preview(w, book([], [["Юсупов", "Нодир", 8, "90 000 00 77", "7-Б"]]))
    assert [(i["row"], i["message"]) for i in pv["issues"] if i["code"] == "PHONE_SHARED"] == [(2, "Этот телефон уже указан у ученика «Юсупов Бекзод»")] and pv["review"] == []


def test_h_a_student_without_groups_joined_another_group_between_the_plan_and_the_write_is_not_added(w, monkeypatch):
    from src.auth import import_ops

    x = stranger(w, "x", "Рахимов", "Жасур", None, P1)
    real = import_ops.build_plan

    def plan_then_enrol(*a, **k):
        plan = real(*a, **k)
        assert client(w, "admin").post(f"/api/v1/auth/org/groups/{w.G3.id}/students/{x.id}").status_code == 200
        return plan

    monkeypatch.setattr(import_ops, "build_plan", plan_then_enrol)
    out = send(w, "commit", book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]])).json()
    assert out["ok"] is True and pairs(out["skipped"]) == [(2, "IN_OTHER_GROUP")] and out["counts"]["students_enrolled"] == 1
    assert out["skipped"][0]["message"] == "Ученик уже есть в центре и состоит в группе «8-В». Перевод выполните вручную — при переводе переносятся оплаты" and live_groups(w, "Рахимов") == ["8-В"]


def test_h_a_second_group_whose_student_changed_groups_at_the_write_is_not_added(w, monkeypatch):
    from src.auth import import_ops

    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"]])
    decisions, _pv = settle(w, data, answer_with(second="add"))
    real = import_ops.build_plan

    def plan_then_move(*a, **k):
        plan = real(*a, **k)
        w.db.query(StudentGroup).filter_by(student_id=w.s6.id, group_id=w.G3.id).update({"is_active": False})
        w.db.add(StudentGroup(student_id=w.s6.id, group_id=w.G2.id, is_active=True))      # in 7-Б already: the same group as the row
        w.db.commit()
        return plan

    monkeypatch.setattr(import_ops, "build_plan", plan_then_move)
    out = send(w, "commit", data, decisions).json()
    assert out["ok"] is True and pairs(out["skipped"]) == [(2, "ALREADY_IN_GROUP")]


def test_h_membership_conflict_is_already_in_the_group_and_rule_refusals_are_the_words_of_the_row(w, monkeypatch):
    from src.auth.ops_rules import unprocessable
    from src.auth.service import AuthService, MembershipConflict

    real = AuthService.add_student_to_group

    def refuse(self, org_id, group_id, student_id, **k):
        last = self.db.get(Student, student_id).last_name
        if last == "Конфликтов":
            raise MembershipConflict("Ученик уже состоит в этой группе")
        if last == "Отказов":
            raise unprocessable("LEAVE_UNDO_NO_START", "Ученика убрали сегодня — он возвращается как был. Новую дату оплаты, остаток и цену при этом задать нельзя")
        if last == "Другов":
            raise unprocessable("SOURCE_ONLY_FOR_TRANSFER", "Группа-источник нужна только при переводе")
        if last == "Сбойный":
            raise unprocessable("SOME_OTHER_RULE", "что-то другое")
        return real(self, org_id, group_id, student_id, **k)

    monkeypatch.setattr(AuthService, "add_student_to_group", refuse)
    rows = [["Конфликтов", "А", 7, None, "7-Б"], ["Отказов", "Б", 7, None, "7-Б"], ["Другов", "В", 7, None, "7-Б"], ["Сбойный", "Г", 7, None, "7-Б"], ["Хороший", "Д", 7, None, "7-Б"]]
    out = send(w, "commit", book([], rows)).json()
    assert out["ok"] is True and pairs(out["skipped"]) == [(2, "ALREADY_IN_GROUP"), (3, "ROW_REFUSED"), (4, "ROW_REFUSED"), (5, "ROW_ERROR")]
    by_row = {s["row"]: s for s in out["skipped"]}
    assert by_row[3]["kind"] == "refused" and by_row[3]["reason"].startswith("Ученика убрали сегодня") and by_row[4]["reason"] == "Группа-источник нужна только при переводе"
    assert by_row[5]["kind"] == "failed" and "Error" not in by_row[5]["message"] and out["counts"]["students_enrolled"] == 1 and out["counts"]["students_failed"] == 1


def test_h_the_return_of_a_student_who_left_earlier_is_told_in_the_row_and_in_the_line(w, clock):
    clock.set("2026-10-19 12:00")
    assert client(w, "admin").delete(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.s5.id}").status_code == 200      # Рашидова leaves 7-Б two days before
    clock.set("2026-10-21 14:00")
    data = book([], [["Рашидова", "Малика", 7, None, "7-Б"]])
    d = put_answer(empty(), 2, who=f"student:{w.s5.id}")
    (e,) = preview(w, data, d)["review"]
    assert e["result"] == "Добавим в «7-Б». Возвращается в группу — оплата с ближайшего занятия"
    pv, cm, _ = both_q(w, data, answer_with("student"))
    assert [i["message"] for i in pv["issues"] if i["code"] == "RETURN_TO_GROUP"] == ["возвращается в группу — оплата с ближайшего занятия"] and live_groups(w, "Рашидова") == ["7-Б"]
    assert journal(w, w.db.get(Student, w.s5.id)) == ["import_same_student"]


def test_h_the_openings_of_a_student_of_the_centre_are_not_written_and_the_row_says_so(w):
    stranger(w, "x", "Рахимов", "Жасур", None, P1)
    pv, cm, _ = both_q(w, book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б", None, date(2026, 10, 31)]]), who="owner")
    assert [(i["row"], i["message"]) for i in pv["issues"] if i["field"] == "Остаток"] == [(2, "В файле у него указаны оплата или долг — для уже существующего ученика они не запишутся. Внесите в его карточке")]
    assert pv["counts"]["openings"] == 0 and cm["counts"]["openings"] == 0


def test_i_a_row_with_a_payment_or_a_debt_goes_through_the_same_check_as_the_adding_by_hand(w, monkeypatch):
    from src.auth import issued_check
    from src.auth.ops_rules import OpsError

    seen = []
    real_around = issued_check.IssuedWatch.around

    def around(self, action):
        seen.append(sorted(str(g) for g in self._groups))
        return real_around(self, action)

    monkeypatch.setattr(issued_check.IssuedWatch, "around", around)
    rows = [["Платный", "Ученик", 7, None, "7-Б", None, date(2026, 10, 31)], ["Простой", "Ученик", 7, None, "7-Б"]]
    pv, cm, _ = both_q(w, book([], rows), who="owner")
    assert seen == [[str(w.G2.id)]] and cm["counts"]["openings"] == 1 and cm["counts"]["students_enrolled"] == 2

    def refuse(self):
        raise OpsError(409, "ISSUED_DEBTS_REQUIRED", "Изменение создаёт долг у ученика. Проверьте список и подтвердите его")

    monkeypatch.setattr(issued_check.IssuedWatch, "settle", refuse)
    rows = [["Отказной", "Ученик", 7, None, "7-Б", None, date(2026, 10, 31)], ["Другой", "Ученик", 7, None, "7-Б"]]
    out = send(w, "commit", book([], rows), None, "owner").json()
    assert out["ok"] is True and pairs(out["skipped"]) == [(2, "ROW_REFUSED")] and out["skipped"][0]["reason"].startswith("Изменение создаёт долг у ученика") and out["counts"]["students_enrolled"] == 1
    assert people(w, "Отказной") == [] and len(people(w, "Другой")) == 1


def test_j_a_person_in_two_groups_keeps_the_class_of_the_first_row_says_so_and_each_row_has_its_own_opening(w):
    from src.models.auth import MembershipOpeningBalance

    data = book([], [["Новиков", "Ильдар", 7, "+998901234567", "7-Б", None, date(2026, 10, 31)], ["Новиков", "Ильдар", 8, "90 123 45 67", "8-В", None, date(2026, 11, 15)]])
    pv, cm, _ = both_q(w, data, who="owner")
    assert [(i["row"], i["message"]) for i in pv["issues"] if i["code"] == "PERSON_DATA_DIFFERS"] == [(3, "Класс и комментарий взяты из строки 2 — в этой строке они другие")]
    (st,) = people(w, "Новиков")
    assert st.class_level == 7 and cm["counts"]["openings"] == 2
    w.db.expire_all()
    paid = {w.db.get(StudentGroup, o.membership_id).group_id: o.paid_until for o in w.db.query(MembershipOpeningBalance).filter_by(org_id=w.org.id, voided_at=None)}
    assert paid == {w.G2.id: date(2026, 10, 31), w.G3.id: date(2026, 11, 15)}


def test_k_would_undo_is_not_asked_for_a_student_moved_out_of_the_group_today(w, monkeypatch):
    from src.auth import import_people, leave_undo

    moved = client(w, "owner").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.s6.id}", params={"mode": "transfer"}, json={"from_group_id": str(w.G3.id)})
    assert moved.status_code == 200, moved.text
    asked = []
    real = leave_undo.would_undo
    monkeypatch.setattr(import_people.leave_undo, "would_undo", lambda *a, **k: asked.append(a) or real(*a, **k))
    body = preview(w, book([], [["Каримов", "Азиз", 8, "+998901112200", "8-В"]]))
    assert [e["view"] for e in body["review"]] == ["short"] and asked == []
    asked.clear()
    x = stranger(w, "q", "Уходов", "Ильхом", w.G3, "+998 90 600 70 80")
    assert client(w, "admin").delete(f"/api/v1/auth/org/groups/{w.G3.id}/students/{x.id}").status_code in (200, 204)
    preview(w, book([], [["Уходов", "Ильхом", 8, "90 600 70 80", "8-В"]]))
    assert len(asked) == 1


def test_l_a_lesson_opened_between_the_preview_and_the_write_skips_the_rows_of_that_group_and_writes_the_rest(w):
    stranger(w, "t", "Тимуров", "Ренат", w.G1, "+998 93 777 66 55")
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"], ["Тимуров", "Ренат", 8, "93 777 66 55", "8-В"], ["Новиков", "Ильдар", 7, None, "8-В"]])
    token = preview(w, data)["plan_token"]
    decisions, pv = settle(w, data, answer_with(second="add"))
    assert pv["counts"]["students_enrolled"] == 3 and decisions["plan_token"] == token
    open_lesson(w, w.G2)      # the lesson of 7-Б begins after the preview, before «Подтвердить»
    during = preview(w, data)
    assert during["plan_token"] == token and [e["row"] for e in during["review"]] == [3] and [s["row"] for s in during["skipped"]] == [2]
    cm = send(w, "commit", data, decisions).json()
    assert cm["ok"] is True and pairs(cm["skipped"]) == [(2, "LESSON_IN_PROGRESS")] and cm["counts"]["students_enrolled"] == 2
    assert live_groups(w, "Тимуров") == ["8-В", "9-А"] and live_groups(w, "Новиков") == ["8-В"] and live_groups(w, "Каримов", "Азиз") == ["8-В"]


def test_m_the_queries_of_the_preview_do_not_grow_with_the_students_who_left_today(w):
    from sqlalchemy import event

    def queries(n):
        names = [("Ушедшев", f"Имя{chr(1040 + i)}{n}") for i in range(n)]
        for i, (last, first) in enumerate(names):
            s = stranger(w, f"u{n}-{i}", last, first, None, None)
            assert client(w, "admin").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{s.id}").status_code == 200
            assert client(w, "admin").delete(f"/api/v1/auth/org/groups/{w.G2.id}/students/{s.id}").status_code == 200
        data = book([], [[last, first, 7, None, "7-Б"] for last, first in names])
        counter, engine = [], w.db.get_bind()

        def spy(*_a):
            counter.append(1)

        event.listen(engine, "before_cursor_execute", spy)
        try:
            body = preview(w, data)
        finally:
            event.remove(engine, "before_cursor_execute", spy)
        assert body["counts"]["students_pending"] == n
        return len(counter)

    few, many = queries(3), queries(12)
    assert many - few <= 4 * (12 - 3), (few, many)      # what is left per student is the 4 reads of ``leave_undo.would_undo`` itself


def test_n_the_words_of_the_second_group_say_every_group_not_both(w):
    fourth = new_group(w.db, w.org, w.ids, "g4", "Д-4", w.A, [], max_students=10)
    w.db.commit()
    x = stranger(w, "x", "Двугруппов", "Фарид", w.G3, P1)
    assert client(w, "admin").post(f"/api/v1/auth/org/groups/{fourth.id}/students/{x.id}", params={"mode": "add"}, json={}).status_code == 200
    pv = preview(w, book([], [["Двугруппов", "Фарид", 9, P1, "7-Б"]]))
    (e,) = pv["review"]
    assert e["second"]["question"] == "Он уже ходит в «8-В», «Д-4». Добавить и в «7-Б»?" and pv["situations"][0]["note"] == "Каждый, кого добавите, будет ходить во все свои группы и платить за каждую"


def test_o_no_price_is_no_row_at_all_and_a_price_that_starts_later_is_a_price():
    from uuid import uuid4

    from src.auth.pricing import GroupBook, PriceBooks, group_has_no_price

    bare, later, free, old = uuid4(), uuid4(), uuid4(), uuid4()
    books = PriceBooks({later: GroupBook([(date(2099, 1, 1), 500_000)]), free: GroupBook([(date(2020, 1, 1), 0)]), old: GroupBook([(date(2000, 1, 1), 1), (date(2026, 1, 1), 2)])}, {})
    assert [group_has_no_price(books, g) for g in (bare, later, free, old)] == [True, False, False, False]


def test_p_the_decisions_field_that_is_not_the_contract_is_refused_and_an_empty_one_is_none(w):
    data = book([], [["Новиков", "Ильдар", 7, None, "7-Б"]])
    before = active_memberships(w)
    for raw in ("not json", '{"answers": 5}', '{"answers": {"2": {"who": 7}}}'):
        r = client(w, "admin").post("/api/v1/auth/org/import/commit", files={"file": ("import.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}, data={"decisions": raw})
        assert r.status_code == 422, raw
    assert active_memberships(w) == before
    for raw in ("", "   "):
        r = client(w, "admin").post("/api/v1/auth/org/import/commit", files={"file": ("import.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}, data={"decisions": raw})
        assert r.status_code == 200 and r.json()["ok"] is True
        break

"""ALGO-80 step 5 (SPEC 29, 30, 32, 34): the check of the matches of the import - the rules 1-5 and the default, cell by cell, the repeat of a file, the second file of «another subject», the three refusals of the write.

World D0 (today Wed 21.10.2026 14:00): 9-А (3 of 3, nobody has a phone), 7-Б (Ахмедов Тимур, Рашидова Малика, no phones), 8-В (Каримов Азиз, +998 90 111 22 00), 5-В in the archive.
Every test runs the file through the preview, answers the rows of ``review`` the way a screen would (the preview repeated with ``decisions``) and writes - ``both_q`` checks «preview + answers = write»."""
from datetime import date, datetime, timedelta

import pytest

from src.models.auth import Group, Student, StudentAudit, StudentGroup

from tests.import_q_helpers import answer_with, both_q, empty, preview, put_answer, row_keys, send, settle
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
    assert e["file_line"] == "8\u2011В → 7\u2011Б" and e["second"]["question"] == "Он уже ходит в «8\u2011В». Добавить и в «7\u2011Б»?" and [o["label"] for o in e["second"]["options"]] == ["Добавить", "Не добавлять"]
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


def test_r2_a_student_of_the_centre_without_groups_in_two_groups_of_the_file_is_no_question_and_the_first_group_is_the_main_one(w):
    """36.5: the consent is only about the groups the student HAS when the file begins; a student without groups whom the file puts in two groups gets both, ``TWO_GROUPS_IN_FILE`` says so, and the first group of the file is his main one."""
    x = stranger(w, "x", "Рахимов", "Жасур", None, P1)
    z = stranger(w, "z", "Рахимова", "Мадина", None, P2)
    data = book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б"], ["Рахимов", "Жасур", 9, "90 555 44 33", "8-В"]])
    pv = preview(w, data)
    assert pv["review"] == [] and pv["counts"]["students_pending"] == 0 and pv["counts"]["students_enrolled"] == 2
    assert [i["message"] for i in pv["issues"] if i["code"] == "TWO_GROUPS_IN_FILE"] == ["Учеников в двух группах: 1 — платить будут за каждую группу"]
    _pv, cm, _d = both_q(w, data)
    assert live_groups(w, "Рахимов", "Жасур") == ["7-Б", "8-В"] and cm["counts"]["students_enrolled"] == 2 and w.db.get(Student, x.id).group_id == w.G2.id      # the first row of the file is the main group
    both_q(w, book([], [["Рахимова", "Мадина", 9, "90 555 44 34", "8-В"], ["Рахимова", "Мадина", 9, "90 555 44 34", "7-Б"]]))
    w.db.expire_all()
    assert live_groups(w, "Рахимова") == ["7-Б", "8-В"] and w.db.get(Student, z.id).group_id == w.G3.id      # the order of the file is the order of the groups


def test_r5_a_student_who_left_a_group_today_and_comes_back_with_a_second_group_of_the_file_is_no_question_and_the_first_row_is_the_main_group(w, clock):
    """36.5, the variant «left G1 today»: no living group at the start - no consent; the file gives him 8-В first and 7-Б second (the group he left today)."""
    clock.set("2026-10-21 14:00")
    z = stranger(w, "z", "Назаров", "Бекзод", w.G2, P1)
    assert client(w, "admin").delete(f"/api/v1/auth/org/groups/{w.G2.id}/students/{z.id}").status_code == 200
    data = book([], [["Назаров", "Бекзод", 9, "90 555 44 33", "8-В"], ["Назаров", "Бекзод", 9, "90 555 44 33", "7-Б"]])
    pv = preview(w, data)
    assert pv["review"] == [] and pv["counts"]["students_pending"] == 0
    _pv, cm, _d = both_q(w, data)
    w.db.expire_all()
    assert cm["counts"]["students_enrolled"] == 2 and live_groups(w, "Назаров") == ["7-Б", "8-В"] and w.db.get(Student, z.id).group_id == w.G3.id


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
    assert e["row"] == 3 and e["situation"] == "similar_row" and [o["key"] for o in e["options"]] == ["row:2", "new"] and e["options"][0]["label"] == "Тот же, что строка\u00a02"
    assert e["similar"][0]["label"] == "Строка\u00a02"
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
    assert row_of(shown, 2)["result"] == "Добавим в «7\u2011Б». Строка\u00a03 — повтор, не учитываем." and pairs(shown["skipped"]) == [(3, "DUPLICATE_IN_FILE")]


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
    assert [o["label"] for o in e["options"]] == ["Это он — из группы «7\u2011Б»", "Это он — из группы «9\u2011А»", "Новый ученик"]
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
    refused = send(w, "commit", data).json()      # 62.3: no token while the list is not empty (even if it holds only a default row) is refused: «check the file first»
    assert refused["ok"] is False and [i["code"] for i in refused["issues"]] == ["QUESTIONS_CHANGED"] and refused["issues"][0]["message"] == "Обновите страницу и проверьте файл ещё раз"
    cm = send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {}}).json()      # with the token of the preview the write goes on and writes nothing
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


@pytest.mark.parametrize("why", ["phones_differ", "two_in_the_group_and_a_row_of_another_group", "another_row_in_the_group", "he_is_in_another_group", "yo_and_e"])
def test_d_no_default_when(w, why):
    if why == "phones_differ":
        stranger(w, "x", "Орлов", "Тимур", w.G2, P1)
        rows = [["Орлов", "Тимур", 7, P2, "7-Б"]]
    elif why == "two_in_the_group_and_a_row_of_another_group":      # 38.1 (б): two compatible students and a similar row in ANOTHER group - who is he is asked
        stranger(w, "x", "Орлов", "Тимур", w.G2, None)
        stranger(w, "y", "Орлов", "Тимур", w.G2, None)
        rows = [["Орлов", "Тимур", 7, None, "7-Б"], ["Орлов", "Тимур", 7, None, "8-В"]]
    elif why == "yo_and_e":      # 36.1 (б): «ё» / «е» is never compatible, the phones are equal
        stranger(w, "x", "Семенов", "Петр", w.G2, P1)
        rows = [["Семёнов", "Пётр", 7, P1, "7-Б"]]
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


def test_d_a_row_that_would_be_asked_in_a_group_that_cannot_take_it_stays_in_the_list_and_in_the_options_and_is_skipped_by_its_group(w):
    """SPEC 43.1 (replaces 34.8): the full group is a temporary obstacle - it is in the outcome of the row only; the row is still asked, still offered as «Тот же, что строка 2», and says why it is not added."""
    stranger(w, "x", "Орлов", "Тимур", None, None)
    pv = preview(w, book([], [["Орлов", "Тимур", 9, None, "9-А"], ["Орлов", "Тимур", 9, None, "7-Б"]]))      # 9-А is full
    assert pairs(pv["skipped"]) == [(2, "GROUP_FULL")]
    assert [e["row"] for e in pv["review"]] == [2, 3] and row_of(pv, 2)["result"] == "Не добавляем — нет мест (лимит 3, занято 3)"
    assert [o["key"].split(":")[0] for o in row_of(pv, 3)["options"]] == ["student", "row", "new"]      # row 2 is offered to row 3 as before the obstacle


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
    assert shown["second"]["chosen"] is None and shown["required"] and shown["result"] == "Ответ на строку\u00a02 не подходит. Выберите вариант из списка"      # the preview: no choice and the words, not a refusal
    before = active_memberships(w)
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is False and cm["issues"][0]["code"] == "QUESTIONS_INVALID" and cm["issues"][0]["message"] == "Ответ на строку\u00a02 не подходит. Выберите вариант из списка" and active_memberships(w) == before


def test_r5_he_was_moved_out_of_the_group_today_and_the_question_says_so(w):
    moved = client(w, "owner").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.s6.id}", params={"mode": "transfer"}, json={"from_group_id": str(w.G3.id)})
    assert moved.status_code == 200, moved.text
    (e,) = preview(w, book([], [["Каримов", "Азиз", 8, "+998901112200", "8-В"]]))["review"]
    assert e["second"]["question"] == "Он уже ходит в «7\u2011Б». Сегодня его перевели из «8\u2011В» в «7\u2011Б». Добавить и в «8\u2011В»?"


# ------------------------------------------------------------------------------------------------------------------ the second file of «another subject» and the actions of the situations
def test_a_second_file_for_another_subject_is_one_situation_and_its_actions_answer_every_row(w):
    names = [("Ахмедов", "Тимур"), ("Рашидова", "Малика")]
    far = preview(w, book([], [[a, b, 7, None, "8-В"] for a, b in names]))      # theory §5 (б): the class of the file (7) is two away from the class of the cards (9) - the button «Это они» does not take them
    assert [a["label"] for a in far["situations"][0]["actions"]] == ["Новые ученики"]
    data = book([], [[a, b, 9, None, "8-В"] for a, b in names])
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
    assert cm["ok"] is False and cm["issues"][0]["code"] == "QUESTIONS_CHANGED" and cm["issues"][0]["message"] == "Данные в центре изменились, пока вы отвечали. Проверьте ответы и подтвердите ещё раз." and active_memberships(w) == before
    assert len(cm["review"][0]["options"]) == 3      # the list as it is now: two students and «new»


def test_f_a_token_of_another_file_and_an_empty_token_have_their_words(w):
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"]])
    other = preview(w, book([], [["Новиков", "Ильдар", 7, None, "8-В"]]))
    cm = send(w, "commit", data, {"plan_token": other["plan_token"], "answers": {}}).json()
    assert cm["issues"][0]["code"] == "QUESTIONS_CHANGED" and cm["issues"][0]["message"] == "Данные в центре изменились, пока вы отвечали. Проверьте ответы и подтвердите ещё раз."
    cm = send(w, "commit", data, {"plan_token": "", "answers": {}}).json()
    assert cm["issues"][0]["code"] == "QUESTIONS_CHANGED" and cm["issues"][0]["message"] == "Обновите страницу и проверьте файл ещё раз"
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
    assert shown["chosen"] is None and shown["required"] and shown["result"] == "Ответ на строку\u00a02 не подходит. Выберите вариант из списка"
    before = active_memberships(w)
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is False and cm["issues"][0]["code"] == "QUESTIONS_INVALID" and active_memberships(w) == before
    d = put_answer(d, 2, who="new")
    put_answer(d, 9, who="new")      # 62.1 (1): an answer of a row that is not a student row of the file (the file has row 2 only) is QUESTIONS_INVALID - it used to be ignored; the ghost answer is not counted by the preview
    assert preview(w, data, d)["review"][0]["chosen"] == "new"
    ghost = send(w, "commit", data, d).json()
    assert ghost["ok"] is False and ghost["issues"][0]["code"] == "QUESTIONS_INVALID" and active_memberships(w) == before
    del d["answers"]["9"]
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
    assert out["skipped"][0]["message"] == "Ученик уже есть в центре и состоит в группе «8\u2011В». Перевод выполните вручную — при переводе переносятся оплаты" and live_groups(w, "Рахимов") == ["8-В"]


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
    assert e["result"] == "Добавим в «7\u2011Б». Возвращается в группу — оплата с ближайшего занятия"
    pv, cm, _ = both_q(w, data, answer_with("student"))
    assert [i["message"] for i in pv["issues"] if i["code"] == "RETURN_TO_GROUP"] == ["возвращается в группу — оплата с ближайшего занятия"] and live_groups(w, "Рашидова") == ["7-Б"]
    assert journal(w, w.db.get(Student, w.s5.id)) == ["import_same_student"]


def test_h_the_openings_of_a_student_of_the_centre_are_not_written_and_the_row_says_so(w):
    stranger(w, "x", "Рахимов", "Жасур", None, P1)
    pv, cm, _ = both_q(w, book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б", None, date(2026, 10, 31)]]), who="owner")
    assert [(i["row"], i["message"]) for i in pv["issues"] if i["field"] == "Остаток"] == [(2, "В файле у него указаны оплата или долг — для уже существующего ученика они не запишутся. Внесите в его карточке")]
    assert pv["counts"]["openings"] == 0 and cm["counts"]["openings"] == 0


def test_i_a_row_with_a_payment_or_a_debt_goes_through_the_check_of_the_money_only_for_a_student_that_holds_money_handed_out(w, monkeypatch):
    """REL-2 п.6: the opening of the file is written to a NEW student, who holds nothing handed out - the check of the whole group measured nothing and cost a lock of the group and an account of every student of it for
    every row: no watch at all (the row is written, the count of openings is 1).  A student that DOES hold money handed out (made so here: the question of the money is answered «yes») goes through the same check as the
    adding by hand - with HIS participations as the scope and the group as a lock only - and the refusal of the check is the refusal of THIS row (the other row is written)."""
    from src.auth import issued_check
    from src.auth.ops_rules import OpsError

    seen = []
    real_around = issued_check.IssuedWatch.around

    def around(self, action):
        seen.append(sorted(str(g) for g in self._lock_groups))
        return real_around(self, action)

    monkeypatch.setattr(issued_check.IssuedWatch, "around", around)
    rows = [["Платный", "Ученик", 7, None, "7-Б", None, date(2026, 10, 31)], ["Простой", "Ученик", 7, None, "7-Б"]]
    pv, cm, _ = both_q(w, book([], rows), who="owner")
    assert seen == [] and cm["counts"]["openings"] == 1 and cm["counts"]["students_enrolled"] == 2          # the new student with an opening: no watch

    real_holds = issued_check.holds_of_students
    monkeypatch.setattr(issued_check, "holds_of_students", lambda db, org_id, ids, **k: {i: ("refund", None) for i in ids})          # the question of the money: «yes, he holds money handed out»
    rows = [["Платный2", "Ученик", 7, None, "7-Б", None, date(2026, 10, 31)], ["Простой2", "Ученик", 7, None, "7-Б"]]
    both_q(w, book([], rows), who="owner")
    assert seen == [[str(w.G2.id)]]          # the same check as by hand: the group is locked (``lock_groups``), the scope is the student's own

    def refuse(self):
        raise OpsError(409, "ISSUED_DEBTS_REQUIRED", "Изменение создаёт долг у ученика. Проверьте список и подтвердите его")

    monkeypatch.setattr(issued_check.IssuedWatch, "settle", refuse)
    rows = [["Отказной", "Ученик", 7, None, "7-Б", None, date(2026, 10, 31)], ["Другой", "Ученик", 7, None, "7-Б"]]
    out = send(w, "commit", book([], rows), None, "owner").json()
    assert out["ok"] is True and pairs(out["skipped"]) == [(2, "ROW_REFUSED")] and out["skipped"][0]["reason"].startswith("Изменение создаёт долг у ученика") and out["counts"]["students_enrolled"] == 1
    assert people(w, "Отказной") == [] and len(people(w, "Другой")) == 1
    monkeypatch.setattr(issued_check, "holds_of_students", real_holds)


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
    from src.auth import leave_undo

    moved = client(w, "owner").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.s6.id}", params={"mode": "transfer"}, json={"from_group_id": str(w.G3.id)})
    assert moved.status_code == 200, moved.text
    asked = []
    real = leave_undo.would_undo
    monkeypatch.setattr(leave_undo, "would_undo", lambda *a, **k: asked.append(a) or real(*a, **k))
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
    assert e["second"]["question"] == "Он уже ходит в «8\u2011В», «Д\u20114». Добавить и в «7\u2011Б»?" and pv["situations"][0]["note"] == "Каждый, кого добавите, будет ходить во все свои группы и платить за каждую"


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


# ------------------------------------------------------------------------------------------------------------------ SPEC 36 / 38: the default «already in the group» as a matching of the rows to the students
HINT_PHONES = "Телефоны разные. Если это он — исправьте телефон в карточке или в файле, и вопрос больше не появится."
HINT_ROWS = "В файле несколько строк с похожими именами в одной группе. Если это один человек — удалите лишнюю строку из файла"
HINT_YO = "Исправьте написание в карточке — и вопрос больше не появится"
GATE_SIMILAR = "Похожий ученик уже в группе; новых группа сейчас не принимает"


def keys_of(e):
    return [o["key"] for o in e["options"]]


def hints_of(e):
    return [o["hint"] for o in e["options"] if o["key"].startswith("student:")]


def test_s1_two_rows_and_two_students_each_row_gets_its_own_student_and_the_row_with_two_students_is_not_offered(w):
    x, y = stranger(w, "x", "Орлов", "Тимур", w.G2, None), stranger(w, "y", "Орлов", "Тимур", w.G2, None)
    pv = preview(w, book([], [["Орлов", "Тимур", 7, None, "7-Б"], ["Орлов", "Тимур", 7, None, "7-Б"]]))
    assert [(e["row"], e["chosen"], e["chosen_by"], e["required"]) for e in pv["review"]] == [(2, f"student:{x.id}", "default", False), (3, f"student:{y.id}", "default", False)]
    assert pairs(pv["skipped"]) == [(2, "ALREADY_IN_GROUP"), (3, "ALREADY_IN_GROUP")] and pv["counts"]["students_pending"] == 0
    assert keys_of(pv["review"][1]) == [f"student:{x.id}", f"student:{y.id}", "new"]      # 36.2 (а): row 2 holds a default with TWO compatible students - it is not offered as «строка 2»


def test_s1_more_rows_than_students_no_row_of_the_pair_has_a_default_and_each_one_asks(w):
    x, y = stranger(w, "x", "Орлов", "Тимур", w.G2, None), stranger(w, "y", "Орлов", "Тимур", w.G2, None)
    pv = preview(w, book([], [["Орлов", "Тимур", 7, None, "7-Б"]] * 3))
    assert [(e["row"], e["chosen"], e["required"]) for e in pv["review"]] == [(2, None, True), (3, None, True), (4, None, True)] and pv["counts"]["students_pending"] == 3
    assert keys_of(pv["review"][0]) == [f"student:{x.id}", f"student:{y.id}", "new"]
    assert keys_of(pv["review"][2]) == [f"student:{x.id}", f"student:{y.id}", "row:2", "row:3", "new"]
    assert all(h == HINT_ROWS for e in pv["review"] for h in hints_of(e))      # 36.3 (2)


def test_s1_the_match_goes_by_the_phone_first_then_the_row_without_a_phone_takes_what_is_left(w):
    x = stranger(w, "x", "Орлов", "Тимур", w.G2, P1)      # created first, has the phone
    y = stranger(w, "y", "Орлов", "Тимур", w.G2, None)
    pv = preview(w, book([], [["Орлов", "Тимур", 7, None, "7-Б"], ["Орлов", "Тимур Рустамович", 7, P1, "7-Б"]]))
    assert [(e["row"], e["chosen"], e["chosen_by"]) for e in pv["review"]] == [(2, f"student:{y.id}", "default"), (3, f"student:{x.id}", "default")]      # step 1: row 3 (the same phone) - x; step 3: row 2 - what is left


def test_s1_a_row_with_a_phone_goes_to_a_student_without_one_before_a_row_without_a_phone_takes_any(w):
    x = stranger(w, "x", "Орлов", "Тимур", w.G2, None)
    y = stranger(w, "y", "Орлов", "Тимур", w.G2, "+998 90 000 00 01")
    pv = preview(w, book([], [["Орлов", "Тимур", 7, None, "7-Б"], ["Орлов", "Тимур", 7, "+998 90 000 00 02", "7-Б"]]))
    # row 3 has a phone nobody has: only x (no phone) is compatible; step 2: row 3 - x; step 3: row 2 - y
    assert [(e["row"], e["chosen"]) for e in pv["review"]] == [(2, f"student:{y.id}"), (3, f"student:{x.id}")]


def test_s1_the_phones_of_the_row_and_of_the_student_differ_the_question_has_its_words(w):
    stranger(w, "x", "Орлов", "Тимур", w.G2, P1)
    (e,) = preview(w, book([], [["Орлов", "Тимур", 7, P2, "7-Б"]]))["review"]
    assert e["required"] and e["chosen"] is None and hints_of(e) == [HINT_PHONES]


def test_s1_yo_and_e_in_the_group_is_never_a_default_and_the_question_says_how_to_stop_it(w):
    stranger(w, "x", "Семенов", "Петр", w.G2, P1)
    (e,) = preview(w, book([], [["Семёнов", "Пётр", 7, P1, "7-Б"]]))["review"]
    assert e["required"] and e["chosen"] is None and hints_of(e) == [HINT_YO]


def test_s2_a_row_with_one_compatible_student_is_offered_to_the_row_of_the_same_child_in_another_group_by_name_and_the_answer_makes_one_card(w):
    x = stranger(w, "x", "Орлов", "Тимур", w.G2, None)
    data = book([], [["Орлов", "Тимур", 7, None, "7-Б"], ["Орлов", "Тимур", 7, None, "8-В"]])
    pv = preview(w, data)
    r2, r3 = pv["review"]
    assert (r2["chosen"], r2["chosen_by"]) == (f"student:{x.id}", "default") and r3["chosen"] is None and r3["required"]
    assert keys_of(r3) == [f"student:{x.id}", "row:2", "new"] and r3["options"][1]["label"] == "Тот же, что строка\u00a02 — сейчас: Орлов Тимур, 7\u2011Б"
    d = put_answer(put_answer(empty(), 2, who="new"), 3, who="row:2")      # the default is switched to «Новый» and the row of the same child in 8-В refers to it
    after = preview(w, data, d)
    assert after["counts"]["students_new"] == 1 and after["counts"]["students_pending"] == 0
    d["plan_token"] = after["plan_token"]
    cm = send(w, "commit", data, d).json()
    cards = people(w, "Орлов")
    assert cm["ok"] is True and len(cards) == 2 and live_groups(w, "Орлов") == ["7-Б", "7-Б", "8-В"] and sorted(len(live_groups_of(w, c)) for c in cards) == [1, 2]      # x stays in 7-Б, ONE new card in 7-Б and 8-В


def live_groups_of(w, student):
    w.db.expire_all()
    return sorted(n for (n,) in w.db.query(Group.name).join(StudentGroup, StudentGroup.group_id == Group.id).filter(StudentGroup.student_id == student.id, StudentGroup.is_active.is_(True)).all())


def test_s2_two_compatible_students_and_a_similar_row_in_another_group_nobody_inherits_a_default_and_every_row_asks(w):
    """38.1 (б): the CRITICAL case - two students without a phone in one group, the rows of the same child in two groups; no default, no «строка N» of a row that has two students."""
    x, y = stranger(w, "x", "Орлов", "Тимур", w.G2, None), stranger(w, "y", "Орлов", "Тимур", w.G2, None)
    pv = preview(w, book([], [["Орлов", "Тимур", 7, None, "7-Б"], ["Орлов", "Тимур", 7, None, "8-В"]]))
    r2, r3 = pv["review"]
    assert (r2["chosen"], r2["required"], r3["chosen"], r3["required"]) == (None, True, None, True) and pv["counts"]["students_enrolled"] == 0
    assert keys_of(r2) == [f"student:{x.id}", f"student:{y.id}", "new"] and keys_of(r3) == [f"student:{x.id}", f"student:{y.id}", "row:2", "new"]


def test_s2_the_same_through_rule_2_one_question_for_the_class_and_the_second_group_asks_the_consent_for_the_chosen_student(w):
    x, y = stranger(w, "x", "Орлов", "Тимур", w.G2, None), stranger(w, "y", "Орлов", "Тимур", w.G2, None)
    data = book([], [["Орлов", "Тимур", 7, P1, "7-Б"], ["Орлов", "Тимур", 7, P1, "8-В"]])
    pv = preview(w, data)
    (e,) = pv["review"]
    assert e["row"] == 2 and e["chosen"] is None and e["required"] and pv["counts"]["students_enrolled"] == 0
    _pv, cm, d = both_q(w, data, answer_with("student", "add"))
    assert d["answers"]["2"]["who"] == f"student:{x.id}" and live_groups_of(w, x) == ["7-Б", "8-В"] and live_groups_of(w, y) == ["7-Б"]


def test_s2_a_row_of_the_class_of_rule_2_inherits_the_default_of_the_first_row_when_it_has_one_student_and_says_so(w):
    x = stranger(w, "x", "Орлов", "Тимур", w.G2, None)
    data = book([], [["Орлов", "Тимур", 7, P1, "7-Б"], ["Орлов", "Тимур", 7, P1, "8-В"]])
    pv = preview(w, data)
    r2, r3 = pv["review"]
    assert (r2["chosen"], r2["chosen_by"], r2["required"]) == (f"student:{x.id}", "default", False)
    assert r3["view"] == "short" and r3["required"] and r3["note"] == "Это Орлов Тимур — по строке\u00a02 (уже в «7\u2011Б»). Если другой — измените строку\u00a02"
    assert r2["note"] == ""
    both_q(w, data, answer_with("student", "add"))
    assert live_groups_of(w, x) == ["7-Б", "8-В"]


def test_s3_the_default_row_that_the_person_switched_to_new_leaves_the_block_already_here(w):
    stranger(w, "x", "Орлов", "Тимур", w.G2, None)
    data = book([], [["Орлов", "Тимур", 7, None, "7-Б"]])
    (e,) = preview(w, data)["review"]
    assert e["situation"] == "already_here"
    (e,) = preview(w, data, put_answer(empty(), 2, who="new"))["review"]
    assert (e["chosen_by"], e["situation"], e["situation_title"]) == ("answer", "similar", "Похожий ученик уже есть в центре")


def test_s3_the_note_of_the_block_already_here_is_the_words_of_36_1(w):
    stranger(w, "x", "Орлов", "Тимур", w.G2, None)
    (s,) = preview(w, book([], [["Орлов", "Тимур", 7, None, "7-Б"]]))["situations"]
    assert s["key"] == "already_here" and s["note"] == "Имя совпало, а телефон в файле или в карточке не указан (или в имени лишние слова при том же телефоне). Если это другой человек — выберите «Новый ученик»"


# ------------------------------------------------------------------------------------------------------------------ the repeat of the file (36.3, 36.4)
def totals(w):
    w.db.expire_all()
    return (sorted((s.last_name, s.first_name, str(s.group_id)) for s in w.db.query(Student).filter_by(org_id=w.org.id)), w.db.query(StudentGroup).count(), w.db.query(StudentAudit).count())


def test_t_the_repeat_with_two_rows_of_one_name_asks_only_the_kind_2_and_changes_nothing(w):
    data = book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]])
    both_q(w, data, answer_with("row"))      # one card, row 3 is a repeat of row 2
    s = people(w, "Новиков")[0]
    again = preview(w, data)
    assert [(e["row"], e["required"]) for e in again["review"]] == [(2, True), (3, True)] and all(h == HINT_ROWS for e in again["review"] for h in hints_of(e))      # kind 2: two rows, one student
    before = totals(w)
    d = empty()
    for row in (2, 3):
        put_answer(d, row, who=f"student:{s.id}")
    shown = preview(w, data, d)
    d["plan_token"] = shown["plan_token"]
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is True and cm["counts"]["students_enrolled"] == 0 and cm["counts"]["students_new"] == 0 and totals(w) == before      # 36.4: nothing is created, nothing is written


def test_t_the_repeat_of_a_file_with_a_declined_second_group_asks_again_and_the_same_answer_changes_nothing(w):
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"]])
    both_q(w, data, answer_with(second="skip"))      # kind 3: the row was not written
    before = totals(w)
    pv, cm, _ = both_q(w, data, answer_with(second="skip"))
    assert pv["counts"]["students_pending"] == 0 and totals(w) == before and cm["counts"]["students_enrolled"] == 0


def test_t_the_repeat_of_a_file_asks_nothing_when_every_row_is_in_the_group_by_the_matching(w):
    data = book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Петров", "Иван", 7, None, "7-Б"], ["Петров", "Иван", 7, None, "8-В"]])
    both_q(w, data, answer_with("row"))      # row 4 (Петров in 8-В) refers to the row above: one card in two groups
    again = preview(w, data)
    assert [e["required"] for e in again["review"]] == [False, False, False] and again["counts"]["students_pending"] == 0
    before = totals(w)
    assert send(w, "commit", data, {"plan_token": again["plan_token"], "answers": {}}).json()["ok"] is True and totals(w) == before      # 62.3: the list is not empty (all defaults), so the write carries the token of the preview


# ------------------------------------------------------------------------------------------------------------------ the order of the rows (36.6)
@pytest.mark.parametrize("swap", [False, True])
def test_u_the_last_free_seat_goes_to_the_upper_row_in_both_orders(w, swap):
    w.G3.max_students = 2      # Каримов Азиз is in 8-В: ONE free seat
    w.db.commit()
    one, two = ["Первый", "Один", 7, None, "8-В"], ["Второй", "Два", 7, None, "8-В"]
    upper, lower = (two, one) if swap else (one, two)
    pv, cm, _ = both_q(w, book([], [upper, lower]))
    assert pairs(cm["skipped"]) == [(3, "GROUP_FULL")] and pairs(pv["skipped"]) == [(3, "GROUP_FULL")] and cm["counts"]["students_enrolled"] == 1
    assert len(people(w, upper[0])) == 1 and people(w, lower[0]) == []


def paid_of(w, last):
    from src.models.auth import MembershipOpeningBalance

    w.db.expire_all()
    (st,) = people(w, last)
    return sorted(o.paid_until for o in w.db.query(MembershipOpeningBalance).join(StudentGroup, StudentGroup.id == MembershipOpeningBalance.membership_id).filter(StudentGroup.student_id == st.id, MembershipOpeningBalance.voided_at.is_(None)))


@pytest.mark.parametrize("first,second", [(date(2026, 10, 31), date(2026, 11, 15)), (date(2026, 11, 15), date(2026, 10, 31))])
def test_u_two_rows_of_one_person_in_one_group_write_the_payment_of_the_upper_row_and_say_so(w, first, second):
    rows = [["Новиков", "Ильдар", 7, P1, "7-Б", None, first], ["Новиков", "Ильдар", 7, "90 555 44 33", "7-Б", None, second]]
    pv, cm, _ = both_q(w, book([], rows), who="owner")
    assert pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE")] and paid_of(w, "Новиков") == [first]
    for body in (pv, cm):
        assert [(i["row"], i["code"], i["message"]) for i in body["issues"] if i["code"] == "PERSON_DATA_DIFFERS"] == [(3, "PERSON_DATA_DIFFERS", "Оплата и долг взяты из строки\u00a02")]


def test_u_two_rows_of_one_person_with_the_same_payment_say_nothing(w):
    rows = [["Новиков", "Ильдар", 7, P1, "7-Б", None, date(2026, 10, 31)], ["Новиков", "Ильдар", 7, "90 555 44 33", "7-Б", None, date(2026, 10, 31)]]
    pv, _cm, _ = both_q(w, book([], rows), who="owner")
    assert [i for i in pv["issues"] if i["code"] == "PERSON_DATA_DIFFERS"] == []


# ------------------------------------------------------------------------------------------------------------------ the money of a row that is «already in the group» (36.7)
def test_v_one_warning_counts_the_rows_already_in_the_group_that_carry_a_payment_or_a_debt(w):
    stranger(w, "x", "Рахимов", "Жасур", w.G2, P1)
    rows = [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б", None, date(2026, 10, 31)], ["Ахмедов", "Тимур", 7, None, "7-Б", None, None, 500000], ["Рашидова", "Малика", 7, None, "7-Б"]]
    pv, cm, _ = both_q(w, book([], rows), who="owner")
    words = [i["message"] for i in pv["issues"] if i["code"] == "OPENING_NOT_WRITTEN"]
    assert words == ["У 2 строк, где ученик уже в группе, указаны оплата или долг — они не записываются"] and [i["message"] for i in cm["issues"] if i["code"] == "OPENING_NOT_WRITTEN"] == words
    one = book([], [["Ахмедов", "Тимур", 7, None, "7-Б", None, date(2026, 10, 31)]])
    assert [i["message"] for i in preview(w, one, who="owner")["issues"] if i["code"] == "OPENING_NOT_WRITTEN"] == ["У 1 строки, где ученик уже в группе, указаны оплата или долг — они не записываются"]


def test_v_the_comparison_card_shows_the_payment_and_the_debt_of_the_row(w):
    stranger(w, "x", "Орлов", "Тимур", w.G3, None)
    nb = " "
    (e,) = preview(w, book([], [["Орлов", "Тимур", 7, None, "7-Б", None, date(2026, 10, 31)]]), who="owner")["review"]
    assert e["file_line"] == "телефон не указан · 7 класс · оплачено до 31.10.2026"
    (e,) = preview(w, book([], [["Орлов", "Тимур", 7, None, "7-Б", None, date(2026, 10, 31), 500000]]), who="owner")["review"]
    assert e["file_line"] == f"телефон не указан · 7 класс · оплачено до 31.10.2026 · долг 500{nb}000{nb}сум"
    (e,) = preview(w, book([], [["Орлов", "Тимур", 7, None, "7-Б", None, date(2026, 10, 31)]]))["review"]      # the admin without the right to money: nothing of it is read
    assert e["file_line"] == "телефон не указан · 7 класс"


# ------------------------------------------------------------------------------------------------------------------ 38.5, 38.6
def test_w_students_of_one_name_are_told_apart_by_the_number_first_then_the_phone_or_the_day_in_tashkent(w):
    a = stranger(w, "a", "Юсупов", "Алим", w.G2, None, display_id="AL09-010")
    b = stranger(w, "b", "Юсупов", "Алим", w.G2, None, display_id="AL09-011")
    a.created_at, b.created_at = datetime(2026, 8, 31, 21, 0), datetime(2026, 9, 2, 3, 0)      # 21:00 UTC is already 01.09 in Tashkent
    w.db.commit()
    (e,) = preview(w, book([], [["Юсупов", "Алим", 9, None, "8-В"]]))["review"]
    assert [o["label"] for o in e["options"]] == ["Это он — В центре 1 (AL09-010, добавлен 01.09.2026)", "Это он — В центре 2 (AL09-011, добавлен 02.09.2026)", "Новый ученик"]
    stranger(w, "c", "Алиев", "Азиз", w.G2, "+998 90 000 00 01", display_id="AL09-020")
    stranger(w, "d", "Алиев", "Азиз", w.G2, "+998 90 000 00 02", display_id="AL09-021")
    (e,) = preview(w, book([], [["Алиев", "Азиз", 9, None, "8-В"]]))["review"]
    assert [o["label"] for o in e["options"][:2]] == ["Это он — В центре 1 (AL09-020, +998 90 000 00 01)", "Это он — В центре 2 (AL09-021, +998 90 000 00 02)"]


@pytest.mark.parametrize("obstacle", ["full", "lesson"])
def test_w_a_row_without_a_default_that_has_a_similar_student_in_a_group_that_cannot_take_new_ones_says_so(w, obstacle):
    if obstacle == "lesson":
        open_lesson(w, w.G2)
        rows = [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"]]      # 2 rows, 1 student in 7-Б: no default
        code = "LESSON_IN_PROGRESS"
    else:
        rows = [["Каримов", "Алишер", 9, None, "9-А"], ["Каримов", "Алишер", 9, None, "9-А"]]      # 9-А is full
        code = "GROUP_FULL"
    pv = preview(w, book([], rows))
    assert pairs(pv["skipped"]) == [(2, code), (3, code)] and {s["message"] for s in pv["skipped"]} == {GATE_SIMILAR}


# ------------------------------------------------------------------------------------------------------------------ the actions of the situations (the lead's addition to S-H)
def test_x_the_actions_of_the_situations_have_short_scope_texts_and_the_words_of_the_result(w):
    names = [("Ахмедов", "Тимур"), ("Рашидова", "Малика")]
    pv = preview(w, book([], [[a, b, 9, None, "8-В"] for a, b in names]))
    (s,) = pv["situations"]
    assert [(a["label"], a["scope_text"], a["result_text"]) for a in s["actions"]] == [("Это они", "Для всех 2:", "Это ученики центра (2) — новые карточки не создаём"), ("Новые ученики", "Для всех 2:", "Добавим 2 новых учеников")]
    stranger(w, "x", "Орлов", "Тимур", w.G2, None)
    stranger(w, "y", "Орлов", "Тимур", w.G2, None)
    mixed = preview(w, book([], [["Орлов", "Тимур", 9, None, "8-В"], ["Ахмедов", "Тимур", 9, None, "8-В"]]))      # row 2 has two students to choose from, row 3 has one
    (s,) = mixed["situations"]
    assert [(a["label"], a["scope_text"], a["result_text"]) for a in s["actions"]] == [("Это они", "Для 1 из 2:", "Это ученик центра — новую карточку не создаём"), ("Новые ученики", "Для всех 2:", "Добавим 2 новых учеников")]


def test_x_the_second_group_actions_say_what_they_do(w):
    stranger(w, "a", "Рахимов", "Азиз", w.G2, P1)
    stranger(w, "b", "Рашидов", "Тимур", w.G3, P2)
    pv = preview(w, book([], [["Рахимов", "Азиз", 7, P1, "8-В"], ["Рашидов", "Тимур", 7, P2, "7-Б"]]))
    (s,) = pv["situations"]
    assert [(a["label"], a["result_text"]) for a in s["actions"]] == [("Не добавлять никого", "Никого из 2 не добавляем в группы из файла"), ("Добавить всех 2", "Добавим 2 учеников и в группы из файла. Оплата — за каждую группу отдельно")]


def test_x_the_second_file_of_the_same_rows_says_they_are_repeats(w):
    pv = preview(w, book([], [["Петров", "Иван", 7, None, "7-Б"], ["Петров", "Иван", 7, None, "8-В"], ["Сидоров", "Олег", 7, None, "7-Б"], ["Сидоров", "Олег", 7, None, "8-В"]]))
    (s,) = pv["situations"]
    assert s["key"] == "similar_row" and [(a["label"], a["scope_text"], a["result_text"]) for a in s["actions"]] == [("Это одни и те же", "Для всех 2:", "Считаем эти 2 строки повторами строк выше"), ("Новые ученики", "Для всех 2:", "Добавим 2 новых учеников")]


def test_t_a_row_that_is_like_the_student_of_the_group_only_through_another_row_asks_again_with_the_words_of_kind_2(w):
    """SPEC 40.1: row 3 has a patronymic and a phone, the student has none - it is like him only through row 2; the answer «Это он» writes nothing, so the repeat asks again, and says why."""
    x = stranger(w, "x", "Саидов", "Азиз", w.G2, None)
    data = book([], [["Саидов", "Азиз", 7, P1, "7-Б"], ["Саидов", "Азиз Рустамович", 7, P1, "7-Б"]])
    pv = preview(w, data)
    r2, r3 = pv["review"]
    assert (r2["chosen"], r2["chosen_by"]) == (f"student:{x.id}", "default") and r3["required"] and r3["chosen"] is None and hints_of(r3) == [HINT_ROWS]
    both_q(w, data, answer_with("student"))
    again = preview(w, data)
    assert [(e["row"], e["required"]) for e in again["review"]] == [(2, False), (3, True)] and hints_of(again["review"][1]) == [HINT_ROWS]


def test_w_two_students_without_groups_added_on_the_same_day_are_told_apart_by_the_time_in_tashkent(w):
    a = stranger(w, "a", "Юсупов", "Алим", None, None)
    b = stranger(w, "b", "Юсупов", "Алим", None, None)
    a.created_at, b.created_at = datetime(2026, 9, 1, 3, 0), datetime(2026, 9, 1, 5, 30)      # 08:00 and 10:30 in Tashkent, one day
    w.db.commit()
    (e,) = preview(w, book([], [["Юсупов", "Алим", 9, None, "8-В"]]))["review"]
    assert [o["label"] for o in e["options"]] == ["Это он — В центре 1 (добавлен 01.09.2026 08:00)", "Это он — В центре 2 (добавлен 01.09.2026 10:30)", "Новый ученик"]


# ------------------------------------------------------------------------------------------------------------------ 41.2: the actions of the second step
def three_in_the_other_group(w):
    """Three students of 8-В without a phone and a file that puts the same names into 7-Б: three comparison rows (rows 2-4)."""
    kids = [stranger(w, k, last, first, w.G3, None) for k, last, first in (("a", "Орлов", "Тимур"), ("b", "Орлова", "Лола"), ("c", "Орлов", "Жасур"))]
    return kids, book([], [[k.last_name, k.first_name, 9, None, "7-Б"] for k in kids])


def clean(answers):
    return {row: {k: v for k, v in a.items() if v is not None} for row, a in answers.items()}


def apply_action(decisions, action):
    for row, ans in action["answers"].items():
        put_answer(decisions, int(row), **{k: v for k, v in ans.items() if v is not None})


def test_x_after_this_is_he_for_three_rows_the_second_step_has_two_actions_with_the_maps_of_the_rows(w):
    kids, data = three_in_the_other_group(w)
    first = preview(w, data)
    (s0,) = first["situations"]
    assert [a["label"] for a in s0["actions"]] == ["Это они", "Новые ученики"]      # nobody is chosen yet: no second step
    d = empty()
    apply_action(d, s0["actions"][0])
    after = preview(w, data, d)
    (s,) = after["situations"]
    assert [a["label"] for a in s["actions"]] == ["Добавить всех 3", "Не добавлять никого"]      # theory §5 (г): the three rows are answered now, the first step is not offered again (it would overwrite the answers)
    add_all, add_none = s["actions"][0], s["actions"][1]
    assert (add_all["scope_text"], add_all["result_text"]) == ("Для 3, у кого выбрано «Это он»:", "Добавим 3 учеников и в группы из файла. Оплата — за каждую группу отдельно")
    assert (add_none["scope_text"], add_none["result_text"]) == ("Для 3, у кого выбрано «Это он»:", "Никого из 3 не добавляем в группы из файла")
    keys = row_keys(after)      # 62.3: a ready answer carries the ``row_key`` of its row in THIS answer
    assert clean(add_all["answers"]) == {str(i + 2): {"who": f"student:{k.id}", "second_group": f"add:{k.id}", "key": keys[str(i + 2)]} for i, k in enumerate(kids)}
    assert clean(add_none["answers"]) == {str(i + 2): {"who": f"student:{k.id}", "second_group": "skip", "key": keys[str(i + 2)]} for i, k in enumerate(kids)}
    assert after["plan_token"] == first["plan_token"]      # the actions are not in the token: the answers do not change it


def test_x_add_all_writes_three_memberships_with_the_consent_and_add_none_writes_nothing(w):
    kids, data = three_in_the_other_group(w)
    d = empty()
    apply_action(d, preview(w, data)["situations"][0]["actions"][0])
    (s,) = preview(w, data, d)["situations"]
    before = active_memberships(w)
    none_d = empty()
    apply_action(none_d, s["actions"][1])
    pv = preview(w, data, none_d)
    assert pv["counts"]["students_pending"] == 0 and pv["counts"]["students_enrolled"] == 0
    cm = send(w, "commit", data, {**none_d, "plan_token": pv["plan_token"]}).json()
    assert cm["ok"] is True and cm["counts"]["students_enrolled"] == 0 and pairs(cm["skipped"]) == [(2, "SECOND_GROUP_DECLINED"), (3, "SECOND_GROUP_DECLINED"), (4, "SECOND_GROUP_DECLINED")]
    assert active_memberships(w) == before and all(live_groups(w, k.last_name, k.first_name) == ["8-В"] for k in kids)
    all_d = empty()
    apply_action(all_d, s["actions"][0])
    pv = preview(w, data, all_d)
    assert pv["counts"]["students_pending"] == 0 and pv["counts"]["students_enrolled"] == 3
    cm = send(w, "commit", data, {**all_d, "plan_token": pv["plan_token"]}).json()
    assert cm["ok"] is True and cm["counts"]["students_enrolled"] == 3 and cm["counts"]["students_new"] == 0
    assert active_memberships(w) == before + 3 and all(live_groups(w, k.last_name, k.first_name) == ["7-Б", "8-В"] for k in kids)


def test_x_a_row_answered_new_and_a_row_with_the_consent_are_not_in_the_map(w):
    kids, _data = three_in_the_other_group(w)
    extra = stranger(w, "d", "Орлов", "Азиз", w.G3, None)
    data = book([], [[k.last_name, k.first_name, 7, None, "7-Б"] for k in kids + [extra]])
    d = put_answer(empty(), 2, who=f"student:{kids[0].id}", second_group=f"add:{kids[0].id}")      # the consent is given already
    put_answer(d, 3, who="new")
    put_answer(d, 4, who=f"student:{kids[2].id}")
    put_answer(d, 5, who=f"student:{extra.id}")
    (s,) = preview(w, data, d)["situations"]
    add_all = next(a for a in s["actions"] if a["label"].startswith("Добавить всех"))
    assert add_all["label"] == "Добавить всех 2" and add_all["scope_text"] == "Для 2, у кого выбрано «Это он»:" and add_all["result_text"].startswith("Добавим 2 учеников")
    keys = row_keys(preview(w, data, d))
    assert clean(add_all["answers"]) == {"4": {"who": f"student:{kids[2].id}", "second_group": f"add:{kids[2].id}", "key": keys["4"]}, "5": {"who": f"student:{extra.id}", "second_group": f"add:{extra.id}", "key": keys["5"]}}
    assert next(a for a in s["actions"] if a["label"] == "Не добавлять никого")["result_text"] == "Никого из 2 не добавляем в группы из файла"


def test_x_the_second_step_is_not_offered_when_every_second_question_is_answered(w):
    kids, data = three_in_the_other_group(w)
    d = empty()
    for i, k in enumerate(kids):
        put_answer(d, i + 2, who=f"student:{k.id}", second_group=f"add:{k.id}")
    (s,) = preview(w, data, d)["situations"]
    assert s["actions"] == []      # theory §5 (г): every row is answered by the person, no button may overwrite an answer - nothing is offered (before: the two buttons of the situation)


# ------------------------------------------------------------------------------------------------------------------ SPEC 43.1: a lesson or a full group is a TEMPORARY obstacle - it is in the outcome of the row only
LESSON_WORDS = "Не добавляем — идёт урок, загрузите файл после урока"


def race_file(w, home=None):
    """Row 2 «Орлов Тимур» is answered «Новый» (7-Б), row 3 «Орлов Тимур» in 8-В is answered «Тот же, что строка 2»; the centre has one more Орлов Тимур (no group, no phone) - the reason of the question."""
    stranger(w, "o", "Орлов", "Тимур", home, None)
    data = book([], [["Орлов", "Тимур", 9, None, "7-Б"], ["Орлов", "Тимур", 9, None, "8-В"]])
    d = put_answer(put_answer(empty(), 2, who="new"), 3, who="row:2")
    pv = preview(w, data, d)
    d["plan_token"] = pv["plan_token"]
    assert pv["counts"]["students_pending"] == 0 and pv["skipped"] == [] and (pv["counts"]["students_enrolled"], pv["counts"]["students_new"]) == (2, 1)
    assert keys_of(row_of(pv, 3)) == [f"student:{people(w, 'Орлов')[0].id}", "row:2", "new"]
    return data, d, pv


@pytest.mark.parametrize("change", ["group_archived", "candidate_archived", "candidate_moved"])
def test_k43_a_change_of_the_group_or_of_the_candidate_after_the_preview_is_questions_changed_and_nothing_is_written(w, change):
    """SPEC 43.3: what the list is made of (the archive of a group, the candidate) is in the token: the write answers QUESTIONS_CHANGED with the list as it is now, never INVALID or PENDING, and writes nothing."""
    data, d, pv = race_file(w, home=w.G1 if change == "candidate_moved" else None)
    if change == "group_archived":
        w.G2.status = "archived"
        w.db.commit()
    elif change == "candidate_archived":
        people(w, "Орлов")[0].status = "archived"
        w.db.commit()
    else:
        moved = client(w, "owner").post(f"/api/v1/auth/org/groups/{w.G3.id}/students/{people(w, 'Орлов')[0].id}", params={"mode": "transfer"}, json={"from_group_id": str(w.G1.id)})
        assert moved.status_code == 200, moved.text
    before = active_memberships(w)
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is False and [i["code"] for i in cm["issues"]] == ["QUESTIONS_CHANGED"] and active_memberships(w) == before and len(people(w, "Орлов")) == 1


def test_k43_a_lesson_that_begins_after_the_preview_skips_its_own_row_and_the_row_that_refers_to_it_is_written(w):
    data, d, pv = race_file(w)
    open_lesson(w, w.G2)      # the lesson of 7-Б begins between the preview and «Подтвердить»
    during = preview(w, data, d)
    assert during["plan_token"] == pv["plan_token"] and during["counts"]["students_pending"] == 0 and [i for i in during["issues"] if (i["code"] or "").startswith("QUESTIONS_")] == []
    assert [e["row"] for e in during["review"]] == [2, 3] and row_of(during, 2)["result"] == LESSON_WORDS and row_of(during, 3)["result"] == "Создадим новую карточку"
    assert "row:2" in keys_of(row_of(during, 3)) and row_of(during, 3)["chosen"] == "row:2"      # the row stays in the options of the row below
    before = active_memberships(w)
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is True and pairs(cm["skipped"]) == [(2, "LESSON_IN_PROGRESS")] and (cm["counts"]["students_enrolled"], cm["counts"]["students_new"]) == (1, 1)
    assert active_memberships(w) == before + 1 and len(people(w, "Орлов")) == 2 and live_groups(w, "Орлов", "Тимур") == ["8-В"]


def test_k43_the_last_seat_taken_after_the_preview_is_the_same_for_its_own_row_only(w):
    data, d, pv = race_file(w)
    w.G2.max_students = 2      # 7-Б has two students: no seat for the file
    w.db.commit()
    during = preview(w, data, d)
    assert during["plan_token"] == pv["plan_token"] and row_of(during, 2)["result"] == "Не добавляем — нет мест (лимит 2, занято 2)" and during["counts"]["students_pending"] == 0
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is True and pairs(cm["skipped"]) == [(2, "GROUP_FULL")] and (cm["counts"]["students_enrolled"], cm["counts"]["students_new"]) == (1, 1) and live_groups(w, "Орлов", "Тимур") == ["8-В"]


def test_k43_a_new_student_whom_no_group_of_the_file_takes_is_not_made_and_every_row_says_why(w):
    data, d, pv = race_file(w)
    open_lesson(w, w.G2)
    open_lesson(w, w.G3, lesson_id="lesson-open-3")
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is True and pairs(cm["skipped"]) == [(2, "LESSON_IN_PROGRESS"), (3, "LESSON_IN_PROGRESS")] and (cm["counts"]["students_enrolled"], cm["counts"]["students_new"]) == (0, 0)
    assert len(people(w, "Орлов")) == 1


def test_k43_a_row_without_an_answer_in_a_group_with_a_lesson_is_in_the_list_and_says_so_and_does_not_wait(w):
    stranger(w, "o", "Орлов", "Тимур", None, None)
    open_lesson(w, w.G2)
    pv = preview(w, book([], [["Орлов", "Тимур", 9, None, "7-Б"], ["Орлов", "Тимур", 9, None, "8-В"]]))
    assert pairs(pv["skipped"]) == [(2, "LESSON_IN_PROGRESS")] and [e["row"] for e in pv["review"]] == [2, 3] and row_of(pv, 2)["result"] == LESSON_WORDS
    assert "row:2" in keys_of(row_of(pv, 3)) and pv["counts"]["students_pending"] == 1      # row 3 waits for its own answer; row 2 is a skip, not a question
    assert [(e["row"], e["required"]) for e in pv["review"]] == [(2, False), (3, True)]      # nobody refers to row 2: the person need not answer it
    d = put_answer(empty(), 3, who="row:2")      # row 3 refers to row 2: now row 2 is the question that stops the write (the person of row 3 is unknown without it)
    pv = preview(w, book([], [["Орлов", "Тимур", 9, None, "7-Б"], ["Орлов", "Тимур", 9, None, "8-В"]]), d)
    assert [(e["row"], e["required"]) for e in pv["review"]] == [(2, True), (3, False)] and row_of(pv, 3)["result"] == "Зависит от строки\u00a02 — ответьте на неё" and pv["counts"]["students_pending"] == 1


@pytest.mark.parametrize("obstacle", ["lesson", "seats"])
def test_k43_the_token_does_not_know_the_obstacles_of_the_groups(w, obstacle):
    data, d, pv = race_file(w)
    if obstacle == "lesson":
        open_lesson(w, w.G2)
    else:
        w.G2.max_students = 2
        w.db.commit()
    assert preview(w, data, empty())["plan_token"] == pv["plan_token"]


# ------------------------------------------------------------------------------------------------------------------ SPEC 43.5: the gaps of the generator, the expectations are made by hand
def test_k43_a_student_of_the_centre_with_a_patronymic_and_a_row_without_it_with_the_same_phone_are_asked_and_both_answers_work(w):
    stranger(w, "x", "Саидов", "Азиз Рустамович", None, P1)
    data = book([], [["Саидов", "Азиз", 9, "90 555 44 33", "7-Б"]])
    (e,) = preview(w, data)["review"]
    assert e["options"][0]["label"] == "Это он" and e["similar"][0]["text"].startswith("Саидов Азиз Рустамович · ") and e["required"]
    both_q(w, data, answer_with("student"))
    assert len(people(w, "Саидов")) == 1 and live_groups(w, "Саидов") == ["7-Б"]
    w.db.expire_all()
    both_q(w, book([], [["Саидов", "Азиз", 9, "90 555 44 33", "8-В"]]), answer_with("new"))
    assert len(people(w, "Саидов")) == 2


def test_k43_a_student_in_two_groups_and_a_third_group_of_the_file_the_question_names_both_and_one_consent_adds_him(w):
    from src.auth.membership_periods import open_period
    from tests.ops_helpers import new_slot

    new_group(w.db, w.org, w.ids, "G6", "6-Г", w.A, [new_slot("lesson-l6", 4, "10:00", "11:00", "2026-10-15")], class_level=6)
    x = stranger(w, "x", "Рахимов", "Жасур", w.G2, P1)
    second = StudentGroup(student_id=x.id, group_id=w.G3.id)
    open_period(second, datetime(2026, 9, 1, 5, 0))
    w.db.add(second)
    w.db.commit()
    data = book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "6-Г"]])
    pv = preview(w, data)
    (e,) = pv["review"]
    assert e["view"] == "short" and e["file_line"] == "7\u2011Б, 8\u2011В → 6\u2011Г" and e["second"]["question"] == "Он уже ходит в «7\u2011Б», «8\u2011В». Добавить и в «6\u2011Г»?"
    assert [o["key"] for o in e["second"]["options"]] == [f"add:{x.id}", "skip"] and pv["situations"][0]["note"] == "Каждый, кого добавите, будет ходить во все свои группы и платить за каждую"
    _pv, cm, d = both_q(w, data, answer_with(second="add"))
    assert {r: {k: v for k, v in a.items() if k != "key"} for r, a in d["answers"].items()} == {"2": {"second_group": f"add:{x.id}"}} and live_groups(w, "Рахимов") == ["6-Г", "7-Б", "8-В"] and cm["counts"]["students_enrolled"] == 1


def test_k43_a_student_who_left_the_group_today_comes_back_and_the_leave_is_cancelled(w):
    z = stranger(w, "z", "Назаров", "Бекзод", w.G2, P1)
    assert client(w, "admin").delete(f"/api/v1/auth/org/groups/{w.G2.id}/students/{z.id}").status_code == 200
    pv = preview(w, book([], [["Назаров", "Бекзод", 9, "90 555 44 33", "7-Б"]]))
    assert pv["review"] == [] and pv["counts"]["students_enrolled"] == 1
    assert [i["message"] for i in pv["issues"] if i["code"] == "RETURN_TO_GROUP"] == ["ушёл из группы сегодня — уход отменим, вернётся как был"]


def test_k43_a_student_moved_into_the_group_today_is_already_in_it_and_nothing_is_asked(w):
    moved = client(w, "owner").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.s6.id}", params={"mode": "transfer"}, json={"from_group_id": str(w.G3.id)})
    assert moved.status_code == 200, moved.text
    pv = preview(w, book([], [["Каримов", "Азиз", 8, "+998901112200", "7-Б"]]))
    assert pv["review"] == [] and pairs(pv["skipped"]) == [(2, "ALREADY_IN_GROUP")] and pv["counts"]["students_enrolled"] == 0


def test_k43_a_student_on_a_pause_is_in_the_group_and_the_row_is_already_in_the_group(w):
    m = w.db.query(StudentGroup).filter_by(student_id=w.s4.id, group_id=w.G2.id).first()
    made = client(w, "owner").post(f"/api/v1/auth/org/memberships/{m.id}/pauses", json={"first_day": "2026-10-22", "last_day": "2026-10-25"})
    assert made.status_code in (200, 201), made.text
    pv = preview(w, book([], [["Ахмедов", "Тимур", 7, None, "7-Б"]]))
    assert pairs(pv["skipped"]) == [(2, "ALREADY_IN_GROUP")] and [(e["chosen_by"], e["required"]) for e in pv["review"]] == [("default", False)] and pv["counts"]["students_enrolled"] == 0


def test_k43_a_group_that_the_file_creates_and_two_namesakes_in_it_each_row_asks_and_the_answers_make_two_cards_or_one(w):
    data = book([["6-Г", 6, None, 10]], [["Ахмедов", "Тимур", 6, None, "6-Г"], ["Ахмедов", "Тимур", 6, None, "6-Г"]])      # w.s4 «Ахмедов Тимур» is in 7-Б; the group 6-Г does not exist yet: no student of it, no default
    pv = preview(w, data)
    assert [(e["row"], e["required"], e["chosen"]) for e in pv["review"]] == [(2, True, None), (3, True, None)] and pv["counts"]["students_pending"] == 2
    assert keys_of(row_of(pv, 2)) == [f"student:{w.s4.id}", "new"] and keys_of(row_of(pv, 3)) == [f"student:{w.s4.id}", "row:2", "new"]
    _pv, cm, _d = both_q(w, data, answer_with("new"))
    w.db.expire_all()
    assert cm["counts"]["students_new"] == 2 and live_groups(w, "Ахмедов") == ["6-Г", "6-Г", "7-Б"] and len(people(w, "Ахмедов")) == 3
    data = book([["6-Д", 6, None, 10]], [["Ахмедов", "Тимур", 6, None, "6-Д"], ["Ахмедов", "Тимур", 6, None, "6-Д"]])
    d = put_answer(put_answer(empty(), 2, who="new"), 3, who="row:2")
    pv = preview(w, data, d)
    d["plan_token"] = pv["plan_token"]
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is True and pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE")] and cm["counts"]["students_new"] == 1 and live_groups(w, "Ахмедов").count("6-Д") == 1


def test_k43_the_administrator_without_the_money_right_gets_no_money_in_the_list_and_no_opening_in_the_database(w):
    from src.models.auth import MembershipOpeningBalance

    stranger(w, "x", "Новиков", "Ильдар", None, None)
    row = ["Новиков", "Ильдар", 9, None, "7-Б", None, date(2026, 11, 25), 100000, date(2026, 10, 1)]
    data = book([], [row])
    pv = preview(w, data, None, "admin")
    assert [i["message"] for i in pv["issues"] if i["code"] == "OPENINGS_IGNORED"] and "оплачено" not in row_of(pv, 2)["file_line"] and "долг" not in row_of(pv, 2)["file_line"]
    both_q(w, data, answer_with("student"), "admin")
    w.db.expire_all()
    assert w.db.query(MembershipOpeningBalance).filter(MembershipOpeningBalance.org_id == w.org.id).count() == 0


def test_k43_a_latin_name_with_an_apostrophe_and_the_cyrillic_one_with_the_same_phone_are_one_student_without_a_question(w):
    stranger(w, "x", "Йўлдошев", "Акмал", None, P1)
    pv, cm, _ = both_q(w, book([], [["Yo'ldoshev", "Akmal", 9, "90 555 44 33", "7-Б"]]))
    assert pv["review"] == [] and cm["counts"]["students_enrolled"] == 1 and cm["counts"]["students_new"] == 0 and live_groups(w, "Йўлдошев") == ["7-Б"]


# ------------------------------------------------------------------------------------------------------------------ SPEC 43.4: the small things
def test_k43_the_journal_says_the_student_was_recognised_for_the_row_that_follows_the_leader_of_rule_2_too(w):
    z = stranger(w, "z", "Орлов", "Тимур", None, None)      # no phone: the answer «Это он» of the first row decides, the second row (the same strict key and phone, another group) follows it
    data = book([], [["Орлов", "Тимур", 9, "90 555 44 33", "7-Б"], ["Орлов", "Тимур", 9, "90 555 44 33", "8-В"]])
    _pv, cm, _d = both_q(w, data, answer_with("student"))
    assert cm["counts"]["students_enrolled"] == 2 and live_groups(w, "Орлов") == ["7-Б", "8-В"] and journal(w, w.db.get(Student, z.id)) == ["import_same_student", "import_same_student"]


def test_k43_the_calm_line_about_a_shared_phone_does_not_name_an_archived_student(w):
    stranger(w, "x", "Орлов", "Тимур", None, P1, status="archived")
    pv = preview(w, book([], [["Новиков", "Ильдар", 9, "90 555 44 33", "7-Б"]]))
    assert [i for i in pv["issues"] if i["code"] == "PHONE_SHARED"] == []
    stranger(w, "y", "Орлов", "Азиз", None, P1)
    pv = preview(w, book([], [["Новиков", "Ильдар", 9, "90 555 44 33", "7-Б"]]))
    assert [i["message"] for i in pv["issues"] if i["code"] == "PHONE_SHARED"] == ["Этот телефон уже указан у ученика «Орлов Азиз»"]

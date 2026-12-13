"""ALGO-80 step 4 (C-B): the questions of the import - the table 16.3 with the corrections 20.5, cell by cell, and the write with the answers (SPEC 16, 18, 20).

World D0 (today Wed 21.10.2026 14:00): 9-А (3 of 3, nobody has a phone), 7-Б (Ахмедов Тимур, Рашидова Малика, no phones), 8-В (Каримов Азиз, +998 90 111 22 00), 5-В in the archive.
Every test runs the file through the preview, answers the questions the way a screen would (the preview repeated with ``decisions``) and writes - ``both_q`` checks «preview + answers = write»."""
from datetime import datetime

import pytest

from src.models.auth import Group, Student, StudentAudit, StudentGroup

from tests.import_q_helpers import OTHER, SAME, SAME_ADD, SAME_SKIP, both_q, by_kind, empty, open_questions, preview, send, settle
from tests.ops_helpers import new_group, new_student  # noqa: F401
from tests.test_import_existing_group_pg import (  # noqa: F401  (fixtures and helpers of the matrix)
    active_memberships, book, build_d0, clock, client, in_group, needs_pg, pairs, pg_session, post, w,
)

pytestmark = needs_pg
AZIZ_TO_7B = ["Каримов", "Азиз", 8, "+998901112200", "7-Б"]      # Азиз is in 8-В with this phone
BULK_ALL = by_kind(second_group_bulk={"choice": "all"})
BULK_NONE = by_kind(second_group_bulk={"choice": "none"})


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
    return [(a.action, a.changes) for a in w.db.query(StudentAudit).filter_by(student_id=student.id).order_by(StudentAudit.created_at).all()]


def stranger(w, key, last, first, group=None, phone=None, created=None, **kw):
    s = new_student(w.db, w.org, w.ids, key, last, first, group, phone=phone, **kw)
    if created is not None:
        s.created_at = created
    w.db.commit()
    return s


# ------------------------------------------------------------------------------------------------------------------ А: no candidate
def test_a_nobody_of_this_name_is_a_new_student_without_a_question(w):
    pv, cm, _ = both_q(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б"]]), by_kind())
    assert pv["questions"] == [] and pv["presumed"] == [] and pv["counts"]["students_new"] == 1
    assert live_groups(w, "Новиков") == ["7-Б"]


# ------------------------------------------------------------------------------------------------------------------ Б: confirmed (the name and the phone)
def test_b1_confirmed_without_groups_is_enrolled_without_a_question(w):
    x = stranger(w, "x", "Рахимов", "Жасур", None, "+998 90 555 44 33")
    pv, cm, _ = both_q(w, book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б"]]), by_kind())
    assert pv["questions"] == [] and cm["counts"]["students_enrolled"] == 1 and cm["counts"]["students_new"] == 0
    assert live_groups(w, "Рахимов") == ["7-Б"] and len(people(w, "Рахимов")) == 1


def test_b2_confirmed_already_in_the_group_is_already_in_the_group(w):
    pv, cm, _ = both_q(w, book([], [["Каримов", "Азиз", 8, "90 111 22 00", "8-В"]]), by_kind())
    assert pairs(cm["skipped"]) == [(2, "ALREADY_IN_GROUP")] and pv["questions"] == []


def test_b3_confirmed_in_other_groups_is_one_common_question_and_add_keeps_the_main_group(w):
    data = book([], [AZIZ_TO_7B, ["Ахмедов", "Тимур", 7, "+998 90 000 11 22", "8-В"]])      # the second row: an Ахмедов with another phone is a candidate with a question (below); here only Азиз matters
    stranger(w, "t", "Тимуров", "Ренат", w.G3, "+998 93 777 66 55")
    data = book([], [AZIZ_TO_7B, ["Тимуров", "Ренат", 8, "93 777 66 55", "7-Б"]])
    body = preview(w, data)
    (q,) = body["questions"]
    assert q["kind"] == "second_group_bulk" and q["rows"] == [2, 3] and [i["full_name"] for i in q["items"]] == ["Каримов Азиз", "Тимуров Ренат"]
    assert [o["key"] for o in q["options"]] == ["all", "none", "by_one"] and q["answered"] is False
    assert body["counts"]["students_pending"] == 2 and body["counts"]["students_enrolled"] == 0 and body["plan_token"]
    pv, cm, _ = both_q(w, data, BULK_ALL)
    assert cm["counts"]["students_enrolled"] == 2 and cm["counts"]["students_new"] == 0
    assert live_groups(w, "Каримов", "Азиз") == ["7-Б", "8-В"] and live_groups(w, "Тимуров") == ["7-Б", "8-В"]
    w.db.expire_all()
    assert w.db.get(Student, w.s6.id).group_id == w.G3.id        # the main group does not change (16.4)


def test_b3_none_declines_every_row_and_nobody_is_added(w):
    stranger(w, "t", "Тимуров", "Ренат", w.G3, "+998 93 777 66 55")
    pv, cm, _ = both_q(w, book([], [AZIZ_TO_7B, ["Тимуров", "Ренат", 8, "93 777 66 55", "7-Б"]]), BULK_NONE)
    assert pairs(cm["skipped"]) == [(2, "SECOND_GROUP_DECLINED"), (3, "SECOND_GROUP_DECLINED")] and live_groups(w, "Каримов", "Азиз") == ["8-В"]
    s = cm["skipped"][0]
    assert s["kind"] == "refused" and s["reason"] == "вы решили не добавлять: уже ходит в «8-В»"


def test_b3_by_one_adds_the_selected_rows_only_and_zero_selected_is_not_an_answer(w):
    stranger(w, "t", "Тимуров", "Ренат", w.G3, "+998 93 777 66 55")
    data = book([], [AZIZ_TO_7B, ["Тимуров", "Ренат", 8, "93 777 66 55", "7-Б"]])
    body = preview(w, data)
    qid = body["questions"][0]["id"]
    zero = preview(w, data, {"plan_token": body["plan_token"], "answers": {qid: {"choice": "by_one", "selected_rows": []}}, "overrides": {}})
    assert zero["counts"]["students_pending"] == 2 and zero["questions"][0]["answered"] is False
    pv, cm, _ = both_q(w, data, by_kind(second_group_bulk={"choice": "by_one", "selected_rows": [3]}))
    assert pv["questions"][0]["state_text"] == "Выбран 1 из 2 — он будет ходить и в группу из файла; платить будет за каждую группу"
    assert pairs(cm["skipped"]) == [(2, "SECOND_GROUP_DECLINED")] and live_groups(w, "Тимуров") == ["7-Б", "8-В"]


@pytest.mark.parametrize("what", ["full", "lesson", "archived"])
def test_b3_a_group_that_cannot_take_him_is_not_asked_about(w, what):
    """16.3 Б: when the group of the row cannot take anybody (no seat, an open lesson, the archive) there is no question - the planned skip with the real reason."""
    from tests.test_import_existing_group_pg import open_lesson

    target = {"full": "9-А", "lesson": "7-Б", "archived": "5-В"}[what]
    if what == "lesson":
        open_lesson(w, w.G2)
    pv, cm, _ = both_q(w, book([], [["Каримов", "Азиз", 8, "+998901112200", target]]), by_kind())
    assert pv["questions"] == [] and pairs(cm["skipped"]) == [(2, {"full": "GROUP_FULL", "lesson": "LESSON_IN_PROGRESS", "archived": "GROUP_ARCHIVED"}[what])]


def test_b4_confirmed_in_the_archive_is_student_archived(w):
    stranger(w, "arc", "Архивов", "Бек", None, "+998 91 111 11 11", status="archived")
    pv, cm, _ = both_q(w, book([], [["Архивов", "Бек", 8, "91 111 11 11", "7-Б"]]), by_kind())
    assert pv["questions"] == [] and pairs(cm["skipped"]) == [(2, "STUDENT_ARCHIVED")]


# ------------------------------------------------------------------------------------------------------------------ В: not confirmed, one of them is in the group - «counted as the same»
def test_c1_in_the_group_and_no_phone_is_counted_as_the_same_without_a_question_and_a_row_can_be_switched(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Рашидова", "Малика", 7, None, "7-Б"]])
    pv, cm, _ = both_q(w, data, by_kind())
    assert pv["questions"] == [] and [p["row"] for p in pv["presumed"]] == [2, 3] and pv["counts"]["students_unchanged"] == 2
    assert pv["presumed_texts"]["title"] == "Считаем теми же учениками: 2" and pv["presumed"][0]["state_text"] == ""
    assert pairs(cm["skipped"]) == [(2, "ALREADY_IN_GROUP"), (3, "ALREADY_IN_GROUP")]
    # row 3 is switched to «another student»: a new card in the group; the text of the row says so (20.3)
    pv, cm, _ = both_q(w, data, by_kind(), overrides={"3": "other"})
    assert [p["state_text"] for p in pv["presumed"]] == ["", "— создадим новую карточку"] and cm["counts"]["students_new"] == 1 and cm["counts"]["students_unchanged"] == 1
    assert len(people(w, "Рашидова")) == 2 and live_groups(w, "Рашидова") == ["7-Б", "7-Б"]
    new = [s for s in people(w, "Рашидова") if s.id != w.s5.id][0]
    assert [a for a, c in journal(w, new)] == ["import_other_student"] and "другой ученик" in journal(w, new)[0][1]["note"]


def test_c1_a_second_row_of_the_name_in_the_group_is_asked_as_a_pair_and_a_repeat_of_the_same_file_asks_nothing(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"]])
    body = preview(w, data)
    (q,) = body["questions"]
    assert q["kind"] == "file_pair" and q["rows"] == [2, 3] and [p["row"] for p in body["presumed"]] == [2] and body["counts"]["students_pending"] == 1
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"choice": "different"}))
    assert len(people(w, "Ахмедов")) == 2 and cm["counts"]["students_new"] == 1
    again = preview(w, data)      # two students of the name are in the group now: every row has its own
    assert again["questions"] == [] and again["counts"]["students_unchanged"] == 2 and again["counts"]["students_pending"] == 0


# ------------------------------------------------------------------------------------------------------------------ В: not confirmed, nobody in the group - a required question
def test_c2_a_namesake_without_groups_is_asked_and_both_answers_work(w):
    x = stranger(w, "x", "Свободов", "Фарид", None, None)
    data = book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"]])
    body = preview(w, data)
    (q,) = body["questions"]
    assert (q["kind"], q["title"], q["subtitle"], q["question"]) == ("identity", "Свободов Фарид", "строка 2", "Это один и тот же ученик?")
    assert [(o["key"], o["label"]) for o in q["options"]] == [("same", "Да, это он"), ("other", "Нет, это другой ученик")] and q["options"][1]["hint"] == "Создадим для него новую карточку"
    assert [(c["label"], c["text"]) for c in q["compare"]][0] == ("В файле", "7-Б · +998\u00a090\u00a0123\u00a045\u00a067 · 9 класс")
    assert q["compare"][1]["label"] == "В центре" and q["compare"][1]["text"].startswith("без группы · телефон не указан · 9 класс · добавлен 01.09.2026")
    assert q["result_lines"]["same"] == "Добавим его в «7-Б». Новая карточка не создаётся" and q["result_lines"]["other"] == "Создадим новую карточку"
    assert body["counts"]["students_pending"] == 1 and body["counts"]["students_enrolled"] == 0
    pv, cm, _ = both_q(w, data, by_kind(identity=SAME))
    assert len(people(w, "Свободов")) == 1 and live_groups(w, "Свободов") == ["7-Б"]
    assert people(w, "Свободов")[0].student_phone is None        # the phone of the file is NOT written into the card (decision 3.6)
    assert [a for a, c in journal(w, x)] == ["import_same_student"] and "строка 2" in journal(w, x)[0][1]["note"]


def test_c2_other_creates_a_new_card_and_leaves_the_old_one(w):
    x = stranger(w, "x", "Свободов", "Фарид", None, None)
    pv, cm, _ = both_q(w, book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"]]), by_kind(identity=OTHER))
    assert len(people(w, "Свободов")) == 2 and live_groups(w, "Свободов") == ["7-Б"] and cm["counts"]["students_new"] == 1
    new = [s for s in people(w, "Свободов") if s.id != x.id][0]
    assert new.student_phone == "+998 90 123 45 67" and [a for a, c in journal(w, new)] == ["import_other_student"] and journal(w, x) == []


def test_c3_a_namesake_in_other_groups_has_a_second_step_and_both_steps_work(w):
    stranger(w, "x", "Свободов", "Фарид", w.G3, None)
    data = book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"]])
    (q,) = preview(w, data)["questions"]
    (step,) = q["second_steps"]
    assert step["after"] == ["same"] and step["question"] == "Он уже ходит в «8-В». Добавить его и в «7-Б»?"
    assert [o["label"] for o in step["options"]] == ["Да — будет ходить в обе группы и платить за обе", "Нет — оставить только в «8-В»"]
    assert q["result_lines"]["same:add"] == "Добавим его и в «7-Б». В «8-В» он остаётся, оплата пойдёт в обеих группах" and q["result_lines"]["same:skip"] == "Оставим его только в «8-В». Строку пропустим"
    half = preview(w, data, {"plan_token": "", "answers": {q["id"]: {"choice": "same"}}, "overrides": {}})      # the first step alone is not an answer
    assert half["counts"]["students_pending"] == 1 and half["questions"][0]["answered"] is False
    pv, cm, _ = both_q(w, data, by_kind(identity=SAME_ADD))
    assert live_groups(w, "Свободов") == ["7-Б", "8-В"] and pv["questions"][0]["answered"] is True
    pv, cm, _ = both_q(w, book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "9-А"]]), by_kind(identity=SAME_SKIP))      # 9-А is full: NO question (16.3), the reason of the skip
    assert pv["questions"] == [] and pairs(cm["skipped"]) == [(2, "GROUP_FULL")]


def test_c3_skip_at_the_second_step_is_second_group_declined(w):
    stranger(w, "x", "Свободов", "Фарид", w.G3, None)
    pv, cm, _ = both_q(w, book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"]]), by_kind(identity=SAME_SKIP))
    assert pairs(cm["skipped"]) == [(2, "SECOND_GROUP_DECLINED")] and live_groups(w, "Свободов") == ["8-В"]


def test_c4_phones_on_both_sides_that_differ_are_asked_even_when_he_is_in_the_group(w):
    """20.5 а: «counted as the same» needs a missing phone on a side; two different phones are a question (it used to be a silent new student)."""
    stranger(w, "x", "Свободов", "Фарид", w.G2, "+998 90 000 00 01")
    data = book([], [["Свободов", "Фарид", 9, "+998 90 000 00 02", "7-Б"]])
    body = preview(w, data)
    assert body["presumed"] == [] and [q["kind"] for q in body["questions"]] == ["identity"]
    q = body["questions"][0]
    assert q["result_lines"]["same"] == "Он уже в этой группе — ничего не меняем" and q["note_lines"]["other"].startswith("В группе будет два ученика с одинаковым именем")
    pv, cm, _ = both_q(w, data, by_kind(identity=SAME))
    assert pairs(cm["skipped"]) == [(2, "ALREADY_IN_GROUP")] and len(people(w, "Свободов")) == 1
    pv, cm, _ = both_q(w, data, by_kind(identity=OTHER))
    assert len(people(w, "Свободов")) == 2 and live_groups(w, "Свободов") == ["7-Б", "7-Б"]


def test_c5_two_namesakes_in_the_centre_are_one_card_with_the_candidates_in_the_order_of_creation(w):
    a = stranger(w, "a", "Юлдашев", "Рустам", w.G1, "+998 90 555 66 77", created=datetime(2026, 9, 3, 3, 0))
    b = stranger(w, "b", "Юлдашев", "Рустам", None, None, created=datetime(2026, 9, 5, 3, 0))
    data = book([], [["Юлдашев", "Рустам", 9, "+998 93 111 22 33", "7-Б"]])
    (q,) = preview(w, data)["questions"]
    assert q["question"] == "Это кто-то из них?" and [o["key"] for o in q["options"]] == [str(a.id), str(b.id), "other"]
    assert q["options"][0]["label"] == "Да, первый — 9-А, +998\u00a090\u00a0555\u00a066\u00a077" and q["options"][1]["label"] == "Да, второй — без группы, телефон не указан"
    assert [c["label"] for c in q["compare"]] == ["В файле", "В центре 1", "В центре 2"]
    assert q["second_steps"][0]["after"] == [str(a.id)]      # only the one who has other groups has a second step
    pv, cm, _ = both_q(w, data, by_kind(identity={"choice": str(b.id)}))
    assert len(live_groups_of_student(w, b)) == 1 and len(live_groups_of_student(w, a)) == 1 and live_groups(w, "Юлдашев") == ["7-Б", "9-А"]      # the chosen one (b) went to 7-Б, a stays in 9-А, nobody new


def test_c5_two_confirmed_in_the_centre_are_asked_between_them(w):
    """20.5 д: the centre already has a double (the same name AND phone twice): the person chooses."""
    a = stranger(w, "a", "Юлдашев", "Рустам", None, "+998 90 555 66 77", created=datetime(2026, 9, 3, 3, 0))
    b = stranger(w, "b", "Юлдашев", "Рустам", None, "90 555 66 77", created=datetime(2026, 9, 5, 3, 0))
    data = book([], [["Юлдашев", "Рустам", 9, "+998 90 555 66 77", "7-Б"]])
    (q,) = preview(w, data)["questions"]
    assert q["kind"] == "identity" and [o["key"] for o in q["options"]] == [str(a.id), str(b.id), "other"]
    both_q(w, data, by_kind(identity={"choice": str(a.id)}))
    assert [s.id for s in people(w, "Юлдашев") if live_groups_of_student(w, s)] == [a.id]


def live_groups_of_student(w, s):
    w.db.expire_all()
    return w.db.query(StudentGroup).filter_by(student_id=s.id, is_active=True).all()


def test_c6_one_confirmed_and_other_namesakes_is_the_confirmed_one_and_nobody_is_asked(w):
    """20.5 е: one confirmed candidate decides; the unconfirmed ones are not asked about."""
    a = stranger(w, "a", "Юлдашев", "Рустам", None, "+998 90 555 66 77")
    stranger(w, "b", "Юлдашев", "Рустам", None, "+998 91 000 00 00")
    pv, cm, _ = both_q(w, book([], [["Юлдашев", "Рустам", 9, "90 555 66 77", "7-Б"]]), by_kind())
    assert pv["questions"] == [] and [s.id for s in people(w, "Юлдашев") if live_groups_of_student(w, s)] == [a.id]


def test_c7_an_archived_candidate_is_shown_only_when_there_is_nobody_else(w):
    arc = stranger(w, "arc", "Архивов", "Бек", None, None, status="archived")
    data = book([], [["Архивов", "Бек", 9, None, "7-Б"]])
    (q,) = preview(w, data)["questions"]
    assert q["options"][0]["label"] == "Да, это он — он в архиве: верните его в карточке, строку пропустим" and q["result_lines"]["same"] == "Он в архиве — строку пропустим"
    pv, cm, _ = both_q(w, data, by_kind(identity=SAME))
    assert pairs(cm["skipped"]) == [(2, "STUDENT_ARCHIVED")]
    live = stranger(w, "live", "Архивов", "Бек", None, None)
    (q,) = preview(w, data)["questions"]
    assert [o["key"] for o in q["options"]] == ["same", "other"] and q["compare"][-1]["text"] == "Есть также ученик с таким именем в архиве"


# ------------------------------------------------------------------------------------------------------------------ 20.5 б: no phone anywhere, one candidate in other groups - one common question
IDB = [["Каримов", "Алишер", 9, None, "8-В"], ["Юсупов", "Бек", 9, None, "8-В"]]      # s1, s2: in 9-А, no phone; the file sends them to 8-В with no phone


def test_d1_identity_bulk_is_one_question_with_four_answers_and_each_works(w):
    data = book([], IDB + [["Новиков", "Ильдар", 7, None, "8-В"]])
    body = preview(w, data)
    (q,) = body["questions"]
    assert q["kind"] == "identity_bulk" and q["rows"] == [2, 3] and q["title"] == "2 ученика из файла совпали по имени с учениками центра из других групп"
    assert q["question"] == "Это одни и те же ученики?" and [o["label"] for o in q["options"]] == [
        "Да, это они — будут ходить и в группы из файла; платить будут за каждую группу", "Да, это они — в группы из файла не добавлять", "Нет, это другие ученики — создадим новые карточки", "Решить по одному"]
    assert [(i["row"], i["full_name"], i["from_groups"], i["to_group"]) for i in q["items"]] == [(2, "Каримов Алишер", ["9-А"], "8-В"), (3, "Юсупов Бек", ["9-А"], "8-В")]
    assert body["counts"]["students_pending"] == 2 and body["counts"]["students_enrolled"] == 1      # the new one of row 4 does not wait
    pv, cm, _ = both_q(w, data, by_kind(identity_bulk={"choice": "add"}))
    assert live_groups(w, "Каримов", "Алишер") == ["8-В", "9-А"] and live_groups(w, "Юсупов") == ["8-В", "9-А"] and cm["counts"]["students_enrolled"] == 3
    s1 = w.db.get(Student, w.s1.id)
    assert [a for a, c in journal(w, s1)] == ["import_same_student"] and s1.group_id == w.G1.id      # the trace; the main group is the same


def test_d1_identity_bulk_skip(w):
    pv, cm, _ = both_q(w, book([], IDB), by_kind(identity_bulk={"choice": "skip"}))
    assert pairs(cm["skipped"]) == [(2, "SECOND_GROUP_DECLINED"), (3, "SECOND_GROUP_DECLINED")] and live_groups(w, "Каримов", "Алишер") == ["9-А"]


def test_d1_identity_bulk_other_creates_new_cards(w):
    pv, cm, _ = both_q(w, book([], IDB), by_kind(identity_bulk={"choice": "other"}))
    assert cm["counts"]["students_new"] == 2 and len(people(w, "Каримов")) == 3 and live_groups(w, "Юсупов") == ["8-В", "9-А"]      # a new Юсупов Бек in 8-В


def test_d1_identity_bulk_by_one_turns_the_rows_into_cards(w):
    body = preview(w, book([], IDB))
    qid = body["questions"][0]["id"]
    after = preview(w, book([], IDB), {"plan_token": "", "answers": {qid: {"choice": "by_one"}}, "overrides": {}})
    assert sorted(q["kind"] for q in after["questions"]) == ["identity", "identity", "identity_bulk"] and after["counts"]["students_pending"] == 2
    pv, cm, _ = both_q(w, book([], IDB), by_kind(identity_bulk={"choice": "by_one"}, identity=lambda q: SAME_ADD if q["rows"] == [2] else OTHER))
    assert live_groups(w, "Каримов", "Алишер") == ["8-В", "9-А"] and cm["counts"]["students_new"] == 1


# ------------------------------------------------------------------------------------------------------------------ Г: the same name inside the file
def test_e1_the_same_phone_in_two_rows_is_one_student_in_both_groups_with_one_line(w):
    data = book([], [["Новиков", "Ильдар", 7, "+998 90 123 45 67", "7-Б"], ["Новиков", "Ильдар", 7, "90 123 45 67", "8-В"], ["Новиков", "Ильдар", 7, "998901234567", "7-Б"]])
    pv, cm, _ = both_q(w, data, by_kind())
    assert pv["questions"] == [] and len(people(w, "Новиков")) == 1 and live_groups(w, "Новиков") == ["7-Б", "8-В"]
    assert pairs(cm["skipped"]) == [(4, "DUPLICATE_IN_FILE")] and cm["counts"]["students_new"] == 1 and cm["counts"]["students_enrolled"] == 2
    assert [i["message"] for i in pv["issues"] if i["code"] == "TWO_GROUPS_IN_FILE"] == ["Учеников в двух группах: 1 — платить будут за каждую группу"]


def test_e2_a_pair_without_a_phone_is_asked_and_one_student_is_in_both_groups(w):
    data = book([], [["Новиков", "Ильдар", 7, "+998 90 123 45 67", "7-Б"], ["Новиков", "Ильдар", 7, None, "8-В"]])
    (q,) = preview(w, data)["questions"]
    assert q["kind"] == "file_pair" and q["title"] == "Новиков Ильдар указан в файле дважды" and q["rows"] == [2, 3]
    assert [(o["key"], o["partition"]) for o in q["options"]] == [("same", [[2, 3]]), ("different", [[2], [3]])]
    assert [(c["label"], c["text"]) for c in q["compare"]] == [("Строка 2", "7-Б · +998 90 123 45 67"), ("Строка 3", "8-В · телефона нет")]
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"choice": "same"}))
    assert len(people(w, "Новиков")) == 1 and live_groups(w, "Новиков") == ["7-Б", "8-В"] and cm["counts"]["students_new"] == 1 and cm["counts"]["students_enrolled"] == 2
    st = people(w, "Новиков")[0]
    assert st.group_id == w.G2.id      # the first row is the main group
    pv, cm, _ = both_q(w, book([], [["Орлов", "Руслан", 7, "+998 90 123 45 68", "7-Б"], ["Орлов", "Руслан", 7, None, "8-В"]]), by_kind(file_pair={"partition": [[2], [3]]}))
    assert len(people(w, "Орлов")) == 2


def test_e2_a_pair_in_one_group_one_student_the_second_row_is_a_repeat(w):
    data = book([], [["Новиков", "Ильдар", 7, "+998 90 123 45 67", "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]])
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"choice": "same"}))
    assert pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE")] and len(people(w, "Новиков")) == 1


def test_e3_three_rows_are_answered_by_a_partition_and_a_wrong_partition_is_a_changed_question(w):
    data = book([], [["Новиков", "Ильдар", 7, "+998 90 123 45 67", "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"], ["Новиков", "Ильдар", 7, "+998 93 000 00 00", "8-В"]])
    body = preview(w, data)
    (q,) = body["questions"]
    assert q["title"] == "Новиков Ильдар указан в файле 3 раза" and q["rows"] == [2, 3, 4] and q["options"] == [] and [c["row"] for c in q["row_choices"]] == [3, 4]
    assert [o["key"] for o in q["row_choices"][1]["options"]] == ["same_as:2", "other", "same_as:3"]
    wrong = {"plan_token": body["plan_token"], "answers": {q["id"]: {"partition": [[2, 3], [5]]}}, "overrides": {}}
    r = send(w, "commit", data, wrong).json()
    assert r["ok"] is False and r["issues"][0]["code"] == "QUESTIONS_CHANGED" and active_memberships(w) == 6
    pv, cm, _ = both_q(w, data, by_kind(file_pair={"partition": [[2, 3], [4]]}))      # rows 2 and 3 are one student (the same group), row 4 another
    assert len(people(w, "Новиков")) == 2 and pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE")]
    assert pv["questions"][0]["state_text"] == "Строки 2 и 3 — один ученик, строка 4 — другой ученик: создадим 2 ученика"


def test_e4_a_confirmed_student_without_groups_in_two_groups_is_enrolled_in_both_without_a_question(w):
    """20.5 ж."""
    x = stranger(w, "x", "Рахимов", "Жасур", None, "+998 90 555 44 33")
    pv, cm, _ = both_q(w, book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б"], ["Рахимов", "Жасур", 9, "90 555 44 33", "8-В"]]), by_kind())
    assert pv["questions"] == [] and live_groups(w, "Рахимов") == ["7-Б", "8-В"] and len(people(w, "Рахимов")) == 1
    assert any(i["code"] == "TWO_GROUPS_IN_FILE" for i in pv["issues"])
    w.db.expire_all()
    assert w.db.get(Student, x.id).group_id == w.G2.id      # the first row of the file is the main group


# ------------------------------------------------------------------------------------------------------------------ 16.8 / 20.4: the write and the questions
def test_f1_a_write_without_the_answers_writes_nothing_and_says_what_is_asked(w):
    stranger(w, "x", "Свободов", "Фарид", None, None)
    data = book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]])
    before = active_memberships(w)
    token = preview(w, data)["plan_token"]
    body = send(w, "commit", data, {"plan_token": token, "answers": {}, "overrides": {}}).json()      # the token of the preview, no answers: what is asked is still asked
    assert body["ok"] is False and [(i["code"], i["message"]) for i in body["issues"]] == [("QUESTIONS_PENDING", "Ответьте на все вопросы по файлу — ничего не записано")]
    assert body["counts"]["students_pending"] == 1 and [q["kind"] for q in body["questions"]] == ["identity"] and body["plan_token"] == token
    for stop in (send(w, "commit", data).json(), send(w, "commit", data, empty()).json()):      # 21.7: no token at all - the plan has a question: the state is shown, nothing is written
        assert stop["ok"] is False and [(i["code"], i["message"]) for i in stop["issues"]] == [("QUESTIONS_CHANGED", "Сначала проверьте файл ещё раз: ответы на вопросы не получены")]      # 26.4: its own words, the same code
        assert stop["counts"]["students_pending"] == 1 and [q["kind"] for q in stop["questions"]] == ["identity"] and stop["plan_token"] == token
    assert active_memberships(w) == before and people(w, "Новиков") == []


def test_f2_the_centre_changed_between_the_preview_and_the_write(w):
    """A candidate joined a group (another person did it by hand): the id of the question changed - the old answer is not applied, nothing is written."""
    x = stranger(w, "x", "Свободов", "Фарид", None, None)
    data = book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"]])
    decisions, pv = settle(w, data, by_kind(identity=SAME))
    mid = client(w, "admin").post(f"/api/v1/auth/org/groups/{w.G3.id}/students/{x.id}")      # the admin adds him to 8-В by hand
    assert mid.status_code == 200, mid.text
    before = active_memberships(w)
    r = send(w, "commit", data, decisions).json()
    assert r["ok"] is False and r["issues"][0]["code"] == "QUESTIONS_CHANGED" and r["issues"][0]["message"] == "Данные в центре изменились — ответьте ещё раз"
    assert active_memberships(w) == before and live_groups(w, "Свободов") == ["8-В"]
    assert r["questions"][0]["second_steps"] and r["counts"]["students_pending"] == 1      # the actual question: now he has another group


def test_f2_an_action_that_does_not_touch_the_candidate_keeps_the_ids(w):
    stranger(w, "x", "Свободов", "Фарид", None, None)
    data = book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"]])
    first = preview(w, data)
    stranger(w, "y", "Посторонний", "Человек", w.G3, None)
    assert preview(w, data)["questions"][0]["id"] == first["questions"][0]["id"]


def test_f3_the_day_changed_between_the_preview_and_the_write(w, clock):
    stranger(w, "x", "Свободов", "Фарид", None, None)
    data = book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"]])
    decisions, pv = settle(w, data, by_kind(identity=SAME))
    clock.set("2026-10-22 09:00")
    before = active_memberships(w)
    r = send(w, "commit", data, decisions).json()
    assert r["ok"] is False and r["issues"][0]["code"] == "QUESTIONS_CHANGED" and active_memberships(w) == before


def test_f4_a_switch_of_a_row_that_is_not_in_the_list_and_a_foreign_token_stop_the_write_an_answer_to_an_unknown_question_with_the_same_token_is_ignored(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]])
    body = preview(w, data)
    before = active_memberships(w)
    for decisions in ({"plan_token": body["plan_token"], "answers": {}, "overrides": {"3": "other"}},      # row 3 is a new student, not «counted as the same»
                      {"plan_token": "0" * 64, "answers": {}, "overrides": {}},
                      {"plan_token": "0" * 64, "answers": {"f" * 64: {"choice": "same"}}, "overrides": {}},      # another token: the unknown answer does not save it
                      {"plan_token": "", "answers": {"f" * 64: {"choice": "same"}}, "overrides": {}}):      # 21.7: no token, the plan has a row «counted as the same»
        r = send(w, "commit", data, decisions).json()
        assert r["ok"] is False and r["issues"][0]["code"] == "QUESTIONS_CHANGED", decisions
        shown = preview(w, data, decisions)      # the preview does not stop: it shows the questions as they are
        assert shown["ok"] is True
    assert active_memberships(w) == before and people(w, "Новиков") == []
    stray = {"plan_token": body["plan_token"], "answers": {"f" * 64: {"choice": "same"}}, "overrides": {}}      # 21.7: the token is the same - the answer to a question the file does not ask any more is ignored
    assert [i["code"] for i in preview(w, data, stray)["issues"] if i["code"] == "QUESTIONS_CHANGED"] == []      # and the preview does not warn about it
    r = send(w, "commit", data, stray).json()
    assert r["ok"] is True and people(w, "Новиков") != [] and r["counts"]["students_new"] == 1


def test_f5_the_token_covers_the_list_counted_as_the_same(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"]])
    a = preview(w, data)["plan_token"]
    w.db.get(Student, w.s4.id).student_phone = "+998 90 777 66 55"      # the phone appeared: «counted as the same» does not hold any more (the file has no phone, he has one: still the same)
    w.db.commit()
    stranger(w, "z", "Ахмедов", "Тимур", w.G2, None, created=datetime(2026, 8, 1, 3, 0))      # a second namesake in the group, older: HE answers the row now
    b = preview(w, data)
    assert a != b["plan_token"]


# ------------------------------------------------------------------------------------------------------------------ 20.5 а-в: the repeated loads
def test_g1_the_same_file_loaded_again_without_phones_asks_nothing(w):
    """The file is loaded, everybody is written; the same file again: every row is counted as the same (they are in the group, no phone) - ZERO required questions."""
    data = book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Орлов", "Руслан", 7, None, "7-Б"], ["Саидов", "Тимур", 7, None, "8-В"]])
    pv, cm, _ = both_q(w, data, by_kind())
    again = preview(w, data)
    assert again["questions"] == [] and again["counts"]["students_pending"] == 0 and again["counts"]["students_unchanged"] == 3 and len(again["presumed"]) == 3 and again["counts"]["students_enrolled"] == 0
    pv, cm, _ = both_q(w, data, by_kind())
    assert cm["counts"]["students_enrolled"] == 0 and len(people(w, "Новиков")) == 1


def test_g2_a_second_file_without_phones_for_the_second_groups_is_one_common_question_not_n_cards(w):
    """The file for 7-Б is in; the second file (the same people, no phones) puts the same people in 8-В: ONE common question for all (20.5 б), not a card for each."""
    both_q(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Орлов", "Руслан", 7, None, "7-Б"], ["Саидов", "Тимур", 7, None, "7-Б"]]), by_kind())
    second = book([], [["Новиков", "Ильдар", 7, None, "8-В"], ["Орлов", "Руслан", 7, None, "8-В"], ["Саидов", "Тимур", 7, None, "8-В"]])
    body = preview(w, second)
    assert [q["kind"] for q in body["questions"]] == ["identity_bulk"] and body["questions"][0]["rows"] == [2, 3, 4] and body["counts"]["students_pending"] == 3
    pv, cm, _ = both_q(w, second, by_kind(identity_bulk={"choice": "add"}))
    assert live_groups(w, "Новиков") == ["7-Б", "8-В"] and cm["counts"]["students_enrolled"] == 3 and cm["counts"]["students_new"] == 0


def test_g3_extra_words_with_the_same_phone_are_a_candidate_with_a_question(w):
    """20.8: «Karimov Aziz o'g'li» with the phone of «Каримов Азиз» is a candidate WITH a question; without the phone he is nobody's candidate."""
    x = stranger(w, "x", "Каримов", "Азиз Рустамович", None, "+998 90 111 22 33")
    stranger(w, "y", "Каримов", "Тимур", None, "+998 90 111 22 34")
    pv = preview(w, book([], [["Karimov", "Azizz o'g'li", 8, "+998901112233", "7-Б"]]))
    assert pv["questions"] == []      # «Azizz» is another word: no candidate
    data = book([], [["Каримов", "Азиз Рустамович угли", 8, "+998901112233", "7-Б"]])      # the words of the centre + «угли»: ONE extra word, the same phone
    (q,) = preview(w, data)["questions"]
    assert q["kind"] == "identity" and q["compare"][1]["label"] == "В центре"
    assert preview(w, book([], [["Каримов", "Азиз Рустамович угли", 8, None, "7-Б"]]))["questions"] == []      # the same words, NO phone: not a candidate


def test_g4_the_phone_of_another_name_is_a_calm_line_and_the_names_of_all_groups_are_in_the_skip(w):
    stranger(w, "bro", "Юсупов", "Бекзод", w.G1, "+998 90 000 00 77")
    pv = preview(w, book([], [["Юсупов", "Нодир", 8, "90 000 00 77", "7-Б"]]))
    assert [(i["row"], i["message"]) for i in pv["issues"] if i["code"] == "PHONE_SHARED"] == [(2, "Этот телефон уже указан у ученика «Юсупов Бекзод»")] and pv["questions"] == []


# ------------------------------------------------------------------------------------------------------------------ 20.6 the write: the modes and the refusals
def test_h1_a_student_without_groups_joined_another_group_between_the_plan_and_the_write_is_not_added(w, monkeypatch):
    """The row has no question (confirmed, no groups); another person puts him in 8-В before the write: the row says IN_OTHER_GROUP with the group, nothing is added (a transfer is never made by a file)."""
    from src.auth import import_ops

    x = stranger(w, "x", "Рахимов", "Жасур", None, "+998 90 555 44 33")
    real = import_ops.build_plan

    def plan_then_enrol(*a, **k):
        plan = real(*a, **k)
        assert client(w, "admin").post(f"/api/v1/auth/org/groups/{w.G3.id}/students/{x.id}").status_code == 200
        return plan

    monkeypatch.setattr(import_ops, "build_plan", plan_then_enrol)
    out = send(w, "commit", book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]])).json()
    assert out["ok"] is True and pairs(out["skipped"]) == [(2, "IN_OTHER_GROUP")] and out["counts"]["students_enrolled"] == 1
    assert out["skipped"][0]["message"] == "Ученик уже есть в центре и состоит в группе «8-В». Перевод выполните вручную — при переводе переносятся оплаты" and live_groups(w, "Рахимов") == ["8-В"]


def test_h2_a_second_group_whose_candidate_changed_groups_at_the_write_is_not_added(w, monkeypatch):
    """Consent given for «8-В»; before the write he is taken out of 8-В and put in 9-А by hand: the groups differ from the ones the person was asked about - IN_OTHER_GROUP, nothing added."""
    from src.auth import import_ops

    data = book([], [AZIZ_TO_7B])
    decisions, pv = settle(w, data, BULK_ALL)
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


def test_h3_membership_conflict_is_already_in_the_group_and_rule_refusals_are_the_words_of_the_row(w, monkeypatch):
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
    c = out["counts"]
    assert c["students_total"] == c["students_enrolled"] + c["students_unchanged"] + c["students_skipped"] == 5


def test_h4_the_return_of_a_student_who_left_earlier_is_told_in_the_card_and_in_the_line(w, clock):
    clock.set("2026-10-19 12:00")
    assert client(w, "admin").delete(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.s5.id}").status_code == 200      # Рашидова leaves 7-Б two days before
    clock.set("2026-10-21 14:00")
    data = book([], [["Рашидова", "Малика", 7, None, "7-Б"]])
    (q,) = preview(w, data)["questions"]
    assert q["result_lines"]["same"] == "Добавим его в «7-Б». Новая карточка не создаётся. Он возвращается в группу — оплата с ближайшего занятия."
    pv, cm, _ = both_q(w, data, by_kind(identity=SAME))
    assert [i["message"] for i in pv["issues"] if i["code"] == "RETURN_TO_GROUP"] == ["возвращается в группу — оплата с ближайшего занятия"] and live_groups(w, "Рашидова") == ["7-Б"]
    assert [a for a, c in journal(w, w.db.get(Student, w.s5.id))] == ["import_same_student"]


def test_h5_the_openings_of_a_student_of_the_centre_are_not_written_and_the_row_says_so(w):
    from datetime import date

    stranger(w, "x", "Рахимов", "Жасур", None, "+998 90 555 44 33")
    pv, cm, _ = both_q(w, book([], [["Рахимов", "Жасур", 9, "90 555 44 33", "7-Б", None, date(2026, 10, 31)]]), by_kind(), who="owner")
    assert [(i["row"], i["message"]) for i in pv["issues"] if i["field"] == "Остаток"] == [(2, "В файле у него указаны оплата или долг — для уже существующего ученика они не запишутся. Внесите в его карточке")]
    assert pv["counts"]["openings"] == 0 and cm["counts"]["openings"] == 0


# ------------------------------------------------------------------------------------------------------------------ 3б: the check of the money handed out (20.11)
def test_i1_a_row_with_a_payment_or_a_debt_goes_through_the_same_check_as_the_adding_by_hand(w, monkeypatch):
    """The adding by hand with an opening balance goes through ``IssuedWatch`` (``router.add_student_to_group``); the import does the same for a row with «оплачено до» / a debt, and not for a row without them.
    A refusal of the check (a debt over money already handed out that nobody confirmed) is the refusal of THIS row (ROW_REFUSED, its words); the other rows are written."""
    from datetime import date

    from src.auth import issued_check
    from src.auth.ops_rules import OpsError

    seen = []
    real_around = issued_check.IssuedWatch.around

    def around(self, action):
        seen.append(sorted(str(g) for g in self._groups))
        return real_around(self, action)

    monkeypatch.setattr(issued_check.IssuedWatch, "around", around)
    rows = [["Платный", "Ученик", 7, None, "7-Б", None, date(2026, 10, 31)], ["Простой", "Ученик", 7, None, "7-Б"]]
    pv, cm, _ = both_q(w, book([], rows), by_kind(), who="owner")
    assert seen == [[str(w.G2.id)]] and cm["counts"]["openings"] == 1 and cm["counts"]["students_enrolled"] == 2      # the preview does not run the check; the write ran it once: for the row with the opening, not for the other

    def refuse(self):
        raise OpsError(409, "ISSUED_DEBTS_REQUIRED", "Изменение создаёт долг у ученика. Проверьте список и подтвердите его")

    monkeypatch.setattr(issued_check.IssuedWatch, "settle", refuse)
    rows = [["Отказной", "Ученик", 7, None, "7-Б", None, date(2026, 10, 31)], ["Другой", "Ученик", 7, None, "7-Б"]]
    out = send(w, "commit", book([], rows), None, "owner").json()
    assert out["ok"] is True and pairs(out["skipped"]) == [(2, "ROW_REFUSED")] and out["skipped"][0]["reason"].startswith("Изменение создаёт долг у ученика") and out["counts"]["students_enrolled"] == 1
    assert people(w, "Отказной") == [] and len(people(w, "Другой")) == 1      # the refused row left nobody behind


def test_j1_a_pair_in_two_groups_keeps_the_class_of_the_first_row_says_so_and_each_row_has_its_own_opening(w):
    """16.4: the class and the comment are the first row's (a line for the second row when they differ); the payment of each row goes into the stay of ITS group."""
    from datetime import date

    from src.models.auth import MembershipOpeningBalance

    data = book([], [["Новиков", "Ильдар", 7, "+998901234567", "7-Б", None, date(2026, 10, 31)], ["Новиков", "Ильдар", 8, "90 123 45 67", "8-В", None, date(2026, 11, 15)]])
    pv, cm, _ = both_q(w, data, by_kind(), who="owner")
    assert [(i["row"], i["message"]) for i in pv["issues"] if i["code"] == "PERSON_DATA_DIFFERS"] == [(3, "Класс и комментарий взяты из строки 2 — в этой строке они другие")]
    (st,) = people(w, "Новиков")
    assert st.class_level == 7 and cm["counts"]["openings"] == 2
    w.db.expire_all()
    paid = {w.db.get(StudentGroup, o.membership_id).group_id: o.paid_until for o in w.db.query(MembershipOpeningBalance).filter_by(org_id=w.org.id, voided_at=None)}
    assert paid == {w.G2.id: date(2026, 10, 31), w.G3.id: date(2026, 11, 15)}

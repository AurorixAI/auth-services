"""ALGO-80 step 2 (server) - what a file of students may say about a person and a group, and what the answer tells the screen (spec 9, 10, 12).

* one key of a phone (12.1) and one key of a name (12.3): a person is the same person however the cell is typed;
* the namesake with / without a phone is decided by his GROUP (12.2): the same group = he is already there, another = IN_OTHER_GROUP, none = the row stops;
* one student, one row (9.3); the lines of the group level (9.4: no price, seats differ; 12.6: groups the file creates);
* the openings of a caller without the right to money are not read at all, ONE line says so (9.5 / 12.7);
* a group without a limit takes everybody, a full one stops at its limit (9.6);
* the counters add up (9.8) and every skipped row has a ``kind`` and a short ``reason`` (12.11).
The preview and the write say the same in every test (the helper ``both``).  The money of the entry is in ``test_import_step2_money_pg.py``."""
import pytest

from src.auth import import_ops
from src.models.auth import GroupPrice, Student, StudentGroup

from tests.import_q_helpers import answer_with, both_q, preview, required_rows, send
from tests.ops_helpers import new_group, new_student  # noqa: F401
from tests.test_import_existing_group_pg import (  # noqa: F401  (fixtures and helpers of the matrix)
    active_memberships, book, build_d0, clock, client, counted, in_group, needs_pg, pairs, pg_session, post, students_of, w,
)

pytestmark = needs_pg
SKIP_CODES = ("GROUP_ARCHIVED", "IN_OTHER_GROUP", "STUDENT_ARCHIVED", "DUPLICATE_IN_FILE", "ALREADY_IN_GROUP", "GROUP_FULL", "ROW_ERROR", "LESSON_IN_PROGRESS", "ROW_LOCKED", "ROW_REFUSED", "SECOND_GROUP_DECLINED", "LEAVE_UNDO_SINGLE_ONLY")


def both(w, data, who="admin", rows=None, rule=None):
    """Preview (answered by ``rule`` when the file asks questions), then write the SAME file with the answers: counters and the pairs «row, code» are equal; 9.8: the rows with data = enrolled + unchanged +
    skipped in both; 12.11 for every skipped row."""
    pv, cm, _decisions = both_q(w, data, rule or answer_with(), who)
    for answer in (pv, cm):
        c = answer["counts"]
        assert c["students_total"] == c["students_enrolled"] + c["students_unchanged"] + c["students_skipped"], c
        assert c["students_failed"] <= c["students_skipped"]
        if rows is not None:
            assert c["students_total"] == rows
        for s in answer["skipped"]:
            assert s["kind"] in ("info", "failed", "refused") and s["reason"], s
            assert (s["kind"] == "info") == (s["code"] == "ALREADY_IN_GROUP")
    return pv, cm


def count_of(w, last):
    w.db.expire_all()
    return w.db.query(Student).filter_by(org_id=w.org.id, last_name=last).count()


# ------------------------------------------------------------------------------------------------------------------ 12.1 the key of a phone
@pytest.mark.parametrize("a,b", [
    ("+998901234567", "998901234567"), ("+998901234567", "90 123 45 67"), ("+998901234567", "8 90 123 45 67"), ("+998901234567", "+998 (90) 123-45-67"),
    ("+7 701 234 56 78", "8 701 234 56 78"),
])
def test_p0_the_same_phone_in_every_way_of_typing_has_one_key(a, b):
    assert import_ops.phone_key(a) == import_ops.phone_key(b) is not None


@pytest.mark.parametrize("a,b", [("+7 990 123-45-67", "90 123 45 67"), ("901234568", "901234567"), ("+998901234567", "+7 901 234 56 78")])
def test_p0_different_phones_have_different_keys(a, b):
    assert import_ops.phone_key(a) != import_ops.phone_key(b)


def test_p0_no_digits_is_no_phone_and_an_exponent_is_not_readable():
    assert import_ops.phone_key("-") is None and import_ops.phone_key("нет") is None and import_ops.phone_key(None) is None and import_ops.phone_key("") is None
    assert import_ops.phone_unreadable("9,98901E+11") and import_ops.phone_unreadable("9.98901e+11") and not import_ops.phone_unreadable("+998901234567")


@pytest.mark.parametrize("typed", ["998901112200", "90 111 22 00", "+998 (90) 111-22-00", "8 90 111 22 00"])
def test_p1_a_student_of_the_centre_is_found_by_his_phone_however_it_is_typed(w, typed):
    """«Каримов Азиз» (8-В, +998901112200): the file says 7-Б -> he is NOT created again, he is found by his phone (rule 1 + rule 5: «add him to the group of the file too?», the answer «no»)."""
    pv, cm = both(w, book([], [["Каримов", "Азиз", 8, typed, "7-Б"]]), rows=1, rule=answer_with(second="skip"))
    assert pairs(pv["skipped"]) == [(2, "SECOND_GROUP_DECLINED")] and pv["counts"]["students_new"] == 0 and pv["counts"]["students_existing"] == 1
    assert "«8\u2011В»" in cm["skipped"][0]["message"] and count_of(w, "Каримов") == 2                    # Алишер and Азиз, nobody new


def test_p2_another_number_is_another_person_and_a_row_twice_in_one_file_is_one_row(w):
    pv, cm = both(w, book([], [["Каримов", "Азиз", 8, "901112201", "7-Б"]]), rows=1, rule=answer_with("new"))      # another phone: a row of the list «Это он или новый?» (rule 4), the answer «another»
    assert pv["counts"]["students_new"] == 1 and cm["counts"]["students_enrolled"] == 1 and count_of(w, "Каримов") == 3
    pv, cm = both(w, book([], [["Новиков", "Ильдар", 7, "+998 90 555 11 22", "7-Б"], ["Новиков", "Ильдар", 7, "998905551122", "7-Б"],
                               ["Новиков", "Ильдар", 7, "8 90 555 11 22", "7-Б"]]), rows=3)
    assert pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE"), (4, "DUPLICATE_IN_FILE")] and cm["counts"]["students_enrolled"] == 1 and count_of(w, "Новиков") == 1
    assert [s["student"] for s in cm["skipped"]] == ["Новиков Ильдар"] * 2


def test_p3_a_phone_that_is_a_number_in_the_exponent_form_is_a_warning_and_the_row_goes_without_a_phone(w):
    pv, cm = both(w, book([], [["Новиков", "Ильдар", 7, "9,98901E+11", "7-Б"], ["Петров", "Пётр", 7, "-", "7-Б"]]), rows=2)
    lines = [i for i in cm["issues"] if i["code"] == "PHONE_UNREADABLE"]
    assert [(i["row"], i["level"], i["message"]) for i in lines] == [(2, "warning", "Телефон не распознан — введите его текстом, например +998901234567")]
    w.db.expire_all()
    assert [s.student_phone for s in w.db.query(Student).filter(Student.org_id == w.org.id, Student.last_name.in_(["Новиков", "Петров"]))] == [None, None]


# ------------------------------------------------------------------------------------------------------------------ 12.2 the namesake
# (phones of the namesakes of the centre and their group) x (the phone and the group of the file) -> the answer of the person and the code of the row; ``None`` = the row is written.
# SPEC 29 / 34.3: exactly one similar student is in the group and the phones do not contradict = the default «Это он» (no answer needed); a phone on both sides that differs, or nobody in the group = the person is asked.
NAMESAKE = [
    ("bare_same_group", [(None, "G2")], "+998905550001", "7-Б", None, "ALREADY_IN_GROUP", 1),
    ("bare_other_group", [(None, "G3")], "+998905550001", "7-Б", answer_with("student", "skip"), "SECOND_GROUP_DECLINED", 1),
    ("bare_no_group", [(None, None)], "+998905550001", "7-Б", answer_with("student"), None, 1),
    ("bare_two", [(None, "G2"), (None, None)], "+998905550001", "7-Б", None, "ALREADY_IN_GROUP", 2),
    ("phone_same_group", [("+998905550002", "G2")], None, "7-Б", None, "ALREADY_IN_GROUP", 1),
    ("phone_other_group", [("+998905550002", "G3")], None, "7-Б", answer_with("student", "skip"), "SECOND_GROUP_DECLINED", 1),
    ("phone_no_group", [("+998905550002", None)], None, "7-Б", answer_with("student"), None, 1),
    ("phone_two", [("+998905550002", "G2"), ("+998905550003", None)], None, "7-Б", None, "ALREADY_IN_GROUP", 2),
    ("other_phone_in_the_group_is_asked", [("+998905550002", "G2")], "+998905550009", "7-Б", answer_with("new"), None, 2),
    ("other_phone_is_the_same", [("+998905550002", "G2")], "+998905550009", "7-Б", answer_with("student"), "ALREADY_IN_GROUP", 1),
    ("same_phone_is_he", [("+998905550002", None)], "90 555 00 02", "7-Б", None, None, 1),
]


@pytest.mark.parametrize("case,centre,phone,group,rule,code,people", NAMESAKE, ids=[c[0] for c in NAMESAKE])
def test_h1_the_namesake_is_decided_by_the_phone_then_by_the_group(w, case, centre, phone, group, rule, code, people):
    groups = {"G2": w.G2, "G3": w.G3, None: None}
    for i, (centre_phone, centre_group) in enumerate(centre):
        new_student(w.db, w.org, w.ids, f"hom{i}", "Тёзкин", "Тёзка", groups[centre_group], phone=centre_phone)
    w.db.commit()
    pv, cm = both(w, book([], [["Тёзкин", "Тёзка", 9, phone, group]]), rows=1, rule=rule)
    if code is None:
        assert pv["skipped"] == [] and cm["counts"]["students_enrolled"] == 1
    else:
        assert pairs(cm["skipped"]) == [(2, code)] and cm["counts"]["students_enrolled"] == 0
    assert count_of(w, "Тёзкин") == people                                 # a namesake is never created behind the back of the one who may be him: only an answer «another student» makes a new card
    if code == "SECOND_GROUP_DECLINED":
        assert "«8\u2011В»" in cm["skipped"][0]["message"]
    if rule is None and code == "ALREADY_IN_GROUP":
        assert [e["row"] for e in pv["review"]] == [2] and required_rows(pv) == [] and pv["review"][0]["chosen_by"] == "default"      # the default «Это он» is listed and nobody is asked


def test_h2_the_card_of_a_namesake_who_has_no_phone_says_so(w):
    new_student(w.db, w.org, w.ids, "hom", "Тёзкин", "Тёзка", None)
    w.db.commit()
    (e,) = post(w, "preview", book([], [["Тёзкин", "Тёзка", 9, "+998905550001", "7-Б"]])).json()["review"]
    assert e["similar"][0]["text"].startswith("без группы · телефон не указан")


# ------------------------------------------------------------------------------------------------------------------ 12.3 the key of a name
def test_n1_yo_and_repeated_spaces_in_a_name_of_a_person(w):
    new_student(w.db, w.org, w.ids, "elk", "Елкина", "Елена", None)
    w.db.commit()
    pv, cm = both(w, book([], [["Ёлкина", "Ёлена", 7, None, "7-Б"], ["Ёлкина", "Елена ", 7, None, "7-Б"]]), rows=2, rule=answer_with("student"))      # a row of the list each; the answer: it is he
    assert pv["counts"]["students_new"] == 0 and pv["counts"]["students_existing"] == 2                              # found, not created again
    assert pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE")] and count_of(w, "Елкина") == 1 and count_of(w, "Ёлкина") == 0
    pv, cm = both(w, book([], [["Рахим  ов", "Али", 7, None, "7-Б"], ["Рахим ов", "Али", 7, None, "7-Б"]]), rows=2, rule=answer_with("row"))      # no phone: the same name twice - the second row is asked, the answer «the same as row 2»
    assert pairs(cm["skipped"]) == [(3, "DUPLICATE_IN_FILE")]


# ------------------------------------------------------------------------------------------------------------------ 9.3 one student in two groups of the file (16.3 Г: the pair is asked, the answer «one student» writes both groups)
def test_d1_the_same_name_in_two_groups_of_the_file_is_asked_and_the_answer_writes_one_student_in_both(w):
    pv, cm = both(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б"], ["Новиков", "Ильдар", 7, None, "8-В"], ["Новиков", "Ильдар", 7, None, "7-Б"]]), rows=3,
                  rule=answer_with("row"))
    assert pairs(cm["skipped"]) == [(4, "DUPLICATE_IN_FILE")] and cm["counts"]["students_enrolled"] == 2 and cm["counts"]["students_new"] == 1
    assert in_group(w, "Новиков", w.G2) == 1 and in_group(w, "Новиков", w.G3) == 1 and count_of(w, "Новиков") == 1


# ------------------------------------------------------------------------------------------------------------------ 9.4 / 12.4 / 12.5 / 12.6 the lines of the group level
def lines(answer, code):
    return [(i["row"], i["message"]) for i in answer["issues"] if i["code"] == code]


def price(w, group, amount, valid_from):
    w.db.add(GroupPrice(group_id=group.id, amount=amount, valid_from=valid_from))
    w.db.commit()


def test_g1_a_group_without_a_price_is_told_once_whatever_the_number_of_rows(w):
    pv, cm = both(w, book([], students_of(3, "Нов", "7-Б")), rows=3)
    for answer in (pv, cm):
        assert lines(answer, "GROUP_NO_PRICE") == [(0, "7-Б: у группы нет цены — оплата не считается, пока цена не задана")]


@pytest.mark.parametrize("amount,valid_from", [(300_000, "2026-01-01"), (0, "2026-01-01"), (300_000, "2027-03-01")], ids=["priced", "free", "price_starts_later"])
def test_g2_a_group_with_a_row_of_the_price_history_is_not_told(w, amount, valid_from):
    from datetime import date
    price(w, w.G2, amount, date.fromisoformat(valid_from))
    pv, _cm = both(w, book([], students_of(1, "Нов", "7-Б")))
    assert lines(pv, "GROUP_NO_PRICE") == []


def test_g3_the_group_that_gets_nobody_and_the_group_the_file_creates_have_no_line_of_their_own(w):
    pv, cm = both(w, book([["Малая", 9, None, 5]], [["Новиков", "Ильдар", 7, None, "Малая"], ["Каримов", "Алишер", 9, None, "9-А"]]), rows=2)    # 9-А: Алишер is there already
    for answer in (pv, cm):
        assert lines(answer, "GROUP_NO_PRICE") == [] and lines(answer, "GROUP_SEATS_DIFFER") == []
        assert [c for c, _ in [(i["code"], 0) for i in answer["issues"]]] == ["GROUPS_CREATED_BARE"]
        assert lines(answer, "GROUPS_CREATED_BARE") == [(0, "Группа «Малая» создаётся без цены и расписания. Задайте их в карточке группы — оплата не считается, пока цена не задана")]


def test_g4_the_seats_of_the_sheet_differ_from_the_seats_of_the_group(w):
    for given, expect in ((20, [(0, "7-Б: в группе мест 30, в файле 20 — действует 30")]), (30, []), (None, [])):            # the same / an empty cell: no line
        pv, _cm = both(w, book([["7-Б", 9, None, given]], students_of(1, f"Нов{given}", "7-Б")))
        assert lines(pv, "GROUP_SEATS_DIFFER") == expect, given


def test_g5_a_group_without_a_limit_says_so(w):
    w.G2.max_students = None
    w.db.commit()
    pv, _cm = both(w, book([["7-Б", 9, None, 25]], students_of(1, "Нов", "7-Б")))
    assert lines(pv, "GROUP_SEATS_DIFFER") == [(0, "7-Б: в группе мест без предела, в файле 25 — действует без предела")]


def test_g6_the_budget_of_the_preview_does_not_grow_with_the_rows_or_the_groups(w):
    names = ["Группа-1", "Группа-2", "Группа-3", "Группа-4", "Группа-5"]
    for i, name in enumerate(names):
        new_group(w.db, w.org, w.ids, f"bg{i}", name, w.A, [], max_students=100)
    w.db.commit()
    counted(w, "preview", book([], students_of(1, "Пре", names[0])))                                   # the first request warms the caches: not measured
    one, _ = counted(w, "preview", book([], students_of(10, "Пре", names[0])))
    many, _ = counted(w, "preview", book([], [row for i, name in enumerate(names) for row in students_of(10, f"Пре{i}", name)]))
    assert many == one, (one, many)                                      # 5 times the rows in 5 groups: the same queries (the warnings and the seats are read once for all the groups)


# ------------------------------------------------------------------------------------------------------------------ 9.5 / 12.7 the openings of a caller without the right to money
def opening_lines(answer):
    return [i for i in answer["issues"] if i["code"] == "OPENINGS_IGNORED"]


def test_o1_without_the_right_to_money_one_line_for_the_file_and_nothing_is_read_from_the_cells(w):
    rows = [["Новиков", "Ильдар", 7, None, "7-Б", None, "31.10.2026"], ["Петров", "Пётр", 7, None, "7-Б", None, None, 100_000],
            ["Сидоров", "Сидор", 7, None, "7-Б", None, "не дата", "вздор"]]                                  # the last row: a typo in a cell that is not read does not stop the file
    pv, cm = both(w, book([], rows), who="admin", rows=3)
    for answer in (pv, cm):
        (line,) = opening_lines(answer)
        assert line["level"] == "warning" and line["message"] == ("Оплата и долг из файла не будут записаны: у вас нет права на деньги. Их может внести владелец или администратор с доступом к деньгам — "
                                                                  "в карточках учеников или в таблице «Остатки на начало». Повторная загрузка файла их не запишет.")
        assert answer["counts"]["openings"] == 0 and answer["counts"]["students_enrolled"] == 3
        assert not [i for i in answer["issues"] if i["level"] == "error" or i["field"] in ("Остаток", "Долг, сум") and i["code"] != "OPENINGS_IGNORED"]


def test_o2_no_filled_cell_of_an_opening_no_line_and_the_owner_reads_the_cells_as_before(w):
    pv, _cm = both(w, book([], students_of(2, "Нов", "7-Б")), who="admin")
    assert opening_lines(pv) == []
    pv, cm = both(w, book([], [["Новиков", "Ильдар", 7, None, "7-Б", None, "31.10.2026"]]), who="owner")
    assert opening_lines(pv) == [] and pv["counts"]["openings"] == cm["counts"]["openings"] == 1
    bad = post(w, "preview", book([], [["Новиков2", "Ильдар", 7, None, "7-Б", None, "не дата"]]), "owner").json()
    assert bad["ok"] is False                                              # the owner's typo is still a blocking error


# ------------------------------------------------------------------------------------------------------------------ 9.6 the limit of a group
def test_l1_a_group_without_a_limit_takes_every_row(w):
    w.G2.max_students = None
    w.db.commit()
    pv, cm = both(w, book([], students_of(35, "Нов", "7-Б")), rows=35)
    assert cm["counts"]["students_enrolled"] == 35 and cm["skipped"] == []


def test_l2_a_group_with_a_limit_stops_at_it(w):
    g = new_group(w.db, w.org, w.ids, "g20", "Двадцать", w.A, [], max_students=20)
    for i in range(18):
        new_student(w.db, w.org, w.ids, f"occ{i}", f"Занят{i:02d}", "Ученик", g)
    w.db.commit()
    pv, cm = both(w, book([], students_of(5, "Нов", "Двадцать")), rows=5)
    assert cm["counts"]["students_enrolled"] == 2 and [c for _r, c in pairs(cm["skipped"])] == ["GROUP_FULL"] * 3
    assert cm["skipped"][0]["reason"] == "нет мест (лимит 20, занято 20)" and pv["skipped"][0]["reason"] == "нет мест (лимит 20, занято 20)"


def test_l3_an_individual_group_follows_the_rule_of_the_adding_by_hand(w):
    """Fixes the rule of today (it is not changed here): the type of lessons is no limit; the limit of the group is.  A group of one seat refuses the second student - by hand and by file; without a limit it takes him."""
    from src.auth import ops_rules
    from src.auth.service import AuthService

    ind = new_group(w.db, w.org, w.ids, "ind", "Индивидуальная", w.A, [], max_students=1)
    ind.lesson_type = "individual"
    new_student(w.db, w.org, w.ids, "indst", "Первый", "Ученик", ind)
    hand = new_student(w.db, w.org, w.ids, "hand", "Ручной", "Ученик", None)
    w.db.commit()
    with pytest.raises(ops_rules.GroupFull):
        AuthService(w.db).add_student_to_group(str(w.org.id), str(ind.id), str(hand.id), mode="add", money_right=True)
    w.db.rollback()
    pv, cm = both(w, book([], [["Второй", "Ученик", 9, None, "Индивидуальная"]]), rows=1)
    assert pairs(cm["skipped"]) == [(2, "GROUP_FULL")]
    ind = w.db.get(type(ind), ind.id)
    ind.max_students = None
    w.db.commit()
    both(w, book([], [["Второй", "Ученик", 9, None, "Индивидуальная"]]), rows=1)
    AuthService(w.db).add_student_to_group(str(w.org.id), str(ind.id), str(hand.id), mode="add", money_right=True)
    w.db.commit()
    assert in_group(w, "Второй", ind) == 1 and w.db.query(StudentGroup).filter_by(group_id=ind.id, is_active=True).count() == 3


# ------------------------------------------------------------------------------------------------------------------ 12.11 the answer for the screen
def test_s1_every_code_of_a_skipped_row_has_a_kind_and_a_reason_without_names():
    expected_kind = {"ALREADY_IN_GROUP": "info", "ROW_ERROR": "failed", "ROW_LOCKED": "failed"}
    for code in SKIP_CODES:
        s = import_ops.skipped_row(2, code, "m", "Новиков Ильдар", "7-Б", other="8-В", limit=20, taken=20, reason="отказ правила", what="его деньги уже переводили в группу «8-В»")
        assert s.kind == expected_kind.get(code, "refused") and s.reason, code
        assert "Новиков" not in s.reason and "7-Б" not in s.reason, code
    assert set(import_ops.REASON_TEXT) == set(SKIP_CODES)


def test_s2_a_failed_row_is_counted_as_failed_and_the_counters_add_up(w, monkeypatch):
    from src.auth.service import AuthService

    real = AuthService.add_student_to_group

    def boom_for_one(self, org_id, group_id, student_id, **k):
        if str(self.db.get(Student, student_id).last_name) == "Сбойный":
            raise KeyError("secret")
        return real(self, org_id, group_id, student_id, **k)

    monkeypatch.setattr(AuthService, "add_student_to_group", boom_for_one)
    rows = [["Хороший", "Ученик", 7, None, "7-Б"], ["Сбойный", "Ученик", 7, None, "7-Б"], ["Каримов", "Алишер", 9, None, "9-А"], ["Тот", "Же", 7, "+998 90 000 11 22", "7-Б"], ["Тот", "Же", 7, "+998 90 000 11 22", "7-Б"]]
    token = preview(w, book([], rows))["plan_token"]      # the token of the preview the screen showed (21.7)
    cm = send(w, "commit", book([], rows), {"plan_token": token, "answers": {}, "overrides": {}}).json()
    c = cm["counts"]
    assert (c["students_total"], c["students_enrolled"], c["students_unchanged"], c["students_skipped"], c["students_failed"]) == (5, 2, 1, 2, 1)
    kinds = {s["code"]: (s["kind"], s["reason"]) for s in cm["skipped"]}
    assert kinds["ROW_ERROR"] == ("failed", "сбой при обработке, загрузите файл ещё раз — уже добавленные ученики пропустятся")
    assert kinds["ALREADY_IN_GROUP"][0] == "info" and kinds["DUPLICATE_IN_FILE"][0] == "refused"


def test_s3_no_text_of_a_skipped_row_names_an_exception_a_busy_database_is_a_row_in_words(w, monkeypatch):
    """ALGO-72 А10 (п.30): the reason of a skipped row never carries the name of an exception (``OperationalError``, ``KeyError`` ...): a row that met a lock / a deadlock victim is ``ROW_LOCKED`` with its own
    words, the others are the words of their codes.  Every text of the table AND the answer of a file whose one row fell with ``OperationalError`` are walked."""
    from sqlalchemy.exc import OperationalError

    from src.auth.service import AuthService

    for code, text in {**import_ops.REASON_TEXT, **import_ops.SKIP_TEXT}.items():
        assert "Error" not in text and "Exception" not in text and "Traceback" not in text, (code, text)
    real = AuthService.add_student_to_group

    def busy_for_one(self, org_id, group_id, student_id, **k):
        if str(self.db.get(Student, student_id).last_name) == "Занятый":
            raise OperationalError("INSERT INTO student_groups", {}, Exception("deadlock detected"))
        return real(self, org_id, group_id, student_id, **k)

    monkeypatch.setattr(AuthService, "add_student_to_group", busy_for_one)
    cm = post(w, "commit", book([], [["Хороший", "Ученик", 7, None, "7-Б"], ["Занятый", "Ученик", 7, None, "7-Б"]])).json()
    locked = [s for s in cm["skipped"] if s["code"] == "ROW_LOCKED"]
    assert len(locked) == 1 and locked[0]["kind"] == "failed" and locked[0]["reason"]
    assert "OperationalError" not in repr(cm) and "deadlock" not in repr(cm) and "INSERT" not in repr(cm)       # nowhere in the answer, not only in the reason

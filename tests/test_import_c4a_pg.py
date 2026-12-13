"""ALGO-80 step 4, C-A, point 15: what the CHECK of the file says before the write (spec 15.1-15.6).

* 15.1 a value that does not fit its column stops the file at the preview (a name over 100, a group over 200, a phone over 30); a cell with several numbers takes the first and says so;
* 15.2 a rule's refusal of a row is ``ROW_REFUSED`` in the rule's words (kind ``refused``); only an unknown exception is ``ROW_ERROR`` (kind ``failed``);
* 15.3 the key of a phone: a national form with the trunk 0; an old city number is not a +998 one;
* 15.5 ONE rule «a group has no price» (``pricing``) and ONE condition of a taken seat (``AuthService._seat_criteria``)."""
from datetime import date

import pytest

from src.auth import import_ops
from src.models.auth import Student, StudentGroup

from tests.import_q_helpers import by_kind
from tests.ops_helpers import new_group, new_student  # noqa: F401
from tests.test_import_existing_group_pg import (  # noqa: F401  (fixtures and helpers of the matrix)
    active_memberships, book, build_d0, clock, client, needs_pg, pairs, pg_session, post, w,
)
from tests.test_import_step2_pg import both

pytestmark = needs_pg


def errors(answer):
    return [(i["sheet"], i["row"], i["field"], i["message"]) for i in answer["issues"] if i["level"] == "error"]


def stored_phone(w, last):
    w.db.expire_all()
    return w.db.query(Student).filter_by(org_id=w.org.id, last_name=last).one().student_phone


# ------------------------------------------------------------------------------------------------------------------ 15.1 length and format at the check
@pytest.mark.parametrize("last,first", [("Я" * 101, "Али"), ("Каримов", "А" * 101)])
def test_c15_1_a_name_over_100_stops_the_file_at_the_preview_and_the_write_says_the_same(w, last, first):
    data = book([], [[last, first, 7, None, "7-Б"], ["Хороший", "Ученик", 7, None, "7-Б"]])
    before = active_memberships(w)
    pv, cm = post(w, "preview", data).json(), post(w, "commit", data).json()
    assert pv["ok"] is False and cm["ok"] is False
    assert errors(pv) == errors(cm) == [("Ученики", 2, "Фамилия/Имя", "Фамилия и имя — не длиннее 100 знаков каждое.")]
    assert active_memberships(w) == before      # the good row is not written either: all or nothing


def test_c15_1_a_name_of_exactly_100_is_fine(w):
    pv, cm = both(w, book([], [["Я" * 100, "А" * 100, 7, None, "7-Б"]]), rows=1)
    assert pv["counts"]["students_enrolled"] == 1


def test_c15_1_a_group_name_over_200_on_the_sheet_stops_the_file(w):
    long_name = "Г" * 201
    data = book([[long_name, 7, None, 10]], [["Новиков", "Ильдар", 7, None, long_name]])
    pv, cm = post(w, "preview", data).json(), post(w, "commit", data).json()
    assert pv["ok"] is False and cm["ok"] is False
    assert errors(pv)[0][:3] == ("Группы", 2, "Название") and "200" in errors(pv)[0][3] and errors(pv) == errors(cm)
    pv2, _ = both(w, book([["Г" * 200, 7, None, 10]], [["Новиков", "Ильдар", 7, None, "Г" * 200]]), rows=1)      # 200 is fine
    assert pv2["counts"]["groups_new"] == 1


@pytest.mark.parametrize("cell", ["+998 90 123 45 67, +998 93 111 22 33", "+998 90 123 45 67; 93 111 22 33", "+998 90 123 45 67 / 93 111 22 33", "+998 90 123 45 67\n93 111 22 33"])
def test_c15_1_several_numbers_in_a_cell_take_the_first_and_say_so(w, cell):
    pv, cm = both(w, book([], [["Новиков", "Ильдар", 7, cell, "7-Б"]]), rows=1)
    for answer in (pv, cm):
        (line,) = [i for i in answer["issues"] if i["code"] == "PHONE_SEVERAL"]
        assert (line["level"], line["row"], line["field"], line["message"]) == ("warning", 2, "Телефон", "В ячейке несколько номеров — взят первый: +998 90 123 45 67")
    assert stored_phone(w, "Новиков") == "+998 90 123 45 67"      # the write keeps what the preview said


@pytest.mark.parametrize("cell", ["90 123 45 67/68", "+998 90 123-45-67", "9,98901E+11", "-"])
def test_c15_1_one_number_with_a_slash_a_dash_or_a_dead_cell_is_not_a_list(w, cell):
    pv, _ = both(w, book([], [["Новиков", "Ильдар", 7, cell, "7-Б"]]), rows=1)
    assert not [i for i in pv["issues"] if i["code"] == "PHONE_SEVERAL"]


def test_c15_1_a_phone_over_30_stops_the_file(w):
    cell = "+998 90 123 45 67 доб. 12345678901234"
    data = book([], [["Новиков", "Ильдар", 7, cell, "7-Б"]])
    pv, cm = post(w, "preview", data).json(), post(w, "commit", data).json()
    assert pv["ok"] is False and cm["ok"] is False and errors(pv) == errors(cm) == [("Ученики", 2, "Телефон", "Телефон длиннее 30 знаков")]
    assert len(cell) > 30


# ------------------------------------------------------------------------------------------------------------------ 15.2 a refusal of a rule is not a fault
def test_c15_2_a_refusal_of_the_enrolment_is_a_refusal_with_its_words_and_a_fault_is_a_fault(w, monkeypatch):
    from src.auth.payments_service import PaymentInvalid
    from src.auth.service import AuthService

    real = AuthService.add_student_to_group

    def pick(self, org_id, group_id, student_id, **k):
        last = self.db.get(Student, student_id).last_name
        if last == "Отказной":
            raise ValueError("Это правило говорит нет")
        if last == "Платёжный":
            raise PaymentInvalid("Сумма вне пределов")
        if last == "Сбойный":
            raise KeyError("secret")
        return real(self, org_id, group_id, student_id, **k)

    monkeypatch.setattr(AuthService, "add_student_to_group", pick)
    rows = [["Хороший", "Ученик", 7, None, "7-Б"], ["Отказной", "Ученик", 7, None, "7-Б"], ["Платёжный", "Ученик", 7, None, "7-Б"], ["Сбойный", "Ученик", 7, None, "7-Б"]]
    cm = post(w, "commit", book([], rows)).json()
    by_row = {s["row"]: s for s in cm["skipped"]}
    assert (by_row[3]["code"], by_row[3]["kind"], by_row[3]["reason"], by_row[3]["message"]) == ("ROW_REFUSED", "refused", "Это правило говорит нет", "Это правило говорит нет")
    assert (by_row[4]["code"], by_row[4]["kind"], by_row[4]["reason"]) == ("ROW_REFUSED", "refused", "Сумма вне пределов")
    assert (by_row[5]["code"], by_row[5]["kind"]) == ("ROW_ERROR", "failed") and "KeyError" not in by_row[5]["message"]
    c = cm["counts"]
    assert (c["students_total"], c["students_enrolled"], c["students_skipped"], c["students_failed"]) == (4, 1, 3, 1)      # only the fault counts as «из-за сбоя»


def test_c15_2_the_screen_words_of_the_new_codes_have_a_kind_and_a_reason_without_names():
    refused = import_ops.skipped_row(4, "ROW_REFUSED", "Это правило говорит нет", "Новиков Ильдар", "7-Б", reason="Это правило говорит нет")
    assert (refused.kind, refused.reason) == ("refused", "Это правило говорит нет")
    declined = import_ops.skipped_row(4, "SECOND_GROUP_DECLINED", "m", "Новиков Ильдар", "7-Б", other="8-В")
    assert (declined.kind, declined.reason) == ("refused", "вы решили не добавлять: уже ходит в «8-В»")


# ------------------------------------------------------------------------------------------------------------------ 15.3 the key of a phone
@pytest.mark.parametrize("a,b", [("0 90 123 45 67", "+998901234567"), ("090 123 45 67", "90 123 45 67"), ("8 90 123 45 67", "0 90 123 45 67")])
def test_c15_3_a_national_form_with_the_trunk_zero_is_the_same_number(a, b):
    assert import_ops.phone_key(a) == import_ops.phone_key(b) == "901234567"


def test_c15_3_an_old_city_number_with_an_eight_is_not_a_998_number():
    """«8 371 234 56 78» (11 digits, the Russian trunk 8 + a city code) is NOT «+998 71 234 56 78»: pinned, not a wish."""
    assert import_ops.phone_key("8 371 234 56 78") != import_ops.phone_key("+998 71 234 56 78")
    assert import_ops.phone_key("+998 71 234 56 78") == "712345678"


# ------------------------------------------------------------------------------------------------------------------ 15.5 one rule in one place
def test_c15_5_the_rule_no_price_is_one_function_and_both_readers_agree(w):
    from src.auth import money_effects
    from src.auth.pricing import group_has_no_price, load_books
    from src.models.auth import GroupPrice

    free = new_group(w.db, w.org, w.ids, "free0", "Бесплатная", w.A, [], max_students=10)
    future = new_group(w.db, w.org, w.ids, "fut", "Будущая", w.A, [], max_students=10)
    bare = new_group(w.db, w.org, w.ids, "bare", "Без цены", w.A, [], max_students=10)
    w.db.add(GroupPrice(group_id=free.id, amount=0, valid_from=date(2020, 1, 1)))
    w.db.add(GroupPrice(group_id=future.id, amount=500_000, valid_from=date(2099, 1, 1)))
    w.db.commit()
    books = load_books(w.db, [free.id, future.id, bare.id], [])
    assert (group_has_no_price(books, free.id), group_has_no_price(books, future.id), group_has_no_price(books, bare.id)) == (False, False, True)
    with_price = money_effects.teacher_share_text(w.db, w.org.id, None)      # no group asked = «has a price»
    assert money_effects.teacher_share_text(w.db, w.org.id, free.id) == money_effects.teacher_share_text(w.db, w.org.id, future.id) == with_price      # the window of an individual price reads the same rule
    if "от цены группы" in with_price:      # the rule of the centre is «from the price of the group»: a group without a price falls back to the price of the student
        assert money_effects.teacher_share_text(w.db, w.org.id, bare.id) != with_price


def test_c15_5_the_seat_condition_is_shared_by_the_enrolment_and_the_plan(w):
    """A student of the archive does not take a seat, for the manual enrolment (the limit) and for the plan of the import alike."""
    from src.auth.service import AuthService

    group = new_group(w.db, w.org, w.ids, "tiny", "Малютка", w.A, [], max_students=1)
    gone = new_student(w.db, w.org, w.ids, "gone", "Ушедший", "Тимур", group, status="archived")
    w.db.commit()
    assert import_ops._occupancy(w.db, [group.id]).get(group.id, 0) == 0
    w.db.query(StudentGroup).filter_by(group_id=group.id).update({"is_active": True})
    w.db.commit()
    assert import_ops._occupancy(w.db, [group.id]).get(group.id, 0) == 0      # an archived student: no seat
    assert str(AuthService._seat_criteria([group.id])[0]).startswith("student_groups.group_id IN")
    pv, cm = both(w, book([], [["Новиков", "Ильдар", 7, None, "Малютка"]]), rows=1)
    assert pv["counts"]["students_enrolled"] == 1 == cm["counts"]["students_enrolled"]


# ------------------------------------------------------------------------------------------------------------------ 16.1 the key of a name replaces the old key of the plan
@pytest.mark.parametrize("last,first", [("Karimov", "Aziz"), ("Азиз", "Каримов"), ("КАРИМОВ", "азиз")])
def test_c16_1_the_student_of_the_centre_is_found_by_the_key_of_the_name_in_another_script_or_order(w, last, first):
    """«Каримов Азиз» (8-В, +998901112200) is in the centre; the file names him in Latin / with the columns swapped, with the same phone, for 7-Б: he is FOUND (another group: the common question, the answer «no»), nobody is created."""
    before = w.db.query(Student).filter_by(org_id=w.org.id).count()
    pv, cm = both(w, book([], [[last, first, 8, "+998901112200", "7-Б"]]), rows=1, rule=by_kind(second_group_bulk={"choice": "none"}))
    assert pairs(pv["skipped"]) == [(2, "SECOND_GROUP_DECLINED")] and pv["counts"]["students_new"] == 0 and pv["counts"]["students_existing"] == 1
    assert w.db.query(Student).filter_by(org_id=w.org.id).count() == before


def test_c16_1_a_row_twice_in_one_file_in_two_scripts_is_one_row(w):
    pv, cm = both(w, book([], [["Novikov", "Ildar", 7, None, "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]]), rows=2, rule=by_kind(file_pair={"choice": "same"}))      # no phone: asked as a pair
    assert pairs(pv["skipped"]) == [(3, "DUPLICATE_IN_FILE")] == pairs(cm["skipped"])

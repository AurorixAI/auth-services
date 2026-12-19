"""REL-7 п.1 (SPEC 87, M41 В13): the words «оплата или долг не записываются» are told only when they are true.

A file was written (200 students with a payment and a debt), the link broke, the same file is checked again: the students are «already in the group», their payment and debt are ALREADY
the standing opening of the participation - the old words made the person enter the money a second time.  The rule: a row «already in the group» counts in the line only when the money of
the FILE differs from the standing opening of the participation of THIS group (``paid_until``, ``debt_amount``, ``debt_on``; the date of a debt that the file left blank is the server's - equal).

World D0 of the matches (today Wed 21.10.2026): 7-Б holds Ахмедов Тимур and Рашидова Малика.  The standing opening is made the way a person makes it: by the import of the file itself or by
the opening-balance ``PUT`` of the card."""
from datetime import date

import pytest
from sqlalchemy import event

from src.models.auth import Student, StudentGroup

from tests.import_q_helpers import both_q, preview, send
from tests.ops_helpers import client
from tests.test_import_existing_group_pg import book, clock, needs_pg, pg_session, w  # noqa: F401  (fixtures and helpers of the matrix)
from tests.test_import_matches_pg import stranger

pytestmark = [needs_pg, pytest.mark.time_limit(240)]
CODE = "OPENING_NOT_WRITTEN"
D = date


def words(body):
    return [i["message"] for i in body["issues"] if i["code"] == CODE]


def put_opening(w, last, group, **body):
    """The card's own way: ``PUT /org/memberships/{id}/opening-balance`` (the owner)."""
    w.db.expire_all()
    s = w.db.query(Student).filter_by(org_id=w.org.id, last_name=last).one()
    m = w.db.query(StudentGroup).filter_by(student_id=s.id, group_id=group.id, is_active=True).one()
    r = client(w, "owner").put(f"/api/v1/auth/org/memberships/{m.id}/opening-balance", json={"reason": "Перенос из тетради", **body})
    assert r.status_code == 200, r.text


def both_checks(w, rows, who="owner"):
    """The preview and the write of one file: the line is the same in both (the rule is one)."""
    pv, cm, _ = both_q(w, book([], rows), who=who)
    assert words(pv) == words(cm), (words(pv), words(cm))
    return words(pv)


SURNAMES = ["Тошматов", "Белова", "Кадыров", "Соколова", "Мирзаев", "Орлова", "Хасанов", "Лебедева", "Нурматов", "Громова", "Эргашев", "Зайцева"]
FIRST = ["Бахтиёр", "Анна", "Ислом", "Мария", "Шерзод", "Ольга", "Дилшод", "Ирина", "Фаррух", "Елена", "Отабек", "Наталья"]
ONE = "У 1 строки, где ученик уже в группе, указаны оплата или долг — они не записываются"
EQUAL_PAID = [["Ахмедов", "Тимур", 7, None, "7-Б", None, D(2026, 10, 31)]]


def test_a_equal_payment_says_nothing_and_a_different_date_says_the_line(w):
    put_opening(w, "Ахмедов", w.G2, paid_until="2026-10-31")
    assert both_checks(w, EQUAL_PAID) == []
    assert both_checks(w, [["Ахмедов", "Тимур", 7, None, "7-Б", None, D(2026, 11, 15)]]) == [ONE]


def test_b_a_different_debt_or_a_debt_where_the_opening_has_none_says_the_line(w):
    put_opening(w, "Ахмедов", w.G2, debt_amount=500_000, debt_on="2026-10-20")
    same = ["Ахмедов", "Тимур", 7, None, "7-Б", None, None, 500_000, D(2026, 10, 20)]
    assert both_checks(w, [same]) == []
    assert both_checks(w, [[*same[:7], 400_000, D(2026, 10, 20)]]) == [ONE]
    assert both_checks(w, [[*same[:7], 500_000, D(2026, 10, 19)]]) == [ONE]
    assert both_checks(w, [[*same[:6], D(2026, 10, 31), 500_000, D(2026, 10, 20)]]) == [ONE]      # the file adds a payment the opening does not have


def test_c_no_opening_at_all_and_money_in_the_file_says_the_line(w):
    assert both_checks(w, [["Рашидова", "Малика", 7, None, "7-Б", None, D(2026, 10, 31)]]) == [ONE]


def test_d_the_same_file_written_and_checked_again_says_nothing_even_with_a_blank_debt_date(w):
    rows = [["Новиков", "Ильдар", 7, None, "7-Б", None, D(2026, 10, 31), 300_000], ["Алиев", "Санжар", 7, None, "7-Б", None, None, 150_000], ["Юнусов", "Рустам", 7, None, "7-Б", None, D(2026, 11, 5)]]
    assert both_checks(w, rows) == []      # the first write: three NEW students, nothing «already in the group»
    for _ in range(2):      # the link broke, the person checks (and writes) the same file again
        assert both_checks(w, rows) == []


def test_e_the_opening_changed_by_hand_after_the_write_and_the_old_file_says_the_line_for_that_row_only(w):
    rows = [["Новиков", "Ильдар", 7, None, "7-Б", None, None, 150_000], ["Алиев", "Санжар", 7, None, "7-Б", None, None, 150_000]]
    assert both_checks(w, rows) == []
    put_opening(w, "Новиков", w.G2, debt_amount=100_000, debt_on="2026-10-20", reason="Исправили")
    assert both_checks(w, rows) == [ONE]


def test_f_a_student_of_two_groups_is_compared_with_the_participation_of_THIS_group(w):
    stranger(w, "x", "Двугруппов", "Фарид", w.G3, None)
    assert client(w, "admin").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.db.query(Student).filter_by(org_id=w.org.id, last_name='Двугруппов').one().id}", params={"mode": "add"}, json={}).status_code == 200
    put_opening(w, "Двугруппов", w.G2, paid_until="2026-10-31")
    put_opening(w, "Двугруппов", w.G3, paid_until="2026-11-15")
    assert both_checks(w, [["Двугруппов", "Фарид", 7, None, "7-Б", None, D(2026, 10, 31)]]) == []      # equal to the opening of 7-Б (8-В has another one)
    assert both_checks(w, [["Двугруппов", "Фарид", 7, None, "7-Б", None, D(2026, 11, 15)]]) == [ONE]      # equal to the opening of 8-В, not of 7-Б
    assert both_checks(w, [["Двугруппов", "Фарид", 7, None, "8-В", None, D(2026, 11, 15)]]) == []


def test_g_a_role_without_the_right_on_money_has_no_such_words(w):
    put_opening(w, "Ахмедов", w.G2, paid_until="2026-10-31")
    pv = preview(w, book([], [["Ахмедов", "Тимур", 7, None, "7-Б", None, D(2026, 11, 15)]]), who="admin")
    assert words(pv) == [] and [i["code"] for i in pv["issues"] if i["field"] == "Остаток"] in ([], ["OPENINGS_IGNORED"])


def test_h_the_queries_of_the_check_do_not_grow_with_the_rows_already_in_the_group(w):
    def queries(n):
        rows = [[SURNAMES[i], FIRST[i], 7, None, "7-Б", None, D(2026, 10, 31), 100_000] for i in range(n)]      # names far from each other: no row is a question
        both_q(w, book([], rows), who="owner")      # written once; below the file is checked again
        counter, engine = [], w.db.get_bind()

        def spy(*_a):
            counter.append(1)

        event.listen(engine, "before_cursor_execute", spy)
        try:
            body = preview(w, book([], rows), who="owner")
        finally:
            event.remove(engine, "before_cursor_execute", spy)
        assert words(body) == [] and body["counts"]["students_unchanged"] == n, (n, body["counts"], [(x["row"], x["code"]) for x in body["skipped"]])
        return len(counter)

    few, many = queries(3), queries(12)
    assert many - few <= 3, (few, many)      # the openings are read by ONE query for the file; the rest of the preview does not depend on them

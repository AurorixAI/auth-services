"""ALGO-78 / ALGO-80 step 5, pack S-V (SPEC 61, 62): an answer of the person is bound to the version of the row it was given on, and the SERVER decides.

The rule 62.1 (one function of the Resolver, the same for the preview and the write): (1) a row that is not a student row of the file is ``QUESTIONS_INVALID`` and an answer without ``key`` is 422; (2) a ``key`` that is not the present
``row_key`` of the row (ANY row of the file, a question or not) makes the answer stale: the preview does not count it and names the row in ``dropped_rows``, the write refuses with ``QUESTIONS_CHANGED`` + ``changed_rows`` and writes NOTHING;
(3) a ``key`` that is right but the row is not a question in the plan counted WITH the answers of the same request (the question went away by the person's own answer) is not counted and is no refusal; (4) a right ``key`` and an
answer that is not an option of the row is ``QUESTIONS_INVALID``.  The order of the codes: CHANGED (a stale key or another token) -> INVALID -> PENDING.  The rule 62.2: the key of a row also carries the compatibility inputs of every
student of its link (the key of the name, the strict key, the phone) and the cells of the row itself.  The rule 62.3: a write with no token while the list of questions is not empty is refused.

Everything goes through the preview and the write of the product (the keys are those of the answers of the server); the database is only read.  The world is D0 (today Wed 21.10.2026 14:00)."""
import json
from datetime import date

import pytest
from sqlalchemy import text

from tests.import_q_helpers import IMP, MIME, empty, keyed, preview, put_answer, row_keys, send
from tests.ops_helpers import client
from tests.test_import_existing_group_pg import book, clock, needs_pg, pg_session, w  # noqa: F401  (fixtures)
from tests.test_import_matches_pg import P1, P2, stranger

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
TABLES = ("students", "student_groups", "student_group_periods", "student_audit", "group_audit", "student_payments", "student_writeoffs", "membership_opening_balances", "org_money_audit", "groups")
BAD = "0" * 20      # a key that is never a ``row_key``


def tables(w):
    """The number of rows of every table the import may write: students, memberships, the periods (the charges), the payments, the openings, the journal."""
    w.db.expire_all()
    return {t: w.db.execute(text(f"SELECT count(*) FROM {t}")).scalar() for t in TABLES}


def raw(w, kind, data, decisions, who="admin"):
    """The request EXACTLY as the test writes it (no key is put in) - for the tests of the keys themselves."""
    payload = {"files": {"file": ("import.xlsx", data, MIME)}}
    if decisions is not None:
        payload["data"] = {"decisions": json.dumps(decisions)}
    return client(w, who).post(f"{IMP}/{kind}", **payload)


def answer(key, **kw):
    return {**kw, "key": key}


def two_same(w, last="Рахимов", first="Жасур", phone=P1, group=None):
    return stranger(w, "x1", last, first, group, phone), stranger(w, "x2", last, first, group, phone)


# ------------------------------------------------------------------------------------------------------------------ 62.1 (1): no key is 422; a row that is not a row of the file is invalid
@pytest.mark.parametrize("kind", ["preview", "commit"])
def test_v1_an_answer_without_a_key_is_422(w, kind):
    x1, _x2 = two_same(w)
    data = book([], [["Рахимов", "Жасур", 9, P1, "7-Б"]])
    pv = preview(w, data)
    before = tables(w)
    r = raw(w, kind, data, {"plan_token": pv["plan_token"], "answers": {"2": {"who": f"student:{x1.id}"}}})
    assert r.status_code == 422, r.text
    assert tables(w) == before


def test_v2_an_answer_of_a_row_that_is_not_a_row_of_the_file_is_invalid_on_the_write_and_not_counted_in_the_preview(w):
    x1, _x2 = two_same(w)
    data = book([], [["Рахимов", "Жасур", 9, P1, "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]])
    pv = preview(w, data)
    key = row_keys(pv)["2"]
    good = {"2": answer(key, who=f"student:{x1.id}")}
    before = tables(w)
    for ghost in ("99", "1", "0", "abc"):      # the file has the rows 2 and 3 of the sheet «Ученики»; row 1 is the heading
        d = {"plan_token": pv["plan_token"], "answers": {**good, ghost: answer("-", who="new")}}
        body = preview(w, data, d)
        assert body["dropped_rows"] == [] and body["counts"]["students_pending"] == 0, (ghost, body["dropped_rows"], body["counts"])      # the ghost answer is not counted; the real one is
        cm = send(w, "commit", data, d).json()
        assert cm["ok"] is False and [i["code"] for i in cm["issues"]] == ["QUESTIONS_INVALID"] and cm["changed_rows"] == [], (ghost, cm["issues"])
        assert tables(w) == before, ghost
    d = {"plan_token": pv["plan_token"], "answers": good}
    assert send(w, "commit", data, d).json()["ok"] is True      # the same answers without the ghost are written


# ------------------------------------------------------------------------------------------------------------------ 62.1 (2): a stale key
def test_v3_the_preview_does_not_count_an_answer_with_a_stale_key_and_names_its_row(w):
    x1, _x2 = two_same(w)
    data = book([], [["Рахимов", "Жасур", 9, P1, "7-Б"]])
    key = row_keys(preview(w, data))["2"]
    fresh = preview(w, data, {"plan_token": "", "answers": {"2": answer(key, who=f"student:{x1.id}")}})
    assert fresh["dropped_rows"] == [] and fresh["counts"]["students_pending"] == 0 and fresh["review"][0]["chosen_by"] == "answer"
    stale = preview(w, data, {"plan_token": "", "answers": {"2": answer(BAD, who=f"student:{x1.id}")}})
    assert stale["dropped_rows"] == [2] and stale["counts"]["students_pending"] == 1 and stale["review"][0]["chosen"] is None and stale["review"][0]["required"] is True
    assert {k: stale["counts"][k] for k in ("students_enrolled", "students_new")} == {"students_enrolled": 0, "students_new": 0}      # the count is the one WITHOUT this answer


def test_v4_a_row_that_is_not_a_question_now_is_named_too_when_its_key_is_stale(w):
    """62.1 (2): ``dropped_rows`` does not depend on whether the row is a question: the keys are those of EVERY row of the file."""
    two_same(w)
    data = book([], [["Рахимов", "Жасур", 9, P1, "7-Б"], ["Каримов", "Азиз", 8, "+998901112200", "8-В"], ["Новиков", "Ильдар", 7, None, "7-Б"]])      # row 3: a student already in 8-В (rule 1); row 4: a new one
    pv = preview(w, data)
    assert [e["row"] for e in pv["review"]] == [2]
    body = preview(w, data, {"plan_token": pv["plan_token"], "answers": {"3": answer(BAD, who="new"), "4": answer(BAD, who="new")}})
    assert body["dropped_rows"] == [3, 4] and body["counts"]["students_pending"] == 1


def test_v5_a_write_with_a_stale_key_writes_nothing_names_the_rows_and_the_same_answers_with_the_right_key_are_written(w):
    x1, _x2 = two_same(w)
    data = book([], [["Рахимов", "Жасур", 9, P1, "7-Б"], ["Новиков", "Олим", 7, None, "7-Б", None, date(2026, 11, 5)]])      # row 3: a new student with a payment (rule 3, never asked)
    pv = preview(w, data, None, "owner")      # the money right is in the token: the same person previews and writes
    key = row_keys(pv)["2"]
    before = tables(w)
    cm = send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {"2": answer(BAD, who=f"student:{x1.id}")}}, "owner").json()
    assert cm["ok"] is False and [i["code"] for i in cm["issues"]] == ["QUESTIONS_CHANGED"] and cm["changed_rows"] == [2], cm["issues"]
    assert tables(w) == before      # no student, no membership, no period, no payment, no opening, no journal line
    ok = send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {"2": answer(key, who=f"student:{x1.id}")}}, "owner").json()
    assert ok["ok"] is True, [i["message"] for i in ok["issues"]]
    assert ok["changed_rows"] == [] and ok["counts"]["students_enrolled"] == 2 and ok["counts"]["students_new"] == 1
    after = tables(w)
    assert after["students"] == before["students"] + 1 and after["student_groups"] == before["student_groups"] + 2 and after["membership_opening_balances"] == before["membership_opening_balances"] + 1      # the file DID have something to write: the control of the nothing above


def test_v6_the_order_of_the_codes_is_changed_then_invalid_then_pending(w):
    x1, _x2 = two_same(w)
    y1, _y2 = stranger(w, "y1", "Каримов", "Бахтиёр", None, P2), stranger(w, "y2", "Каримов", "Бахтиёр", None, P2)
    data = book([], [["Рахимов", "Жасур", 9, P1, "7-Б"], ["Каримов", "Бахтиёр", 9, P2, "7-Б"], ["Новиков", "Олим", 7, None, "7-Б"]])
    pv = preview(w, data)
    keys, token = row_keys(pv), pv["plan_token"]
    assert sorted(keys) == ["2", "3"]
    before = tables(w)

    def write(answers, tok=token):
        cm = send(w, "commit", data, {"plan_token": tok, "answers": answers}).json()
        assert tables(w) == before
        return [i["code"] for i in cm["issues"]], cm["changed_rows"]

    stale_and_invalid = {"2": answer(BAD, who=f"student:{x1.id}"), "3": answer(keys["3"], who="student:00000000-0000-0000-0000-000000000000")}
    assert write(stale_and_invalid) == (["QUESTIONS_CHANGED"], [2])      # a stale key and an invalid answer: CHANGED comes first, the list is the stale rows only
    assert write({**stale_and_invalid, "2": answer(keys["2"], who=f"student:{x1.id}")}) == (["QUESTIONS_INVALID"], [])      # the key is fixed: now the invalid one
    assert write({"2": answer(keys["2"], who=f"student:{x1.id}")}) == (["QUESTIONS_PENDING"], [])      # and without it row 3 still waits
    assert write({"3": answer(keys["3"], who="student:00000000-0000-0000-0000-000000000000")}, "another-token") == (["QUESTIONS_CHANGED"], [])      # another token: CHANGED before INVALID, the list may be empty
    assert write({"2": answer(BAD, who="new"), "3": answer(keys["3"], who=f"student:{y1.id}")}, "another-token") == (["QUESTIONS_CHANGED"], [2])      # another token and a stale key: the list names the stale row


# ------------------------------------------------------------------------------------------------------------------ 62.1 (3): the question went away by the person's own answer
def test_v7_a_question_that_went_away_by_the_own_answer_of_the_person_is_no_refusal_and_no_list(w):
    x1, _x2 = two_same(w, group=w.G1)      # both students of the centre are in 9-А: «Это он» for a row of another group asks the consent of the second group
    data = book([], [["Рахимов", "Жасур", 9, P1, "7-Б"], ["Рахимов", "Жасур", 9, P1, "8-В"]])      # row 3 = the same child in another group: it follows row 2
    keys: dict = {}
    first = preview(w, data, {"plan_token": "", "answers": {"2": answer(row_keys(preview(w, data))["2"], who=f"student:{x1.id}")}})
    keys = row_keys(first)
    assert sorted(keys) == ["2", "3"] and first["review"][1]["view"] == "short", [e["row"] for e in first["review"]]      # the answer «it is x1» (he has other groups) makes row 3 ask the consent
    answers = {"2": answer(keys["2"], who="new"), "3": answer(keys["3"], second_group="skip")}      # the person changes row 2 to «Новый»: the consent of row 3 is no question any more
    body = preview(w, data, {"plan_token": first["plan_token"], "answers": answers})
    assert body["dropped_rows"] == [] and body["counts"]["students_pending"] == 0 and body["counts"]["students_new"] == 1 and body["counts"]["students_enrolled"] == 2, (body["dropped_rows"], body["counts"])
    cm = send(w, "commit", data, {"plan_token": first["plan_token"], "answers": answers}).json()
    assert cm["ok"] is True and cm["changed_rows"] == [] and [i["code"] for i in cm["issues"] if i["level"] == "error"] == [], cm["issues"]
    assert cm["counts"]["students_new"] == 1 and cm["counts"]["students_enrolled"] == 2


# ------------------------------------------------------------------------------------------------------------------ 62.3: no token while the list is not empty
def test_v8_a_write_without_a_token_is_refused_when_the_list_is_not_empty_even_if_every_card_is_a_default(w):
    stranger(w, "x", "Новиков", "Ильдар", w.G2, None)      # in 7-Б already; the file puts the same name in 7-Б: the card is the default «Это он (уже в группе)»
    data = book([], [["Новиков", "Ильдар", 7, None, "7-Б"]])
    pv = preview(w, data)
    assert [(e["chosen_by"], e["required"]) for e in pv["review"]] == [("default", False)], pv["review"]
    before = tables(w)
    cm = send(w, "commit", data, None).json()
    assert cm["ok"] is False and [i["code"] for i in cm["issues"]] == ["QUESTIONS_CHANGED"] and cm["issues"][0]["message"] == "Сначала проверьте файл ещё раз: ответы на вопросы не получены", cm["issues"]
    assert tables(w) == before
    assert send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {}}).json()["ok"] is True      # with the token of the preview the same file goes


def test_v9_a_write_without_a_token_goes_when_the_list_is_empty(w):
    data = book([], [["Новиков", "Ильдар", 7, None, "7-Б"]])
    assert preview(w, data)["review"] == []
    cm = send(w, "commit", data, None).json()
    assert cm["ok"] is True and cm["counts"]["students_enrolled"] == 1


# ------------------------------------------------------------------------------------------------------------------ 62.2: the key carries the inputs of the compatibility and the cells of the row
def link_file():
    return book([], [["Рахимов", "Жасур", 9, P1, "7-Б"], ["Рахимов", "Жасур", 9, P2, "8-В"]])      # x1 has no phone: he is compatible with both rows; the two rows are one link


def test_v10_a_phone_set_at_a_student_of_the_link_changes_the_keys_of_EVERY_row_of_the_link_and_the_answers_are_refused(w):
    x1 = stranger(w, "x1", "Рахимов", "Жасур", None, None)
    data = link_file()
    pv = preview(w, data)
    keys = row_keys(pv)
    assert sorted(keys) == ["2", "3"]
    x1.student_phone = "+998 90 000 00 01"      # a colleague adds the phone to the card: the default of a row may be another student now
    w.db.commit()
    after = row_keys(preview(w, data))
    assert sorted(after) == ["2", "3"] and after["2"] != keys["2"] and after["3"] != keys["3"], (keys, after)
    before = tables(w)
    answers = {"2": answer(keys["2"], who="new"), "3": answer(keys["3"], who="row:2")}      # a chain «строка N»: row 3 is the same as row 2
    cm = send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": answers}).json()
    assert cm["ok"] is False and [i["code"] for i in cm["issues"]] == ["QUESTIONS_CHANGED"] and cm["changed_rows"] == [2, 3], (cm["issues"], cm["changed_rows"])
    assert tables(w) == before
    body = preview(w, data, {"plan_token": pv["plan_token"], "answers": answers})
    assert body["dropped_rows"] == [2, 3] and body["counts"]["students_pending"] == 2      # the preview says the same rows and counts without the answers


def test_v11_the_name_of_a_student_of_the_link_changes_the_keys_of_the_rows_of_the_link(w):
    x1 = stranger(w, "x1", "Орлов", "Федор", None, None)
    data = book([], [["Орлов", "Федор", 9, P1, "7-Б"], ["Орлов", "Федор", 9, P2, "8-В"]])
    keys = row_keys(preview(w, data))
    x1.first_name = "Фёдор"      # the strict key of the student changes («ё»); the rows stay in his link
    w.db.commit()
    after = row_keys(preview(w, data))
    assert sorted(after) == ["2", "3"] and after["2"] != keys["2"] and after["3"] != keys["3"], (keys, after)


def test_v12_the_same_number_of_the_row_with_another_person_is_another_key(w):
    """62.2 (б): the answer is not carried to another file with the same classification of the row (two students of the centre, one card, the same options)."""
    two_same(w, "Саидов", "Азиз", P1)
    keys = {}
    for label, last, first in (("plain", "Саидов", "Азиз"), ("patronymic", "Саидов", "Азиз Рустамович"), ("latin", "Saidov", "Aziz")):
        body = preview(w, book([], [[last, first, 9, P1, "7-Б"]]))
        assert [(e["row"], len(e["options"])) for e in body["review"]] == [(2, 3)], (label, body["review"])      # the same card in the three files
        keys[label] = row_keys(body)["2"]
    assert keys["patronymic"] != keys["plain"] and keys["latin"] == keys["plain"], keys      # «Азиз Рустамович» is another person at the same number of the row; the same name in Latin has the same strict key (it is the same person)
    stale = send(w, "commit", book([], [["Саидов", "Азиз Рустамович", 9, P1, "7-Б"]]), {"plan_token": "", "answers": {"2": answer(keys["plain"], who="new")}}).json()      # the answer given on the file of «Саидов Азиз» is not valid for «Азиз Рустамович»
    assert [i["code"] for i in stale["issues"]] == ["QUESTIONS_CHANGED"] and stale["changed_rows"] == [2]


def test_v13_the_formatting_of_the_phone_is_not_another_person(w):
    """The cells are taken by their keys (the phone is its digits), so the same person written another way keeps his key."""
    two_same(w, "Саидов", "Азиз", P1)
    a = row_keys(preview(w, book([], [["Саидов", "Азиз", 9, "+998 90 555 44 33", "7-Б"]])))
    b = row_keys(preview(w, book([], [["Саидов", "Азиз", 9, "998905554433", "7-Б"]])))
    assert a == b and a


"""REL-4 п.2-3 (PostgreSQL, through the routes of the product): the money handed out is decided BEFORE the question of a second group - a row skipped for it asks nothing, is no «second group» of the student, and nothing stays
«required» after the answers (the button of the write is open for the whole file).

World (``tests/rel4_import_world.py``, four groups, 300 000 a month, the clock of November 2026)."""
import pytest

from tests.import_q_helpers import send
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.rel4_import_world import answer_all, at, book, nothing_asked, pairs_words, same_per_row, walker  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


@pytest.mark.parametrize("order", ["AB", "BA"])
def test_a_row_skipped_for_the_money_is_not_a_second_group_of_the_student(walker, order):
    """A refund 03.11 in «Альфа», removed from it 04.11; the file: «Альфа» and «Бета» (any order).  By hand: «Альфа» is skipped (the money handed out: the way back is the single road), «Бета» is added - ONE group, so the
    warning «Учеников в двух группах: N» is NOT there, in the check and in the write.  Before (order «Бета», «Альфа»): the check counted her twice and said «в двух группах: 1»."""
    z = walker
    at(3, 12)
    z.refund("A")
    at(4, 12)
    z.leave("A")
    at(4, 13)
    pv, cm, _ = z.file([z.row(k) for k in order])
    same_per_row(pv, cm)
    assert [x["code"] for x in cm["skipped"]] == ["LEAVE_UNDO_SINGLE_ONLY"] and pv["counts"]["students_enrolled"] == 1
    assert all("в двух группах" not in i["message"] for i in pv["issues"] + cm["issues"]), [i["message"] for i in pv["issues"]]
    assert z.active("B") and not z.active("A")
    nothing_asked(pv)


def test_a_student_with_a_second_group_and_money_handed_out_is_asked_nothing_and_the_file_is_written(walker):
    """A refund 03.11 in «Альфа», she walks in «Дельта» too, removed from «Альфа» 04.11; the file: she in «Альфа» + a new student.  By hand: row 2 is skipped for the money - NO question «Добавить и в «Дельта»?»; nothing is
    required, the button of the write is open for the whole file, row 3 is written.  Before: the question was asked, answered, the row was skipped and the answer was never counted - the question stayed required forever and
    the button was closed for the WHOLE file."""
    z = walker
    at(3, 12)
    z.refund("A")
    z.add("D")
    at(4, 12)
    z.leave("A")
    at(4, 13)
    data = book([z.row("A"), ["Новиков", "Ильдар", 9, None, "Альфа"]])
    decisions, pv = answer_all(z.w, data)
    nothing_asked(pv)
    assert pairs_words(pv["skipped"]).get(2, ("",))[0] == "LEAVE_UNDO_SINGLE_ONLY" and pv["ok"] is True
    cm = send(z.w, "commit", data, decisions, "owner").json()
    assert cm["ok"] is True
    same_per_row(pv, cm)
    assert cm["counts"]["students_enrolled"] == 1 and [x["row"] for x in cm["skipped"]] == [2]


def test_an_answer_to_the_second_group_that_is_already_given_does_not_keep_a_row_skipped_for_the_money_required(walker):
    """The case of the checker: the answer «add» to the question of the second group stands in the file of the person, and the row is judged by the money first.  By hand: a refund 03.11 in «Альфа» (money handed out), she walks in
    «Дельта», removed from «Альфа» 04.11.  The answers of the person: who is he (asked) and «add» for the second group (given before: the file has been checked when no money stood over it).  The new check says «the plan
    changed»: row 2 is skipped for the money with its words, NOTHING is required for it (the answer is not asked and not waited for), the write of the file is open and row 3 is written."""
    from tests.import_q_helpers import put_answer

    z = walker
    at(3, 12)
    z.refund("A")
    z.add("D")
    at(4, 12)
    z.leave("A")
    at(4, 13)
    data = book([z.row("A"), ["Новиков", "Ильдар", 9, None, "Альфа"]])
    decisions, pv = answer_all(z.w, data)
    (card,) = [e for e in pv["review"] if e["row"] == 2]
    assert card["second"] is None and pairs_words(pv["skipped"]).get(2, ("",))[0] == "LEAVE_UNDO_SINGLE_ONLY"
    put_answer(decisions, 2, key=card["row_key"], second_group="add")          # an answer the person gave before the money stood over the row
    again = send(z.w, "preview", data, decisions, "owner").json()
    nothing_asked(again)
    assert again["ok"] is True and pairs_words(again["skipped"]).get(2, ("",))[0] == "LEAVE_UNDO_SINGLE_ONLY"
    cm = send(z.w, "commit", data, decisions, "owner").json()
    assert cm["ok"] is True
    same_per_row(again, cm)
    assert cm["counts"]["students_enrolled"] == 1 and [x["row"] for x in cm["skipped"]] == [2]


def test_the_question_was_answered_and_then_a_refund_was_given_after_the_leaving_he_is_asked_who_again_and_nothing_else(walker):
    """The real order of the checker's edge: the question «Добавить и в «Дельта»?» is answered «add» (no money yet), then another person refunds her in «Дельта» AFTER the leaving.  By hand: a refund AFTER the leaving is a
    reason the cancel of the leaving is not done (``leave_undo._blocker``): she is a normal enrolment, not a row skipped for the money.  The plan changed, so the old answer to «who is he» is not taken (SPEC 62.1): that is the
    ONE thing asked again; answered, nothing is required, the check and the write agree, she is written."""
    z = walker
    z.add("D")
    z.pay("D", 500_000)
    at(4, 12)
    z.leave("A")
    at(4, 13)
    data = book([z.row("A"), ["Новиков", "Ильдар", 9, None, "Альфа"]])
    decisions, pv = answer_all(z.w, data)
    assert pairs_words(pv["skipped"]).get(2) is None and pv["counts"]["students_enrolled"] == 2
    at(4, 14)
    z.refund("D")
    stale = send(z.w, "preview", data, decisions, "owner").json()
    assert [e["row"] for e in stale["review"] if e["required"]] == [2]
    decisions, again = answer_all(z.w, data, decisions=decisions)
    nothing_asked(again)
    cm = send(z.w, "commit", data, decisions, "owner").json()
    assert cm["ok"] is True
    same_per_row(again, cm)
    assert cm["counts"]["students_enrolled"] == 2 and cm["skipped"] == []

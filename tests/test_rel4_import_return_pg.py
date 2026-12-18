"""REL-4 п.1 (PostgreSQL, through the routes of the product): the import returns a student who was removed from a group TODAY - the check says what the write says, row by row.

World (``tests/rel4_import_world.py``, four groups, 300 000 a month, the clock of November 2026).  By hand, the rules of the code:
* «transferred today» (the words «Сегодня его перевели из … в …», the question of the second group) is true only when the transfer ENDED THE STAY the student is now out of: a transfer link of the participation counts when
  ``at >= left_at`` of the stay (the rule of ``leave_undo._blocker``); a transfer of an EARLIER stay of the same participation does not."""
import pytest

from src.models.auth import Student
from tests.import_q_helpers import send
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.rel4_import_world import Walker, answer_all, at, book, nothing_asked, pairs_words, same_per_row, walker  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


def _there_and_back_then_left(z: Walker) -> None:
    at(2, 12)
    z.move("A", "B")          # 02.11 «Альфа» -> «Бета»
    at(3, 12)
    z.move("B", "A")          # 03.11 «Бета» -> «Альфа» (the same participation of «Альфа» lives again)
    at(4, 12)
    z.leave("A")          # 04.11 removed from «Альфа»: the stay that ended today has NO transfer over it
    at(4, 13)


def test_a_transfer_of_an_earlier_stay_does_not_make_the_return_of_today_a_transfer_of_today(walker):
    """02.11 А -> Б, 03.11 Б -> А, 04.11 removed from А; the file puts her in А.  By hand: the stay of 04.11 ended by a LEAVING (the transfer of 02.11 ended the EARLIER stay), so the check judges it as the write does: the money
    of the transfer А -> Б stands over the cancel of the leaving - the row is skipped ``LEAVE_UNDO_SINGLE_ONLY`` «его деньги уже переводили в группу «Бета»», in the check AND in the write.
    Before: the check said «transferred today» (any transfer of the participation of her whole life), promised «добавим 1» with the false warning «Сегодня его перевели…», and the write refused."""
    z = walker
    _there_and_back_then_left(z)
    pv, cm, _ = z.file([z.row("A")])
    same_per_row(pv, cm)
    words = pairs_words(cm["skipped"])
    assert list(words) == [2] and words[2][0] == "LEAVE_UNDO_SINGLE_ONLY" and "его деньги уже переводили в группу «Бета»" in words[2][1], words
    assert pv["counts"]["students_enrolled"] == 0 and not z.active("A")
    assert all("Сегодня его перевели" not in i["message"] for i in pv["issues"] + cm["issues"]), [i["message"] for i in pv["issues"]]
    nothing_asked(pv)


def test_a_transfer_that_ended_the_stay_today_is_still_a_transfer_of_today(walker):
    """The rule stays where it was true: 04.11 А -> Б (this transfer ENDS the stay of А today) - the file puts her in А.  By hand: she walks in Б, the question of the second group says «Сегодня его перевели из «Альфа» в
    «Бета»» (the stay of А ended by the transfer), nothing is skipped; answered «add» she is in both groups, in the check and in the write."""
    z = walker
    at(4, 12)
    z.move("A", "B")
    at(4, 13)
    data = book([z.row("A")])
    decisions, pv = answer_all(z.w, data)
    (card,) = pv["review"]
    assert "Сегодня его перевели из «Альфа» в «Бета»" in card["second"]["question"].replace("\u2011", "-"), card["second"]["question"]
    nothing_asked(pv)
    cm = send(z.w, "commit", data, decisions, "owner").json()
    assert cm["ok"] is True
    same_per_row(pv, cm)
    assert pv["skipped"] == [] and cm["counts"]["students_enrolled"] == 1 and z.active("A") and z.active("B")


def test_the_seat_of_a_student_who_comes_back_is_counted_the_same_in_the_check_and_in_the_write(walker):
    """«Альфа» has ONE free seat; the file: she (the old transfer is of an earlier stay; the money of it stands over the return - row 2 is skipped) and a new student.  By hand: row 2 is skipped, so row 3 takes the free seat -
    in the check AND in the write.  Before the check gave the seat to her (the false «добавим»), row 3 got a false «нет мест»."""
    z = walker
    _there_and_back_then_left(z)
    z.limit("A", 1)
    pv, cm, _ = z.file([z.row("A"), ["Новиков", "Ильдар", 9, None, "Альфа"]])
    same_per_row(pv, cm)
    assert list(pairs_words(cm["skipped"])) == [2] and cm["counts"]["students_enrolled"] == 1 and not z.active("A")
    assert z.w.db.query(Student).filter_by(org_id=z.w.org.id, last_name="Новиков").count() == 1

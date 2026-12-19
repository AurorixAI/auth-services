"""REL-5 п.1-3 (PostgreSQL, through the routes of the product): the last words of the import preview.

World: ``tests/rel4_import_world.py`` (four groups, the clock of November 2026).  By hand:
* п.1 the student walks in «Альфа» and «Дельта»; on 04.11 she is moved «Альфа» -> «Бета»; the file puts her in «Альфа» again.  The phrase about the transfer names the group she was moved TO («Бета»), not every live group: she also
  walks in «Дельта», and «Сегодня его перевели из «Альфа» в «Бета», «Дельта»» is false.  If «Бета» is removed from her later the fact is the same - «в «Бета»»; the question «Он уже ходит в …» names the LIVE groups.
* п.2 the row is skipped for the money handed out: the folded line of the answered row says so in the words of the skip, not a bare «это он».
* п.3 the group phrase of the mass buttons names the group when every row of the action has the same one."""
import pytest

from tests.import_q_helpers import send
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.rel4_import_world import Walker, answer_all, at, book, nothing_asked, pairs_words, same_per_row, walker  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


def _second(pv):
    (card,) = [c for c in pv["review"] if c.get("second")]
    return card["second"]["question"]


def test_the_transfer_phrase_names_the_group_she_was_moved_to_not_every_live_group(walker):
    z = walker
    at(3, 12)
    z.add("D")
    at(4, 12)
    z.move("A", "B")
    at(4, 13)
    data = book([z.row("A")])
    decisions, pv = answer_all(z.w, data)
    q = _second(pv)
    assert q == "Он уже ходит в «Бета», «Дельта». Сегодня его перевели из «Альфа» в «Бета». Добавить и в «Альфа»?", q
    nothing_asked(pv)
    cm = send(z.w, "commit", data, decisions, "owner").json()
    assert cm["ok"] is True
    same_per_row(pv, cm)
    assert z.active("A") and z.active("B") and z.active("D")


def test_the_phrase_stays_a_fact_when_she_was_taken_out_of_the_group_she_was_moved_to(walker):
    z = walker
    at(3, 12)
    z.add("D")
    at(4, 12)
    z.move("A", "B")
    at(4, 13)
    z.leave("B")
    at(4, 14)
    data = book([z.row("A")])
    decisions, pv = answer_all(z.w, data)
    q = _second(pv)
    assert q == "Он уже ходит в «Дельта». Сегодня его перевели из «Альфа» в «Бета». Добавить и в «Альфа»?", q
    nothing_asked(pv)
    cm = send(z.w, "commit", data, decisions, "owner").json()
    assert cm["ok"] is True
    same_per_row(pv, cm)


def test_the_folded_line_of_a_row_skipped_for_the_money_says_so(walker):
    """02.11 А -> Б, 03.11 Б -> А, 04.11 removed from А: the file puts her in А, the money of the transfer stands - the row is skipped.  The folded line of the answered row repeats the words of the skip."""
    z = walker
    at(2, 12)
    z.move("A", "B")
    at(3, 12)
    z.move("B", "A")
    at(4, 12)
    z.leave("A")
    at(4, 13)
    pv, cm, _ = z.file([z.row("A")])
    same_per_row(pv, cm)
    code, why = pairs_words(cm["skipped"])[2]
    assert code == "LEAVE_UNDO_SINGLE_ONLY"
    (card,) = pv["review"]
    assert card["summary"].endswith("это он, не добавляем: " + card["result"].split(" — ", 1)[1]) and "его деньги уже переводили в группу «Бета»" in card["summary"], (card["summary"], card["result"])
    assert "его деньги уже переводили в группу «Бета»" in why


def _two_students(z):
    """Her and a student of «Дельта», both with a phone (the file finds them by it: no «is it he?», only the question of the second group)."""
    from tests.pg_world import make_student
    z.s.student_phone = "+998901112233"
    s2 = make_student(z.w.db, z.w.org, z.g["D"], "Тимур", "Каримов", "R5-2")
    s2.student_phone = "+998904445566"
    z.w.db.commit()
    return z.s, s2


def _actions(z, rows):
    from tests.import_q_helpers import empty, preview
    pv = preview(z.w, book(rows), empty(), "owner")
    return {a["label"]: a["result_text"] for s in pv["situations"] for a in s["actions"]}


def test_the_mass_buttons_name_the_group_when_every_row_has_the_same_one(walker):
    z = walker
    s1, s2 = _two_students(z)
    texts = _actions(z, [[s1.last_name, s1.first_name, 9, s1.student_phone, "Бета"], [s2.last_name, s2.first_name, 9, s2.student_phone, "Бета"]])
    assert texts == {"Не добавлять никого": "Никого из 2 не добавляем в «Бета»", "Добавить всех 2": "Добавим 2 учеников и в «Бета». Оплата — за каждую группу отдельно"}, texts


def test_the_mass_buttons_keep_the_general_words_when_the_groups_differ(walker):
    z = walker
    s1, s2 = _two_students(z)
    texts = _actions(z, [[s1.last_name, s1.first_name, 9, s1.student_phone, "Бета"], [s2.last_name, s2.first_name, 9, s2.student_phone, "Гамма"]])
    assert texts == {"Не добавлять никого": "Никого из 2 не добавляем в группы из файла", "Добавить всех 2": "Добавим 2 учеников и в группы из файла. Оплата — за каждую группу отдельно"}, texts

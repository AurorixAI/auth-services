"""ALGO-80 step 5, pack S-M (SPEC 51.1, 51.3, 51.4, 48.10, 51.2 (б)): the answer «Новый ученик» does not outlive a change in the centre (``row_key``), an obstacle that is gone between the preview and the write, the right to money in the token,
a row that another row refers to, the sign «a write of this centre is going on».

Everything goes through the preview and the write of the product (the same ways the screen uses); the database is read, never written, except where a test says it closes a lesson (the lesson is closed by the teacher: the product route of it is not
in this module's reach, ``open_lesson`` opens it the same way)."""
import pytest
from sqlalchemy import text

from src.models.auth import GroupAttendance, Student
from tests.import_q_helpers import empty, preview, put_answer, send
from tests.ops_helpers import grant_money_right
from tests.test_import_existing_group_pg import active_memberships, book, build_d0, clock, needs_pg, open_lesson, pg_session, w  # noqa: F401
from tests.import_identity_sweep import send_transfer
from tests.test_import_matches_pg import people, row_of, stranger

pytestmark = [needs_pg, pytest.mark.time_limit(300)]

TWO_IVANOV = [["Иванов", "Иван", 7, None, "7-Б"], ["Иванов", "Иван", 7, None, "8-В"]]      # no phones: row 3 is «the same as row 2 or a new one»


def count(w, last):
    return len(people(w, last))


# ------------------------------------------------------------------------------------------------------------------ 51.1 the answer «Новый ученик» does not outlive a change in the centre
def written_with_new(w):
    """The first administrator answers «Новый» on row 3 and writes: two cards, one in each group.  Returns ``(data, the preview before, the answers he sent)``."""
    data = book([], TWO_IVANOV)
    first = preview(w, data)
    d = put_answer(empty(), 3, who="new")
    d["plan_token"] = first["plan_token"]
    done = send(w, "commit", data, d).json()
    assert done["ok"] is True and done["counts"]["students_enrolled"] == 2 and count(w, "Иванов") == 2
    return data, first, d


def test_k1_after_the_write_the_row_key_of_the_rows_changes_and_the_row_gets_its_student(w):
    """The cut connection of 51.1 (А): the write passed, the screen did not hear it and checks the file again with the answers it kept."""
    data, first, d = written_with_new(w)
    kept = preview(w, data, d)      # the old token, the old answers
    before, now = {e["row"]: e["row_key"] for e in first["review"]}, {e["row"]: e["row_key"] for e in kept["review"]}
    assert before[3] != now[3] and kept["plan_token"] != first["plan_token"]      # the screen drops the answer of row 3 by its changed key
    clean = preview(w, data)      # with no answers: the row has its student, the person is not asked
    shown = row_of(clean, 3)
    assert shown["chosen_by"] == "default" and shown["chosen"].startswith("student:") and shown["required"] is False and shown["result"] == "Уже в этой группе — повторно не добавляем"
    assert clean["counts"]["students_pending"] == 0 and clean["counts"]["students_unchanged"] == 2 and clean["counts"]["students_enrolled"] == 0


def test_k2_the_repeat_of_the_write_with_the_old_answers_and_the_old_token_is_refused_and_writes_nothing(w):
    """(А) the screen presses «Подтвердить» with the old answer «Новый»: ``QUESTIONS_CHANGED``, no third card, no membership."""
    data, _first, d = written_with_new(w)
    cards, memberships = count(w, "Иванов"), active_memberships(w)
    out = send(w, "commit", data, d).json()
    assert out["ok"] is False and [i["code"] for i in out["issues"]] == ["QUESTIONS_CHANGED"]
    assert count(w, "Иванов") == cards == 2 and active_memberships(w) == memberships
    assert all(e["row_key"] for e in out["review"])      # the answer of the refusal carries the list as it is now


def test_k3_a_neighbour_writes_the_same_file_first_the_answer_new_of_the_other_tab_is_refused(w):
    """(Б) two tabs: the second one answered «Новый» and the first one wrote the file; the second writes: nothing is written, the row has another key."""
    data = book([], TWO_IVANOV)
    tab2 = preview(w, data)
    d2 = put_answer(empty(), 3, who="new")
    d2["plan_token"] = tab2["plan_token"]
    tab1 = preview(w, data)
    d1 = put_answer(empty(), 3, who="row:2")
    d1["plan_token"] = tab1["plan_token"]
    assert send(w, "commit", data, d1).json()["ok"] is True and count(w, "Иванов") == 1
    out = send(w, "commit", data, d2).json()
    assert out["ok"] is False and [i["code"] for i in out["issues"]] == ["QUESTIONS_CHANGED"] and count(w, "Иванов") == 1
    again = preview(w, data, d2)      # (В) the preview of the tab after the neighbour: the key of row 3 is another
    assert row_of(again, 3)["row_key"] != row_of(tab2, 3)["row_key"]


def test_k4_the_row_key_does_not_depend_on_the_answers_and_is_one_description_with_the_token(w):
    data = book([], TWO_IVANOV)
    bare = preview(w, data)
    answered = preview(w, data, put_answer(empty(), 3, who="new"))
    other = preview(w, data, put_answer(empty(), 3, who="row:2"))
    keys = [[e["row_key"] for e in body["review"]] for body in (bare, answered, other)]
    assert keys[0] == keys[1] == keys[2] and all(keys[0]) and len(set(keys[0])) == len(keys[0])
    assert bare["plan_token"] == answered["plan_token"] == other["plan_token"]
    changed = preview(w, book([], TWO_IVANOV + [["Петров", "Пётр", 7, None, "7-Б"]]))      # another file: another token, the rows that are the same keep their key
    assert row_of(changed, 3)["row_key"] == row_of(bare, 3)["row_key"] and changed["plan_token"] != bare["plan_token"]


# ------------------------------------------------------------------------------------------------------------------ 51.3 the obstacle is gone between the preview and the write
def close_lesson(w, group):
    w.db.query(GroupAttendance).filter_by(group_id=group.id).delete()
    w.db.commit()


def free_a_seat(w):
    """9-А has 3 seats of 3: a student of it is moved to 7-Б by the route of the transfer (the seat is free)."""
    assert send_transfer(w, w.s1.id, w.G2.id, w.G1.id) == 200


@pytest.mark.parametrize("kind", ["lesson", "seat"])
def test_k5_an_obstacle_is_gone_the_row_with_an_answer_is_written_and_the_counters_are_right(w, kind):
    """49 (3): the preview showed a skip («идёт урок» / «нет мест»), the answer of the person is «Новый ученик»; the obstacle goes; the write puts the student in: the counters of «Готово» say so, the token did not move."""
    group, name = (w.G2, "7-Б") if kind == "lesson" else (w.G1, "9-А")
    stranger(w, "mad", "Юсупова", "Мадина", w.G3, None)
    data = book([], [["Юсупова", "Мадина", 7, "+998931112233", name]])
    if kind == "lesson":
        open_lesson(w, group)
    shown = preview(w, data)
    code = "LESSON_IN_PROGRESS" if kind == "lesson" else "GROUP_FULL"
    d = put_answer(empty(), 2, who="new")
    d["plan_token"] = shown["plan_token"]
    held = preview(w, data, d)
    assert [s["code"] for s in held["skipped"]] == [code] and held["counts"]["students_enrolled"] == 0
    close_lesson(w, group) if kind == "lesson" else free_a_seat(w)
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is True and cm["skipped"] == [] and (cm["counts"]["students_enrolled"], cm["counts"]["students_new"], cm["counts"]["students_skipped"]) == (1, 1, 0)
    assert count(w, "Юсупова") == 2 and active_memberships(w) == 6 + 1 + 1      # the six of D0, the stranger of 8-В, the new student (the transfer of s1 moves a seat, it adds none)


@pytest.mark.parametrize("kind", ["lesson", "seat"])
def test_k6_an_obstacle_is_gone_the_row_without_an_answer_asks_for_it_and_nothing_is_written(w, kind):
    """49 (3): the row nobody answered (it was not required: its group could not take it); the obstacle goes; the write stops with ``QUESTIONS_PENDING`` for the WHOLE file, the row is required now, nothing is written."""
    group, name = (w.G2, "7-Б") if kind == "lesson" else (w.G1, "9-А")
    stranger(w, "mad", "Юсупова", "Мадина", w.G3, None)
    data = book([], [["Юсупова", "Мадина", 7, "+998931112233", name], ["Орлов", "Тимур", 7, None, "8-В"]])
    if kind == "lesson":
        open_lesson(w, group)
    shown = preview(w, data)
    folded = row_of(shown, 2)
    assert folded["required"] is False and folded["chosen"] is None and shown["counts"]["students_pending"] == 0
    assert folded["summary"] == f"Юсупова Мадина · строка 2 — не добавляем: {'идёт урок' if kind == 'lesson' else 'нет мест'}"      # 48.10
    d = {"plan_token": shown["plan_token"], "answers": {}}
    close_lesson(w, group) if kind == "lesson" else free_a_seat(w)
    cards, memberships = count(w, "Орлов"), active_memberships(w)
    cm = send(w, "commit", data, d).json()
    assert cm["ok"] is False and [i["code"] for i in cm["issues"]] == ["QUESTIONS_PENDING"]
    assert row_of(cm, 2)["required"] is True and count(w, "Орлов") == cards and active_memberships(w) == memberships


# ------------------------------------------------------------------------------------------------------------------ 48.10 a row that another row refers to is required
def test_k7_a_row_that_an_answer_refers_to_becomes_required_until_it_is_answered(w):
    """Row 2 (7-Б, a lesson is open) is folded and optional; row 3 (8-В) answers «Тот же, что строка 2»: now row 2 is required, its words are no longer folded; after its own answer it is not required."""
    stranger(w, "iv", "Иванов", "Иван", None, None)      # a student of the centre with no group: both rows are asked
    open_lesson(w, w.G2)
    data = book([], TWO_IVANOV)
    bare = preview(w, data)
    two = row_of(bare, 2)
    assert two["required"] is False and two["summary"] == "Иванов Иван · строка 2 — не добавляем: идёт урок"
    d = put_answer(empty(), 3, who="row:2")
    d["plan_token"] = bare["plan_token"]
    refer = preview(w, data, d)
    assert row_of(refer, 2)["required"] is True and row_of(refer, 2)["summary"] == "" and refer["counts"]["students_pending"] >= 1
    put_answer(d, 2, who="new")
    answered = preview(w, data, d)
    assert row_of(answered, 2)["required"] is False and answered["counts"]["students_pending"] == 0


# ------------------------------------------------------------------------------------------------------------------ 51.4 the right to money is in the token
def test_k8_the_right_to_money_given_between_the_preview_and_the_write_is_changed_data(w):
    data = book([], TWO_IVANOV)
    shown = preview(w, data)
    d = put_answer(empty(), 3, who="new")
    d["plan_token"] = shown["plan_token"]
    grant_money_right(w, True)      # the owner gave the administrator the right while he was answering
    out = send(w, "commit", data, d).json()
    assert out["ok"] is False and [i["code"] for i in out["issues"]] == ["QUESTIONS_CHANGED"] and count(w, "Иванов") == 0
    d["plan_token"] = out["plan_token"]
    assert preview(w, data, d)["plan_token"] == out["plan_token"]      # the token of the refusal is the token of the preview with the right
    assert send(w, "commit", data, d).json()["ok"] is True and count(w, "Иванов") == 2


def test_k9_the_right_to_money_taken_between_the_preview_and_the_write_is_changed_data(w):
    grant_money_right(w, True)
    data = book([], TWO_IVANOV)
    shown = preview(w, data)
    d = put_answer(empty(), 3, who="new")
    d["plan_token"] = shown["plan_token"]
    grant_money_right(w, False)
    out = send(w, "commit", data, d).json()
    assert out["ok"] is False and [i["code"] for i in out["issues"]] == ["QUESTIONS_CHANGED"] and count(w, "Иванов") == 0


# ------------------------------------------------------------------------------------------------------------------ 51.2 (б) the sign «a write of this centre is going on»
def test_k10_the_preview_says_a_write_of_the_centre_is_going_on(w):
    data = book([], TWO_IVANOV)
    assert preview(w, data)["import_running"] is False
    conn = w.db.get_bind().connect().execution_options(isolation_level="AUTOCOMMIT")      # the lock of a write that is going on (the same key as the product's)
    try:
        lock_id = conn.execute(text("SELECT hashtextextended(:k, 0)"), {"k": f"import:{w.org.id}"}).scalar()
        assert conn.execute(text("SELECT pg_try_advisory_lock(:i)"), {"i": lock_id}).scalar() is True
        assert preview(w, data)["import_running"] is True
        r = send(w, "commit", data, {"plan_token": "x", "answers": {}})
        assert r.status_code == 409
    finally:
        conn.execute(text("SELECT pg_advisory_unlock(:i)"), {"i": lock_id})
        conn.close()
    assert preview(w, data)["import_running"] is False      # let go: the preview takes the lock and lets it go at once - the next write is not blocked
    assert send(w, "commit", data, {"plan_token": preview(w, data)["plan_token"], "answers": {"3": {"who": "new"}}}).json()["ok"] is True

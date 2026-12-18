"""ALGO-80 step 5: the SAMPLES of the answers of the import with the list «Проверьте совпадения» (``tests/fixtures/logicb/c3v_*.json``) come from the REAL server - the screen is built and tested on them.

Each scenario is run through the preview and the write of the product; the answer is cleaned of what changes from run to run (the ids of the students, the token: a hash of the bytes of the file and of the centre) - they are
replaced by stable ones - and must be equal to the file on disk.  ``UPDATE_SAMPLES=1`` rewrites the files; ``scripts/logicb_gen_fixtures.py`` keeps them in the index.  The frames s1-s6 are those of the mock
(``artifacts/design-import``): s1 the same file again, s2 the matches, s3 one card with the second choice open, s4 after «Добавить всех», s5 everything answered, s6 the rows with a default."""
import hashlib
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

from src.models.auth import Student, StudentGroup
from tests.import_q_helpers import answer_with, empty, preview, put_answer, row_keys, send, settle
from tests.ops_helpers import new_student  # noqa: F401
from tests.test_import_existing_group_pg import (  # noqa: F401  (fixtures and helpers of the matrix)
    book, build_d0, clock, client, needs_pg, pg_session, w,
)
from tests.test_import_existing_group_pg import open_lesson
from tests.test_import_matches_pg import stranger

pytestmark = needs_pg
OUT = Path(__file__).resolve().parent / "fixtures" / "logicb"
NS = uuid.UUID("3d1c7a52-8f0e-4b6a-9a51-5e0c2b7d4f10")
UPDATE = os.environ.get("UPDATE_SAMPLES") == "1"


def hid(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def stable(body, label, students):
    """The answer with the ids of the run replaced by the ones of the label: the students by the name given, the token."""
    text = json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True)
    for key, student_id in students:
        text = text.replace(str(student_id), str(uuid.uuid5(NS, f"{label}-{key}")))
    if body.get("plan_token"):
        text = text.replace(body["plan_token"], hid(f"{label}-token"))
    left = [t for t in re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text) if t not in {str(uuid.uuid5(NS, f"{label}-{key}")) for key, _ in students}]
    assert not left, f"an id of the run is left in the sample: {left[:2]}"
    return json.loads(text)


def check(name, body, label, students):
    body = json.loads(json.dumps(body))
    for e in body.get("review", []):      # 51.1: ``row_key`` is a hash of the ids of the run - replaced by a stable one by the number of the row
        e["row_key"] = hid(f"{label}-rowkey-{e['row']}")[:20]
    for situation in body.get("situations", []):      # 62.3: the ready answers carry the ``row_key`` of their row: the same stable key
        for action in situation["actions"]:
            for row, ready in action["answers"].items():
                ready["key"] = hid(f"{label}-rowkey-{row}")[:20]
    clean = stable(body, label, students)
    text = json.dumps(clean, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path = OUT / name
    if UPDATE:
        path.write_text(text, encoding="utf-8")
    assert path.read_text(encoding="utf-8") == text, f"{name} differs from the real server (UPDATE_SAMPLES=1 rewrites it)"


def world(w):
    """The centre of the frames: 7-Б (Ахмедов Тимур, Рашидова Малика: no phones), and the students the file meets."""
    people = {
        "dzham": stranger(w, "dzham", "Каримов", "Джамшид", w.G3, None, class_level=8),
        "mad1": stranger(w, "mad1", "Юсупова", "Мадина", w.G2, "+998 90 555 66 77", class_level=7),
        "mad2": stranger(w, "mad2", "Юсупова", "Мадина", w.G3, None, class_level=7),
        "azi": stranger(w, "azi", "Рахимов", "Азиз", w.G1, "+998 90 100 20 30", class_level=9),
        "lola": stranger(w, "lola", "Юсупова", "Лола", w.G3, "+998 90 100 20 31", class_level=8),
    }
    people["tim"], people["mal"] = w.s4, w.s5
    return [(k, s.id) for k, s in people.items()]


FILE = [["Каримов", "Джамшид", 7, "+998901234567", "7-Б"], ["Юсупова", "Мадина", 7, "+998931112233", "7-Б"], ["Рахимов", "Азиз", 9, "+998901002030", "7-Б"],
        ["Юсупова", "Лола", 8, "+998901002031", "7-Б"], ["Иванов", "Иван", 7, "+998900001122", "8-В"], ["Иванов", "Иван", 7, "+998900001123", "8-В"],
        ["Ахмедов", "Тимур", 9, None, "7-Б"], ["Рашидова", "Малика", 9, None, "7-Б"]]      # class 9 like their cards: the button «Это они» takes them (theory §5 (б))


def test_s1_s6_the_frames_of_the_mock(w):
    students = world(w)
    data = book([], FILE)
    again = book([], [FILE[6], FILE[7]])
    check("c3v_preview_s1_repeat.json", preview(w, again), "s1", students)
    s2 = preview(w, data)
    check("c3v_preview_s2_matches.json", s2, "s2", students)
    d = put_answer(empty(), 2, who=f"student:{dict(students)['dzham']}")      # the card of the first row with its second choice open
    s3 = preview(w, data, d)
    check("c3v_preview_s3_group_a.json", s3, "s3", students)
    action = next(a for s in s3["situations"] if s["key"] == "second_group" for a in s["actions"] if a["label"].startswith("Добавить всех"))
    for row, ans in action["answers"].items():
        put_answer(d, int(row), **{k: v for k, v in ans.items() if v is not None})
    check("c3v_preview_s4_second_all.json", preview(w, data, d), "s4", students)
    decisions, done = settle(w, data, answer_with("student", "add"))
    check("c3v_preview_s5_answered.json", done, "s5", students)
    changed = put_answer(empty(), 3, who="new")
    check("c3v_preview_s6_default_changed.json", preview(w, again, put_answer(empty(), 3, who="new")), "s6", students)


def test_s8_after_this_is_he_the_second_step_waits(w):
    """41.2: the comparison rows answered «Это они» (the mass action of the first step): the consent of the second group is not given, and the situation offers «Добавить всех N» / «Не добавлять никого»."""
    students = world(w)
    data = book([], FILE)
    d = empty()
    (sit,) = [s for s in preview(w, data)["situations"] if s["key"] == "similar"]
    for row, ans in next(a for a in sit["actions"] if a["label"] == "Это они")["answers"].items():
        put_answer(d, int(row), **{k: v for k, v in ans.items() if v is not None})
    body = preview(w, data, d)
    assert any(a["label"].startswith("Добавить всех") for s in body["situations"] for a in s["actions"] if s["key"] == "similar")
    check("c3v_preview_s7_second_pending.json", body, "s7sp", students)


def test_s7_the_refusals_of_the_write(w):
    students = world(w)
    data = book([], FILE)
    pv = preview(w, data)
    pending = send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {}}).json()
    check("c3v_commit_questions_pending.json", pending, "pending", students)
    changed = send(w, "commit", data, {"plan_token": "another-file", "answers": {}}).json()
    check("c3v_commit_questions_changed.json", changed, "changed", students)
    d = put_answer(empty(), 2, who="row:99")
    d["plan_token"] = pv["plan_token"]
    invalid = send(w, "commit", data, d).json()
    check("c3v_commit_questions_invalid.json", invalid, "invalid", students)
    stale = send(w, "commit", data, {"plan_token": pv["plan_token"], "answers": {"2": {"who": "new", "key": "0" * 20}}}).json()      # 62.1: the answer of another version of row 2 - nothing is written, ``changed_rows`` names the row
    assert stale["changed_rows"] == [2]
    check("c3v_commit_questions_changed_rows.json", stale, "changedrows", students)


def test_s9_a_lesson_in_a_group_of_the_file_is_in_the_outcome_of_its_rows_only(w):
    """43.1: the lesson of 7-Б does not take a row out of the list: the rows of 7-Б stay asked and say «Не добавляем — идёт урок, загрузите файл после урока» (the rows of the other group are as without the lesson)."""
    students = world(w)
    open_lesson(w, w.G2)
    check("c3v_preview_s9_lesson.json", preview(w, book([], FILE)), "s9", students)


def test_s10_after_the_write_the_file_checked_again_with_the_old_answer_new(w):
    """51.1: the file was written with the answer «Новый ученик» of row 3; it is checked again with the SAME answer (the screen kept it after a cut connection): the rows are another classification now - the new ``row_key`` of
    each, the students of the file are the candidates, and the answer «Новый» is still a valid key (the screen drops it by ``row_key``)."""
    data = book([], [["Иванов", "Иван", 7, None, "7-Б"], ["Иванов", "Иван", 7, None, "8-В"]])
    first = preview(w, data)
    d = put_answer(empty(), 3, who="new", key=row_keys(first)["3"])      # the key of the list the person answered on (the screen keeps it with the answer)
    d["plan_token"] = first["plan_token"]
    assert send(w, "commit", data, d).json()["ok"] is True
    w.db.expire_all()
    in_group = {m.student_id: m.group_id for m in w.db.query(StudentGroup).filter(StudentGroup.is_active.is_(True)).all()}
    made = []
    for s in w.db.query(Student).filter(Student.org_id == w.org.id, Student.last_name == "Иванов").all():      # by the group, not by the random id
        key = "n1" if in_group[s.id] == w.G2.id else "n2"
        s.created_at = datetime(2026, 10, 21, 9, 0 if key == "n1" else 1)      # the two cards of one write have one moment: the order of the options of the sample is the order of the cards - made fixed
        made.append((key, s.id))
    w.db.commit()
    body = preview(w, data, d)
    assert [e["row_key"] for e in body["review"]] != [e["row_key"] for e in first["review"]]
    assert body["dropped_rows"] == [3]      # 62.1: the old key of row 3 is not its key now: the preview does not count the answer and says the row
    check("c3v_preview_s10_after_write.json", body, "s10", made)


def test_s11_a_name_written_otherwise_asks_with_both_writings(w):
    """S-V5 (theory §5): the situation ``similar_spelling``: the card says «Исламов Шахрух», the file «Islomov Shohruh» (no phone, the same class): the question has the two writings side by side and the button «Это они» takes the rows that
    are alike by the writing (the third row is alike by a guess only: «o» may be «ў», so the button does not take it and says «Для 2 из 3»)."""
    students = [("shah", stranger(w, "shah", "Исламов", "Шахрух", w.G2, None, class_level=7).id), ("dil", stranger(w, "dil", "Каримов", "Дилшод", w.G2, None, class_level=8).id),
                ("anv", stranger(w, "anv", "Юлдашев", "Анвар", w.G2, None, class_level=9).id)]
    data = book([], [["Islomov", "Shohruh", 7, None, "7-Б"], ["Karimov", "Dilshod Rustam o'g'li", 8, None, "7-Б"], ["Yoldoshev", "Anvar", 9, None, "7-Б"]])
    check("c3v_preview_s11_similar_spelling.json", preview(w, data), "s11", students)

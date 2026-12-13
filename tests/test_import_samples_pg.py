"""ALGO-80 step 4: the SAMPLES of the answers of the import with questions (``tests/fixtures/logicb/c3q_*.json``) come from the REAL server - the screen is built and tested on them.

Each scenario is run through the preview and the write of the product; the answer is cleaned of what changes from run to run (the ids of the questions and of the students, the token: a hash of the bytes of the file and
of the centre) - they are replaced by stable ones - and must be equal to the file on disk.  ``UPDATE_SAMPLES=1`` rewrites the files; ``scripts/logicb_gen_fixtures.py`` keeps them in the index."""
import hashlib
import json
import os
import uuid
from pathlib import Path

import pytest

from tests.import_q_helpers import by_kind, empty, preview, send, settle
from tests.ops_helpers import new_student  # noqa: F401
from tests.test_import_existing_group_pg import (  # noqa: F401  (fixtures and helpers of the matrix)
    book, build_d0, clock, client, needs_pg, pg_session, w,
)
from tests.test_import_questions_pg import stranger

pytestmark = needs_pg
OUT = Path(__file__).resolve().parent / "fixtures" / "logicb"
NS = uuid.UUID("3d1c7a52-8f0e-4b6a-9a51-5e0c2b7d4f10")
UPDATE = os.environ.get("UPDATE_SAMPLES") == "1"


def hid(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def stable(body, label, students=()):
    """The answer with the ids of the run replaced by the ones of the label: the questions by their order, the students by the name given, the token."""
    text = json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True)
    for index, q in enumerate(body.get("questions", [])):
        text = text.replace(q["id"], hid(f"{label}-question-{index}"))
    for key, student_id in students:
        text = text.replace(str(student_id), str(uuid.uuid5(NS, f"{label}-{key}")))
    if body.get("plan_token"):
        text = text.replace(body["plan_token"], hid(f"{label}-token"))
    assert not [t for t in __import__("re").findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text)
                if t not in {str(uuid.uuid5(NS, f"{label}-{key}")) for key, _ in students}], "an id of the run is left in the sample"
    return json.loads(text)


def check(name, body, label, students=()):
    clean = stable(body, label, students)
    text = json.dumps(clean, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path = OUT / name
    if UPDATE:
        path.write_text(text, encoding="utf-8")
    assert path.read_text(encoding="utf-8") == text, f"{name} differs from the real server (UPDATE_SAMPLES=1 rewrites it)"


def test_s1_identity(w):
    djam = stranger(w, "dj", "Каримов", "Джамшид", w.G3, None, class_level=8, created=__import__("datetime").datetime(2026, 9, 12, 3, 0))
    m1 = stranger(w, "m1", "Юсупова", "Мадина", w.G2, "+998905556677", class_level=7, created=__import__("datetime").datetime(2026, 9, 3, 3, 0))
    m2 = stranger(w, "m2", "Юсупова", "Мадина", None, None, class_level=7, created=__import__("datetime").datetime(2026, 8, 28, 3, 0))
    data = book([], [["Каримов", "Джамшид", 7, "+998901234567", "7-Б"], ["Юсупова", "Мадина", 7, "+998931112233", "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]])
    students = [("djamshid", djam.id), ("madina-1", m1.id), ("madina-2", m2.id)]
    check("c3q_preview_identity.json", preview(w, data), "identity", students)
    _decisions, answered = settle(w, data, lambda q: {"choice": "same", "second_step": "add"} if q["title"].startswith("Каримов") else {"choice": "other"})
    check("c3q_preview_identity_answered.json", answered, "identity-answered", students)
    pending = send(w, "commit", data).json()
    check("c3q_commit_questions_pending.json", pending, "pending", students)
    changed = send(w, "commit", data, {"plan_token": "0" * 64, "answers": {}, "overrides": {}}).json()
    check("c3q_commit_questions_changed.json", changed, "changed", students)


def test_s2_second_group_bulk(w):
    people = [("Рахимов", "Азиз", w.G3, "+998901000001"), ("Юсупова", "Лола", w.G3, "+998901000002"), ("Тимуров", "Ренат", w.G1, "+998901000003"),
              ("Назаров", "Саид", w.G3, "+998901000004"), ("Хасанова", "Мадина", w.G1, "+998901000005")]
    made = [stranger(w, f"b{i}", last, first, group, phone) for i, (last, first, group, phone) in enumerate(people)]
    data = book([], [[last, first, 7, phone, "7-Б"] for last, first, _g, phone in people])
    students = [(f"student-{i}", s.id) for i, s in enumerate(made)]
    check("c3q_preview_second_group_bulk.json", preview(w, data), "second-bulk", students)
    _d, picked = settle(w, data, by_kind(second_group_bulk={"choice": "by_one", "selected_rows": [2, 3]}))
    check("c3q_preview_second_group_bulk_by_one.json", picked, "second-bulk-picked", students)


def test_s3_identity_bulk(w):
    data = book([], [["Каримов", "Алишер", 9, None, "8-В"], ["Юсупов", "Бек", 9, None, "8-В"], ["Орлова", "Дана", 9, None, "8-В"]])
    check("c3q_preview_identity_bulk.json", preview(w, data), "identity-bulk", [("s1", w.s1.id), ("s2", w.s2.id), ("s3", w.s3.id)])


def test_s4_file_pair_and_triple(w):
    pair = book([], [["Иванов", "Иван", 7, "+998901234567", "7-Б"], ["Иванов", "Иван", 7, None, "7-Б"]])
    check("c3q_preview_file_pair.json", preview(w, pair), "pair")
    triple = book([], [["Иванов", "Иван", 7, "+998901234567", "7-Б"], ["Иванов", "Иван", 7, None, "7-Б"], ["Иванов", "Иван", 7, "+998931112233", "8-В"]])
    check("c3q_preview_file_triple.json", preview(w, triple), "triple")
    _d, answered = settle(w, triple, by_kind(file_pair={"partition": [[2, 3], [4]]}))
    check("c3q_preview_file_triple_answered.json", answered, "triple-answered")


def test_s5_presumed(w):
    made = [stranger(w, f"p{i}", last, first, w.G2, None) for i, (last, first) in enumerate([("Каримов", "Али"), ("Юсупова", "Лола"), ("Рашидов", "Тимур")])]
    rows = [[s.last_name, s.first_name, 7, None, "7-Б"] for s in made] + [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]]
    data = book([], rows)
    students = [(f"student-{i}", s.id) for i, s in enumerate(made)] + [("s4", w.s4.id)]
    decisions = {"plan_token": "", "answers": {}, "overrides": {"3": "other"}}
    check("c3q_preview_presumed.json", preview(w, data, decisions), "presumed", students)


def test_s6_the_write_refuses_by_a_rule_and_by_the_answer(w, monkeypatch):
    from src.auth.ops_rules import unprocessable
    from src.auth.service import AuthService
    from src.models.auth import Student

    made = [stranger(w, f"d{i}", last, first, w.G3, phone) for i, (last, first, phone) in enumerate([("Рахимов", "Азиз", "+998901000001"), ("Назаров", "Саид", "+998901000004")])]
    real = AuthService.add_student_to_group

    def refuse(self, org_id, group_id, student_id, **k):
        if self.db.get(Student, student_id).last_name == "Отказов":
            raise unprocessable("LEAVE_UNDO_NO_START", "Долг на начало: укажите и сумму, и дату долга")
        return real(self, org_id, group_id, student_id, **k)

    monkeypatch.setattr(AuthService, "add_student_to_group", refuse)
    data = book([], [["Рахимов", "Азиз", 7, "+998901000001", "7-Б"], ["Назаров", "Саид", 7, "+998901000004", "7-Б"], ["Отказов", "Дильшод", 7, None, "7-Б"]])
    decisions, _pv = settle(w, data, by_kind(second_group_bulk={"choice": "by_one", "selected_rows": [2]}))
    out = send(w, "commit", data, decisions).json()
    assert out["ok"] is True
    check("c3q_commit_refused.json", out, "refused", [(f"student-{i}", s.id) for i, s in enumerate(made)])


# ------------------------------------------------------------------------------------------------------------------ 21.14: the samples the screen still needed
def test_s7_identity_bulk_by_one_turns_the_rows_into_cards(w):
    data = book([], [["Каримов", "Алишер", 9, None, "8-В"], ["Юсупов", "Бек", 9, None, "8-В"], ["Орлова", "Дана", 9, None, "8-В"]])
    _d, picked = settle(w, data, by_kind(identity_bulk={"choice": "by_one"}, identity={"choice": "other"}))      # «Решить по одному», then each card is answered
    check("c3q_preview_identity_bulk_by_one_answered.json", picked, "identity-bulk-by-one-answered", [("s1", w.s1.id), ("s2", w.s2.id), ("s3", w.s3.id)])
    decisions = empty()
    first = preview(w, data, decisions)
    decisions["answers"][first["questions"][0]["id"]] = {"choice": "by_one"}
    decisions["plan_token"] = first["plan_token"]
    check("c3q_preview_identity_bulk_by_one.json", preview(w, data, decisions), "identity-bulk-by-one", [("s1", w.s1.id), ("s2", w.s2.id), ("s3", w.s3.id)])      # the cards are open, nothing answered


def test_s8_transferred_today_is_a_card_of_its_own(w):
    from tests.ops_helpers import client
    from tests.waiting_lessons import resolve

    resolve(w)
    moved = client(w, "owner").post(f"/api/v1/auth/org/groups/{w.G2.id}/students/{w.s6.id}", params={"mode": "transfer"}, json={"from_group_id": str(w.G3.id)})
    assert moved.status_code == 200, moved.text
    data = book([], [["Каримов", "Азиз", 8, "+998901112200", "8-В"]])
    body = preview(w, data)
    assert [q["kind"] for q in body["questions"]] == ["identity"] and body["questions"][0]["question"] == "Сегодня его перевели из «8-В» в «7-Б». Добавить снова в «8-В»?"
    check("c3q_preview_transferred_today.json", body, "transferred-today", [("aziz", w.s6.id)])


def test_s9_a_changed_common_answer_removes_the_dependent_pair_and_the_old_token_is_stopped(w):
    from tests.test_import_questions_pg import stranger

    nash = stranger(w, "n", "Назаров", "Шохрух", w.G1, None)
    data = book([], [["Назаров", "Шохрух", 9, None, "7-Б"], ["Назаров", "Шохрух", 9, None, "8-В"]])      # 27.4: two rows of ONE group are not both in the common question, so the two rows go to two groups
    students = [("nashokh", nash.id)]
    decisions = empty()
    bulk = preview(w, data, decisions)["questions"][0]
    decisions["answers"][bulk["id"]] = {"choice": "other"}
    pair = [q for q in preview(w, data, decisions)["questions"] if q["kind"] == "file_pair"][0]
    decisions["answers"][pair["id"]] = {"choice": "same"}
    decisions["plan_token"] = preview(w, data, decisions)["plan_token"]
    old = json.loads(json.dumps(decisions))
    decisions["answers"][bulk["id"]] = {"choice": "add"}      # the person changed his mind: the pair is not asked any more, its answer stays in the decisions
    after = preview(w, data, decisions)
    assert [q["kind"] for q in after["questions"]] == ["identity_bulk"] and not [i for i in after["issues"] if i["code"] == "QUESTIONS_CHANGED"]
    check("c3q_preview_dependent_pair_removed.json", after, "pair-removed", students)
    stopped = send(w, "commit", data, {**decisions, "plan_token": old["plan_token"]})      # the answers of now with the token of before the change: it is not the token of the plan now
    assert stopped.status_code == 200
    out = stopped.json()
    assert out["ok"] is False and out["issues"][0]["code"] == "QUESTIONS_CHANGED"
    check("c3q_commit_questions_changed_after_answer.json", out, "changed-after-answer", students)


def test_s10_one_set_of_a_name_with_the_anchor_of_a_group(w):
    """26.1: the student of 7-Б (row 2, counted as the same), his second row (3) and a row of 8-В answered «another student» (4): ONE question for the three rows (the anchor included)."""
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"]])
    students = [("timur", w.s4.id)]
    first = preview(w, data)
    (bulk,) = [q for q in first["questions"] if q["kind"] == "identity_bulk"]
    body = preview(w, data, {"plan_token": first["plan_token"], "answers": {bulk["id"]: {"choice": "other"}}, "overrides": {}})
    check("c3q_preview_file_triple_anchor.json", body, "triple-anchor", students)
    _d, answered = settle(w, data, by_kind(identity_bulk={"choice": "other"}, file_pair={"partition": [[2], [3, 4]]}))
    check("c3q_preview_file_triple_anchor_answered.json", answered, "triple-anchor-answered", students)


def test_s11_the_real_refusal_questions_pending_and_questions_invalid(w):
    """27.7: ``QUESTIONS_PENDING`` is the write with the token of the preview and no answer to a required question (the sample ``c3q_commit_questions_pending.json`` is the write with NO token, ``QUESTIONS_CHANGED``);
    ``QUESTIONS_INVALID`` is a whole answer of a set that joins two rows that cannot be one student (27.2)."""
    free = stranger(w, "x", "Свободов", "Фарид", None, None)
    data = book([], [["Свободов", "Фарид", 9, "+998 90 123 45 67", "7-Б"], ["Новиков", "Ильдар", 7, None, "7-Б"]])
    token = preview(w, data)["plan_token"]
    pending = send(w, "commit", data, {"plan_token": token, "answers": {}, "overrides": {}}).json()
    assert pending["ok"] is False and [i["code"] for i in pending["issues"]] == ["QUESTIONS_PENDING"] and pending["counts"]["students_pending"] == 1
    check("c3q_commit_questions_pending_real.json", pending, "pending-real", [("free", free.id)])


def test_s12_questions_invalid(w):
    data = book([], [["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "7-Б"], ["Ахмедов", "Тимур", 7, None, "8-В"]])
    students = [("timur", w.s4.id)]
    decisions, pv = settle(w, data, by_kind(identity_bulk={"choice": "other"}, file_pair=lambda q: {"partition": [[r] for r in q["rows"]]}))
    (pair,) = [q for q in pv["questions"] if q["kind"] == "file_pair"]
    bad = {**decisions, "answers": {**decisions["answers"], pair["id"]: {"partition": [[2, 3, 4]]}}}
    out = send(w, "commit", data, bad).json()
    assert out["ok"] is False and [i["code"] for i in out["issues"]] == ["QUESTIONS_INVALID"]
    check("c3q_commit_questions_invalid.json", out, "invalid", students)
    check("c3q_preview_questions_invalid.json", preview(w, data, bad), "invalid-preview", students)

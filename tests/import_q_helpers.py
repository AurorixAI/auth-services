"""Helpers of the tests of the questions of the import (ALGO-80 step 4): the person answers through the SAME preview a screen repeats (``decisions``), then the write is made with the answers.

``settle`` answers every open question by a rule and repeats the preview until nothing waits; ``both_q`` is the invariant «preview + answers = write»: the counters (all of them, ``students_pending`` = 0) and the
pairs «row, code» of the preview equal the write's, the rows with data = enrolled + unchanged + skipped (+ pending), the memberships of the database grew by what the write says it enrolled."""
import json
from typing import Any, Callable, Dict, Optional, Tuple

from src.models.auth import Group, StudentGroup
from tests.ops_helpers import client

IMP = "/api/v1/auth/org/import"
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def active_memberships(w):
    w.db.expire_all()
    return w.db.query(StudentGroup).join(Group, Group.id == StudentGroup.group_id).filter(Group.org_id == w.org.id, StudentGroup.is_active.is_(True)).count()


def pairs(items):
    return sorted((s["row"], s["code"]) for s in items)


COUNT_FIELDS = ("students_total", "students_new", "students_enrolled", "students_skipped", "students_unchanged", "openings")


def send(w, kind: str, data: bytes, decisions: Optional[Dict[str, Any]] = None, who: str = "admin"):
    payload = {"files": {"file": ("import.xlsx", data, MIME)}}
    if decisions is not None:
        payload["data"] = {"decisions": json.dumps(decisions)}
    return client(w, who).post(f"{IMP}/{kind}", **payload)


def preview(w, data: bytes, decisions: Optional[Dict[str, Any]] = None, who: str = "admin") -> Dict[str, Any]:
    r = send(w, "preview", data, decisions, who)
    assert r.status_code == 200, r.text
    return r.json()


def empty() -> Dict[str, Any]:
    return {"plan_token": "", "answers": {}, "overrides": {}}


def open_questions(body: Dict[str, Any]):
    return [q for q in body["questions"] if not q["answered"]]


def settle(w, data: bytes, rule: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]], who: str = "admin", overrides: Optional[Dict[str, str]] = None, rounds: int = 8) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Answer the open questions by ``rule(question) -> answer | None`` until none is open; returns ``(decisions, the last preview)``."""
    decisions = empty()
    decisions["overrides"] = dict(overrides or {})
    for _ in range(rounds):
        body = preview(w, data, decisions, who)
        waiting = open_questions(body)
        decisions["plan_token"] = body["plan_token"]
        if not waiting:
            return decisions, body
        moved = False
        for q in waiting:
            answer = rule(q)
            if answer is not None:
                decisions["answers"][q["id"]] = answer
                moved = True
        assert moved, [q["kind"] for q in waiting]
    raise AssertionError("the questions do not settle")


def both_q(w, data: bytes, rule, who: str = "admin", overrides: Optional[Dict[str, str]] = None):
    """The invariant «preview + answers = write» (SPEC 18); returns ``(preview, commit, decisions)``."""
    decisions, pv = settle(w, data, rule, who, overrides)
    before = active_memberships(w)
    assert pv["ok"] is True and pv["counts"]["students_pending"] == 0, pv["counts"]
    cm = send(w, "commit", data, decisions, who)
    assert cm.status_code == 200, cm.text
    cm = cm.json()
    assert cm["ok"] is True, cm["issues"]
    for field in COUNT_FIELDS:
        assert pv["counts"][field] == cm["counts"][field], (field, pv["counts"], cm["counts"])
    assert pairs(pv["skipped"]) == pairs(cm["skipped"]), (pairs(pv["skipped"]), pairs(cm["skipped"]))
    for answer in (pv, cm):
        c = answer["counts"]
        assert c["students_total"] == c["students_enrolled"] + c["students_unchanged"] + c["students_skipped"] + c["students_pending"], c
    assert active_memberships(w) == before + cm["counts"]["students_enrolled"]
    return pv, cm, decisions


def by_kind(**rules):
    """A rule that answers by the KIND of the question: ``by_kind(identity={"choice": "other"}, second_group_bulk={"choice": "all"})``; a missing kind is not answered."""
    def rule(q):
        a = rules.get(q["kind"])
        return a(q) if callable(a) else a
    return rule


SAME_ADD = {"choice": "same", "second_step": "add"}
SAME_SKIP = {"choice": "same", "second_step": "skip"}
SAME = {"choice": "same"}
OTHER = {"choice": "other"}

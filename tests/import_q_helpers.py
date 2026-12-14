"""Helpers of the tests of the check of the matches of the import (ALGO-80 step 5): the person answers through the SAME preview a screen repeats (``decisions``), then the write is made with the answers.

``settle`` answers every required row of ``review`` by a rule and repeats the preview until nothing waits; ``both_q`` is the invariant «preview + answers = write»: the counters (all of them, ``students_pending`` = 0) and the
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


def row_keys(body: Dict[str, Any]) -> Dict[str, str]:
    """The keys a person can answer with: the ``row_key`` of every row of ``review`` of an answer of the server (SPEC 61.1, 62.1)."""
    return {str(e["row"]): e["row_key"] for e in body["review"]}


def keyed(w, data: bytes, decisions: Dict[str, Any], who: str = "admin") -> Dict[str, Any]:
    """SPEC 62.1: every answer carries the ``key`` of the row it was given on.  The tests write the answers by the row number (``put_answer``); the key is the one a person has - the ``row_key`` of that row in the
    answer of the server to the SAME file (a preview without answers) - put in here for the answers that have none.  An answer with a ``key`` of its own (a test of a stale one) is sent as it is; an answer of a row
    that the list does not show (a person cannot answer it) gets the key ``"-"`` - the one that is never a ``row_key``."""
    answers = decisions.get("answers", {})
    if not any("key" not in a for a in answers.values()):
        return decisions
    keys: Dict[str, str] = {}
    for _ in range(6):      # a row shows up in ``review`` only after the answers before it (the consent of a follower): the keys are read until no new row appears
        probe = {**decisions, "answers": {row: {**a, "key": a["key"] if "key" in a else keys.get(row, "-")} for row, a in answers.items()}}
        found = row_keys(preview(w, data, probe, who))
        if all(found.get(row) == keys.get(row) for row in answers if "key" not in answers[row] and row in found):
            break
        keys.update(found)
    return {**decisions, "answers": {row: {**a, "key": a["key"] if "key" in a else keys.get(row, "-")} for row, a in answers.items()}}


def send(w, kind: str, data: bytes, decisions: Optional[Dict[str, Any]] = None, who: str = "admin"):
    payload = {"files": {"file": ("import.xlsx", data, MIME)}}
    if decisions is not None:
        payload["data"] = {"decisions": json.dumps(keyed(w, data, decisions, who))}
    return client(w, who).post(f"{IMP}/{kind}", **payload)


def preview(w, data: bytes, decisions: Optional[Dict[str, Any]] = None, who: str = "admin") -> Dict[str, Any]:
    r = send(w, "preview", data, decisions, who)
    assert r.status_code == 200, r.text
    return r.json()


def empty() -> Dict[str, Any]:
    return {"plan_token": "", "answers": {}}


def required_rows(body: Dict[str, Any]):
    return [e for e in body["review"] if e["required"]]


def option_key(e: Dict[str, Any], kind: str) -> str:
    """The key of the first option of a kind: ``student`` / ``row`` / ``new``."""
    keys = [o["key"] for o in e["options"]]
    for want in (kind, "row", "new"):      # the kind asked for, else the nearest the row has
        found = next((k for k in keys if k == want or k.startswith(want + ":")), None)
        if found is not None:
            return found
    raise AssertionError(keys)


def answer_with(who: str = "student", second: str = "add"):
    """A rule for ``settle``: the first thing a row waits for - who he is (``student`` / ``row`` / ``new``), then the second group (``add`` / ``skip``)."""
    def rule(e: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if e["view"] == "compare" and e["chosen"] is None:
            return {"who": option_key(e, who)}
        if e["second"] is not None and e["second"]["chosen"] is None:
            return {"second_group": next(o["key"] for o in e["second"]["options"] if o["key"].split(":")[0] == second)}
        return None
    return rule


def put_answer(decisions: Dict[str, Any], row: int, **answer: Any) -> Dict[str, Any]:
    decisions["answers"][str(row)] = {**decisions["answers"].get(str(row), {}), **answer}
    return decisions


def settle(w, data: bytes, rule: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]], who: str = "admin", rounds: int = 10) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Answer the required rows by ``rule(row of review) -> {"who"?, "second_group"?} | None`` until none waits; returns ``(decisions, the last preview)``."""
    decisions = empty()
    for _ in range(rounds):
        body = preview(w, data, decisions, who)
        waiting = required_rows(body)
        decisions["plan_token"] = body["plan_token"]
        if not waiting:
            return decisions, body
        moved = False
        for e in waiting:
            answer = rule(e)
            if answer is not None:
                put_answer(decisions, e["row"], key=e["row_key"], **answer)      # the key of the row on the list the person answered on
                moved = True
        assert moved, [(e["row"], e["view"]) for e in waiting]
    raise AssertionError("the rows do not settle")


def both_q(w, data: bytes, rule=None, who: str = "admin"):
    """The invariant «preview + answers = write»; returns ``(preview, commit, decisions)``."""
    decisions, pv = settle(w, data, rule or answer_with(), who)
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

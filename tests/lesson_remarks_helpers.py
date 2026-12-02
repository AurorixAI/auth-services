"""Helpers of the tests of TEACHER-PAYROLL step 2 (the remarks of the teachers): the roads of the product only - the teacher writes through ``POST /org/me/payroll/remarks``, the owner reads and closes through
``/org/payroll/remarks``; a test never writes the tables (135)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from tests.payf_helpers import API, client

REMARKS = f"{API}/org/me/payroll/remarks"
OWNER = f"{API}/org/payroll/remarks"
PROFILE = f"{API}/org/me/payroll/profile"
MONTH = "2026-11"
TEXT = "Урок не вошёл в зарплату, проверьте, пожалуйста"
MONEY_168 = "168 750 сум"                 # a lesson of Math 7 with nine at it: 9 x 18 750 (the unit 450 000 x 50 % / 12)
CODE_BODY_TOO_SHORT = "REMARK_TEXT_INVALID"


def profile(w, who: str = "A", month: str = MONTH, expect: int = 200) -> Dict[str, Any]:
    r = client(w, who).get(PROFILE, params={"month": month})
    assert r.status_code == expect, r.text
    return r.json()


def lesson_body(group, day: str, lesson_id: str, *, text: str = TEXT, month: str = MONTH) -> Dict[str, Any]:
    return {"month": month, "group_id": str(group.id), "date": day, "lesson_id": lesson_id, "text": text}


def free_body(*, text: str = TEXT, month: str = MONTH) -> Dict[str, Any]:
    return {"month": month, "text": text}


def send(w, who: str, payload: Dict[str, Any], *, key: Optional[str] = None, expect: int = 201, org: str = "own"):
    r = client(w, who, org=org).post(REMARKS, json=payload, headers={"Idempotency-Key": key} if key else {})
    assert r.status_code == expect, (r.status_code, r.text)
    return r.json()


def refused(w, who: str, payload: Dict[str, Any], status: int, code: str, *, key: Optional[str] = None) -> Dict[str, Any]:
    """A refusal is a status and a CODE with the ready phrase of the product."""
    r = client(w, who).post(REMARKS, json=payload, headers={"Idempotency-Key": key} if key else {})
    assert r.status_code == status, (r.status_code, r.text)
    detail = r.json()["detail"]
    assert detail["code"] == code and detail["message"], detail
    return detail


def owner_list(w, teacher, month: str = MONTH, expect: int = 200) -> Dict[str, Any]:
    r = client(w, "owner").get(OWNER, params={"month": month, "teacher_id": str(teacher.id)})
    assert r.status_code == expect, r.text
    return r.json()


def resolve(w, remark_id: str, reply: Optional[str] = None, expect: int = 200, who: str = "owner") -> Dict[str, Any]:
    r = client(w, who).post(f"{OWNER}/{remark_id}/resolve", json={"reply": reply} if reply is not None else {})
    assert r.status_code == expect, r.text
    return r.json()


def lessons_in_pay(p: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    """``[(group id, date, lesson id)]`` of the lessons of the blocks of the profile, in its order."""
    return [(g["group_id"], l["date"], l["lesson_id"]) for g in p["groups"] for l in g["lessons"]]


def remarkable(p: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    """Every lesson of the profile a remark can be written about now (the blocks, then «Не вошли»)."""
    out = [(g["group_id"], l["date"], l["lesson_id"]) for g in p["groups"] for l in g["lessons"] if l["can_remark"]]
    return out + [(n["group_id"], n["date"], n["lesson_id"]) for n in (p["not_counted"] or []) if n["can_remark"]]


def body_of(key: Tuple[str, str, str], *, text: str = TEXT, month: str = MONTH) -> Dict[str, Any]:
    return {"month": month, "group_id": key[0], "date": key[1], "lesson_id": key[2], "text": text}


def money_view(p: Dict[str, Any]) -> Dict[str, Any]:
    """The profile without what step 2 adds (the remarks and the rights to write one): the numbers and the words of the money, as step 1 gave them."""
    def strip(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: strip(v) for k, v in value.items() if k not in ("remarks", "remarks_left_today", "can_remark", "remark_blocked_text")}
        if isinstance(value, list):
            return [strip(v) for v in value]
        return value

    return strip(p)

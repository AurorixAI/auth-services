"""LEDGER-FREEZE Б3: a package student is not taken out of a group while a lesson of his stay that began is not marked.  The worlds of the older tests leave such lessons lying (nobody ever marked them: «не проведён» did
not spend a package, so it changed no number); the way a person resolves them is «Урока не было» of the owner - a cancellation that changes no number of a package either (a cancelled lesson is not spent).  A test that takes a
student out calls ``resolve`` first: the rule is the new one, the numbers of the test are the old ones."""
from __future__ import annotations

from src.auth.service import AuthService
from tests.pg_world import make_client

API = "/api/v1/auth"


def resolve(w, group=None) -> int:
    """``group``: a group or its id - only the lessons of THAT group (a transfer is blocked by the lessons of the stay that is closed, the other groups of the centre are none of its business: a test holds them later).  Cancel («Урока не было», the kind «праздник»: no deduction) every lesson of the group (of the centre) that began and waits for a mark; returns how many."""
    w.db.expire_all()
    svc = AuthService(w.db)
    owner = make_client(w, user=w.owner)
    items = [a for a in svc.get_open_attendance_actions(str(w.org.id), actor_id=None, is_org_admin=True, only_group_id=str(getattr(group, "id", group)) if group is not None else None) if a.actionType == "missed"]
    for a in items:
        r = owner.post(f"{API}/org/groups/{a.groupId}/attendance/reconcile/cancel", json={"lessonDate": a.lessonDate, "lessonId": a.lessonId, "cancellationReason": "Урока не было", "cancellationKind": "holiday"})
        assert r.status_code == 200, r.text
    w.db.expire_all()
    return len(items)

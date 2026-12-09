"""LEDGER-FREEZE, правки после проверки кода, П4 (LESSONS 241): the notice to ANOTHER service (exam-service: «урок проведён») goes out AFTER the real commit of the mark, outside the check of the money handed out and its locks;
a mark that is refused after its write (a deadlock, a debt that is not confirmed) sends nothing.

Two roads of the product, both through the routes: (1) a mark of a lesson with a live exam - the stub of exam-service counts the calls and says, AT THE MOMENT of a call, whether the commit has been made (the event ``after_commit`` of the
session) and whether the check still holds the transaction (``is_held``); (2) any action under the same wrapper that is refused AFTER its write (the pause taken off over a refund without the confirmation of the debt: 409
``ISSUED_DEBTS_REQUIRED`` is raised by the wrapper after the action ran) - a notice registered by the action is not sent when it is refused, and is sent once, after the commit, when the debt is confirmed."""
from datetime import date

import pytest
from sqlalchemy import event

from src.auth import exam_bridge
from src.auth import money_effects as me
from src.auth.logica_service import PauseService
from tests.money1b_helpers import clock_at
from tests.test_ledger_freeze_a_pg import D, TUE, no_exams, paid, stand, student  # noqa: F401
from tests.test_ledger_freeze_b_pg import debts_of, save_marks, timur, void_pause
from tests.pg_world import needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixture)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]


class Phone:
    """Exam-service on the other end: counts the calls; at each call notes WHAT the session of the product looked like (``events``: the commits seen so far, ``held``: the check still holds the transaction)."""

    def __init__(self, db):
        self.db, self.calls, self.events = db, [], []
        event.listen(db, "after_commit", self._commit)

    def _commit(self, session):
        self.events.append("commit")

    def tell(self, *args):
        self.calls.append({"args": args, "commits_before": self.events.count("commit"), "held": me.is_held(self.db)})
        return {"released": ["e-1"], "leftRunning": []}

    def close(self):
        event.remove(self.db, "after_commit", self._commit)


def test_p4_a_mark_that_completes_a_lesson_with_a_live_exam_tells_exam_service_once_after_the_real_commit(world, fixed_today, monkeypatch):
    """The lesson of Tue 03.11 is begun (the mark «идёт», the student absent) and completed with the live exam of its lobby acknowledged: exam-service is told ONCE (the answer carries its words: released e-1), and at that moment the commit has
    happened (the commits seen by the session: 1 more than before the call) and the check no longer holds the transaction."""
    g = stand(world, fixed_today)
    s = student(world, fixed_today, g, "Аля", D(2026, 10, 28))
    paid(world, fixed_today, s, g, 800_000, D(2026, 11, 3))
    phone = Phone(world.db)
    monkeypatch.setattr(exam_bridge, "completion_check", lambda *a: [{"examId": "e-1", "title": "Проверочная", "status": "lobby", "waitingCount": 0}])
    monkeypatch.setattr(exam_bridge, "lesson_completed", lambda *a: phone.tell(*a))
    try:
        c = owner(world)
        fixed_today(D(2026, 11, 3))
        save_marks(world, g, D(2026, 11, 3), TUE, {s: "absent"}, who=c, status="in_progress")          # the mark CHANGES at the completion (absent -> present): the check of the money handed out watches this save
        phone.calls.clear()
        phone.events.clear()
        world.db.expire_all()
        from src.models.auth import GroupAttendance

        row = world.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date="2026-11-03", lesson_id=TUE).one()
        body = {"lessonDate": "2026-11-03", "lessonId": TUE, "status": "completed", "records": {str(s.id): "present"}, "expectedVersion": int(row.version or 1), "acknowledgeLiveExam": True}
        with clock_at("18:00"):
            r = c.post(f"{API}/org/groups/{g.id}/attendance", json=body)
        assert r.status_code == 200, r.text
        assert len(phone.calls) == 1, phone.calls
        assert r.json()["examSync"]["released"] == ["e-1"]
        assert phone.calls[0]["held"] is False and phone.calls[0]["commits_before"] >= 1, phone.calls[0]
    finally:
        phone.close()


def test_p4_an_action_under_the_check_that_is_refused_after_its_write_sends_nothing_and_a_confirmed_one_sends_once_after_the_commit(world, fixed_today, monkeypatch):
    """The pause is taken off over a refund (the world of the part Б: 300 000 of debt).  The action registers a notice for exam-service (the one road of the mark does the same); WITHOUT the confirmation the wrapper refuses
    AFTER the action ran (409 ``ISSUED_DEBTS_REQUIRED``, nothing written) -> 0 calls; with the confirmed list 200 -> ONE call, after the commit, the transaction no longer held."""
    g, s, pause = timur(world, fixed_today)
    m = membership(world, s, g)
    phone = Phone(world.db)
    real = PauseService.void

    def void_and_tell(self, *args, **kwargs):
        out = real(self, *args, **kwargs)
        if not kwargs.get("dry_run"):          # the service's own window (``dry_run``) is not an action that commits; the mark has no such window
            me.after_commit(self.db, lambda: phone.tell("pause", str(pause)))          # what ``save_group_attendance`` does for the notice to exam-service
        return out

    monkeypatch.setattr(PauseService, "void", void_and_tell)
    try:
        fixed_today(D(2026, 12, 5))
        block = void_pause(world, pause, dry=True).json()["issued"]
        assert phone.calls == []                                                                  # a window (a preview) is never a notice
        refused = void_pause(world, pause, expect=409).json()["detail"]
        assert refused["code"] == "ISSUED_DEBTS_REQUIRED" and phone.calls == []                  # refused after the write: nothing is told
        phone.events.clear()
        void_pause(world, pause, confirm=debts_of(block))
        assert len(phone.calls) == 1 and phone.calls[0]["held"] is False and phone.calls[0]["commits_before"] >= 1, phone.calls
        assert me.is_held(world.db) is False and world.db.info.get("after_commit_calls") is None
    finally:
        phone.close()

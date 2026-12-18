"""ALGO-79 C3: the release of an exam (``exam_release.clear``) does not move the GENERAL counter of the ledger (it made every centre of the platform forget its summary).

The hook looks at the columns of a bulk UPDATE itself: a model and ALL the columns it sets are in ``_QUIET_COLUMNS`` -> no mark; anything else (another column, another model with the same column name, several
rows of values, the unit-of-work flush of a row) -> as before.  No option on the statement can switch the counter off."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from src.auth import exam_release
from src.auth.schemas import ReconcileMissedLessonRequest
from src.auth.service import AuthService
from src.core import ledger_hook as lh
from src.models.auth import Group, GroupAttendance

from tests.ledger_redis_helpers import generations, shared_redis  # noqa: F401  (fixtures)
from tests.pg_world import needs_pg, past_lesson, pg_session, world  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(120)]
ROOT = Path(__file__).resolve().parents[1]


def _sess(w):
    return Session(bind=w.db.get_bind(), autoflush=False)


def _cancelled_with_pending_release(w, monkeypatch):
    """A cancelled lesson whose exam could not be released (exam-service down): the marker is on."""
    day, lid = past_lesson(1)

    def down(self, **kw):
        if kw.get("phase") == "release":
            raise RuntimeError("exam-service is down (test)")

    monkeypatch.setattr(AuthService, "_sync_exam_lesson_cancellation", down)
    w.svc.cancel_missed_group_attendance(str(w.org.id), str(w.group.id), ReconcileMissedLessonRequest(lessonDate=day, lessonId=lid, cancellationReason="Нет света", cancellationKind="centre"),
                                         cancelled_by=str(w.admin.id), is_org_admin=True, is_org_manager=True, money_right=True)
    w.db.expire_all()
    assert w.db.query(GroupAttendance).filter_by(group_id=w.group.id, lesson_id=lid).one().exam_release_pending is True
    monkeypatch.setattr(AuthService, "_sync_exam_lesson_cancellation", lambda self, **kw: None)
    return lid


def test_the_release_of_an_exam_does_not_move_the_general_counter_nor_the_other_centre(world, shared_redis, monkeypatch):
    w = world
    lid = _cancelled_with_pending_release(w, monkeypatch)
    a, b = str(w.org.id), str(w.other_org.id)
    (a_org0, general0), (b_org0, b_general0) = generations(shared_redis, a), generations(shared_redis, b)
    assert exam_release.release_pending(w.svc, a) == []
    w.db.expire_all()
    assert w.db.query(GroupAttendance).filter_by(group_id=w.group.id, lesson_id=lid).one().exam_release_pending is False       # the marker is really off
    (a_org1, general1), (b_org1, b_general1) = generations(shared_redis, a), generations(shared_redis, b)
    assert general1 == general0 and b_general1 == b_general0, "the release of an exam moved the general counter: every centre forgets its summary"
    assert b_org1 == b_org0, "the other centre's counter moved"
    assert a_org1 > a_org0, "the trail row of the release is a ledger model: the centre's own counter keeps growing from it"


@pytest.mark.parametrize("values, general", [
    ({"exam_release_pending": False}, False),
    ({"exam_release_pending": False, "updated_at": GroupAttendance.updated_at}, False),
    ({"status": "cancelled"}, True),                                              # a column the calculation reads
    ({"exam_release_pending": False, "status": "cancelled"}, True),               # one loud column among the quiet ones
    ({"lesson_id": "x"}, True),
])
def test_bulk_update_of_group_attendance_by_its_columns(world, shared_redis, values, general):
    w = world
    with _sess(w) as s:
        s.execute(update(GroupAttendance).where(GroupAttendance.org_id == w.org.id).values(**values))
        s.rollback()
    assert generations(shared_redis, str(w.org.id)) == (0, 0)                      # a rollback raises nothing in any case: the marks must be read at the commit
    marks = {}
    with _sess(w) as s:
        s.execute(update(GroupAttendance).where(GroupAttendance.id == None).values(**values))      # noqa: E711 - no row matches: the hook looks at the statement, not at the rows
        marks = dict(s.info.get(lh._KEY) or {"general": False})
        s.rollback()
    assert bool(marks.get("general")) is general


def test_the_same_column_name_of_another_model_is_not_quiet(world, shared_redis):
    w = world
    with _sess(w) as s:
        s.execute(update(Group).where(Group.id == None).values(exam_release_pending=False))      # noqa: E711 - ``groups`` has the same column name
        assert s.info[lh._KEY]["general"] is True
        s.rollback()


def test_the_orm_query_update_and_a_core_table_update_are_read_the_same_way(world, shared_redis):
    w = world
    with _sess(w) as s:
        s.query(GroupAttendance).filter(GroupAttendance.id == None).update({GroupAttendance.exam_release_pending: False}, synchronize_session=False)      # noqa: E711
        assert lh._KEY not in s.info
        s.execute(update(GroupAttendance.__table__).where(GroupAttendance.__table__.c.id == None).values(status="cancelled"))      # noqa: E711
        assert s.info[lh._KEY]["general"] is True
        s.rollback()


def test_a_flush_of_a_row_with_the_quiet_column_still_marks_the_centre(world, shared_redis):
    w = world
    day, lid = past_lesson(1)
    w.svc.reconcile_missed_group_attendance(str(w.org.id), str(w.group.id), __import__("src.auth.schemas", fromlist=["StartAttendanceRequest"]).StartAttendanceRequest(lessonDate=day, lessonId=lid),
                                            reconciled_by=str(w.admin.id), is_org_admin=True, money_right=True)
    before = generations(shared_redis, str(w.org.id))
    with _sess(w) as s:
        s.query(GroupAttendance).filter_by(group_id=w.group.id, lesson_id=lid).one().exam_release_pending = True       # the unit-of-work way: unchanged rules
        s.commit()
    after = generations(shared_redis, str(w.org.id))
    assert after[0] == before[0] + 1


def test_the_calculation_does_not_read_the_quiet_columns():
    """The whole point of the list: no source of the money calculation reads these columns of ``GroupAttendance`` (a model's column read by the calculation must move the counter)."""
    from tests.test_ledger_generation_guard import SCANNED, SCANNED_FUNCTIONS

    names = {c for cols in lh._QUIET_COLUMNS.values() for c in cols}
    assert names == {"exam_release_pending", "updated_at"}, "the list changed: look at the calculation again and update this test"
    trees = [(f"src/auth/{n}.py", ast.parse((ROOT / f"src/auth/{n}.py").read_text(encoding="utf-8"))) for n in SCANNED]
    service = ast.parse((ROOT / "src/auth/service.py").read_text(encoding="utf-8"))
    trees += [("service._preload_schedule_data", n) for n in ast.walk(service) if isinstance(n, ast.FunctionDef) and n.name == "_preload_schedule_data"]
    for module, function in SCANNED_FUNCTIONS:
        trees += [(f"{module}.{function}", n) for n in ast.walk(ast.parse((ROOT / f"src/auth/{module}.py").read_text(encoding="utf-8"))) if isinstance(n, ast.FunctionDef) and n.name == function]
    assert len(trees) >= len(SCANNED) + 3
    for where, tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in names:
                pytest.fail(f"{where}:{node.lineno} reads .{node.attr}: it cannot be in the quiet list")
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in names:
                pytest.fail(f"{where}:{node.lineno} names '{node.value}': it cannot be in the quiet list")
    assert not re.search(r"ledger_generation\s*=\s*False", (ROOT / "src/core/ledger_hook.py").read_text(encoding="utf-8")), "no option on a statement may switch the counter off"

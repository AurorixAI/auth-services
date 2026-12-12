"""READY1-FIX-B 11.1 / 12.5 (auth): ``GET /org/substitutions/lesson-scope`` - ALL the lessons where the caller is the substitute, by the rule of ``lesson-access`` (one function of the window and of the
choice serves both), in ONE read: the summary of exams of exam-service takes its area from here instead of one ``lesson-access`` per group.

World: ``build_d2`` (today Thu 05.11.2026); the assignments are made by the owner through ``PUT /org/groups/{id}/lesson-teacher``, a group is archived through its route.  The expectation of every case is
counted by hand in the table below: today 05.11, the window of access = max(7, the window of the centre) days back (``lesson_date >= 05.11 - access``), no other filter (an archived group, a day off, a
far future stay in the answer, as in ``lesson-access``)."""
from __future__ import annotations

import pytest
from sqlalchemy import event

from src.models.auth import LessonTeacherAssignment

from tests.b2_helpers import API, build_d2, client, clock, needs_pg, pg_session  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]
ORG = f"{API}/org"
SCOPE = f"{ORG}/substitutions/lesson-scope"
# (group, lesson id, date, days before 05.11): G1 Monday lesson-l1; G2 Tuesday lesson-l3; G3 Monday lesson-l4 (from 19.10); G4 Thursday lesson-l5
CASES = [
    ("G1", "lesson-l1", "2026-10-12", 24), ("G1", "lesson-l1", "2026-10-19", 17), ("G1", "lesson-l1", "2026-10-26", 10), ("G1", "lesson-l1", "2026-11-02", 3),
    ("G1", "lesson-l1", "2026-11-09", -4), ("G1", "lesson-l1", "2026-12-07", -32),
    ("G2", "lesson-l3", "2026-10-20", 16), ("G2", "lesson-l3", "2026-11-03", 2),
    ("G3", "lesson-l4", "2026-10-26", 10),
]


@pytest.fixture
def w(pg_session, clock):
    clock.set("2026-11-05 11:00")
    return build_d2(pg_session)


def assign(w, group, lesson, day, teacher, expect=200):
    r = client(w, "owner").put(f"{ORG}/groups/{group.id}/lesson-teacher", json={"lessonDate": day, "lessonId": lesson, "teacherId": str(teacher.id) if teacher else None, "reason": "Замена по таблице"})
    assert r.status_code == expect, (group.name, lesson, day, r.text[:200])


def window(w, days):
    r = client(w, "owner").put(f"{ORG}/settings/lessons", json={"teacher_lesson_window_days": days})
    assert r.status_code == 200, r.text


def scope(w, who="D", expect=200):
    r = client(w, who).get(SCOPE)
    assert r.status_code == expect, r.text[:200]
    return r.json()


def access_of(w, who, group):
    r = client(w, who).get(f"{ORG}/groups/{group.id}/lesson-access")
    if r.status_code == 403:
        return set()
    assert r.status_code == 200, r.text[:200]
    return {(x["lessonId"], x["lessonDate"]) for x in r.json()["lessons"]}


def scope_of(body, group):
    return {(x["lessonId"], x["lessonDate"]) for x in body["lessons"] if x["groupId"] == str(group.id)}


def build_assignments(w):
    """D substitutes in the lessons of CASES (the product accepts every date for the owner: the past is a correction under the check of the owner); one of G3 goes to ANOTHER teacher (C);
    one assignment of G2 is taken off again; G4 gets a lesson of D and is archived."""
    for key, lesson, day, _ago in CASES:
        group = getattr(w, key)
        assign(w, group, lesson, day, w.C if (key, day) == ("G3", "2026-10-26") else w.D)
    assign(w, w.G2, "lesson-l3", "2026-11-03", None)                    # taken off: cancelled_at is set, the row is not a substitution any more
    assign(w, w.G4, "lesson-l5", "2026-11-05", w.D)
    r = client(w, "owner").post(f"{ORG}/groups/{w.G4.id}/students/{w.s7.id}/leave", json={})
    assert r.status_code == 200, r.text[:200]
    r = client(w, "owner").post(f"{ORG}/groups/{w.G4.id}/archive", json={"missedLessonsAction": "cancel", "reason": "Закрыта"})
    assert r.status_code == 200, r.text[:200]


@pytest.mark.parametrize("days", [3, 7, 14, 30])
def test_the_scope_of_every_group_is_the_lessons_of_lesson_access_at_every_window_of_the_centre(w, clock, days):
    # hand: access = max(7, window): 3 -> 7, 7 -> 7, 14 -> 14, 30 -> 30 days back from 05.11.  D's open lessons by CASES (days before today <= access; the future stays whatever far):
    # access 7:  G1 02.11, 09.11, 07.12; G2 -; G3 - (26.10 is C's); G4 05.11 (if the archive kept it).   access 14: + G1 26.10 (10);   access 30: + G1 12.10 (24), 19.10 (17), G2 20.10 (16)
    build_assignments(w)
    window(w, days)
    body = scope(w)
    got = {g.name: scope_of(body, g) for g in (w.G1, w.G2, w.G3, w.G4)}
    for g in (w.G1, w.G2, w.G3, w.G4):
        assert got[g.name] == access_of(w, "D", g), (days, g.name)
    access = max(7, days)
    want_g1 = {(l, d) for k, l, d, ago in CASES if k == "G1" and ago <= access}
    assert got["9-А"] == want_g1 and got["9-А"], got
    assert ("lesson-l3", "2026-11-03") not in got["7-Б"]                # taken off
    assert ("lesson-l4", "2026-10-26") not in got["8-В"]                # another teacher's
    assert all(len(x) == 3 and set(x) == {"groupId", "lessonId", "lessonDate"} for x in body["lessons"])


def test_the_scope_of_another_teacher_and_of_a_caller_without_substitutions(w):
    build_assignments(w)
    assert scope_of(scope(w, "C"), w.G3) == {("lesson-l4", "2026-10-26")} == access_of(w, "C", w.G3)
    assert scope(w, "B") == {"lessons": []}                              # a teacher who substitutes nowhere
    assert scope(w, "owner") == {"lessons": []} and scope(w, "admin") == {"lessons": []}      # as ``mine``: a manager is nobody's substitute


def test_the_lesson_of_another_centre_is_not_in_the_scope(w):
    # the substitute's user is also written in a group of ANOTHER centre (the row is the world of that centre, no route of this centre makes it)
    from src.models.auth import Group

    other = Group(org_id=w.other_org.id, name="Чужая", class_level=9, teacher_id=None, schedule=[], status="active")
    w.db.add(other)
    w.db.flush()
    w.db.add(LessonTeacherAssignment(org_id=w.other_org.id, group_id=other.id, lesson_id="x", lesson_date="2026-11-04", teacher_id=w.D.id, reason="Замена", set_by=w.owner.id))
    w.db.commit()
    build_assignments(w)
    assert str(other.id) not in {x["groupId"] for x in scope(w)["lessons"]}


def test_the_scope_writes_nothing_and_the_number_of_queries_does_not_grow_with_the_groups(w):
    build_assignments(w)
    engine = w.db.get_bind()
    seen = []

    def count(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement.split(None, 1)[0].upper())

    def run():
        seen.clear()
        event.listen(engine, "before_cursor_execute", count)
        try:
            scope(w)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return list(seen)

    few = run()
    for i in range(6):                                                    # six more groups with a lesson of D each
        from tests.ops_helpers import new_group, new_slot

        g = new_group(w.db, w.org, w.ids, f"X{i}", f"Х-{i}", w.B, [new_slot(f"lesson-x{i}", 1, "10:00", "11:00", "2026-10-12")])
        w.db.commit()
        assign(w, g, f"lesson-x{i}", "2026-11-02", w.D)
    many = run()
    assert {s for s in few + many} <= {"SELECT"}, set(few + many)       # reads only
    reads = lambda xs: [s for s in xs if s == "SELECT"]
    n_few = len(reads(few))
    assert len(reads(many)) == n_few, (n_few, len(reads(many)))          # the same number of queries with 6 more groups
    assert len(scope(w)["lessons"]) >= 6 + 1


def test_the_rights_are_those_of_mine_a_member_of_a_centre_only(w):
    from tests.pg_world import make_client

    build_assignments(w)
    nobody = make_client(w, user=w.D, org="none")                           # a sign-in without a centre
    assert nobody.get(f"{ORG}/substitutions/mine").status_code == nobody.get(SCOPE).status_code == 403
    foreign = make_client(w, user=w.foreign_admin, org="other", org_role="admin", role="admin")
    assert foreign.get(f"{ORG}/substitutions/mine").status_code == 200 and foreign.get(SCOPE).json() == {"lessons": []}      # another centre sees nothing of ours
    assert client(w, "D").get(f"{ORG}/substitutions/mine").status_code == 200 and client(w, "D").get(SCOPE).status_code == 200

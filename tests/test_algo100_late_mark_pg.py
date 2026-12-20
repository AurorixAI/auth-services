"""ALGO-100, part 2 (PostgreSQL): a lesson that is ALREADY marked without a student who pays for it.

The frozen roster is not rewritten by itself.  «Исправить отметки» (and a lesson that goes on) takes a student who by the rule of the roster WAS in the group at the hour of the lesson (not in the archive, not on a pause) and writes him into
``roster_snapshot`` with the mark; the journal names such a student in ``rosterLateStudents`` with a hint by the rights of the viewer.  January 2027, Mon / Wed / Fri 15:00 from 11.01, price 800 000 (see ``test_algo100_roster_start_pg``).
"""
import pytest

from src.models.auth import GroupAttendance, GroupAttendanceAudit
from tests.money1b_helpers import add, clock_at, fresh_student
from tests.pg_world import make_client, needs_pg, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo100_roster_start_pg import J, jan_group
from tests.test_ledger_freeze_a_pg import led, no_exams, part, stand  # noqa: F401  (fixtures)
from tests.test_ledger_freeze_b_pg import package_world, save_marks, try_leave
from tests.test_pay2_api_pg import API, D, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(300)]

TAIL = "Если ученик был на уроке: «⋯ → Исправить отметки»"
WITH_PAY = "В группе с 14.01, оплата с 11.01. Урок отметили раньше. " + TAIL
NO_PAY = "В группе с 14.01. Урок отметили раньше. " + TAIL
PAUSED = "Урок отметили без этого ученика. " + TAIL
NO_WAY = "В группе с 14.01. Урок отметили раньше."          # the same without the way out: for the one who cannot correct


def journal(w, g, client=None):
    r = (client or owner(w)).get(f"{API}/org/groups/{g.id}/attendance", params={"month": "2027-01"})
    assert r.status_code == 200, r.text
    return r.json()


def row_of(w, g, day, lesson):
    w.db.expire_all()
    return w.db.query(GroupAttendance).filter_by(group_id=g.id, lesson_date=day.isoformat(), lesson_id=lesson).one()


def held_without_him(w, fixed_today, *, hint_from="2027-01-11"):
    """11.01 is held with the first student only (18:00); 14.01 10:00 a second one is written down «с 11.01»."""
    g, ids, base = jan_group(w, fixed_today)
    fixed_today(J(11))
    save_marks(w, g, J(11), ids[1], {base: "present"}, who=owner(w), hhmm="18:00")
    fixed_today(J(14))
    n = fresh_student(w, "Опоздавший")
    with clock_at("10:00"):
        add(w, n, group=g, mode="add", pay_from=hint_from)
    return g, ids, base, n


def test_a_lesson_marked_without_him_is_corrected_into_the_roster_once_and_the_trace_names_him(world, fixed_today):
    g, ids, base, n = held_without_him(world, fixed_today)
    key = f"2027-01-11_{ids[1]}"
    assert journal(world, g)["rosterLateStudents"] == {key: [{"studentId": str(n.id), "hint": WITH_PAY}]}
    # a mark of a student who is not in the roster and is not «late» by the rule is refused as before
    save_marks(world, g, J(11), ids[1], {base: "present", n: "present"}, who=owner(world), hhmm="18:00", reason="Пришёл, не отметили")
    snapshot = row_of(world, g, J(11), ids[1]).roster_snapshot
    assert [e["student_id"] for e in snapshot] == [str(base.id), str(n.id)] and snapshot[1].get("added_late") is True and "added_late" not in snapshot[0]
    out = journal(world, g)
    assert out["rosterLateStudents"] == {} and sorted(out["rosterStudentIds"][key]) == sorted([str(base.id), str(n.id)])
    assert out["records"][key] == {str(base.id): "present", str(n.id): "present"}
    # the second correction does not write him twice
    save_marks(world, g, J(11), ids[1], {base: "present", n: "late"}, who=owner(world), hhmm="18:30", reason="Опоздал")
    assert [e["student_id"] for e in row_of(world, g, J(11), ids[1]).roster_snapshot] == [str(base.id), str(n.id)]
    change = next(c for c in out["corrections"][key]["changes"] if c["studentId"] == str(n.id))
    assert change == {"studentId": str(n.id), "from": None, "to": "present", "addedToRoster": True}
    audit = world.db.query(GroupAttendanceAudit).filter_by(group_id=g.id, action="corrected").order_by(GroupAttendanceAudit.created_at).first()
    assert audit.details == {"roster_added": [str(n.id)]}


@pytest.mark.parametrize("case", ["stranger", "left_before", "paused", "archived"])
def test_a_student_who_was_not_in_the_group_at_the_hour_is_refused_as_before_and_is_not_offered(world, fixed_today, case):
    g, ids, base, n = held_without_him(world, fixed_today)
    other = fresh_student(world, "Чужой")
    fixed_today(J(14))
    if case == "stranger":
        who = other
    elif case == "left_before":                                   # written down 11.01 09:35 «с 11.01», left 11.01 10:00 (before the lesson of 15:00)
        fixed_today(J(11))
        with clock_at("09:35"):
            add(world, other, group=g, mode="add", pay_from="2027-01-11")
        with clock_at("10:00"):
            r = owner(world).post(f"{API}/org/groups/{g.id}/students/{other.id}/leave", json={"settle": [{"membership_id": str(membership(world, other, g).id), "action": "keep"}]})
        assert r.status_code == 200, r.text
        fixed_today(J(14))
        who = other
    elif case == "paused":
        with clock_at("10:30"):
            add(world, other, group=g, mode="add", pay_from="2027-01-11")
            r = owner(world).post(f"{API}/org/memberships/{membership(world, other, g).id}/pauses", json={"first_day": "2027-01-11", "last_day": "2027-01-22", "reason": "Болезнь"})
        assert r.status_code == 201, r.text
        who = other
    else:                                                          # archived 11.01 10:00, BEFORE the lesson of 15:00: the archive held him then (an archive AFTER the lesson would not take him out of it)
        fixed_today(J(11))
        with clock_at("09:35"):
            add(world, other, group=g, mode="add", pay_from="2027-01-11")
        with clock_at("10:00"):
            r = owner(world).post(f"/api/v1/auth/org/students/{other.id}/archive", json={"reason": "Ушёл"})
        assert r.status_code == 200, r.text
        fixed_today(J(14))
        who = other
    offered = [x["studentId"] for x in journal(world, g)["rosterLateStudents"].get(f"2027-01-11_{ids[1]}", [])]
    assert str(who.id) not in offered
    save_marks(world, g, J(11), ids[1], {base: "present", who: "present"}, who=owner(world), hhmm="18:00", reason="Проба", expect=400)
    assert [e["student_id"] for e in row_of(world, g, J(11), ids[1]).roster_snapshot] == [str(base.id)]


def test_the_hint_has_no_words_about_the_payment_for_the_roles_without_the_money_right(world, fixed_today):
    g, ids, base, n = held_without_him(world, fixed_today)
    key = f"2027-01-11_{ids[1]}"
    for user, hint in ((world.admin, NO_WAY), (world.teacher, NO_PAY)):          # the administrator without the right cannot correct; the teacher of the lesson can (inside his 7 days)
        out = journal(world, g, make_client(world, user=user))
        assert out["rosterLateStudents"] == {key: [{"studentId": str(n.id), "hint": hint}]}, user.id
        assert "оплат" not in str(out["rosterLateStudents"]).lower()
    assert journal(world, g)["rosterLateStudents"][key][0]["hint"] == WITH_PAY


def test_a_pause_taken_back_later_offers_the_student_with_the_plain_hint(world, fixed_today):
    """Paused 11-22.01 (written 11.01 09:40 «с 11.01»), the lesson of 11.01 is marked without him; the pause is voided 14.01: he WAS in the group at the hour by the rule, the hint does not speak of the payment."""
    g, ids, base = jan_group(world, fixed_today)
    fixed_today(J(11))
    n = fresh_student(world, "С паузой")
    with clock_at("09:40"):
        add(world, n, group=g, mode="add", pay_from="2027-01-11")
        r = owner(world).post(f"{API}/org/memberships/{membership(world, n, g).id}/pauses", json={"first_day": "2027-01-11", "last_day": "2027-01-22", "reason": "Болезнь"})
        assert r.status_code == 201, r.text
        pause_id = r.json()["pause"]["id"]
    save_marks(world, g, J(11), ids[1], {base: "present"}, who=owner(world), hhmm="18:00")
    assert journal(world, g)["rosterLateStudents"] == {}
    fixed_today(J(14))
    r = owner(world).post(f"{API}/org/pauses/{pause_id}/void", json={"reason": "ошибка"})
    assert r.status_code == 200, r.text
    assert journal(world, g)["rosterLateStudents"] == {f"2027-01-11_{ids[1]}": [{"studentId": str(n.id), "hint": PAUSED}]}


def test_a_lesson_that_goes_on_takes_him_without_a_reason(world, fixed_today):
    """He is on a pause 11-22.01 when the lesson of 11.01 is opened (16:00, the roster is the first student); the pause is voided at 16:10 (a student cannot be WRITTEN into a group while a lesson goes on): he is in the group at the hour by the rule."""
    g, ids, base = jan_group(world, fixed_today)
    fixed_today(J(11))
    n = fresh_student(world, "К середине")
    with clock_at("09:40"):
        add(world, n, group=g, mode="add", pay_from="2027-01-11")
        r = owner(world).post(f"{API}/org/memberships/{membership(world, n, g).id}/pauses", json={"first_day": "2027-01-11", "last_day": "2027-01-22", "reason": "Болезнь"})
        assert r.status_code == 201, r.text
        pause_id = r.json()["pause"]["id"]
    with clock_at("16:00"):
        r = owner(world).post(f"{API}/org/groups/{g.id}/attendance/reconcile", json={"lessonDate": "2027-01-11", "lessonId": ids[1]})
        assert r.status_code == 200, r.text
    with clock_at("16:10"):
        r = owner(world).post(f"{API}/org/pauses/{pause_id}/void", json={"reason": "ошибка"})
        assert r.status_code == 200, r.text
    save_marks(world, g, J(11), ids[1], {base: "present", n: "present"}, who=owner(world), hhmm="16:20", status="in_progress")
    assert [e["student_id"] for e in row_of(world, g, J(11), ids[1]).roster_snapshot] == [str(base.id), str(n.id)]


def test_the_probe_of_the_correction_is_the_write_and_the_pack_and_the_pay_of_the_teacher_move(world, fixed_today):
    """A package of 8 for 800 000 (100 000 a lesson), Tue / Thu 15:00; the teacher gets 50 % of the price of a paid lesson: Tue 3.11, Thu 5.11, Tue 10.11 held with the first student = 3 x 50 000 = 150 000, the sheet of November is saved.
    A second student is written down 12.11 «с 10.11» and pays 800 000.  Taking him into the lesson of 10.11: his pack spends 1 lesson and the pay of the teacher grows by 50% x 100 000 = 50 000 (to 200 000).
    The probe says it BEFORE the saving (and writes nothing), the saving says the same."""
    from decimal import Decimal

    from src.models.auth import PayrollRate
    from tests.test_ledger_freeze_a_pg import paid

    g, s = package_world(world, fixed_today)
    world.db.add(PayrollRate(org_id=world.org.id, teacher_id=world.teacher.id, lesson_type="group", percent=Decimal("50"), valid_from=D(2020, 1, 1), created_by=world.owner.id))
    world.db.commit()
    fixed_today(D(2026, 11, 12))
    n = fresh_student(world, "Пакетный")
    with clock_at("18:00"):
        add(world, n, group=g, mode="add", pay_from="2026-11-10")
    paid(world, fixed_today, n, g, 800_000, D(2026, 11, 12))
    shown = owner(world).post(f"{API}/org/payroll/months/2026-11/calculate", json={"teacher_ids": [str(world.teacher.id)]}).json()["sheets"][0]
    r = owner(world).post(f"{API}/org/payroll/sheets", json={"month": "2026-11", "teacher_id": str(world.teacher.id), "expected_fingerprint": shown["source_fingerprint"]})
    assert r.status_code == 201, r.text
    marks = {str(s.id): "present", str(n.id): "present"}
    with clock_at("18:30"):
        probe = owner(world).post(f"{API}/org/groups/{g.id}/attendance/impact", json={"lessonDate": "2026-11-10", "lessonId": "s2", "records": marks})
    assert probe.status_code == 200, probe.text
    effects = probe.json()["moneyEffects"]
    assert [(d["studentId"], d["delta"]) for d in effects["students"]] == [(str(n.id), -1)]
    assert [(p["savedTotal"], p["freshAfter"], p["changedBy"]) for p in effects["payroll"]] == [(150_000, 200_000, 50_000)]
    assert [e["student_id"] for e in row_of(world, g, D(2026, 11, 10), "s2").roster_snapshot] == [str(s.id)]          # the probe wrote nothing
    saved = save_marks(world, g, D(2026, 11, 10), "s2", {s: "present", n: "present"}, who=owner(world), hhmm="18:30", reason="Пришёл")
    done = saved.json()["moneyEffects"]
    assert done["students"] == effects["students"] and [(p["savedTotal"], p["freshAfter"], p["changedBy"]) for p in done["payroll"]] == [(150_000, 200_000, 50_000)]


def test_the_journal_does_not_ask_the_database_more_for_more_lessons(world, fixed_today):
    """11 and 13.01 are marked without him; he is written down 14.01 «с 11.01».  The journal of the month names 2 lessons; after 4 more lessons are marked (with him) it names the same 2 with the same number of queries."""
    from sqlalchemy import event

    g, ids, base = jan_group(world, fixed_today)
    for day in (J(11), J(13)):
        fixed_today(day)
        save_marks(world, g, day, ids[day.isoweekday()], {base: "present"}, who=owner(world), hhmm="18:00")
    fixed_today(J(14))
    n = fresh_student(world, "Опоздавший")
    with clock_at("10:00"):
        add(world, n, group=g, mode="add", pay_from="2027-01-11")
    counts = []
    for days in ((), (J(15), J(18), J(20), J(22))):
        for day in days:
            fixed_today(day)
            save_marks(world, g, day, ids[day.isoweekday()], {base: "present", n: "present"}, who=owner(world), hhmm="18:00")
        fixed_today(J(23))
        seen = []
        engine = world.db.get_bind()
        hook = lambda conn, cur, stmt, *a: seen.append(stmt)
        event.listen(engine, "before_cursor_execute", hook)
        try:
            out = journal(world, g)
        finally:
            event.remove(engine, "before_cursor_execute", hook)
        counts.append((sorted(out["rosterLateStudents"]), len(seen)))
    assert counts[0][0] == counts[1][0] == [f"2027-01-11_{ids[1]}", f"2027-01-13_{ids[3]}"] and counts[0][1] == counts[1][1], counts


def test_a_substitute_sees_the_late_student_only_for_his_lesson_and_with_his_name(world, fixed_today):
    """The substitute of the lesson of 11.01 gets the key of THAT lesson in ``rosterLateStudents`` and the name of the student in ``lessonRoster``; the lesson of 13.01 (not his) is not in his journal."""
    g, ids, base = jan_group(world, fixed_today)
    for day in (J(11), J(13)):
        fixed_today(day)
        save_marks(world, g, day, ids[day.isoweekday()], {base: "present"}, who=owner(world), hhmm="18:00")
    fixed_today(J(14))
    n = fresh_student(world, "Опоздавший")
    with clock_at("10:00"):
        add(world, n, group=g, mode="add", pay_from="2027-01-11")
    r = owner(world).put(f"{API}/org/groups/{g.id}/lesson-teacher", json={"lessonDate": "2027-01-11", "lessonId": ids[1], "teacherId": str(world.teacher2.id), "reason": "Болезнь"})
    assert r.status_code == 200, r.text
    out = journal(world, g, make_client(world, user=world.teacher2))
    assert out["rosterLateStudents"] == {f"2027-01-11_{ids[1]}": [{"studentId": str(n.id), "hint": NO_PAY}]}
    assert str(n.id) in {x["id"] for x in out["lessonRoster"]} and [x["instanceKey"] for x in out["lessons"]] == [f"2027-01-11_{ids[1]}"]


# ------------------------------------------------------------------------------------------------ the review of Opus (ALGO-100 fixes)


def test_a_pay_from_before_the_day_of_adding_is_a_day_chosen_on_purpose_like_the_day_itself(world, fixed_today):
    """He left group А on 13.01 10:00 (before its lesson), on 20.01 he is written into Б (Mon / Wed / Fri 18:00, 13 lessons in the month) «с 13.01»; another student who was never in А is written into Б the same way.
    Both pay Wed 13, Fri 15, 22, 29 + Mon 18, 25 + Wed 20, 27 = 8 of 13 = 492 000 (the lesson of Б on 13.01 18:00 is after he left А: it is his); before the fix the first one got 7 of 13 = 431 000."""
    a, _ia, _ = jan_group(world, fixed_today, first_student=False)
    b = stand(world, fixed_today, name="Б", price=800_000, slots=[], start="2027-01-01", day=J(5))
    fixed_today(J(11))
    with clock_at("09:00"):
        for wd in (1, 3, 5):
            r = owner(world).post(f"{API}/org/schedule/lessons", json={"groupId": str(b.id), "dayOfWeek": wd, "startTime": "18:00", "endTime": "19:00", "validFrom": "2027-01-11", "format": "offline"})
            assert r.status_code == 201, r.text
    came, never = fresh_student(world, "Из А"), fresh_student(world, "Только Б")
    with clock_at("09:40"):
        add(world, came, group=a, mode="add", pay_from="2027-01-11")
    fixed_today(J(13))
    try_leave(world, a, came, J(13), "10:00")
    fixed_today(J(20))
    with clock_at("10:00"):
        add(world, came, group=b, mode="add", pay_from="2027-01-13")
        add(world, never, group=b, mode="add", pay_from="2027-01-13")
    for s in (came, never):
        assert part(led(world, s, b, J(31)), D(2027, 1, 1)) == (492_000, "lessons", 8, 13), s.first_name


def test_a_student_who_left_after_the_lesson_is_offered_in_the_journal_and_taken_in_and_the_teacher_gets_his_lesson(world, fixed_today):
    """Written down 14.01 «с 11.01» and out 20.01: the lesson of 11.01 was marked without him.  The journal has his row (he is among the former students of the page), the correction takes him in; the teacher (40 % of the price of a lesson
    800 000 / 12 = 66 667 of a student who paid, basis «за оплаченные») gets 26 667 for the lesson."""
    from src.models.auth import PayrollRate
    from decimal import Decimal

    world.db.add(PayrollRate(org_id=world.org.id, teacher_id=world.teacher.id, lesson_type="group", percent=Decimal("40"), valid_from=D(2020, 1, 1), created_by=world.owner.id))
    world.db.commit()
    g, ids, base, n = held_without_him(world, fixed_today)
    fixed_today(J(20))
    try_leave(world, g, n, J(20), "12:00")
    out = journal(world, g)
    key = f"2027-01-11_{ids[1]}"
    assert [e["studentId"] for e in out["rosterLateStudents"][key]] == [str(n.id)]
    assert str(n.id) in {h["id"] for h in out["historicalStudents"]}
    from tests.test_ledger_freeze_a_pg import paid

    paid(world, fixed_today, n, g, 246_000, J(20))
    save_marks(world, g, J(11), ids[1], {base: "present", n: "present"}, who=owner(world), hhmm="18:30", reason="Пришёл")
    assert [e["student_id"] for e in row_of(world, g, J(11), ids[1]).roster_snapshot] == [str(base.id), str(n.id)]
    lines = {x["student_id"]: x["amount"] for x in owner(world).post(f"{API}/org/payroll/months/2027-01/calculate", json={"teacher_ids": [str(world.teacher.id)]}).json()["sheets"][0]["lines"]}
    assert lines[str(n.id)] == 26_667


@pytest.mark.payroll_basis_unset
@pytest.mark.parametrize("basis, pays, before, after", [("paid", 800_000, 0, 26_667), ("paid", 0, 0, 0), ("held", 800_000, 26_667, 53_334), ("held", 0, 26_667, 53_334)])
def test_both_bases_of_the_payroll_the_probe_is_the_write(world, fixed_today, basis, pays, before, after):
    """40 % of the price of a lesson (800 000 / 12 = 66 667 -> 26 667), the lesson of 11.01 is marked without him and he is taken in.  «За оплаченные»: pays -> +26 667, does not pay -> 0.
    «За все проведённые»: the lesson of the sheet counts for the teacher in any case - the saved sheet has 26 667 for the first student, the correction adds the second one: 53 334."""
    from decimal import Decimal

    from src.models.auth import PayrollRate
    from tests.payroll_b1_helpers import basis_body
    from tests.test_ledger_freeze_a_pg import paid

    w = world
    w.db.add(PayrollRate(org_id=w.org.id, teacher_id=w.teacher.id, lesson_type="group", percent=Decimal("40"), valid_from=D(2020, 1, 1), created_by=w.owner.id))
    w.db.commit()
    g, ids, base, n = held_without_him(w, fixed_today)
    r = owner(w).put(f"{API}/org/payroll/basis", json=basis_body(owner(w), basis))
    assert r.status_code == 200, r.text
    if pays:
        paid(w, fixed_today, n, g, pays, J(14))
    fixed_today(J(14))
    shown = owner(w).post(f"{API}/org/payroll/months/2027-01/calculate", json={"teacher_ids": [str(w.teacher.id)]}).json()["sheets"][0]
    r = owner(w).post(f"{API}/org/payroll/sheets", json={"month": "2027-01", "teacher_id": str(w.teacher.id), "expected_fingerprint": shown["source_fingerprint"], "confirm_open_lessons": True})
    assert r.status_code == 201, r.text
    marks = {str(base.id): "present", str(n.id): "present"}
    with clock_at("18:30"):
        probe = owner(w).post(f"{API}/org/groups/{g.id}/attendance/impact", json={"lessonDate": "2027-01-11", "lessonId": ids[1], "records": marks}).json()["moneyEffects"]
    done = save_marks(w, g, J(11), ids[1], {base: "present", n: "present"}, who=owner(w), hhmm="18:30", reason="Пришёл").json()["moneyEffects"]
    pick = lambda e: [(p["freshAfter"] - p["freshBefore"]) for p in e["payroll"]]
    expected_change = after - before if basis == "paid" else 26_667
    assert pick(probe) == pick(done) == ([expected_change] if expected_change else [])


def test_the_hint_of_a_closed_month_has_no_way_out(world, fixed_today):
    """The sheet of January is saved after the month (02.02): the month is closed, nobody corrects - the hint says the fact only."""
    from decimal import Decimal

    from src.models.auth import PayrollRate

    world.db.add(PayrollRate(org_id=world.org.id, teacher_id=world.teacher.id, lesson_type="group", percent=Decimal("40"), valid_from=D(2020, 1, 1), created_by=world.owner.id))
    world.db.commit()
    g, ids, base, n = held_without_him(world, fixed_today)
    key = f"2027-01-11_{ids[1]}"
    assert journal(world, g)["rosterLateStudents"][key][0]["hint"] == WITH_PAY
    fixed_today(D(2027, 2, 2))
    shown = owner(world).post(f"{API}/org/payroll/months/2027-01/calculate", json={"teacher_ids": [str(world.teacher.id)]}).json()["sheets"][0]
    r = owner(world).post(f"{API}/org/payroll/sheets", json={"month": "2027-01", "teacher_id": str(world.teacher.id), "expected_fingerprint": shown["source_fingerprint"], "confirm_open_lessons": True})
    assert r.status_code == 201, r.text
    assert journal(world, g)["rosterLateStudents"][key][0]["hint"] == "В группе с 14.01, оплата с 11.01. Урок отметили раньше."

"""MONEY-ISSUED Д-4 (PostgreSQL, through the routes of the product, the expectation counted by hand BEFORE the call): the corrections after the full check of the money packs - one test (or more) per item of the spec.

Worlds are those of Д-2б (``test_money_issued_d2b_pg``): November 2026, 800 000 a month, Mon + Wed, one lesson = 89 000 (800 000 / 9 = 88 889), pause 12-20.11 -> the held period counts from 21.11."""
from datetime import date

import pytest

from tests.money1_helpers import now_4_nov  # noqa: F401  (fixture)
from tests.pg_world import make_client, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import D, needs_pg  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_money_issued_d2b_pg import makeup_world, one_offs
from tests.test_pay2_api_pg import API, fixed_today, membership, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


# ----------------------------------------------------------------------------------------------------------------- item 1: the probe of an extra lesson writes nothing
@pytest.mark.parametrize("extra", [{"purpose": "extra", "money": "none"}])
def test_item1_the_probe_of_an_extra_lesson_writes_nothing(world, fixed_today, extra):
    """An extra lesson (no money of the family moves): the probe (``dry_run``) is 200, ``issued`` is null and NO lesson is created; the ordinary creation without ``dry_run`` is 201 and creates ONE."""
    g, s, m = makeup_world(world, fixed_today)
    body = {"groupId": str(g.id), "lessonDate": "2026-11-24", "startTime": "15:00", "endTime": "16:00", **extra}
    c = owner(world)
    before = one_offs(world, g)
    probe = c.post(f"{API}/org/schedule/occurrences", params={"dry_run": "true"}, json=body)
    assert probe.status_code == 200 and probe.json()["issued"] is None, probe.text
    assert one_offs(world, g) == before, "the probe created a lesson"
    made = c.post(f"{API}/org/schedule/occurrences", json=body)
    assert made.status_code == 201, made.text
    assert one_offs(world, g) == before + 1


def test_item1_the_probe_of_a_lesson_without_purpose_is_the_refusal_of_the_write_and_writes_nothing(world, fixed_today):
    """No ``purpose``: 422 ``PURPOSE_REQUIRED`` at the probe as at the write, nothing created."""
    g, s, m = makeup_world(world, fixed_today)
    body = {"groupId": str(g.id), "lessonDate": "2026-11-24", "startTime": "15:00", "endTime": "16:00"}
    before = one_offs(world, g)
    for params in ({"dry_run": "true"}, None):
        r = owner(world).post(f"{API}/org/schedule/occurrences", params=params, json=body)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "PURPOSE_REQUIRED", r.text
    assert one_offs(world, g) == before


# ----------------------------------------------------------------------------------------------------------------- item 5: the words of the import skip say what kind of money it was
def _file_of(student, group_name):
    from io import BytesIO

    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    wb.create_sheet("Группы").append(["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"])
    sheet = wb.create_sheet("Ученики")
    sheet.append(["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"])
    sheet.append([student.last_name, student.first_name, student.class_level or 7, student.student_phone, group_name, None, None, None, None])
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def test_item5_an_import_row_over_money_transferred_to_another_group_says_transfer_not_refund(world, now_4_nov):
    """s0 is in the group A and, besides, in «Третья»; he is moved «Третья» -> «Вторая» (the money of «Третья» goes to «Вторая»: handed over, not out) and the same day removed from A.  The file adds him to A again: the cancel of
    his leaving from A would bring the stay back over money that stands transferred into «Вторая».  The row is SKIPPED ``LEAVE_UNDO_SINGLE_ONLY`` IN THE CHECK and in the write, in the words of the service: «его деньги уже
    переводили в группу «Вторая»», not «возвращали деньги»; the short reason of the screen says the same kind (REL-2 п.7: the transfer is FROM another participation, so it is not the one the cancel takes back)."""
    from src.models.auth import Student, StudentGroup
    from tests.import_q_helpers import answer_with, send, settle
    from tests.pg_world import make_group
    from tests.test_payroll_pg import pay_calendar

    s0 = world.students[0]
    pay_calendar(world, s0, date(2026, 9, 1), date(2026, 11, 30))
    third = make_group(world.db, world.org, world.teacher2, "Третья")
    second = make_group(world.db, world.org, world.teacher2, "Вторая")
    world.db.commit()
    admin = make_client(world, user=world.owner)
    assert admin.post(f"/api/v1/auth/org/groups/{third.id}/students/{s0.id}", params={"mode": "add"}, json={}).status_code == 200
    pay_calendar(world, s0, date(2026, 9, 1), date(2026, 11, 30), group=third)
    moved = admin.post(f"/api/v1/auth/org/groups/{second.id}/students/{s0.id}", params={"mode": "transfer"}, json={"from_group_id": str(third.id)})
    assert moved.status_code == 200, moved.text
    for leaving in (world.group.id, second.id):          # out of A (the participation the file restores) and out of «Вторая»: he is in no live group, so the file asks nothing about a second group
        gone = admin.post(f"/api/v1/auth/org/groups/{leaving}/students/{s0.id}/leave", json={})
        assert gone.status_code == 200, gone.text
    world.db.expire_all()
    left = world.db.query(Student).filter_by(id=s0.id).one()
    data = _file_of(left, world.group.name)
    decisions, pv = settle(world, data, answer_with("student"), who="owner")          # the contract of the import: the check -> the answer with the key and the token -> the write
    (promised,) = [x for x in pv["skipped"] if x["code"] == "LEAVE_UNDO_SINGLE_ONLY"]          # REL-2 п.2: the CHECK already says it, in the same words
    r = send(world, "commit", data, decisions, "owner")
    assert r.status_code == 200, r.text
    (skipped,) = [x for x in r.json()["skipped"] if x["code"] == "LEAVE_UNDO_SINGLE_ONLY"]
    assert "переводили в группу «Вторая»" in skipped["reason"] and "возвращали деньги" not in skipped["reason"], skipped
    assert (promised["message"], promised["reason"]) == (skipped["message"], skipped["reason"])
    world.db.expire_all()
    assert world.db.query(StudentGroup).filter_by(student_id=s0.id, group_id=world.group.id, is_active=True).count() == 0


def test_item7_a_transfer_INTO_the_group_the_request_restores_is_not_money_handed_out_the_check_and_the_write_bring_him_back(world, now_4_nov):
    """REL-2 п.7.  s0 is moved A -> «Третья» (the paid days go with him) and removed from «Третья» the same day; the file adds him to «Третья» again.  The cancel of his leaving brings «Третья» back as it was: the transfer
    INTO it is money that came IN, nothing of it is taken out by the cancel (the words «его деньги уже переводили в группу «Третья»» about the SAME group were nonsense).  Not a skip: the check says «enrolled» and the write
    does it, the bulk road the same; he is in «Третья» with no new start."""
    from src.models.auth import Student, StudentGroup
    from tests.import_q_helpers import answer_with, send, settle
    from tests.pg_world import make_group
    from tests.test_payroll_pg import pay_calendar

    s0 = world.students[0]
    pay_calendar(world, s0, date(2026, 9, 1), date(2026, 11, 30))
    third = make_group(world.db, world.org, world.teacher2, "Третья")
    world.db.commit()
    admin = make_client(world, user=world.owner)
    moved = admin.post(f"/api/v1/auth/org/groups/{third.id}/students/{s0.id}", params={"mode": "transfer"}, json={"from_group_id": str(world.group.id)})
    assert moved.status_code == 200, moved.text
    gone = admin.post(f"/api/v1/auth/org/groups/{third.id}/students/{s0.id}/leave", json={})
    assert gone.status_code == 200, gone.text
    bulk = admin.post(f"/api/v1/auth/org/groups/{third.id}/students/bulk", params={"mode": "add", "dry_run": True}, json={"student_ids": [str(s0.id)]})
    assert bulk.status_code == 200, bulk.text
    assert (bulk.json()["added"], bulk.json()["skipped"]) == (1, 0), bulk.json()
    world.db.expire_all()
    left = world.db.query(Student).filter_by(id=s0.id).one()
    data = _file_of(left, "Третья")
    decisions, pv = settle(world, data, answer_with("student"), who="owner")
    assert [x for x in pv["skipped"] if x["code"] == "LEAVE_UNDO_SINGLE_ONLY"] == [], pv["skipped"]
    r = send(world, "commit", data, decisions, "owner")
    assert r.status_code == 200, r.text
    assert [x for x in r.json()["skipped"] if x["code"] == "LEAVE_UNDO_SINGLE_ONLY"] == [], r.json()["skipped"]
    world.db.expire_all()
    assert world.db.query(StudentGroup).filter_by(student_id=s0.id, group_id=third.id, is_active=True).count() == 1


# ----------------------------------------------------------------------------------------------------------------- item 9 (taken back, REL-2 п.3): «Завершить» of a group nobody refunded keeps the locks that guard the debt after the mark
FINISH_STATEMENTS = 52          # the statements of ONE «Завершить» of a group of 30 students nobody refunded (REL-2 п.3: the watch is ALWAYS there - 52, as before Д-4 п.9)
FINISH_LOCKS = 3                # ... of them with a lock (``FOR UPDATE`` / ``KEY SHARE``): the group, its memberships, the lesson - THESE LOCKS GUARD the debt a refund written between the read «nobody refunded» and the commit leaves (test_money_issued_d4_race_pg)


def test_item9_finishing_a_lesson_of_a_group_of_30_nobody_refunded_takes_the_three_locks_that_guard_the_debt_after_the_mark(world, fixed_today):
    """The usual road of a teacher is TWO requests: the marks («in_progress»), then «Завершить» (``completed``) with the same marks: the lesson that BECOMES held is watched for every student of the records (Д-2а 2.5).  Nobody of
    the group holds money handed out: the watch is still ALWAYS there (REL-2 п.3: a refund written after the read «nobody refunded» and before the commit is measured only under the locks of the group, its memberships and the lesson) - 52 statements / 3 locks, pinned."""
    from sqlalchemy import event

    from tests.money1b_helpers import clock_at  # noqa: F401
    from tests.test_ledger_freeze_b_pg import save_marks
    from tests.test_algo72_b2_pause_first_day_refund_pg import centre, enrol, pay

    g = centre(world, fixed_today)
    people = [enrol(world, fixed_today, g, f"Ученик{i}") for i in range(30)]
    for p in people:
        pay(world, membership(world, p, g), 444_000, D(2026, 11, 12))
    fixed_today(D(2026, 11, 16))
    marks = {p: "present" for p in people}
    who = owner(world)
    save_marks(world, g, D(2026, 11, 16), "mon", marks, who=who, status="in_progress")
    seen = []
    listener = lambda conn, cursor, statement, parameters, context, executemany: seen.append(statement)          # noqa: E731
    engine = world.db.get_bind()
    event.listen(engine, "before_cursor_execute", listener)
    try:
        save_marks(world, g, D(2026, 11, 16), "mon", marks, who=who, status="completed")
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    locks = sum(1 for q in seen if " FOR UPDATE" in q.upper() or " FOR NO KEY UPDATE" in q.upper() or " FOR KEY SHARE" in q.upper())
    assert (len(seen), locks) == (FINISH_STATEMENTS, FINISH_LOCKS)


# ----------------------------------------------------------------------------------------------------------------- item 12 (Т4): a transfer is «not money handed out» only when it comes from the participation the request restores
def test_item12_a_transfer_of_another_participation_into_the_group_the_request_leaves_is_money_handed_out(world, now_4_nov):
    """s0 is in the group A and, besides, in the group «Третья» (an ordinary adding: the other groups of a student stay as they are).  He is moved «Третья» -> «Вторая» (a transfer of the money of «Третья»), and the same day he is
    removed from A.  The bulk «back to A from «Вторая»» (a transfer: the request moves him OUT of «Вторая») cancels the leaving from A: the transfer that stands over it is the one «Третья» -> «Вторая» - NOT a transfer FROM A, so
    it is not the one this request takes back (as ``leave_undo._blocker``: the link of the restored participation only).  The row is SKIPPED ``LEAVE_UNDO_SINGLE_ONLY`` (the window of the single road asks what changes); nothing moves."""
    from src.models.auth import StudentGroup
    from tests.pg_world import make_group
    from tests.test_payroll_pg import pay_calendar

    s0 = world.students[0]
    pay_calendar(world, s0, date(2026, 9, 1), date(2026, 11, 30))
    third = make_group(world.db, world.org, world.teacher2, "Третья")
    second = make_group(world.db, world.org, world.teacher2, "Вторая")
    world.db.commit()
    c = make_client(world, user=world.owner)
    added = c.post(f"/api/v1/auth/org/groups/{third.id}/students/{s0.id}", params={"mode": "add"}, json={})
    assert added.status_code == 200, added.text
    pay_calendar(world, s0, date(2026, 9, 1), date(2026, 11, 30), group=third)
    moved = c.post(f"/api/v1/auth/org/groups/{second.id}/students/{s0.id}", params={"mode": "transfer"}, json={"from_group_id": str(third.id)})
    assert moved.status_code == 200, moved.text
    gone = c.post(f"/api/v1/auth/org/groups/{world.group.id}/students/{s0.id}/leave", json={})
    assert gone.status_code == 200, gone.text
    bulk = c.post(f"/api/v1/auth/org/groups/{world.group.id}/students/bulk", params={"mode": "transfer", "dry_run": True}, json={"student_ids": [str(s0.id)], "from_group_id": str(second.id)})
    assert bulk.status_code == 200, bulk.text
    body = bulk.json()
    assert body["added"] == 0 and [x["code"] for x in body["skipped_details"]] == ["LEAVE_UNDO_SINGLE_ONLY"], body
    world.db.expire_all()
    assert world.db.query(StudentGroup).filter_by(student_id=s0.id, group_id=second.id, is_active=True).count() == 1          # nothing was moved

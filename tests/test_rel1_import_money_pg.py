"""READY-1 (the merge of the import and the money, ТЗ п.3б/в): a file of three rows through the routes of the product (PostgreSQL), the expectation counted by hand BEFORE the call.

World (the one of Д-2а / Д-4): «Общий месяц», 800 000 a month, Mon + Wed, November 2026, «today» 13.11.  The student Аля was removed from «5А» TODAY and holds money handed out (a refund of 177 000 in the first world;
in the second she was moved «5А» -> «Третья» with her paid days and removed from «Третья» the same day).  The file for the group has three rows: Новиков (new), Аля, Орлова (new).  By the rules of the import:
two are written, ONE is skipped ``LEAVE_UNDO_SINGLE_ONLY`` with HER reason (the words of the KIND of money: «возвращали деньги» / «переводили в группу «Третья»») - in the check AND in the write, the same counters and the same
words; the SAME file again: the two are «already in the group», Аля is refused again by the same words (not «everything is written»); the student is not in the group in the end; the check asks the database for the
money of the students ONCE for the file (not per row)."""
from io import BytesIO

import pytest
from openpyxl import Workbook

from src.models.auth import Student, StudentGroup
from tests.import_q_helpers import answer_with, both_q
from tests.money1_helpers import now_4_nov  # noqa: F401  (fixture)
from tests.pg_world import make_client, make_group, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import D, needs_pg  # noqa: F401
from tests.test_algo72_b2_pause_first_day_refund_pg import no_exams  # noqa: F401  (autouse fixture)
from tests.test_money_issued_d2a_pg import _leave_world
from tests.test_payroll_pg import pay_calendar
from tests.test_pay2_api_pg import API, fixed_today, owner  # noqa: F401  (fixtures)

pytestmark = [needs_pg, pytest.mark.time_limit(240)]


def _data(group_name, left):
    wb = Workbook()
    wb.remove(wb.active)
    wb.create_sheet("Группы").append(["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"])
    sheet = wb.create_sheet("Ученики")
    sheet.append(["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"])
    sheet.append(["Новиков", "Ильдар", 7, None, group_name, None, None, None, None])
    sheet.append([left.last_name, left.first_name, left.class_level or 7, left.student_phone, group_name, None, None, None, None])
    sheet.append(["Орлова", "Мадина", 7, None, group_name, None, None, None, None])
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def refund_world(w, request):
    g, s, _m = _leave_world(w, request.getfixturevalue("fixed_today"))
    w.db.expire_all()
    return g.name, w.db.query(Student).filter_by(id=s.id).one(), "ему уже возвращали деньги"


def transfer_world(w, request):
    """REL-2 п.7: the transfer that stands over the leaving is FROM another participation of the student (not INTO the one the file restores: that money came IN and the cancel takes nothing out): s0 is in A and in «Третья»,
    moved «Третья» -> «Вторая», removed from A and from «Вторая»; the file puts him in A again."""
    request.getfixturevalue("now_4_nov")          # the world of Д-4 item 5: the clock of 4 November
    s0 = w.students[0]
    pay_calendar(w, s0, D(2026, 9, 1), D(2026, 11, 30))
    third = make_group(w.db, w.org, w.teacher2, "Третья")
    second = make_group(w.db, w.org, w.teacher2, "Вторая")
    w.db.commit()
    admin = make_client(w, user=w.owner)
    assert admin.post(f"{API}/org/groups/{third.id}/students/{s0.id}", params={"mode": "add"}, json={}).status_code == 200
    pay_calendar(w, s0, D(2026, 9, 1), D(2026, 11, 30), group=third)
    assert admin.post(f"{API}/org/groups/{second.id}/students/{s0.id}", params={"mode": "transfer"}, json={"from_group_id": str(third.id)}).status_code == 200
    for leaving in (w.group.id, second.id):
        assert admin.post(f"{API}/org/groups/{leaving}/students/{s0.id}/leave", json={}).status_code == 200
    w.db.expire_all()
    return w.group.name, w.db.query(Student).filter_by(id=s0.id).one(), "его деньги уже переводили в группу «Вторая»"


@pytest.mark.parametrize("build", [refund_world, transfer_world], ids=["refund", "transfer"])
def test_a_file_of_three_rows_the_leaving_of_today_over_money_two_written_one_skipped_with_its_own_words_check_and_write_agree(world, request, build):
    gname, left, what = build(world, request)
    data = _data(gname, left)
    pv, cm, _ = both_q(world, data, answer_with("student"), who="owner")          # the counters (all) and the pairs «row, code» of the check equal the write's (inside)
    assert (cm["counts"]["students_enrolled"], cm["counts"]["students_skipped"]) == (2, 1), cm["counts"]
    (skipped,) = cm["skipped"]
    assert skipped["row"] == 3 and skipped["code"] == "LEAVE_UNDO_SINGLE_ONLY" and what in skipped["message"], skipped
    (preview_skipped,) = pv["skipped"]
    assert (preview_skipped["message"], preview_skipped["reason"]) == (skipped["message"], skipped["reason"]), "the check says it in the words of the write"
    world.db.expire_all()
    assert world.db.query(StudentGroup).filter_by(student_id=left.id, is_active=True).count() == 0, "the student is in no group: the row was not written"
    again, cm2, _ = both_q(world, data, answer_with("student"), who="owner")
    assert (cm2["counts"]["students_enrolled"], cm2["counts"]["students_unchanged"], cm2["counts"]["students_skipped"]) == (0, 2, 1), cm2["counts"]
    assert [(x["row"], x["code"]) for x in cm2["skipped"] if x["code"] == "LEAVE_UNDO_SINGLE_ONLY"] == [(3, "LEAVE_UNDO_SINGLE_ONLY")]
    assert [x["message"] for x in cm2["skipped"] if x["code"] == "LEAVE_UNDO_SINGLE_ONLY"] == [skipped["message"]], "again: the same honest reason, not «all written»"


def test_the_check_reads_the_money_of_the_students_once_for_the_file_and_not_at_all_when_nobody_left_today(world, request, monkeypatch):
    from src.auth import issued_check
    from tests.import_q_helpers import preview, settle

    calls = []
    from sqlalchemy import event

    real = issued_check.money_facts
    seen = []
    listener = lambda conn, cursor, statement, parameters, context, executemany: seen.append(statement)          # noqa: E731

    def counted(*a, **k):          # the facts of the file: one call, and THREE statements at most (REL-3 п.2)
        engine = a[0].get_bind()
        event.listen(engine, "before_cursor_execute", listener)
        try:
            return real(*a, **k)
        finally:
            event.remove(engine, "before_cursor_execute", listener)

    monkeypatch.setattr(issued_check, "money_facts", lambda *a, **k: calls.append(1) or counted(*a, **k))
    monkeypatch.setattr(issued_check, "student_holds", lambda *a, **k: (_ for _ in ()).throw(AssertionError("the check asked the money of ONE student")))
    gname, left, _what = refund_world(world, request)
    data = _data(gname, left)
    decisions, _pv = settle(world, data, answer_with("student"), who="owner")
    calls.clear()
    seen.clear()
    preview(world, data, decisions, who="owner")
    assert calls == [1] and 0 < len(seen) <= 3, (calls, len(seen), "one batch per file (for the whole list), not per row; three statements at most")
    calls.clear()
    preview(world, _data("Нет такой", left), decisions, who="owner")          # nobody of the file is in a group he left today: the batch is not asked
    assert calls == []


# ----------------------------------------------------------------------------------------------------------------- the three places of the merge in ONE function (``add_student_to_group``), through the routes
def test_the_order_of_the_checks_of_the_enrolment_the_price_of_the_same_group_then_the_money_over_the_leaving_then_the_start_then_the_seat(world, fixed_today):
    """Аля left «5А» today and holds money handed out (a refund).  Тихий is in «5А».  The group is FULL (the limit = the places taken).  Expected, counted by hand BEFORE the calls:
    1. А9: Тихий + «transfer» into his own group with a price: 200 «unchanged» - the group being full and Аля's money do not touch it;
    2. (before the limit) «пачка» (bulk) with a common price for Аля: the row is refused ``LEAVE_UNDO_SINGLE_ONLY`` (the money comes BEFORE the start), nothing is written;
    3. the single adding of Аля WITH a price: 422 ``LEAVE_UNDO_NO_START`` (the single road does not stop at the money; the start comes BEFORE the seat);
    4. the single adding of Аля without a price: the seat is the last word - the group is full (400 «В группе достигнут лимит учеников»)."""
    from tests.test_algo72_b2_pause_first_day_refund_pg import enrol

    g, s, _m = _leave_world(world, fixed_today)
    quiet = enrol(world, fixed_today, g, "Тихий")
    fixed_today(D(2026, 11, 13))          # «today» is the day of the leaving (the enrolment moved the clock)
    world.db.expire_all()
    from src.models.auth import Group

    taken = world.db.query(StudentGroup).filter_by(group_id=g.id, is_active=True).count()
    assert taken == 1                                                                   # Тихий only (Аля left)
    price = {"price_override": {"amount": 500_000, "reason": "По договорённости"}}
    bulk = owner(world).post(f"{API}/org/groups/{g.id}/students/bulk", params={"mode": "add"}, json={"student_ids": [str(s.id)], **price})
    assert bulk.status_code == 200 and (bulk.json()["added"], bulk.json()["skipped"]) == (0, 1), bulk.text
    assert [x["code"] for x in bulk.json()["skipped_details"]] == ["LEAVE_UNDO_SINGLE_ONLY"], bulk.text
    world.db.query(Group).filter_by(id=g.id).update({"max_students": taken})          # NOW the group is full (the bulk road checks the seat itself, before the student: its own order)
    world.db.commit()
    same = owner(world).post(f"{API}/org/groups/{g.id}/students/{quiet.id}", params={"mode": "transfer"}, json=price)
    assert same.status_code == 200 and same.json()["status"] == "unchanged", same.text
    single = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}", params={"mode": "add"}, json=price)
    assert single.status_code == 422 and single.json()["detail"]["code"] == "LEAVE_UNDO_NO_START", single.text
    full = owner(world).post(f"{API}/org/groups/{g.id}/students/{s.id}", params={"mode": "add"}, json={})
    assert full.status_code == 400 and "лимит учеников" in full.text, full.text
    world.db.expire_all()
    assert world.db.query(StudentGroup).filter_by(student_id=s.id, is_active=True).count() == 0, "nothing was written by any of the four"


# ----------------------------------------------------------------------------------------------------------------- REL-2 п.10: ONE rule «is the money handed out» - the single road and the batch of the import ask the same function
def test_the_single_road_and_the_batch_of_the_import_are_one_function_three_statements_each(world, request):
    """Before: the single road (``student_holds``) took FOUR statements (the memberships of the student, the same with the centre, the refunds, the transfers), the batch of the import (``holds_of_students``, removed in REL-4 п.6; now ``money_facts().holds``) three - two copies of
    the rule.  Now ONE function answers both: THREE statements whatever the number of students, and the single road is the same function for one student.  The answers are the same words."""
    from sqlalchemy import event

    from src.auth import issued_check

    _name, left, _what = refund_world(world, request)
    nobody = world.students[0]          # a student with no money handed out: the single road went on to the transfers (the fourth statement); the one with a refund stopped at the third
    org_id, student_id, plain_id = world.org.id, left.id, nobody.id          # read BEFORE the count: a refresh of an expired object is a statement too
    seen = []
    listener = lambda conn, cursor, statement, parameters, context, executemany: seen.append(statement)          # noqa: E731
    engine = world.db.get_bind()
    event.listen(engine, "before_cursor_execute", listener)
    try:
        single = issued_check.student_holds(world.db, org_id, student_id)
        seen[:] = []
        plain = issued_check.student_holds(world.db, org_id, plain_id)
        after_single, seen[:] = len(seen), []
        facts = issued_check.money_facts(world.db, org_id, [student_id, plain_id])          # the facts of the file, read once (REL-4 п.6: ``holds_of_students`` is gone - ``money_facts().holds`` is the one batch)
        batch = {sid: held for sid in (student_id, plain_id) if (held := facts.holds(sid)) is not None}
        after_batch = len(seen)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert single == ("refund", None) and plain is None and batch == {student_id: ("refund", None)}
    assert (after_single, after_batch) == (3, 3)


# ----------------------------------------------------------------------------------------------------------------- REL-3 п.2: the check says what the write says, row by row
def _two_groups_data(left, first, second):
    wb = Workbook()
    wb.remove(wb.active)
    wb.create_sheet("Группы").append(["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"])
    sheet = wb.create_sheet("Ученики")
    sheet.append(["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"])
    for name in (first, second):
        sheet.append([left.last_name, left.first_name, left.class_level or 7, left.student_phone, name, None, None, None, None])
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def test_a_student_removed_from_two_groups_today_is_judged_by_the_group_of_each_row_the_check_and_the_write_agree(world, request):
    """REL-3 п.2.  The world of ``transfer_world``: s0 moved «Третья» -> «Вторая» (money handed out: his paid days went into «Вторая»), then was removed from «5А» and «Вторая» TODAY.  The file puts him back into BOTH groups.
    By the rule of the write, counted by hand BEFORE the call: the row «Вторая» restores the participation the money CAME INTO (``to`` = it) - not handed out, the stay comes back; the row «5А» restores another participation
    and the transfer «Третья» -> «Вторая» stands over it - handed out (LEAVE_UNDO_SINGLE_ONLY, «переводили в группу «Вторая»»).  Before the fix the check counted a transfer INTO ANY group he left today as no money: it promised
    both rows, the write refused the row «5А»."""
    gname, left, what = transfer_world(world, request)
    data = _two_groups_data(left, gname, "Вторая")
    pv, cm, _ = both_q(world, data, answer_with("student"), who="owner")
    assert [(x["row"], x["code"]) for x in cm["skipped"]] == [(2, "LEAVE_UNDO_SINGLE_ONLY")] and what in cm["skipped"][0]["message"], cm["skipped"]
    assert [(x["row"], x["code"], x["message"]) for x in pv["skipped"]] == [(x["row"], x["code"], x["message"]) for x in cm["skipped"]], "the check refuses the same row in the same words"
    assert (cm["counts"]["students_enrolled"], cm["counts"]["students_skipped"]) == (1, 1), cm["counts"]
    world.db.expire_all()
    assert [m.group.name for m in world.db.query(StudentGroup).filter_by(student_id=left.id, is_active=True).all()] == ["Вторая"]

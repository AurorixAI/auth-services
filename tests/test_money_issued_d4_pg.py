"""MONEY-ISSUED Д-4 (PostgreSQL, through the routes of the product, the expectation counted by hand BEFORE the call): the corrections after the full check of the money packs - one test (or more) per item of the spec.

Worlds are those of Д-2б (``test_money_issued_d2b_pg``): November 2026, 800 000 a month, Mon + Wed, one lesson = 89 000 (800 000 / 9 = 88 889), pause 12-20.11 -> the held period counts from 21.11."""
from datetime import date

import pytest

from tests.money1_helpers import now_4_nov  # noqa: F401  (fixture)
from tests.pg_world import make_client, pg_session, world  # noqa: F401  (fixtures)
from tests.test_algo72_b2_pause_first_day_refund_pg import needs_pg  # noqa: F401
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
def test_item5_an_import_row_whose_money_was_transferred_says_transfer_not_refund(world, now_4_nov):
    """The student s0 is moved A -> «Третья» (the paid days go with him: money handed over, not out), removed from «Третья» the same day, and the file adds him to «Третья» again: the cancel of his leaving would bring the stay
    back over money that stands transferred.  The row is SKIPPED ``LEAVE_UNDO_SINGLE_ONLY``; its words are the words of the service (``exc.message``): «его деньги уже переводили в группу «Третья»», not «возвращали деньги»;
    the short reason of the screen says the same kind."""
    from io import BytesIO

    from openpyxl import Workbook

    from src.models.auth import Student, StudentGroup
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
    world.db.expire_all()
    left = world.db.query(Student).filter_by(id=s0.id).one()
    wb = Workbook()
    wb.remove(wb.active)
    wb.create_sheet("Группы").append(["Название группы*", "Класс (1-11)", "Email учителя", "Макс. учеников"])
    sheet = wb.create_sheet("Ученики")
    sheet.append(["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"])
    sheet.append([left.last_name, left.first_name, left.class_level or 7, left.student_phone, "Третья", None, None, None, None])
    out = BytesIO()
    wb.save(out)
    r = admin.post(f"{API}/org/import/commit", files={"file": ("import.xlsx", out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text
    (skipped,) = [x for x in r.json()["skipped"] if x["code"] == "LEAVE_UNDO_SINGLE_ONLY"]
    assert "переводили в группу «Третья»" in skipped["message"] and "возвращали деньги" not in skipped["message"], skipped
    assert "переводили в группу «Третья»" in skipped["reason"] and "возвращали деньги" not in skipped["reason"], skipped
    world.db.expire_all()
    assert world.db.query(StudentGroup).filter_by(student_id=s0.id, group_id=third.id, is_active=True).count() == 0

"""TEACHER-PAYROLL step 2, the tails of the code review of 02.12 (PostgreSQL): one test per item; the expectation is written by hand BEFORE the run; the roads of the product only (the teacher posts, the owner reads,
closes, calculates and saves), the tables are not written by the test (135).

By hand (the world of the mock, ``tests/payroll_profile_world.py``: November 2026, today Thu 26.11; Kamol ``A`` and Li ``B`` are in the month of the owner, ``D`` has no lesson and no sheet):
  1. «Урока нет в списке» is ONE open remark per (centre, author, month): a teacher of two centres writes one in each, the second in the same centre is ``REMARK_EXISTS``.
  2. A centre that has not chosen what it pays for refuses EVERY remark with the code and the phrase of the profile (``PAYROLL_BASIS_REQUIRED`` / «Центр ещё не настроил расчёт зарплаты») and writes nothing; the owner, if
     such a card exists, reads «расчёт зарплаты центра не настроен», not «урока нет в расчёте».
  3. ``D`` (a remark, no lesson, no sheet) is a row of the month marked ``remark_only``; «рассчитать всех» and «сохранить всех» never make a sheet for him; the month, the Excel of the others do not move.
  4. A database error that is not the index of an open remark is NOT «уже отправлено».
  5. A control character (``\\x00`` too) is ``REMARK_TEXT_INVALID`` / ``REMARK_REPLY_INVALID`` (422), a text of invisible characters is not a text.
  6. The model gives ``created_at`` the default of the migration."""
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy.exc import IntegrityError

from src.auth import lesson_remarks
from src.auth.lesson_remarks import LessonRemarkCreateBody, LessonRemarks
from src.auth.ops_rules import OpsError
from src.models.auth import LessonRemark, OrganizationMember
from tests.lesson_remarks_helpers import MONTH, OWNER, PROFILE, REMARKS, body_of, free_body, lesson_body, owner_list, profile, refused, remarkable, resolve, send
from tests.ops_helpers import clock, needs_pg, pg_session  # noqa: F401  (fixtures)
from tests.payf_helpers import API, client
from tests.payroll_b1_helpers import calc
from tests.payroll_profile_world import build_world

pytestmark = [needs_pg, pytest.mark.time_limit(600)]
BASIS_PHRASE = "Центр ещё не настроил расчёт зарплаты"
NOT_SET_UP = "расчёт зарплаты центра не настроен"
GONE = "урока сейчас нет в расчёте месяца"
MONTH_URL = f"{API}/org/payroll/months/{MONTH}"


def save_sheet(w, teacher):
    """The owner saves the sheet of ``teacher`` the way the screen does: the preview he looked at (its fingerprint), the open lessons confirmed."""
    shown = calc(w, MONTH, teacher)
    return client(w, "owner").post(f"{API}/org/payroll/sheets", json={"month": MONTH, "teacher_id": str(teacher.id), "expected_fingerprint": shown["source_fingerprint"], "confirm_open_lessons": True})


def rows_of_month(w):
    return {t["teacher_id"]: t for t in client(w, "owner").get(MONTH_URL).json()["teachers"]}


# ================================================================================================================== 1: the centre is part of «one open»
def test_item1_a_teacher_of_two_centres_writes_one_without_a_lesson_in_each(pg_session, clock):
    """By hand: Kamol teaches in the centre of the mock and in the second centre.  He tells the first «урока нет в списке» (201) and the second centre too (201 - before: 409 for a remark the second owner never saw);
    a second one in the SAME centre is ``REMARK_EXISTS``.  Each owner reads only his centre's card."""
    w = build_world(pg_session, clock, "held")
    pg_session.add(OrganizationMember(org_id=w.other_org.id, user_id=w.A.id, org_role="teacher", is_active=True))
    pg_session.commit()
    own = send(w, "A", free_body(text="Урока нет в моём списке (центр 1)"))
    other = send(w, "A", free_body(text="Урока нет в моём списке (центр 2)"), org="other")
    assert own["id"] != other["id"]
    r = client(w, "A", org="other").post(REMARKS, json=free_body(text="Ещё одно во втором центре"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "REMARK_EXISTS"
    refused(w, "A", free_body(text="Ещё одно в первом центре"), 409, "REMARK_EXISTS")
    pg_session.expire_all()
    assert [x["text"] for x in LessonRemarks(pg_session).owner_list(str(w.other_org.id), w.A.id, MONTH)["items"]] == ["Урока нет в моём списке (центр 2)"]
    assert [x["text"] for x in owner_list(w, w.A)["items"]] == ["Урока нет в моём списке (центр 1)"]


def test_item1_the_check_of_an_open_remark_of_a_lesson_knows_the_centre():
    """By hand: ``_open_exists`` asks with the centre for a lesson as well - the same ids of a group in another centre cannot be seen as «already sent»."""
    import inspect

    assert "org_id" in inspect.signature(LessonRemarks._open_exists).parameters


# ================================================================================================================== 2: no basis - no remark, said honestly
@pytest.mark.payroll_basis_unset
def test_item2_a_centre_without_the_basis_refuses_every_remark_with_the_phrase_of_the_profile(pg_session, clock):
    """By hand: the profile of the teacher in a centre that has not chosen answers 409 ``PAYROLL_BASIS_REQUIRED`` and the phrase; a remark about a lesson, a remark «урока нет в списке» and one about an invented
    lesson the same way (the same detail), nothing is written."""
    w = build_world(pg_session, clock, None)
    asked = client(w, "A").get(PROFILE, params={"month": MONTH})
    assert asked.status_code == 409
    detail = asked.json()["detail"]
    assert detail["code"] == "PAYROLL_BASIS_REQUIRED" and detail["message"] == BASIS_PHRASE
    for body in (free_body(), lesson_body(w.math, "2026-11-04", "lesson-wed"), lesson_body(w.math, "2026-11-04", "no-such-lesson")):
        r = client(w, "A").post(REMARKS, json=body)
        assert (r.status_code, r.json()["detail"]) == (409, detail), r.text
    pg_session.expire_all()
    assert pg_session.query(LessonRemark).filter_by(org_id=w.org.id).count() == 0


def test_item2_the_owner_reads_not_set_up_and_not_the_lesson_is_gone(pg_session, clock, monkeypatch):
    """By hand: a card about a lesson whose month has no basis (the state cannot be made by the roads of the product - the first choice acts for all the time - so the basis is taken away for the READ of the owner
    only): «Сейчас в зарплате: расчёт зарплаты центра не настроен».  Before that, with the basis, the card has the sum of the lesson."""
    from src.auth.payroll_service import PayrollService

    w = build_world(pg_session, clock, "held")
    key = remarkable(profile(w))[0]
    sent = send(w, "A", body_of(key))
    ok = owner_list(w, w.A)["items"][0]
    assert ok["id"] == sent["id"] and ok["now_in_pay"] is not None and ok["now_in_pay"]["text"] != NOT_SET_UP
    monkeypatch.setattr(PayrollService, "basis_at", lambda self, org_id, first, policy=None: None)
    card = owner_list(w, w.A)["items"][0]
    assert card["now_in_pay"] == {"in_pay": None, "text": NOT_SET_UP} and GONE not in card["now_in_pay"]["text"]


def test_item2_a_teacher_without_a_rate_still_writes_when_the_basis_is_chosen(pg_session, clock):
    """By hand: the basis is chosen, teacher ``D`` has no rate and no lesson: his profile is given (no sum), and «урока нет в списке» is accepted, as before."""
    w = build_world(pg_session, clock, "held")
    assert client(w, "D").get(PROFILE, params={"month": MONTH}).status_code == 200
    assert send(w, "D", free_body())["status"] == "open"


def test_item2_the_unused_can_mark_of_a_month_lesson_is_gone():
    import dataclasses

    from src.auth.my_payroll_profile import MonthLesson

    assert "can_mark" not in {f.name for f in dataclasses.fields(MonthLesson)}


# ================================================================================================================== 3: the row of an author with no lesson and no sheet
def test_item3_remark_only_row_is_told_and_the_bulk_actions_make_no_sheet_for_him(pg_session, clock):
    """By hand: A and B are saved; ``D`` writes «урока нет в списке».  The month: D is ``remark_only`` (A, B are not); the rows of A and B and the Excel of the month are the same as before D wrote.  «Рассчитать всех» with
    the ids of ALL the rows of the month (the screen sends the ids of its list): the previews of A and B only - none for D.  A calculation of D ALONE, asked by name, is as before (one preview, nothing saved)."""
    w = build_world(pg_session, clock, "held")
    owner = client(w, "owner")
    assert save_sheet(w, w.A).status_code == 201 and save_sheet(w, w.B).status_code == 201
    before = owner.get(MONTH_URL).json()
    excel_before = owner.get(f"{MONTH_URL}/export.xlsx")
    assert excel_before.status_code == 200
    send(w, "D", free_body())
    after = owner.get(MONTH_URL).json()
    rows = {t["teacher_id"]: t for t in after["teachers"]}
    assert {i: t["remark_only"] for i, t in rows.items()} == {str(w.A.id): False, str(w.B.id): False, str(w.D.id): True}
    assert {t["teacher_id"]: t for t in before["teachers"]} == {i: t for i, t in rows.items() if i != str(w.D.id)}
    assert {k: v for k, v in after.items() if k != "teachers"} == {k: v for k, v in before.items() if k != "teachers"}

    def cells(r):
        return [[c.value for c in row] for row in load_workbook(io.BytesIO(r.content)).active.iter_rows()]

    assert cells(owner.get(f"{MONTH_URL}/export.xlsx")) == cells(excel_before)
    calculated = owner.post(f"{MONTH_URL}/calculate", json={"teacher_ids": list(rows)})
    assert calculated.status_code == 200, calculated.text
    assert {s["teacher_id"] for s in calculated.json()["sheets"]} == {str(w.A.id), str(w.B.id)}
    alone = owner.post(f"{MONTH_URL}/calculate", json={"teacher_ids": [str(w.D.id)]})
    assert alone.status_code == 200 and [s["teacher_id"] for s in alone.json()["sheets"]] == [str(w.D.id)]
    saved = owner.get(f"{API}/org/payroll/sheets", params={"month": MONTH}).json()
    assert {s["teacher_id"] for s in saved} == {str(w.A.id), str(w.B.id)}


def test_item3_calculate_all_and_save_all_leave_the_author_without_lessons_with_no_sheet(pg_session, clock):
    """By hand, the way of the screen: the ids of the rows with no sheet (A, B, D) go to «рассчитать всех»; every preview that comes back is saved.  The sheets of the month are A and B - D has 0; the Excel of the month
    has the lines of A and B and no D."""
    w = build_world(pg_session, clock, "held")
    send(w, "D", free_body())
    owner = client(w, "owner")
    ids = [i for i, t in rows_of_month(w).items() if t["sheet"] is None and not t["advance_only"]]
    assert len(ids) == 3
    previews = owner.post(f"{MONTH_URL}/calculate", json={"teacher_ids": ids}).json()["sheets"]
    assert {s["teacher_id"] for s in previews} == {str(w.A.id), str(w.B.id)}
    for s in previews:
        saved = owner.post(f"{API}/org/payroll/sheets", json={"month": MONTH, "teacher_id": s["teacher_id"], "expected_fingerprint": s["source_fingerprint"], "confirm_open_lessons": True})
        assert saved.status_code == 201, saved.text
    listed = owner.get(f"{API}/org/payroll/sheets", params={"month": MONTH}).json()
    assert {s["teacher_id"] for s in listed} == {str(w.A.id), str(w.B.id)}
    row = rows_of_month(w)[str(w.D.id)]
    assert (row["sheet"], row["remark_only"], row["open_remarks"]) == (None, True, 1)
    text = " ".join(str(c.value) for r in load_workbook(io.BytesIO(owner.get(f"{MONTH_URL}/export.xlsx").content)).active.iter_rows() for c in r)
    assert "Эргашев" in text and "Ли" in text and str(w.D.last_name) not in text


# ================================================================================================================== 4: an error of the database is not «уже отправлено»
def test_item4_only_the_index_of_an_open_remark_is_remark_exists(pg_session, clock, monkeypatch):
    """By hand: (a) the check of the open remark is blinded, the second «урока нет в списке» meets the index ``uq_lesson_remarks_open_no_lesson`` -> ``REMARK_EXISTS``; the same for a lesson (the index of the lesson);
    (b) a text of two letters is let through by a changed rule of the service and meets the CHECK ``ck_lesson_remarks_text`` -> the error of the database goes up (it is NOT «уже отправлено»), the session is usable."""
    w = build_world(pg_session, clock, "held")
    monkeypatch.setattr(LessonRemarks, "_open_exists", lambda self, *a, **k: False)
    service = LessonRemarks(pg_session)
    send(w, "A", free_body())
    with pytest.raises(OpsError) as exc:
        service.create(str(w.org.id), w.A.id, LessonRemarkCreateBody(**free_body(text="Второе без урока")), None)
    assert exc.value.detail["code"] == "REMARK_EXISTS"
    key = remarkable(profile(w))[0]
    send(w, "A", body_of(key))
    with pytest.raises(OpsError) as exc:
        service.create(str(w.org.id), w.A.id, LessonRemarkCreateBody(**body_of(key, text="Второе по уроку")), None)
    assert exc.value.detail["code"] == "REMARK_EXISTS"
    monkeypatch.setattr(lesson_remarks, "TEXT_MIN", 1)
    with pytest.raises(IntegrityError) as raised:
        service.create(str(w.org.id), w.A.id, LessonRemarkCreateBody(**free_body(text="ab", month="2026-10")), None)
    assert "ck_lesson_remarks_text" in str(raised.value.orig)
    assert pg_session.query(LessonRemark).filter_by(org_id=w.org.id).count() == 2                      # the session was rolled back and is usable


# ================================================================================================================== 5: the texts are texts
BAD = ["Строка\x00с нулём", "Нуль в конце\x00", "\x00\x00\x00", "Звонок\x07сигнал", "Escape\x1bкод", "Delete\x7fсимвол", "Перенос\x85строки"]
INVISIBLE = ["​​​", "​‌‍⁠﻿", "   ​   ", "   ", "ㅤㅤㅤ", "⠀⠀⠀", "а​б​ ", "​​аб"]


@pytest.mark.parametrize("text", BAD)
def test_item5_a_control_character_in_the_text_is_422_not_500(pg_session, clock, text):
    w = build_world(pg_session, clock, "held")
    refused(w, "A", free_body(text=text), 422, "REMARK_TEXT_INVALID")
    pg_session.expire_all()
    assert pg_session.query(LessonRemark).filter_by(org_id=w.org.id).count() == 0


@pytest.mark.parametrize("text", INVISIBLE)
def test_item5_a_text_of_invisible_characters_is_not_a_text(pg_session, clock, text):
    """The length is of the VISIBLE characters after the trim: three real letters are a text, two letters among zero-width spaces are not."""
    w = build_world(pg_session, clock, "held")
    refused(w, "A", free_body(text=text), 422, "REMARK_TEXT_INVALID")


def test_item5_visible_letters_with_invisible_ones_around_are_a_text_and_a_line_break_is_allowed(pg_session, clock):
    w = build_world(pg_session, clock, "held")
    assert send(w, "A", free_body(text="​абв​"))["status"] == "open"
    keys = remarkable(profile(w))
    assert send(w, "A", body_of(keys[0], text="Первая строка\nВторая строка\tи табуляция"))["status"] == "open"


@pytest.mark.parametrize("reply", ["Ответ\x00с нулём", "\x00", "Звонок\x07"])
def test_item5_a_control_character_in_the_reply_is_422_and_the_remark_stays_open(pg_session, clock, reply):
    w = build_world(pg_session, clock, "held")
    sent = send(w, "A", free_body())
    r = client(w, "owner").post(f"{OWNER}/{sent['id']}/resolve", json={"reply": reply})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "REMARK_REPLY_INVALID", r.text
    assert owner_list(w, w.A)["items"][0]["status"] == "open"
    assert resolve(w, sent["id"], "Нормальный ответ")["reply"] == "Нормальный ответ"


def test_item5_a_reply_of_invisible_characters_is_no_reply(pg_session, clock):
    w = build_world(pg_session, clock, "held")
    sent = send(w, "A", free_body())
    assert resolve(w, sent["id"], "​​ ")["reply"] is None


# ================================================================================================================== 6: the model is the migration
def test_item6_created_at_has_the_default_of_the_migration():
    default = LessonRemark.__table__.c.created_at.server_default
    assert default is not None and "timezone('utc', now())" in str(default.arg)

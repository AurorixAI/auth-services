"""UZ-P0 (server, no database): what the server decides is decided by a code or by the data, never by the words of a Russian text.

Every place has the same three proofs: a row WITH the mark, an old row WITHOUT it (the former way), and ANOTHER text with the same mark - the decision stays, so the text no longer decides.
The money cases (the cancel of a leaving, a payroll line without a group price, the forgiven line of a recalculation) are in ``test_uz_p0_money_pg.py``.
"""
import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

os.environ.setdefault("SECRET_KEY", "test-secret-key-must-be-at-least-32-chars-ok")
os.environ.setdefault("APP_ENV", "testing")
os.environ.setdefault("DATABASE_URL", "postgresql://algo:algo@localhost:5432/algo_test")

import src.api.internal_router  # noqa: E402,F401  (import order: avoids a pre-existing router cycle)
from src.api import main_v2  # noqa: E402
from src.auth import days_off, leave_recalc, lesson_substitutions as ls, payments_journal_xlsx as jx, payments_statement_texts as st, payroll_engine as engine, payroll_service as ps  # noqa: E402
from src.auth import openings_excel as ox, router as auth_router  # noqa: E402
from src.auth.service import DiagnosticNotFound  # noqa: E402
from src.core import algo_message  # noqa: E402

pytestmark = pytest.mark.time_limit(120)


# ---- С10: the header ---------------------------------------------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("detail, ours", [
    ("Ученик не найден", True),
    ({"code": "X", "message": "Не сохранено"}, True),
    ({"code": "X", "message": "Bad thing"}, False),          # an English text with OUR code: no header
    ("Not Found", False),
    ("No invitation made for this e-mail", False),
    ("refresh_token required", False),
    ([{"type": "value_error", "msg": "Value error, bad e-mail"}], False),
    (None, False),
])
def test_c10_the_mark_is_set_by_the_letters_of_the_text_a_person_reads_not_by_the_code(detail, ours):
    assert algo_message.is_ours(detail) is ours
    assert (algo_message.HEADER in algo_message.with_mark({"Retry-After": "2"}, detail)) is ours
    assert algo_message.with_mark({"Retry-After": "2"}, detail)["Retry-After"] == "2"


@pytest.fixture
def probe_routes():
    """Four routes that refuse with a given text (added to the real application, taken away after)."""
    app = main_v2.app
    before = list(app.router.routes)

    def refuse(detail, status=400):
        def route():
            raise HTTPException(status, detail)
        return route

    app.add_api_route("/uz-p0/ru", refuse("Ученик не найден", 404))
    app.add_api_route("/uz-p0/en", refuse("No invitation made for this e-mail", 404))
    app.add_api_route("/uz-p0/en-code", refuse({"code": "ENGLISH_WITH_CODE", "message": "Something is wrong"}))
    app.add_api_route("/uz-p0/ru-code", refuse({"code": "RUSSIAN_WITH_CODE", "message": "Не сохранено, повторите"}))
    yield
    app.router.routes[:] = before


def test_c10_auth_answers_carry_the_mark_only_for_a_text_with_cyrillic(probe_routes):
    from fastapi.testclient import TestClient

    client = TestClient(main_v2.app)
    seen = {path: client.get(path) for path in ("/uz-p0/ru", "/uz-p0/en", "/uz-p0/en-code", "/uz-p0/ru-code", "/uz-p0/nowhere")}
    assert {p: r.headers.get("x-algo-message") for p, r in seen.items()} == {"/uz-p0/ru": "1", "/uz-p0/en": None, "/uz-p0/en-code": None, "/uz-p0/ru-code": "1", "/uz-p0/nowhere": None}
    assert seen["/uz-p0/ru"].json() == {"detail": "Ученик не найден"}          # the body is the one it always was
    assert seen["/uz-p0/en-code"].json() == {"detail": {"code": "ENGLISH_WITH_CODE", "message": "Something is wrong"}}
    assert seen["/uz-p0/nowhere"].json() == {"detail": "Not Found"}


def test_c10_the_answer_of_the_foreign_origin_guard_and_the_upload_limit_carry_it(probe_routes):
    from fastapi.testclient import TestClient

    client = TestClient(main_v2.app)
    foreign = client.post("/api/v1/auth/login", json={}, headers={"Origin": "https://evil.example"})
    assert foreign.status_code == 403 and foreign.headers.get("x-algo-message") == "1"
    big = client.post("/api/v1/auth/org/import/preview", content=b"x", headers={"Content-Length": str(50 * 1024 * 1024)})
    assert big.status_code == 413 and big.headers.get("x-algo-message") == "1", (big.status_code, big.text[:80])          # the limit answers before the body is read, whoever asks
    no_length = client.post("/api/v1/auth/org/import/preview", content=iter([b"x"]))                                     # a body of no declared length
    assert no_length.status_code == 411 and no_length.headers.get("x-algo-message") == "1", (no_length.status_code, no_length.text[:80])


def test_c10_the_mark_is_readable_from_another_origin():
    cors = next(m for m in main_v2.app.user_middleware if m.cls.__name__ == "CORSMiddleware")
    assert "X-Algo-Message" in cors.kwargs["expose_headers"]


# ---- С2: payroll ---------------------------------------------------------------------------------------------------------------------------------------------------------------------

def line(group_missing, student_price=360_000):
    mark = {"state": engine.COUNTED, "price": 450_000, "date": "2026-11-20", "lesson_id": "b", "group_missing": group_missing, "student_price": student_price}
    return {"marks": [{"state": engine.COUNTED, "price": 450_000, "date": "2026-11-18", "lesson_id": "a", "group_missing": False, "student_price": 450_000}, mark]}


def test_c2_the_flag_is_read_from_the_data_of_the_last_money_lesson_not_from_the_words(monkeypatch):
    base = "group"
    assert ps.group_price_missing(line(True), base) is True and ps.price_student_text(line(True), base) == ps.PRICE_GROUP_MISSING_TEXT
    assert ps.group_price_missing(line(False), base) is False and ps.price_student_text(line(False), base).startswith("ученик платит")
    monkeypatch.setattr(ps, "price_student_text", lambda line, price_base: "Narx belgilanmagan")          # the WHOLE sentence is another text; the flag is the data of the line, it does not look at it
    assert ps.price_student_text(line(True), base) == "Narx belgilanmagan" and ps.group_price_missing(line(True), base) is True
    assert ps.group_price_missing(line(False), base) is False                                                  # and the other way: no flag from a text that happens to be missing
    assert ps.group_price_missing(line(True), "student") is False and ps.group_price_missing({"marks": []}, base) is False        # the other base / no lesson with money


def _fee_row(saved, fresh, status="changed"):
    return {"status": status, "changes": ["other"], "saved": {"monthly_fee": saved}, "fresh": {"monthly_fee": fresh}}


def test_c2_the_change_of_the_price_of_the_month_is_read_from_the_two_values_of_the_row_not_from_the_label(monkeypatch):
    assert engine.fee_changed(_fee_row(300_000, 450_000)) is True and engine.fee_changed(_fee_row(450_000, 450_000)) is False
    assert engine.fee_changed(_fee_row(300_000, 450_000, status="added")) is False and engine.fee_changed({"status": "added", "changes": [], "saved": None, "fresh": {"monthly_fee": 1}}) is False
    monkeypatch.setitem(engine._LABELS, "monthly_fee", "oylik narx")                           # ANOTHER label for the same change
    saved = [{"membership_id": "m1", "line_key": "m1", "fee_overridden": True, "monthly_fee": 300_000, "price_source": "group", "student_name": "A", "group_name": "G"}]
    fresh = [{"membership_id": "m1", "line_key": "m1", "monthly_fee": 450_000, "price_source": "group", "student_name": "A", "group_name": "G"}]
    rows = engine.diff_lines(saved, fresh)
    assert rows[0]["changes"] == ["oylik narx"]
    assert ps.PayrollService._note_dropped_fees(rows, saved, fresh) is True and rows[0]["changes"][-1].startswith("цена из «Цен групп» вместо ручной")


# ---- С3: texts of files and of the statement ---------------------------------------------------------------------------------------------------------------------------------------

def _history(reason, default):
    return SimpleNamespace(replaced_at=None, amount=400_000, receipt_no=9, method_label="Карта", replaced_by_name=None, reason=reason, reason_is_default=default)


def _journal_row(history):
    return SimpleNamespace(status="active", allocation_text=None, history=history)


def test_c3_the_default_reason_of_a_correction_is_hidden_by_the_mark_the_ledger_read_not_by_the_words():
    shown = jx.details_text(_journal_row([_history("Сумма не та", False)]))
    assert "причина: Сумма не та" in shown
    assert "причина" not in jx.details_text(_journal_row([_history("Xato kiritilgan", True)]))          # another text, the mark says «no reason was typed»
    assert "причина: Исправлено" in jx.details_text(_journal_row([_history("Исправлено", False)]))     # the word alone decides nothing now


def test_c3_the_balance_is_the_last_tile_of_the_statement_whatever_it_is_called(monkeypatch):
    summary = SimpleNamespace()
    monkeypatch.setattr(st, "total_lines", lambda s: [("Jami", 1_200_000), ("To'langan", 1_100_000), ("Qoldiq", "Qarz 100 000")])
    assert st.totals_line(summary) == "Jami 1\u00a0200\u00a0000 · To'langan 1\u00a0100\u00a0000 · Qoldiq: Qarz 100 000"


def test_c3_the_blue_row_of_the_openings_file_is_found_by_the_words_of_the_set_and_by_the_empty_ids(monkeypatch):
    def record(last, membership=None, student=None):
        return {"last": ox._Cell(last, False), "membership": ox._Cell(membership, False), "student": ox._Cell(student, False)}

    assert ox._is_total_row(record("Итого")) is True and ox._is_total_row(record("итого")) is True
    assert ox._is_total_row(record("Итого", membership="m")) is False and ox._is_total_row(record("Иванов")) is False
    monkeypatch.setattr(ox, "TOTAL_LABELS", frozenset({"итого", "jami"}))                                # a second language is one more word in the set
    assert ox._is_total_row(record("Jami")) is True


# ---- С4: substitutions -------------------------------------------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("origin, trigger, event, code", [
    ("system", None, {"removedTeacherId": "t1", "cause": "role_changed"}, "substitute_left"),
    ("system", None, {"removedTeacherId": "t1"}, "substitute_left"),
    ("system", None, {"dayOffId": "d1"}, "day_off_voided"),
    ("system", None, {"previousRequestId": "p"}, "other"),        # an event that names neither of the two causes
    ("system", None, None, None),                                 # an old record without the event: nothing is known, no code (not «other»)
    ("system", None, {}, None),
    ("system", "manager_assign", {"removedTeacherId": "t1"}, None),       # decided at once: nothing waits
    ("teacher", None, None, None),
])
def test_c4_the_reason_of_a_reopened_request_is_a_code_from_its_event(origin, trigger, event, code):
    assert ls.outcome_code_of(origin, trigger, event) == code


def test_c4_the_text_of_the_comment_does_not_decide_it():
    """The function receives no comment at all (the signature is the proof), and the answer of the real list - a reopened record with its Russian sentence - carries the code of the EVENT
    (``test_p157_privacy_pg::test_a2_...``: ``outcomeCode`` is ``substitute_left`` next to a comment that says «больше не ведёт уроки»)."""
    import inspect

    assert list(inspect.signature(ls.outcome_code_of).parameters) == ["origin", "trigger", "reopened"]
    assert ls.outcome_code_of("system", None, {"dayOffId": "d"}) == "day_off_voided" and ls.outcome_code_of("system", None, {"removedTeacherId": "t"}) == "substitute_left"


def test_c4_the_teacher_text_of_a_handed_over_group_is_the_only_closed_text_that_begins_with_the_prefix():
    handed = SimpleNamespace(closed_reason="GROUP_TEACHER_CHANGED")
    assert ls._closed_text_has_lead(handed, "teacher-id") is True and ls._closed_text_has_lead(handed, ls.MANAGER) is False
    assert not any(text.startswith("Запрос закрыт") for text in ls.CLOSED_REASON_TEXT.values())
    assert ls._closed_text_has_lead(SimpleNamespace(closed_reason="LESSON_CANCELLED"), "teacher-id") is False


def test_c4_the_name_of_the_day_off_of_an_old_event_is_read_in_one_place():
    assert ls._legacy_day_off_name("Выходной «Навруз»: урок отменён") == "Навруз" and ls._legacy_day_off_name("Другое") is None and ls._legacy_day_off_name(None) is None


# ---- С5: the code of the refusal -------------------------------------------------------------------------------------------------------------------------------------------------------

class _Refuses:
    def __init__(self, text, error=ValueError):
        self.text, self.error = text, error

    def confirm_diagnostic(self, code):
        raise self.error(self.text)


def _confirm(monkeypatch, text, exists, error=DiagnosticNotFound):
    misses = []
    monkeypatch.setattr(auth_router, "_guard_diagnostic_code_lookup", lambda request: "bucket")
    monkeypatch.setattr(auth_router, "_count_diagnostic_code_miss", lambda bucket: misses.append(bucket))
    monkeypatch.setattr(auth_router, "_diagnostic_invite_exists", lambda db, code: exists)
    monkeypatch.setattr(auth_router, "_svc", lambda db: _Refuses(text, error))
    with pytest.raises(HTTPException) as caught:
        auth_router.confirm_diagnostic("CODE", request=None, db=None)
    assert caught.value.status_code == 400 and caught.value.detail == text
    return misses


@pytest.mark.parametrize("text", ["Диагностика не найдена или уже начата", "Kod topilmadi", "any other words"])
def test_c5_a_code_that_exists_nowhere_is_a_guess_whatever_the_refusal_says(monkeypatch, text):
    assert _confirm(monkeypatch, text, exists=False) == ["bucket"]


def test_c5_a_refusal_that_is_not_the_not_found_class_is_never_a_guess_and_asks_nothing_more(monkeypatch):
    """The driver's refusal of a code with a NUL byte is a plain ``ValueError``: no second question to the database inside the handler (it would fail again), no count."""
    monkeypatch.setattr(auth_router, "_diagnostic_invite_exists", lambda db, code: (_ for _ in ()).throw(AssertionError("asked")))
    monkeypatch.setattr(auth_router, "_guard_diagnostic_code_lookup", lambda request: "bucket")
    monkeypatch.setattr(auth_router, "_svc", lambda db: _Refuses("A string literal cannot contain NUL (0x00) characters.", ValueError))
    with pytest.raises(HTTPException) as caught:
        auth_router.confirm_diagnostic("CODE", request=None, db=None)
    assert caught.value.status_code == 400


@pytest.mark.parametrize("text", ["Диагностика не найдена или уже начата", "Ссылка на диагностику истекла"])
def test_c5_a_code_that_exists_is_a_state_a_student_can_meet_not_a_guess(monkeypatch, text):
    assert _confirm(monkeypatch, text, exists=True) == []


def test_c5_the_status_of_the_attendance_of_a_student_follows_the_class_of_the_refusal(monkeypatch):
    from src.auth.student_archive import StudentNotFound

    class Svc:
        def __init__(self, error):
            self.error = error

        def get_student_attendance_summary(self, org_id, student_id, month=None):
            raise self.error

    def call(error):
        monkeypatch.setattr(auth_router, "_svc", lambda db: Svc(error))
        with pytest.raises(HTTPException) as caught:
            auth_router.get_student_attendance_summary("s", None, {"org_id": "o"}, None)
        return caught.value.status_code, caught.value.detail

    assert call(StudentNotFound("Ученик не найден")) == (404, "Ученик не найден")
    assert call(StudentNotFound("O'quvchi topilmadi")) == (404, "O'quvchi topilmadi")          # ANOTHER text, the same class
    assert call(ValueError("Ученик не найден")) == (400, "Ученик не найден")                    # the same words, not the class: no longer 404


# ---- С6: the day off ------------------------------------------------------------------------------------------------------------------------------------------------------------------

def test_c6_the_refusal_exam_service_did_not_answer_is_one_object_not_a_phrase():
    group, occurrence = SimpleNamespace(id="g", name="Г"), {"id": "l", "occurrenceDate": "2026-11-20", "startTime": "15:00", "endTime": "16:30"}
    assert days_off.DaysOffService._item(group, occurrence, days_off.EXAM_DOWN)._exam_down is True
    assert days_off.DaysOffService._item(group, occurrence, str(days_off.EXAM_DOWN))._exam_down is False          # the same words from another source: an ordinary refusal
    assert days_off.DaysOffService._item(group, occurrence, "Урок уже начат")._exam_down is False
    assert days_off.DaysOffService._item(group, occurrence)._exam_down is False
    assert "_exam_down" not in days_off.DaysOffService._item(group, occurrence, days_off.EXAM_DOWN).model_dump()      # not in the answer


# ---- С8: the letter ---------------------------------------------------------------------------------------------------------------------------------------------------------------------

def test_c8_the_row_of_the_moment_is_there_when_the_moment_is_and_is_not_when_it_is_not():
    from datetime import datetime

    from src.mail import render

    request = {"contact_name": "Иван", "centre_name": "Центр", "city": "Ташкент"}
    without = render._prepare("new_application", {"request": {**request, "created_at": None}}, "ru")
    with_moment = render._prepare("new_application", {"request": {**request, "created_at": datetime(2026, 10, 25, 9, 30)}}, "ru")
    assert "Получена" not in [row[0] for row in without["rows"]]
    assert ("Получена", "25 октября, 14:30 (Ташкент)", "plain") in with_moment["rows"]


# ---- С9: the recalculation ----------------------------------------------------------------------------------------------------------------------------------------------------------

def test_c9_every_line_of_the_recalculation_carries_its_kind():
    from pydantic import ValidationError

    from src.auth.payments_schemas import RecalcLineOut

    forgiven = leave_recalc.wording(leave_recalc.RecalcItem("forgiven", "Прощено", 600_000, 415_000))
    charge = leave_recalc.wording(leave_recalc.RecalcItem("charge", "Ноябрь", 600_000, 415_000, "пересчёт по день ухода"))
    ahead = leave_recalc.wording(leave_recalc.RecalcItem("ahead", "Декабрь", None, 300_000))
    assert [x["kind"] for x in (charge, ahead, forgiven)] == ["charge", "ahead", "forgiven"]
    assert [RecalcLineOut(**x).model_dump(mode="json")["kind"] for x in (charge, ahead, forgiven)] == ["charge", "ahead", "forgiven"]
    assert set(RecalcLineOut(**charge).model_dump(mode="json")) == {"label", "before", "after", "basis_text", "text", "done", "kind"}          # the old fields are the old ones
    assert RecalcLineOut.model_json_schema(mode="serialization")["required"].count("kind") == 1                                                # in the contract: always there
    with pytest.raises(ValidationError):
        RecalcLineOut(**{k: v for k, v in charge.items() if k != "kind"})                                                                        # a line with no kind is not an answer


# ---- the 422 of FastAPI: which row is ours; the 422 of the new routes carries the mark of ours ---------------------------------------------------------------------------------------

def _validation_app():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from pydantic import BaseModel, field_validator

    from src.auth import platform_errors
    from src.auth.schemas import _password_without_nul

    class Body(BaseModel):
        n: int
        ours_ru: str = "ok"
        ours_en: str = "ok"
        password: str = "Abcdefg1"

        @field_validator("ours_ru")
        @classmethod
        def _ru(cls, v):
            if v != "ok":
                raise ValueError("Укажите число побольше")
            return v

        @field_validator("ours_en")
        @classmethod
        def _en(cls, v):
            if v != "ok":
                raise ValueError("Invalid email format")
            return v

        @field_validator("password")
        @classmethod
        def _pw(cls, v):
            return _password_without_nul(v)

    app = FastAPI()
    platform_errors.register(app)
    @app.post("/api/v1/auth/old")
    def old(body: Body):
        return {}

    @app.post("/api/v1/platform/new")
    def new(body: Body):
        return {}

    return TestClient(app)


def test_the_standard_422_marks_the_rows_we_wrote_and_changes_nothing_else():
    client = _validation_app()
    r = client.post("/api/v1/auth/old", json={"ours_ru": "x", "ours_en": "x", "password": "short"})     # n is missing
    assert r.status_code == 422 and "x-algo-message" not in {k.lower() for k in r.headers}                # the standard answer has no header: it may hold English texts
    rows = {row["loc"][-1]: row for row in r.json()["detail"]}
    assert rows["ours_ru"]["ours"] is True and rows["password"]["ours"] is True                            # our check, our Russian text (the password rule is a custom error of ours)
    assert "ours" not in rows["ours_en"] and "ours" not in rows["n"]                                      # an English text of ours, and the framework's own «Field required»
    assert {"type", "loc", "msg", "input"} <= set(rows["n"]) and rows["n"]["type"] == "missing"            # the form of a row is the one of FastAPI
    assert set(r.json()) == {"detail"}


def test_our_422_of_the_new_routes_has_the_header_and_the_form_it_had():
    r = _validation_app().post("/api/v1/platform/new", json={"ours_ru": "x"})
    assert r.status_code == 422 and r.headers["x-algo-message"] == "1"
    assert r.json()["code"] == "validation_error" and r.json()["fields"] == {"n": "Обязательное поле", "ours_ru": "Некорректное значение"}

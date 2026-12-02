"""REGIME-PREVIEW правка 3, А5: the ONE classifier of the state of a lesson (``lesson_state``) that the profile of the payroll of a teacher and the window of the change of the way of paying both use; and the words of an advance of a package payer."""
from types import SimpleNamespace
from uuid import uuid4

from src.auth import lesson_state as st
from src.auth import regime_preview as rp
from src.auth.cancellation_kind import KIND_WORDS, UNCONFIRMED


def row(status, **kw):
    return SimpleNamespace(status=status, day_off_id=kw.get("day_off_id"), cancellation_kind=kw.get("kind"), marked_by=kw.get("marked_by"), cancellation_reason=kw.get("reason"))


def test_the_state_of_a_lesson_is_cancelled_completed_or_open():
    assert st.of_row(None) == st.OPEN and st.of_row(row("in_progress")) == st.OPEN and st.of_row(row("scheduled")) == st.OPEN
    assert st.of_row(row("completed")) == st.COMPLETED and st.of_row(row("cancelled")) == st.CANCELLED
    assert st.open_code(False) == (st.UNMARKED, "Без отметки") and st.open_code(True) == (st.IN_PROGRESS, "Урок начат и не закрыт")


def test_the_words_of_a_cancelled_lesson_are_the_ones_of_the_profile_of_a_teacher():
    me, key = uuid4(), ("g", "2026-12-04", "fri")
    assert st.cancelled(row("cancelled", kind="centre"), key, me, {}, set()) == (st.CANCELLED_CENTRE, f"Отменён: {KIND_WORDS['centre']}", None)
    assert st.cancelled(row("cancelled", kind="holiday"), key, me, {}, set()) == (st.CANCELLED_HOLIDAY, f"Отменён: {KIND_WORDS['holiday']}", None)
    assert st.cancelled(row("cancelled"), key, me, {}, set()) == (st.CANCELLED_CENTRE, "Отменён", None)
    assert st.cancelled(row("cancelled"), key, me, {key: "2026-12-09"}, set()) == (st.MOVED, "Перенесён на 09.12", None)
    code, text, nxt = st.cancelled(row("cancelled", kind=UNCONFIRMED, marked_by=me, reason="болею"), key, me, {}, set())
    assert (code, text, nxt) == (st.CANCEL_PENDING, "Отменён: болею", st.NEXT_PENDING)
    assert st.cancelled(row("cancelled", marked_by=uuid4(), reason="чужое"), key, me, {}, {key})[1] == "Отменён"          # the reason is told only when the TEACHER wrote it


def test_the_words_of_an_advance_of_a_package_payer():
    nb = " "
    fact = rp._Fact("m", "s", "Имя", "g", "Группа", advance_before=500_000, advance_after=100_000, debt_after=0)
    assert rp._advance_words(fact) == f"оплата пакета 500{nb}000{nb}сум — в счёт нового способа, остаток 100{nb}000{nb}сум"
    fact.advance_after, fact.debt_after = 0, 50_000
    assert rp._advance_words(fact) == f"оплата пакета 500{nb}000{nb}сум — в счёт нового способа, долг 50{nb}000{nb}сум"
    fact.debt_after = 0
    assert rp._advance_words(fact) == f"оплата пакета 500{nb}000{nb}сум — в счёт нового способа, остатка нет"

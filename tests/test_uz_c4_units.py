"""UZ-С4 (no database): the sentences that the screens used to cut by their Russian words are built from the SAME parts as their codes / fields, so the two cannot drift apart."""
import datetime as dt

import pytest

from src.auth import billing_start as bs
from src.auth import my_payroll as mp
from src.auth import ops_rules
from src.auth import stored_texts as st
from src.auth.attendance_excuses import ExcuseReasonRequired, REASON_REQUIRED_MESSAGE, _clean_reason
from src.auth.student_archive import ArchiveConflict, ArchiveError, StudentNotFound


def test_the_question_of_nobody_came_is_the_message_without_its_title():
    assert ops_rules.NOBODY_CAME_QUESTION.startswith("Если завершить, урок будет считаться проведённым")
    assert ops_rules.ERROR_CATALOGUE["NOBODY_CAME"][1] in ("Никто не пришёл. " + ops_rules.NOBODY_CAME_QUESTION, "Никто не пришёл. " + ops_rules.NOBODY_CAME_QUESTION.split(". Если урока не было")[0])


def test_the_line_of_a_month_that_is_not_saved_is_the_text_without_its_lead():
    assert mp.PRELIMINARY_TEXT == "Предварительно: " + mp.PRELIMINARY_LINE[0].lower() + mp.PRELIMINARY_LINE[1:]


@pytest.mark.parametrize("today,first,start,chosen", [
    (dt.date(2026, 11, 4), dt.date(2026, 11, 4), None, dt.date(2026, 11, 4)),         # the lesson is today
    (dt.date(2026, 11, 4), dt.date(2026, 11, 6), None, dt.date(2026, 11, 6)),         # the nearest lesson
    (dt.date(2026, 11, 4), None, dt.date(2026, 11, 20), dt.date(2026, 11, 20)),       # the accounting begins later
    (dt.date(2026, 11, 4), None, None, dt.date(2026, 11, 4)),                         # no lesson soon
])
def test_the_sentence_of_the_default_day_is_its_lead_and_its_reason(today, first, start, chosen):
    info = {"today": today, "first_lesson": first, "default_pay_from": chosen}
    assert bs.default_text(info, start) == f"Оплата с {chosen.strftime('%d.%m.%Y')} — {bs.default_reason(info, start)}"
    assert bs.default_reason(info, start) in (bs.REASON_TODAY, bs.REASON_NEXT, bs.REASON_START, bs.REASON_NO_LESSONS)


@pytest.mark.parametrize("explicit,first,sentence", [(True, dt.date(2026, 11, 6), "Оплата считается с 06.11.2026: {r}"), (False, dt.date(2026, 11, 6), "Оплата считается с 06.11.2026 — {r}"),
                                                    (False, None, "Оплата считается с 06.11.2026: {r}")])
def test_the_sentence_of_the_answer_is_its_lead_and_its_reason(explicit, first, sentence):
    assert bs.text_of(dt.date(2026, 11, 6), dt.date(2026, 11, 4), explicit, first) == sentence.format(r=bs.reason_of(explicit, first))


def test_a_missing_excuse_reason_has_a_code_and_a_wrong_length_has_none():
    with pytest.raises(ExcuseReasonRequired) as e:
        _clean_reason("  ")
    assert isinstance(e.value, ValueError) and e.value.code == "EXCUSE_REASON_REQUIRED" and str(e.value) == REASON_REQUIRED_MESSAGE
    with pytest.raises(ValueError) as e2:
        _clean_reason("x")
    assert not isinstance(e2.value, ExcuseReasonRequired)


def test_the_two_conflicts_of_the_archive_have_codes_every_other_refusal_stays_a_plain_sentence():
    a = ArchiveConflict("Ученик уже в архиве", code="STUDENT_ALREADY_ARCHIVED")
    assert a.detail == {"code": "STUDENT_ALREADY_ARCHIVED", "message": "Ученик уже в архиве"} and a.http_status == 409
    assert ArchiveConflict("Идёт урок").detail == "Идёт урок" and StudentNotFound("нет").detail == "нет" and isinstance(a, ArchiveError)


def test_the_money_access_refusal_has_its_code_everywhere_it_is_written():
    from src.auth.logica_errors import LEAVE
    from src.auth.payments_service import MoneyAccessDenied

    assert ops_rules.MONEY_ACCESS_DENIED == "MONEY_ACCESS_DENIED" and MoneyAccessDenied("x").detail == {"code": "MONEY_ACCESS_DENIED", "message": "x"} and MoneyAccessDenied.status_code == 403
    assert (403, "MONEY_ACCESS_DENIED", "Нет доступа к оплатам") in LEAVE


def test_the_line_of_the_journal_of_the_rules_is_one_function():
    assert st.moved_reason_of(None) is None
    from src.auth.centre_policy import change_text

    assert change_text("Правило", "да", "нет") == "Правило: да → нет"

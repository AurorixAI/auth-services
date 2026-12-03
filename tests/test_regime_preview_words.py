"""The header of the preview «Смена коснётся N …» governs the genitive (1 ученика, 2–4 учеников)."""
import pytest

from src.auth import regime_preview as rp

pytestmark = pytest.mark.time_limit(30)

CASES = [(1, "1 ученика"), (2, "2 учеников"), (3, "3 учеников"), (4, "4 учеников"), (5, "5 учеников"), (11, "11 учеников"), (21, "21 ученика"), (22, "22 учеников"), (25, "25 учеников"), (101, "101 ученика")]


@pytest.mark.parametrize("n,words", CASES)
def test_students_after_touch_is_genitive(n, words):
    assert f"{n} {rp._students_after_touch(n)}" == words


def test_the_words_of_an_advance_of_a_package_payer():
    nb = "\u00a0"
    fact = rp._Fact("m", "s", "Имя", "g", "Группа", advance_before=500_000, advance_after=100_000, debt_after=0)
    assert rp._advance_words(fact) == f"оплата пакета 500{nb}000{nb}сум — в счёт нового способа, остаток 100{nb}000{nb}сум"
    fact.advance_after, fact.debt_after = 0, 50_000
    assert rp._advance_words(fact) == f"оплата пакета 500{nb}000{nb}сум — в счёт нового способа, долг 50{nb}000{nb}сум"
    fact.debt_after = 0
    assert rp._advance_words(fact) == f"оплата пакета 500{nb}000{nb}сум — в счёт нового способа, остатка нет"


def test_a_sentence_that_depends_on_a_mark_is_told_with_its_condition():
    from datetime import date

    nb = "\u00a0"
    fact = rp._Fact("m", "s", "Имя", "g", "Группа", advance_before=500_000, advance_after=100_000, debt_after=0, depends_on_marks=True, unmarked=(date(2026, 12, 4),))
    assert rp._advance_words(fact) == f"если урок 04.12 не отметят: оплата пакета 500{nb}000{nb}сум — в счёт нового способа, остаток 100{nb}000{nb}сум"
    fact.unmarked = (date(2026, 12, 4), date(2026, 12, 7), date(2026, 12, 9))
    assert rp._advance_words(fact).startswith("если уроки 04.12–09.12 не отметят: оплата пакета ")
    fact.depends_on_marks = False
    assert rp._advance_words(fact).startswith("оплата пакета ")          # the lessons that wait are told only when the line depends on them


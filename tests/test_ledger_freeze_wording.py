"""LEDGER-FREEZE, тексты 09.12 (сервер): the words of the server without a database - the line of the card of a series (T2), the line of the day of the block (T1), the details of the window of leaving (T3), the hint of the unit (T5)."""
from datetime import date, datetime

import pytest

from src.auth import leave_effects as le
from src.auth import payroll_engine as engine
from src.auth.my_payroll_profile import MyPayrollProfile
from src.auth.series_decisions import HEADLINE, card_line, day_line, students_dative, students_word

NB = " "
D = date


@pytest.mark.parametrize("count, word", [(1, "ученику"), (2, "ученикам"), (6, "ученикам"), (11, "ученикам"), (21, "ученику"), (111, "ученикам"), (101, "ученику")])
def test_t2_the_line_of_the_card_counts_the_students_in_the_dative(count, word):
    # hand: 1 / 21 / 101 -> «ученику», all the rest (11, 111 included) -> «ученикам»
    assert students_dative(count) == f"{count}{NB}{word}"
    assert card_line("Рахимова Д.", datetime(2026, 11, 14, 9, 0), count) == f"Автор: Рахимова Д., 14.11 · {count}{NB}{word} месяц уже начислен"


def test_t2_the_card_without_students_or_without_an_author():
    at = datetime(2026, 11, 14, 9, 0)
    assert card_line("Рахимова Д.", at, 0) == "Автор: Рахимова Д., 14.11"                     # no student: the author and the date only
    assert card_line(None, at, 6) == f"6{NB}ученикам месяц уже начислен"                       # no author: the second part only
    assert card_line(None, at, 0) is None                                                       # neither: null
    assert card_line("Рахимова Д.", None, 1) == f"Автор: Рахимова Д. · 1{NB}ученику месяц уже начислен"


@pytest.mark.parametrize("count, word", [(1, "ученик"), (2, "ученика"), (4, "ученика"), (5, "учеников"), (6, "учеников"), (11, "учеников"), (21, "ученик")])
def test_t1_the_day_line(count, word):
    dates = [D(2026, 11, 18), D(2026, 11, 25)]
    assert students_word(count) == f"{count}{NB}{word}"
    assert day_line(dates, count, True) == f"ср 18.11, ср 25.11{NB}— {count}{NB}{word}"
    assert day_line(dates, count, False) == f"{count}{NB}{word}{NB}— даты у них разные"
    assert HEADLINE == "Этим ученикам месяц уже начислен — новые уроки в него не вошли"


def snap(**kw):
    base = dict(membership_id="m", group_id="g", group_name="5А", debt=120_000, named_debt=120_000)
    base.update(kw)
    return le.Snap(**base)


def test_t3_the_words_of_the_debt_state_for_the_money_role_only():
    s = snap(price=(300_000, D(2026, 9, 1), "договорённость"), scheduled=[(D(2026, 12, 1), 250_000, None)], pauses=[(D(2026, 11, 12), D(2026, 11, 19))])
    words = le.unpaid_words(s, True, "leave")
    assert words == {"debtLine": f"Останется долг 120{NB}000{NB}сум", "keepLabel": "Оставить долг", "keepHint": "оплатить можно и после ухода", "forgiveLabel": f"Простить 120{NB}000{NB}сум"}
    assert le.detail_lines(s, True) == [f"Индивидуальная цена 300{NB}000{NB}сум", f"Цена с 01.12 — 250{NB}000{NB}сум", "Пауза 12.11–19.11"]
    # a role without the right: nothing about the sum, the same facts as words
    assert le.unpaid_words(s, False, "leave") == {"debtLine": None, "keepLabel": None, "keepHint": None, "forgiveLabel": None}
    assert le.detail_lines(s, False) == ["Индивидуальная цена", "Цена с 01.12 — новая индивидуальная цена", "Пауза 12.11–19.11"]


def test_t3_neighbour_states_have_no_words_of_a_debt_but_keep_the_details():
    advance = snap(debt=0, named_debt=0, advance=135_000, price=(300_000, None, None))
    assert le.unpaid_words(advance, True, "leave")["debtLine"] is None and le.detail_lines(advance, True) == [f"Индивидуальная цена 300{NB}000{NB}сум"]
    plain = snap(debt=0, named_debt=0)
    assert le.unpaid_words(plain, True, "leave")["forgiveLabel"] is None and le.detail_lines(plain, True) == []          # nothing to show: an empty list
    back = snap(scheduled=[(D(2026, 12, 1), None, None)])
    assert le.detail_lines(back, True) == ["Цена с 01.12 — как у группы"]
    part = snap(debt=150_000, named_debt=100_000, named_due=50_000, due_until=D(2026, 12, 5))                   # a part stays «к оплате»: the label is not «долг»
    w = le.unpaid_words(part, True, "leave")
    assert w["keepLabel"] == "Оставить как есть" and w["debtLine"].startswith(f"Останется долг 100{NB}000{NB}сум. Останется к оплате 50{NB}000{NB}сум до 05.12") and w["forgiveLabel"] == f"Простить 150{NB}000{NB}сум"


def marks(n):
    return [{"state": engine.COUNTED, "divisor": n}]


@pytest.mark.parametrize("package, base, n, text", [
    (False, "group", 12, f"Цена группы за месяц ÷ 12{NB}уроков × ваш процент"),
    (False, "student", 12, f"Цена ученика за месяц ÷ 12{NB}уроков × ваш процент"),
    (True, "group", 8, f"Цена пакета ÷ 8{NB}уроков × ваш процент"),
    (True, "student", 8, f"Цена пакета ученика ÷ 8{NB}уроков × ваш процент"),
    (True, "group", 1, f"Цена пакета ÷ 1{NB}урок × ваш процент"),
])
def test_t5_the_hint_of_the_unit_by_the_way_of_the_centre(package, base, n, text):
    assert MyPayrollProfile._unit_hint([{"marks": marks(n)}], 12, base, package) == text


def test_t5_a_package_hint_with_different_sizes_says_so():
    lines = [{"marks": marks(8)}, {"marks": marks(12)}]
    assert MyPayrollProfile._unit_hint(lines, 12, "group", True) == "Цена пакета ÷ число уроков в пакете × ваш процент"

"""UZ-С2 part B, second half: the rows of the tables that the dictionary did not give in the words of the table (twins), the import review, the refusals of the start of the lessons.
Expected Uzbek text of a row is written by hand from ``artifacts/uz-translate/server/edit/twins_s2.md`` (the rows are named); a text the table does not have is marked «own».
The OLD builders are copied here verbatim (the code of 8e4c73bf) as the reference of «the old build = the new build» on every branch."""
import datetime as dt
import pathlib

import pytest

from tests.test_uz_c1_core import entry, uz  # noqa: F401  (fixture)
from tests.test_uz_c2_work import both, both_with, load  # noqa: F401

pytestmark = pytest.mark.time_limit(240)
NB = "\u00a0"
D = dt.date
SRC = pathlib.Path(__file__).resolve().parent.parent / "src"


# ------------------------------------------------------------------------------------------------------------------------------ openings_excel (rows 56-57)


def old_duplicate(rows):
    return "Ученик встречается в файле дважды (строки " + " и ".join(str(x) for x in rows) + "): ни одна не применена"


@pytest.mark.parametrize("rows, uzt", [
    ([5, 9], "Oʻquvchi faylda ikki marta uchraydi (5- va 9-qatorlar): hech biri qoʻllanmadi"),                                   # row 56
    ([5, 9, 12], "Oʻquvchi faylda bir necha marta uchraydi (5-, 9- va 12-qatorlar): hech biri qoʻllanmadi"),                      # row 57
    ([2, 3, 4, 40], "Oʻquvchi faylda bir necha marta uchraydi (2-, 3-, 4- va 40-qatorlar): hech biri qoʻllanmadi"),
])
def test_rows_56_57_one_student_in_two_or_more_rows(uz, rows, uzt):
    ox = load(uz, "auth/openings_excel.py")
    ru, got = both(uz, ox.duplicate_text, rows)
    assert ru == old_duplicate(rows)                                                                                           # the old build = the new build
    assert ru.startswith("Ученик встречается в файле дважды (строки ") and got == uzt


# ------------------------------------------------------------------------------------------------------------------------------ payroll_price_base (rows 137, 141-142)


def old_cancel(pb, pending_from):
    return f"Смена с {pb._day_words(pending_from)} отменится."


def old_example(pb, first, before, after):
    sum_ = f"{NB}сум"
    more = "больше" if after > before else "меньше"
    return (f"{pb.example_lead(first)}: зарплата {pb.tx.num(after)} вместо {pb.tx.num(before)}{sum_}, на {pb.tx.num(abs(after - before))} {more}.")


def test_row_137_the_waiting_change_is_cancelled(uz):
    pb = load(uz, "auth/payroll_price_base.py")
    for start in (D(2027, 1, 1), D(2026, 12, 1), D(2026, 3, 1)):
        assert pb.cancel_text(start) == old_cancel(pb, start)
    assert both(uz, pb.cancel_text, D(2027, 1, 1)) == (f"Смена с 1{NB}января отменится.", "1-yanvardagi oʻzgarish bekor qilinadi.")          # row 137
    assert both(uz, pb.cancel_text, D(2026, 12, 1))[1] == "1-dekabrdagi oʻzgarish bekor qilinadi."


@pytest.mark.parametrize("first, before, after, ru, uzt", [
    (D(2026, 11, 1), 4_125_000, 4_440_000, f"Пример за ноябрь по текущим данным: зарплата 4{NB}440{NB}000 вместо 4{NB}125{NB}000{NB}сум, на 315{NB}000 больше.",
     f"Misol (joriy maʼlumotlar boʻyicha), noyabr: jami oylik 4{NB}125{NB}000{NB}soʻm oʻrniga 4{NB}440{NB}000{NB}soʻm boʻlar edi — 315{NB}000{NB}soʻm koʻp."),          # row 141
    (D(2026, 11, 1), 4_440_000, 4_125_000, f"Пример за ноябрь по текущим данным: зарплата 4{NB}125{NB}000 вместо 4{NB}440{NB}000{NB}сум, на 315{NB}000 меньше.",
     f"Misol (joriy maʼlumotlar boʻyicha), noyabr: jami oylik 4{NB}440{NB}000{NB}soʻm oʻrniga 4{NB}125{NB}000{NB}soʻm boʻlar edi — 315{NB}000{NB}soʻm kam."),          # row 142
    (D(2027, 3, 1), 1, 2, f"Пример за март по текущим данным: зарплата 2 вместо 1{NB}сум, на 1 больше.", f"Misol (joriy maʼlumotlar boʻyicha), mart: jami oylik 1{NB}soʻm oʻrniga 2{NB}soʻm boʻlar edi — 1{NB}soʻm koʻp."),
])
def test_rows_141_142_the_example_of_the_change(uz, first, before, after, ru, uzt):
    pb = load(uz, "auth/payroll_price_base.py")
    assert pb.example_text(first, before, after) == old_example(pb, first, before, after) == ru
    assert both(uz, pb.example_text, first, before, after) == (ru, uzt)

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


# ------------------------------------------------------------------------------------------------------------------------------ payroll_engine: the warnings of a line (rows 81-83)


def old_warnings(percent, fee, no_price, pending_excused, unpaid_due, include_unpaid):
    """The OLD block of ``compute_line`` of 8e4c73bf, verbatim (codes and texts)."""
    out = []
    if percent is None:
        out.append(("PERCENT_REQUIRED", "Не указан процент преподавателя"))
    if fee is None or no_price:
        out.append(("NO_FEE", "Не задана цена в месяц"))
    if pending_excused:
        out.append(("EXCUSE_PENDING", f"Уважительных пропусков ожидает подтверждения: {pending_excused}"))
    if unpaid_due:
        tail = " (включены в расчёт)" if include_unpaid else ""
        out.append(("UNPAID_LESSONS", f"Не оплачено уроков: {unpaid_due}{tail}"))
    return out


@pytest.mark.parametrize("code, n, unpaid, include, uzt", [
    ("PERCENT_REQUIRED", 0, 0, False, "Oʻqituvchining foizi koʻrsatilmagan"),
    ("NO_FEE", 0, 0, False, "Bir oylik narx belgilanmagan"),
    ("EXCUSE_PENDING", 2, 0, False, "Tasdiqlanishini kutayotgan uzrli qoldirilgan darslar: 2"),                                  # row 81
    ("EXCUSE_PENDING", 1, 0, False, "Tasdiqlanishini kutayotgan uzrli qoldirilgan darslar: 1"),
    ("UNPAID_LESSONS", 0, 3, False, "Oʻquvchi toʻlamagan darslar: 3"),                                                           # row 82
    ("UNPAID_LESSONS", 0, 3, True, "Oʻquvchi toʻlamagan darslar: 3 (oylikka qoʻshilgan)"),                                       # row 83
])
def test_rows_81_83_the_warning_of_a_line(uz, code, n, unpaid, include, uzt):
    pe = load(uz, "auth/payroll_engine.py")
    ru, got = both(uz, pe.warning_message, code, n, unpaid, include)
    assert got == uzt
    percent = None if code == "PERCENT_REQUIRED" else 1
    fee = None if code == "NO_FEE" else 1
    assert [(code, ru)] == old_warnings(percent, fee, False, n, unpaid, include)[-1:]          # the old build = the new build
    assert pe.warning_message("OTHER") is None


def test_the_warnings_of_a_saved_line_are_the_saved_ones_and_are_built_again(uz):
    pe = load(uz, "auth/payroll_engine.py")
    line = {"pending_excused": 2, "unpaid_due": 3, "include_unpaid": True, "warnings": [
        {"code": "EXCUSE_PENDING", "message": "Уважительных пропусков ожидает подтверждения: 2"}, {"code": "UNPAID_LESSONS", "message": "Не оплачено уроков: 3 (включены в расчёт)"},
        {"code": "OLD", "message": "Старый текст"}]}
    with uz.request() as reg:
        assert pe.line_warnings(line) == line["warnings"]                                                                       # the answer is what was saved
        assert reg["Уважительных пропусков ожидает подтверждения: 2"] == "Tasdiqlanishini kutayotgan uzrli qoldirilgan darslar: 2"
        assert reg["Не оплачено уроков: 3 (включены в расчёт)"] == "Oʻquvchi toʻlamagan darslar: 3 (oylikka qoʻshilgan)"
        assert "Старый текст" not in reg
    assert pe.line_warnings({}) == []


# ------------------------------------------------------------------------------------------------------------------------------ the words of a change of a sheet (rows 84-85, 170) with the real dictionary


def real_entries(*files):
    import json

    from src.core.uz import catalog

    raw = json.loads(pathlib.Path(catalog.DICTIONARY_PATH).read_text(encoding="utf-8"))["entries"]
    extra = json.loads((SRC.parent / "tests/fixtures/uz_c2_work_entries.json").read_text(encoding="utf-8"))
    return [e for e in raw + extra if any(pl.startswith(tuple(files)) for pl in e["places"])]


def test_row_85_every_word_a_change_of_a_line_can_say_has_its_uzbek(uz):
    from src.core.uz import registry

    pe = load(uz, "auth/payroll_engine.py", real_entries("auth/payroll_engine.py"))
    saved = {"membership_id": "m", "student_name": "A", "group_name": "G", "monthly_fee": 1, "percent": "50", "counted": 1, "unpaid": 1, "pending_excused": 1, "amount": 1, "price_steps": [], "marks": []}
    fresh = {**saved, "monthly_fee": 2, "percent": "40", "counted": 2, "unpaid": 2, "pending_excused": 2, "amount": 2, "price_steps": [{"date": "2026-11-05", "amount": 3}]}
    (row,) = pe.diff_lines([saved], [fresh])
    assert row["changes"] == ["цена в месяц", "процент", "засчитано", "не оплачено", "уважительные ожидают", "заработано", "цена по дням изменилась"]
    words = ["цена в месяц", "процент", "засчитано", "не оплачено", "уважительные ожидают", "заработано", "цена по дням изменилась", "отметки"]
    uzs = ["bir oylik narx", "foiz", "hisobga olingan", "toʻlanmagan", "qaror kutayotgan uzrli sabablar", "ishlab topilgan", "narx kunlar boʻyicha oʻzgargan", "belgilar"]
    assert [registry.text_uz(w)[0] for w in words] == uzs                                                                                  # rows 84 and 85, word by word
    marks_only = {**saved, "marks": [{"date": "2026-11-02", "lesson_id": "l", "state": "counted", "divisor": 12}]}
    (row2,) = pe.diff_lines([saved], [marks_only])
    assert row2["changes"] == ["отметки"]


@pytest.mark.parametrize("source, ru_origin, uz_origin", [
    ("group", "цена из «Цен групп»", "«Guruh narxlari»dagi narx"),                                                                          # row 169
    ("override", "индивидуальная цена из карточки ученика", "oʻquvchi kartochkasidagi individual narx"),                                       # row 170
    ("none", "цена не задана", "narx belgilanmagan"),                                                                                         # row 171
])
def test_rows_169_171_the_price_that_replaces_a_manual_one(uz, source, ru_origin, uz_origin):
    ps_ = load(uz, "auth/payroll_service.py", real_entries("auth/payroll_service.py", "auth/payments_texts.py"))
    rows = [{"membership_id": "m", "status": "changed", "changes": ["цена в месяц"], "saved": {"monthly_fee": 300_000}, "fresh": {"monthly_fee": 450_000}}]
    saved = [{"membership_id": "m", "fee_overridden": True, "monthly_fee": 300_000}]
    fresh = [{"membership_id": "m", "price_source": source}]
    with uz.request() as reg:
        assert ps_.PayrollService._note_dropped_fees(rows, saved, fresh) is True
        ru = rows[0]["changes"][-1]
        assert ru == f"{ru_origin} вместо ручной 300{NB}000{NB}сум"
        got = reg.get(ru)                                                          # the sum is written by the real ``money`` (a twin of the other module, not processed in this file): the whole sentence is in the request of the file test
        assert got.startswith(f"{uz_origin} (qoʻlda kiritilgan 300{NB}000{NB}") and got.endswith(" oʻrniga)")


def test_row_86_the_refusal_of_a_percent_stands_after_the_kind_of_lesson_with_a_small_letter(uz):
    prs = load(uz, "auth/payroll_rates_service.py")
    for label, message in (("Группа", "Процент — не более двух знаков после запятой"), ("Индивидуально", "Укажите процент")):
        assert prs.rate_error_text(label, message) == f"{label}: {message}"                                                             # the old build: f"{label}: {exc}"
    pairs = {"Группа": "Guruh", "Процент — не более двух знаков после запятой": "Foizda verguldan keyin koʻpi bilan ikki raqam boʻlsin"}
    assert both_with(uz, pairs, prs.rate_error_text, "Группа", "Процент — не более двух знаков после запятой") == (
        "Группа: Процент — не более двух знаков после запятой", "Guruh: foizda verguldan keyin koʻpi bilan ikki raqam boʻlsin")        # row 86 (the table says «не больше»: the code «не более»)
    assert both_with(uz, pairs, prs.rate_error_text, "Группа", "Укажите процент")[1] is None                                         # a refusal without a pair: the whole line stays Russian


def old_cell_error(kind, title, value):
    """The OLD f-strings of ``_date_of`` / ``_int_of`` of 8e4c73bf, verbatim."""
    return {"formula": f"{title}: в ячейке формула без значения — сохраните файл как значения", "not_date": f"{title}: «{value}» — не дата", "not_number": f"{title}: «{value}» — не число",
            "not_whole": f"{title}: «{value}» — не целое число", "too_big": f"{title}: слишком большое число"}[kind]


@pytest.mark.parametrize("kind, title, value, uzt", [
    ("formula", "Оплачено до", "", "Qaysi kungacha toʻlangan: katakda qiymatsiz formula bor — faylni qiymatlar sifatida saqlang"),                    # row 58
    ("formula", "Долг", "", "Qarz: katakda qiymatsiz formula bor — faylni qiymatlar sifatida saqlang"),
    ("not_date", "Долг на дату", "abc", "Qarz sanasi: «abc» — sana emas"),                                                                         # row 59
    ("not_number", "Долг", True, "Qarz: «True» — son emas"),                                                                                        # row 60 (a bool cell)
    ("not_whole", "Осталось уроков", "2,5", "Qolgan darslar: «2,5» — butun son emas"),                                                              # row 61
    ("not_whole", "Долг", "abc", "Qarz: «abc» — butun son emas"),
    ("too_big", "Долг", "", "Qarz: son juda katta"),                                                                                                # row 62
    ("not_date", "Оплачено до", "Долг 5", "Qaysi kungacha toʻlangan: «Долг 5» — sana emas"),                                                          # the text of a person stays as typed
])
def test_rows_58_62_the_refusal_of_a_cell(uz, kind, title, value, uzt):
    ox = load(uz, "auth/openings_excel.py")
    ru, got = both(uz, ox.cell_error_text, kind, title, value)
    assert ru == old_cell_error(kind, title, value) and got == uzt
    assert both(uz, ox.cell_error_text, "formula", "Другая колонка")[1] is None                                                                    # a column the table does not name: the line stays Russian


# ------------------------------------------------------------------------------------------------------------------------------ the check of the import (twins_s3 row 7; the Uzbek words are the executor's, «own»)


def old_centre_line(name, where, phone, class_level, added):
    """The OLD ``centre_text`` of 8e4c73bf with the pieces it was made of (the class, the name and the day)."""
    klass = f" · {class_level} класс" if class_level else ""
    nm = f"{name} · " if name is not None else ""
    ad = f" · {added}" if added is not None else ""
    return f"{nm}{where} · {phone}{klass}{ad}"


def test_the_lines_of_comparison_of_the_import_are_the_old_build_on_every_branch_and_have_their_uzbek(uz):
    rv = load(uz, "auth/import_review_view.py")
    phone = f"+998{NB}90{NB}555{NB}44{NB}33"
    pairs = {"в архиве": "arxivda", "без группы": "guruhsiz", "телефон не указан": "telefon raqami koʻrsatilmagan", "добавлен 01.09.2026": "qoʻshilgan: 01.09.2026"}
    for name in (None, "Саидов Азиз"):
        for where in ("7‑Б", "в архиве", "без группы"):
            for klass in (None, 0, 9):
                for added in (None, "добавлен 01.09.2026"):
                    assert rv.centre_line(name, where, phone, klass, added) == old_centre_line(name, where, phone, klass, added)
    ru, got = both_with(uz, pairs, rv.centre_line, "Саидов Азиз", "7‑Б", phone, 9, "добавлен 01.09.2026")
    assert ru == f"Саидов Азиз · 7‑Б · {phone} · 9 класс · добавлен 01.09.2026" and got == f"Саидов Азиз · 7‑Б · {phone} · 9-sinf · qoʻshilgan: 01.09.2026"
    assert both_with(uz, pairs, rv.centre_line, None, "без группы", "телефон не указан", None, None)[1] == "guruhsiz · telefon raqami koʻrsatilmagan"
    assert both_with(uz, pairs, rv.centre_line, None, "Неизвестная фраза", phone, None, None)[1] is None                       # a Cyrillic text that is no pair and no data... is data (a group list): it stays as it is
    assert rv.row_line(None, "7‑Б", phone, 9) == f"7‑Б · {phone} · 9 класс" and rv.row_line("Орлов Тимур", "7‑Б", phone, None) == f"Орлов Тимур · 7‑Б · {phone}"
    assert both(uz, rv.row_line, "Орлов Тимур", "7‑Б", phone, 9)[1] == f"Орлов Тимур · 7‑Б · {phone} · 9-sinf"
    assert both(uz, rv.row_line, None, "7‑Б", phone, None)[1] is None                                                           # only a name of a group and a number: the Uzbek text equals the Russian one, no pair is made
    assert rv.file_line_text(phone, 9, None) == f"{phone} · 9 класс" and rv.file_line_text(phone, None, "") == f"{phone} · " and rv.file_line_text(phone, 9, "долг 5") == f"{phone} · 9 класс · долг 5"          # an empty payment line keeps its «·»: the old build
    assert both_with(uz, {"долг 5 сум": "qarz 5 soʻm"}, rv.file_line_text, phone, 9, "долг 5 сум")[1] == f"{phone} · 9-sinf · qarz 5 soʻm"
    assert both(uz, rv.file_line_text, phone, None, None)[1] == "NO PAIR"                                                              # a number only: nothing to translate


def test_the_numbers_and_the_words_of_the_review_of_the_import(uz):
    rt = load(uz, "auth/import_review_texts.py")
    assert rt.result_same_rows(1) == "Считаем эту строку повтором строки выше" and rt.result_same_rows(2) == "Считаем эти 2 строки повторами строк выше" and rt.result_same_rows(5) == "Считаем эти 5 строк повторами строк выше"
    assert both(uz, rt.result_same_rows, 1)[1] == "Bu qator yuqoridagi qatorning takrori deb hisoblanadi" and both(uz, rt.result_same_rows, 3)[1] == "Bu 3 ta qator yuqoridagi qatorlarning takrori deb hisoblanadi"
    assert rt.opening_not_written(1) == "У 1 строки, где ученик уже в группе, указаны оплата или долг — они не записываются"
    assert rt.opening_not_written(5) == "У 5 строк, где ученик уже в группе, указаны оплата или долг — они не записываются"
    assert both(uz, rt.opening_not_written, 2)[1] == "Oʻquvchi allaqachon guruhda boʻlgan qatorlarda toʻlov yoki qarz koʻrsatilgan, ular yozilmaydi — 2 ta qator"
    assert rt.same_numbered(2, "+998 90 000 00 01") == "Это он — В центре 2 (+998 90 000 00 01)" and rt.same_numbered(1, "") == "Это он — В центре 1"
    assert both(uz, rt.same_numbered, 2, "+998 90 000 00 01")[1] == "Bu oʻsha — markazdagi 2-oʻquvchi (+998 90 000 00 01)" and both(uz, rt.same_numbered, 1, "")[1] == "Bu oʻsha — markazdagi 1-oʻquvchi"
    assert [rt.row_no(5), rt.row_no(5, "строку"), rt.row_no(5, "Строка"), rt.row_no(7, "строки")] == [f"строка{NB}5", f"строку{NB}5", f"Строка{NB}5", f"строки{NB}7"]            # the Russian is as it was
    assert [both(uz, rt.row_no, 5)[1], both(uz, rt.row_no, 5, "строку")[1], both(uz, rt.row_no, 7, "Строки")[1]] == ["5-qator"] * 2 + ["7-qator"]


def test_the_weekday_and_the_day_of_the_start_of_the_lessons(uz):
    sd = load(uz, "auth/start_day_common.py")
    assert sd.wd(D(2026, 1, 11)) == "вс 11.01" and both(uz, sd.wd, D(2026, 1, 11)) == ("вс 11.01", "ya 11.01")
    assert [both(uz, sd.wd, D(2026, 1, 11 + i))[1] for i in range(1, 6)] == ["du 12.01", "se 13.01", "cho 14.01", "pa 15.01", "ju 16.01"]

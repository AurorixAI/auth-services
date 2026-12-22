"""UZ-P5 (ALGO-113): the Excel files of the import and of «Остатки на начало» in two languages - reading, refusals, writing. No database: the files are made by hand from the table of the spec
(``tests/uz_p5_books.py``) or by the export of a fake service (``tests/uz_p5_files.py``).

The invariant: the same data written in a Russian and in an Uzbek file gives ONE plan. The Russian files are what they were (golden files taken on 97117923, before any change).
The Uzbek files are written in a child process with the Uzbek texts on and the dictionary of the tests (the real one + the new entries of this work)."""
import io
import json
import os
import re
import subprocess
import sys
import textwrap
import warnings
from datetime import date, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest
from openpyxl import load_workbook

from src.auth import import_limits as limits
from src.auth import import_service as imp
from src.auth import openings_excel as ox
from src.core import request_lang
from tests import uz_p5_books as bk
from tests import uz_p5_dictionary as dictionary
from tests import uz_p5_files as files

pytestmark = pytest.mark.time_limit(240)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CYR = re.compile("[\u0400-\u04ff]")
FIXTURES = files.FIXTURES

GROUPS = [["Алгебра-9А", 9, "a.karimov@example.com", 25], ["Геометрия-7Б", 7, None, 20]]
STUDENTS = [
    ["Усмонова", "Малика", 9, "+998901234567", "Алгебра-9А", None, datetime(2026, 12, 31)],                                  # paid until
    ["Каримов", "Азиз", 9, "+998901234568", "Алгебра-9А", None, None, 450_000, datetime(2026, 11, 30)],                       # a debt on a date
    ["Рашидова", "Дилноза", 8, "+998901234569", "Геометрия-7Б", None, datetime(2026, 12, 31), 300_000, datetime(2026, 11, 30)],   # both
    ["Ахмедов", "Тимур", 7, "+998901234570", "Геометрия-7Б"],                                                                   # nothing
]


def parsed_of(data):
    return imp.parse_workbook(data)


def rejected(data):
    with pytest.raises(limits.ImportFileRejected) as exc:
        imp.parse_workbook(data)
    return exc.value


# ======================================================================================================================================== the Russian files are what they were
@pytest.mark.parametrize("mode", ["off", "russian_request", "uzbek_request_texts_off"])
def test_10_the_russian_files_are_what_they_were_byte_for_byte(monkeypatch, mode):
    """The golden files were taken on 97117923 BEFORE any change (stopped clock): every part of the zip is the same, whatever the switches say (the moment of creation is the only thing that differs)."""
    monkeypatch.setenv("ALGO_UZ_TEXTS", "0" if mode == "uzbek_request_texts_off" else "1" if mode == "russian_request" else "")
    token = request_lang._LANG.set("uz" if mode == "uzbek_request_texts_off" else "ru")
    try:
        assert files.parts(files.ru_template()) == files.parts((FIXTURES / "ru_template.xlsx").read_bytes())
        for variant in files.VARIANTS:
            assert files.parts(files.ru_openings(variant)) == files.parts((FIXTURES / f"ru_openings_{variant}.xlsx").read_bytes()), variant
    finally:
        request_lang._LANG.reset(token)


# ======================================================================================================================================== reading: the import
def test_1_an_untouched_uzbek_template_is_read_as_empty_and_the_example_is_never_a_student():
    """Р1: the example row of the template is a «namuna — oʻchiring» row; not known as the example it would become a real student (the payment before the day of the enrolment)."""
    data = bk.translate(files.ru_template())
    parsed = parsed_of(data)
    assert parsed.fatal is None and parsed.groups == [] and parsed.students == [] and parsed.unknown == []
    wb = load_workbook(io.BytesIO(data))                                          # the control: the same file without the mark is a group and a student - the mark is what saves it
    for ws in (wb["Guruhlar"], wb["Oʻquvchilar"]):
        ws.cell(2, ws.max_column).value = None
    out = io.BytesIO()
    wb.save(out)
    parsed = parsed_of(out.getvalue())
    assert len(parsed.groups) == 1 and len(parsed.students) == 1


def test_2_the_same_data_in_a_russian_and_an_uzbek_template_is_one_parsed_workbook():
    ru = bk.import_book(GROUPS, STUDENTS)
    uz = bk.translate(ru)
    assert load_workbook(io.BytesIO(uz)).sheetnames == ["Guruhlar", "Oʻquvchilar"]
    a, b = parsed_of(ru), parsed_of(uz)
    assert a == b and len(a.groups) == 2 and len(a.students) == 4 and a.unknown == [] and b.unknown == []
    assert [r.data[imp.K_DEBT] for r in b.students] == ["", "450000", "300000", ""] and [r.data[imp.K_PAID_UNTIL][:10] for r in b.students][0] == "2026-12-31"


def test_5_a_sheet_and_a_column_are_known_each_by_itself_and_two_of_one_meaning_refuse_the_file():
    ru = bk.import_book(GROUPS, STUDENTS)
    # an Uzbek sheet with Russian columns is read (the language of a file is not a thing)
    mixed = bk.translate(ru, headers=False, mark=False)
    assert load_workbook(io.BytesIO(mixed)).sheetnames == ["Guruhlar", "Oʻquvchilar"] and parsed_of(mixed) == parsed_of(ru)
    # Russian sheets with Uzbek columns, too
    assert parsed_of(bk.translate(ru, sheets=False)) == parsed_of(ru)
    # two sheets of one meaning: nobody can tell which one to believe
    wb = load_workbook(io.BytesIO(ru))
    wb.copy_worksheet(wb["Группы"]).title = "Guruhlar"
    out = io.BytesIO()
    wb.save(out)
    bad = rejected(out.getvalue())
    assert bad.code == "SHEET_TWICE" and str(bad) == "В файле две вкладки с группами: «Группы» и «Guruhlar». Оставьте одну"
    wb = load_workbook(io.BytesIO(ru))
    wb.copy_worksheet(wb["Ученики"]).title = "OQUVCHILAR".replace("OQ", "Oʻq").lower().capitalize()
    out = io.BytesIO()
    wb.save(out)
    assert rejected(out.getvalue()).code == "SHEET_TWICE"
    # «Долг, сум» and «Qarz, soʻm»: two columns of one meaning (the letters are the columns)
    both = bk.import_book(GROUPS, STUDENTS, sh=bk.SH + ["Qarz, soʻm"])
    bad = rejected(both)
    assert bad.code == "COLUMN_TWICE" and str(bad) == "В листе «Ученики» колонка «Долг, сум» (H) и колонка «Qarz, soʻm» (J) — одно и то же поле. Оставьте одну из них"
    # two «Телефон»
    twice = bk.import_book(GROUPS, STUDENTS, sh=bk.SH[:6] + ["Телефон"] + bk.SH[7:])
    bad = rejected(twice)
    assert bad.code == "COLUMN_TWICE" and "«Телефон» (D) и колонка «Телефон» (G)" in str(bad)
    # the old header of the teacher column and the new one in one sheet: the same meaning twice
    assert rejected(bk.import_book(GROUPS, STUDENTS, gh=bk.GH + ["Email учителя"])).code == "COLUMN_TWICE"
    # a sheet that is missing is still the old answer, with the name of the language of the person
    only = bk.book({"Guruhlar": [bk.GH]})
    assert parsed_of(only).fatal == "В файле нет обязательных вкладок: Ученики. Скачайте актуальный шаблон."


@pytest.mark.parametrize("sign", list(bk.SIGNS))
def test_6_every_sign_of_the_apostrophe_reads_the_same(sign):
    """«Oʻquvchilar», «soʻm», «oʻchiring», «Aʼzolik» typed with any of the nine signs (U+02BB, U+02BC, U+2018, U+2019, U+0027, U+0060, U+00B4, U+2032, U+201B)."""
    mark = bk.SIGNS[sign]
    template = bk.translate(files.ru_template(), sign=mark)
    assert load_workbook(io.BytesIO(template)).sheetnames[2] == bk.uzbek("Ученики", mark) and parsed_of(template).students == []
    data = bk.translate(bk.import_book(GROUPS, STUDENTS), sign=mark)
    assert parsed_of(data) == parsed_of(bk.import_book(GROUPS, STUDENTS))
    cols, _rows = ox._columns_of(["Qoldiq yoʻq (ha)".replace("ʻ", mark), "Aʼzolik ID", "Oʻquvchi ID".replace("ʻ", mark)])
    assert cols == {"none": 0, "membership": 1, "student": 2}


def test_8_a_header_broken_by_a_line_or_a_non_breaking_space_is_read_and_so_is_a_star_with_a_space():
    sh = ["Фамилия *", "Имя*", "Класс\u00a0(1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до\n(дата)", "Долг,\u00a0сум", "Долг  на   дату"]
    data = bk.import_book(GROUPS, STUDENTS, sh=sh)
    assert parsed_of(data) == parsed_of(bk.import_book(GROUPS, STUDENTS))        # «Оплачено до⏎(дата)» used to be an unknown column: the date of the opening was lost


def test_4_a_column_with_data_that_nobody_reads_is_a_warning_of_the_file_but_not_the_note_or_an_empty_column():
    sh = bk.SH + ["Qarz", "Eslatma", "Bosh ustun"]
    rows = [r + [None] * (len(bk.SH) - len(r)) + ["500 000", "ok", None] for r in STUDENTS]
    parsed = parsed_of(bk.import_book(GROUPS, rows, sh=sh))
    assert parsed.unknown == [("J", "Qarz")]                                 # not «Eslatma» (the grey column), not the empty «Bosh ustun»
    rows[0][-3] = None
    assert parsed_of(bk.import_book(GROUPS, rows, sh=sh)).unknown == [("J", "Qarz")]
    assert parsed_of(bk.import_book(GROUPS, [r[:len(bk.SH)] for r in rows], sh=sh)).unknown == []          # the same header, no data under it
    assert parsed_of(bk.translate(files.ru_template())).unknown == []
    assert parsed_of(files.ru_template()).unknown == []


@pytest.mark.parametrize("mark", ["пример — удалите", "ПРИМЕР - УДАЛИТЕ", "Пример – удалите", "namuna — oʻchiring", "NAMUNA - OʻCHIRING", "Namuna – o'chiring", "namuna  —  oʻchiring"])
def test_7_the_example_row_is_known_by_its_mark_in_any_language_dash_and_case(mark):
    rows = [["Образец", "Мария", 5, None, "Алгебра-9А", None, None, None, None, mark]]
    parsed = parsed_of(bk.import_book([], rows, sh=bk.SH + ["Пометка"]))
    assert parsed.students == [] and imp._is_example([type("C", (), {"value": mark})()])
    assert not imp._is_example([type("C", (), {"value": "пример"})()]) and not imp._is_example([type("C", (), {"value": "namuna"})()])


# ======================================================================================================================================== reading: the openings file
def fake_file(latin=False, variant="month"):
    return files.ru_openings(variant, latin=latin)


def read(data):
    columns, rows, _unread = ox._read(data)
    return columns, [(n, {k: (c.value, c.formula) for k, c in rec.items()}) for n, rec in rows]


def test_3_the_openings_file_is_read_the_same_in_both_languages_and_the_total_row_is_skipped_in_both():
    ru = fake_file()
    uz = bk.translate(ru)
    wb = load_workbook(io.BytesIO(uz))
    assert wb.sheetnames == ["Yoʻriqnoma", "Qoldiqlar"] and wb["Qoldiqlar"].cell(wb["Qoldiqlar"].max_row, 1).value == "Jami"
    a, b = read(ru), read(uz)
    assert a == b and len(a[1]) == 8 and all("Итого" not in str(v) and "Jami" not in str(v) for _n, rec in a[1] for v in (rec["last"][0],))
    assert set(a[0]) == {"last", "first", "class", "group", "paid", "debt", "debt_on", "none", "student", "membership"}


def test_3_jami_is_a_surname_unless_the_row_has_no_id_and_no_group():
    ws_rows = [["Familiya*", "Ism*", "Guruh*", "Qaysi kungacha toʻlangan (sana)", "Qarz, soʻm"],
               ["Jami", "Dilshod", "Algebra-9A", None, 100_000],            # a student whose surname is «Jami»
               ["Jami", "Oʻquvchilar: 1", None, None, 100_000],           # the blue row: no group, no id
               ["Итого", "Учеников: 1", None, None, 100_000]]
    columns, rows, _unread = ox._read(bk.book({"Qoldiqlar": ws_rows}))
    assert [n for n, _ in rows] == [2]                                      # only the student
    data = bk.book({"Остатки": ws_rows[:1] + [["Итого", "Иван", "Алгебра-9А", None, 5]]})
    assert [n for n, _ in ox._read(data)[1]] == [2]                         # the Russian surname «Итого» with a group is a student too


def test_5_in_the_openings_file_a_sheet_and_a_column_of_one_meaning_twice_refuse_the_file():
    def err(data):
        with pytest.raises(ox.FileError) as exc:
            ox._read(data)
        return exc.value

    head = ["Фамилия*", "Имя*", "Группа*", "Оплачено до (дата)", "Долг, сум"]
    assert read(bk.book({"Qoldiqlar": [head]}))[0]["debt"] == 4                                 # an Uzbek sheet with Russian columns is read
    assert read(bk.book({"Остатки": [["Familiya*", "Ism*", "Guruh*", "Qaysi kungacha toʻlangan (sana)", "Qarz, soʻm"]]}))[0]["debt"] == 4
    twin = err(bk.book({"Остатки": [head], "Qoldiqlar": [head]}))
    assert twin.code == "SHEET_TWICE" and str(twin) == "В файле две вкладки с остатками: «Остатки» и «Qoldiqlar». Оставьте одну"
    twin = err(bk.book({"Остатки": [head + ["Qarz, soʻm"]]}))
    assert twin.code == "COLUMN_TWICE" and str(twin) == "В листе «Остатки» колонка «Долг, сум» (E) и колонка «Qarz, soʻm» (F) — одно и то же поле. Оставьте одну из них"
    assert err(bk.book({"Остатки": [head[:3] + ["Оплачено до (дата)", "Оплачено до (дата)", "Долг, сум"]]})).code == "COLUMN_TWICE"
    # the twin is looked for in the header row that was found (under a title block), not in the lines above it
    below = bk.book({"Остатки": [["Долг, сум", "Qarz, soʻm"], [None], head]})
    assert read(below)[0]["debt"] == 4
    assert err(bk.book({"Остатки": [["Долг, сум", "Qarz, soʻm"], [None], head + ["Qarz"], [None, None, None, None, None, "x"]], "Qoldiqlar": [head]})).code == "SHEET_TWICE"


def test_5_a_shortened_header_is_read_in_both_languages():
    cols, _ = ox._columns_of(["Qoldiq yoʻq", "Aʼzolik ID", "Oʻquvchi ID", "Qolgan darslar", "Без остатка", "ID членства", "ID ученика", "Осталось уроков"])
    assert cols == {"none": 0, "membership": 1, "student": 2, "lessons": 3}
    cols, twins = ox._columns_of(["Без остатка", "ID членства", "ID ученика", "Осталось уроков"])
    assert cols == {"none": 0, "membership": 1, "student": 2, "lessons": 3} and twins == []
    _cols, twins = ox._columns_of(["Qoldiq yoʻq", "Без остатка (да)"])
    assert twins == [("none", 0, 1)]


def match_of(*, opening=None, left=False, first_day=date(2026, 9, 1)):
    return SimpleNamespace(m=SimpleNamespace(id=UUID(int=7)), version="-", left=left, editable=True, first_day=first_day, opening=opening)


def cell(value):
    return ox._Cell(value)


@pytest.mark.parametrize("word", ["ha", "Ha ", "ҲА", "да", "ха", "xa", "XA", "yes", "+", "1", "x", " HA"])
def test_7_the_words_yes_are_yes(word):
    item = ox._item_of({"none": cell(word)}, match_of(), date(2026, 11, 1))
    assert item.paid_until == date(2026, 10, 31) and not item.clear


@pytest.mark.parametrize("word", ["yoʻq", "нет", "no", "yo'q", "0", "ҳали", "ok"])
def test_7_any_other_word_is_a_row_error_with_its_own_code_not_the_conflict_of_the_screen(word):
    with pytest.raises(ox._RowError) as exc:
        ox._item_of({"none": cell(word)}, match_of(), date(2026, 11, 1))
    assert exc.value.code == "NONE_NOT_YES" and exc.value.message == "«Без остатка»: напишите «да» или оставьте пусто"
    with pytest.raises(ox._RowError) as exc:                             # yes together with a value is the conflict, as before
        ox._item_of({"none": cell("ha"), "debt": cell(5)}, match_of(), date(2026, 11, 1))
    assert exc.value.code == "ROW_CONFLICT"


def test_8_no_column_of_the_date_of_the_debt_keeps_the_date_that_is_in_the_database_an_empty_cell_is_the_default_day():
    """The start of the accounting is 01.11.2026; ALGO holds 450 000 on 15.08.2026; the file has 450 000. No column of the date: nothing changes."""
    held = SimpleNamespace(paid_until=None, debt_amount=450_000, debt_on=date(2026, 8, 15))
    item = ox._item_of({"debt": cell(450_000)}, match_of(opening=held), date(2026, 11, 1))
    assert (item.debt_amount, item.debt_on) == (450_000, date(2026, 8, 15))
    item = ox._item_of({"debt": cell(450_000), "debt_on": cell(None)}, match_of(opening=held), date(2026, 11, 1))      # the column is there and the cell is empty: the day by default is the server's
    assert item.debt_on is None
    item = ox._item_of({"debt": cell(450_000), "debt_on": cell(datetime(2026, 9, 1))}, match_of(opening=held), date(2026, 11, 1))
    assert item.debt_on == date(2026, 9, 1)
    item = ox._item_of({"debt": cell(450_000)}, match_of(), date(2026, 11, 1))                                          # nothing is held: nothing to keep
    assert item.debt_on is None


def test_8_a_lost_column_refuses_the_file_only_when_there_is_something_to_lose():
    held = SimpleNamespace(paid_until=date(2026, 10, 31), debt_amount=None, debt_on=None)
    debt = SimpleNamespace(paid_until=None, debt_amount=450_000, debt_on=date(2026, 8, 15))
    nothing = SimpleNamespace(paid_until=None, debt_amount=None, debt_on=None)
    in_file = {UUID(int=1): SimpleNamespace(opening=held), UUID(int=2): SimpleNamespace(opening=debt), UUID(int=3): SimpleNamespace(opening=None), UUID(int=4): SimpleNamespace(opening=nothing)}
    with pytest.raises(ox.FileError) as exc:
        ox._refuse_lost_columns({"paid": 4}, in_file)
    assert exc.value.code == "COLUMN_MISSING" and str(exc.value) == (
        "В файле нет колонки «Долг, сум», а у учеников из файла (их 1) она заполнена в ALGO — загрузка стёрла бы эти значения. Скачайте актуальный файл")
    with pytest.raises(ox.FileError) as exc:
        ox._refuse_lost_columns({"debt": 5}, in_file)
    assert exc.value.code == "COLUMN_MISSING" and "«Оплачено до (дата)»" in str(exc.value) and "(их 1)" in str(exc.value)
    ox._refuse_lost_columns({"paid": 4, "debt": 5}, in_file)                       # both there: fine
    ox._refuse_lost_columns({}, {UUID(int=3): SimpleNamespace(opening=None), UUID(int=4): SimpleNamespace(opening=nothing)})      # nothing to lose: accepted as before


# ======================================================================================================================================== the table of the names
def test_9_every_russian_name_has_an_uzbek_one_and_no_name_is_taken_by_another_key_of_its_sheet():
    from src.auth import excel_names as en

    groups = ("group_name", "class_group", "teacher_email", "max_students", "note", "example")
    students = ("last", "first", "class_student", "phone", "group", "comment", "paid", "debt", "debt_on", "note", "example")
    openings = ("last", "first", "class_student", "group", "paid", "debt", "debt_on", "none", "lessons", "status", "student_id", "membership_id", "total")
    for sheet in (groups, students, openings):
        seen = {}
        for key in sheet:
            for text in en.texts(key):
                norm = en.norm_header(text)
                assert seen.setdefault(norm, key) == key, (text, key, seen[norm])
    assert set(en.TABLE) >= set(groups) | set(students) | set(openings)
    for key, (ru, uz) in en.TABLE.items():
        assert ru and uz and CYR.search(ru) and not CYR.search(uz) and uz != ru, key
        assert bk.UZ[ru] == uz, (ru, uz)                                            # the table of the code is the table of the spec, name by name
    assert {ru for ru, _ in en.TABLE.values()} == set(bk.UZ)
    assert {en.norm_header(w) for w in ("Oʻ", "O'", "O’", "O`", "Oʼ", "O‘", "O′", "O‛")} == {"oʻ"}
    assert en.norm_header("  Долг,\u00a0сум*\n") == "долг, сум"


def test_9_the_names_the_code_speaks_are_the_ones_it_always_spoke():
    """The inner keys (K_*), the sheets, the columns and the headers of the old tests: the same strings."""
    assert (imp.K_LAST, imp.K_FIRST, imp.K_GROUP_NAME, imp.K_CLASS, imp.K_TEACHER_EMAIL, imp.K_MAX_STUDENTS, imp.K_STUDENT_CLASS, imp.K_PHONE, imp.K_GROUP, imp.K_COMMENT,
            imp.K_PAID_UNTIL, imp.K_DEBT, imp.K_DEBT_ON) == ("фамилия", "имя", "название группы", "класс (1-11)", "почта учителя", "макс. учеников", "класс (1-11)", "телефон", "группа",
                                                             "комментарий", "оплачено до (дата)", "долг, сум", "долг на дату")
    assert imp.COLS_GROUPS == ["Название группы*", "Класс (1-11)", "Почта учителя", "Макс. учеников"]
    assert imp.COLS_STUDENTS == ["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"]
    assert (imp.SHEET_GROUPS, imp.SHEET_STUDENTS, imp.SHEET_INSTRUCTIONS, imp.EXAMPLE_MARK, imp.NOTE_HEADER) == ("Группы", "Ученики", "Инструкция", "пример — удалите", "Пометка")
    assert ox.KEYS == {"last": "фамилия", "first": "имя", "class": "класс (1-11)", "group": "группа", "paid": "оплачено до (дата)", "debt": "долг, сум", "debt_on": "долг на дату",
                       "student": "id ученика (не менять)", "membership": "id членства (не менять)", "none": "без остатка (да)", "lessons": "осталось уроков (пакет)"}
    assert ox.COLUMN_HEADERS["membership"] == "ID членства (не менять)" and ox.TOTAL_LABELS == {"итого", "jami"}
    from src.auth import xlsx_style as xs

    assert xs.EXAMPLE_MARK is imp.EXAMPLE_MARK                                    # ONE constant of the mark


def test_9_the_old_answers_of_the_template_download_are_kept(monkeypatch):
    assert imp.TEMPLATE_FILE_NAME == "Шаблон_импорта.xlsx" and imp.template_file_name() == "Шаблон_импорта.xlsx"


# ======================================================================================================================================== the Uzbek files (a child process: the Uzbek texts on, the dictionary of the tests)
CHILD = """
    import io, json, sys
    from datetime import date
    from src.core import request_lang
    from src.core.uz import runtime
    from src.core.uz.outgoing import translate_string
    request_lang._LANG.set("uz")
    from tests import uz_p5_books as bk, uz_p5_files as files
    from src.auth import excel_names as en, import_limits as limits, import_service as imp, openings_excel as ox
    from types import SimpleNamespace
    from uuid import UUID
    out = sys.argv[1]
    reg = {}
    runtime.REG.set(reg)
    open(out + "/template_uz.xlsx", "wb").write(files.ru_template())
    for v in files.VARIANTS:
        open(out + f"/openings_{v}_uz.xlsx", "wb").write(files.ru_openings(v, latin=True))
    names = {"template": imp.template_file_name()}
    from src.auth import xlsx_style as xs
    import openpyxl
    cases = {}

    def case(name, fn, *args):
        reg.clear()
        try:
            fn(*args)
            cases[name] = {"error": None}
        except Exception as e:
            cases[name] = {"ru": str(e), "uz": translate_string(str(e), reg)[0], "code": getattr(e, "code", None)}

    def wb_with(title, extra_title):
        wb = openpyxl.load_workbook(io.BytesIO(bk.import_book([], [])))
        wb.copy_worksheet(wb[title]).title = extra_title
        buf = io.BytesIO(); wb.save(buf); return buf.getvalue()
    case("sheet_twice_groups", imp.parse_workbook, wb_with("Группы", "Guruhlar"))
    case("sheet_twice_students", imp.parse_workbook, wb_with("Ученики", "Oʻquvchilar"))
    case("column_twice_import", imp.parse_workbook, bk.import_book([], [], sh=bk.SH + ["Qarz, soʻm"]))
    reg.clear()
    fatal = imp.parse_workbook(bk.book({"Guruhlar": [bk.GH]})).fatal
    cases["sheet_missing_import"] = {"ru": fatal, "uz": translate_string(fatal, reg)[0], "code": None}
    head = ["Фамилия*", "Имя*", "Группа*", "Оплачено до (дата)", "Долг, сум"]
    case("sheet_twice_openings", ox._read, bk.book({"Остатки": [head], "Qoldiqlar": [head]}))
    case("column_twice_openings", ox._read, bk.book({"Остатки": [head + ["Qarz, soʻm"]]}))
    case("no_columns_openings", ox._read, bk.book({"Остатки": [["Колонка", "Другая"]]}))
    held = SimpleNamespace(paid_until=None, debt_amount=450000, debt_on=date(2026, 8, 15))
    case("column_missing_openings", ox._refuse_lost_columns, {"paid": 4}, {UUID(int=1): SimpleNamespace(opening=held), UUID(int=2): SimpleNamespace(opening=held)})
    reg.clear()
    cases["unknown_column"] = {"ru": en.unknown_column_text("Qarz", "H")}
    cases["unknown_column"]["uz"] = translate_string(cases["unknown_column"]["ru"], reg)[0]
    cases["file_name"] = {"template": imp.template_file_name(), "openings": xs.file_name(__import__("src.core.uz_files", fromlist=["say"]).say("Остатки на начало"))}
    json.dump(cases, open(out + "/cases.json", "w", encoding="utf-8"), ensure_ascii=False)
"""


@pytest.fixture(scope="module")
def uzbek(tmp_path_factory):
    folder = dictionary.build(tmp_path_factory.mktemp("dictionary"))
    out = tmp_path_factory.mktemp("uzbek")
    env = {k: v for k, v in os.environ.items() if k not in ("ALGO_UZ_TEXTS", "ALGO_UZ_DIR", "DATABASE_URL")}
    env.update(PYTHONPATH=ROOT, ALGO_UZ_TEXTS="1", ALGO_UZ_DIR=str(folder), DATABASE_URL="postgresql+psycopg2://x:x@localhost/x")
    done = subprocess.run([sys.executable, "-W", "ignore", "-c", textwrap.dedent(CHILD), str(out)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=200, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr[-2500:]
    return SimpleNamespace(dir=out, cases=json.loads((out / "cases.json").read_text(encoding="utf-8")),
                           template=(out / "template_uz.xlsx").read_bytes(), openings={v: (out / f"openings_{v}_uz.xlsx").read_bytes() for v in files.VARIANTS})


def texts_of(wb):
    """Every text of a workbook: cells, comments, the prompts and the errors of the checks, the titles of the sheets."""
    for ws in wb.worksheets:
        yield ws.title
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str):
                    yield c.value
                if c.comment:
                    yield c.comment.text
        for dv in ws.data_validations.dataValidation:
            yield from (t for t in (dv.promptTitle, dv.prompt, dv.errorTitle, dv.error) if t)


def test_the_uzbek_template_has_the_uzbek_names_the_uzbek_example_and_no_cyrillic(uzbek):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        wb = load_workbook(io.BytesIO(uzbek.template))                                    # opens without a warning
    assert wb.sheetnames == ["Yoʻriqnoma", "Guruhlar", "Oʻquvchilar"]
    assert [c.value for c in wb["Guruhlar"][1]] == ["Guruh nomi*", "Sinf (1-11)", "Oʻqituvchining elektron pochtasi", "Maksimal oʻquvchilar soni", "Eslatma"]
    assert [c.value for c in wb["Oʻquvchilar"][1]] == ["Familiya*", "Ism*", "Sinf (1-11)*", "Telefon", "Guruh*", "Izoh", "Qaysi kungacha toʻlangan (sana)", "Qarz, soʻm", "Qarz sanasi", "Eslatma"]
    ws = wb["Oʻquvchilar"]
    assert [ws.cell(2, c).value for c in (1, 2, 3, 4, 5)] == ["Usmonova", "Malika", 9, "+998901234567", "Algebra-9A"] and ws.cell(2, 10).value == "namuna — oʻchiring"
    assert [wb["Guruhlar"].cell(2, c).value for c in (1, 2, 3, 4)] == ["Algebra-9A", 9, "a.karimov@example.com", 25]
    assert not [t for t in texts_of(wb) if CYR.search(t)], [t for t in texts_of(wb) if CYR.search(t)]
    assert uzbek.cases["file_name"]["template"] == "Import_shabloni.xlsx" and uzbek.cases["file_name"]["openings"] == "Boshlangʻich_qoldiqlar.xlsx"


def test_the_uzbek_template_has_the_same_formats_checks_and_hints_in_every_column_as_the_russian_one(uzbek):
    ru, uz = load_workbook(io.BytesIO(files.ru_template())), load_workbook(io.BytesIO(uzbek.template))
    for r_name, u_name in (("Группы", "Guruhlar"), ("Ученики", "Oʻquvchilar")):
        a, b = ru[r_name], uz[u_name]
        assert (a.max_row, a.max_column, a.freeze_panes) == (b.max_row, b.max_column, b.freeze_panes)
        for col in range(1, a.max_column + 1):
            letter = chr(64 + col)
            assert a.column_dimensions[letter].number_format == b.column_dimensions[letter].number_format, (u_name, letter)
            for row in (1, 2):
                x, y = a.cell(row, col), b.cell(row, col)
                assert (x.number_format, x.font.b, x.font.i, x.fill.fgColor.rgb, x.alignment.wrap_text) == (y.number_format, y.font.b, y.font.i, y.fill.fgColor.rgb, y.alignment.wrap_text), (u_name, letter, row)
            assert bool(a.cell(1, col).comment) == bool(b.cell(1, col).comment), (u_name, letter)
        shape = lambda ws: sorted((dv.type, dv.operator, str(dv.formula1), str(dv.formula2), str(dv.sqref), bool(dv.showInputMessage), bool(dv.showErrorMessage)) for dv in ws.data_validations.dataValidation)
        assert shape(a) == shape(b), u_name
    assert uz["Oʻquvchilar"].data_validations.dataValidation[-1].formula1 == "group_names"
    assert [(n, d.attr_text) for n, d in uz.defined_names.items()] == [("group_names", "'Guruhlar'!$A$2:$A$502")]                       # the list of the groups points at the Uzbek sheet


def test_the_uzbek_openings_file_has_the_uzbek_names_the_total_and_no_cyrillic_but_the_people(uzbek):
    for variant, data in uzbek.openings.items():
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            wb = load_workbook(io.BytesIO(data))
        assert wb.sheetnames == ["Yoʻriqnoma", "Qoldiqlar"], variant
        ws = wb["Qoldiqlar"]
        head = [ws.cell(5, c).value for c in range(1, ws.max_column + 1)]
        want = ["Familiya*", "Ism*", "Sinf (1-11)*", "Guruh*", "Qaysi kungacha toʻlangan (sana)", "Qarz, soʻm", "Qarz sanasi", "Qoldiq yoʻq (ha)"]
        want += ["Qolgan darslar (paket)"] if variant == "lessons_filtered" else []
        want += ["Holat"] * (variant != "empty") + ["Oʻquvchi ID (oʻzgartirmang)", "Aʼzolik ID (oʻzgartirmang)"]
        assert head == want, variant
        if variant != "empty":
            assert ws.cell(14, 1).value == "Jami" and ws.cell(14, 2).value == "Oʻquvchilar: 8" and ws.cell(14, 6).value == 870_000
            assert {ws.cell(r, c).value for r in range(6, 14) for c in (head.index("Holat") + 1,)} >= {"ketgan: faqat qarz", "pauza", "bepul", "boshqa guruhdan oʻtgan: qoldiq kiritib boʻlmaydi"}
        assert not [t for t in texts_of(wb) if CYR.search(t)], (variant, [t for t in texts_of(wb) if CYR.search(t)][:5])


def test_10_the_limits_of_excel_hold_for_every_uzbek_string_of_the_files(uzbek):
    """A sheet name is up to 31 characters and has none of ``[]:*?/\\``; the title of a prompt and of an error up to 32, their texts up to 255; a comment fits its box."""
    for data in (uzbek.template, *uzbek.openings.values()):
        wb = load_workbook(io.BytesIO(data))
        for ws in wb.worksheets:
            assert 0 < len(ws.title) <= 31 and not re.search(r"[\[\]:*?/\\]", ws.title), ws.title
            for dv in ws.data_validations.dataValidation:
                assert all(len(t or "") <= 32 for t in (dv.promptTitle, dv.errorTitle)), (ws.title, dv.promptTitle, dv.errorTitle)
                assert all(len(t or "") <= 255 for t in (dv.prompt, dv.error)), (ws.title, dv.prompt, dv.error)
            for row in ws.iter_rows():
                for c in row:
                    assert len(c.value) <= 32767 if isinstance(c.value, str) else True
                    assert not c.comment or len(c.comment.text) <= 255


def test_the_uzbek_files_are_read_back_as_the_same_data_the_russian_ones_give(uzbek):
    parsed = parsed_of(uzbek.template)
    assert parsed.fatal is None and parsed.groups == [] and parsed.students == [] and parsed.unknown == []                  # the example of the Uzbek template is the Uzbek mark
    month = uzbek.openings["month"]
    assert read(month) == read(files.ru_openings("month", latin=True)) and len(read(month)[1]) == 8                           # «Jami» skipped, the same people


def quoted(text):
    return re.findall(r"«([^»]+)»", text)


def test_the_names_in_quotes_of_the_instructions_are_the_names_of_the_table_in_the_language_of_the_file(uzbek):
    """Table = the dictionary = the names in the instruction: every «name» of an instruction is a name (or the beginning of a name before «(») of the table in ITS language; the other quotes are listed."""
    from src.auth import excel_names as en

    def allowed(lang):
        names = [en.TABLE[k][lang] for k in en.TABLE] + [t for k in en.ALIASES for t in en.ALIASES[k]]
        return {en.norm_header(n) for n in names} | {en.short(n) for n in names} | {en.norm_header(n.split(",")[0]) for n in names}      # «Долг» / «Qarz» = the name before the comma

    others = {0: {"сохранить", "было → станет", "на начало долга нет"}, 1: {"ha", "saqlash", "edi → boʻladi", "boshlanishida qarz yoʻq"}}
    for lang, data, names in ((1, uzbek.template, ("Yoʻriqnoma",)), (1, uzbek.openings["lessons_filtered"], ("Yoʻriqnoma",)), (0, files.ru_template(), ("Инструкция",)),
                              (0, files.ru_openings("lessons_filtered"), ("Инструкция",))):
        info = load_workbook(io.BytesIO(data))[names[0]]
        for r in range(1, info.max_row + 1):
            for q in quoted(info.cell(r, 1).value or ""):
                assert en.norm_header(q) in allowed(lang) | {en.norm_header(o) for o in others[lang]} | {"да", "email учителя"}, (lang, q)
    # the table is the dictionary: the Uzbek name of a key is the Uzbek of its Russian name in the entries (the real ones + the new ones)
    merged = json.loads((dictionary.build(uzbek.dir / "check") / "uz.json").read_text(encoding="utf-8"))["entries"]
    by_ru = {}
    for e in merged:
        if "auth/excel_names.py:<module>" in e["places"]:
            by_ru[e["ru"]] = e["uz"]
    refusals = set(en.TWICE_SHEET.values())                                                                                # the other phrases of the same module: the refusals of a twin sheet, not names
    assert refusals <= set(by_ru) and {ru: uz for ru, uz in by_ru.items() if ru not in refusals} == {ru: uz for ru, uz in en.TABLE.values()}


def test_a_refusal_is_told_in_uzbek_with_the_names_of_the_person_and_the_headers_of_his_file(uzbek):
    c = uzbek.cases
    assert c["sheet_twice_groups"]["code"] == "SHEET_TWICE" and c["sheet_twice_groups"]["uz"] == "Faylda guruhlar uchun ikkita varaq bor: «Группы» va «Guruhlar». Bittasini qoldiring"
    assert c["sheet_twice_students"]["uz"] == "Faylda oʻquvchilar uchun ikkita varaq bor: «Ученики» va «Oʻquvchilar». Bittasini qoldiring"
    assert c["column_twice_import"]["code"] == "COLUMN_TWICE" and c["column_twice_import"]["uz"] == (
        "«Oʻquvchilar» varagʻida «Долг, сум» (H) va «Qarz, soʻm» (J) ustunlari bir xil maydonni bildiradi. Bittasini qoldiring")
    assert c["sheet_missing_import"]["uz"] == "Faylda majburiy varaqlar yoʻq: Oʻquvchilar. Joriy shablonni yuklab oling."            # the missing sheet is named by the person's own word
    assert c["sheet_twice_openings"]["code"] == "SHEET_TWICE" and c["sheet_twice_openings"]["uz"] == "Faylda qoldiqlar uchun ikkita varaq bor: «Остатки» va «Qoldiqlar». Bittasini qoldiring"
    assert c["column_twice_openings"]["uz"] == "«Qoldiqlar» varagʻida «Долг, сум» (E) va «Qarz, soʻm» (F) ustunlari bir xil maydonni bildiradi. Bittasini qoldiring"
    assert c["no_columns_openings"]["code"] == "COLUMN_MISSING" and c["no_columns_openings"]["uz"] == (
        "Faylda «Qaysi kungacha toʻlangan (sana)» va «Qarz, soʻm» ustunlari yoʻq. Eng soʻnggi faylni yuklab oling")
    assert c["column_missing_openings"]["code"] == "COLUMN_MISSING" and c["column_missing_openings"]["uz"] == (
        "Faylda «Qarz, soʻm» ustuni yoʻq, ALGOda esa fayldagi oʻquvchilarning 2 tasida u toʻldirilgan — yuklash bu qiymatlarni oʻchirib yuborgan boʻlardi. Eng soʻnggi faylni yuklab oling")
    assert c["unknown_column"]["uz"] == "«Qarz» (H) ustuni tanilmadi — undagi maʼlumotlar yuklanmadi"


# ======================================================================================================================================== the words of the plan (sheet and field of an issue)
def plan_labels():
    """Every ``sheet`` and ``field`` the import writes into an issue of the plan: the third argument of ``err`` / ``warn`` (a string of the code), the first item of the tuples of ``warns``."""
    import ast
    import pathlib

    out = set()
    for name in ("import_ops.py", "import_people.py", "import_service.py", "import_centre.py"):
        tree = ast.parse((pathlib.Path(ROOT) / "src" / "auth" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if isinstance(fn, ast.Attribute) and fn.attr in ("err", "warn") and len(node.args) >= 3 and isinstance(node.args[2], ast.Constant) and isinstance(node.args[2].value, str):
                out.add(node.args[2].value)
            if isinstance(fn, ast.Name) and fn.id in ("err", "warn") and len(node.args) >= 3 and isinstance(node.args[2], ast.Constant) and isinstance(node.args[2].value, str):
                out.add(node.args[2].value)
            if isinstance(fn, ast.Attribute) and fn.attr == "append" and isinstance(fn.value, ast.Subscript) and getattr(fn.value.slice, "value", None) == "warns":
                first = node.args[0].elts[0] if node.args and isinstance(node.args[0], ast.Tuple) else None
                if isinstance(first, ast.Constant):
                    out.add(first.value)
    return out


def test_12_every_sheet_and_field_the_plan_names_has_an_uzbek_word_in_the_dictionary(tmp_path):
    labels = plan_labels() | {imp.SHEET_GROUPS, imp.SHEET_STUDENTS}
    assert {"Название", "Класс", "Макс. учеников", "Почта учителя", "Фамилия/Имя", "Телефон", "Группа", "Остаток", "Долг, сум", "Оплачено до (дата)", "Долг на дату", "Колонка"} <= labels, labels
    merged = json.loads((dictionary.build(tmp_path / "dictionary") / "uz.json").read_text(encoding="utf-8"))["entries"]
    words = {}
    for e in merged:
        words.setdefault(e["ru"], set()).add(e["uz"])
    missing = sorted(x for x in labels if CYR.search(x) and not words.get(x))
    assert missing == [], missing
    assert words["Группы"] == {"Guruhlar"} and words["Ученики"] == {"Oʻquvchilar"}
    assert words["Макс. учеников"] == {"Maksimal oʻquvchilar soni"}           # ONE word for the file, the error and the plan (the old «Eng koʻp oʻquvchi» is replaced)
    assert [x for x in labels if CYR.search(x) and len(words[x]) != 1] == []                    # one word per name: the same name is never two words on the screen

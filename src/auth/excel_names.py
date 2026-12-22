"""UZ-P5: the NAMES of the two Excel files that ALGO writes and reads back (the import template, «Остатки на начало»): one table, one way to compare.

The importer knows a sheet, a column, the example mark and the total label BY THEIR TEXT. A text of the file is a name of this table in one of two languages: the Russian one
and the Uzbek one. The key of the table is the one thing the code speaks about (``"debt"``), the inner key of the parsed data stays the normalised Russian header (``internal``,
``K_DEBT = "долг, сум"``): no second branch of reading is made. A sheet and a column are recognised each by itself (a file never has a «language»): an Uzbek sheet with Russian
columns is read. Writing: ``name(key)`` is the Uzbek word when the person works in Uzbek (``uz_files.uzbek_file``), the Russian one otherwise (the Russian file is what it was).
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Tuple

from src.core.uz_files import uzbek_file

# every sign that people (and Excel, a phone, a messenger) put for the apostrophe of «oʻ», «gʻ», «aʼ»; all of them are ONE sign when two texts are compared
APOSTROPHES = "\u02bb\u02bc\u2018\u2019\u0027\u0060\u00b4\u2032\u201b"
_APOSTROPHE = re.compile("[" + APOSTROPHES + "]")
_SPACES = re.compile(r"\s+")

# key -> (Russian, Uzbek).  The Russian side is what the files carried before (the Russian file is byte for byte the same); the Uzbek side is the decision of the lead (artifacts/analysis/uz-p5-excel-spec.md, chapter 4).
TABLE: Dict[str, Tuple[str, str]] = {
    "sheet_info": ("Инструкция", "Yoʻriqnoma"),
    "sheet_groups": ("Группы", "Guruhlar"),
    "sheet_students": ("Ученики", "Oʻquvchilar"),
    "sheet_openings": ("Остатки", "Qoldiqlar"),
    "group_name": ("Название группы*", "Guruh nomi*"),
    "class_group": ("Класс (1-11)", "Sinf (1-11)"),
    "class_student": ("Класс (1-11)*", "Sinf (1-11)*"),
    "teacher_email": ("Почта учителя", "Oʻqituvchining elektron pochtasi"),
    "max_students": ("Макс. учеников", "Maksimal oʻquvchilar soni"),
    "last": ("Фамилия*", "Familiya*"),
    "first": ("Имя*", "Ism*"),
    "phone": ("Телефон", "Telefon"),
    "group": ("Группа*", "Guruh*"),
    "comment": ("Комментарий", "Izoh"),
    "paid": ("Оплачено до (дата)", "Qaysi kungacha toʻlangan (sana)"),
    "debt": ("Долг, сум", "Qarz, soʻm"),
    "debt_on": ("Долг на дату", "Qarz sanasi"),
    "none": ("Без остатка (да)", "Qoldiq yoʻq (ha)"),
    "lessons": ("Осталось уроков (пакет)", "Qolgan darslar (paket)"),
    "status": ("Статус", "Holat"),
    "note": ("Пометка", "Eslatma"),
    "student_id": ("ID ученика (не менять)", "Oʻquvchi ID (oʻzgartirmang)"),
    "membership_id": ("ID членства (не менять)", "Aʼzolik ID (oʻzgartirmang)"),
    "example": ("пример — удалите", "namuna — oʻchiring"),
    "total": ("Итого", "Jami"),
}
# the old headers that are still read as a column of the table (the template before the rename); only the Russian ones exist
ALIASES: Dict[str, Tuple[str, ...]] = {"teacher_email": ("Email учителя", "E-mail учителя")}
# the words that mean «yes» in the cell «Без остатка»: the Russian ones as before + the Uzbek ones (Latin ha / xa, Cyrillic ҳа / ха)
YES_WORDS = frozenset({"да", "yes", "y", "x", "1", "+", "ha", "xa", "ҳа", "ха"})


def norm_header(value) -> str:
    """A header, a sheet name or a mark for comparison: no ``*``, every kind of space (a break of a line, a non-breaking one) is ONE space, case does not matter, every apostrophe is one sign."""
    if value is None:
        return ""
    text = _APOSTROPHE.sub("\u02bb", str(value).replace("*", ""))
    return _SPACES.sub(" ", text).strip().lower()


def ru(key: str) -> str:
    return TABLE[key][0]


def uz(key: str) -> str:
    return TABLE[key][1]


def name(key: str) -> str:
    """The name the file we write now carries: Uzbek for a person who works in Uzbek (and only then), else the Russian one."""
    return TABLE[key][1] if uzbek_file() else TABLE[key][0]


def internal(key: str) -> str:
    """The inner key of the parsed data (the normalised Russian header): ``internal("debt") == "долг, сум"``."""
    return norm_header(TABLE[key][0])


def texts(key: str) -> List[str]:
    """Every text that names ``key`` in a file: Russian, Uzbek, the old headers."""
    return [TABLE[key][0], TABLE[key][1], *ALIASES.get(key, ())]


def index(keys: Iterable[str]) -> Dict[str, str]:
    """``{normalised text: key}`` of the given keys. A key of the table never shares a text with another key of the SAME index (a test checks the whole table)."""
    out: Dict[str, str] = {}
    for key in keys:
        for text in texts(key):
            out[norm_header(text)] = key
    return out


def short(text: str) -> str:
    """The beginning of a header before the parenthesis: «без остатка (да)» -> «без остатка» (a file is read by it when the person shortened the header)."""
    return norm_header(text).split(" (")[0]


def prefix_match(cell: str, key: str) -> bool:
    """A shortened header is the same column: the normalised text of the cell BEGINS with the short form of either language of ``key``."""
    return any(cell.startswith(short(t)) for t in (TABLE[key][0], TABLE[key][1]))


def is_mark(value, key: str) -> bool:
    """A cell that carries the text of ``key`` anywhere in it (the example mark: «пример — удалите» / «namuna — oʻchiring», any dash, any case, any apostrophe)."""
    if not isinstance(value, str):
        return False
    text = _DASHES.sub(" — ", norm_header(value))
    return any(_DASHES.sub(" — ", norm_header(t)) in text for t in (TABLE[key][0], TABLE[key][1]))


_DASHES = re.compile(r"\s*[-\u2010-\u2015\u2212]\s*")


def column_letter(index0: int) -> str:
    from openpyxl.utils import get_column_letter

    return get_column_letter(index0 + 1)


def match_columns(cells, keys: Iterable[str], *, prefix_keys: Iterable[str] = ()) -> Tuple[Dict[int, str], List[Tuple[str, int, int]]]:
    """The columns of a header row: ``({position: key}, [(key, first position, second position)])``.

    ``position`` is 0-based; the FIRST column of a key is in the first dict, every later column of the same key is a twin (the caller refuses the file: two columns of one meaning
    - which of them to believe nobody can tell). ``prefix_keys`` are read by a shortened header too.
    """
    keys = list(keys)
    by_text = index(keys)
    prefix = list(prefix_keys)
    found: Dict[int, str] = {}
    first: Dict[str, int] = {}
    twins: List[Tuple[str, int, int]] = []
    for i, cell in enumerate(cells):
        text = norm_header(cell)
        if not text:
            continue
        key = by_text.get(text)
        if key is None:
            key = next((k for k in prefix if prefix_match(text, k)), None)
        if key is None:
            continue
        if key in first:
            twins.append((key, first[key], i))
            continue
        first[key] = i
        found[i] = key
    return found, twins


def sheets_of(titles: Iterable[str], key: str) -> List[str]:
    """The titles (as they are in the file) that name the sheet ``key``: none, one, or several (a file with two sheets of one meaning is refused)."""
    wanted = {norm_header(t) for t in texts(key)}
    return [t for t in titles if norm_header(t) in wanted]


# ---- the refusals and the notes of reading: the names in them are the names of the PERSON's language (``name``); the headers and the titles are what the file carries (data) ----

TWICE_SHEET = {
    "sheet_groups": "В файле две вкладки с группами: «{0}» и «{1}». Оставьте одну",
    "sheet_students": "В файле две вкладки с учениками: «{0}» и «{1}». Оставьте одну",
    "sheet_openings": "В файле две вкладки с остатками: «{0}» и «{1}». Оставьте одну",
}


def twice_sheet_text(key: str, first: str, second: str) -> str:
    """Two sheets of one meaning («Группы» and «Guruhlar»): which one to read nobody can tell."""
    return TWICE_SHEET[key].format(first, second)


def twice_column_text(sheet_key: str, first: str, first_letter: str, second: str, second_letter: str) -> str:
    """Two columns of one meaning in one sheet («Долг, сум» (H) and «Qarz, soʻm» (K)): the sheet is named in the language of the person, the two headers are what the file carries."""
    sheet = name(sheet_key)
    return f"В листе «{sheet}» колонка «{first}» ({first_letter}) и колонка «{second}» ({second_letter}) — одно и то же поле. Оставьте одну из них"


def missing_column_text(key: str, count: int) -> str:
    """A column the file lost while ALGO holds a value in it for the students of the file: an empty cell means «remove», a missing column says nothing - the file is refused."""
    column = name(key)
    return f"В файле нет колонки «{column}», а у учеников из файла (их {count}) она заполнена в ALGO — загрузка стёрла бы эти значения. Скачайте актуальный файл"


def unknown_column_text(header: str, letter: str) -> str:
    return f"Колонка «{header}» ({letter}) не узнана — её данные не загружены"

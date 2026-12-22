"""UZ-P5: the files of the tests, written by HAND from the table of the spec (``artifacts/analysis/uz-p5-excel-spec.md``, chapter 4), not from the code: a test of reading must not use the table it checks.

``UZ`` = Russian name -> Uzbek name of every sheet, column, mark and total label. ``translate(data, ...)`` turns a Russian workbook (the template, an export) into an Uzbek one by that table
(sheet names, every cell that is a name; the sign of the apostrophe is the one you choose); ``book(sheets)`` builds a workbook of given sheets.
"""
from __future__ import annotations

import io
from typing import Dict, List, Optional, Sequence

from openpyxl import Workbook, load_workbook

UZ = {
    "Группы": "Guruhlar", "Ученики": "Oʻquvchilar", "Остатки": "Qoldiqlar", "Инструкция": "Yoʻriqnoma",
    "Название группы*": "Guruh nomi*", "Класс (1-11)": "Sinf (1-11)", "Класс (1-11)*": "Sinf (1-11)*",
    "Почта учителя": "Oʻqituvchining elektron pochtasi", "Макс. учеников": "Maksimal oʻquvchilar soni",
    "Фамилия*": "Familiya*", "Имя*": "Ism*", "Телефон": "Telefon", "Группа*": "Guruh*", "Комментарий": "Izoh",
    "Оплачено до (дата)": "Qaysi kungacha toʻlangan (sana)", "Долг, сум": "Qarz, soʻm", "Долг на дату": "Qarz sanasi",
    "Без остатка (да)": "Qoldiq yoʻq (ha)", "Осталось уроков (пакет)": "Qolgan darslar (paket)", "Статус": "Holat", "Пометка": "Eslatma",
    "ID ученика (не менять)": "Oʻquvchi ID (oʻzgartirmang)", "ID членства (не менять)": "Aʼzolik ID (oʻzgartirmang)",
    "пример — удалите": "namuna — oʻchiring", "Итого": "Jami",
}
SIGNS = {"U+02BB": "\u02bb", "U+02BC": "\u02bc", "U+2018": "\u2018", "U+2019": "\u2019", "U+0027": "'", "U+0060": "`", "U+00B4": "\u00b4", "U+2032": "\u2032", "U+201B": "\u201b"}
GH = ["Название группы*", "Класс (1-11)", "Почта учителя", "Макс. учеников"]
SH = ["Фамилия*", "Имя*", "Класс (1-11)*", "Телефон", "Группа*", "Комментарий", "Оплачено до (дата)", "Долг, сум", "Долг на дату"]
OH = ["Фамилия*", "Имя*", "Класс (1-11)*", "Группа*", "Оплачено до (дата)", "Долг, сум", "Долг на дату", "Без остатка (да)", "ID ученика (не менять)", "ID членства (не менять)"]


def fold(text):
    """A name with every sign of the apostrophe turned into one (a test compares names the way a person sees them)."""
    return "".join("\u02bb" if ch in "".join(SIGNS.values()) else ch for ch in str(text))


def uzbek(text: str, sign: str = "\u02bb") -> str:
    """The Uzbek name of a Russian one (``sign`` = the apostrophe the person typed)."""
    out = UZ[text]
    return out.replace("\u02bb", sign).replace("\u02bc", sign)


def translate(data: bytes, *, sheets: bool = True, headers: bool = True, mark: bool = True, sign: str = "\u02bb") -> bytes:
    """A Russian workbook as an Uzbek one: ``sheets`` renames the sheets, ``headers`` the header cells (every cell that is exactly a name), ``mark`` the example mark and the total label."""
    wb = load_workbook(io.BytesIO(data))
    for ws in wb.worksheets:
        if sheets and ws.title in UZ:
            ws.title = uzbek(ws.title, sign)
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if not isinstance(v, str) or v not in UZ:
                    continue
                if v in ("пример — удалите", "Итого"):
                    if mark:
                        cell.value = uzbek(v, sign)
                elif headers:
                    cell.value = uzbek(v, sign)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def book(sheets: Dict[str, Sequence[Sequence]]) -> bytes:
    """``{sheet title: [row, row, ...]}`` (the first row is the header) -> a workbook."""
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(list(row))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def import_book(groups: List[list], students: List[list], *, g_titles=("Группы", "Ученики"), gh: Optional[List[str]] = None, sh: Optional[List[str]] = None) -> bytes:
    gh, sh = gh or GH, sh or SH
    return book({g_titles[0]: [gh, *groups], g_titles[1]: [sh, *[r + [None] * (len(sh) - len(r)) for r in students]]})

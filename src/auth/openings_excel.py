"""
ALGO - OPENING-BULK: the Excel round trip of «Остатки на начало».

``build_export``: the file as .xlsx in the house style (``xlsx_style``): the sheet «Инструкция» FIRST (ordinary text), then «Остатки» - a title block (centre,
accounting start), the table (the columns of the import: surname, name, class, group, «Оплачено до», «Долг», «Долг на дату», «Без остатка», in lessons mode «Осталось
уроков»; the grey reference column: status; ALGO-59: no phone, price or comment - they looked like required fields), a blue «Итого» row and, hidden at the very end, the two ids - prefilled with the current openings.  ``import_preview``: the file back -> the SAME preview as ``batch/preview`` (+ what happened to every row, the items
ready for ``POST /org/opening-balances/batch``).  The file is never executed (``data_only``), never stored, never uploaded twice: the apply is the
atomic batch.  The file is read BY THE HEADER TEXTS (the header row is found among the first rows: after the title block it is row 5; a file of the old layout has it in row 1), never by
positions, so a column that moved or is hidden changes nothing.  Formats of the cells: ``import_service._parse_date`` / ``_parse_money`` (the same as the import of students).
"""
from __future__ import annotations

import io
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from src.models.auth import Group, Organization

from src.core.uz_files import say

from . import excel_names as en
from . import import_service as imp
from . import payment_status as ps
from .openings_schemas import (
    OpeningBatchItem,
    OpeningBatchPreview,
    OpeningWarning,
    OpeningsImportFile,
    OpeningsImportPreview,
    OpeningsImportRow,
)
from .openings_service import MAX_IMPORT_BYTES, OpeningsService, TableRow
from . import xlsx_style as xs
from .payments_schemas import MAX_MONEY
from .payments_service import PaymentInvalid

logger = logging.getLogger(__name__)

SHEET = en.ru("sheet_openings")
SHEET_INSTRUCTIONS = en.ru("sheet_info")
MAX_EXPORT_ROWS = 20_000
MAX_FILE_ROWS = 5_000
MAX_FILE_SHEETS = 5
MAX_CHANGES = 2_000
HEADER_SEARCH_ROWS = 30                   # the header row is looked for among the first rows (a title block stands above it)
YES = en.YES_WORDS                        # the cell «Без остатка (да)»: «да» and «ha» (UZ-P5), every other word is an error of the row

# the columns of the file by their KEY (the importer reads them by the header text, never by the position); UZ-P5: the names are the table of ``excel_names`` (Russian + Uzbek);
# ``COLUMN_HEADERS`` is the Russian side (what the Russian file carries), ``HEADERS`` the full list in the order of the export for a centre that pays by the month and has every optional column
TABLE_KEY = {
    "last": "last", "first": "first", "class": "class_student", "group": "group", "paid": "paid", "debt": "debt", "debt_on": "debt_on", "none": "none", "lessons": "lessons",
    "note": "status", "student": "student_id", "membership": "membership_id",
}
COLUMN_HEADERS = {key: en.ru(table_key) for key, table_key in TABLE_KEY.items()}
INPUT_KEYS = ("paid", "debt", "debt_on", "none", "lessons")           # what the owner types
REFERENCE_KEYS = ("note",)                                            # shown in grey: ALGO does not read it back (ALGO-59: the phone, the price and the comment are not in the file any more; a file that still has them is read by the headers all the same)
HIDDEN_KEYS = ("student", "membership")                               # the technical keys: hidden columns at the very end
HEADERS = [COLUMN_HEADERS[k] for k in ("last", "first", "class", "group", "paid", "debt", "debt_on", "none", "lessons", "note",
                                       "student", "membership")]
KEYS = {key: en.internal(TABLE_KEY[key]) for key in TABLE_KEY if key != "note"}      # the inner keys (the normalised Russian headers) of the columns that ALGO READS
SHORT_KEYS = ("student", "membership", "none", "lessons")             # a header the person shortened («Qoldiq yoʻq», «Aʼzolik ID») is the same column
TOTAL_LABEL = en.ru("total")
_NOT_READ_HEADERS = frozenset(en.norm_header(t) for t in (*en.texts(TABLE_KEY["note"]), *en.texts("note")))      # the grey column «Пометка» / «Статус»: shown, never read, never «unknown»
TOTAL_LABELS = frozenset(en.norm_header(t) for t in en.texts("total"))      # UZ-P0 С3 / UZ-P5: the words the blue row can carry in the file (one per language of the files we write); the row also names no student, no membership and no group


class FileError(PaymentInvalid):
    pass


def _err(code: str, message: str) -> FileError:
    e = FileError(message)
    e.code = code
    return e


# ============================================================================================================
# Export
# ============================================================================================================


def _filter_words(svc: OpeningsService, org_id: str, group_id, missing_only: bool, q: Optional[str], include_left: bool) -> List[str]:
    words: List[str] = []
    if group_id is not None:
        group = svc.db.query(Group.name).filter(Group.id == group_id, Group.org_id == org_id).first()
        if group:
            words.append(f"Группа: {group[0]}")
    if missing_only:
        words.append("Только незаполненные")
    if q and q.strip():
        words.append(f"Поиск: «{q.strip()}»")
    if include_left:
        words.append("Вместе с ушедшими")
    return words


def instruction_paragraphs(start: date, *, lessons: bool) -> List[str]:
    """The text of the sheet «Инструкция»: one paragraph = one cell, no manual line breaks (the cell wraps)."""
    before = (start - _day()).strftime("%d.%m.%Y")
    paragraphs = [
        f"Учёт оплат в ALGO идёт с {start.strftime('%d.%m.%Y')}. Здесь — что было у ученика ДО этой даты.",
        f"«Оплачено до (дата)» — ученик заплатил до этого дня (не раньше {before}). «Оплачено до» = день перед началом учёта означает «на начало долга нет»: "
        "строка считается заполненной.",
        "«Долг, сум» и «Долг на дату» — сколько он был должен и на какую дату (дата не позже дня перед началом учёта; пусто = этот день).",
    ]
    if lessons:
        paragraphs.append("«Осталось уроков (пакет)» — только для центра, где платят пакетами: вместо «Оплачено до» (дата считается по расписанию группы).")
    paragraphs += [
        f"«Без остатка (да)» — проверено, на начало учёта долга нет (записывается «оплачено до» {before}). Ученику, пришедшему уже после начала учёта, "
        "остаток не нужен: «да» ничего не меняет.",
        "Пустые поля у ученика, у которого остаток уже внесён, — убирают этот остаток.",
        "Колонки с кодами «ID ученика» и «ID членства» скрыты в конце таблицы: не удаляйте их и не сортируйте отдельно от строки — по ним ALGO находит ученика.",
        "Строку «Итого» внизу не трогайте: при загрузке она пропускается.",
        "После загрузки вы увидите сравнение «было → станет»; ничего не записывается, пока вы не нажмёте «Сохранить».",
    ]
    return paragraphs


def build_export(svc: OpeningsService, org_id: str, *, group_id=None, missing_only: bool = False, q: Optional[str] = None,
                 include_left: bool = False) -> Tuple[bytes, str]:
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    settings, rows, totals, state, today = svc.rows(
        org_id, group_id=group_id, missing_only=missing_only, q=q, include_left=include_left, limit=MAX_EXPORT_ROWS,
        too_many="Слишком много учеников для файла — выберите группу")
    start = settings.accounting_start
    mode = settings.current.mode
    lessons_mode = mode == ps.LESSONS
    org = svc.db.get(Organization, org_id)
    wb = Workbook()

    # ---- «Инструкция» comes FIRST: ordinary text, one paragraph per cell
    info = wb.active
    info.title = en.name("sheet_info")
    info.column_dimensions["A"].width = 110
    xs.put(info, 1, 1, say("Остатки на начало — как заполнять"), font=xs.FONT_TITLE, alignment=xs.ALIGN_LEFT)
    info.row_dimensions[1].height = 21
    for i, text in enumerate(instruction_paragraphs(start, lessons=lessons_mode), start=3):
        text = say(text)
        xs.put(info, i, 1, text, font=xs.FONT_BODY, alignment=xs.ALIGN_LEFT_TOP)
        lines = xs.lines_needed(text, 110)
        if lines > 1:
            info.row_dimensions[i].height = xs.LINE_HEIGHT * lines
    xs.print_setup(info, header=None)

    # ---- «Остатки»
    ws = wb.create_sheet(en.name("sheet_openings"))
    keys = ["last", "first", "class", "group", "paid", "debt", "debt_on", "none"]
    if lessons_mode:
        keys.append("lessons")
    notes = {id(r): say("ушёл: только долг" if r.left else "перевод: остаток нельзя" if r.transfer else "бесплатно" if r.free else "пауза" if r.paused
                        else "есть оплаты" if r.money else "") for r in rows}
    if any(notes.values()):
        keys.append("note")
    keys += list(HIDDEN_KEYS)
    col = {key: i for i, key in enumerate(keys, start=1)}
    last_col = len(keys)
    headers = {key: en.name(TABLE_KEY[key]) for key in TABLE_KEY}
    words = [say(f"Учёт ведётся с {xs.date_ru(start)}"), say(f"По состоянию на {xs.date_ru(today)}"),
             say("Режим: по урокам (пакеты)" if lessons_mode else "Режим: по месяцам"), *map(say, _filter_words(svc, org_id, group_id, missing_only, q, include_left))]
    row3 = [say(f"Учеников в списке {totals.memberships}"), say(f"Остаток внесён {totals.with_opening}"), say(f"Не заполнено {totals.missing}")]
    if totals.needs_review:
        row3.append(say(f"Требуют пересмотра {totals.needs_review}"))
    header_at = xs.title_block(ws, [say(f"Остатки на начало — {org.name}" if org else "Остатки на начало"), xs.words_join(words), xs.words_join(row3)],
                               last_col)
    xs.header_row(ws, header_at, [headers[k] for k in keys], left=(col["last"], col["first"], col["group"]))
    ws.freeze_panes = ws.cell(row=header_at + 1, column=col["first"] + 1)
    first_row = header_at + 1
    n = header_at
    debt_total = 0
    for r in rows:
        n += 1
        o = r.opening
        grey = lambda key: xs.FONT_REFERENCE if key in REFERENCE_KEYS or key in HIDDEN_KEYS else xs.FONT_BODY
        values = {
            "last": r.s.last_name, "first": r.s.first_name, "class": r.s.class_level, "group": r.g.name, "note": notes[id(r)] or None,
            "student": str(r.s.id), "membership": str(r.m.id),
            "paid": o.paid_until if o is not None and o.paid_until else None,
            "debt": int(o.debt_amount) if o is not None and o.debt_amount else None,
        }
        values["debt_on"] = o.debt_on if values["debt"] is not None else None
        debt_total += values["debt"] or 0
        for key in keys:
            value = values.get(key)
            fmt = xs.DATE if key in ("paid", "debt_on") else xs.MONEY if key == "debt" else None
            xs.put(ws, n, col[key], value, number_format=fmt, font=grey(key), border=xs.BORDER,
                   alignment=xs.ALIGN_CENTER_TOP if key in ("class", "paid", "debt", "debt_on", "none", "lessons") else xs.ALIGN_LEFT_TOP)
    last = max(n, first_row)
    if rows:
        total_values = {col["first"]: say(f"Учеников: {len(rows)}"), col["debt"]: debt_total}
        xs.total_row(ws, n + 1, en.name("total"), total_values, last_col, formats={col["debt"]: xs.MONEY})
    else:
        xs.section_row(ws, n + 1, say("Учеников нет"), last_col, font_=xs.FONT_NOTE)
    only_date = DataValidation(type="date", operator="greaterThanOrEqual", formula1="DATE(2020,1,1)", allow_blank=True,
                               showErrorMessage=True, errorTitle=say("Дата"), error=say("Нужна дата не раньше 01.01.2020"))
    whole = DataValidation(type="whole", operator="greaterThanOrEqual", formula1="1", allow_blank=True, showErrorMessage=True,
                           errorTitle=say("Сумма"), error=say("Целое число сум, не меньше 1"))
    lessons = DataValidation(type="whole", operator="between", formula1="0", formula2="400", allow_blank=True, showErrorMessage=True,
                             errorTitle=say("Уроки"), error=say("Целое число от 0 до 400"))
    for dv, names in ((only_date, ("paid", "debt_on")), (whole, ("debt",)), (lessons, ("lessons",))):
        ws.add_data_validation(dv)
        for name in names:
            if name in col:
                letter = get_column_letter(col[name])
                dv.add(f"{letter}{first_row}:{letter}{last}")
    xs.autosize(ws, header_row_number=header_at, last_col=last_col, min_width=12, wrap_cols=())
    for key in HIDDEN_KEYS:
        ws.column_dimensions[get_column_letter(col[key])].hidden = True
    ws.auto_filter.ref = f"A{header_at}:{get_column_letter(last_col)}{last}"
    xs.print_setup(ws, header=header_at)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), xs.file_name(say("Остатки на начало"))


def _day():
    from datetime import timedelta

    return timedelta(days=1)


# ============================================================================================================
# Import
# ============================================================================================================


class _Cell:
    __slots__ = ("value", "formula")

    def __init__(self, value: Any, formula: bool = False) -> None:
        self.value, self.formula = value, formula


def _columns_of(titles) -> Tuple[Dict[str, int], list]:
    """``({name: position}, [twins])`` of a row of cells: the columns ALGO READS by the table of the names (either language; a shortened header too, for ``SHORT_KEYS``);
    a twin is a second column of one meaning (``en.match_columns``)."""
    by_table = {table_key: name for name, table_key in TABLE_KEY.items() if name in KEYS}
    found, twins = en.match_columns(titles, [TABLE_KEY[n] for n in KEYS], prefix_keys=[TABLE_KEY[n] for n in SHORT_KEYS])
    return {by_table[key]: i for i, key in found.items()}, [(by_table[key], a, b) for key, a, b in twins]


def _read(data: bytes) -> Tuple[Dict[str, int], List[Tuple[int, Dict[str, _Cell]]], List[Tuple[str, str]]]:
    """``(columns by key, [(excel row, {key: cell})], [(letter, header)] of the columns with data that nobody reads)``.  Two passes over the sheet: the values (``data_only``: what the cell shows, nothing is
    executed) and the formulas (a formula cell that has no value is an error of the row, not an empty cell).

    UZ-P5: the sheet is found ONCE by its name in either language (two sheets of one meaning refuse the file) and BOTH passes read that very sheet; a failure of the second pass is a
    refusal (UZ-P5 п. 8.1: it used to be swallowed, and a file whose formulas were not seen was read as «the cell is empty» = «remove the opening»)."""
    from openpyxl import load_workbook

    if len(data) > MAX_IMPORT_BYTES:
        raise _err("FILE_TOO_LARGE", "Файл слишком большой (макс. 5 МБ)")
    try:
        values = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - not an xlsx, a corrupt zip, a bomb the library refuses ...
        raise _err("FILE_UNREADABLE", "Не удалось прочитать файл. Загрузите .xlsx, скачанный из ALGO") from None
    try:
        if len(values.sheetnames) > MAX_FILE_SHEETS:
            raise _err("FILE_UNREADABLE", "В файле слишком много листов. Загрузите файл, скачанный из ALGO")
        titles = en.sheets_of(values.sheetnames, "sheet_openings")
        if len(titles) > 1:
            raise _err("SHEET_TWICE", en.twice_sheet_text("sheet_openings", titles[0], titles[1]))
        if not titles:
            raise _err("SHEET_MISSING", "В файле нет листа «Остатки». Скачайте актуальный файл")
        title = titles[0]
        grid = []
        for n, cells in enumerate(values[title].iter_rows(values_only=True), start=1):
            grid.append((n, list(cells)))
            if n > MAX_FILE_ROWS + 1 + 200:      # blank tails are fine, but never read a sheet of a million rows
                break
    finally:
        values.close()
    formulas: set = set()
    try:
        raw = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
        try:
            for n, cells in enumerate(raw[title].iter_rows(values_only=False), start=1):
                for i, cell in enumerate(cells):
                    if getattr(cell, "data_type", None) == "f":
                        formulas.add((n, i))
                if n >= len(grid):
                    break
        finally:
            raw.close()
    except Exception:  # noqa: BLE001 - the second pass is the guard against a formula without a value: when it fails the file is refused, never read without it
        raise _err("FILE_UNREADABLE", "Не удалось прочитать файл. Загрузите .xlsx, скачанный из ALGO") from None
    if not grid:
        raise _err("SHEET_MISSING", "Лист «Остатки» пуст")

    # the header row: the first of the first rows that names at least two of the key columns (a title block may stand above it)
    head_at = 0
    columns, twins = _columns_of(grid[0][1])
    for at, (_n, cells) in enumerate(grid[:HEADER_SEARCH_ROWS]):
        found, found_twins = _columns_of(cells)
        if len(set(found) & {"last", "first", "group", "paid", "debt", "student", "membership"}) >= 2:
            head_at, columns, twins = at, found, found_twins
            break
    if twins:      # two columns of one meaning in the header row: which of them to believe nobody can tell
        name, first, second = twins[0]
        head = grid[head_at][1]
        raise _err("COLUMN_TWICE", en.twice_column_text("sheet_openings", imp._shown(head[first]), en.column_letter(first), imp._shown(head[second]), en.column_letter(second)))
    if "paid" not in columns and "debt" not in columns and "none" not in columns and "lessons" not in columns:
        raise _err("COLUMN_MISSING", "В файле нет колонок «Оплачено до (дата)» и «Долг, сум». Скачайте актуальный файл")
    if "membership" not in columns and "student" not in columns and not ("last" in columns and "first" in columns and "group" in columns):
        raise _err("COLUMN_MISSING", "В файле нет колонок для поиска ученика (ID членства или фамилия, имя, группа)")
    rows: List[Tuple[int, Dict[str, _Cell]]] = []
    head_cells = grid[head_at][1]
    unread = {i for i, c in enumerate(head_cells) if i not in set(columns.values()) and en.norm_header(c) and en.norm_header(c) not in _NOT_READ_HEADERS}      # UZ-С4 (Opus № 12): «Долг» instead of «Долг, сум»
    with_data: set = set()
    for n, cells in grid[head_at + 1:]:
        record = {}
        for key, i in columns.items():
            record[key] = _Cell(cells[i] if i < len(cells) else None, (n, i) in formulas)
        if all((c.value is None or str(c.value).strip() == "") and not c.formula for c in record.values()):
            continue
        if _is_total_row(record):
            continue
        with_data.update(i for i in unread if i < len(cells) and imp._cell(cells[i]))
        rows.append((n, record))
    if len(rows) > MAX_FILE_ROWS:
        raise _err("TOO_MANY_ROWS", f"В файле больше {MAX_FILE_ROWS} строк")
    return columns, rows, [(en.column_letter(i), imp._shown(head_cells[i])) for i in sorted(with_data)]


def _is_total_row(record: Dict[str, "_Cell"]) -> bool:
    """The blue «Итого» / «Jami» row at the bottom of our own file: it names no student (no id), no group, and says the word in the first column («Jami» can also be a surname: then the row has a group)."""
    def text(key: str) -> str:
        cell = record.get(key)
        return "" if cell is None or cell.value is None else str(cell.value).strip()

    return en.norm_header(text("last")) in TOTAL_LABELS and not text("membership") and not text("student") and not text("group")


def _text(cell: Optional[_Cell]) -> str:
    return "" if cell is None else imp._cell(cell.value)


def _empty(cell: Optional[_Cell]) -> bool:
    """No value in the cell (a formula without a cached value is "empty" here; the readers below turn it into the error FORMULA)."""
    return cell is None or cell.value is None or _text(cell) == ""


def import_preview(svc: OpeningsService, org_id: str, data: bytes) -> OpeningsImportPreview:
    columns, file_rows, unknown_columns = _read(data)
    settings, table, totals, state, today = svc.rows(org_id, include_left=True, limit=10 ** 9)
    by_id: Dict[UUID, TableRow] = {r.m.id: r for r in table}
    by_student: Dict[Tuple[UUID, str], List[TableRow]] = {}
    by_name: Dict[Tuple[str, str, str], List[TableRow]] = {}
    for r in table:
        by_student.setdefault((r.s.id, (r.g.name or "").casefold()), []).append(r)
        by_name.setdefault(((r.s.last_name or "").casefold(), (r.s.first_name or "").casefold(), (r.g.name or "").casefold()), []).append(r)

    rows: List[OpeningsImportRow] = []
    in_file: Dict[UUID, TableRow] = {}                     # the memberships of the file (found by id or by name), whatever the cells of their rows say
    candidates: List[Tuple[int, TableRow, str, Optional[OpeningBatchItem]]] = []   # (excel row, table row, matched_by, item | None)
    says_none: set = set()          # UZ-С4: the memberships whose row ITSELF says the new value («Без остатка» = да / «Осталось уроков» filled): not a loss of a column
    says_lessons: set = set()
    for n, rec in file_rows:
        out = OpeningsImportRow(row=n, status="error")
        rows.append(out)
        # ---- 1. which membership
        match: Optional[TableRow] = None
        matched_by = None
        last, first, grp = _text(rec.get("last")).strip(), _text(rec.get("first")).strip(), _text(rec.get("group")).strip()
        raw_k, raw_j = _text(rec.get("membership")).strip(), _text(rec.get("student")).strip()
        try:
            if raw_k:
                try:
                    mid = UUID(raw_k)
                except ValueError:
                    raise _row_error("UNKNOWN", "ID членства не распознан: не меняйте колонки ID")
                match, matched_by = by_id.get(mid), "membership_id"
                if match is None:
                    raise _row_error("UNKNOWN", "Такой записи нет в списке остатков (ученик ушёл, в архиве или это файл другого центра)")
                if last and (match.s.last_name or "").casefold() != last.casefold():
                    raise _row_error("ID_MISMATCH", "ID членства принадлежит другому ученику: проверьте, не сдвинулись ли колонки")
                if raw_j and raw_j.lower() != str(match.s.id).lower():
                    raise _row_error("ID_MISMATCH", "ID ученика не совпадает с ID членства: проверьте, не сдвинулись ли колонки")
            elif raw_j:
                try:
                    sid = UUID(raw_j)
                except ValueError:
                    raise _row_error("UNKNOWN", "ID ученика не распознан: не меняйте колонки ID")
                found = by_student.get((sid, grp.casefold()), [])
                match, matched_by = _single(found, "Ученика с таким ID нет в этой группе", "В группе несколько записей ученика"), "student_group"
            else:
                if not (last and first and grp):
                    raise _row_error("UNKNOWN", "Не хватает данных: нужны ID членства или фамилия, имя и группа")
                found = by_name.get((last.casefold(), first.casefold(), grp.casefold()), [])
                cls = _text(rec.get("class")).strip()
                if cls:
                    found = [r for r in found if str(r.s.class_level) == cls]
                match, matched_by = _single(found, "Ученика нет в центре: добавьте его через импорт учеников", "Нашлось несколько учеников с таким именем: используйте ID"), "name"
        except _RowError as bad:
            out.code, out.message = bad.code, bad.message
            if match is not None:
                out.membership_id, out.matched_by = str(match.m.id), matched_by
                out.student_name, out.group_name = match.student_name, match.g.name
            continue
        out.membership_id, out.matched_by, out.student_name, out.group_name = str(match.m.id), matched_by, match.student_name, match.g.name
        in_file[match.m.id] = match
        # ---- 2. what the row says
        try:
            item = _item_of(rec, match, settings.accounting_start)
        except _RowError as bad:
            out.code, out.message = bad.code, bad.message
            continue
        candidates.append((n, match, matched_by, item))
        out.status = "noop"                                  # until the plan says otherwise
        if _text(rec.get("none")).strip().casefold() in YES:
            says_none.add(match.m.id)
        elif item is not None and item.lessons_left is not None:
            says_lessons.add(match.m.id)

    _refuse_lost_columns(columns, in_file, says_none, says_lessons)
    # ---- 3. one membership in two rows: neither is applied
    seen: Dict[UUID, List[int]] = {}
    for n, r, _, _ in candidates:
        seen.setdefault(r.m.id, []).append(n)
    by_row = {row.row: row for row in rows}
    live: List[Tuple[int, TableRow, Optional[OpeningBatchItem]]] = []
    for n, r, _, item in candidates:
        if len(seen[r.m.id]) > 1:
            dup = by_row[n]
            dup.status, dup.code = "error", "DUPLICATE"
            dup.message = duplicate_text(seen[r.m.id])
        elif item is not None:
            live.append((n, r, item))
    # ---- 4. the plan of all the rows that say something: which of them change, which are errors
    items = [it for _, _, it in live]
    classified: Dict[str, Any] = {}
    if items:
        first_pass = svc._preview_with(org_id, items, max_items=MAX_FILE_ROWS)
        classified = {p.membership_id: p for p in first_pass.items}
    final: List[OpeningBatchItem] = []
    for n, r, it in live:
        res = classified[str(r.m.id)]
        row = by_row[n]
        row.kind = res.kind
        if res.status == "error":
            row.status, row.code, row.message = "error", res.code, res.message
        elif res.status == "noop":
            row.status = "noop"
        else:
            row.status = "ok"
            final.append(it)
    if len(final) > MAX_CHANGES:
        raise _err("TOO_MANY_CHANGES", f"В файле больше {MAX_CHANGES} изменений — загрузите файл по группам")
    # ---- 5. the preview of what will really be sent (the digest belongs to THIS list)
    if final:
        preview = svc.plan_preview(org_id, final)
    else:
        preview = _empty_preview(settings.accounting_start, len(items))
    mentioned = {r.membership_id for r in rows if r.membership_id}
    errors = sum(1 for r in rows if r.status == "error")
    file = OpeningsImportFile(
        rows_read=len(rows), matched=sum(1 for r in rows if r.membership_id), changed=len(final),
        unchanged=sum(1 for r in rows if r.status == "noop"), errors=errors,
        unknown=sum(1 for r in rows if r.code in ("UNKNOWN", "AMBIGUOUS")),
        missing_in_file=sum(1 for r in table if not r.left and str(r.m.id) not in mentioned))
    file.notes = [OpeningWarning(code="COLUMN_UNKNOWN", message=en.unknown_column_text(header, letter)) for letter, header in unknown_columns]      # the same code and words as the import of students
    return OpeningsImportPreview(**preview.model_dump(), file=file, rows=rows, batch_items=final)


def _refuse_lost_columns(columns: Dict[str, int], in_file: Dict[UUID, TableRow], says_none: Optional[set] = None, says_lessons: Optional[set] = None) -> None:
    """UZ-P5 п. 8.2 (LESSONS 340): a missing COLUMN is not an empty cell. An empty cell of «Оплачено до» / «Долг» means «remove the opening»; a column that is not in the file says
    nothing, so when the file has lost it and ALGO holds a value in it for a student of the file, the whole file is refused (nothing to lose -> the file is read as before).
    UZ-С4 (Opus № 11): a row that ITSELF says the new value is not a loss: «Без остатка» = «да» replaces the whole opening (either column), and a filled «Осталось уроков» replaces the date of «Оплачено до»
    (a centre «по урокам» deletes that column).  A row that says nothing new still counts, and a filled «Осталось уроков» does NOT excuse a lost «Долг»: the debt would go with no word of the row about it."""
    says_none, says_lessons = says_none or set(), says_lessons or set()
    for name, attr in (("paid", "paid_until"), ("debt", "debt_amount")):
        if name in columns:
            continue
        said = says_none | (says_lessons if name == "paid" else set())
        lost = sum(1 for i, r in in_file.items() if i not in said and r.opening is not None and getattr(r.opening, attr))
        if lost:
            raise _err("COLUMN_MISSING", en.missing_column_text(TABLE_KEY[name], lost))


def _empty_preview(start: date, items: int) -> OpeningBatchPreview:
    import hashlib

    from .openings_schemas import OpeningBatchImpact, OpeningBatchSummary

    return OpeningBatchPreview(ok=True, digest=hashlib.sha256(b"").hexdigest(), accounting_start=start,
                               summary=OpeningBatchSummary(items=0, unchanged=0), impact=OpeningBatchImpact(), needs_reason=[], items=[])


def duplicate_text(rows: List[int]) -> str:
    """«Ученик встречается в файле дважды (строки 5 и 9): ни одна не применена»: the numbers of the rows of one membership (plain values: a twin writes the Uzbek)."""
    return "Ученик встречается в файле дважды (строки " + " и ".join(str(x) for x in rows) + "): ни одна не применена"


class _RowError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code, self.message = code, message


def _row_error(code: str, message: str) -> _RowError:
    return _RowError(code, message)


def _single(found: List[TableRow], none: str, many: str) -> TableRow:
    if not found:
        raise _RowError("UNKNOWN", none)
    if len(found) > 1:
        raise _RowError("AMBIGUOUS", many)
    return found[0]


def date_error_text(kind: str, title: str, value: Any = "") -> str:
    """The refusal of a date cell: ``kind`` is ``formula`` or ``not_date``, ``title`` the Russian name of the column in the sentence, ``value`` what the cell holds (plain values: a twin writes the Uzbek;
    the title «Долг на дату» is also the header of a column, the same object of the code, so a pair of the dictionary cannot tell it from the header: the sentence is built here)."""
    if kind == "formula":
        return f"{title}: в ячейке формула без значения — сохраните файл как значения"
    return f"{title}: «{value}» — не дата"


def _date_of(cell: Optional[_Cell], title: str) -> Optional[date]:
    if _empty(cell):
        if cell is not None and cell.formula:
            raise _RowError("FORMULA", date_error_text("formula", title))
        return None
    value = cell.value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return imp._parse_date(imp._cell(value))
    except ValueError:
        raise _RowError("BAD_DATE", date_error_text("not_date", title, imp._cell(value)[:30])) from None


def _int_of(cell: Optional[_Cell], title: str) -> Optional[int]:
    if _empty(cell):
        if cell is not None and cell.formula:
            raise _RowError("FORMULA", f"{title}: в ячейке формула без значения — сохраните файл как значения")
        return None
    if isinstance(cell.value, bool):
        raise _RowError("BAD_AMOUNT", f"{title}: «{cell.value}» — не число")
    try:
        value = imp._parse_money(imp._cell(cell.value))
    except ValueError:
        raise _RowError("BAD_AMOUNT", f"{title}: «{imp._cell(cell.value)[:30]}» — не целое число") from None
    if value is not None and abs(value) > MAX_MONEY * 10:
        raise _RowError("BAD_AMOUNT", f"{title}: слишком большое число")
    return value


def _item_of(rec: Dict[str, _Cell], match: TableRow, start: date) -> Optional[OpeningBatchItem]:
    """The batch item of a row, ``None`` when the row says nothing and the membership has no opening (no change).  «Без остатка (да)» = reviewed,
    nothing owed: «оплачено до» the day before the accounting start (a row that cannot have an opening - left, transfer, free - just clears)."""
    paid = _date_of(rec.get("paid"), "Оплачено до")
    amount = _int_of(rec.get("debt"), "Долг")
    debt_on = _date_of(rec.get("debt_on"), "Долг на дату")
    lessons = _int_of(rec.get("lessons"), "Осталось уроков")
    if "debt_on" not in rec and amount is not None and match.opening is not None and match.opening.debt_on is not None:
        debt_on = match.opening.debt_on        # UZ-P5 п. 8.3: no COLUMN of the date in the file says nothing about the date: the day ALGO holds stays (an empty CELL of the column still means «the default day»)
    flag = _text(rec.get("none")).strip().casefold()
    if flag and flag not in YES:
        raise _RowError("NONE_NOT_YES", "«Без остатка»: напишите «да» или оставьте пусто")
    has_values = any(x is not None for x in (paid, amount, debt_on, lessons))
    if flag and has_values:
        raise _RowError("ROW_CONFLICT", "«Без остатка» вместе с «Оплачено до» / долгом: оставьте что-то одно")
    base = {"membership_id": str(match.m.id), "version": match.version}
    if flag:
        if match.left or not match.editable:
            return OpeningBatchItem(**base, clear=True)
        if match.first_day >= start:
            # joined AFTER the start: the floor of an opening is his first day, «оплачено до» = start - 1 is out of range (OPENING_RANGE) and
            # there is nothing to review - no change (an opening that exists is cleared)
            return OpeningBatchItem(**base, clear=True) if match.opening is not None else None
        return OpeningBatchItem(**base, paid_until=start - timedelta(days=1))
    if not has_values and match.opening is not None:
        return OpeningBatchItem(**base, clear=True)
    if not has_values:
        return None
    return OpeningBatchItem(**base, paid_until=paid, debt_amount=amount, debt_on=debt_on, lessons_left=lessons)

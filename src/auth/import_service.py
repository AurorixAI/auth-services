"""
ALGO — Bulk import (xlsx).

A learning center that already has students/groups on paper can fill
one .xlsx workbook (2 sheets: Группы / Ученики) and load everything
at once instead of typing records one by one. Teachers are managed separately
via the UI — groups may reference an existing teacher by email.

Flow (all under require_org_admin — owner/admin):
    GET  /org/import/template  → this module generates the .xlsx skeleton.
    POST /org/import/preview   → import_ops: parse (this module) + validate, return a dry-run report
                                 (nothing is written).
    POST /org/import/commit    → import_ops: parse + validate again, then write EVERYTHING
                                 in a single transaction (all-or-nothing).

Key data-model facts this module respects (see src/models/auth.py):
  * Students are login-less rows — created directly.
  * Teachers are NOT imported here — add them via the org UI first. A group
    may optionally reference an existing org member by email.
  * There is no direct student↔teacher link — it flows through the group
    (student → group → group.teacher_id). So the workbook ties them via the
    group's name.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import zipfile
from io import BytesIO
from xml.etree import ElementTree
from typing import Optional

from pydantic import BaseModel
from . import business_clock as bc
from . import excel_names as en
from . import import_limits as limits
from . import xlsx_style as xs
from src.core.uz_files import say

logger = logging.getLogger(__name__)

# ── Sheet + column names (the template we dictate) ──────────────────────────
# UZ-P5: every name lives ONCE, in the table ``excel_names.TABLE`` (Russian + Uzbek); the Russian constants below are what they were (the answers, the tests and the plan speak them),
# the file we write now takes ``en.name(key)`` (Uzbek for a person who works in Uzbek), the file we read knows both.
SHEET_GROUPS = en.ru("sheet_groups")
SHEET_STUDENTS = en.ru("sheet_students")
SHEET_INSTRUCTIONS = en.ru("sheet_info")

# Column headers per sheet (keys of the table). "*" marks required — stripped when matching.
KEYS_GROUPS = ("group_name", "class_group", "teacher_email", "max_students")
KEYS_STUDENTS = ("last", "first", "class_student", "phone", "group", "comment", "paid", "debt", "debt_on")   # LOGIC-A (decision 1): the opening balance of the student in the group
COLS_GROUPS = [en.ru(k) for k in KEYS_GROUPS]
COLS_STUDENTS = [en.ru(k) for k in KEYS_STUDENTS]


# ════════════════════════════════════════════════════════════════════════════
# Response models (feature-local — kept out of the shared schemas.py)
# ════════════════════════════════════════════════════════════════════════════
class ImportIssue(BaseModel):
    sheet: str
    row: int          # 1-based Excel row (header = 1)
    field: Optional[str] = None
    level: str        # "error" | "warning"
    message: str


class ImportCounts(BaseModel):
    teachers_new: int = 0
    teachers_existing: int = 0
    groups_new: int = 0
    groups_existing: int = 0
    students_new: int = 0
    students_existing: int = 0
    openings: int = 0  # LOGIC-A: opening balances that the commit writes (the rows with «оплачено до» / «долг»)


class ImportPreviewResponse(BaseModel):
    ok: bool                       # True → no blocking errors, safe to commit
    counts: ImportCounts
    issues: list[ImportIssue]
    # Small samples for the preview UI (not the full data)
    teachers_preview: list[dict] = []
    groups_preview: list[dict] = []
    students_preview: list[dict] = []


class TeacherCredential(BaseModel):
    full_name: str
    email: str
    role: str
    temp_password: str


class ImportCommitResponse(BaseModel):
    ok: bool
    counts: ImportCounts
    issues: list[ImportIssue]
    # Shown ONCE — temp passwords for freshly created teacher accounts.
    credentials: list[TeacherCredential] = []


# ════════════════════════════════════════════════════════════════════════════
# Parsing
# ════════════════════════════════════════════════════════════════════════════
@dataclass
class ParsedRow:
    row: int
    data: dict


@dataclass
class ParsedWorkbook:
    groups: list[ParsedRow] = field(default_factory=list)
    students: list[ParsedRow] = field(default_factory=list)
    fatal: Optional[str] = None  # set if the file itself is unreadable/wrong
    unknown: list = field(default_factory=list)  # UZ-P5: [(letter, header)] of the columns of «Ученики» with data that nobody reads (a warning of the plan)


_norm_header = en.norm_header      # UZ-P5: no '*', every space (a line break, a non-breaking one) is one, case and the sign of the apostrophe do not matter


def _cell(v) -> str:
    """Normalize a data cell to a trimmed string ('' for blank)."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


# Older templates called the column «Email учителя»: both headers are accepted (normalised header -> the normalised header of the current template)
HEADER_ALIASES = {en.norm_header(old): en.internal(key) for key, olds in en.ALIASES.items() for old in olds}
EXAMPLE_MARK = en.ru("example")       # the grey example row of the template carries this text (or the Uzbek one) in its last column; the importer ignores that row; ONE constant (``xlsx_style.EXAMPLE_MARK`` is this)
NOTE_HEADER = en.ru("note")           # the header of that last column (it holds nothing else and is never read as data)


def _is_example(cells) -> bool:
    """A row that carries the mark «пример — удалите» / «namuna — oʻchiring» (any dash, any case, any apostrophe) in any cell is the example of the template, never data."""
    return any(en.is_mark(getattr(cell, "value", cell), "example") for cell in cells)


def _read_sheet(ws, keys: tuple, sheet_key: str, unknown: Optional[list] = None) -> list[ParsedRow]:
    """Map columns by header name (order-independent, tolerant of extras); the example row of the template is skipped.

    A column is a key of ``excel_names.TABLE`` in either language; the data of a row is stored by the inner key (the normalised Russian header). Two columns of ONE key refuse the file
    (nobody can tell which of the two to believe). ``unknown`` (a list) gets ``(letter, header)`` of every column that holds data and that nobody reads.
    The sheet is streamed (read-only workbook): at most ``MAX_IMPORT_ROWS`` data rows are kept; a longer sheet is refused (422).
    ``ws.iter_rows`` pads skipped rows, so the position in the iteration is the Excel row (the header is row 1).
    """
    if hasattr(ws, "reset_dimensions"):
        ws.reset_dimensions()  # a read-only sheet trusts the <dimension> tag of the file; a wrong one silently drops rows and columns
    rows_iter = ws.iter_rows(values_only=True)
    try:
        header_cells = next(rows_iter)
    except StopIteration:
        return []

    found, twins = en.match_columns(header_cells, keys)
    if twins:
        key, first, second = twins[0]
        raise limits.ImportFileRejected(en.twice_column_text(sheet_key, _shown(header_cells[first]), en.column_letter(first), _shown(header_cells[second]), en.column_letter(second)), "COLUMN_TWICE")
    col_map = {idx: en.internal(key) for idx, key in found.items()}
    unread = {idx for idx, cell in enumerate(header_cells) if idx not in found and en.norm_header(cell) and en.norm_header(cell) not in _NOTE_HEADERS}

    out: list[ParsedRow] = []
    with_data: set = set()
    for excel_row, cells in enumerate(rows_iter, start=2):
        if excel_row > limits.MAX_SCANNED_ROWS:
            raise limits.ImportFileRejected(limits.TOO_MANY_ROWS.format(sheet=ws.title))
        if _is_example(cells):
            continue  # the grey example row of the template
        if unknown is not None:
            with_data.update(idx for idx in unread if idx < len(cells) and _cell(cells[idx]))
        values = {}
        any_value = False
        for idx, key in col_map.items():
            val = _cell(cells[idx] if idx < len(cells) else None)
            if val:
                any_value = True
            values[key] = val
        if not any_value:
            continue  # skip fully-blank rows
        if len(out) >= limits.MAX_IMPORT_ROWS:
            raise limits.ImportFileRejected(limits.TOO_MANY_ROWS.format(sheet=ws.title))
        out.append(ParsedRow(row=excel_row, data=values))
    if unknown is not None:
        unknown.extend((en.column_letter(idx), _shown(header_cells[idx])) for idx in sorted(with_data))
    return out


_NOTE_HEADERS = frozenset(en.norm_header(t) for t in en.texts("note"))      # «Пометка» / «Eslatma»: the grey column of the template, never data


def _shown(cell) -> str:
    """A header as the person typed it (for a message): one line, no stars at the end."""
    return re.sub(r"\s+", " ", str(cell)).strip()


def parse_workbook(data: bytes) -> ParsedWorkbook:
    """Read the two sheets of the template (either language: each sheet and each column is known by itself). A file that cannot be an import at all (not an xlsx, a zip bomb, too many
    sheets / rows, two sheets or two columns of one meaning) raises ``ImportFileRejected`` (the route answers 422); a readable file without the sheets comes back with ``fatal`` set."""
    from openpyxl import load_workbook

    limits.check_zip(data)
    result = ParsedWorkbook()
    try:
        wb = load_workbook(BytesIO(data), data_only=True, read_only=True)
    except Exception:
        raise limits.ImportFileRejected(limits.UNREADABLE) from None
    try:
        if len(wb.sheetnames) > limits.MAX_IMPORT_SHEETS:
            raise limits.ImportFileRejected(limits.TOO_MANY_SHEETS)
        sheets = {}
        for key in ("sheet_groups", "sheet_students"):
            titles = en.sheets_of(wb.sheetnames, key)
            if len(titles) > 1:
                raise limits.ImportFileRejected(en.twice_sheet_text(key, titles[0], titles[1]), "SHEET_TWICE")
            sheets[key] = titles[0] if titles else None
        missing = [en.name(k) for k in ("sheet_groups", "sheet_students") if sheets[k] is None]
        if missing:
            names = ", ".join(missing)
            result.fatal = f"В файле нет обязательных вкладок: {names}. Скачайте актуальный шаблон."      # a phrase with a name inside, not a glue of pieces: the names of the person's language have no Cyrillic
            return result

        result.groups = _read_sheet(wb[sheets["sheet_groups"]], KEYS_GROUPS, "sheet_groups")
        result.students = _read_sheet(wb[sheets["sheet_students"]], KEYS_STUDENTS, "sheet_students", result.unknown)
        return result
    except limits.ImportFileRejected:
        raise
    except (zipfile.BadZipFile, KeyError, ValueError, OSError, EOFError, ElementTree.ParseError):
        raise limits.ImportFileRejected(limits.UNREADABLE) from None
    finally:
        wb.close()


# ════════════════════════════════════════════════════════════════════════════
# Validation → plan
# ════════════════════════════════════════════════════════════════════════════
# Normalized-header keys (must match _norm_header of the COLS_* entries)
K_LAST = en.internal("last")
K_FIRST = en.internal("first")
K_GROUP_NAME = en.internal("group_name")
K_CLASS = en.internal("class_group")
K_TEACHER_EMAIL = en.internal("teacher_email")
K_MAX_STUDENTS = en.internal("max_students")
K_STUDENT_CLASS = en.internal("class_student")
K_PHONE = en.internal("phone")
K_GROUP = en.internal("group")
K_COMMENT = en.internal("comment")
K_PAID_UNTIL = en.internal("paid")
K_DEBT = en.internal("debt")
K_DEBT_ON = en.internal("debt_on")


def _parse_class_level(raw: str) -> Optional[int]:
    if not raw:
        return None
    try:
        return int(float(raw))
    except (ValueError, OverflowError):          # m7: «inf» / «1e999» are not a class
        return None


_DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d.%m.%y", "%d-%m-%Y")


def _parse_date(raw: str) -> Optional[date]:
    """An Excel date cell (read as text by ``_cell``): ``2026-10-31`` / ``2026-10-31 00:00:00`` / ``31.10.2026`` / ``31/10/2026``."""
    raw = (raw or "").strip()
    if not raw:
        return None
    raw = raw.split(" ")[0].split("T")[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ValueError(raw)


def _parse_money(raw: str) -> Optional[int]:
    text = re.sub(r"[\s\u00a0\u202f]", "", (raw or "")).replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
        if not math.isfinite(value) or value != int(value):       # m7: inf / nan / 1e999 are a row error (never an OverflowError -> 500)
            raise ValueError(raw)
        return int(value)
    except (ValueError, OverflowError):
        raise ValueError(raw) from None


def parse_opening(d: dict, row: int, *, accounting_start: date, enrol_day: date, err, warn):
    """LOGIC-A: the opening-balance columns G-I of a student row -> ``(ok, paid_until, debt_amount, debt_on)``.  ``ok=False`` = a blocking error
    (already reported through ``err``).  Used by LOGIC-B's ``import_ops.build_plan`` (the legacy plan is deleted: Wave D-B DM-002)."""
    paid_until = debt_amount = debt_on = None
    if not any(d.get(k) for k in (K_PAID_UNTIL, K_DEBT, K_DEBT_ON)):
        return True, None, None, None
    try:
        raw_paid, raw_debt, raw_on = _parse_date(d.get(K_PAID_UNTIL, "")), _parse_money(d.get(K_DEBT, "")), _parse_date(d.get(K_DEBT_ON, ""))
    except ValueError as bad:
        err(SHEET_STUDENTS, row, "Остаток", f"Не удалось прочитать дату или сумму остатка: '{bad}'")
        return False, None, None, None
    if raw_debt is not None and not 1 <= raw_debt <= 10_000_000_000:
        err(SHEET_STUDENTS, row, "Долг, сум", "Долг: от 1 до 10 000 000 000 сум")
        return False, None, None, None
    if raw_on is not None and raw_debt is None:
        warn(SHEET_STUDENTS, row, "Долг на дату", "Указана дата долга без суммы — дата пропущена.")
    floor = max(enrol_day, accounting_start - timedelta(days=1))   # S0: the same L as ``OpeningService.floor_of``
    if raw_paid is not None and raw_paid < floor:
        warn(SHEET_STUDENTS, row, "Оплачено до (дата)", "«Оплачено до» раньше даты зачисления или начала учёта — остаток пропущен.")
        raw_paid = None
    if raw_paid is not None and raw_paid > enrol_day + timedelta(days=366):
        warn(SHEET_STUDENTS, row, "Оплачено до (дата)", "«Оплачено до» дальше чем через год — остаток пропущен.")
        raw_paid = None
    if raw_debt is not None:
        day = raw_on or (max(enrol_day, accounting_start) - timedelta(days=1))   # default: the day before the enrolment / the accounting start
        if day > floor or day < date(2020, 1, 1):
            warn(SHEET_STUDENTS, row, "Долг на дату", "Дата долга должна быть не позже дня зачисления (или дня перед началом учёта) и не раньше 2020 года — долг пропущен.")
        else:
            debt_amount, debt_on = raw_debt, day
    return True, raw_paid, debt_amount, debt_on


# ════════════════════════════════════════════════════════════════════════════
# Public API: preview + commit
# ════════════════════════════════════════════════════════════════════════════
def _today() -> date:
    from . import payment_status as ps

    return ps.business_today()


TEMPLATE_FILE_NAME = "Шаблон_импорта.xlsx"      # the Russian name; ``template_file_name()`` is the one the person gets (the Uzbek one for an Uzbek request)
DATE_HINT = "Формат даты: ДД.ММ.ГГГГ, например 31.10.2026"
PHONE_HINT = "Телефон с кодом страны: +998901234567"
INSTRUCTION_PARAGRAPHS = (
    "Заполните две вкладки: «Группы» и «Ученики». Колонки со звёздочкой (*) обязательные. Серая строка в каждой вкладке — пример заполнения: её можно "
    "удалить, а если оставить, ALGO её пропустит (в последней колонке у неё написано «пример — удалите»).",
    "1) Группы — «Название группы» обязательно. «Почта учителя» необязательна; если указана, учитель должен уже существовать в центре (добавьте его "
    "через интерфейс). Класс — число от 1 до 11. Старый шаблон с колонкой «Email учителя» тоже принимается.",
    "2) Ученики — Фамилия, Имя и Класс (1–11) обязательны. Телефон — по желанию, с кодом страны: +998901234567. «Группа» — название из вкладки «Группы» "
    "или группы, которая уже есть в центре (ученик попадёт в эту группу). Один ученик — одна строка.",
    "«Оплачено до (дата)», «Долг, сум», «Долг на дату» — необязательно: что было ДО запуска в ALGO. Даты пишите так: ДД.ММ.ГГГГ, например 31.10.2026. "
    "«Оплачено до» — ученик уже заплатил до этой даты (эти дни не считаются и не превращаются в аванс). «Долг» — сколько он был должен; дата долга по "
    "умолчанию — день перед зачислением. Остатки вносят владелец и администратор с доступом к деньгам. "
    "В группе с расписанием оплата ученика начинается с ближайшего занятия; оплаченное раньше или долг укажите в колонках «Оплачено до (дата)», «Долг, сум» и «Долг на дату».",
    "Повторная загрузка безопасна: группы сверяются по названию, ученики — по ФИО и телефону; существующие не дублируются.",
)


def template_file_name() -> str:
    return say(TEMPLATE_FILE_NAME)


def build_template_xlsx() -> bytes:
    """The template of the import in the house style (``xlsx_style``): «Инструкция» FIRST as ordinary text, then «Группы» and «Ученики», each with the header on
    row 1 (the importer reads the headers by their text), one grey example row marked «пример — удалите» (the importer ignores it) and format hints for the dates
    and the phones (a comment on the header, a prompt on the cell, the number format of the column).

    UZ-P5: for a person who works in Uzbek (``uz_files.uzbek_file``) every name is the Uzbek one of ``excel_names.TABLE`` and every phrase of the server is said by ``say``; the Russian file is the
    same, byte for byte, as before. Columns are found by their KEY, never by the Russian text."""
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.utils import get_column_letter
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    sheet_groups = en.name("sheet_groups")

    # ── Инструкция ───────────────────────────────────────────────────────────
    ws_info = wb.active
    ws_info.title = en.name("sheet_info")
    ws_info.column_dimensions["A"].width = 110
    xs.put(ws_info, 1, 1, say("Импорт данных в ALGO — как заполнять"), font=xs.FONT_TITLE, alignment=xs.ALIGN_LEFT)
    ws_info.row_dimensions[1].height = 21
    for i, text in enumerate(INSTRUCTION_PARAGRAPHS, start=3):
        text = say(text)
        xs.put(ws_info, i, 1, text, font=xs.FONT_BODY, alignment=xs.ALIGN_LEFT_TOP)
        lines = xs.lines_needed(text, 110)
        if lines > 1:
            ws_info.row_dimensions[i].height = xs.LINE_HEIGHT * lines
    xs.print_setup(ws_info, header=None)

    example_date = bc.business_today().replace(day=1) - timedelta(days=1)          # the last day of the previous month: a date that is always «before»

    LAST_ROW = limits.MAX_IMPORT_ROWS + 2      # the dropdowns and the checks of the cells reach the last row a file may have (the header, the example row and the rows up to the limit)

    def data_sheet(sheet_key: str, keys: tuple, example: list, date_keys: tuple = (), phone_key: Optional[str] = None):
        ws = wb.create_sheet(en.name(sheet_key))
        headers = [*(en.name(k) for k in keys), en.name("note")]
        xs.header_row(ws, 1, headers)
        xs.example_row(ws, 2, [*example, en.name("example")])
        for i, key in enumerate([*keys, "note"], start=1):
            letter = get_column_letter(i)
            if key in date_keys:
                ws.column_dimensions[letter].number_format = xs.DATE
                ws.cell(row=2, column=i).number_format = xs.DATE
                ws.cell(row=1, column=i).comment = Comment(say(DATE_HINT), "ALGO", width=260, height=60)
            if key == phone_key:
                ws.column_dimensions[letter].number_format = "@"
                ws.cell(row=2, column=i).number_format = "@"
                ws.cell(row=1, column=i).comment = Comment(say(PHONE_HINT), "ALGO", width=260, height=60)
        ws.freeze_panes = "A2"
        return ws, [*keys, "note"]

    def prompt(ws, columns: list, names: tuple, dv: "DataValidation") -> None:
        ws.add_data_validation(dv)
        for i, key in enumerate(columns, start=1):
            if key in names:
                letter = get_column_letter(i)
                dv.add(f"{letter}3:{letter}{LAST_ROW}")

    # ── Группы ───────────────────────────────────────────────────────────────
    ws_g, _cols_g = data_sheet("sheet_groups", KEYS_GROUPS, [say("Алгебра-9А"), 9, "a.karimov@example.com", 25])
    dv_class_g = DataValidation(type="whole", operator="between", formula1=1, formula2=11, allow_blank=True)
    ws_g.add_data_validation(dv_class_g)
    dv_class_g.add(f"B3:B{LAST_ROW}")

    # ── Ученики ──────────────────────────────────────────────────────────────
    ws_s, cols_s = data_sheet(
        "sheet_students", KEYS_STUDENTS,
        [say("Усмонова"), say("Малика"), 9, "+998901234567", say("Алгебра-9А"), None, example_date, None, None],
        date_keys=("paid", "debt_on"), phone_key="phone")
    dv_class_s = DataValidation(type="whole", operator="between", formula1=1, formula2=11, allow_blank=False)
    ws_s.add_data_validation(dv_class_s)
    dv_class_s.add(f"C3:C{LAST_ROW}")
    prompt(ws_s, cols_s, ("paid", "debt_on"), DataValidation(
        type="date", operator="greaterThanOrEqual", formula1="DATE(2000,1,1)", allow_blank=True, showInputMessage=True, promptTitle=say("Дата"),
        prompt=say("ДД.ММ.ГГГГ, например 31.10.2026"), showErrorMessage=True, errorTitle=say("Дата"), error=say("Нужна дата в формате ДД.ММ.ГГГГ")))
    prompt(ws_s, cols_s, ("phone",), DataValidation(
        type="textLength", operator="lessThanOrEqual", formula1=20, allow_blank=True, showInputMessage=True, promptTitle=en.name("phone"),
        prompt=say("+998901234567 (с кодом страны)")))

    # Group-name dropdown in Ученики, sourced from Группы!A (via defined name); the example group of the first row is part of the list - harmless.
    wb.defined_names.add(
        DefinedName("group_names", attr_text=f"'{sheet_groups}'!$A$2:$A${LAST_ROW}")
    )
    dv_group = DataValidation(type="list", formula1="group_names", allow_blank=True)
    ws_s.add_data_validation(dv_group)
    dv_group.add(f"E3:E{LAST_ROW}")

    mark = en.name("example")
    for ws in (ws_g, ws_s):
        xs.autosize(ws, header_row_number=1, last_col=ws.max_column, min_width=14)
        ws.column_dimensions[get_column_letter(ws.max_column)].width = max(ws.column_dimensions[get_column_letter(ws.max_column)].width or 0, len(mark) + 2)
        xs.print_setup(ws, header=1)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()

"""
ALGO - Payroll sheets as an Excel workbook (N13 P3), in the house style (``xlsx_style``).  ``openpyxl``; one sheet per teacher.

The layout follows the partner's table: group, lesson type, lesson time, student, price, percent, the lesson dates as columns (real dates; 1 = counted,
0 = not counted in red, "Ув.?" on yellow = excused, waiting for a decision, grey = counted but not paid), then counted / not paid / (included, only when the
owner used it) / earned and the blue total row.  Below the table: the blue block «Заработано / Выплачено / К выплате», the payouts (date and method) and the
legend of the codes.  Values are plain numbers, dates and text - no formulas, so any viewer shows the same figures.

A month export starts with a sheet «Итого»: one blue table teacher -> earned -> paid -> to pay with a total row; the teachers without a saved sheet are
listed there with a note; the sheet names are unique even for namesakes.

Text that comes from the database (names, groups, notes) is data, never a formula: a cell whose text
starts with ``= + - @`` (or a tab / CR) gets a leading apostrophe and is stored as a string.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from io import BytesIO
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from openpyxl import Workbook
from openpyxl.comments import Comment

from src.core.uz_files import say

from . import business_clock as bc
from . import centre_policy
from . import payroll_engine as engine
from . import xlsx_style as xs
from .payments_statement_texts import method_label

XLSX_MIME = xs.SPREADSHEET_MIME

MONTHS = (
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
)
_BAD_SHEET_CHARS = re.compile(r"[\\/?*\[\]:]")

MONEY = xs.MONEY
PERCENT_WHOLE = xs.PERCENT
PERCENT_FRACTION = xs.PERCENT_FRACTION
SUMMARY_SHEET = "Итого"
UNSAVED_NOTE = "зарплата за месяц не сохранена — в итог не вошла"

HEADERS_LEFT = ["Группа", "Тип занятий", "Время урока", "Ученик", "Цена в месяц", "Процент"]
HEADER_COUNTED, HEADER_UNPAID, HEADER_INCLUDED, HEADER_EARNED = "Засчитано уроков", "Не оплачено уроков", "Включено в расчёт", "Заработано"
BLOCK_HEADERS = ("Заработано", "Выплачено", "К выплате")
WORD_AHEAD, WORD_MORE = "Выплачено вперёд", "Выплачено больше на"      # the dictionary (LESSONS 109): an OPEN month has been paid ahead, a CLOSED one has been paid more
OVER_WORDS = (WORD_AHEAD, WORD_MORE)
LEGEND_HEAD = "Обозначения: 1 — урок засчитан · 0 — не засчитан (уважительная причина подтверждена) · Ув.? — уважительная причина, ждёт решения владельца · ждёт решения — дополнительный урок: включать ли его в зарплату, ещё не решено (в «Заработано» не входит) · не включён — дополнительный урок не входит в зарплату · "
LEGEND_TAIL_ALONE = "пусто — ученика в группе не было"                   # the end of the legend of a sheet that has no grey cell (nothing before it)
LEGEND_TAIL = " · " + LEGEND_TAIL_ALONE
LEGEND_GREY = "серая 1 — засчитан, но ученик не заплатил (в «Заработано» не входит)"          # the column «Включено в расчёт» is not in the file
LEGEND_GREY_INCLUDED = "серая 1 — засчитан, но ученик не заплатил (в «Заработано» входит только с «да» в колонке «Включено в расчёт»)"


def basis_caption(words: Sequence[str]) -> str:
    """«Основа: за оплаченные уроки» - the caption of a sheet and of a month in BOTH modes (the months of one centre may be on different bases); ``words`` = ``pay_basis_words`` of the sheets, the words
    of the server (``payroll_service.basis_words``), never made here."""
    return "Основа: " + " / ".join(dict.fromkeys(words))


def _price_base_tail(sheets: Sequence[Mapping[str, Any]]) -> str:
    """ALGO-64: « · процент от цены группы» after the basis in the caption of a month paid from the price of the group (the words of the server, ``price_base_words``); a month paid from the price of the student has no tail (the file is as it was)."""
    grouped = [s for s in sheets if s.get("price_base") == "group"]
    return f" · {grouped[0]['price_base_words']}" if grouped else ""


def legend_line(show_included: bool, show_unpaid: bool = True) -> str:
    """The legend names the column «Включено в расчёт» only when the file has it; a sheet of a month paid «за все проведённые уроки» has no grey cell and no column «Не оплачено уроков» - no word about them."""
    if not show_unpaid:
        return LEGEND_HEAD + LEGEND_TAIL_ALONE
    return LEGEND_HEAD + (LEGEND_GREY_INCLUDED if show_included else LEGEND_GREY) + LEGEND_TAIL


SUMMARY_NOTE = "Листы по учителям — дальше в этом файле. «К выплате» = заработано − выплачено."
FREEZE_COL = 5                   # the group, the type, the time and the student stay on the screen


_WHITESPACE = re.compile(r"[\t\r\n]")
_CONTROL = xs._CONTROL   # MN-44: one definition (xlsx_style)


def clean_text(value: Any) -> str:
    """Text for a worksheet: tab / CR / LF become a space, characters XML cannot hold are dropped."""
    return _CONTROL.sub("", _WHITESPACE.sub(" ", "" if value is None else str(value)))


def local_time(moment: Optional[str]) -> str:
    """``2026-09-30T20:30:00`` (naive UTC, as stored) -> ``01.10.2026 01:30`` (Tashkent)."""
    if not moment:
        return ""
    return bc.utc_to_business_wall(datetime.fromisoformat(moment)).strftime("%d.%m.%Y %H:%M")   # MN-44: one UTC -> Tashkent conversion


def _put(ws, row: int, column: int, value: Any, **style: Any):
    """Write a cell; text is cleaned (tab / CR / LF -> space) and stored as a string; ``xs.put`` marks one that starts with = + - @ (no apostrophe in the text)."""
    if isinstance(value, str):
        value = clean_text(value)
    return xs.put(ws, row, column, value, **style)


def _price_note(line: Mapping[str, Any]) -> Optional[str]:
    """The comment of the price cell: a price that changed inside the month (with the steps), or an individual one."""
    if line.get("fee_overridden"):
        return None  # the owner wrote this sum on the sheet; nothing to explain
    parts: List[str] = []
    if line.get("price_changed"):
        steps = []
        for step in line.get("price_steps") or ():
            day = date.fromisoformat(step["date"])
            amount = step.get("amount")
            steps.append(f"с {day:%d.%m}: " + ("не задана" if amount is None else f"{amount:,}".replace(",", " ") + " сум"))
        parts.append("Цена менялась в этом месяце — " + "; ".join(steps))
    if line.get("price_student_text"):
        parts.append(str(line["price_student_text"]))    # ALGO-64: a month paid from the price of the group - the words of the server under the price on the screen
    elif line.get("price_source") == "override":
        parts.append("Индивидуальная цена ученика")
    return clean_text(". ".join(parts)) or None


def sheet_title(name: Optional[str], taken: Sequence[str]) -> str:
    """A worksheet name: at most 31 characters, none of ``\\ / ? * [ ] :``, not starting or ending with ``'``, unique."""
    word = say("Преподаватель")                                                  # the name of a teacher is as typed, the word of the server is in the language of the file
    base = _BAD_SHEET_CHARS.sub(" ", clean_text(name) or word).strip().strip("'").strip() or word
    base = base[:31].strip().strip("'") or word
    candidate, n = base, 1
    while candidate.casefold() in {t.casefold() for t in taken}:
        n += 1
        suffix = f" ({n})"
        candidate = base[: 31 - len(suffix)] + suffix
    return candidate


def month_title(month: str) -> str:
    """``2026-10`` -> «октябрь 2026» (inside a sentence)."""
    year, number = month.split("-")
    return f"{MONTHS[int(number) - 1]} {year}"


def _columns(sheet: Mapping[str, Any]) -> Tuple[List[Tuple[str, int]], Dict[Tuple[str, str, str], int]]:
    """Date columns of the whole sheet: ``(day, k)`` where k numbers the lessons of one group on one day.

    Returns the sorted column keys and ``{(group_id, day, lesson_id): index}``.
    """
    keys = set()
    where: Dict[Tuple[str, str, str], Tuple[str, int]] = {}
    for block in sheet["groups"]:
        per_day: Dict[str, int] = {}
        for item in block["dates"]:
            k = per_day.get(item["date"], 0)
            per_day[item["date"]] = k + 1
            keys.add((item["date"], k))
            where[(block["group_id"], item["date"], item["lesson_id"])] = (item["date"], k)
    ordered = sorted(keys)
    index = {key: i for i, key in enumerate(ordered)}
    return ordered, {k: index[v] for k, v in where.items()}


def _balance(payout: Optional[Mapping[str, Any]], total: int) -> Tuple[int, int, int, str]:
    """``(earned, paid, to pay, header of the third cell)`` of a sheet: no negative number - a payout above the pay is told by the words «Выплачено вперёд» (an open month) / «Выплачено больше на» (a closed one)."""
    if not payout:
        return int(total), 0, int(total), BLOCK_HEADERS[2]
    balance = int(payout["balance"])
    # R3 3: ``target`` is the total AFTER the advance of the earlier months; «Заработано» stays the whole earned sum, the advance is a line of its own (``advance_lines``)
    word = BLOCK_HEADERS[2] if balance >= 0 else (WORD_AHEAD if payout.get("basis") == "fresh" else WORD_MORE)
    return int(payout["target"]) + int(payout.get("carry_used") or 0), int(payout["paid"]), abs(balance), word


def _sum(amount: Any) -> str:
    """``125 000 сум`` - every sum in a sentence has its unit (LESSONS 109)."""
    return f"{int(amount):,}".replace(",", " ") + " сум"


def _word(text: str) -> str:
    """A word of the server as it stands in the code (a twin of ``phrases_files`` says THAT literal in Uzbek: a short word like «да» is in the dictionary of several places and the text alone is not enough)."""
    return text


def _word_sum(word: str, amount: Any) -> str:
    """«Выплачено вперёд 200 000 сум»: the word of the balance and the sum (a function of its own: in Uzbek a colon stands between them, a twin of ``phrases_files`` writes it)."""
    return f"{word} {_sum(amount)}"


def advance_lines(payout: Optional[Mapping[str, Any]]) -> List[str]:
    """R3 3: the lines about the advance under the blue block: what was taken off this month, what goes on to the next one."""
    lines: List[str] = []
    if payout and int(payout.get("carry_used") or 0):
        lines.append(f"Выплачено больше в прошлом месяце: {_sum(payout['carry_used'])} — вычтено, «К выплате» уменьшена на эту сумму")
    if payout and int(payout.get("advance_out") or 0):
        lines.append(f"Вычтем из следующей выплаты: {_sum(payout['advance_out'])}")
    return lines


def _earned_words(sheet: Mapping[str, Any]) -> str:
    earned, paid, to_pay, word = _balance(sheet.get("payout"), sheet["total_amount"])
    parts = [f"Заработано {_sum(earned)}"]
    if sheet.get("payout"):
        parts += [f"Выплачено {_sum(paid)}", f"{word} {_sum(to_pay)}"]
    if sheet.get("written_off_total"):
        parts.append(f"из них прощено центром: {sheet['written_off_total']} уроков")
    return " · ".join(parts)


def sheet_status(sheet: Mapping[str, Any]) -> str:
    """The second line of the title block: the revision and when it was saved, the month, the note.  The table below is the SAVED sheet; when the data moved
    after the save, the line says the current total too (stage re-walk R2-2а: an open month showed «Начислено сейчас 75 834» on the screen and «Итого 120 834»
    in the Excel without a word that the rows are the saved version)."""
    status = (f"Редакция {sheet['revision']}" + (f" · сохранено {local_time(sheet['updated_at'])}" if sheet.get("updated_at") else "")
              if sheet.get("saved") else "Предварительный расчёт — не сохранён")
    if sheet.get("month_open"):
        status += " · месяц ещё не закончился"
    payout = sheet.get("payout") or {}
    fresh, saved = payout.get("fresh_total"), payout.get("saved_total")
    if sheet.get("saved") and fresh is not None and saved is not None and int(fresh) != int(saved):
        status += (" · в таблице сохранённая версия; начислено на сегодня: " + _sum(fresh)
                   + (" (месяц открыт)" if payout.get("basis") == "fresh" else " — сохраните новую сумму"))
    if sheet.get("note"):
        status += f" · Примечание: {sheet['note']}"
    status += f" · {basis_caption([sheet['pay_basis_words']])}{_price_base_tail([sheet])}"                     # Б9.5: in both modes
    return status


def write_sheet(ws, sheet: Mapping[str, Any]) -> None:
    """One teacher's sheet (``SheetOut.model_dump()``)."""
    columns, column_of = _columns(sheet)
    lines = sheet["lines"]
    show_unpaid = not centre_policy.lesson_counts(sheet["pay_basis"], False)                                # B1 (Б6): a month paid «за все проведённые уроки» has no «не оплачено» - no column, no grey cell
    show_included = show_unpaid and any(line.get("include_unpaid") for line in lines)        # empty in the normal case: only when the owner used it
    first_date_col = len(HEADERS_LEFT) + 1
    last_date_col = first_date_col + len(columns) - 1
    right_col = last_date_col + 1
    included_col = right_col + 2 if show_included else None
    amount_col = right_col + 1 + (1 if show_unpaid else 0) + (1 if show_included else 0)
    width = amount_col
    many_groups = len({line["group_id"] for line in lines}) > 1

    # ---- title block: who and when, the state of the sheet (+ the note), the totals in words
    status = sheet_status(sheet)
    header_row = xs.title_block(ws, [
        clean_text(f"Зарплата — {sheet.get('teacher_name') or 'преподаватель'} · {xs.month_title(sheet['month'])}"),
        clean_text(status), _earned_words(sheet)], width)

    # ---- the header: full words, the lesson days as real dates
    for i, text in enumerate(HEADERS_LEFT, start=1):
        xs.header_cell(ws, header_row, i, text)
    for i, (day, k) in enumerate(columns):
        xs.header_cell(ws, header_row, first_date_col + i, date.fromisoformat(day),
                       number_format=xs.DATE_SHORT if k == 0 else f'DD.MM" ({k + 1})"')
    xs.header_cell(ws, header_row, right_col, HEADER_COUNTED)
    if show_unpaid:
        xs.header_cell(ws, header_row, right_col + 1, HEADER_UNPAID)
    if included_col:
        xs.header_cell(ws, header_row, included_col, HEADER_INCLUDED)
    xs.header_cell(ws, header_row, amount_col, HEADER_EARNED)
    ws.row_dimensions[header_row].height = xs.HEADER_HEIGHT
    ws.freeze_panes = ws.cell(row=header_row + 1, column=FREEZE_COL)

    row = header_row + 1
    current_group: Optional[str] = None
    group_name = ""
    sums = {"counted": 0, "unpaid": 0, "amount": 0}
    unpaid_fill, pending_fill, excused_fill = xs.fill(xs.SERVICE_FILL), xs.fill(xs.PENDING_FILL), xs.fill(xs.WARN_FILL)
    red = xs.font(color="C00000", bold=True)
    grey = xs.font(color=xs.CANCELLED_COLOR)

    def subtotal() -> None:
        """«Итого: группа» in blue (only when the sheet has several groups): the sum of its LINES (a group that changed its type inside the month has two blocks)."""
        nonlocal row
        if current_group is None or not many_groups:
            return
        values = {right_col: sums["counted"], **({right_col + 1: sums["unpaid"]} if show_unpaid else {}), amount_col: sums["amount"]}
        xs.total_row(ws, row, f"Итого: {group_name}", values, width, formats={right_col: "0", **({right_col + 1: "0"} if show_unpaid else {})})
        row += 1

    for line in lines:
        if line["group_id"] != current_group:
            subtotal()
            current_group, group_name = line["group_id"], line["group_name"]
            sums = {"counted": 0, "unpaid": 0, "amount": 0}
            xs.section_row(ws, row, f"{group_name} · {say(engine.LESSON_TYPE_LABELS.get(line['lesson_type'], line['lesson_type']))}", width)
            row += 1
        sums["counted"] += int(line["counted"])
        sums["unpaid"] += int(line["unpaid"])
        sums["amount"] += int(line["amount"])
        left, centre = xs.ALIGN_LEFT_TOP, xs.ALIGN_CENTER_TOP
        _put(ws, row, 1, line["group_name"], font=xs.FONT_BODY, border=xs.BORDER, alignment=left)
        _put(ws, row, 2, say(engine.LESSON_TYPE_LABELS.get(line["lesson_type"], line["lesson_type"])), font=xs.FONT_BODY, border=xs.BORDER, alignment=left)
        _put(ws, row, 3, line.get("lesson_time") or None, font=xs.FONT_BODY, border=xs.BORDER, alignment=centre)
        _put(ws, row, 4, line["student_name"], font=xs.FONT_BODY, border=xs.BORDER, alignment=left)
        fee_cell = _put(ws, row, 5, line.get("monthly_fee"), font=xs.FONT_BODY, border=xs.BORDER, number_format=MONEY, alignment=centre)
        note = _price_note(line)
        if note:
            fee_cell.comment = Comment(say(note), "ALGO", width=320, height=90)
            if line.get("price_changed") and not line.get("fee_overridden"):
                fee_cell.fill = xs.fill(xs.PENDING_FILL)
        percent = float(line["percent"]) if line.get("percent") is not None else None
        _put(ws, row, 6, percent, font=xs.FONT_BODY, border=xs.BORDER, alignment=centre,
             number_format=PERCENT_WHOLE if percent is None or percent == int(percent) else PERCENT_FRACTION)
        for mark in line["marks"]:
            col = first_date_col + column_of[(line["group_id"], mark["date"], mark["lesson_id"])]
            state = mark["state"]
            style = dict(border=xs.BORDER, alignment=xs.ALIGN_CENTER_TOP, font=xs.FONT_BODY)
            if state == engine.NOT_IN_GROUP:
                _put(ws, row, col, None, border=xs.BORDER)
            elif state == engine.EXCUSED_CONFIRMED:
                _put(ws, row, col, 0, **{**style, "font": red, "fill": excused_fill})
            elif state == engine.EXCUSED_PENDING:
                _put(ws, row, col, say("Ув.?"), **{**style, "fill": pending_fill})
            elif state == engine.UNPAID and show_unpaid:
                _put(ws, row, col, 1, **{**style, "fill": unpaid_fill, "font": grey})
            elif state == engine.UNDECIDED:                                  # #154: an additional lesson whose payment is not decided yet (not in the sum)
                _put(ws, row, col, say("ждёт решения"), **{**style, "fill": pending_fill, "font": grey})
            elif state == engine.NO_PAY:
                _put(ws, row, col, say("не включён"), **{**style, "font": grey})
            else:
                _put(ws, row, col, 1, **style)
        for col in range(first_date_col, last_date_col + 1):                 # a day without a mark still has its borders
            ws.cell(row=row, column=col).border = xs.BORDER
        _put(ws, row, right_col, line["counted"], font=xs.FONT_BODY, border=xs.BORDER, alignment=xs.ALIGN_CENTER_TOP)
        if show_unpaid:
            _put(ws, row, right_col + 1, line["unpaid"], font=xs.FONT_BODY, border=xs.BORDER, alignment=xs.ALIGN_CENTER_TOP)
        if included_col:
            _put(ws, row, included_col, say(_word("да")) if line.get("include_unpaid") else None, font=xs.FONT_BODY, border=xs.BORDER, alignment=xs.ALIGN_CENTER_TOP)
        _put(ws, row, amount_col, line["amount"], font=xs.FONT_BODY, border=xs.BORDER, number_format=MONEY, alignment=xs.ALIGN_CENTER_TOP)
        row += 1
    subtotal()

    # ---- the blue «Итого» row of the table
    totals = {right_col: sheet["counted_total"], **({right_col + 1: sheet["unpaid_total"]} if show_unpaid else {}), amount_col: sheet["total_amount"]}
    xs.total_row(ws, row, "Итого", totals, width, formats={right_col: "0", **({right_col + 1: "0"} if show_unpaid else {})})

    # ---- «Заработано / Выплачено / К выплате» (blue) and the payouts
    payout = sheet.get("payout")
    earned, paid, to_pay, word = _balance(payout, sheet["total_amount"])
    row += 2
    for i, header in enumerate((BLOCK_HEADERS[0], BLOCK_HEADERS[1], word) if payout else (BLOCK_HEADERS[0],)):
        xs.header_cell(ws, row, 1 + i, header)
    row += 1
    xs.total_row(ws, row, "", dict(zip((1, 2, 3), (earned, paid, to_pay) if payout else (earned,))), 3 if payout else 1, label_col=1)
    for line in advance_lines(payout):
        row += 1
        _put(ws, row, 1, say(line), font=xs.FONT_NOTE)
    if payout and payout.get("change_text"):
        row += 1
        _put(ws, row, 1, say(payout["change_text"]), font=xs.FONT_NOTE)
    items = [item for item in (payout or {}).get("items") or ()]
    if items:
        row += 2
        xs.header_row(ws, row, ["Дата выплаты", "Способ", "Сумма", "Примечание"], left=(4,))
        for item in items:
            row += 1
            gone = bool(item.get("voided_at"))
            body, quiet = (xs.FONT_CANCELLED, xs.FONT_CANCELLED_NOTE) if gone else (xs.FONT_BODY, xs.FONT_BODY)
            paid_on = item["paid_on"]
            _put(ws, row, 1, paid_on if isinstance(paid_on, date) else date.fromisoformat(str(paid_on)), number_format=xs.DATE, font=body,
                 border=xs.BORDER, alignment=xs.ALIGN_CENTER_TOP)
            _put(ws, row, 2, say(method_label(item.get("method"))), font=body, border=xs.BORDER, alignment=xs.ALIGN_CENTER_TOP)
            _put(ws, row, 3, int(item["amount"]), number_format=MONEY, font=body, border=xs.BORDER, alignment=xs.ALIGN_CENTER_TOP)
            text = (say(f"отменена: {item['void_reason']}") if gone and item.get("void_reason") else say("отменена") if gone else item.get("note") or None)      # the note and the reason are the words of a person
            _put(ws, row, 4, text, font=quiet, border=xs.BORDER, alignment=xs.ALIGN_LEFT_TOP)

    # ---- the legend of the codes of the date columns: one quiet line
    row += 2
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=width)
    _put(ws, row, 1, say(legend_line(show_included, show_unpaid)), font=xs.FONT_NOTE, alignment=xs.ALIGN_LEFT_TOP)

    # ---- widths: from the content; a lesson day is as narrow as its date
    xs.autosize(ws, header_row_number=header_row, last_col=width, min_width=10, wrap_cols=(1, 4),
                fixed={col: 8 for col in range(first_date_col, last_date_col + 1)})
    xs.print_setup(ws, header=header_row)


def _lessons_held(sheet: Mapping[str, Any]) -> int:
    return sum(len(block["dates"]) for block in sheet["groups"])


def write_month_summary(ws, month: str, sheets: Sequence[Mapping[str, Any]], titles: Sequence[str], unsaved: Sequence[Mapping[str, Any]],
                        month_open: Optional[bool], org_name: Optional[str] = None, as_of: Optional[date] = None) -> None:
    """The first sheet of a month: one blue table «Учитель | Групп | Уроков проведено | Заработано | Выплачено | К выплате | Примечание», the teachers without a
    sheet (yellow, with a note) and the total row."""
    headers = ["Учитель", "Групп", "Уроков проведено", "Заработано", "Выплачено", "К выплате", "Примечание"]
    width = len(headers)
    rows: List[Tuple[str, Optional[Tuple[int, int, int, int, int]], str]] = []
    totals = [0, 0, 0, 0, 0]
    for sheet in sheets:
        earned, paid, to_pay, word = _balance(sheet.get("payout"), sheet["total_amount"])
        note = (_word_sum(word, to_pay) + (" — покроется начислениями до конца месяца" if word == WORD_AHEAD else " — вычтем из следующей выплаты")) if word in OVER_WORDS else ""
        used = int((sheet.get("payout") or {}).get("carry_used") or 0)
        if used:                                                            # R3 3: the earned sum is whole, the advance of the earlier months is told in the note
            note = (note + " · " if note else "") + f"из прошлого месяца вычтено {_sum(used)}"
        shown_to_pay = 0 if word in OVER_WORDS else to_pay
        values = (len({line["group_id"] for line in sheet["lines"]}), _lessons_held(sheet), earned, paid, shown_to_pay)
        rows.append((sheet.get("teacher_name") or say("Преподаватель"), values, say(note)))
        totals = [a + b for a, b in zip(totals, values)]
    for item in unsaved:
        rows.append((item.get("teacher_name") or say("Преподаватель"), None, say(item.get("note") or UNSAVED_NOTE)))
    status = xs.words_join([f"По состоянию на {xs.date_ru(as_of)}" if as_of else None, f"Учителей: {len(rows)}",
                            f"Не сохранено зарплат: {len(unsaved)}" if unsaved else None, "месяц ещё не закончился" if month_open else None,
                            basis_caption([s["pay_basis_words"] for s in sheets]) + _price_base_tail(sheets) if sheets else None])
    title = f"Зарплата — {xs.month_title(month)}" + (f" · {org_name}" if org_name else "")
    header_row = xs.title_block(ws, [clean_text(title), status,
                                     f"Заработано {_sum(totals[2])} · Выплачено {_sum(totals[3])} · К выплате {_sum(totals[4])}"], width)
    xs.header_row(ws, header_row, headers, left=(1, 7))
    ws.freeze_panes = f"A{header_row + 1}"
    row = header_row
    for name, values, note in rows:
        row += 1
        _put(ws, row, 1, name, font=xs.FONT_BODY, border=xs.BORDER, alignment=xs.ALIGN_LEFT_TOP)
        for col, value in enumerate(values or (None,) * 5, start=2):
            _put(ws, row, col, value, number_format=MONEY if col >= 4 else None, font=xs.FONT_BODY, border=xs.BORDER, alignment=xs.ALIGN_CENTER_TOP)
        _put(ws, row, 7, note or None, font=xs.FONT_NOTE if values is None else xs.FONT_BODY, border=xs.BORDER, alignment=xs.ALIGN_LEFT_TOP)
        if values is None:
            for col in range(1, width + 1):
                ws.cell(row=row, column=col).fill = xs.fill(xs.PENDING_FILL)
    row += 1
    xs.total_row(ws, row, "Итого", dict(zip((2, 3, 4, 5, 6), totals)), width, formats={2: "0", 3: "0"})
    row += 2
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=width)
    _put(ws, row, 1, say(SUMMARY_NOTE), font=xs.FONT_NOTE, alignment=xs.ALIGN_LEFT)
    xs.autosize(ws, header_row_number=header_row, last_col=width, min_width=10, wrap_cols=(1, 7))
    xs.print_setup(ws, header=header_row)


def build_workbook(sheets: Sequence[Mapping[str, Any]], *, summary: Optional[Mapping[str, Any]] = None) -> bytes:
    """A workbook with a worksheet per sheet (``SheetOut.model_dump()``), in the order given.  ``summary`` (a month export) =
    ``{"month": "2026-10", "month_open": bool, "unsaved": [{"teacher_name", "note"}]}`` adds the first sheet «Итого»."""
    workbook = Workbook()
    workbook.remove(workbook.active)
    taken: List[str] = [say(SUMMARY_SHEET)] if summary is not None else []
    titles: List[str] = []
    for sheet in sheets:
        title = sheet_title(sheet.get("teacher_name"), taken)
        taken.append(title)
        titles.append(title)
    if summary is not None:
        write_month_summary(workbook.create_sheet(title=say(SUMMARY_SHEET)), summary["month"], sheets, titles, summary.get("unsaved") or (),
                            summary.get("month_open"), summary.get("org_name"), summary.get("as_of"))
    for sheet, title in zip(sheets, titles):
        write_sheet(workbook.create_sheet(title=title), sheet)
    if not sheets and summary is None:
        workbook.create_sheet(title=say("Пусто"))
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def export_filename(month: str, teacher_name: Optional[str] = None) -> str:
    """``Зарплата_октябрь-2026.xlsx`` / ``Зарплата_Иван_Фамилия_октябрь-2026.xlsx`` (``month`` = ``2026-10``): Russian, no path characters, no control characters."""
    slug = say(xs.month_slug(date(int(month[:4]), int(month[5:7]), 1))) if re.fullmatch(r"\d{4}-\d{2}", month or "") else month
    return xs.file_name(say("Зарплата"), clean_text(teacher_name) if teacher_name else None, slug)

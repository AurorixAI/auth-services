"""
ALGO - the words of the statement FILE (xlsx): a Python mirror of the page's rules, so the file reads exactly like the screen.

The page builds its rows in ``algo-front-int/src/lib/payments-ledger.ts`` (``chargeWords``, ``periodName``, ``closedWords``,
``balanceCell``, ``carryLine``, ``openingBalance``, ``buildStatementItems``) and draws them in
``src/components/payments/statement-view.tsx``.  Every function here keeps the name and the order of the original (snake_case):
when the page changes a sentence, change it here and in ``tests/test_payments_statement_texts.py``.  Pure: no database, no xlsx.
"""
from __future__ import annotations

from src.core.text import cap_first
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import payments_texts as tx

# ---------------------------------------------------------------------------------------------------------- methods

METHOD_LABEL = {
    "cash": "Наличные", "card": "Карта", "bank_transfer": "Перевод", "click": "Click", "payme": "Payme", "other": "Другое",
}
UNKNOWN_METHOD = "Способ не указан"


def method_label(method: Optional[str]) -> str:
    """«Наличные»; a record without a method (or with ``unknown``) reads «Способ не указан»."""
    return METHOD_LABEL.get(method or "", UNKNOWN_METHOD)


BRAND_METHODS = ("click", "payme")


def lower_method(method: Optional[str]) -> str:
    """The method in the middle of a line: «наличные», «карта», «перевод», «другое», «способ не указан»; the brands keep their capitals
    («Click», «Payme»)."""
    label = method_label(method)
    return label if method in BRAND_METHODS else label.lower()


# ----------------------------------------------------------------------------------------------------------- months

MONTH_NAMES = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
MONTH_GENITIVE = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]


def month_key(day: date) -> str:
    """``2026-10``."""
    return f"{day.year:04d}-{day.month:02d}"


def month_title(key: str) -> str:
    """«Сентябрь 2026»."""
    name = MONTH_NAMES[int(key[5:7]) - 1]
    return f"{cap_first(name)} {key[:4]}"


def month_word(key: str) -> str:
    """«сентябрь» (a month inside a sentence)."""
    return MONTH_NAMES[int(key[5:7]) - 1]


def shift_month_key(key: str, delta: int) -> str:
    total = int(key[:4]) * 12 + (int(key[5:7]) - 1) + delta
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def last_day_of(key: str) -> date:
    nxt = shift_month_key(key, 1)
    return date.fromordinal(date(int(nxt[:4]), int(nxt[5:7]), 1).toordinal() - 1)


def is_calendar_month_period(start: date, end: date) -> bool:
    """A period inside one calendar month that starts on its 1st or ends on its last day: it is called by the month."""
    return month_key(start) == month_key(end) and (start.day == 1 or end == last_day_of(month_key(start)))


def month_from_words(key: str, of: str) -> str:
    """«сентября» / «декабря 2025» (the year only when it is not the year of ``of``): the month a balance is carried from."""
    name = MONTH_GENITIVE[int(key[5:7]) - 1]
    return name if key[:4] == of[:4] else f"{name} {key[:4]}"


def date_ru(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def single_month(date_from: Optional[date], date_to: Optional[date]) -> Optional[str]:
    """The month key when ``from`` / ``to`` cover exactly one calendar month (the page's month switcher), else ``None``."""
    if date_from is None or date_to is None:
        return None
    key = month_key(date_from)
    if date_from.day == 1 and date_to == last_day_of(key):
        return key
    return None


def period_label(date_from: Optional[date], date_to: Optional[date]) -> str:
    """The «Период» of the title block: «Октябрь 2026» / «01.10.2026–15.11.2026» / «Все месяцы» (a one-sided range: «с …» / «по …»)."""
    key = single_month(date_from, date_to)
    if key:
        return month_title(key)
    if date_from and date_to:
        return f"{date_ru(date_from)}–{date_ru(date_to)}"
    if date_from:
        return f"с {date_ru(date_from)}"
    if date_to:
        return f"по {date_ru(date_to)}"
    return "Все месяцы"


# ----------------------------------------------------------------------------------------------------------- balance

# ---------------------------------------------------------------------------------------------------------- charges

def price_source_text(source: Optional[str]) -> str:
    if source == "override":
        return "индивидуальная цена"
    if source == "group":
        return "цена группы"
    return "цена не задана"


def part_words(days_text: str) -> str:
    """«с 16.10 (7 уроков из 13)» -> «с 16.10, 7 уроков из 13»; «11 дней из 31» stays."""
    match = re.match(r"^(.*?)\s*\((.*)\)$", days_text.strip(), re.S)
    return f"{match.group(1)}, {match.group(2)}" if match else days_text.strip()


def charge_words(segment) -> Tuple[str, str]:
    """``(title, sub)``: «Август 2026 — неполный месяц (с 28.08, 2 урока из 13)» / «Сентябрь 2026» / «Период 15.09–14.10» /
    «Пакет уроков 25.09–21.10 (12 уроков из 12)»; sub = «цена 500 000 сум в месяц · индивидуальная цена»."""
    if segment.kind == "series":          # LEDGER-FREEZE В: «Новые уроки» - the dates and the price of a lesson are the words of the server (``days_text``)
        return tx.SERIES_TITLE, segment.days_text or ""
    price = segment.price.amount if segment.price else None
    lessons = (segment.lessons.in_part, segment.lessons.in_period) if segment.lessons else None
    return (_charge_title(segment.kind, segment.basis, segment.days_text, lessons, segment.period_from, segment.period_to),
            _charge_sub(segment.kind, price, segment.price.source if segment.price else None))


def _charge_sub(kind: str, price: Optional[int], source: Optional[str]) -> str:
    """``цена 500 000 сум в месяц · индивидуальная цена`` (the quiet line of a charge): a function of its own, the Uzbek twin takes the same plain values."""
    unit = "за пакет" if kind == "package" else "в месяц"
    if price is None:
        return "цена не задана"
    if price == 0:
        return "бесплатно"
    return f"цена {tx.money(price)} {unit} · {price_source_text(source)}"


def _charge_title(kind: str, basis: str, days_text: Optional[str], lessons: Optional[Tuple[int, int]], period_from: date, period_to: date) -> str:
    """The title of a charge (``lessons`` = ``(in_part, in_period)`` of the segment or ``None``)."""
    if days_text:
        part = part_words(days_text)
    elif kind == "package" and lessons:
        n = lessons[1]
        part = f"{lessons[0]} из {n} {'урок' if n % 10 == 1 and n % 100 != 11 else 'уроков'}"
    else:
        part = ""
    span = f"{tx.ddmm(period_from)}–{tx.ddmm(period_to)}"
    if kind == "package":
        return f"{tx.mode_title('lessons')} {span}{f' ({part})' if part else ''}"
    if is_calendar_month_period(period_from, period_to):
        key = month_key(period_from)
        partial = bool(days_text) or basis in ("lessons", "days")
        words = part or f"с {tx.ddmm(period_from)}"
        return f"{month_title(key)} — неполный месяц ({words})" if partial else month_title(key)
    return f"Период {span}{f' ({part})' if part else ''}"


def period_name(start: date, end: date, kind: Optional[str] = None) -> str:
    """«август» / «15.09–14.10» / «пакет 25.09–21.10»: how a period is named inside «за …»."""
    if kind == "package":
        return f"пакет {tx.ddmm(start)}–{tx.ddmm(end)}"
    return month_word(month_key(start)) if is_calendar_month_period(start, end) else f"{tx.ddmm(start)}–{tx.ddmm(end)}"


def closed_words(name: str, kind: Optional[str], line) -> str:
    """«август оплачен» for a month, «период оплачен» / «пакет оплачен» otherwise (the dictionary: a debt is paid off, a month is not «закрыт» - that word is for the pay of a teacher)."""
    if kind == "package":
        return "пакет оплачен"
    return f"{name} оплачен" if is_calendar_month_period(line.period_from, line.period_to) else "период оплачен"


# ------------------------------------------------------------------------------------------------------------ items

@dataclass
class Entry:
    """One row of the table, the page's ``StatementEntry``."""
    seq: int
    type: str
    date: date
    title: str
    sub: Optional[str]
    charged: Optional[int]
    paid: Optional[int]           # money in the «Оплачено» column; negative for a refund or a transfer out
    balance_kind: str
    balance: str
    allocations: List[str] = field(default_factory=list)
    replaced: Optional[str] = None

    @property
    def details(self) -> str:
        """«Подробности»: the quiet line, the correction note, then one line per allocation (the order of the page)."""
        return "\n".join(x for x in [self.sub, self.replaced, *self.allocations] if x)


@dataclass
class Band:
    key: str
    title: str                    # «Октябрь 2026»


@dataclass
class Quiet:
    """A quiet line: a single month without a record."""
    text: str


def advance_line(amount: int, *, closed: bool, period: Optional[str] = None) -> str:
    """ALGO-50: THE words of the line of a payment that left money beyond the begun periods.  A student who no longer studies in the group (a closed membership: a leaving, a transfer) has no «next lessons»: the money that is
    left is «остаток N»; a student who stays has «аванс на следующие уроки — N» (``period``: «аванс на <период> — N»).  The site and the file are written by this one function."""
    if closed:
        return f"остаток {tx.num(amount)}"
    return f"аванс на {period} — {tx.num(amount)}" if period else f"аванс на следующие уроки — {tx.num(amount)}"


def with_advance_text(allocations: List, *, closed: bool, segments: Dict[str, object]) -> List:
    """Д12: the ready line of the advance on every allocation of the statement that lies beyond the begun periods (``bucket == "advance"``) - the site prints it, the file takes the same field (no second builder)."""
    for line in allocations:
        if line.bucket == "advance" or line.segment_id == "advance":
            segment = segments.get(line.segment_id)
            line.advanceText = advance_line(line.amount, closed=closed, period=None if line.segment_id == "advance" else period_name(line.period_from, line.period_to, segment.kind if segment else None))
    return allocations


def build_entries(rows: Sequence, upcoming: Iterable = ()) -> List[Entry]:
    """The rows of the WHOLE statement in the words of the page (``buildStatementItems``, the row part).  The balance after every
    row is the server's; only «осталось» of a period after a payment is recomputed for a statement without the server's remainder."""
    segments: Dict[str, object] = {}
    for row in rows:
        if row.details.segment is not None:
            segments[row.details.segment.id] = row.details.segment
    for segment in upcoming:
        segments[segment.id] = segment
    allocated: Dict[str, int] = {}
    writeoff_seen = False
    out: List[Entry] = []
    for row in rows:
        d = row.details
        # PAY-DUE 10.11: the column «Остаток» says what is open on the ROW itself: the words of the server (``open_text``), nothing is counted here
        base = dict(seq=row.seq, type=row.type, date=row.date, balance_kind=row.open_name or "none", balance=open_cell(row.open_text, row.open_sub))
        if row.type == "charge":
            title, sub = (row.title, row.sub) if row.sub else charge_words(d.segment) if d.segment else (row.title, "")      # TRANSFER-PRORATION П1: a period cut by a stay is told by the line of the server (the page's words: «Стоимость 11.11–02.12» / «за 9 уроков из 13 · цена периода 700 000»), the Excel says the same
            out.append(Entry(title=title, sub=sub or None, charged=int(row.debit), paid=None, **base))
        elif row.type == "payment":
            head = " · ".join(x for x in (f"Оплата{f' № {d.receipt_no}' if d.receipt_no else ''}", lower_method(d.method),
                                          f"внёс {d.created_by_name}" if d.created_by_name else "") if x)
            lines: List[str] = []
            for line in d.allocations:
                if line.amount <= 0:
                    continue
                segment = segments.get(line.segment_id)
                seg_kind = segment.kind if segment else None
                if line.bucket == "advance" or line.segment_id == "advance":
                    lines.append(line.advanceText)          # Д12: the line of the server (``with_advance_text``) - the site and the file say it with ONE builder
                    continue
                name = period_name(line.period_from, line.period_to, seg_kind)
                total = allocated.get(line.segment_id, 0)
                allocated[line.segment_id] = total + int(line.amount)
                outcome = ""
                exact = line.segment_remaining_after
                if exact is not None:
                    # the server's exact remainder of this period right after this piece of money
                    outcome = (f" ({closed_words(name, seg_kind, line)})" if line.closes or exact == 0
                               else f" (осталось {tx.num(exact)})")
                elif segment is not None:
                    off = int(segment.written_off) if writeoff_seen else 0
                    remaining = max(0, int(segment.charge) - total - int(line.amount) - off)
                    outcome = (f" ({closed_words(name, segment.kind, line)})" if line.closes or remaining == 0
                               else f" (осталось {tx.num(remaining)})")
                elif line.closes:
                    outcome = f" ({closed_words(name, None, line)})"
                lines.append(f"за {name} — {tx.num(line.amount)}{outcome}")
            replaced = (f"исправлена: было {tx.num(d.replaces_amount)}" if d.replaces_amount
                        else f"исправление оплаты № {d.replaces_receipt_no}" if d.replaces_receipt_no else None)
            out.append(Entry(title=head, sub=f"комментарий: {d.note}" if d.note else None, charged=None,
                             paid=int(row.credit), allocations=lines, replaced=replaced, **base))
        elif row.type == "writeoff":
            writeoff_seen = True
            title = f"Прощено {tx.money(int(row.credit))}{f' — причина: {d.reason}' if d.reason else ''}{f' · {d.created_by_name}' if d.created_by_name else ''}"
            out.append(Entry(title=title, sub=getattr(d, "text", None) or None, charged=None, paid=int(row.credit), **base))      # PAY-TAILS А7.6: «использовано N сум» next to the sum that was entered
        elif row.type == "refund":
            title = f"Возврат аванса — {lower_method(d.method)}{f' · {d.created_by_name}' if d.created_by_name else ''}"
            out.append(Entry(title=title, sub=f"причина: {d.reason}" if d.reason else None, charged=None,
                             paid=-int(row.outflow), **base))
        elif row.type == "recalc":     # PAY-F: «Перерасчёт: урок 21.10 отменён центром» - money off the next payment, like a write-off
            out.append(Entry(title=row.title, sub=tx.recalc_amount_text(d.recalc.amount) if d.recalc else None, charged=None, paid=int(row.credit), **base))
        elif row.type == "transfer_in":
            out.append(Entry(title=row.title, sub=row.sub, charged=None, paid=int(row.credit), **base))
        elif row.type == "transfer_out":
            out.append(Entry(title=row.title, sub=row.sub, charged=None, paid=-int(row.outflow), **base))
        elif row.type == "opening_debt":
            out.append(Entry(title=row.title or "Долг на начало учёта", sub="до запуска в ALGO", charged=int(row.debit), paid=None, **base))
        else:
            # «Остаток на начало: оплачено до 31.10» and a pause: facts without money
            out.append(Entry(title=row.title or STATEMENT_TYPE_LABEL.get(row.type, row.type), sub=None, charged=None, paid=None, **base))
    return out


STATEMENT_TYPE_LABEL = {
    "charge": "Стоимость", "payment": "Оплата", "writeoff": "Прощено", "refund": "Возврат", "transfer_in": "Деньги ученика перешли из группы",
    "transfer_out": "Деньги ученика перешли в группу", "opening_debt": "Долг на начало учёта", "opening_paid_until": "Оплачено до начала учёта",
    "pause": "Пауза", "recalc": "Перерасчёт",
}


def group_by_month(entries: Sequence[Entry], full_rows: Sequence, month: Optional[str]) -> List[object]:
    """The table as the page draws it: a band per month (in order of appearance) and the rows of the month; for ONE month with no record - the quiet line.
    There is no carry line any more (PAY-DUE 10.11: the column says what is open on the row itself, the total is in the summary)."""
    items: List[object] = []
    keys = [month] if month else list(dict.fromkeys(month_key(e.date) for e in entries))
    for key in keys:
        inside = [e for e in entries if month_key(e.date) == key]
        items.append(Band(key=key, title=month_title(key)))
        if month:
            if not inside:
                items.append(Quiet(text="Записей нет"))
        items.extend(inside)
    return items


def cancel_note(row) -> str:
    """«Отменено: причина · кто» (+ « · заменена оплатой № 18»)."""
    d = row.details
    return (f"Отменено: {row.void_reason or 'причина не указана'}{f' · {row.voided_by_name}' if row.voided_by_name else ''}"
            f"{f' · заменена оплатой № {d.replaced_by_receipt_no}' if d.replaced_by_receipt_no else ''}")


def in_range(day: date, date_from: Optional[date], date_to: Optional[date]) -> bool:
    return (date_from is None or day >= date_from) and (date_to is None or day <= date_to)


def title_line(membership) -> str:
    """Row 1: «Выписка — Иванов Иван · ID A-0042 · Математика 9 · Петрова Анна» (what is missing is left out)."""
    parts = [membership.student_name + (f" · ID {membership.display_id}" if membership.display_id else ""), membership.group_name]
    if membership.teacher_name:
        parts.append(membership.teacher_name)
    return "Выписка — " + " · ".join(p for p in parts if p)


def asof_line(as_of: date, accounting_start: date, date_from: Optional[date], date_to: Optional[date]) -> str:
    """Row 2: «По состоянию на 21.10.2026 · Учёт ведётся с 01.08.2026 · Период: Октябрь 2026»."""
    return (f"По состоянию на {date_ru(as_of)} · Учёт ведётся с {date_ru(accounting_start)} · "
            f"Период: {period_label(date_from, date_to)}")


def totals_line(summary) -> str:
    """Row 3: «Стоимость обучения 1 103 000 · Оплачено 1 153 000 · Прощено 50 000 · Остаток: Аванс 60 000» (the non-zero extras only)."""
    *sums, (balance_label, balance_text) = total_lines(summary)          # UZ-P0 С3: the balance is the LAST tile by construction (the only one that is text), not «the tile whose name is Остаток»
    return totals_text(sums, balance_label, balance_text)


def totals_text(sums: List[Tuple[str, int]], balance_label: str, balance_text: str) -> str:
    """The plain values of the line of the totals, put into words (a function of its own: a twin of ``phrases_files`` writes the Uzbek of it)."""
    parts = [f"{label} {tx.num(value)}" for label, value in sums]
    parts.append(f"{balance_label}: {balance_text}")
    return " · ".join(parts)


UPCOMING_TITLE = "Следующие периоды (ещё не начались)"


def upcoming_line(segment) -> str:
    """«01.11–30.11: оплачено 274 000 сум из 500 000 сум» / «Пакет 25.09–21.10: к оплате 500 000 сум» (``upcomingLine``)."""
    return _upcoming_line_of(segment.kind, segment.period_from, segment.period_to, int(segment.paid), int(segment.charge))


def _upcoming_line_of(kind: str, period_from: date, period_to: date, paid: int, charge: int) -> str:
    span = f"{tx.ddmm(period_from)}–{tx.ddmm(period_to)}"
    period = f"Пакет {span}" if kind == "package" else span
    said = f"оплачено {tx.money(paid)} из {tx.money(charge)}" if paid > 0 else f"к оплате {tx.money(charge)}"
    return f"{period}: {said}"


def open_cell(text: Optional[str], sub: Optional[str]) -> str:
    """The cell «Остаток» of a statement row in the file: the words of the row and, in the same cell, its term («Долг 50 000 сум · срок был 05.11»)."""
    return " · ".join(x for x in (text, sub) if x)


def balance_summary(summary) -> str:
    """The state of the account in the words of the server (PAY-DUE 10.11): «Долг 92 000 сум» / «К оплате 100 000 сум» / both / «Аванс 21 000» (a sum that is already laid on nothing); «0» when nothing is open."""
    parts = [summary.debt_text if int(summary.debt_amount) > 0 else None, summary.due_text if int(summary.due_amount) > 0 else None,
             f"Аванс {tx.num(int(summary.advance))}" if int(summary.advance) > 0 else None]
    return " · ".join(p for p in parts if p) or "0"


def total_lines(summary) -> List[Tuple[str, object]]:
    """The tiles above the statement (``statementTotals``): Стоимость обучения · Оплачено · (Деньги из других групп · Прощено · Перерасчёт ·
    Возвращено · Деньги в другие группы, only when there is something) · Остаток.  The balance is text («Долг 92 000»)."""
    out: List[Tuple[str, object]] = [("Стоимость обучения", int(summary.charged)), ("Оплачено", int(summary.paid))]
    for label, value in (("Деньги из других групп", summary.transferred_in), ("Прощено", summary.written_off),
                         ("Перерасчёт", summary.recalculated), ("Возвращено", summary.refunded), ("Деньги в другие группы", summary.transferred_out)):
        if int(value) > 0:
            out.append((label, int(value)))
    out.append(("Остаток", balance_summary(summary)))
    return out

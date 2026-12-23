"""
ALGO - INCOME-2 («Поступления» v2): the income overview with the comparison, the month collection, the payments journal.

Design: ``artifacts/partner_doc_check/income2_spec.md``.  Reads only; money is never recomputed here - sums of what the ledger
distributed (``billing_ledger.run_ledger`` of every membership, one batch load) and of the payment rows.  Business dates are Tashkent
(``paid_on`` is already a business date; the time of entry is ``created_at`` shown in the business timezone).  A fixed number of
queries whatever the number of payments / memberships.
"""
from __future__ import annotations

import calendar
import csv
import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple
from uuid import UUID

from sqlalchemy import and_, exists, func, or_
from sqlalchemy.orm import Session, aliased

from src.models.auth import Group, MembershipPause, Organization, Student, StudentGroup, StudentPayment, StudentRefund, StudentWriteoff
from src.core import uz_pairs
from src.core.uz_files import say

from . import billing_ledger as bl
from . import ledger_service as ls
from .sql_text import contains
from . import leave_undo
from . import pay_due
from . import payment_status as ps
from . import payments_texts as tx
from . import payments_journal_xlsx as jx
from . import payments_views as pv
from . import business_clock as bc
from .business_clock import BUSINESS_TIMEZONE
from .ops_rules import short_name
from .payments_files import person_name, staff_name
from .payments_income_schemas import (
    CollectionRow,
    DecisionRow,
    DecisionsPage,
    IncomeCash,
    IncomeCheck,
    IncomeDay,
    IncomeMethod,
    IncomeOverview,
    IncomePeriod,
    IncomePosition,
    IncomeStripPart,
    IncomeTotals,
    JournalAuthor,
    JournalHistoryItem,
    JournalRow,
    JournalTotals,
    MonthCollection,
    PaymentsJournal,
)
from .export_safety import FORMULA_STARTS, csv_safe_row  # noqa: F401  (one rule for every export; re-exported for the callers of this module)
from .money_journal_actions import DEBT_AFTER_MARK, DEBT_AFTER_SCHEDULE, DEBT_CONFIRMED, DEBT_CONFIRMED_UNDONE, LESSONS_START_CHANGED, PAY_FROM_CHANGED, SERIES_DECIDED
from .payments_reports import MAX_DAY_SERIES_DAYS, PaymentsReports, method_clause, validate_range
from .payments_service import (
    AUDIT_PAYMENT_REPLACE, AUDIT_PAYMENT_VOID, AUDIT_REFUND, AUDIT_REFUND_VOID, AUDIT_TRANSFER, AUDIT_WRITEOFF, AUDIT_WRITEOFF_VOID, DECISION_ACTIONS, DEFAULT_REPLACE_REASON, InvalidPeriod, PaymentInvalid, PaymentService, earlier_versions)

MAX_JOURNAL_PAGE = 100
MAX_EXPORT_ROWS = 20_000


DECISION_LABELS = {
    AUDIT_PAYMENT_VOID: "Оплата отменена", AUDIT_PAYMENT_REPLACE: "Оплата исправлена", AUDIT_WRITEOFF: "Прощено", AUDIT_WRITEOFF_VOID: "Прощение отменено",
    AUDIT_REFUND: "Аванс возвращён", AUDIT_REFUND_VOID: "Возврат отменён", AUDIT_TRANSFER: "Ученик переведён: деньги перенесены в новую группу"}

# Money-2 Э7: events that share the ``action`` of another line (the list of actions of the journal is a CHECK of the table) and say what they are in ``snapshot``: kind -> (action, the condition on the snapshot, the label)
EVENT_KINDS = {
    "payment_restored": (AUDIT_PAYMENT_REPLACE, lambda s: s["event"].astext == "payment_restored", "Оплата восстановлена"),
    "leave_undone": ("student_left_group", lambda s: s["event"].astext == "leave_undone", "Вернули в день ухода"),
    "pause_moved": ("membership_pause_set", lambda s: and_(s["via"].astext == "transfer", s["moved_from_pause_id"].astext.isnot(None)), "Пауза перенесена в новую группу"),
}
DECISION_LABELS = {**DECISION_LABELS, **{kind: label for kind, (_, _, label) in EVENT_KINDS.items()}}
# LEDGER-FREEZE Б1: a correction of the past that left a debt over money already handed out (the owner confirmed it / a mark of attendance wrote it) and its opposite line: these lines live in the journal of money (``org_money_audit``)
MONEY_LINE_LABELS = {DEBT_CONFIRMED: "Долг после исправления", DEBT_AFTER_MARK: "Долг после отметки", DEBT_AFTER_SCHEDULE: "Долг после правки расписания", DEBT_CONFIRMED_UNDONE: "Долг после исправления снят", SERIES_DECIDED: "Решение по новым урокам", LESSONS_START_CHANGED: "Начало занятий изменено", PAY_FROM_CHANGED: "«Оплата с» исправлена"}
DECISION_LABELS = {**DECISION_LABELS, **MONEY_LINE_LABELS}


def decision_kind(action: str, snapshot: Dict[str, Any]) -> str:
    """The kind of a line of the journal of decisions: the event it says it is, else its action."""
    event = snapshot.get("event") if action in (AUDIT_PAYMENT_REPLACE, "student_left_group") else None
    if event in EVENT_KINDS:
        return event
    if action == "membership_pause_set" and snapshot.get("via") == "transfer" and snapshot.get("moved_from_pause_id"):
        return "pause_moved"
    return action


class ExportTooLong(PaymentInvalid):
    code = "EXPORT_TOO_LONG"


def split_kinds(ledger: bl.Ledger, payment_id: str) -> Dict[str, int]:
    """Where ONE payment went, by the CURRENT ledger allocation (FIFO as of today), each piece classified relative to the payment's own date:
    ``old_debt`` (the period ended before it), ``current`` (the period contains it), ``forward`` (the period starts after it and has been consumed since),
    ``advance`` (not consumed today: the money sits in a period that has not begun, or in no period at all - exactly the money the ledger counts as «аванс»).
    ``refunded`` / ``transferred`` stay what they are.  The pieces + refunded + transferred == the payment."""
    begun = {s.id: s.begun for s in ledger.segments}
    out = {tx.KIND_OLD_DEBT: 0, tx.KIND_CURRENT: 0, tx.KIND_FORWARD: 0, tx.KIND_ADVANCE: 0}
    for a in ledger.allocations:
        if a.credit_id != payment_id:
            continue
        if a.segment_id == bl.ADVANCE_SEGMENT or not begun.get(a.segment_id, False):
            kind = tx.KIND_ADVANCE
        elif a.bucket == bl.PAST_DEBT:
            kind = tx.KIND_OLD_DEBT
        elif a.bucket == bl.CURRENT:
            kind = tx.KIND_CURRENT
        else:
            kind = tx.KIND_FORWARD
        out[kind] += a.amount
    out[tx.KIND_REFUNDED] = ledger.refunded_from.get(payment_id, 0)
    out[tx.KIND_TRANSFERRED] = ledger.transferred_from.get(payment_id, 0)
    return out


_KIND_ORDER = (tx.KIND_OLD_DEBT, tx.KIND_CURRENT, tx.KIND_FORWARD, tx.KIND_ADVANCE, tx.KIND_REFUNDED, tx.KIND_TRANSFERRED)


def strip_parts(amounts: Dict[str, int], *, only_nonzero: bool) -> List[IncomeStripPart]:
    return [IncomeStripPart(kind=k, label=tx.INCOME_KIND_LABELS[k], amount=amounts.get(k, 0))
            for k in _KIND_ORDER if amounts.get(k, 0) or not only_nonzero]



# ============================================================================================================
# Periods
# ============================================================================================================


@dataclass(frozen=True)
class Period:
    kind: str
    first: date
    last: date
    label: str
    in_progress: bool

    @property
    def days(self) -> int:
        return (self.last - self.first).days + 1


def month_end(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _same_month(a: date, b: date) -> bool:
    return (a.year, a.month) == (b.year, b.month)


def _ddmm_span(first: date, last: date) -> str:
    year = first.year != last.year
    f = first.strftime("%d.%m.%Y" if year else "%d.%m")
    return f"{f}–{last.strftime('%d.%m.%Y' if year else '%d.%m')}"


def _label(kind: str, first: date, last: date, today: date, partial: bool = False) -> str:
    if partial:
        return tx.span_text(first, last)
    if kind == "day":
        if first == today:
            return "сегодня"
        if first == today - timedelta(days=1):
            return "вчера"
        return tx.day_genitive(first)
    if kind == "week":
        return "неделя " + tx.span_text(first, last)
    if kind == "month":
        name = tx.MONTHS_NOMINATIVE[first.month - 1]
        return name if first.year == today.year else f"{name} {first.year}"
    return "период " + _ddmm_span(first, last)


def resolve_period(first: date, last: date, today: date, kind: Optional[str] = None) -> Period:
    """The period of the page; the kind is told or inferred (one day / seven days from a Monday / a whole calendar month)."""
    if last < first:
        raise InvalidPeriod("Конец периода раньше начала")
    days = (last - first).days + 1
    if kind is None:
        if days == 1:
            kind = "day"
        elif first.day == 1 and _same_month(first, last) and last == month_end(first):
            kind = "month"
        elif days == 7 and first.isoweekday() == 1:
            kind = "week"
        else:
            kind = "custom"
    if kind == "day" and days != 1:
        raise InvalidPeriod("День — это один день")
    if kind == "week" and days != 7:
        raise InvalidPeriod("Неделя — это семь дней")
    if kind == "month" and not (first.day == 1 and _same_month(first, last)):
        raise InvalidPeriod("Месяц начинается с первого числа и не выходит за свой месяц")
    return Period(kind, first, last, _label(kind, first, last, today), first <= today < last)


def previous_period(p: Period, today: date) -> Period:
    """The same kind of period before it.  A day -> the day before; a week / a custom range -> the range of the same length right before;
    a month -> the previous calendar month.  While the period is still running (today inside it) the previous one is cut to the same
    number of days («1–21 сентября» against «1–21 октября»), so the comparison is like for like."""
    span = p.days
    if p.in_progress:
        span = (today - p.first).days + 1
    if p.kind == "month":
        prev_last_month = p.first.replace(day=1) - timedelta(days=1)
        first = prev_last_month.replace(day=1)
        whole = p.last == month_end(p.first) and not p.in_progress
        last = prev_last_month if whole else first + timedelta(days=min(prev_last_month.day, span) - 1)
    else:
        first = p.first - timedelta(days=p.days)
        last = first + timedelta(days=span - 1)
    partial = p.kind != "custom" and (p.in_progress or (p.kind == "month" and last != month_end(first)))
    return Period(p.kind, first, last, _label(p.kind, first, last, today, partial), False)


_WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


def _lead(p: Period, today: date) -> str:
    if p.kind == "day" and p.first == today:
        return "Сегодня"
    if p.kind == "day" and p.first == today - timedelta(days=1):
        return "Вчера"
    if p.kind == "week" and p.in_progress:               # a running week says so: «За эту неделю (пн–чт)»
        first, last = _WEEKDAYS[p.first.isoweekday() - 1], _WEEKDAYS[today.isoweekday() - 1]
        return "За эту неделю (" + (first if first == last else f"{first}–{last}") + ")"
    if p.kind == "week":
        return "За неделю " + tx.span_text(p.first, p.last)
    if p.kind == "month" and p.in_progress:              # «За октябрь (по 22-е)»
        return f"За {p.label} (по {today.day}-е)"
    return "За " + p.label


def _previous_ref(cur: Period, prev: Period, today: date) -> str:
    if cur.kind == "day":
        return "вчера" if prev.first == today - timedelta(days=1) else "за " + prev.label
    if cur.in_progress and cur.kind == "week":
        return "за те же дни прошлой недели"
    if cur.in_progress and cur.kind == "month":
        return "за те же дни " + tx.MONTHS_GENITIVE[prev.first.month - 1]
    if cur.kind != "custom" and (cur.in_progress or (cur.kind == "month" and prev.last != month_end(prev.first))):
        return "за " + tx.span_text(prev.first, prev.last)
    if cur.kind == "week":
        return "за предыдущую неделю"
    if cur.kind == "month":
        return "за " + tx.MONTHS_NOMINATIVE[prev.first.month - 1]
    n = prev.days
    return f"за предыдущие {n} {tx.days_word(n)}"


def _collection_month_label(first: date) -> str:
    """``октябрь 2026`` (the title of the card «Собрано за месяц»)."""
    return f"{tx.MONTHS_NOMINATIVE[first.month - 1]} {first.year}"


def _cash_label(day: date, today: date) -> str:
    return "Наличные в кассе за " + ("сегодня" if day == today else tx.day_genitive(day))


def _cash_text(day: date, today: date, expected: int, received: int, refunded: int, cancelled: int, corrected: int) -> str:
    return f"{_cash_label(day, today)}: {tx.money(expected)}" + tx.cash_parts_text(received, refunded, cancelled, corrected)


def _cash_scope_text(day: date, today: date) -> str:
    return "в кассе центра за " + ("сегодня" if day == today else tx.day_genitive(day)) + " (все группы)"


def _summary_text(cur: Period, prev: Period, today: date, received: int, previous_received: int, collected_pct: Optional[int]) -> str:
    """The sentence under the cards: the Uzbek twin takes the periods themselves (the word «за сентябрь» has three Uzbek forms by its place in the sentence)."""
    return tx.income_summary_text(lead=_lead(cur, today), received=received, previous_received=previous_received, previous_ref=_previous_ref(cur, prev, today), collected_pct=collected_pct)


def _delta_line(cur: Period, prev: Period, today: date, pct: int) -> str:
    """«12% к сентябрю»: a function of its own for the twin (the percent stands before the dates in brackets in Uzbek)."""
    return tx.delta_text(pct, _previous_dative(cur, prev, today))


def _previous_hint(cur: Period, prev: Period, today: date) -> str:
    """The comparison phrase in the dative WITHOUT the preposition, ready to follow «к» (the front appends it to the delta line): «сентябрю» / «1–21 сентября» /
    «вчерашнему дню» / «прошлой неделе» / «тем же дням прошлой недели (12–14 окт.)» / «предыдущему периоду»."""
    return _previous_dative(cur, prev, today).split(" ", 1)[1]


def _previous_dative(cur: Period, prev: Period, today: date) -> str:
    """«к сентябрю» / «к 1–21 сентября» / «ко вчерашнему дню» / «к прошлой неделе» / «к тем же дням прошлой недели (12–14 окт.)» / «к предыдущему периоду»."""
    if cur.in_progress and cur.kind == "week":
        return "к тем же дням прошлой недели (" + tx.short_span_text(prev.first, prev.last) + ")"
    if cur.kind == "day":
        return "ко вчерашнему дню" if prev.first == today - timedelta(days=1) else "к " + tx.day_genitive(prev.first)
    if cur.kind != "custom" and (cur.in_progress or (cur.kind == "month" and prev.last != month_end(prev.first))):
        return "к " + tx.span_text(prev.first, prev.last)
    if cur.kind == "week":
        return "к прошлой неделе"
    if cur.kind == "month":
        return "к " + tx.MONTHS_DATIVE[prev.first.month - 1]
    return "к предыдущему периоду"


def _previous_label(cur: Period, prev: Period, today: date) -> str:
    """The name of the compared period: «вчера» / «20 окт.» / «прошлая неделя» / «12–18 окт.» / «сентябрь»; a RUNNING week / month is compared day for day:
    «те же дни прошлой недели» / «те же дни сентября» (the dates are in ``previous_hint``)."""
    if cur.kind == "day":
        return "вчера" if prev.first == today - timedelta(days=1) else tx.short_span_text(prev.first, prev.last)
    if cur.in_progress and cur.kind == "week":
        return "те же дни прошлой недели"
    if cur.in_progress and cur.kind == "month":
        return "те же дни " + tx.MONTHS_GENITIVE[prev.first.month - 1]
    if cur.kind == "week" and not cur.in_progress:
        this_monday = today - timedelta(days=today.isoweekday() - 1)
        if prev.first == this_monday - timedelta(days=7):
            return "прошлая неделя"
    if cur.kind == "month" and prev.last == month_end(prev.first) and prev.first.day == 1:
        name = tx.MONTHS_NOMINATIVE[prev.first.month - 1]
        return name if prev.first.year == today.year else f"{name} {prev.first.year}"
    return tx.short_span_text(prev.first, prev.last)


def _period_out(p: Period) -> IncomePeriod:
    return IncomePeriod(kind=p.kind, **{"from": p.first}, to=p.last, label=p.label, days=p.days, in_progress=p.in_progress)


# ============================================================================================================
# Service
# ============================================================================================================


def _business_moment(moment: Optional[datetime]) -> Optional[datetime]:
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(BUSINESS_TIMEZONE)


def entry_times(created_at: Optional[datetime], paid_on: date) -> Tuple[Optional[str], Optional[str]]:
    """``(paid_time, entered_at_text)`` of a payment.  The time of the payment is the clock time of ``created_at`` ONLY when it was entered on the day it is for
    (Tashkent date of ``created_at`` == ``paid_on``); a back-dated payment has no time of its own (null) and says when it was entered instead:
    «внесена 21.10 в 11:40»."""
    local = _business_moment(created_at)
    if local is None:
        return None, None
    if local.date() == paid_on:
        return local.strftime("%H:%M"), None
    return None, f"внесена {local.strftime('%d.%m')} в {local.strftime('%H:%M')}"


def entry_dates_text(created_at: Optional[datetime], paid_on: date) -> Optional[str]:
    """Money-1 Г-17: both dates of a payment entered on another day than it is for - «внесена 22.10 · дата оплаты 21.10» (the till counts the first, the debt the second); ``None`` for an ordinary one."""
    local = _business_moment(created_at)
    if local is None or local.date() == paid_on:
        return None
    return f"внесена {local.strftime('%d.%m')} · дата оплаты {paid_on.strftime('%d.%m')}"


def _iso(moment: Optional[datetime]) -> Optional[str]:
    return moment.isoformat() if moment else None


NOT_IN_CENTRE = "нет в центре"      # a filter that names somebody who is not of this centre says so, never who he is (G-9)


def _debt_line_text(action: str, details: Dict[str, Any]) -> Optional[str]:
    """Д17, review П6: the text of the row after «Ученик · группа — » says WHAT was corrected, never the sum (it is the columns «Сумма» / «Долг») and never the name of the kind (it is the badge):
    «пауза 12.11–19.11 снята» / «урок 12.11»; a line that says nothing more is ``None`` (the row is «Ученик · группа»)."""
    if action == DEBT_AFTER_MARK:
        day = (details.get("mark") or {}).get("lessonDate")
        return f"урок {tx.ddmm(date.fromisoformat(day))}" if day else None
    return details.get("what") or None


def _staff(user) -> Optional[str]:
    return staff_name(user.first_name, user.last_name) if user else None


class IncomeReports:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.service = PaymentService(db)
        self.reports = PaymentsReports(db)

    # ------------------------------------------------------------------ overview

    def overview(
        self, org_id: str, first: date, last: date, *, kind: Optional[str] = None, method: Optional[str] = None,
        group_id: Optional[UUID] = None, teacher_id: Optional[UUID] = None,
    ) -> IncomeOverview:
        validate_range(first, last)
        today = ps.business_today()
        cur = resolve_period(first, last, today, kind)
        prev = previous_period(cur, today)
        loader, entries = self.reports._everything(org_id)
        lo = min(prev.first, cur.first)
        pay_rows, refund_rows, writeoff_rows = self._facts(org_id, lo, max(prev.last, cur.last), group_id, teacher_id)

        def totals_of(p: Period):
            return self._totals(entries, p, method, pay_rows, refund_rows, writeoff_rows)

        current, by_method, daily = totals_of(cur)
        previous, _, _ = totals_of(prev)

        collection = None
        if cur.kind == "month":
            collection = self._collection(self._shown(entries, group_id, teacher_id), cur.first, month_end(cur.first))
        pct = tx.percent_change(current.received, previous.received)
        direction = None if pct is None else ("same" if current.received == previous.received else ("up" if pct > 0 else "down"))
        if pct == 0 and direction != "same":
            direction = "same"          # rounds to 0%: shown as «0%», neither up nor down
        collected = collection.total.pct if collection and collection.total.charged > 0 else None
        text = _summary_text(cur, prev, today, current.received, previous.received, collected)

        shown = self._shown(entries, group_id, teacher_id)
        position = IncomePosition(
            debt_total=sum(e.due.debt_amount for e in shown), due_total=sum(e.due.due_amount for e in shown),
            debtors=len({e.student.id for e in shown if e.due.debt_amount > 0}), due_students=len({e.student.id for e in shown if e.due.due_amount > 0}),
            advance_total=sum(e.ledger.advance for e in shown),
            memberships_with_debt=sum(1 for e in shown if e.due.debt_amount > 0),
            memberships_with_advance=sum(1 for e in shown if e.ledger.advance > 0),
            debt_text=tx.debt_text(sum(e.due.debt_amount for e in shown)) if any(e.due.debt_amount > 0 for e in shown) else None,
            due_text=tx.due_text(sum(e.due.due_amount for e in shown)) if any(e.due.due_amount > 0 for e in shown) else None,
            students_with_advance=len({e.student.id for e in shown if e.ledger.advance > 0}))

        series, series_by = self._series(cur, daily)
        journal_sum = self._journal_totals(org_id, cur.first, cur.last, method, group_id, teacher_id, None, None)[1]
        checks = [
            IncomeCheck(code="received_eq_strip", left=current.received, right=(
                current.to_past_debt + current.to_current + current.to_forward + current.to_advance + current.refunded_from_received
                + current.transferred),
                diff=0),
            IncomeCheck(code="refunded_eq_rows", left=current.refunded, right=self._refund_rows_sum(org_id, cur.first, cur.last, method, group_id, teacher_id),
                        diff=0),         # rule 104: «возвращено за период» = Σ of the live refund rows (what the statements show), cancelling a payment never moves it
            IncomeCheck(code="received_eq_methods", left=current.received, right=sum(m.amount for m in by_method), diff=0),
            IncomeCheck(code="received_eq_series", left=current.received, right=sum(d.received for d in series), diff=0),
            IncomeCheck(code="received_eq_journal", left=current.received, right=journal_sum, diff=0),
        ]
        if collection is not None:
            t = collection.total
            g = collection.groups
            checks.append(IncomeCheck(code="collection_total_eq_groups", left=t.charged, right=sum(r.charged for r in g), diff=0))
        journal_kinds = self._journal_kind_sums(org_id, entries, cur.first, cur.last, method, group_id, teacher_id)
        for kind, amount in self._strip_amounts(current).items():           # Σ of the strip by kind == Σ of the journal rows' split by kind (same filters)
            if amount or journal_kinds.get(kind, 0):
                checks.append(IncomeCheck(code=f"strip_{kind}_eq_journal", left=amount, right=journal_kinds.get(kind, 0), diff=0))
        for c in checks:
            c.diff = c.left - c.right
        refunded_from_earlier = max(0, current.refunded - current.refunded_from_received)
        return IncomeOverview(
            refunded_total=current.refunded, refunded_from_earlier=refunded_from_earlier,
            refunded_text=tx.refunded_total_text(current.refunded, refunded_from_earlier) if current.refunded else None,
            as_of=today, period=_period_out(cur), previous_period=_period_out(prev), previous_label=_previous_label(cur, prev, today),
            previous_hint=_previous_hint(cur, prev, today), current=current, previous=previous,
            delta_amount=current.received - previous.received, delta_pct=pct, delta_direction=direction,
            delta_text=_delta_line(cur, prev, today, pct) if pct is not None else None, summary_text=text, by_method=by_method,
            strip=strip_parts(self._strip_amounts(current), only_nonzero=False), series=series, series_by=series_by, cash=self._cash(org_id, cur, today, group_id, teacher_id), collection=collection,
            position=position, checks=checks, ok=all(c.diff == 0 for c in checks))

    def _refund_rows_sum(self, org_id: str, first: date, last: date, method: Optional[str], group_id: Optional[UUID], teacher_id: Optional[UUID]) -> int:
        """Σ of the live (not voided) refunds dated in the period - straight from the rows, the second way to ``IncomeTotals.refunded``."""
        query = self.db.query(func.coalesce(func.sum(StudentRefund.amount), 0))
        if teacher_id:
            query = query.join(Group, Group.id == StudentRefund.group_id).filter(Group.teacher_id == teacher_id)
        query = query.filter(StudentRefund.org_id == org_id, StudentRefund.voided_at.is_(None),
                             StudentRefund.effective_on >= first, StudentRefund.effective_on <= last)
        if group_id:
            query = query.filter(StudentRefund.group_id == group_id)
        if method:
            query = query.filter(func.coalesce(StudentRefund.method, "unknown") == method)
        return int(query.scalar() or 0)

    def _journal_kind_sums(self, org_id: str, entries, first: date, last: date, method, group_id, teacher_id) -> Dict[str, int]:
        """The kinds of the ACTIVE payments of the journal set (the journal's own filters, one query) from the ledgers: what the rows' ``split`` add up to."""
        query = self._journal_filters(
            self._journal_base(StudentPayment.id, StudentPayment.membership_id), org_id, first, last, method, group_id, teacher_id, None, None)
        sums: Dict[str, int] = defaultdict(int)
        for pid, mid in query.filter(StudentPayment.voided_at.is_(None)).all():
            entry = entries.get(mid)
            if entry:
                for kind, amount in split_kinds(entry.ledger, str(pid)).items():
                    sums[kind] += amount
        return sums

    @staticmethod
    def _strip_amounts(t: IncomeTotals) -> Dict[str, int]:
        return {tx.KIND_OLD_DEBT: t.to_past_debt, tx.KIND_CURRENT: t.to_current, tx.KIND_FORWARD: t.to_forward, tx.KIND_ADVANCE: t.to_advance,
                tx.KIND_REFUNDED: t.refunded_from_received, tx.KIND_TRANSFERRED: t.transferred}

    @staticmethod
    def _shown(entries: Dict[UUID, ls.MembershipLedger], group_id: Optional[UUID], teacher_id: Optional[UUID]):
        return [e for e in entries.values()
                if (not group_id or e.group.id == group_id) and (not teacher_id or e.group.teacher_id == teacher_id)]

    def _facts(self, org_id: str, first: date, last: date, group_id: Optional[UUID], teacher_id: Optional[UUID], *, with_writeoffs: bool = True):
        """The live payments / refunds / write-offs of the union of both periods, three queries, no method filter (cash needs them all)."""
        def scoped(model, columns, day):
            query = self.db.query(*columns)
            if teacher_id:
                query = query.join(Group, Group.id == model.group_id).filter(Group.teacher_id == teacher_id)
            query = query.filter(model.org_id == org_id, model.voided_at.is_(None), day >= first, day <= last)
            return query.filter(model.group_id == group_id) if group_id else query

        pay = scoped(StudentPayment, (StudentPayment.id, StudentPayment.membership_id, StudentPayment.paid_on,
                                      StudentPayment.amount, StudentPayment.method), StudentPayment.paid_on).filter(
            StudentPayment.kind == "payment").all()
        refunds = scoped(StudentRefund, (StudentRefund.effective_on, StudentRefund.amount, StudentRefund.method),
                         StudentRefund.effective_on).all()
        writeoffs = scoped(StudentWriteoff, (StudentWriteoff.effective_on, StudentWriteoff.amount, StudentWriteoff.id, StudentWriteoff.membership_id),
                           StudentWriteoff.effective_on).all() if with_writeoffs else []
        return pay, refunds, writeoffs

    def _totals(self, entries, p: Period, method: Optional[str], pay_rows, refund_rows, writeoff_rows):
        t: Dict[str, int] = defaultdict(int)
        methods: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
        daily: Dict[date, List[int]] = defaultdict(lambda: [0, 0])
        for pid, mid, paid_on, amount, pay_method in pay_rows:
            if not (p.first <= paid_on <= p.last) or (method and (pay_method or "unknown") != method):
                continue
            amount = int(amount)
            entry = entries.get(mid)
            split = split_kinds(entry.ledger, str(pid)) if entry else {}
            t["received"] += amount
            t["payments_count"] += 1
            t["to_past_debt"] += split.get(tx.KIND_OLD_DEBT, 0)
            t["to_current"] += split.get(tx.KIND_CURRENT, 0)
            t["to_forward"] += split.get(tx.KIND_FORWARD, 0)
            t["to_advance"] += split.get(tx.KIND_ADVANCE, 0)
            t["refunded_from_received"] += split.get(tx.KIND_REFUNDED, 0)
            t["transferred"] += split.get(tx.KIND_TRANSFERRED, 0)
            key = pay_method or "unknown"
            methods[key][0] += amount
            methods[key][1] += 1
            daily[paid_on][0] += amount
            daily[paid_on][1] += 1
        for day, amount, refund_method in refund_rows:
            if p.first <= day <= p.last and (not method or (refund_method or "unknown") == method):
                t["refunded"] += int(amount)
        for day, amount, wid, mid in writeoff_rows:
            if p.first <= day <= p.last:        # PAY-TAILS Р5: the forgiveness that was USED (the whole sum when the account is not in the load)
                entry = entries.get(mid)
                t["written_off"] += int(entry.ledger.forgiven_used_by.get(str(wid), 0)) if entry else int(amount)
        t["net_received"] = t["received"] - t["refunded"]
        out_methods = [IncomeMethod(method=m, label=tx.method_label(m), amount=v[0], count=v[1])
                       for m, v in sorted(methods.items(), key=lambda kv: (-kv[1][0], kv[0])) if v[0] or v[1]]
        return IncomeTotals(**{k: t.get(k, 0) for k in IncomeTotals.model_fields}), out_methods, daily

    @staticmethod
    def _series(p: Period, daily: Dict[date, List[int]]):
        if p.days <= MAX_DAY_SERIES_DAYS:
            return [IncomeDay(bucket=(p.first + timedelta(days=i)).isoformat(),
                              received=daily.get(p.first + timedelta(days=i), [0, 0])[0],
                              count=daily.get(p.first + timedelta(days=i), [0, 0])[1]) for i in range(p.days)], "day"
        months: Dict[str, List[int]] = {}
        day = p.first.replace(day=1)
        while day <= p.last:
            months[day.strftime("%Y-%m")] = [0, 0]
            day = (day + timedelta(days=32)).replace(day=1)
        for d, v in daily.items():
            months[d.strftime("%Y-%m")][0] += v[0]
            months[d.strftime("%Y-%m")][1] += v[1]
        return [IncomeDay(bucket=k, received=v[0], count=v[1]) for k, v in months.items()], "month"

    def _cash_moves(self, model, org_id: str, day: date, *where) -> Tuple[int, int, int]:
        """Money-1 Г-17: ``(entered, cancelled, count)`` of the CASH records of ``model`` for the till of the business ``day`` - by the moment the record was entered (``created_at``), not by the date
        it is for: ``entered`` = records made that day and not cancelled the same day; ``cancelled`` = records of an earlier day that were cancelled that day (the money leaves that day's till;
        a closed day never moves)."""
        lo, hi = self.utc_bounds(day, day)
        base = self.db.query(func.coalesce(func.sum(model.amount), 0), func.count()).filter(model.org_id == org_id, model.method == "cash", *where)
        entered, count = base.filter(model.created_at >= lo, model.created_at < hi, or_(model.voided_at.is_(None), model.voided_at >= hi)).one()
        cancelled, _ = base.filter(model.created_at < lo, model.voided_at >= lo, model.voided_at < hi).one()
        return int(entered), int(cancelled), int(count)

    def _cash_corrections(self, org_id: str, day: date) -> Tuple[int, int]:
        """Money-1 Р-11 / Д-7: ``(was, now)`` - the cash of the payments of an EARLIER day that were corrected on ``day``: what they held (``was``, counted in ``cancelled`` by ``_cash_moves``) and what
        the LIVE end of their chain of corrections holds now (``now``, counted in ``entered``).  The chain is followed through the replacements made and cancelled the same day (300 -> 250 -> 200 is
        one correction of 100); a chain that ends in a cancelled replacement is no correction: the old payment is cancelled.  A replacement of a payment of the same day is just a payment."""
        lo, hi = self.utc_bounds(day, day)
        old = (self.db.query(StudentPayment.id, StudentPayment.amount, StudentPayment.method)
               .filter(StudentPayment.org_id == org_id, StudentPayment.kind == "payment", StudentPayment.created_at < lo, StudentPayment.voided_at >= lo, StudentPayment.voided_at < hi).all())
        tip_of = {payment_id: payment_id for payment_id, _, _ in old}              # the payment at the end of the chain walked so far -> the old payment it started from
        live: Dict[Any, Tuple[int, Optional[str]]] = {}
        while tip_of:
            tips: Dict[Any, Any] = {}
            for new in self.db.query(StudentPayment).filter(StudentPayment.org_id == org_id, StudentPayment.replaces_payment_id.in_(list(tip_of)),
                                                            StudentPayment.created_at >= lo, StudentPayment.created_at < hi).all():          # Money-2 T7: only a replacement made THAT day is a correction of that day - a payment restored later never moves a closed day
                root = tip_of[new.replaces_payment_id]
                if new.voided_at is not None and new.voided_at < hi:               # cancelled the same day: the chain goes on from it (or ends dead)
                    tips[new.id] = root
                else:
                    live[root] = (int(new.amount), new.method)
            tip_of = tips
        was = sum(int(amount) for payment_id, amount, method in old if payment_id in live and method == "cash")
        now = sum(amount for amount, method in live.values() if method == "cash")
        return was, now

    def _cash(self, org_id: str, p: Period, today: date, group_id: Optional[UUID], teacher_id: Optional[UUID]) -> Optional[IncomeCash]:
        """The cash hint is the physical till of the CENTRE: always the whole centre, whatever the group / teacher / method filters of the page say
        (``scope = "centre"``; ``filtered_view`` tells the front that the page is filtered, so it words «в кассе центра за сегодня (все группы)»).  The day of a record is the day it was ENTERED (Г-17)."""
        if p.first != p.last:
            return None
        day = p.first
        filtered = bool(group_id or teacher_id)
        paid, paid_cancelled, count = self._cash_moves(StudentPayment, org_id, day, StudentPayment.kind == "payment")
        refunded, refunds_cancelled, _ = self._cash_moves(StudentRefund, org_id, day)
        was, now = self._cash_corrections(org_id, day)         # Р-11: a payment of an earlier day REPLACED that day moves the till by the difference, it is neither «принято» nor «отменено»
        received = paid + refunds_cancelled - now    # a cancelled refund brings the money back to the till
        cancelled = paid_cancelled - was             # Г-17b: a cancelled payment takes it out - a correction of a record, NOT money handed out (that is ``refunded``)
        corrected = now - was
        label = _cash_label(day, today)
        expected = received - refunded - cancelled + corrected
        text = _cash_text(day, today, expected, received, refunded, cancelled, corrected)
        scope_text = _cash_scope_text(day, today) if filtered else None
        return IncomeCash(date=day, label=label, cash_received=received, cash_refunded=refunded, cash_cancelled=cancelled, cash_corrected=corrected, expected=expected,
                          payments_count=count, text=text, scope="centre", filtered_view=filtered, scope_text=scope_text)

    # ------------------------------------------------------------------ month collection

    @staticmethod
    def _collection(shown: Sequence[ls.MembershipLedger], first: date, last: date) -> MonthCollection:
        """«Собрано за месяц»: the periods (packages) that BEGAN in the month, from the ledger of every membership."""
        groups: Dict[Any, Dict[str, Any]] = {}
        all_students, debtors, due_students = set(), set(), set()
        total = defaultdict(int)
        for e in shown:
            charged = paid = forgiven = debt = unpaid_all = recalculated = 0
            for seg in e.ledger.segments:
                if seg.kind not in ("period", "package") or not seg.begun or not (first <= seg.period_start <= last):
                    continue
                forg = min(seg.forgiven, seg.amount)
                unpaid = seg.unpaid
                charged += seg.amount
                forgiven += forg
                unpaid_all += unpaid
                debt += min(unpaid, sum(p.unpaid for p in e.due.parts_of(seg.id) if p.name == pay_due.DEBT))       # PAY-DUE: the debt of the month is the sum of its parts that are a debt (by the term), not a subtraction
                recalculated += seg.recalculated
                paid += seg.amount - seg.recalculated - forg - unpaid       # the money only: a deduction is not «paid»
            if charged == 0:
                continue
            # PAY-F / R4: a lesson the centre cancelled is not to be collected: the target of the month shrinks by the deductions that LIE in the periods of this month
            # (since R4 a deduction takes its place inside its own period, the same sum that ``paid`` leaves out above), not by the month of the lesson: a personal
            # period 06.10-05.11 holds the lesson of 02.11, and the money that covered the deduction is counted in October, so the target of November is not cut twice
            charged -= recalculated
            row = groups.setdefault(e.group.id, {
                "group": e.group, "teacher": e.teacher, "charged": 0, "paid": 0, "forgiven": 0, "debt": 0, "due": 0, "students": set(),
                "debtors": set(), "due_students": set()})
            row["charged"] += charged
            row["paid"] += paid
            row["forgiven"] += forgiven
            row["debt"] += debt
            row["due"] += unpaid_all - debt             # PAY-DUE 10.2: «К оплате» of the month = its unpaid sum - its debt
            row["students"].add(e.student.id)
            all_students.add(e.student.id)
            if debt > 0:
                row["debtors"].add(e.student.id)
                debtors.add(e.student.id)
            if unpaid_all - debt > 0:
                row["due_students"].add(e.student.id)
                due_students.add(e.student.id)
            for k, v in (("charged", charged), ("paid", paid), ("forgiven", forgiven), ("debt", debt), ("due", unpaid_all - debt)):
                total[k] += v

        def pct(paid_: int, charged_: int) -> Optional[int]:
            return paid_ * 100 // charged_ if charged_ > 0 else None

        rows = []
        for g in groups.values():
            group: Group = g["group"]
            teacher = g["teacher"]
            rows.append(CollectionRow(
                group_id=str(group.id), group_name=group.name, teacher_id=str(group.teacher_id) if group.teacher_id else None,
                teacher_name=_staff(teacher), charged=g["charged"], paid=g["paid"], forgiven=g["forgiven"], debt=g["debt"], due=g["due"],
                students=len(g["students"]), debtors=len(g["debtors"]), due_students=len(g["due_students"]), pct=pct(g["paid"], g["charged"]),
                debt_text=tx.debt_text(g["debt"]) if g["debt"] > 0 else None, due_text=tx.due_text(g["due"]) if g["due"] > 0 else None))
        rows.sort(key=lambda r: (r.paid / r.charged, -r.debt, r.group_name or ""))
        return MonthCollection(
            month=first.strftime("%Y-%m"), month_label=_collection_month_label(first), **{"from": first}, to=month_end(first),
            text=tx.collection_text(total["paid"], total["charged"], pct(total["paid"], total["charged"])),
            total=CollectionRow(charged=total["charged"], paid=total["paid"], forgiven=total["forgiven"], debt=total["debt"], due=total["due"],
                                students=len(all_students), debtors=len(debtors), due_students=len(due_students),
                                pct=pct(total["paid"], total["charged"]),
                                debt_text=tx.debt_text(total["debt"]) if total["debt"] > 0 else None, due_text=tx.due_text(total["due"]) if total["due"] > 0 else None),
            groups=rows)

    # ------------------------------------------------------------------ journal

    @staticmethod
    def utc_bounds(first: date, last: date) -> Tuple[datetime, datetime]:
        """Money-1 R3 (К12): the business days ``first .. last`` as a range of naive UTC moments ``[lo, hi)`` - a range on the column (the index of ``created_at`` works), not a ``cast(...)::date`` of every row."""
        lo = datetime.combine(first, datetime.min.time(), tzinfo=BUSINESS_TIMEZONE).astimezone(timezone.utc).replace(tzinfo=None)
        hi = datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=BUSINESS_TIMEZONE).astimezone(timezone.utc).replace(tzinfo=None)
        return lo, hi

    @staticmethod
    def _cancelled_here(first: date, last: date):
        """SQL (Money-1 V2): a payment CANCELLED (not corrected) on a business day of the period - it is a line of that month as well as of the month it was paid in."""
        lo, hi = IncomeReports.utc_bounds(first, last)
        return and_(StudentPayment.voided_at.isnot(None), ~IncomeReports._corrected(), StudentPayment.voided_at >= lo, StudentPayment.voided_at < hi)

    def _journal_filters(self, query, org_id, first, last, method, group_id, teacher_id, created_by, q, *, with_cancelled: bool = False):
        in_period = and_(StudentPayment.paid_on >= first, StudentPayment.paid_on <= last)
        query = query.filter(
            StudentPayment.org_id == org_id, Student.org_id == org_id, Group.org_id == org_id,
            StudentPayment.kind == "payment", or_(in_period, self._cancelled_here(first, last)) if with_cancelled else in_period)
        if method:
            query = query.filter(method_clause(StudentPayment.method, method))
        if group_id:
            query = query.filter(StudentPayment.group_id == group_id)
        if teacher_id:
            query = query.filter(Group.teacher_id == teacher_id)
        if created_by:
            query = query.filter(StudentPayment.created_by == created_by)
        words = (q or "").split()
        for word in words:
            pattern = contains(word)
            conds = [Student.first_name.ilike(pattern, escape="\\"), Student.last_name.ilike(pattern, escape="\\"),
                     Student.display_id.ilike(pattern, escape="\\")]
            if len(words) == 1 and word.isascii() and word.isdigit() and len(word) <= 9:
                conds.append(StudentPayment.receipt_no == int(word))      # «№ квитанции» typed into the search
            query = query.filter(or_(*conds))
        return query

    def _journal_base(self, *columns):
        return (self.db.query(*columns).select_from(StudentPayment)
                .join(Student, Student.id == StudentPayment.student_id).join(Group, Group.id == StudentPayment.group_id))

    def _journal_totals(self, org_id, first, last, method, group_id, teacher_id, created_by, q) -> Tuple[int, int, int, int]:
        """``(active count, active sum, voided count, replaced count)`` of the filtered set (``status`` / ``kind`` do not enter): one aggregate query.
        ``voided`` = every row with ``voided_at`` (cancelled + replaced); ``replaced`` = of them, the ones a newer payment corrects."""
        corrected = self._corrected()
        query = self._journal_filters(
            self._journal_base(
                func.count(StudentPayment.id).filter(StudentPayment.voided_at.is_(None)),
                func.coalesce(func.sum(StudentPayment.amount).filter(StudentPayment.voided_at.is_(None)), 0),
                func.count(StudentPayment.id).filter(StudentPayment.voided_at.isnot(None)),
                func.count(StudentPayment.id).filter(and_(StudentPayment.voided_at.isnot(None), corrected))),
            org_id, first, last, method, group_id, teacher_id, created_by, q)
        count, total, voided, replaced = query.one()
        return int(count), int(total), int(voided), int(replaced)

    def _cancelled_here_totals(self, org_id, first, last, method, group_id, teacher_id, created_by, q) -> Tuple[int, int]:
        """``(count, sum)`` of the payments of an EARLIER period cancelled in this one (Money-1 V2) - the same filters as the journal."""
        query = self._journal_filters(
            self._journal_base(func.count(StudentPayment.id), func.coalesce(func.sum(StudentPayment.amount), 0)),
            org_id, first, last, method, group_id, teacher_id, created_by, q, with_cancelled=True)
        query = query.filter(~and_(StudentPayment.paid_on >= first, StudentPayment.paid_on <= last))
        count, total = query.one()
        return int(count), int(total)

    @staticmethod
    def _corrected():
        """SQL: a newer payment corrects this one (it was replaced, not cancelled alone)."""
        newer = aliased(StudentPayment)
        return exists().where(and_(newer.replaces_payment_id == StudentPayment.id, newer.org_id == StudentPayment.org_id))

    def _kind_set(self, org_id: str, first: date, last: date, method, group_id, teacher_id, created_by, q, status: str, kind: str):
        """The journal rows that have ``kind`` in their split, in journal order: ``(ids, ledgers, whole amounts, kind part)``.  Only the ACTIVE payments have a
        split (a cancelled / replaced one has no allocation), so ``status=voided`` / ``cancelled`` / ``replaced`` is empty.  One query for the set + one batch of ledgers (the same as the strip's)."""
        if status in ("voided", "cancelled", "replaced"):
            return [], {}, 0, 0
        query = self._journal_filters(
            self._journal_base(StudentPayment.id, StudentPayment.membership_id, StudentPayment.amount),
            org_id, first, last, method, group_id, teacher_id, created_by, q).filter(StudentPayment.voided_at.is_(None))
        found = self._journal_order(query).all()
        members = list(dict.fromkeys(mid for _pid, mid, _amount in found))
        ledgers: Dict[UUID, bl.Ledger] = {}
        if members:
            loader = ls.LedgerLoader(self.db, str(org_id), ps.business_today(), terms=False)      # LEDGER-FREEZE Г1: the page reads the account, not the TERM of a debt (no journal of confirmed debts)
            ledgers = {e.membership.id: e.ledger for e in loader.run(members)}
        ids: List[UUID] = []
        whole = part_sum = 0
        for pid, mid, amount in found:
            ledger = ledgers.get(mid)
            part = split_kinds(ledger, str(pid)).get(kind, 0) if ledger else 0
            if part > 0:
                ids.append(pid)
                whole += int(amount)
                part_sum += part
        return ids, ledgers, whole, part_sum

    def journal(
        self, org_id: str, first: date, last: date, *, page: int = 1, size: int = 25, method: Optional[str] = None,
        group_id: Optional[UUID] = None, teacher_id: Optional[UUID] = None, created_by: Optional[UUID] = None,
        q: Optional[str] = None, status: str = "all", kind: Optional[str] = None, cancelled_in_period: bool = False,
    ) -> PaymentsJournal:
        validate_range(first, last)
        size = max(1, min(size, MAX_JOURNAL_PAGE))
        page = max(1, page)
        count, total_sum, voided, replaced = self._journal_totals(org_id, first, last, method, group_id, teacher_id, created_by, q)
        here_count = here_sum = 0
        if cancelled_in_period and not kind:          # with a ``kind`` only active rows (they have a split) are listed
            here_count, here_sum = self._cancelled_here_totals(org_id, first, last, method, group_id, teacher_id, created_by, q)
        if kind:
            ids, ledgers, total_sum, kind_sum = self._kind_set(org_id, first, last, method, group_id, teacher_id, created_by, q, status, kind)
            count, voided, replaced = len(ids), 0, 0           # cancelled / replaced payments have no split: with a kind they are not part of the set
            rows_total = count
            page_ids = ids[(page - 1) * size:page * size]
            query = self._journal_base(StudentPayment, Student, Group).filter(StudentPayment.id.in_(page_ids)) if page_ids else None
            rows = self._rows(org_id, self._journal_order(query).all(), ledgers) if query is not None else []
        else:
            kind_sum = None
            rows_total = {"active": count, "voided": voided + here_count, "cancelled": voided - replaced + here_count, "replaced": replaced}.get(status, count + voided + here_count)
            query = self._journal_filters(
                self._journal_base(StudentPayment, Student, Group), org_id, first, last, method, group_id, teacher_id, created_by, q, with_cancelled=cancelled_in_period)
            query = self._status_filter(query, status)
            query = self._journal_order(query).offset((page - 1) * size).limit(size)
            rows = self._rows(org_id, query.all(), first=first, last=last, mark_cancelled_here=cancelled_in_period)
        authors = self._authors(org_id, first, last, method, group_id, teacher_id, q)
        return PaymentsJournal(
            as_of=ps.business_today(), **{"from": first}, to=last, page=page, size=size, total=rows_total,
            pages=(rows_total + size - 1) // size,
            totals=JournalTotals(count=count, sum=total_sum, voided_count=voided, replaced_count=replaced, kind_sum=kind_sum,
                                 cancelled_here_count=here_count, cancelled_here_sum=here_sum),
            rows=rows, authors=authors)

    @classmethod
    def _status_filter(cls, query, status: str):
        """``active`` / ``voided`` (cancelled + replaced) / ``cancelled`` (cancelled alone: nothing replaced it) / ``replaced`` (a newer payment corrects it) / all."""
        if status == "active":
            return query.filter(StudentPayment.voided_at.is_(None))
        if status == "voided":
            return query.filter(StudentPayment.voided_at.isnot(None))
        if status == "cancelled":
            return query.filter(StudentPayment.voided_at.isnot(None), ~cls._corrected())
        if status == "replaced":
            return query.filter(StudentPayment.voided_at.isnot(None), cls._corrected())
        return query

    @staticmethod
    def _journal_order(query):
        return query.order_by(StudentPayment.paid_on.desc(), StudentPayment.created_at.desc(),
                              StudentPayment.receipt_no.desc().nullslast(), StudentPayment.id.desc())

    def _authors(self, org_id: str, first: date, last: date, method, group_id, teacher_id, q) -> List[JournalAuthor]:
        """Who entered payments: over the period and the filters of the journal EXCEPT ``created_by`` (and ``status``): the options of «Кто внёс» stay whole."""
        query = self._journal_filters(
            self._journal_base(StudentPayment.created_by, func.count(StudentPayment.id)), org_id, first, last, method, group_id, teacher_id, None, q)
        found = query.filter(StudentPayment.voided_at.is_(None)).group_by(StudentPayment.created_by).all()
        users = self.service._users(uid for uid, _ in found)
        out = [JournalAuthor(user_id=str(uid), name=_staff(users.get(uid)), count=int(n)) for uid, n in found]
        out.sort(key=lambda a: (-a.count, a.name or ""))
        return out

    def _rows(self, org_id: str, triples: Sequence[Tuple[StudentPayment, Student, Group]], ledgers: Optional[Dict[UUID, bl.Ledger]] = None, *,
              first: Optional[date] = None, last: Optional[date] = None, mark_cancelled_here: bool = False) -> List[JournalRow]:
        """Journal rows of a set of payments: the ledgers of their memberships (one batch, or the ones the caller already ran), the correction chain (two queries),
        the names (one query: authors, voiders, correctors, teachers)."""
        payments = [p for p, _s, _g in triples]
        live_members = list(dict.fromkeys(p.membership_id for p in payments if p.voided_at is None))
        if ledgers is None:
            ledgers = {}
            if live_members:
                loader = ls.LedgerLoader(self.db, str(org_id), ps.business_today(), terms=False)
                ledgers = {e.membership.id: e.ledger for e in loader.run(live_members)}
        ids = [p.id for p in payments]
        was = earlier_versions(self.db, org_id, [p.replaces_payment_id for p in payments])      # the earlier versions of the corrected payments: one query per STEP of the chain
        becomes: Dict[Any, Optional[int]] = {}
        if ids:
            for new in self.db.query(StudentPayment).filter(
                    StudentPayment.org_id == org_id, StudentPayment.replaces_payment_id.in_(ids)).order_by(StudentPayment.created_at):
                becomes[new.replaces_payment_id] = new.receipt_no
        users = self.service._users(
            [x for p, _s, g in triples for x in (p.created_by, p.voided_by, g.teacher_id)] + [o.voided_by for o in was.values()])
        def history_of(p: StudentPayment) -> List[JournalHistoryItem]:
            """The earlier versions of an ACTIVE corrected payment, the OLDEST first."""
            items: List[JournalHistoryItem] = []
            seen = set()
            cur = was.get(p.replaces_payment_id) if p.replaces_payment_id else None
            while cur is not None and cur.id not in seen:
                seen.add(cur.id)
                items.append(JournalHistoryItem(
                    receipt_no=cur.receipt_no, amount=int(cur.amount), method_label=tx.method_label(cur.method), replaced_at=_iso(cur.voided_at),
                    replaced_by_name=_staff(users.get(cur.voided_by)), reason=cur.void_reason, reason_is_default=cur.void_reason == DEFAULT_REPLACE_REASON))
                cur = was.get(cur.replaces_payment_id) if cur.replaces_payment_id else None
            return items[::-1]

        out: List[JournalRow] = []
        for p, student, group in triples:
            ledger = ledgers.get(p.membership_id) if p.voided_at is None else None
            replaced_by = becomes.get(p.id)
            status = "active" if p.voided_at is None else ("replaced" if p.id in becomes else "voided")
            old = was.get(p.replaces_payment_id)
            paid_time, entered_at_text = entry_times(p.created_at, p.paid_on)
            out.append(JournalRow(
                id=str(p.id), view="cancelled_here" if mark_cancelled_here and first is not None and not (first <= p.paid_on <= last) else "paid", receipt_no=p.receipt_no, paid_on=p.paid_on, paid_time=paid_time, entered_at_text=entered_at_text, dates_text=entry_dates_text(p.created_at, p.paid_on), created_at=_iso(p.created_at), student_id=str(student.id),
                student_name=person_name(student.last_name, student.first_name) or "", display_id=student.display_id,
                membership_id=str(p.membership_id), group_id=str(group.id), group_name=group.name,
                teacher_name=_staff(users.get(group.teacher_id)), amount=int(p.amount), method=p.method or "unknown",
                method_label=tx.method_label(p.method), created_by_id=str(p.created_by) if p.created_by else None,
                created_by_name=_staff(users.get(p.created_by)), note=p.note,
                allocation_text=pv.allocation_text(ledger, str(p.id)) if ledger else None,
                allocations=pv.allocations_of(ledger, str(p.id)) if ledger else [],
                split=strip_parts(split_kinds(ledger, str(p.id)), only_nonzero=True) if ledger else [],
                refunded=ledger.refunded_from.get(str(p.id), 0) if ledger else 0,
                transferred=ledger.transferred_from.get(str(p.id), 0) if ledger else 0, status=status,
                replaces_receipt_no=old.receipt_no if old else None, replaces_amount=int(old.amount) if old else None,
                replaces_reason=old.void_reason if old else None,
                replaces_method=(old.method or "unknown") if old and (old.method or "unknown") != (p.method or "unknown") else None,
                replaces_method_label=tx.method_label(old.method) if old and (old.method or "unknown") != (p.method or "unknown") else None,
                corrected_by_name=_staff(users.get(old.voided_by)) if old else None, corrected_at=_iso(old.voided_at) if old else None,
                replaced_by_receipt_no=replaced_by, history=history_of(p) if p.voided_at is None else [], void_reason=p.void_reason if p.voided_at else None,
                voided_at=_iso(p.voided_at), voided_by_name=_staff(users.get(p.voided_by))))
        return out

    # ------------------------------------------------------------------ the money decisions (Money-1 V2)

    def decisions(self, org_id: str, first: date, last: date, *, kind: Optional[str] = None, actor: Optional[UUID] = None, page: int = 1, size: int = 25,
                  owner: bool) -> DecisionsPage:
        """«Денежные решения»: who cancelled / corrected a payment, forgave a debt, returned an advance - and cancelled that - in the period (business days), newest first.
        Read from ``group_audit`` (one line per decision, written in the transaction of the decision): the author, the reason, the debt before -> after."""
        from src.models.auth import GroupAudit

        validate_range(first, last)
        size = max(1, min(size, MAX_JOURNAL_PAGE))
        page = max(1, page)
        if kind and kind not in DECISION_LABELS:
            raise PaymentInvalid("Неизвестный вид решения")
        event_clauses = {k: and_(GroupAudit.action == action, cond(GroupAudit.snapshot)) for k, (action, cond, _) in EVENT_KINDS.items()}
        plain = [a for a in DECISION_ACTIONS if a != AUDIT_PAYMENT_REPLACE]
        wanted = (event_clauses[kind] if kind in event_clauses else GroupAudit.action == kind) if kind else or_(
            GroupAudit.action.in_(plain), and_(GroupAudit.action == AUDIT_PAYMENT_REPLACE, GroupAudit.snapshot["event"].astext.is_(None)), *event_clauses.values())
        if kind == AUDIT_PAYMENT_REPLACE:                                   # a correction is not a restoration: the restoration has its own kind
            wanted = and_(wanted, GroupAudit.snapshot["event"].astext.is_(None))
        lo, hi = self.utc_bounds(first, last)                               # a range on ``created_at``: the index ``(org_id, created_at)`` serves it (R3 К12)
        query = self.db.query(GroupAudit).filter(GroupAudit.org_id == org_id, wanted, GroupAudit.created_at >= lo, GroupAudit.created_at < hi)
        if actor:
            query = query.filter(GroupAudit.actor_id == actor)
        total = query.count()
        extra = self._money_lines(org_id, lo, hi, kind, actor)          # LEDGER-FREEZE Б1: few lines, read whole; with them the page is cut from the two sources together
        found = query.order_by(GroupAudit.created_at.desc(), GroupAudit.id.desc()).offset(0 if extra else (page - 1) * size).limit(page * size if extra else size).all()
        student_ids = [UUID(a.snapshot["student_id"]) for a in found if a.snapshot.get("student_id")]
        students = {s.id: s for s in self.db.query(Student).filter(Student.org_id == org_id, Student.id.in_(student_ids)).all()} if student_ids else {}
        groups = {g.id: g for g in self.db.query(Group).filter(Group.org_id == org_id, Group.id.in_({a.group_id for a in found})).all()} if found else {}
        users = self.service._users(a.actor_id for a in found)
        earliest = self.db.query(func.min(GroupAudit.created_at)).filter(GroupAudit.org_id == org_id, GroupAudit.action.in_((AUDIT_PAYMENT_VOID, AUDIT_PAYMENT_REPLACE))).scalar()
        rows = []
        used_of = self._forgiveness_used(org_id, found)                      # PAY-TAILS А7.4: every role that may open the journal (the route is closed by the right to money) sees it
        membership_group = self._membership_groups(org_id, {UUID(v) for a in found for k in ("from_membership_id", "to_membership_id") if (v := (a.snapshot or {}).get(k))})
        pause_group = self._pause_groups(org_id, {UUID(v) for a in found if (v := (a.snapshot or {}).get("moved_from_pause_id"))})
        for a in found:
            snap = a.snapshot or {}
            student = students.get(UUID(snap["student_id"])) if snap.get("student_id") else None
            kind_of = decision_kind(a.action, snap)
            rows.append(DecisionRow(
                text=self._decision_text(kind_of, snap, membership_group, groups.get(a.group_id)),
                **self._decision_fields(kind_of, snap, a.created_at, membership_group, pause_group, groups.get(a.group_id)),
                id=str(a.id), at=_iso(a.created_at), kind=kind_of, kind_label=DECISION_LABELS[kind_of], student_id=snap.get("student_id"),
                student_name=person_name(student.last_name, student.first_name) or "" if student else "", group_name=groups[a.group_id].name if a.group_id in groups else None,
                amount=int(snap.get("amount") or 0), new_amount=snap.get("new_amount"), used=used_of.get(str(a.id)),
                used_text=tx.forgiven_used_text(used_of.get(str(a.id)), int(snap.get("amount") or 0)), receipt_no=snap.get("receipt_no"), reason=snap.get("reason"),
                actor_name=_staff(users.get(a.actor_id)), debt_before=snap.get("debt_before"), debt_after=snap.get("debt_after"),
                consequence=tx.decision_consequence(snap, owner=owner)))
        if extra:
            rows = sorted([*rows, *extra], key=lambda r: (r.at or "", r.id), reverse=True)[(page - 1) * size: page * size]
            total += len(extra)
        return DecisionsPage(as_of=ps.business_today(), **{"from": first}, to=last, page=page, size=size, total=total, pages=(total + size - 1) // size,
                             since=_business_moment(earliest).date() if earliest else None, rows=rows)

    def _money_lines(self, org_id: str, lo: datetime, hi: datetime, kind: Optional[str], actor: Optional[UUID]) -> List[DecisionRow]:
        """LEDGER-FREEZE Б1: the lines of the journal of money «долг после исправления / после отметки / снят» of the period as rows of the journal of decisions (one line - one student; the words are the server's)."""
        from src.models.auth import OrgMoneyAudit

        if kind and kind not in MONEY_LINE_LABELS:
            return []
        actions = (kind,) if kind else tuple(MONEY_LINE_LABELS)
        query = self.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == org_id, OrgMoneyAudit.action.in_(actions), OrgMoneyAudit.occurred_at >= lo, OrgMoneyAudit.occurred_at < hi)
        if actor:
            query = query.filter(OrgMoneyAudit.actor_id == actor)
        found = query.order_by(OrgMoneyAudit.occurred_at.desc(), OrgMoneyAudit.id.desc()).limit(MAX_JOURNAL_PAGE * 10).all()
        if not found:
            return []
        student_ids = [UUID(a.details["studentId"]) for a in found if (a.details or {}).get("studentId")]
        students = {st.id: st for st in self.db.query(Student).filter(Student.org_id == org_id, Student.id.in_(student_ids)).all()} if student_ids else {}
        group_ids = [UUID(a.details["groupId"]) for a in found if (a.details or {}).get("groupId")]
        groups = {g.id: g for g in self.db.query(Group).filter(Group.org_id == org_id, Group.id.in_(group_ids)).all()} if group_ids else {}
        users = self.service._users(a.actor_id for a in found)
        member_ids = [UUID(a.details["membershipId"]) for a in found if (a.details or {}).get("membershipId") and a.action == DEBT_AFTER_MARK]
        left = {mid: at for mid, at in self.db.query(StudentGroup.id, StudentGroup.left_at).filter(StudentGroup.id.in_(member_ids), StudentGroup.left_at.isnot(None)).all()} if member_ids else {}
        out = []
        for a in found:
            d = a.details or {}
            uz_pairs.remember(d)          # UZ-С3 А2: the pairs frozen with the line (an Uzbek reader only)
            student = students.get(UUID(d["studentId"])) if d.get("studentId") else None
            group = groups.get(UUID(d["groupId"])) if d.get("groupId") else None
            debt_line = a.action in (DEBT_CONFIRMED, DEBT_AFTER_MARK, DEBT_AFTER_SCHEDULE)
            said = _debt_line_text(a.action, d) if a.action in (DEBT_CONFIRMED, DEBT_AFTER_MARK, DEBT_AFTER_SCHEDULE, DEBT_CONFIRMED_UNDONE) else None
            total = int(d.get("total") or d.get("debt") or 0)
            extra: Dict[str, Any] = {}
            if debt_line:          # Д17: the line is the DEBT: the column «Долг» «0 → 100 000» as every other line of the journal fills it, the column «Сумма» is empty; ``line`` is what follows «Ученик · группа — » (the name of the kind is the badge)
                extra.update(debt_before=0, debt_after=total, line=said)
            elif a.action == DEBT_CONFIRMED_UNDONE:          # П6 + С3: the taking back is the mirror of the direct line: «Долг» «100 000 → 0», what was taken back in ``line``, the column «Сумма» is empty
                extra.update(debt_before=int(d["before"]) if d.get("before") is not None else total, debt_after=int(d.get("after") or 0) if d.get("before") is not None else 0, line=said)
            if a.action == DEBT_AFTER_MARK:          # Д7: «отметка: Рахимова Д. · уход 21.11» - no agreement with the gender; the leaving only when the student has left
                gone = left.get(UUID(d["membershipId"])) if d.get("membershipId") else None
                who = short_name(users.get(a.actor_id)) or "—"
                extra["sub"] = f"Отмечено после ухода ученика {tx.ddmm(bc.utc_to_business_date(gone))} — {who}" if gone is not None else f"Отмечено — {who}"
            out.append(DecisionRow(
                id=str(a.id), at=_iso(a.occurred_at), kind=a.action, kind_label=MONEY_LINE_LABELS[a.action], student_id=d.get("studentId"),
                student_name=person_name(student.last_name, student.first_name) or "" if student else "", group_name=group.name if group else None,
                amount=0 if debt_line or a.action == DEBT_CONFIRMED_UNDONE else total, actor_name=_staff(users.get(a.actor_id)), text=d.get("text"), **extra))
        return out

    def _forgiveness_used(self, org_id: str, found) -> Dict[str, int]:
        """``{audit line id: used}`` for the forgiveness lines of a page of decisions that are still live (PAY-TAILS Р5: the line keeps the sum that was entered; the words say how much of it covered a charge)."""
        wanted = {}
        for a in found:
            snap = a.snapshot or {}
            if a.action == AUDIT_WRITEOFF and snap.get("writeoff_id") and snap.get("membership_id"):
                wanted[str(a.id)] = (snap["writeoff_id"], UUID(snap["membership_id"]))
        if not wanted:
            return {}
        loader = ls.LedgerLoader(self.db, str(org_id), ps.business_today(), terms=False)
        ledgers = {e.membership.id: e.ledger for e in loader.run(list({m for _, m in wanted.values()}))}
        voided = {str(i) for (i,) in self.db.query(StudentWriteoff.id).filter(StudentWriteoff.org_id == org_id, StudentWriteoff.id.in_([UUID(w) for w, _ in wanted.values()]), StudentWriteoff.voided_at.isnot(None)).all()}
        return {line: ledgers[m].forgiven_used_by.get(w, 0) for line, (w, m) in wanted.items() if m in ledgers and w not in voided}

    def _membership_groups(self, org_id: str, ids: set) -> Dict[UUID, str]:
        """``{membership id: the name of its group}`` for the lines of the journal that name memberships (a transfer: from -> to)."""
        if not ids:
            return {}
        return {mid: name for mid, name in self.db.query(StudentGroup.id, Group.name).join(Group, Group.id == StudentGroup.group_id).filter(Group.org_id == org_id, StudentGroup.id.in_(ids)).all()}

    def _pause_groups(self, org_id: str, ids: set) -> Dict[UUID, str]:
        """``{pause id: the name of the group it lives in}`` - the source of a moved pause."""
        if not ids:
            return {}
        return {pid: name for pid, name in self.db.query(MembershipPause.id, Group.name).join(StudentGroup, StudentGroup.id == MembershipPause.membership_id)
                .join(Group, Group.id == StudentGroup.group_id).filter(Group.org_id == org_id, MembershipPause.id.in_(ids)).all()}

    @staticmethod
    def _decision_fields(kind: str, snap: Dict[str, Any], created_at: datetime, names: Dict[UUID, str], pause_names: Dict[UUID, str], group: Optional[Group]) -> Dict[str, Any]:
        """R3 П5: the facts of a line of the journal as fields (from the same snapshot the text is made of; nothing is read back from the text).  No sums: the roles without the right of money get these as they are."""
        def day(value: Optional[str]) -> Optional[date]:
            return date.fromisoformat(value) if value else None

        out: Dict[str, Any] = {}
        if kind == AUDIT_TRANSFER:
            out.update(from_group_name=names.get(UUID(snap["from_membership_id"])) if snap.get("from_membership_id") else None,
                       to_group_name=names.get(UUID(snap["to_membership_id"])) if snap.get("to_membership_id") else None, carried_pay_from=day(snap.get("pay_from")))
        elif kind == "pause_moved":
            out.update(from_group_name=pause_names.get(UUID(snap["moved_from_pause_id"])), to_group_name=group.name if group else None,
                       first_day=day(snap.get("first_day")), last_day=day(snap.get("last_day")))
        elif kind == "payment_restored":
            out.update(new_receipt_no=snap.get("new_receipt_no"))
        elif kind == "leave_undone":
            out.update(restored=snap.get("restored_counts") or {})
        operation = day(snap.get("effective_on") or snap.get("new_paid_on") or snap.get("paid_on"))
        if operation is not None and operation != ps.business_date(created_at):
            out["paid_on"] = operation
        return out

    @staticmethod
    def _decision_text(kind: str, snap: Dict[str, Any], names: Dict[UUID, str], group: Optional[Group]) -> Optional[str]:
        """Money-2 Э7: the line of the journal in words (a transfer, a restored payment, a cancelled leaving, a moved pause) - from the facts of the line itself."""
        def at(day: Optional[str]) -> str:
            return date.fromisoformat(day).strftime("%d.%m.%Y") if day else ""

        if kind == AUDIT_TRANSFER:
            was, now = (names.get(UUID(snap[k])) if snap.get(k) else None for k in ("from_membership_id", "to_membership_id"))
            text = f"Перевод из «{was or '—'}» в «{now or '—'}»: перенесено {tx.money(int(snap.get('amount') or 0))}"
            return text + (f"; «Оплата с {at(snap['pay_from'])}» перенесена вместе с учеником" if snap.get("pay_from") else "")
        if kind == "payment_restored":
            return f"Оплата № {snap.get('receipt_no')} на {tx.money(int(snap.get('amount') or 0))} от {at(snap.get('paid_on'))} восстановлена как № {snap.get('new_receipt_no')}"
        if kind == "leave_undone":
            count = sum((snap.get("restored_counts") or {}).values())
            text = "Ученика убрали и в тот же день вернули — всё осталось как было: цены и паузы сохранены"
            if count:
                text = f"Ученика убрали и в тот же день вернули — всё осталось как было: цены и паузы сохранены: {count} {tx.plural(count, 'запись', 'записи', 'записей')}"
            return text + (". " + leave_undo.FORGIVENESS_NOT_BACK if snap.get("forgiveness_cancelled") else "")
        if kind == "pause_moved":
            return f"Пауза {at(snap.get('first_day'))}–{at(snap.get('last_day'))} перенесена в группу «{group.name if group else '—'}» вместе с учеником"
        return None

    # ------------------------------------------------------------------ journal file

    def journal_file(
        self, org_id: str, first: date, last: date, *, fmt: str = "xlsx", method: Optional[str] = None,
        group_id: Optional[UUID] = None, teacher_id: Optional[UUID] = None, created_by: Optional[UUID] = None,
        q: Optional[str] = None, status: str = "all", kind: Optional[str] = None, with_replaced: bool = False, cancelled_in_period: bool = False,
    ) -> Tuple[bytes, str, str]:
        """``(bytes, content type, filename)`` of the whole filtered journal (xlsx / csv); a cell that starts with = + - @ TAB CR never runs.  ``kind`` keeps the rows
        that have the kind in their split (the same set as the page).

        The file NEVER holds a replaced payment (a newer one corrects it; its story is in the «Подробности» of the corrected row): ``status`` all = active +
        cancelled, ``voided`` / ``cancelled`` = the cancelled ones, ``replaced`` = an empty file."""
        validate_range(first, last)
        count, _total_sum, voided, replaced = self._journal_totals(org_id, first, last, method, group_id, teacher_id, created_by, q)
        kind_sum = None
        cancelled = voided - replaced
        if kind:
            ids, ledgers, _total, kind_sum = self._kind_set(org_id, first, last, method, group_id, teacher_id, created_by, q, status, kind)
            if len(ids) > MAX_EXPORT_ROWS:
                raise ExportTooLong("Слишком много оплат для файла — сузьте период или фильтры")
            rows = self._rows(org_id, self._journal_order(self._journal_base(StudentPayment, Student, Group).filter(
                StudentPayment.id.in_(ids))).all(), ledgers) if ids else []
        else:
            here = self._cancelled_here_totals(org_id, first, last, method, group_id, teacher_id, created_by, q)[0] if cancelled_in_period else 0       # R3 Д10: the lines added by ``cancelled_in_period`` count too
            if {"active": count, "voided": cancelled + here, "cancelled": cancelled + here, "replaced": replaced if with_replaced else 0}.get(status, count + cancelled + here + (replaced if with_replaced else 0)) > MAX_EXPORT_ROWS:
                raise ExportTooLong("Слишком много оплат для файла — сузьте период или фильтры")
            rows = []
            if status != "replaced" or with_replaced:
                query = self._journal_filters(
                    self._journal_base(StudentPayment, Student, Group), org_id, first, last, method, group_id, teacher_id, created_by, q, with_cancelled=cancelled_in_period)
                if status == "all":
                    if not with_replaced:
                        query = query.filter(or_(StudentPayment.voided_at.is_(None), ~self._corrected()))
                elif status == "replaced":
                    query = self._status_filter(query, "replaced")
                else:
                    query = self._status_filter(query, "active" if status == "active" else "cancelled")
                rows = self._rows(org_id, self._journal_order(query).all(), first=first, last=last, mark_cancelled_here=cancelled_in_period)
        rows = rows if with_replaced else jx.emitted(rows)
        as_of = ps.business_today()
        org = self.db.get(Organization, org_id)
        filters = self._filter_words(org_id, method, group_id, teacher_id, created_by, q, status, kind)
        kind_label = tx.INCOME_KIND_LABELS[kind] if kind else None
        if fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf, delimiter=";")
            for line in jx.title_lines(rows, org_name=org.name if org else None, as_of=as_of, first=first, last=last, filters=filters,
                                       kind_label=f"Сумма «{kind_label}»" if kind else None, kind_sum=kind_sum):
                writer.writerow(csv_safe_row([say(line)]))
            writer.writerow([])
            writer.writerow([say(h) for h in jx.HEADER])
            for r in rows:
                values = jx.table_values(r)
                values[jx.COL["date"] - 1] = r.paid_on.strftime("%d.%m.%Y")
                entered = values[jx.COL["entered"] - 1]
                values[jx.COL["entered"] - 1] = entered.strftime("%d.%m.%Y %H:%M") if entered else ""
                values[jx.COL["details"] - 1] = (values[jx.COL["details"] - 1] or "").replace("\n", " | ")
                writer.writerow(csv_safe_row(["" if v is None else v for v in values]))
            return ("﻿" + buf.getvalue()).encode("utf-8"), "text/csv; charset=utf-8", f"payments-{first.isoformat()}-{last.isoformat()}.csv"
        data = jx.build_journal_xlsx(rows, org_name=org.name if org else None, as_of=as_of, first=first, last=last, filters=filters,
                                     kind_label=f"Сумма «{kind_label}»" if kind else None, kind_sum=kind_sum)
        return data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", jx.journal_file_name(first, last)

    def _filter_words(self, org_id: str, method, group_id, teacher_id, created_by, q, status: str, kind) -> List[str]:
        """The filters of the file in words (the second line of the title block); what is not filtered is not mentioned."""
        words: List[str] = []
        if method:
            words.append(f"Способ: {tx.method_label(method)}")
        if group_id:
            group = self.db.query(Group.name).filter(Group.id == group_id, Group.org_id == org_id).first()
            words.append(f"Группа: {group[0]}" if group else "")
        people = self.service._staff_of(org_id, (teacher_id, created_by))
        if teacher_id:
            words.append(f"Преподаватель: {_staff(people.get(teacher_id)) or NOT_IN_CENTRE}")
        if created_by:
            words.append(f"Кто внёс: {_staff(people.get(created_by)) or NOT_IN_CENTRE}")
        if q and q.strip():
            words.append(f"Поиск: «{q.strip()}»")
        if status in jx.STATUS_WORDS:
            words.append(jx.STATUS_WORDS[status].capitalize())
        if kind:
            words.append(f"Только оплаты, где есть: {tx.INCOME_KIND_LABELS[kind]}")
        return [w for w in words if w and not w.endswith(": ")]

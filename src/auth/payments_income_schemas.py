"""ALGO - INCOME-2 («Поступления» v2): response models of the income overview, the month collection and the payments journal.

Design: ``artifacts/partner_doc_check/income2_spec.md``.  Every number comes from the ledger / the payment rows of the server; the front
shows them and never adds anything up.  Same convention as PAY-2: a field with a default is always present in the JSON.
"""
from __future__ import annotations

from datetime import date as date_type
from typing import Dict, List, Literal, Optional

from pydantic import ConfigDict, Field

from .payments_schemas import Allocation, PayModel, PaymentMethod, ReceiptsPosition

IncomePeriodKind = Literal["day", "week", "month", "custom"]
JournalStatus = Literal["active", "voided", "replaced"]
JournalKind = Literal["old_debt", "current", "forward", "advance", "refunded", "transferred"]  # the kinds of ``split`` / of the strip


class IncomePeriod(PayModel):
    """A period and its name in the owner's words."""

    kind: IncomePeriodKind
    from_: date_type = Field(..., alias="from")
    to: date_type
    label: str  # «октябрь» | «сегодня» | «21 октября» | «неделя 12–18 октября» | «период 03.10–20.10»
    days: int
    in_progress: bool = False  # today lies inside the period (the comparison is like for like)

    model_config = ConfigDict(populate_by_name=True, json_schema_serialization_defaults_required=True)


class IncomeTotals(PayModel):
    """Where the money of the period went.  ``to_past_debt + to_current + to_forward + to_advance + refunded_from_received + transferred == received``.
    Each payment is split by the CURRENT ledger allocation, every piece classified relative to the payment's own date (see ``IncomeStripPart``)."""

    received: int = 0  # money payments entered in the period (transfers between groups are not receipts)
    payments_count: int = 0
    refunded: int = 0  # refunds dated in the period (money given back in the period)
    refunded_from_received: int = 0  # the part of the period's payments that was given back afterwards
    transferred: int = 0  # the part of the period's payments that moved to another group of the student
    to_past_debt: int = 0  # the period's payments by what they paid (relative to each payment's date)
    to_current: int = 0
    to_forward: int = 0  # S1: paid FORWARD - a period that starts after the payment's date and has been consumed since (was inside ``to_advance``)
    to_advance: int = 0  # S1: money no period has absorbed yet (the ledger's advance); always <= position.advance_total
    written_off: int = 0  # debts forgiven in the period
    net_received: int = 0  # received - refunded


class IncomeStripPart(PayModel):
    """One part of «Куда ушли деньги» (the labels are the server's words): ``old_debt`` «на старые долги» (the period ended before the payment's date), ``current`` «за текущий период»
    (the period contains it), ``forward`` «вперёд (за будущие периоды)» (starts after it, consumed since), ``advance`` «пока не потрачено (аванс)», ``refunded``, ``transferred``."""

    kind: Literal["old_debt", "current", "forward", "advance", "refunded", "transferred"]
    label: str
    amount: int = 0


class IncomeMethod(PayModel):
    method: PaymentMethod
    label: str  # «Наличные» | «Карта» | «Перевод» | «Click» | «Payme» | «Другое» | «Способ не указан»
    amount: int = 0
    count: int = 0


class IncomeDay(PayModel):
    """A bar of the chart.  EVERY day of the period is present (zeros included); a period longer than 92 days is cut by months."""

    bucket: str  # "2026-10-21" | "2026-10"
    received: int = 0
    count: int = 0


class IncomeCash(PayModel):
    """«Наличные в кассе за сегодня» - only when the period is one day."""

    date: date_type
    label: str  # «Наличные в кассе за сегодня» | «Наличные в кассе за 21 октября»
    cash_received: int = 0
    cash_refunded: int = 0  # refunds paid out in cash that day (money handed out)
    cash_cancelled: int = 0  # Money-1 Г-17b: cash payments of an earlier day cancelled that day (a correction of a record, not money handed out)
    cash_corrected: int = 0  # Money-1 Р-11: signed difference of the cash payments of an earlier day corrected that day (new - old), not a cancellation
    expected: int = 0  # cash_received - cash_refunded - cash_cancelled + cash_corrected
    payments_count: int = 0
    text: str
    scope: str = "centre"  # the till of the whole centre, always: group / teacher / method filters never narrow it
    filtered_view: bool = False  # true when a group or teacher filter is active: say «в кассе центра за сегодня (все группы)»
    scope_text: Optional[str] = None  # «в кассе центра за сегодня (все группы)» when filtered_view, else null


class CollectionRow(PayModel):
    """One group of «Собрано за месяц» (or the total).  ``charged`` = the cost of the periods that BEGAN in the month."""

    group_id: Optional[str] = None  # null in the total
    group_name: Optional[str] = None
    teacher_id: Optional[str] = None
    teacher_name: Optional[str] = None
    charged: int = 0
    paid: int = 0  # how much of it is covered by money (any payment, advances of earlier months included)
    forgiven: int = 0
    debt: int = 0  # PAY-DUE 10.2: of what is unpaid (charged - paid - forgiven), the parts of the month whose term has passed (a «Долг»)
    due: int = 0   # the rest of the month's unpaid sum: «К оплате» (``debt + due`` = charged - paid - forgiven)
    students: int = 0  # students charged in the month
    debtors: int = 0  # DISTINCT students with a debt part in the month (a student who owes in two groups counts once in the total)
    due_students: int = 0  # DISTINCT students with a sum «К оплате» in the month
    debt_text: Optional[str] = None  # «Долг 120 000 сум» (null at zero): the words of the server
    due_text: Optional[str] = None  # «К оплате 80 000 сум» (null at zero)
    pct: Optional[int] = None  # floor(paid * 100 / charged): 100 only when the whole cost is paid; null when nothing is charged


class MonthCollection(PayModel):
    month: str  # "2026-10"
    month_label: str  # «октябрь 2026»
    from_: date_type = Field(..., alias="from")
    to: date_type
    text: str  # «Оплачено 1 900 000 из 2 500 000 сум (76%)» - the line of the card
    total: CollectionRow
    groups: List[CollectionRow] = Field(default_factory=list)  # worst «Собрано %» first; a group with nothing charged is not listed

    model_config = ConfigDict(populate_by_name=True, json_schema_serialization_defaults_required=True)


class IncomePosition(ReceiptsPosition):
    """Where the centre stands TODAY (the two cards «Долг на сегодня» and «Аванс»): the receipts position plus the students with an advance."""

    students_with_advance: int = 0  # DISTINCT students (a student with an advance in two groups counts once)


class IncomeCheck(PayModel):
    code: Literal[
        "received_eq_strip", "refunded_eq_rows", "received_eq_methods", "received_eq_series", "received_eq_journal", "collection_total_eq_groups",
        # Σ of the strip by kind == Σ of the journal rows' split by kind (same filters); present for a kind when either side is non-zero
        "strip_old_debt_eq_journal", "strip_current_eq_journal", "strip_forward_eq_journal", "strip_advance_eq_journal", "strip_refunded_eq_journal",
        "strip_transferred_eq_journal",
    ]
    left: int
    right: int
    diff: int


class IncomeOverview(PayModel):
    """``GET /org/payments/income``: the whole page above the journal in one answer."""

    as_of: date_type
    period: IncomePeriod
    previous_period: IncomePeriod  # the same kind of period before it (a running one is cut to the same number of days)
    previous_label: str  # the human name of that period, ALWAYS present (also when it had no payments): «сентябрь» | «вчера» | «прошлая неделя» | «12–18 окт.»
    previous_hint: Optional[str] = None  # the comparison phrase in the dative, ready to follow «к»: «сентябрю» / «1–22 сентября» / «тем же дням прошлой недели (12–15 окт.)»
    current: IncomeTotals
    previous: IncomeTotals  # the totals of ``previous_period``
    delta_amount: int = 0  # current.received - previous.received
    delta_pct: Optional[int] = None  # null when the previous period received nothing
    delta_direction: Optional[Literal["up", "down", "same"]] = None  # null when there is nothing to compare with
    delta_text: Optional[str] = None  # «12% к сентябрю» (the front adds ▲ / ▼ and the colour by ``delta_direction``)
    summary_text: str
    refunded_total: int = 0  # all live refunds dated in the period (== ``current.refunded``); the strip row «возвращено из этих денег» is only the part taken from the period's own receipts
    refunded_from_earlier: int = 0  # ``refunded_total`` - the strip row (>= 0): refunds that took the money of earlier periods
    refunded_text: Optional[str] = None  # «Всего возвращено за период: 140 000 сум (из них 50 000 сум — из денег прошлых периодов)»; null when nothing was refunded
    by_method: List[IncomeMethod] = Field(default_factory=list)  # only the methods that were used
    strip: List[IncomeStripPart] = Field(default_factory=list)  # «Куда ушли деньги»: the six parts of ``current`` (zeros included) with the server's labels; the amounts sum to ``current.received``
    series: List[IncomeDay] = Field(default_factory=list)
    series_by: Literal["day", "month"] = "day"
    cash: Optional[IncomeCash] = None
    collection: Optional[MonthCollection] = None  # only for a month period
    position: IncomePosition
    checks: List[IncomeCheck] = Field(default_factory=list)
    ok: bool = True  # every check has diff 0 («Сходится»)


class JournalAuthor(PayModel):
    user_id: str
    name: Optional[str] = None
    count: int = 0


class JournalHistoryItem(PayModel):
    """One earlier version of a corrected payment (the payment that was replaced), for the «Подробности» of the screen and of the file."""

    receipt_no: Optional[int] = None  # the receipt of that version
    amount: int  # what it was, sum
    method_label: str  # «Наличные» / «Click» ... (the method of THAT version)
    replaced_at: Optional[str] = None  # naive UTC, ISO: when that version was replaced (cancelled by the correction)
    replaced_by_name: Optional[str] = None  # who corrected it
    reason: Optional[str] = None  # the reason typed for the correction
    reason_is_default: bool = Field(default=False, exclude=True)  # UZ-P0 С3: the reason is the one the ledger stored when none was typed (set where the history is read; not in the answer: the file reads it)


class JournalRow(PayModel):
    id: str
    view: str = "paid"  # Money-1 V2: "paid" - the payment of the period; "cancelled_here" - paid earlier, CANCELLED in this period (only with ``cancelled_in_period``)
    receipt_no: Optional[int] = None
    paid_on: date_type
    paid_time: Optional[str] = None  # "14:35" - the entry time, Tashkent; ONLY when the payment was entered on its own day (paid_on), null for a back-dated one
    entered_at_text: Optional[str] = None  # «внесена 21.10 в 11:40» (Tashkent) when the payment was entered on another day than paid_on, else null
    dates_text: Optional[str] = None  # Money-1 Г-17: «внесена 22.10 · дата оплаты 21.10» - both dates of a payment entered on another day (the till counts the entry, the debt the date), else null
    created_at: Optional[str] = None  # naive UTC, ISO (the raw moment of entry)
    student_id: str
    student_name: str
    display_id: Optional[str] = None
    membership_id: str
    group_id: str
    group_name: str
    teacher_name: Optional[str] = None
    amount: int
    method: PaymentMethod
    method_label: str
    created_by_id: Optional[str] = None
    created_by_name: Optional[str] = None
    note: Optional[str] = None
    allocation_text: Optional[str] = None  # «за сентябрь — 200 000 · аванс — 50 000»; null on a voided / replaced payment
    allocations: List[Allocation] = Field(default_factory=list)
    split: List[IncomeStripPart] = Field(default_factory=list)  # the same kinds as the strip, only the non-zero parts of THIS payment; the rows of a set sum to the strip of the same filters
    refunded: int = 0
    transferred: int = 0
    status: JournalStatus = "active"
    replaces_receipt_no: Optional[int] = None  # this payment corrects that one
    replaces_amount: Optional[int] = None
    replaces_reason: Optional[str] = None  # the reason of the correction (the old payment's void reason; «Исправлено» when none was typed)
    replaces_method: Optional[PaymentMethod] = None  # the method of the corrected payment - ONLY when it differs from this one's, else null
    replaces_method_label: Optional[str] = None
    corrected_by_name: Optional[str] = None  # who corrected (voided the old payment and entered this one)
    corrected_at: Optional[str] = None  # naive UTC, ISO: when
    replaced_by_receipt_no: Optional[int] = None  # this payment was corrected by that one (status replaced)
    history: List[JournalHistoryItem] = Field(default_factory=list)  # ACTIVE corrected payment only: the earlier versions, OLDEST FIRST (empty for a payment that was never corrected)
    void_reason: Optional[str] = None
    voided_at: Optional[str] = None
    voided_by_name: Optional[str] = None


class JournalTotals(PayModel):
    """Of the ACTIVE payments of the filtered set; ``sum`` equals the period's «Поступило» for the same filters (with ``kind``: of the rows that have the kind, whole amounts)."""

    count: int = 0
    sum: int = 0
    voided_count: int = 0  # cancelled + replaced rows of the same set (they are in ``rows`` for status all / voided, but not in count / sum); NOT affected by ``status``; with ``kind`` 0 (such rows have no split)
    replaced_count: int = 0  # of them: the ones that were corrected by a new payment (status replaced); cancelled alone = voided_count - replaced_count
    cancelled_here_count: int = 0  # Money-1 V2 (``cancelled_in_period``): payments of an earlier period cancelled in this one (rows ``view=cancelled_here``); NOT in count / sum
    cancelled_here_sum: int = 0
    kind_sum: Optional[int] = None  # only with ``kind``: the sum of THAT kind's part over the filtered active rows == the strip's amount of the kind (same period and filters); else null


class PaymentsJournal(PayModel):
    """``GET /org/payments/journal``."""

    as_of: date_type
    from_: date_type = Field(..., alias="from")
    to: date_type
    page: int = 1
    size: int = 25
    total: int = 0  # rows of the filtered set (voided included) - for the pager
    pages: int = 0
    totals: JournalTotals
    rows: List[JournalRow] = Field(default_factory=list)
    authors: List[JournalAuthor] = Field(
        default_factory=list,
        description="Who entered payments (for the «Кто внёс» filter): counted over the period and ALL the other filters (method, group, teacher, q) "
                    "but IGNORING ``created_by`` (and ``status``), so choosing a person does not collapse the options to that person.")

    model_config = ConfigDict(populate_by_name=True, json_schema_serialization_defaults_required=True)


class DecisionRow(PayModel):
    """Money-1 V2: one money decision of the staff (a cancelled / corrected payment, a forgiveness, a refund and their cancellation) with its author and reason."""

    id: str
    at: Optional[str] = None  # naive UTC, ISO
    kind: str
    kind_label: str
    student_id: Optional[str] = None
    student_name: str = ""
    group_name: Optional[str] = None
    amount: int = 0
    new_amount: Optional[int] = None  # a corrected payment: the new sum
    used: Optional[int] = None  # a forgiveness: the part of ``amount`` (what was entered) that covered a charge today (PAY-TAILS Р5); null on other lines and for the roles without the right to the money
    used_text: Optional[str] = None  # «использовано N сум» - only when ``used`` < ``amount``
    receipt_no: Optional[int] = None
    reason: Optional[str] = None
    actor_name: Optional[str] = None
    debt_before: Optional[int] = None
    debt_after: Optional[int] = None
    consequence: Optional[str] = None  # Money-1 Г-4: «В группе «B» появился долг 900 000 сум» (a payment cancelled after a transfer)
    sub: Optional[str] = None  # Д7: the quiet line of a debt after a mark of attendance: «отметка: Рахимова Д. · уход 21.11» (no agreement with the gender; the leaving only when the student has left)
    line: Optional[str] = None  # Д17: a confirmed debt / a debt after a mark: the text after «Ученик · группа — » («долг 100 000 после отметки 12.11»); ``text`` is unchanged
    text: Optional[str] = None  # Money-2 Э7: the line in words (a transfer: from -> to and the sum; a restored payment; a cancelled leaving; a moved pause), from the server
    # R3 П5: the same facts as fields (a screen never parses ``text``).  ``group_name`` of a transfer line is the TARGET group (the line is written on the new membership).
    from_group_name: Optional[str] = None      # a transfer / a moved pause: the group the student (the pause) came from
    to_group_name: Optional[str] = None        # ... and the group it went to
    first_day: Optional[date_type] = None      # a moved pause
    last_day: Optional[date_type] = None
    new_receipt_no: Optional[int] = None       # a restored payment: the number of the NEW record
    paid_on: Optional[date_type] = None        # the date of the operation itself (of the payment / the refund / the forgiveness), only when it is not the day of the line
    carried_pay_from: Optional[date_type] = None   # a transfer: the «Оплата с» that went along with the student (it had not begun)
    restored: Optional[Dict[str, int]] = None  # a cancelled leaving: what came back, by kind -> how many (individual_price, scheduled_price, pause)


class DecisionsPage(PayModel):
    as_of: date_type
    from_: date_type = Field(..., alias="from")
    to: date_type
    page: int
    size: int
    total: int
    pages: int
    since: Optional[date_type] = None  # the business day of the earliest record of the new actions (cancelled / corrected payment); null - none yet: the journal is kept from that day
    rows: List[DecisionRow]

    model_config = {"populate_by_name": True}

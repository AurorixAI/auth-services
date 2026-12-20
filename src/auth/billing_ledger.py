"""
ALGO - PAY-2: the student's account in a group as ONE pure function (design ``pay2_tech_design.md`` §1).

No database, no clock, no time zone: everything arrives in ``LedgerInput`` (business dates of Asia/Tashkent, ``today``
as a parameter) and ``run_ledger`` returns the whole truth: the charges (segments), where every sum of money went
(allocations), debt / advance, "paid until", the status, the lessons covered and the statement events.  Facts are stored
(payments, write-offs, refunds, transfers, stays, prices, settings); everything else is derived here, so voiding or
correcting a payment, a new price or a transfer needs no "recalculation" - the next call gives the new answer.

The money line.  Credits (payments, transfers in, write-offs) are laid one after another in the order
``(on, created_at, id)``; segments (charges) are laid in chronological order.  The money that falls on a segment is the
intersection of the two intervals - "the oldest debt first" without any loop over payments.  A segment with ``n`` billable
days and charge ``c`` that holds ``m`` is paid for ``floor(m * n / c)`` days (a day is paid only when paid in full; the rest
is a "partial day" that goes on counting towards the next payment).  Only the charge is rounded (``round_1000``), never the
money.  Whole sums are ``int``; ``//`` is the only division.

PAY-F: a lesson that the CENTRE cancelled (kind ``centre``) is paid back by the next payment when the centre asked for it (``recalc_versions``).  The
"recalculation" is a credit of kind ``recalc`` that ``run_ledger`` derives from the facts (the cancelled lessons, the periods, the prices); it is laid on the
money line like a write-off, but it is never stored and it is not cash (no refund, no payroll).
"""
from __future__ import annotations

import calendar as _calendar
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from . import payment_status as ps
from . import payments_texts as tx

CALENDAR = ps.CALENDAR
LESSONS = ps.LESSONS
# PAY-F (owner, 25.10): from this day a PARTIAL period of the «Общий месяц» (fixed billing day) is counted by the REGULAR schedule only - the numerator and the
# denominator alike: an extra one-off lesson is in neither (a copy of a move stays neutral, a lesson the centre cancelled stays in the numerator).  A period that STARTS
# before the day is computed the old way (nothing that has begun is recomputed).  It is a constant, not a setting: one decision of the owner for every centre, and a
# month can never be counted two ways by two centres; moving the day is a reviewed commit like any other rule of the money.
REGULAR_SCHEDULE_FROM = date(2026, 11, 1)
MAX_FUTURE_PERIODS = 24
MAX_VIRTUAL_LESSONS = 5000

# credit kinds
PAYMENT = "payment"
TRANSFER_IN = "transfer_in"
WRITEOFF = "writeoff"
RECALC = "recalc"              # PAY-F: derived from the cancelled lessons, never stored
NOT_CASH = (WRITEOFF, RECALC)  # credits that are not money received
# outflow kinds
REFUND = "refund"
TRANSFER_OUT = "transfer_out"

# buckets (relative to the date of the credit)
PAST_DEBT = tx.PAST_DEBT
CURRENT = tx.CURRENT
ADVANCE = tx.ADVANCE
ADVANCE_SEGMENT = "advance"  # the id of the "segment" that holds money no charge has absorbed yet

# flags
F_PRICE_MISSING = "price_missing"
F_OUTFLOW_EXCEEDS = "outflow_exceeds_money"
F_HORIZON = "horizon_capped"
F_ADVANCE_EXCEEDS_MONEY = "advance_exceeds_money"      # PAY-TAILS Р4: an advance is money only - this flag means the rule is broken (a check, never a second number)


# ================================================================================================================
# Inputs
# ================================================================================================================


@dataclass(frozen=True)
class Stay:
    """A stay of the student in the group, business days, both ends included; ``last`` None = still in the group."""

    first: date
    last: Optional[date] = None
    joined_at: Optional[datetime] = None  # the moment he joined (naive UTC): told apart from a student who joined EARLIER the same day (see ``_window_starts``)
    # PAY-TAILS Б11.8: the moment the stay was CLOSED (the leaving, the transfer, the archive of the student: naive UTC) - an EVENT of truncation of the account like a pause; ``None`` on a closed stay = the leaving has no known
    # moment: it counts as entered after all the records (see ``NO_MOMENT``)
    left_at: Optional[datetime] = None
    # TRANSFER-PRORATION А0/А3: the moment a stay that BEGAN by a transfer / a removal and an adding of one day (the old group has the day up to this moment) opened: the lessons of its first day that began EARLIER are not its own.
    # ``None`` (an ordinary stay, an old entry) = the whole first day is the stay's, as before
    from_at: Optional[datetime] = None
    # MONEY-ISSUED Д-1.2: ``(first day, moment of joining)`` of the piece of the participation this one CONTINUES after the cancel of a leaving (the pieces are not merged: the account reads them as they are); the judge of the day of a
    # refund takes the piece when the first of the chain was there by then.  ``None`` = an ordinary piece (its own day and moment); the account of today does not read it
    chain: Optional[Tuple[date, datetime]] = None
    # ALGO-94 (theory 14.2): the stay was OPENED by a transfer from another group of the centre: the month was already going on, the window of the transfer named the sum - its first day is no «first paid day» of an agreement
    opened_by_transfer: bool = False
    # ALGO-100: the moment the stay BEGINS for the roster of a lesson (``membership_periods.present_from``: the earlier of ``joined_at`` and 00:00 of the «Оплата с») when it is EARLIER than ``joined_at``; ``None`` = ``joined_at``.
    # ``first`` is no substitute: on the day he was written it is 00:00 of the day, the moment is not
    present_from: Optional[datetime] = None


@dataclass(frozen=True)
class Regime:
    """A version of the centre's billing settings, valid from ``effective_from`` (the first one "always")."""

    effective_from: date = date.min
    mode: str = CALENDAR  # calendar | lessons
    anchor: str = ps.PAYMENT_DATE  # payment_date | fixed_day (calendar only)
    billing_day: int = 1  # 1..28 (fixed_day only; 1 = calendar months)
    package_size: int = ps.DEFAULT_LESSONS_PER_PAYMENT  # lessons only
    # LOGIC-A (F12): the version acts for a run from the START OF ITS NEXT PERIOD under the previous regime (see ``_window_starts``)
    # instead of from ``effective_from``; a version without the flag acts from its date as before.
    defer: bool = False
    # the moment the deferred version was saved (naive UTC): a student who JOINS after it, even on the same day, has no running period and goes by the new mode at once; and (правка 3) the lessons of the day of the saving that began
    # by the schedule BEFORE it are the ones that can have begun his package (``_lessons_switch``)
    at: Optional[datetime] = None


@dataclass(frozen=True)
class PriceInfo:
    """The effective price on a day (the fields of ``pricing.Price`` that the segments show)."""

    amount: Optional[int]
    source: str = "none"  # group | override | none
    valid_from: Optional[date] = None
    group_amount: Optional[int] = None
    reason: Optional[str] = None


NO_PRICE = PriceInfo(None)


@dataclass(frozen=True)
class Credit:
    """A payment, a transfer in or a forgiveness.  ``created_at`` is the MOMENT it was entered (a time stamp, naive UTC; ``datetime.min`` = no stamp: known always) - see ``entered_at``."""

    id: str
    kind: str  # payment | transfer_in | writeoff
    on: date
    created_at: datetime
    amount: int


@dataclass(frozen=True)
class Outflow:
    id: str
    kind: str  # refund | transfer_out
    on: date
    created_at: datetime
    amount: int


@dataclass(frozen=True)
class CountedLesson:
    """A held lesson that spends a package (lessons mode), in hand-out order."""

    day: date
    lesson_id: Optional[str] = None
    # REGIME-PREVIEW правка 3 (А1): the start of the lesson BY THE SCHEDULE (naive UTC, the same clock as ``Regime.at``); ``None`` = unknown: the lesson counts as BEFORE any moment (like ``_order_by_start``).  A planned (not held)
    # lesson of a forecast has ``PLANNED`` - it is after every moment.  Only the lessons of the day of a deferred change are asked for it (``_lessons_switch``)
    start: Optional[datetime] = None


PLANNED = datetime.max                       # the start of a lesson that is only planned (money_whatif.forecast_input): never before the moment of a saving


@dataclass(frozen=True)
class Pause:
    """A pause of the participation, business days, both ends included: its days are not charged.  PAY-TAILS Б11.30: the pause says what HUMANS made of it and what LEAVINGS cut from it, apart (the core reads the
    days of the whole participation, ``_pause_worlds``)."""

    first: date
    last: date
    # The forms a HUMAN wrote, ``(moment, first, last)`` ascending: the first is the moment the pause was entered, a later one is an edit.  Empty = no stamp: the pause is known always (see ``entered_at``).
    forms: Tuple[Tuple[datetime, date, date], ...] = ()
    # A pause that a LEAVING took off whole (``close_at_leave``): the moment it was taken off; it lives in ``LedgerInput.past_pauses``.  ``None`` in ``past_pauses`` = a pause a HUMAN took off (only its forms count).
    voided_at: Optional[datetime] = None
    # The STANDING cuts of leavings (not cancelled): ``(moment, first removed day, last removed day)``; ``first`` / ``last`` above are the days that stay.  The loader fills it from the journal, the core never guesses it from the days (lesson 167).
    cuts: Tuple[Tuple[datetime, date, date], ...] = ()


NO_MOMENT = datetime(9998, 12, 31)        # a leaving without a known moment: entered after all the records, before the probe of a window (``PROBE_MOMENT``)
OPENING_SLOT = ("o",)                     # PAY-TAILS Б11.3: the place of the debt of the opening balance - the first place of the account in EVERY world
PROBE_MOMENT = datetime(9999, 1, 1)       # the stand-in credit of a window «what will happen» is entered at the end of time: after everything that is known now


def entered_at(item) -> datetime:
    """Б7.7 п. 4: THE moment a fact was entered - one function for all.  A payment, a transfer in and a forgiveness: ``created_at`` (the probe of a window: ``PROBE_MOMENT``, i.e. NOW); a pause: the moment of its
    first form.  A record without a stamp (``datetime.min`` / no form) is known always."""
    if isinstance(item, Pause):
        return item.forms[0][0] if item.forms else datetime.min
    if isinstance(item, CentreCancel):
        return item.entered
    return item.created_at


def chain_moment(moments: Sequence[datetime]) -> datetime:
    """PAY-TAILS Б11.1: the moment of a payment made by a correction or a restoration = the moment of the FIRST record of its chain (``replaces_payment_id``): «they paid then»; the sum and the date are the current ones.
    ``moments`` = the ``created_at`` of every record of the chain."""
    return min(moments)


def entered_day(credit: "Credit") -> date:
    """The business day a credit was entered (a record without a stamp: the day it is dated)."""
    return credit.on if credit.created_at == datetime.min else ps.business_date(credit.created_at)


@dataclass(frozen=True)
class Opening:
    """The "opening balance" of a membership (LOGIC-A, decision 1): paid until ``paid_until`` and / or owing ``debt_amount`` on ``debt_on``."""

    paid_until: Optional[date] = None
    debt_amount: int = 0
    debt_on: Optional[date] = None


@dataclass(frozen=True)
class CentreCancel:
    """A lesson of the group that the CENTRE cancelled with a recalculation in mind (cancellation kind ``centre``; a holiday, a move and the old cancellations are not here)."""

    day: date
    lesson_id: str = ""
    # PAY-TAILS Б7.8 шаг 5 (R4): the MOMENT the lesson became cancelled by the centre (a time stamp, naive UTC; ``datetime.min`` = no stamp: known always) - the event of the account like a pause
    entered: datetime = datetime.min
    # TRANSFER-PRORATION А1/А5: the start of the lesson by the schedule (naive UTC, the clock of ``Stay.left_at``); ``None`` = unknown: the lesson is inside any stay of its day
    start: Optional[datetime] = None


@dataclass(frozen=True)
class RecalcVersion:
    """The centre's setting «уроки, отменённые центром» from ``effective_from``: ``on`` = deduct them from the next payment (a lesson counts by its own date)."""

    effective_from: date
    on: bool
    # PAY-TAILS Б7.8 шаг 5 (R4): the moment the version was made (``datetime.min`` = no stamp); a deduction cannot be known before the setting that asks for it
    entered: datetime = datetime.min


@dataclass(frozen=True)
class Composition:
    """LEDGER-FREEZE А1.8: the lessons of a group that are in the price of ONE period of ONE student - the composition at the moment of the agreement (``schedule_composition``).  The ONE source of the numerator and the denominator
    of every share by lessons (the cell of the common month, the leaving, the transfer, the price of a lesson of a deduction); ``holds(lesson id)``: the lesson belongs to a slot of the composition (a one-off lesson belongs always);
    ``starts(a, b, regular)``: the REAL lessons of the composition ``(day, start)`` (the numerator); ``pattern(a, b, regular)``: the weekly template of the composition in ``a .. b`` (the denominator)."""

    holds: Callable[[str], bool]
    starts: Callable[[date, date, bool], Sequence[Tuple[date, Optional[datetime]]]]
    pattern: Callable[[date, date, bool], Sequence[Tuple[date, Optional[datetime]]]]
    # MONEY-ISSUED Д-Р (Р1): the AGREED lessons of the composition in ``a .. b`` - the lessons of its slots by the schedule written at the moment of the agreement, up to the stop that stands now (``schedule_composition``);
    # ``None`` = the input has no such function (a pure input: the real lessons are the numerator, as before)
    agreed: Optional[Callable[[date, date, bool], Sequence[Tuple[date, Optional[datetime]]]]] = None
    # the participation of the student in the period is CLOSED inside it (his last stay ended not later than the last day of the period): the numerator is then the smaller of the real and the agreed lessons
    shut: bool = False
    # ALGO-103 (theory 15.1): the day of the first lesson of the group by the days of THIS composition (the archive and the corrections laid over them); ``None`` = the composition has no lesson
    first_lesson: Optional[date] = None
    # ALGO-103 R6: the day the FIRST of the days of this composition was written down (the business day of the journal line; a day with no line: its ``validFrom``); ``None`` = none
    first_written: Optional[date] = None
    # ALGO-103 R6 (theory 15.3): the first lesson the staff confirmed as «the group did not work before it» (the group's own line of the journal); ``None`` = no answer
    confirmed_start: Optional[date] = None

    def counted(self, a: date, b: date, regular: bool, keep: Callable[[date, Optional[datetime]], bool] = lambda day, at: True) -> Sequence[Tuple[date, Optional[datetime]]]:
        """THE numerator of every share by lessons (Р1): the lessons of the student in ``a .. b`` that ``keep`` lets through (his days, the moments of coming and leaving).  A participation that is still open or was closed after the
        period: the AGREED lessons - a later change of the day moves nothing; a participation closed inside the period: the smaller of the two sets, the real ones when they are equal (he does not pay for lessons he did not get).
        Dates, the number and the units of a charge always come from this one set."""
        real = [x for x in self.starts(a, b, regular) if keep(*x)]
        if self.agreed is None:
            return real
        agreed = [x for x in self.agreed(a, b, regular) if keep(*x)]
        return agreed if not self.shut or len(agreed) < len(real) else real


@dataclass(frozen=True)
class SeriesLesson:
    """LEDGER-FREEZE В2: a lesson of a weekly series whose students' decision is «платно» (``lesson_series_decisions``) - the ``new lessons`` that a period whose composition does not hold the slot charges as their own piece.
    ``series_id``: the id of the SLOT (a copy of a move and a make-up carry the slot of the lesson they stand for; ``lesson_id`` is the lesson itself); ``start``: the start by the schedule (naive UTC, ``None`` = unknown);
    ``since``: the moment of the decision «платно» - a lesson that began before it stays free (nothing is charged backdated).  Only lessons the centre did not cancel are given."""

    series_id: str
    lesson_id: str
    day: date
    start: Optional[datetime]
    since: datetime


@dataclass(frozen=True)
class LedgerInput:
    today: date
    accounting_start: date
    stays: Sequence[Stay]
    regimes: Sequence[Regime]
    price_at: Callable[[date], PriceInfo]
    # the first day on or after the given one that has a price (``None``: never) - the rule «the first price of a group acts for what came before it» (Money-1 Г-2, Д-2)
    first_priced_day: Callable[[date], Optional[date]] = lambda day: None
    credits: Sequence[Credit] = ()
    outflows: Sequence[Outflow] = ()
    # a membership made by a transfer starts being charged the day AFTER the transfer (that day belongs to the old group)
    first_billable_floor: Optional[date] = None
    # dates of the group's lessons in [start, end] (for an incomplete period of a fixed billing day); one entry per lesson
    lesson_days: Callable[[date, date], Sequence[date]] = lambda start, end: ()
    # the lessons of the FULL schedule pattern (slots' validFrom ignored): the denominator of a partial period; ``None`` = the same as ``lesson_days``
    pattern_days: Optional[Callable[[date, date], Sequence[date]]] = None
    # PAY-F: the same two without the extra one-off lessons, for a cell of the fixed billing day that starts on or after ``regular_only_from`` (``None`` = never: the old way)
    regular_lesson_days: Optional[Callable[[date, date], Sequence[date]]] = None
    regular_pattern_days: Optional[Callable[[date, date], Sequence[date]]] = None
    regular_only_from: Optional[date] = None
    counted_lessons: Sequence[CountedLesson] = ()
    expiring_days: int = ps.DEFAULT_EXPIRING_DAYS
    expiring_lessons: int = ps.DEFAULT_EXPIRING_LESSONS
    pauses: Sequence[Pause] = ()
    opening: Optional[Opening] = None
    centre_cancels: Sequence[CentreCancel] = ()
    recalc_versions: Sequence[RecalcVersion] = ()
    # PAY-TAILS Б11.8: the pauses a leaving took off - NOT facts of the account now (``pauses`` holds the live ones), only history for the worlds that were known before the leaving
    past_pauses: Sequence[Pause] = ()
    # TRANSFER-PRORATION А1: the lessons of the group with the START by the schedule - ``(day, start)``, one entry per lesson, the SAME filters as ``lesson_days`` / ``regular_lesson_days`` (``None`` = the input has days only: every lesson
    # counts as begun before any moment)
    lesson_starts: Optional[Callable[[date, date], Sequence[Tuple[date, Optional[datetime]]]]] = None
    regular_lesson_starts: Optional[Callable[[date, date], Sequence[Tuple[date, Optional[datetime]]]]] = None
    # LEDGER-FREEZE А1: ``composition(moment, closed_at)`` = the lessons of the group that are in the price of a period whose agreement was made at ``moment`` (``closed_at``: the moment the last stay of the student in the period was
    # closed, ``None`` = he is still in it).  ``None`` = the input has the lessons of the group only (the lists above are read as they are: every lesson of the schedule is in every period)
    composition: Optional[Callable[[datetime, Optional[datetime]], Composition]] = None
    # LEDGER-FREEZE В2: ``series(a, b)`` = the lessons in ``a .. b`` of the weekly series whose decision for the students is «платно» (``SeriesLesson``); ``None`` = the input knows no series (every lesson is as the composition says)
    series: Optional[Callable[[date, date], Sequence[SeriesLesson]]] = None
    # Р1 (MONEY-ISSUED Д-Р): ``series_plan(slot id, moment of the decision, a, b)`` = the lessons ``(day, start)`` of the slot by the schedule that stood at the moment of the decision «платно» - the number of the lessons of a piece
    # of «Новые уроки» is not above it (a change of the day of the series later does not add lessons to the bill); ``None`` = no cap (a pure input)
    series_plan: Optional[Callable[[str, datetime, date, date], Sequence[Tuple[date, Optional[datetime]]]]] = None
    # LEDGER-FREEZE В, п. 7а: the world of an OUTFLOW (``stood_input``) is the account as it stood at the MOMENT the money left; a piece «Новые уроки» does not exist in it before the moment of its decision (``SeriesLesson.since``), and this rule
    # REPLACES the rule of the day (``today``).  ``datetime.min`` = an outflow without a stamp: before everything, no piece.  ``None`` = the ordinary world (the piece exists from the DAY of its decision)
    as_of_moment: Optional[datetime] = None


# ================================================================================================================
# Outputs
# ================================================================================================================


@dataclass(frozen=True)
class Segment:
    """One charge: a period of the student (or a lessons package that has held lessons)."""

    id: str
    kind: str  # period | package | opening (the debt of the opening balance: no days, no price)
    period_start: date
    period_end: date
    days: Tuple[date, ...]  # billable days (package: the dates of its held lessons)
    price: PriceInfo
    amount: int  # charged
    basis: str  # full | lessons | days | zero
    nominal_days: int  # length of the whole period (package: lessons in a package)
    lessons_in_part: Optional[int]
    lessons_in_period: Optional[int]
    begun: bool
    ended: bool
    unpriced: bool = False
    by_cell: bool = False       # PAY-F: a cell of the fixed billing day (the lessons of its month are counted)
    package_no: Optional[int] = None
    complete_package: bool = False
    # after the money is laid
    money: int = 0
    forgiven: int = 0
    recalculated: int = 0
    covered_days: int = 0      # the UNITS the money covers: days; for a share by lessons (``units``) - lessons
    partial_credit: int = 0
    # PAY-DUE: the first LESSON of the group inside the billable days of a part-period of the common month (the term of payment counts from it); ``None`` = not a lessons part-period
    first_lesson: Optional[date] = field(default=None, repr=False)
    # ALGO-103: the student's OWN first day of the stay when the group opened later (``opened_from`` moved the first charged day to the opening); ``None`` = the first charged day is his own.  A forgiveness entered
    # from this day is not burnt by the shift (``_slots_of``); the question «the group has already worked» (ALGO-95) reads the same day
    came: Optional[date] = field(default=None, repr=False)
    # PAY-TAILS А6.1: what the period would cost WITHOUT the cut of a leaving, a transfer, an archive of the student or a pause (``None`` = the same as ``amount``).  It is NOT
    # a line the credits are tied on (they are tied by the place of a period, ``_place_credits``): it only gives the length of the tape of the worlds (``_worlds``) and ``nominal_charged``.
    nominal_amount: Optional[int] = field(default=None, repr=False)
    # PAY-TAILS Б7.7: the PLACE of the period among the periods of the account, the same in every world (see ``_worlds``): a cell of the fixed billing day - ``("c", start of the cell)``;
    # a period of a personal chain - ``("p", first day of the piece of the stay, number in the chain)``; a package - ``("k", number of the chain of its regime window, number of the package)``; ``None`` (the opening debt) = no other world
    slot: Optional[tuple] = field(default=None, repr=False)
    # PAY-TAILS Б11.40 С2': the dates of the lessons (one entry per lesson) the period itself counted inside its billable days - the SAME set the sum comes from (a whole month too; a personal period gives
    # its dates as well: the lessons of its billable days, ``own_lessons``); ``None`` = the period has no lessons to count (a package of lessons has its own ``days``, the opening debt has none).  It decides no money: the answers of a pause read the lessons a pause took out of the price from it.  Read LAZILY (``dates_fn``): a whole month asks the
    # lessons of the group only when a pause asks (the lists and the journals that never read it pay no query for it).
    dates_fn: Optional[Callable[[], Tuple[date, ...]]] = field(default=None, repr=False, compare=False)
    # TRANSFER-PRORATION А6: the units the money of a period COVERS - the days of the lessons (one entry per lesson) of a charge that is a SHARE by lessons (a part of a period after a leaving, a part of a cell of the common month);
    # ``None`` = the billable days (a whole period, a package: its lessons are ``days``).  ``covered_days`` counts these units, ``covered_through`` is the day of the last covered one
    units: Optional[Tuple[date, ...]] = field(default=None, repr=False)
    # TRANSFER-PRORATION А8: the day a leaving / a transfer ended the stay inside this personal period (the charge is a share up to it, by lessons or by days); ``None`` = not cut by a leaving
    until: Optional[date] = None
    # LEDGER-FREEZE А1: the agreement of the period - ``(moment T, the moment the last stay of the period was closed or None)`` that the composition of its lessons was asked for (``Composition``); ``None`` = the input has no composition
    # (a package, the debt of an opening, a pure input).  ``holds(lesson id)`` = the lesson belongs to the composition (see ``outside_composition``)
    contract: Optional[Tuple[datetime, Optional[datetime]]] = field(default=None, repr=False, compare=False)
    holds: Optional[Callable[[str], bool]] = field(default=None, repr=False, compare=False)
    # Р1 (MONEY-ISSUED Д-Р): the participation of the student in this period is closed inside it (``closed_inside``): its numerator is the smaller of the real and the agreed lessons (``Composition.counted``)
    shut: bool = field(default=False, repr=False, compare=False)
    # LEDGER-FREEZE В2: the lessons of a period of its composition (``M``), asked LAZILY: the price of a lesson of «Новые уроки» = ``round_1000(the full price of the period / M)``
    series_m: Optional[Callable[[], int]] = field(default=None, repr=False, compare=False)
    # ALGO-72 Б2 / В1: the NOMINAL first day of a period - the first day of the student's participation in it BEFORE a pause moved the first billable day (``days[0]``): a cell of the common month - the first day he is in the cell
    # (``fixed_day_cells``), a personal period - the first day of the stay for the first period of a piece (``payment_date_chain`` starts after the pause) and the start of the period for the next ones; ``None`` = not a period
    # that a pause can shift (a package, the opening debt, «Новые уроки»).  It decides only the held periods of the account of waiting (``_Gen.held``), never a charge.
    nominal_first: Optional[date] = field(default=None, repr=False)
    # LEDGER-FREEZE В2 (kind ``series``): the day the students' decision «платно» was made - the term of payment runs from it; ``of_period``: the id of the period the piece belongs to
    decided_on: Optional[date] = None
    decided_at: Optional[datetime] = None      # the MOMENT of that decision (the first lesson of the piece may be days later): the forgiveness rule reads the piece as going from here (``_slots_of``)
    of_period: Optional[str] = None
    of_series: Tuple[str, ...] = ()        # kind ``series``: the SLOT of every lesson of the piece, in the order of ``days`` (one entry per lesson)

    @property
    def cells(self) -> Tuple[date, ...]:
        """The units that the money covers one by one (see ``units``)."""
        return self.days if self.units is None else self.units

    def covered_end(self, covered: int) -> Optional[date]:
        """The day of the last unit covered when ``covered`` of them are: all of them = the last billable day of the period, a part = the day of the last covered lesson; ``None`` = nothing is covered."""
        if covered <= 0:
            return None
        if covered >= len(self.cells):
            return self.days[-1] if self.days else None
        return self.cells[covered - 1]

    @property
    def lesson_dates(self) -> Optional[Tuple[date, ...]]:
        return None if self.dates_fn is None else self.dates_fn()

    @property
    def nominal(self) -> int:
        return self.amount if self.nominal_amount is None else max(self.nominal_amount, self.amount)

    @property
    def unpaid(self) -> int:
        return max(0, self.amount - self.money - self.forgiven - self.recalculated)

    @property
    def covered_through(self) -> Optional[date]:
        return self.covered_end(self.covered_days)

    @property
    def state(self) -> str:
        if self.unpriced:
            return "unpriced"
        if self.unpaid == 0:
            return "closed"
        if not self.begun:
            return "future"
        return "partial" if self.money + self.forgiven + self.recalculated > 0 else "open"

    @property
    def bucket(self) -> str:
        """Relative to today: the period has ended (past debt), runs (current) or has not begun (future)."""
        return "past_debt" if self.ended else ("current" if self.begun else "future")

    @property
    def days_text(self) -> Optional[str]:
        return tx.days_text(
            basis=self.basis, billable_days=len(self.days), period_days=self.nominal_days,
            first_day=self.days[0] if self.days and self.until is None else None, lessons_in_part=self.lessons_in_part,
            lessons_in_period=self.lessons_in_period,
        ) if self.kind == "period" else None


@dataclass(frozen=True)
class Allocation:
    """A piece of one credit in one segment (``segment_id == ADVANCE_SEGMENT``: money no charge has absorbed yet)."""

    credit_id: str
    segment_id: str
    amount: int
    days: int          # UNITS this piece covers: days; for a share by lessons - lessons (the name is older than the units)
    bucket: str
    closes: bool
    price: Optional[int]
    label: str
    period_start: date
    period_end: date
    remaining_after: Optional[int] = None  # what is still unpaid of the segment right after this piece (null: advance)


@dataclass(frozen=True)
class StatementEvent:
    """A line of the statement before names are added by the service."""

    day: date
    rank: int  # 0 charge, 1 payment / transfer in, 2 write-off, 3 refund / transfer out
    kind: str  # charge | payment | transfer_in | writeoff | refund | transfer_out
    ref_id: str  # segment id or credit / outflow id
    debit: int = 0
    credit: int = 0
    outflow: int = 0
    balance_after: int = 0  # negative = debt, positive = advance


@dataclass(frozen=True)
class RecalcLine:
    """«Перерасчёт: урок ДД.ММ отменён центром»: ``amount`` comes off the next payment (a credit on the money line)."""

    id: str
    day: date
    lesson_id: str
    amount: int
    segment_id: str

    def credit(self) -> "Credit":
        return Credit(self.id, RECALC, self.day, datetime.min, self.amount)


@dataclass(frozen=True)
class LessonsView:
    package_size: int
    covered: int  # lessons paid for (held or not yet held)
    used: int  # counted lessons held
    left: int
    unpaid: int
    paid_flags: Tuple[bool, ...]  # per counted lesson, in hand-out order


@dataclass(frozen=True)
class LessonCoverInfo:
    """How one lesson is covered (what payroll reads).  ``source``: money | writeoff | before_start | unpaid | unpriced."""

    paid: bool
    source: str
    price: Optional[PriceInfo] = None  # the price of the SEGMENT that covers the lesson (null: no segment / no price)
    segment_id: Optional[str] = None
    outside: bool = False  # LEDGER-FREEZE А1.7: the lesson is of a slot that is NOT in the composition of the period that carries its day (``outside_composition``): the period does not count it
    series: Optional[str] = None  # LEDGER-FREEZE В3: the id of the SLOT of the series the lesson stands for when it is ``outside`` (a copy of a move and a make-up carry the slot of the lesson they stand for): the decision of that series decides the pair


@dataclass(frozen=True)
class Ledger:
    mode: str
    segments: Tuple[Segment, ...]
    allocations: Tuple[Allocation, ...]
    net_money: Dict[str, int]  # credit id -> amount after refunds / transfers out
    refunded_from: Dict[str, int]  # credit id -> amount taken off it by REFUNDS
    transferred_from: Dict[str, int]  # credit id -> amount taken off it by transfers out
    charged: int
    paid: int  # payments, gross
    transferred_in: int
    written_off: int            # PAY-TAILS: the forgiveness USED (it covered a charge); what was entered is ``written_off_granted``
    refunded: int
    transferred_out: int
    debt: int
    past_debt: int
    current_due: int
    advance: int
    refundable: int
    partial_credit: int
    covered_through: Optional[date]
    covered_days_total: int
    first_billable: Optional[date]
    unpriced_from: Optional[date]
    status: ps.StatusResult
    lessons: Optional[LessonsView]
    statement: Tuple[StatementEvent, ...]
    flags: Tuple[str, ...]
    counted: Tuple[CountedLesson, ...] = ()
    calendar_windows: Tuple[Tuple[date, Optional[date]], ...] = ()
    lessons_windows: Tuple[Tuple[date, Optional[date]], ...] = ()
    lesson_owner: Tuple[Optional[str], ...] = ()  # per counted lesson: the id of its package (null: held without a price)
    package_costs: Dict[str, Tuple[int, ...]] = field(default_factory=dict, repr=False, compare=False)
    pauses: Tuple[Tuple[date, date], ...] = ()
    opening: Optional[Opening] = None
    recalcs: Tuple[RecalcLine, ...] = ()       # PAY-F: the derived deductions for lessons the centre cancelled
    recalculated: int = 0                      # their sum
    written_off_granted: int = 0                                                  # PAY-TAILS: the sum of the forgiveness rows (entered)
    forgiven_used_by: Dict[str, int] = field(default_factory=dict, repr=False)     # PAY-TAILS: id of a forgiveness -> the part of it that covered a charge
    # PAY-TAILS Б5.4: WHAT covered the last covered period (the one word of the account that every text of «оплачено до» reads): ``money`` (a payment, a transfer from a group) / ``forgiven`` (the forgiveness that was used)
    # / ``recalc`` (only a recalculation) / ``opening`` (the paid days of an opening balance, no covered period); ``None`` - nothing covers (a package, nothing paid, a period that costs nothing).
    covered_by: Optional[str] = field(default=None, repr=False)
    forgiven_in_last: int = field(default=0, repr=False)         # the used forgiveness inside that period (only when ``covered_by`` is ``money``: «из них прощено N сум»)
    cover_partial: Optional[Tuple[int, int, int]] = field(default=None, repr=False)      # ``(money, forgiven, charge)`` of the period that is covered only in part (the date lies INSIDE it: the words say sums, not a day)
    cover_ahead: Optional[Tuple[Optional[date], int]] = field(default=None, repr=False)      # PAY-TAILS Б6.4: ``(border, paid ahead)`` when the date of ``status.paid_until`` lies inside a period that has NOT begun and is paid only in part: the words name the border (the last day of the last period covered in full; ``None`` when no period is) and the sum paid ahead, never the day inside
    real_pauses: Tuple[Tuple[date, date], ...] = field(default=(), repr=False)      # PAY-DUE: the pauses the student asked for (the gap of a bridged return is not one): they move the term of payment
    # MONEY-ISSUED Д-1.1: the account of WAITING - the same account with the periods that a pause alone keeps from beginning counted as begun (only when today is a day of a pause; else the ordinary account):
    # ``free`` = coverage - charged (with the sign), ``owed`` = max(0, -free), ``refundable`` = max(0, free), ``held_from`` = the first day (before the pause) of the earliest held period
    free: int = field(default=0, repr=False)
    owed: int = field(default=0, repr=False)
    held_from: Optional[date] = field(default=None, repr=False)
    held_to: Optional[date] = field(default=None, repr=False)          # MONEY-ISSUED Д-Р (Р2): the last day of the LATEST period held by a pause (the schedule of the group cannot lose a deduction inside it); ``None`` in the ordinary account
    held_on: Optional[date] = field(default=None, repr=False)          # MONEY-ISSUED Д-2б 2.10: the first day of the EARLIEST period a pause holds back that counts after it (the day the held debt begins: «с 21.11, когда кончится пауза»); ``None`` in the ordinary account
    # MONEY-ISSUED Д-2б 2.12: what the money kept under a held period is: the lessons the held periods count (the lessons of their billable days - the lessons cancelled by the centre with a deduction) and the first / last of them;
    # ``kept_lessons`` ``None`` = no lessons to count (no schedule: the words say only the day the period begins - ``held_on``); only in the account of waiting
    kept_lessons: Optional[int] = field(default=None, repr=False)
    kept_from: Optional[date] = field(default=None, repr=False)
    kept_to: Optional[date] = field(default=None, repr=False)
    open_now: bool = field(default=False, repr=False)                     # PAY-DUE: the stay is open today (a closed participation owes at once: package, transfer)
    # ALGO-103: the OWN first day of the earliest piece of the stay that the opening of the group moved (``None`` = nothing is moved); there with no period in the book yet, not cut by a month, no matter of a pause (ALGO-95 reads it)
    own_first: Optional[date] = field(default=None, repr=False)
    _cache: Dict = field(default_factory=dict, repr=False, compare=False)

    @property
    def nominal_charged(self) -> int:
        """PAY-TAILS А7.5: what the periods that have begun would cost without the cut of a leaving, a transfer, an archive or a pause (the ceiling of everything that may lawfully be forgiven)."""
        return sum(s.nominal for s in self.segments if s.begun or s.kind == "opening")

    @property
    def reconciles(self) -> bool:
        """I2: charged - paid - transferred_in - written_off - recalculated + refunded + transferred_out == debt - advance."""
        return (
            self.charged - self.paid - self.transferred_in - self.written_off - self.recalculated + self.refunded + self.transferred_out
            == self.debt - self.advance
        )

    def lesson_paid(self, day: date, lesson_id: Optional[str] = None) -> bool:
        """Whether the lesson of ``day`` is paid (what payroll reads): see ``lesson_cover``."""
        return self.lesson_cover(day, lesson_id).paid

    def lesson_cover(self, day: date, lesson_id: Optional[str] = None, origin: Optional[str] = None) -> LessonCoverInfo:
        """How the lesson of ``day`` is covered and at WHAT PRICE (the price of the period / package that carries it).

        Days before the first charged day (before the accounting start, up to "paid until", the transfer day, before the student
        came) are "grace": not charged, so not owed - ``before_start``, paid, no price.  Lessons mode: the package of the place of
        the lesson in hand-out order; calendar: the segment that holds the day, covered when the day is not after "paid until".  ``origin`` (LEDGER-FREEZE В3): the lesson that ``lesson_id`` STANDS FOR - the lesson a move copied or a
        make-up makes up: its slot decides whether the lesson is in the composition of the period.
        """
        if self.first_billable is None or day < self.first_billable:
            return LessonCoverInfo(True, "before_start")
        if any(lo <= day and (hi is None or day <= hi) for lo, hi in self.lessons_windows) and self.lessons is not None:
            for index, lesson in enumerate(self.counted):
                if lesson.day == day and (lesson_id is None or lesson.lesson_id == lesson_id):
                    paid = self.lessons.paid_flags[index]
                    owner = self.lesson_owner[index] if index < len(self.lesson_owner) else None
                    seg = self._segment(owner) if owner else None
                    if seg is None:
                        return LessonCoverInfo(paid, "unpriced")
                    if not paid:
                        return LessonCoverInfo(False, "unpaid", seg.price, seg.id)
                    place = sum(1 for j in range(index) if self.lesson_owner[j] == owner)
                    by_money = _cover(seg, seg.money, list(self.package_costs.get(seg.id, ())))
                    return LessonCoverInfo(True, "money" if place < by_money else "writeoff", seg.price, seg.id)
            return LessonCoverInfo(False, "unpaid")
        paid = self.covered_through is not None and day <= self.covered_through
        found = self._day_index().get(day)
        if found is None:
            return LessonCoverInfo(paid, "unpriced")
        seg, place = found
        outside = outside_composition(seg, origin or lesson_id)      # А1.7: the lesson of a slot that is not in the composition of the period (the seam, see ``outside_composition``)
        slot_of = (origin or lesson_id) if outside else None
        if seg.units is not None:             # a share by lessons: the place of the lesson is among the lessons of the share (А6)
            place = sum(1 for u in seg.units if u < day)
        if seg.unpriced:
            return LessonCoverInfo(paid, "unpriced", None, seg.id, outside, slot_of)
        if not paid:
            return LessonCoverInfo(False, "unpaid", seg.price, seg.id, outside, slot_of)
        return LessonCoverInfo(True, "money" if place < _cover(seg, seg.money) else "writeoff", seg.price, seg.id, outside, slot_of)

    def _segment(self, seg_id: str) -> Optional[Segment]:
        return next((s for s in self.segments if s.id == seg_id), None)

    def _day_index(self) -> Dict[date, Tuple[Segment, int]]:
        index = self._cache.get("days")
        if index is None:
            index = {d: (s, i) for s in self.segments if s.kind == "period" for i, d in enumerate(s.days)}
            self._cache["days"] = index
        return index


# ================================================================================================================
# Helpers
# ================================================================================================================


def round_1000(numerator: int, denominator: int = 1) -> int:
    return ps.round_1000(numerator, denominator)


def _lesson_cost(price: int, place: int, size: int) -> int:
    """The cost of the ``place``-th lesson of a package: the difference of the shares, so a package that has held ``k`` lessons costs ``package_share(price, k, size)`` (exact for an even price of a lesson,
    whole thousands otherwise) and a whole one the price."""
    return ps.package_share(price, place, size) - ps.package_share(price, place - 1, size)


def _last_day(year: int, month: int) -> int:
    return _calendar.monthrange(year, month)[1]


def _month_start(origin: date, anchor: int, k: int) -> date:
    """``s_k`` of a payment-date chain: month ``origin + k`` at ``min(anchor, last day)``."""
    index = origin.year * 12 + (origin.month - 1) + k
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(anchor, _last_day(year, month)))


def _day_range(first: date, last: date) -> List[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _credit_key(item) -> tuple:
    return (item.on, item.created_at, item.id)


def merge_stays(stays: Sequence[Stay]) -> List[Tuple[date, Optional[date]]]:
    """Overlapping and touching stays become one run."""
    ordered = sorted(((s.first, s.last if s.last is None or s.last >= s.first else s.first) for s in stays),
                     key=lambda r: (r[0], date.max if r[1] is None else r[1]))
    runs: List[List] = []
    for first, last in ordered:
        if runs and (runs[-1][1] is None or first <= runs[-1][1] + timedelta(days=1)):
            if runs[-1][1] is not None and (last is None or last > runs[-1][1]):
                runs[-1][1] = last
            continue
        runs.append([first, last])
    return [(a, b) for a, b in runs]


def regime_windows(regimes: Sequence[Regime]) -> List[Tuple[Regime, date, Optional[date]]]:
    ordered = sorted(regimes, key=lambda r: r.effective_from) or [Regime()]
    out = []
    for i, regime in enumerate(ordered):
        lo = ordered[i].effective_from if i else date.min
        hi = ordered[i + 1].effective_from - timedelta(days=1) if i + 1 < len(ordered) else None
        out.append((regime, lo, hi))
    return out


def regime_at(regimes: Sequence[Regime], day: date) -> Regime:
    for regime, lo, hi in regime_windows(regimes):
        if lo <= day and (hi is None or day <= hi):
            return regime
    return regimes[-1] if regimes else Regime()


# ================================================================================================================
# Outflows
# ================================================================================================================


def apply_outflows(credits: Sequence[Credit], outflows: Sequence[Outflow]):
    """ALGO-91 (MONEY_OUTFLOW_THEORY, rev. 2): WHICH records an outflow takes its money from, outflow by outflow in the order ``(date, moment)``; write-offs and recalculations never come back (``NOT_CASH``).
    A REFUND (its sum is stored): (1) the money records that stand NOT LATER than it by ``(date, moment)`` - an earlier date, or the same date and ``entered_at`` not after the refund (a record without a moment always existed) -
    the newest first; (2) the records of the SAME date entered LATER, the OLDEST first (a new record is always last in the queue: money that is not on the account yet is given last); (3) the records of a later date, the newest
    first, and the flag.  A TRANSFER OUT (its sum is DERIVED again at every reading by the slice of the DAY, ``sliced_input``, so it cannot be taken more strictly than by the day): (1) the transfers IN of the same date that came
    LATER than it, the nearest first (money that came home the same day never left); (2) as before: the records dated on or before its day, the newest first; (3) the later dates, the flag.  The flag stays exactly where it
    was: the set of the money available to an outflow is the same, only the order inside it changes."""
    net = {c.id: c.amount for c in credits}
    refunded_from: Dict[str, int] = {c.id: 0 for c in credits}
    transferred_from: Dict[str, int] = {c.id: 0 for c in credits}
    money = sorted((c for c in credits if c.kind not in NOT_CASH), key=_credit_key)
    exceeds = False
    for out in sorted(outflows, key=_credit_key):
        cut = refunded_from if out.kind == REFUND else transferred_from
        moment = entered_at(out)
        if out.kind == REFUND:
            stood = [c for c in money if c.on < out.on or (c.on == out.on and entered_at(c) <= moment)]
            reach = stood[::-1] + [c for c in money if c.on == out.on and entered_at(c) > moment]
        else:
            home = [c for c in money if c.kind == TRANSFER_IN and c.on == out.on and entered_at(c) > moment]
            reach = home + [c for c in reversed(money) if c.on <= out.on and c not in home]
        need = out.amount
        for c in reach:
            take = min(need, net[c.id])
            net[c.id] -= take
            cut[c.id] += take
            need -= take
            if need == 0:
                break
        if need > 0:  # the service never allows it; the function does not fall over: the records of a later date, the newest first
            for c in (c for c in reversed(money) if c.on > out.on):
                take = min(need, net[c.id])
                net[c.id] -= take
                cut[c.id] += take
                need -= take
                if need == 0:
                    break
            exceeds = True
    return net, refunded_from, transferred_from, exceeds


# ================================================================================================================
# Generation of charges
# ================================================================================================================


def agreement(stays: Sequence[Stay], start: date, end: date) -> Tuple[datetime, Optional[datetime]]:
    """LEDGER-FREEZE А1.1: ``(T, closed)`` of the period ``start .. end`` of a student with these ``stays``: ``T`` = the latest of THREE: the start of the period (00:00 of the business day), 00:00 of the first day of his earliest
    stay in it that no transfer opened (ALGO-94, theory 14.2: a student who pays from 11.01 has no agreement before the 11th, whenever he was written down) and the earliest moment he was written down in the
    period (``joined_at`` of his stays in it; a stay with no stamp is known always).  (The fourth moment, 00:00 of the first lesson of the group, is the group's own and is added by ``schedule_composition.composition_of``.)  ``closed`` = the moment the LAST of those stays was closed (``None`` = one of them is open or there is none; closed with no known moment: ``NO_MOMENT``).
    The ONE place of the moment of the agreement - the ledger and the loader read it from here."""
    inside = [s for s in stays if s.first <= end and (s.last is None or s.last >= start)]
    joined = min((s.joined_at or datetime.min for s in inside), default=datetime.min)
    ends = [None if s.last is None else (s.left_at or NO_MOMENT) for s in inside]
    first = max(start, min((s.first for s in inside if not s.opened_by_transfer), default=start))
    return max(ps.day_start(first), joined), (None if not ends or None in ends else max(ends))


def closed_inside(stays: Sequence[Stay], start: date, end: date) -> bool:
    """Р1: the participation of the student in the period ``start .. end`` is CLOSED inside it: he has stays in it and the last of them ended NOT LATER than the last day of the period.  By the DAYS of the stays - not by the
    moment of the closing (``agreement``), which names the leaving for every period he lived: a leaving in March would otherwise recount November."""
    inside = [s for s in stays if s.first <= end and (s.last is None or s.last >= start)]
    return bool(inside) and all(s.last is not None and s.last <= end for s in inside)


def outside_composition(seg: Optional["Segment"], lesson_id: Optional[str]) -> bool:
    """LEDGER-FREEZE А1.7 - THE SEAM «a lesson outside the composition of this student's period»: the lesson belongs to a weekly slot that was written down after the agreement of the period (``Segment.holds``).  The period does
    not count it (neither in the numerator nor in the denominator, no deduction for its cancellation).  Until the decision of a series (part В) such a lesson behaves like an additional lesson that waits for a decision: free for the
    student, «ждёт решения» in the payroll (``payroll_service``); the decision of a series replaces THIS function."""
    return bool(seg is not None and lesson_id and seg.holds is not None and not seg.holds(lesson_id))


def period_lessons(inp: LedgerInput, seg: "Segment") -> Tuple[Tuple[date, ...], Tuple[date, ...]]:
    """``(the real lessons, the lessons by the template)`` of a period by ITS composition (the windows of a preview read the lessons of a period from here; no input of its own has a second formula): the real lessons inside the days of the
    period, the template over the whole period.  An input with no composition: the lessons of the group as they are."""
    if inp.composition is not None and seg.contract is not None:
        comp = inp.composition(*seg.contract)
        if seg.shut:
            comp = replace(comp, shut=True)
        return tuple(d for d, _ in comp.counted(seg.period_start, seg.period_end, False)), tuple(d for d, _ in comp.pattern(seg.period_start, seg.period_end, False))
    return tuple(inp.lesson_days(seg.period_start, seg.period_end)), tuple((inp.pattern_days or inp.lesson_days)(seg.period_start, seg.period_end))


def lesson_price(inp: LedgerInput, day: date) -> PriceInfo:
    """Money-1 Д-2 (R3B В-2): the price of a held lesson of a package - the price on its day, and when there is none yet (the lesson was held before the first price of the group began) the FIRST price:
    «the first price acts from the beginning», in the calculation, not at the moment it is typed (the same rule as for a period, Г-2).  A group with no price at all has none."""
    price = inp.price_at(day)
    if price.amount is None:
        first = inp.first_priced_day(day)
        if first is not None:
            return inp.price_at(first)
    return price


class _Gen:
    """Builds the segments; keeps the horizon bookkeeping."""

    def __init__(self, inp: LedgerInput, total_credit: int, flags: set, waiting: bool = False):
        self.inp = inp
        self.today = inp.today
        self.waiting = waiting          # MONEY-ISSUED Д-1.1: the period that a pause alone keeps from beginning is counted as begun (``held``)
        self._real_pauses = _merge_pauses(inp.pauses) if waiting else []
        self.total_credit = total_credit
        self.flags = flags
        self.chain = 0
        self.unpriced_from: Optional[date] = None
        self._lesson_days_cache: Dict[tuple, Sequence[date]] = {}
        # TRANSFER-PRORATION А1: the moments at the two ends of every run of the stay: ``day -> (the moment the run opened that day, the moment it was closed that day)`` - a lesson of that day that began outside them is not the run's
        self.edges: Dict[date, Tuple[Optional[datetime], Optional[datetime]]] = {}

    def held(self, nominal_first: Optional[date], first: date) -> bool:
        """MONEY-ISSUED Д-1.1: a period of the account of waiting that has NOT begun only because a pause of this stay moved its first billable day: its nominal first day has come and EVERY day from it up to the first billable
        day is a day of a pause (a shift for another reason - the day another group was left, «Оплата с» - has no pause on those days and is not held)."""
        return (self.waiting and nominal_first is not None and nominal_first <= self.today < first
                and all(_is_paused(self._real_pauses, day) for day in _day_range(nominal_first, first - timedelta(days=1))))

    def contract(self, start: date, end: date) -> Optional[Tuple[datetime, Optional[datetime]]]:
        """LEDGER-FREEZE А1.1: the agreement of the period ``start .. end`` of the student: ``(T, closed)``.  ``T`` = the later of the start of the period (00:00 of the business day) and the moment the student was written down
        (the earliest ``joined_at`` of his stays in the period: in the common month the first stay in the cell, a return by a bridge the first stay of the run; a stay with no stamp is known always); ``closed`` = the moment the LAST of those
        stays was closed (``None`` = one of them is open; a stay closed with no known moment: ``NO_MOMENT``).  ``None`` for an input that has no composition."""
        return agreement(self.inp.stays, start, end) if self.inp.composition is not None else None

    def composition(self, contract: Optional[Tuple[datetime, Optional[datetime]]]) -> Optional[Composition]:
        return None if contract is None or self.inp.composition is None else self.inp.composition(*contract)

    def regular(self, cell_start: date) -> bool:
        """Whether a cell of the fixed billing day that starts on ``cell_start`` is counted by the regular schedule only (PAY-F)."""
        return self.inp.regular_only_from is not None and cell_start >= self.inp.regular_only_from

    def lesson_days(self, start: date, end: date, *, regular: bool = False) -> Sequence[date]:
        fn = (self.inp.regular_lesson_days or self.inp.lesson_days) if regular else self.inp.lesson_days
        key = ("regular", start, end) if regular else (start, end)
        if key not in self._lesson_days_cache:
            self._lesson_days_cache[key] = tuple(fn(start, end))
        return self._lesson_days_cache[key]

    def pattern_days(self, start: date, end: date, *, regular: bool = False) -> Sequence[date]:
        """The lessons of a FULL period by the schedule pattern (the denominator)."""
        if regular:
            fn = self.inp.regular_pattern_days or self.inp.regular_lesson_days
            if fn is None:
                return self.pattern_days(start, end)
            key = ("regular-pattern", start, end)
        else:
            if self.inp.pattern_days is None:
                return self.lesson_days(start, end)
            fn, key = self.inp.pattern_days, ("pattern", start, end)
        if key not in self._lesson_days_cache:
            self._lesson_days_cache[key] = tuple(fn(start, end))
        return self._lesson_days_cache[key]

    def starts(self, start: date, end: date, *, regular: bool = False) -> Sequence[Tuple[date, Optional[datetime]]]:
        """The lessons of the group in ``start .. end`` as ``(day, start by the schedule)`` - the SAME lessons as ``lesson_days`` (an input that has days only gives the start ``None``: begun before any moment)."""
        fn = (self.inp.regular_lesson_starts if regular else self.inp.lesson_starts)
        key = ("starts-regular" if regular else "starts", start, end)
        if key not in self._lesson_days_cache:
            self._lesson_days_cache[key] = tuple(fn(start, end)) if fn is not None else tuple((d, None) for d in self.lesson_days(start, end, regular=regular))
        return self._lesson_days_cache[key]

    def inside(self, day: date, at: Optional[datetime]) -> bool:
        """The ONE predicate «the lesson that began at ``at`` on ``day`` is inside the stay»: a day that is neither the first nor the last of a run is inside; on the first day the lesson must not have begun before the moment the stay opened,
        on the last day it must have begun BEFORE the moment the stay was closed (a lesson with no known start counts as begun before any moment, so it is the old stay's)."""
        edge = self.edges.get(day)
        if edge is None:
            return True
        lo, hi = edge
        return (lo is None or (at is not None and at >= lo)) and (hi is None or at is None or at < hi)

    def _earliest_price(self, first: date, end: date) -> PriceInfo:
        """Money-1 Р-12 (R3 М9, Д-8): the price that begins EARLIEST in ``(first, end]`` when there is none on ``first`` - the first day with a price is read from the rows of the price books
        (``first_priced_day``), so a gap between prices (an individual price, then «цена группы» that does not exist yet) does not hide it; no price in the whole period: no price."""
        day = self.inp.first_priced_day(first)
        return self.inp.price_at(day) if day is not None and day <= end else self.inp.price_at(first)

    def segment(
        self, chain: int, start: date, end: date, days: List[date], nominal: int, *, by_lessons: bool, cell: Optional[tuple],
        nominal_days: Optional[List[date]] = None, slot: Optional[tuple] = None, leave_day: Optional[date] = None, nominal_first: Optional[date] = None,
    ) -> Segment:
        """The charge of one period; ``nominal`` = days of the whole period, ``by_lessons`` = fixed billing day.  ``nominal_days`` (PAY-TAILS А6.1): the days the student WOULD have in
        the period without the cut of a leaving / a transfer / a pause - the same formula over them gives ``nominal_amount``.  ``leave_day`` (TRANSFER-PRORATION А2): the day a leaving or a transfer ended the stay inside a personal period - the part is then the
        LESSONS of the group that began before the moment of the leaving, to the lessons of the whole period (those before the moment + those the weekly slots of the day of the leaving give after it)."""
        # The price of a period is the price on its FIRST BILLABLE day (a full period: its start; a partial first period: the day
        # the student joined / came back / the accounting began) - a price that starts mid-period still prices the part.
        first = days[0] if days else start
        price = self.inp.price_at(first)
        if price.amount is None:
            # Money-1 Г-2: the FIRST price of a group acts from the start of the period it begins in (the rule «B2» lives here, in the calculation, not at the
            # moment the price is typed): no price on the first day and one at the end of the period = it began inside this period, which it then prices whole.
            price = self._earliest_price(first, end)
        begun = first <= self.today or self.held(nominal_first, first)
        seg_id = f"seg:{chain}:{start.isoformat()}"
        # Р1: a PERSONAL period is agreed on its first day BEFORE a pause (``nominal_first``): the chain starts after the pause of the first day, but the agreement was made on the day the student came - a slot written or a day changed in the
        # pause does not move the lessons of the period.  A cell of the common month and a period that begins on its own start: as before
        contract = self.contract(nominal_first if not by_lessons and nominal_first is not None and nominal_first < start else start, end)
        comp = self.composition(contract)
        shut = closed_inside(self.inp.stays, start, end)
        if comp is not None and shut:
            comp = replace(comp, shut=True)
        def whole_lessons() -> int:
            """LEDGER-FREEZE В2: ``M`` - the lessons of the composition in the whole period (the denominator of the share; a cell of the common month: the whole cell, a personal period: its days without the pauses)."""
            if comp is None:
                return 0
            if by_lessons:
                return len(comp.pattern(*cell, self.regular(cell[0])))
            whole = nominal_days or days
            inside = set(whole)
            return sum(1 for d, _ in comp.pattern(min(whole), max(whole), True) if d in inside) if whole else 0

        common = dict(id=seg_id, kind="period", period_start=start, period_end=end, days=tuple(days),
                      price=price, nominal_days=nominal, begun=begun, ended=end < self.today, by_cell=by_lessons, nominal_first=nominal_first, contract=contract, holds=comp.holds if comp is not None else None, shut=shut and comp is not None,
                      series_m=whole_lessons if comp is not None else None)
        if price.amount is None:
            return Segment(amount=0, basis="zero", lessons_in_part=None, lessons_in_period=None, unpriced=True, **common)
        amount = price.amount
        if amount == 0:
            return Segment(amount=0, basis="zero", lessons_in_part=None, lessons_in_period=None, **common)

        def own_lessons(day_list: List[date]) -> Optional[Callable[[], Tuple[date, ...]]]:
            """MONEY-ISSUED Д-4 п.6: the dates of the lessons of a PERSONAL period the money is for (only to be named in the window «Вернуть деньги», ``_kept_of``; the sum is not made of them): the lessons of the composition inside the
            billable days; ``None`` = the group has no composition (no schedule): nothing to count."""
            if by_lessons or comp is None or not day_list:          # a period of the common month keeps its own rule (a charge by lessons, or nothing to name)
                return None
            inside = set(day_list)
            return lambda: tuple(d for d, _ in comp.pattern(min(day_list), max(day_list), True) if d in inside)

        def charge(day_list: List[date], *, uncut: bool = False):
            """``(amount, basis, lessons_in_part, lessons_in_period, first_lesson, lesson_dates, units)`` of the period for these billable days (``lesson_dates``: a function, see ``Segment.dates_fn``; ``units``: see ``Segment.units``)."""
            n = len(day_list)
            whole_period = n >= nominal
            if whole_period and not uncut and day_list and (self.edges.get(min(day_list)) or self.edges.get(max(day_list))):
                whole_period = False        # an edge of the stay (a moment of coming / leaving) lies on the first or the last day: the lessons of that day decide, not the shortcut «the full price»
            if whole_period:
                if not by_lessons:
                    return amount, "full", None, None, None, own_lessons(day_list), None
                def whole_month() -> Tuple[date, ...]:
                    inside = set(day_list)
                    if comp is not None:
                        return tuple(d for d, _ in comp.counted(*cell, self.regular(cell[0]), lambda d, at: d in inside))
                    return tuple(d for d in self.lesson_days(*cell, regular=self.regular(cell[0])) if d in inside)
                return amount, "full", None, None, None, whole_month, None
            if by_lessons:
                regular = self.regular(cell[0])             # PAY-F: from the cut-over day only the regular schedule is counted, in both
                whole = comp.pattern(*cell, regular) if comp is not None else self.pattern_days(*cell, regular=regular)            # lessons of a full month by the composition: the denominator (А1.4)
                if whole:
                    inside = set(day_list)
                    keep = lambda d, at: d in inside and self.inside(d, at)       # TRANSFER-PRORATION А0: a lesson of the day of the leaving that began after the moment is not the stay's
                    # Р1: the numerator is the AGREED lessons of the composition (a participation closed inside the period: the smaller of them and the real ones); the old input (no composition): the real ones
                    dates = tuple(d for d, _ in comp.counted(*cell, regular, keep)) if comp is not None else tuple(d for d, at in self.starts(*cell, regular=regular) if keep(d, at))
                    return (ps.prorated(amount, len(dates), len(whole)), "lessons", len(dates), len(whole), min(dates, default=None), lambda: dates, dates)
            elif leave_day is not None and nominal_days:
                share = self._leave_share(amount, day_list, nominal_days, leave_day, comp)
                if share is not None:
                    return share
            if n >= nominal:        # an edge on the first / last day, but no lessons to count it by (no schedule, no leaving day): the whole period is the price
                return amount, "full", None, None, None, own_lessons(day_list), None
            return ps.prorated(amount, n, nominal), "days", None, None, None, own_lessons(day_list), None

        value, basis, in_part, whole_n, first_lesson, dates_fn, units = charge(days)
        if not value:
            units = None          # a share that costs nothing covers nothing in particular: every day of it is «paid» (``_cover``)
        nominal_amount = value if nominal_days is None else charge(nominal_days, uncut=True)[0]
        return Segment(amount=value, basis=basis, lessons_in_part=in_part, lessons_in_period=whole_n, first_lesson=first_lesson,
                       nominal_amount=nominal_amount, slot=slot, dates_fn=dates_fn, units=units, until=leave_day if basis in ("lessons", "days") and not by_lessons else None, **common)

    def _leave_share(self, amount: int, day_list: List[date], whole_days: List[date], leave_day: date, comp: Optional[Composition]):
        """TRANSFER-PRORATION А2 / LEDGER-FREEZE А1: the share of a personal period that a leaving / a transfer cut, by LESSONS: the numerator = the lessons of the composition inside the stay (they began before the moment of the leaving,
        ``inside``), the denominator = the lessons of the composition in the whole period (``Composition.pattern`` over the days of the period: the later edit of the schedule moves neither part).  The days of a pause are not study days
        (``whole_days`` has none of them).  ``None``: the group has no lessons in the period (no schedule, an empty composition) - the caller goes by days.  An input with no composition (the days only): the real lessons plus the pattern after the leaving."""
        inside = set(day_list)
        whole = set(whole_days)
        if comp is not None:
            took = comp.counted(min(day_list), max(day_list), True, lambda d, at: d in inside and self.inside(d, at))          # Р1: the agreed lessons (closed inside the period: the smaller of them and the real ones)
            total = max(len(took), sum(1 for d, _ in comp.pattern(min(whole_days), max(whole_days), True) if d in whole))       # А1.5: N <= M
        else:
            took = [(d, at) for d, at in self.starts(min(day_list), max(day_list), regular=True) if d in inside and self.inside(d, at)]
            total = len(took) + sum(1 for d in self.pattern_days(leave_day + timedelta(days=1), max(whole_days), regular=True) if d in whole)
        if total == 0:
            return None
        dates = tuple(d for d, _ in took)
        return ps.prorated(amount, len(dates), total), "lessons", len(dates), total, None, lambda: dates, dates

    # ---------------------------------------------------------------- «Новые уроки» (LEDGER-FREEZE В2)

    def _capped(self, seg: Segment, inside_days: set, lessons: List[SeriesLesson]) -> List[SeriesLesson]:
        """Р1: of the lessons of ONE decision, per slot, the FIRST ones by date - as many as the slot had in the days of the student after the decision by the schedule of the moment of the decision (``series_plan``)."""
        out: List[SeriesLesson] = []
        for slot in dict.fromkeys(l.series_id for l in lessons):
            mine = sorted((l for l in lessons if l.series_id == slot), key=lambda l: (l.day, l.start or datetime.min, l.lesson_id))
            since = mine[0].since
            planned = sum(1 for day, at in self.inp.series_plan(slot, since, min(seg.days), max(seg.days))
                          if day in inside_days and self.inside(day, at) and not ((at is not None and at < since) or (at is None and day <= ps.business_date(since))))
            out.extend(mine[:planned])
        return out

    def series_pieces(self, periods: Sequence[Segment]) -> List[Segment]:
        """LEDGER-FREEZE В2: the piece of the book ``series`` («Новые уроки») of every period of a student that is charged for the lessons of a weekly series written down AFTER the agreement of the period (not in its composition,
        А1.3) when the centre decided «платно» for the students.  The price of a lesson = ``round_1000(the FULL price of the period / M)`` (the price of the month, not the share of it); ``k`` = the lessons of such series inside the stay
        in the period that began AFTER the moment of the decision (a lesson before it stays free), not on a pause (``days`` has none), not cancelled (the input gives none of them), before the moment of a leaving or a transfer
        (``inside``).  One piece per period and per day of decision (its term of payment runs from that day); the date of the piece = its first lesson, ``units`` = the dates of its lessons.  It is a charge from the day of the decision
        (the account asks for all ``k`` lessons forward, like a period) and it never moves «оплачено до» (the days are closed by the period): the money is laid on it by date like on any charge."""
        if self.inp.series is None:
            return []
        out: List[Segment] = []
        for seg in periods:
            if seg.kind != "period" or seg.holds is None or seg.series_m is None or seg.unpriced or not seg.price.amount or not seg.days:
                continue
            inside_days = set(seg.days)
            by_decision: Dict[date, List[SeriesLesson]] = {}
            for lesson in self.inp.series(min(seg.days), max(seg.days)):
                if lesson.day not in inside_days or seg.holds(lesson.series_id) or not self.inside(lesson.day, lesson.start):
                    continue
                decided = ps.business_date(lesson.since)
                if (self.inp.as_of_moment is not None and lesson.since > self.inp.as_of_moment) or (self.inp.as_of_moment is None and decided > self.today):
                    continue        # the piece does not exist in a world before the moment (the day) of its decision: the money that left then was judged without it
                if (lesson.start is not None and lesson.start < lesson.since) or (lesson.start is None and lesson.day <= decided):
                    continue        # it began before the decision: free, nothing is charged backdated
                by_decision.setdefault(decided, []).append(lesson)
            if not by_decision:
                continue
            if self.inp.series_plan is not None:
                by_decision = {decided: self._capped(seg, inside_days, lessons) for decided, lessons in by_decision.items()}
            whole = seg.series_m()
            if whole <= 0:
                continue        # no lessons in the composition (an empty composition, every slot stopped): the period has no price of a lesson, the piece is none
            unit = round_1000(seg.price.amount, whole)
            for decided in sorted(by_decision):
                chosen = sorted(by_decision[decided], key=lambda l: (l.day, l.start or datetime.min, l.lesson_id))
                dates = tuple(l.day for l in chosen)
                price = replace(seg.price, amount=unit)
                out.append(Segment(
                    id=f"{seg.id}:series:{decided.isoformat()}", kind="series", period_start=dates[0], period_end=dates[-1], days=dates, price=price, amount=unit * len(dates), basis="series", nominal_days=len(dates),
                    lessons_in_part=len(dates), lessons_in_period=whole, begun=True, ended=dates[-1] < self.today, by_cell=seg.by_cell, units=dates, decided_on=decided, decided_at=min(l.since for l in chosen), of_period=seg.id, of_series=tuple(l.series_id for l in chosen),
                    slot=("s", *(seg.slot if seg.slot is not None else (seg.id,)), decided.isoformat())))
        return out

    # ---------------------------------------------------------------- calendar: payment date

    def payment_date_chain(self, lo: date, hi: Optional[date], so_far: int, pauses: Optional[List[Tuple[date, date]]] = None, piece: Optional[date] = None, leaving: bool = False) -> List[Segment]:
        chain = self.chain
        self.chain += 1
        out: List[Segment] = []
        cum = so_far
        future = 0
        for k, (start, end, length, days) in enumerate(_chain_periods(lo, pauses or [])):
            if hi is not None and start > hi:
                break
            whole_days = days                     # PAY-TAILS: the days of the whole period, before the leaving cuts it
            if hi is not None:
                days = [d for d in days if d <= hi]
                if not days:
                    break
                end = min(end, hi)
            nominal = (piece or lo) if k == 0 else start
            if start > self.today and not self.held(nominal, days[0] if days else start):          # MONEY-ISSUED Д-1.1: a held period is not «future»: it is generated whether or not there is money for it
                if hi is None:
                    if cum >= self.total_credit:
                        break
                    if future >= MAX_FUTURE_PERIODS:
                        if out and out[-1].amount > 0:
                            self.flags.add(F_HORIZON)
                        break
                future += 1
            seg = self.segment(chain, start, end, days, length, by_lessons=False, cell=None, nominal_days=whole_days, slot=("p", piece or lo, k), leave_day=hi if leaving else None,
                               nominal_first=nominal)           # ALGO-72 В1: the chain starts AFTER the pause of the first day (``lo`` = ``_first_unpaused``): the first period's nominal day is the day of the stay
            if seg.unpriced:  # nothing is charged for it, it neither covers nor blocks; the next period is tried
                self.unpriced_from = self.unpriced_from or start
                if seg.begun:
                    self.flags.add(F_PRICE_MISSING)
                    out.append(seg)
                continue
            out.append(seg)
            cum += seg.amount
        return out

    # ---------------------------------------------------------------- calendar: fixed billing day

    def fixed_day_cells(self, regime: Regime, intervals: List[Tuple[date, Optional[date]]], so_far: int,
                        spans: Sequence[Tuple[date, Optional[date]]] = ()) -> List[Segment]:
        """One segment per cell of the centre's grid; days of all stays that fall into a cell are one segment.  ``spans`` = the stays with the pauses still inside: the NOMINAL days of a
        cell (PAY-TAILS А6.1) run from the first day of the student's participation in it to the end of the cell, whatever a leaving or a pause did to them."""
        chain = self.chain
        self.chain += 1
        day = regime.billing_day
        cells: Dict[date, List[date]] = {}
        open_lo: Optional[date] = None
        for lo, hi in intervals:
            if hi is None:
                open_lo = lo
                continue
            cell = ps.billing_period_start(lo, day)
            while cell <= hi:
                end = ps.billing_period_end(cell, day)
                cells.setdefault(cell, []).extend(_day_range(max(lo, cell), min(hi, end)))
                cell = end + timedelta(days=1)
        out: List[Segment] = []
        cum = so_far

        def emit(cell_start: date, days_in: List[date]) -> bool:
            """Append the segment (an unpriced one is recorded and skipped: it neither covers nor blocks)."""
            nonlocal cum
            end = ps.billing_period_end(cell_start, day)
            own = sorted(set(days_in))
            begins = [max(lo, cell_start) for lo, hi in spans if lo <= end and (hi is None or hi >= cell_start)]
            nominal_first = min([own[0], *begins]) if own else cell_start
            seg = self.segment(chain, cell_start, end, own, (end - cell_start).days + 1,
                               by_lessons=True, cell=(cell_start, end), nominal_days=_day_range(nominal_first, end), slot=("c", cell_start), nominal_first=nominal_first)
            if seg.unpriced:
                self.unpriced_from = self.unpriced_from or cell_start
                if seg.begun:
                    self.flags.add(F_PRICE_MISSING)
                    out.append(seg)
                return True
            out.append(seg)
            cum += seg.amount
            return True

        first_open = ps.billing_period_start(open_lo, day) if open_lo is not None else None
        for start in sorted(cells):
            if first_open is not None and start >= first_open:
                break
            if not emit(start, cells[start]):
                return out
        if first_open is None:
            return out
        cell, future = first_open, 0
        while True:
            end = ps.billing_period_end(cell, day)
            days_in = _day_range(max(open_lo, cell), end) + cells.get(cell, [])
            if cell > self.today:
                if cum >= self.total_credit:
                    break
                if future >= MAX_FUTURE_PERIODS:
                    if out and out[-1].amount > 0:
                        self.flags.add(F_HORIZON)
                    break
                future += 1
            if not emit(cell, days_in):
                break
            try:
                cell = end + timedelta(days=1)
                ps.billing_period_end(cell, day)
            except OverflowError:
                break
        return out

    # ---------------------------------------------------------------- lessons packages

    def packages(self, regime: Regime, lessons: List[CountedLesson], last_window: bool, so_far: int):
        """Segments of the packages that hold lessons + the cost of EVERY lesson (held ones, then virtual ones)."""
        size = max(1, regime.package_size)
        segs: List[Segment] = []
        costs: List[int] = []
        chain = self.chain
        self.chain += 1
        pkg_price = NO_PRICE
        # a lesson held before the first price of the group is charged at that first price (Д-2); a group with no price at all charges nothing
        # (the lessons are skipped: neither charged nor paid, price_missing) and the packages go on from the first priced lesson
        priced = [lesson_price(self.inp, c.day).amount is not None for c in lessons]
        for c, ok in zip(lessons, priced):
            if not ok:
                self.unpriced_from = self.unpriced_from or c.day
                self.flags.add(F_PRICE_MISSING)
        lessons = [c for c, ok in zip(lessons, priced) if ok]
        owners: List[Optional[str]] = []
        place = 0
        for ok in priced:
            if ok:
                owners.append(f"seg:{chain}:pkg{place // size + 1}")
                place += 1
            else:
                owners.append(None)
        for k, start in enumerate(range(0, len(lessons), size), 1):
            chunk = lessons[start : start + size]
            first_day = chunk[0].day
            pkg_price = lesson_price(self.inp, first_day)
            days = [c.day for c in chunk]
            complete = len(chunk) == size
            common = dict(id=f"seg:{chain}:pkg{k}", kind="package", period_start=first_day, period_end=days[-1],
                          days=tuple(days), price=pkg_price, nominal_days=size, lessons_in_part=len(chunk),
                          lessons_in_period=size, begun=True, ended=complete,
                          package_no=k, complete_package=complete, slot=("k", chain, k))
            p = pkg_price.amount
            part = [_lesson_cost(p, i, size) for i in range(1, len(chunk) + 1)]
            costs.extend(part)
            segs.append(Segment(amount=sum(part), basis="lessons" if p else "zero", **common))
        if last_window:
            # virtual lessons: the rest of the package in progress at its price, then the packages to come at today's
            p_now = self.inp.price_at(self.today).amount
            held = len(costs)
            pos = held % size
            price = pkg_price.amount if pos else p_now
            budget = self.total_credit - so_far - sum(costs)
            spent, i = 0, pos + 1
            while price and len(costs) - held < MAX_VIRTUAL_LESSONS and spent <= budget:   # a free group has no virtual lessons
                cost = _lesson_cost(price, i, size)
                costs.append(cost)
                spent += cost
                i += 1
                if i > size:
                    i, price = 1, p_now
        return segs, costs, priced, owners


# ================================================================================================================
# The ledger
# ================================================================================================================


def _cover(seg: Segment, volume: int, lesson_costs: Optional[List[int]] = None) -> int:
    """Days (lessons) of ``seg`` paid by ``volume`` of money on it (a charge that is a share by lessons - its lessons, ``Segment.units``)."""
    n = len(seg.cells)
    if seg.unpriced:
        return 0
    if seg.amount == 0:
        return n
    if seg.kind == "package":
        covered, run = 0, 0
        assert lesson_costs is not None
        for cost in lesson_costs[:n]:
            run += cost
            if run > volume:
                break
            covered += 1
        return covered
    return min(n, volume * n // seg.amount)


def _prefix(costs: Sequence[int]) -> List[int]:
    out, run = [], 0
    for c in costs:
        run += c
        out.append(run)
    return out


def _merge_pauses(pauses: Sequence[Pause]) -> List[Tuple[date, date]]:
    """Overlapping and touching pauses become one."""
    out: List[List[date]] = []
    for first, last in sorted((p.first, max(p.first, p.last)) for p in pauses):
        if out and first <= out[-1][1] + timedelta(days=1):
            out[-1][1] = max(out[-1][1], last)
        else:
            out.append([first, last])
    return [(a, b) for a, b in out]


def _subtract_pauses(lo: date, hi: Optional[date], pauses: List[Tuple[date, date]]) -> List[Tuple[date, Optional[date]]]:
    """``[lo, hi]`` (``hi`` None = open) without the days of the pauses: the pieces that are charged."""
    out: List[Tuple[date, Optional[date]]] = []
    cur: Optional[date] = lo
    for first, last in pauses:
        if cur is None or (hi is not None and first > hi):
            break
        if last < cur:
            continue
        if first > cur:
            out.append((cur, first - timedelta(days=1)))
        cur = last + timedelta(days=1)
        if hi is not None and cur > hi:
            cur = None
    if cur is not None:
        out.append((cur, hi))
    return out


def _is_paused(pauses: List[Tuple[date, date]], day: date) -> bool:
    i = bisect_right(pauses, (day, date.max)) - 1
    return i >= 0 and pauses[i][0] <= day <= pauses[i][1]


def held_lessons(inp: LedgerInput) -> List[CountedLesson]:
    """The counted lessons of the input without those held on a day of a pause (the input carries them all: a lesson of a pause is nobody's TODAY, but it was somebody's in a world before the pause)."""
    days = _merge_pauses(inp.pauses)
    return [c for c in inp.counted_lessons if not _is_paused(days, c.day)]


def _first_unpaused(pauses: List[Tuple[date, date]], day: date) -> date:
    while _is_paused(pauses, day):
        day += timedelta(days=1)
    return day


def _chain_periods(lo: date, pauses: List[Tuple[date, date]]):
    """The periods of a payment-date chain that begins on ``lo`` (LOGIC-A, owner decision: a pause never adds a charge).

    ``yield (start, end, length, days)``: period ``k`` has the NOMINAL length of its month (anchor = the day of ``lo``) in study days;
    the days of a pause are not study days, so a pause EXTENDS the period it falls into by the paused days and every later period
    begins the day after the previous one ends (the anchors shift, the chain is not restarted).  Without pauses this is the usual
    calendar chain ``s_k .. s_{k+1}-1``."""
    anchor = lo.day
    k = 0
    start = lo
    while True:
        try:
            cur = lo if k == 0 else _month_start(lo, anchor, k)
            nxt = _month_start(lo, anchor, k + 1)
        except (ValueError, OverflowError):
            return
        length = (nxt - cur).days
        days: List[date] = []
        day = start
        try:
            while len(days) < length:
                if not _is_paused(pauses, day):
                    days.append(day)
                day += timedelta(days=1)
        except OverflowError:
            return
        yield start, days[-1], length, days
        start = days[-1] + timedelta(days=1)
        k += 1


def _lessons_switch(size: int, priced: List[Tuple[date, Optional[datetime]]], start: date, c: date, at: Optional[datetime] = None) -> date:
    """The day a package under the old regime stops acting when a version is saved on day ``c`` at the moment ``at`` (REGIME-PREVIEW правка 3, А1: «the change acts from the moment of the saving»).

    ``priced`` = ``(day, scheduled start)`` of the lessons that carry a price, in hand-out order.  The package has BEGUN when a lesson that began BY THE SCHEDULE before ``at`` was held: the lessons of the days before ``c``
    and the lessons of ``c`` that began before ``at`` (a lesson of ``c`` that begins after the moment of the saving is not counted: what the owner saves in the morning does not depend on when the teacher marks the evening
    lesson).  No ``at`` (an old entry) = the end of day ``c``: every lesson of ``c`` counts, as before.  Then: nothing has begun -> ``c``; the packages are all full -> ``c`` when no counted lesson is of ``c``, else ``c + 1``
    (the lesson of ``c`` began the next package: it is finished first; an entry with NO moment keeps its old answer ``c + 1`` whether or not ``c`` has a lesson); otherwise the day after the last lesson of the package that has begun (``date.max`` while it is open)."""
    held = [(d, s) for d, s in priced if d >= start]
    days = [d for d, _ in held]
    before = bisect_left(days, c)
    on_c = held[before:bisect_right(days, c)]
    on_c_counted = sum(1 for _, s in on_c if at is None or s is None or s < at)         # sorted by start, an unknown start first: the counted ones are a prefix of the day
    n = before + on_c_counted
    if n == 0:
        return c
    if n % size == 0:
        return c + timedelta(days=1) if on_c_counted or at is None else c      # an entry with no moment: as before, the lesson of ``c`` (if any) or not, the package is finished through the day ``c``
    end = ((n + size - 1) // size) * size
    return held[end - 1][0] + timedelta(days=1) if len(held) >= end else date.max


def _priced_lessons(inp: "LedgerInput") -> List[Tuple[date, Optional[datetime]]]:
    """The held lessons with a price as ``(day, start by the schedule)``, by day and start (an unknown start first)."""
    return sorted(((c.day, c.start) for c in held_lessons(inp) if lesson_price(inp, c.day).amount is not None), key=lambda t: (t[0], t[1] or datetime.min))


def _fresh_stay_check(stays: Sequence[Stay], first: date):
    """``joined_after(at)`` for the piece that begins on ``first``: he joined (a stay of his began on ``first``, no earlier stay runs into it) after the moment ``at``."""
    own = [s for s in stays if s.first == first and s.joined_at is not None]
    earlier = any(s.first < first and (s.last is None or s.last >= first - timedelta(days=1)) for s in stays)
    return lambda at: not earlier and any(s.joined_at > at for s in own)


def joined_after_moment(stays: Sequence[Stay], first: date, at: datetime) -> bool:
    """REGIME-PREVIEW правка 3 (А4): did the student JOIN on ``first`` after the moment ``at`` (the one predicate of the book, ``_fresh_stay_check``) - the window of a second saving of the day says «пришёл сегодня» by it."""
    return _fresh_stay_check(stays, first)(at)


def _window_starts(windows, piece_first: date, priced: List[Tuple[date, Optional[datetime]]], pauses: Optional[List[Tuple[date, date]]] = None, joined_after=None) -> List[date]:
    """The first day of every regime version FOR ONE PIECE of the stay (spec §1.5).

    A version without ``defer`` starts on its date.  A deferred one starts at the first day of the NEXT PERIOD of the regime that
    was in force for the piece on that date (the later decision wins: a deferred version that has not begun yet is not "the
    previous regime"): ``fixed_day`` - the next cell of the grid; ``payment_date`` - the next month of the piece's chain;
    ``lessons`` - after the package in progress is finished (it has begun when a lesson that began BY THE SCHEDULE before the moment ``at`` of the saving was held: ``_lessons_switch``).  A piece that had nothing charged by then switches at once; so does a student
    who came after the version was saved (``joined_after(at)``, batch 25.10: he has no running period, his first period goes by the mode in
    force when he came - a student who came EARLIER the same day keeps the running period).
    """
    starts = [date.min]
    for k in range(1, len(windows)):
        regime, c, _ = windows[k]
        if not regime.defer:
            starts.append(c)
            continue
        j = max(i for i in range(k) if starts[i] <= c)
        prev = windows[j][0]
        begin = max(piece_first, starts[j])
        if begin > c:
            starts.append(c)
        elif regime.at is not None and joined_after is not None and piece_first == c and begin == c and joined_after(regime.at):
            starts.append(c)
        elif prev.mode == LESSONS:
            starts.append(_lessons_switch(max(1, prev.package_size), priced, begin, c, regime.at))
        elif prev.anchor == ps.FIXED_DAY:
            day = prev.billing_day
            starts.append(ps.billing_period_end(ps.billing_period_start(c, day), day) + timedelta(days=1))
        else:  # payment_date: the first period of the chain (pauses extend it) that begins after c
            first_day = _first_unpaused(pauses or [], begin)
            nxt = None
            for period_start, _end, _length, _days in _chain_periods(first_day, pauses or []):
                if period_start > c:
                    nxt = period_start
                    break
            starts.append(nxt if nxt is not None else date.max)
    return starts


def _window_bounds(starts: List[date]) -> List[Tuple[date, Optional[date]]]:
    """``(lo, hi)`` of every version for one piece: a day belongs to the LAST version that has begun by then."""
    out = []
    for k, lo in enumerate(starts):
        later = min(starts[k + 1:], default=None)
        out.append((lo, None if later is None or later == date.max else later - timedelta(days=1)))
    return out


def _bridge_returns(runs: List[Tuple[date, Optional[date]]], pauses: List[Tuple[date, date]], floor: date,
                    regimes: Sequence[Regime], opened: Callable[[date, Optional[date]], date]) -> Tuple[List[Tuple[date, Optional[date]]], List[Tuple[date, date]], List[Tuple[date, date]]]:
    """Money-1 B5 (B2 of the analysis): a student who is taken out of the group and comes back INSIDE the period he has already been charged for goes on with
    that period - the days between are a pause (the chain is extended by them), as a pause of the owner would do - instead of starting a second full period
    (left 14.10, back 16.10: 300 000, not 97 000 + 300 000).  A return after the period has ended starts a new one, as before (K1).  Only the «свой месяц»
    chain (calendar, payment date) has periods that can be charged twice; the cells of a fixed billing day count the days of each stay, a package counts lessons.
    ``opened(first, last)``: the first charged day of a run (ALGO-103: the period is judged from the day the group opened, not from his own first day).  Returns the runs with the bridged ones merged, the pauses with the gaps added (the caller keeps the REAL pauses apart) and the gaps themselves (the statement says «период продлён»)."""
    if len(runs) < 2:
        return runs, pauses, []
    out: List[List] = [list(runs[0])]
    current = list(pauses)
    gaps: List[Tuple[date, date]] = []
    for first, last in runs[1:]:
        before_first, before_last = out[-1]
        if before_last is not None and _is_payment_date(regimes, first) and _inside_charged_period(opened(before_first, before_last), before_last, first, floor, current):
            gap = (before_last + timedelta(days=1), first - timedelta(days=1))
            current = _merge_pauses([Pause(a, b) for a, b in current] + [Pause(*gap)])
            gaps.append(gap)
            out[-1][1] = last
        else:
            out.append([first, last])
    return [(a, b) for a, b in out], current, gaps


def _is_payment_date(regimes: Sequence[Regime], day: date) -> bool:
    regime = regime_at(regimes, day)
    return regime.mode == CALENDAR and regime.anchor == ps.PAYMENT_DATE


def _inside_charged_period(first: date, last: date, back: date, floor: date, pauses: List[Tuple[date, date]]) -> bool:
    """Whether ``back`` (the first day of the next stay) is not later than the end of the chain period that holds ``last`` (the day he left)."""
    lo = max(first, floor)
    if lo > last:
        return False
    for start, end, _length, _days in _chain_periods(_first_unpaused(pauses, lo), pauses):
        if start > last:
            return False
        if end >= last:
            return back <= end
    return False


def lessonless_day(lesson_days: Callable[[date, date], Sequence[date]], run: Tuple[date, Optional[date]]) -> bool:
    """Money-1 G-7 (ДЫРА-07): a run that began and ended on ONE day on which the group had no lesson is a stay of no day - added and removed the same day, nothing to charge.
    ``lesson_days`` is the lessons of the group (``LedgerInput.lesson_days``)."""
    first, last = run
    return last == first and not lesson_days(first, first)


def _opened(inp: LedgerInput, first: date, last: Optional[date]) -> Tuple[date, bool]:
    """``(day, asked)``.  ``asked``: the opening WOULD move the start but the rule «the group has been working» (``_group_was_working``) did not let it - the question «did the group work before F?» is to be asked (``Ledger.own_first``).
    ALGO-103 (theory 15.1): the first PAID day of a stay of the calendar modes - not earlier than the first lesson ``F`` of the group by the composition of its agreement, when the schedule has at least one lesson between ``first`` and ``F``
    (a lesson-less gap is no loss: the month stays whole).  The month the group opened in is then the ordinary incomplete month (price x the lessons from ``F`` / the lessons of the month), a month wholly before ``F`` costs nothing,
    the term counts from ``F``.  ``first`` itself: packages on BOTH days - ``first`` and ``F`` (a package counts lessons; the mode is read on the opening day too), no composition (the days only), an empty composition (no lesson at all: by days), ``F`` not later than ``first``."""
    if inp.composition is None or (last is not None and first > last) or (regime_at(inp.regimes, first).mode != CALENDAR and not any(r.effective_from > first for r in inp.regimes)):
        return first, False
    comp = inp.composition(*agreement(inp.stays, first, last or date.max))      # an open stay: the agreement to infinity
    opened = comp.first_lesson
    if opened is None or opened <= first or (regime_at(inp.regimes, first).mode != CALENDAR and regime_at(inp.regimes, opened).mode != CALENDAR) or not any(True for _ in comp.pattern(first, opened - timedelta(days=1), True)):
        return first, False
    if comp.first_lesson != comp.confirmed_start and _group_was_working(inp, first, comp.first_written):
        return first, True
    return opened, False


def opened_from(inp: LedgerInput, first: date, last: Optional[date]) -> date:
    """The first charged day of a stay beginning ``first`` (``_opened`` without the sign of the question)."""
    return _opened(inp, first, last)[0]


def _group_was_working(inp: LedgerInput, first: date, written: Optional[date]) -> bool:
    """ALGO-103 R6, rule 2: the first schedule of a group does not wipe the periods that are over.  When at least one period of the stay (the common month, the cell of the billing day, the personal chain from ``first``) ended BEFORE the day the
    schedule was first written, and the student was in the group by the end of it (``joined_at`` before the start of the next period), the group HAS been working for him - nothing is moved to its first lesson and all is counted as before ALGO-103.
    A period that was still running on that day is counted by the lessons from the opening (the decision of the owner: the month of the opening is counted by lessons)."""
    if written is None or written <= first:
        return False
    regime = regime_at(inp.regimes, first)
    if regime.anchor == ps.FIXED_DAY:
        running = ps.billing_period_start(written, regime.billing_day)
    else:
        k = 0
        while _month_start(first, first.day, k + 1) <= written:
            k += 1
        running = _month_start(first, first.day, k)      # the personal chain: the period that holds the day it was written
    if running <= first:
        return False
    return any(s.first < running and (s.last is None or s.last >= first) and (s.joined_at is None or s.joined_at < ps.day_start(running)) for s in inp.stays)


def _floor_of(inp: LedgerInput) -> Tuple[Optional[Opening], date]:
    """``(opening, floor)``: the opening balance that counts (or ``None``) and the first day the account charges from."""
    opening = inp.opening
    if opening is not None and not (opening.paid_until or (opening.debt_amount and opening.debt_on)):
        opening = None
    floor = max(inp.accounting_start, inp.first_billable_floor or date.min,
                (opening.paid_until + timedelta(days=1)) if opening is not None and opening.paid_until else date.min)
    return opening, floor


def opening_of_newest_stay(inp: LedgerInput) -> Optional[date]:
    """ALGO-103 R6, rule 10: the first lesson of the group ``F`` when the NEWEST stay of the student begins before it (its own first day is earlier: the window of adding says «the group works from F»); ``None`` when it does not
    (a return after the opening, a student of the opening day, a package): the shift of an OLDER stay is not a word about the one that is being written."""
    if not inp.stays:
        return None
    newest = max(inp.stays, key=lambda s: s.first)
    lo = max(newest.first, _floor_of(inp)[1])
    at_ = opened_from(inp, lo, newest.last)
    return at_ if at_ > lo else None


def _pieces_of(inp: LedgerInput):
    """``(opening, floor, runs, pause_days, spans, gaps, own, asked)``: the stay from the floor on (``spans``, the pauses are still inside: a payment-date
    chain is extended by them); the days that are charged are ``_subtract_pauses`` of a span.  ``pause_days`` also holds the gaps of a bridged return
    (``_bridge_returns``) - the real pauses are ``_merge_pauses(inp.pauses)``.  ``own`` (ALGO-103, THE one place of the shift): the first charged day of a piece that the opening of the group moved -> the OWN first day of the
    student in it (a piece that was not moved is not there, and a day that a moved piece and an unmoved one would both claim is the unmoved one's)."""
    opening, floor = _floor_of(inp)
    runs = [run for run in merge_stays(inp.stays) if not lessonless_day(inp.lesson_days, run)]
    pause_days = _merge_pauses(inp.pauses)
    runs, pause_days, gaps = _bridge_returns(runs, pause_days, floor, inp.regimes, lambda first, last: opened_from(inp, max(first, floor), last))
    spans: List[Tuple[date, Optional[date]]] = []
    own: Dict[date, date] = {}
    asked: List[date] = []      # own first days of the pieces the opening would have moved but the rule «the group has been working» held
    for first, last in runs:
        lo = max(first, floor)
        if last is not None and lo > last:
            continue
        mine = lo
        lo, question = _opened(inp, lo, last)      # ALGO-103: the month the group opened in is counted by lessons from its first one
        if last is not None and lo > last:
            continue
        if _subtract_pauses(lo, last, pause_days):      # a span that lies wholly in a pause has no charged day
            spans.append((lo, last))
            day = _first_unpaused(pause_days, lo)
            if lo > mine:
                own[day] = mine
            elif question:
                asked.append(mine)
    return opening, floor, runs, pause_days, spans, gaps, own, asked


def _edges_of(stays: Sequence[Stay], runs: Sequence[Tuple[date, Optional[date]]], floor: date) -> Dict[date, Tuple[Optional[datetime], Optional[datetime]]]:
    """TRANSFER-PRORATION А0/А1: ``day -> (opened, closed)`` - the moment each run of the stay was opened (only a stay that opened with a moment of its own, ``Stay.from_at``, and whose first day is not cut by the floor) and the moment
    it was closed (``NO_MOMENT`` when the leaving has none) on the first and the last day of the run: the lessons of those days that began outside them are not the stay's (``_Gen.inside``)."""
    edges: Dict[date, Tuple[Optional[datetime], Optional[datetime]]] = {}
    for first, last in runs:
        opened = min((s.from_at for s in stays if s.first == first and s.from_at is not None), default=None) if first >= floor else None
        closed = max((m for m in (_leave_moment(s) for s in stays if last is not None and s.last == last) if m is not None), default=None)
        if opened is not None:
            edges[first] = (opened, edges.get(first, (None, None))[1])
        if closed is not None and last is not None:
            edges[last] = (edges.get(last, (None, None))[0], closed)
    return edges


@dataclass(frozen=True)
class RegimeStarts:
    """``regime_starts``: for every piece of the stay ``(first, last, starts)`` - ``starts`` is the first day of every version of the regimes FOR THAT PIECE (``date.max`` = the version never begins until the package in progress is finished) -
    and the pauses of the stay: ``pauses`` with the gaps of a bridged return (a payment-date chain is extended by them), ``real_pauses`` only the ones the student asked for."""

    pieces: Tuple[Tuple[date, Optional[date], List[date]], ...]
    pauses: Tuple[Tuple[date, date], ...]
    real_pauses: Tuple[Tuple[date, date], ...]


def regime_starts(inp: LedgerInput, regimes: Sequence[Regime]) -> RegimeStarts:
    """THE one place that tells the days a version of the regimes begins for each piece of the stay (spec §1.5: ``_window_starts``), by the SAME pieces, pauses and priced lessons the ledger itself reads.  The pieces are those of
    ``inp`` (its own regimes decide how a return is bridged); ``regimes`` are the versions whose starts are asked - the ones of ``inp`` or a history that does not exist yet (the preview of a change of the billing mode)."""
    windows = regime_windows(regimes)
    _, _, _, pause_days, spans, _, _, _ = _pieces_of(inp)
    priced = _priced_lessons(inp)
    pieces = tuple((first, last, _window_starts(windows, first, priced, pause_days, _fresh_stay_check(inp.stays, first))) for first, last in spans)
    return RegimeStarts(pieces, tuple(pause_days), tuple(_merge_pauses(inp.pauses)))


def _version_on(versions: Sequence[RecalcVersion], day: date) -> Optional[RecalcVersion]:
    """THE version of the setting in force on ``day``: the last one that began by then (``None`` = no version yet)."""
    found = None
    for version in sorted(versions, key=lambda v: v.effective_from):
        if version.effective_from <= day:
            found = version
    return found


def recalc_on(versions: Sequence[RecalcVersion], day: date) -> bool:
    """Whether the centre's setting «вычитать уроки, отменённые центром» was on for a lesson of ``day`` (the last version that began by then; none = off)."""
    version = _version_on(versions, day)
    return version is not None and version.on


def _recalc_lines(inp: LedgerInput, gen: "_Gen", segments: Sequence[Segment]) -> List[RecalcLine]:
    """PAY-F: one deduction per lesson that the centre cancelled inside a charged period of a calendar mode.

    A lesson counts when the student was charged for its day (the day is one of the days of a period that has begun: not on a pause, not before he
    came or after he left, not in the lessons mode) and the setting was on that day.  It costs ``round_1000(what the period costs the student /
    lessons of the period by the schedule)`` - the FULL charge of the period (PAY-TAILS А6.3: a forgiveness does not cheapen the lesson; the place of a period is its charge minus
    the deductions, so a deduction never takes more than the period costs).  A partial first period of a fixed billing day costs the same price of a lesson
    (``price / lessons of the full month``, scaled by the same share), so the total is the price x the lessons that were held / the lessons of the month.
    The deductions of a period never exceed that sum."""
    if not inp.centre_cancels or not any(v.on for v in inp.recalc_versions):
        return []
    owner = {d: s for s in segments if s.kind == "period" and s.begun and not s.unpriced and s.amount > 0 for d in s.days}
    bearable = {s.id: s.amount for s in owner.values()}
    left = dict(bearable)
    unit: Dict[str, int] = {}
    lessons_of: Dict[str, int] = {}        # the lessons the period holds (the student's own lessons of a partial one)
    cancelled: Dict[str, int] = {}         # how many of them the centre cancelled
    counted = []
    for cancel in sorted(inp.centre_cancels, key=lambda c: (c.day, c.lesson_id)):
        seg = owner.get(cancel.day)
        if seg is None or not recalc_on(inp.recalc_versions, cancel.day) or bearable[seg.id] <= 0 or not gen.inside(cancel.day, cancel.start):      # А5: a lesson that began after the moment the stay ended (or before it opened) is not in its share - nothing is deducted for it
            continue
        if outside_composition(seg, cancel.lesson_id):
            continue        # LEDGER-FREEZE А1.7: a lesson of a slot that is not in the composition of the period is not in its price - nothing is deducted for its cancellation
        counted.append((cancel, seg))
        cancelled[seg.id] = cancelled.get(seg.id, 0) + 1
    lines: List[RecalcLine] = []
    seen: Dict[str, int] = {}
    for cancel, seg in counted:
        if seg.id not in unit:
            inside = set(seg.days)
            if seg.basis == "lessons" and seg.lessons_in_period:
                # the full month by the schedule is the divisor
                unit[seg.id] = round_1000(seg.price.amount * bearable[seg.id], seg.lessons_in_period * seg.amount)
                lessons_of[seg.id] = seg.lessons_in_part or 0
            else:
                # the price of the month is the price of the REGULAR schedule: an extra one-off lesson of the period never cheapens the deducted lesson
                # (the recalculation is new, so there is no earlier rule to keep - unlike the share of a partial period, see REGULAR_SCHEDULE_FROM)
                comp = gen.composition(seg.contract)
                count = sum(1 for d, _ in comp.pattern(seg.period_start, seg.period_end, True) if d in inside) if comp is not None else sum(1 for d in gen.pattern_days(seg.period_start, seg.period_end, regular=True) if d in inside)       # А1.8: the price of a lesson is by the composition of the period
                unit[seg.id] = round_1000(bearable[seg.id], count) if count else 0
                lessons_of[seg.id] = count
        seen[seg.id] = seen.get(seg.id, 0) + 1
        amount = min(unit[seg.id], left[seg.id])
        if lessons_of[seg.id] and cancelled[seg.id] >= lessons_of[seg.id] and seen[seg.id] == cancelled[seg.id]:
            amount = left[seg.id]          # Money-1 B8: every lesson of the period is cancelled - the whole price comes back, the rounding left over goes to the last lesson
        if amount <= 0:
            continue
        left[seg.id] -= amount
        lines.append(RecalcLine(f"rc:{cancel.day.isoformat()}:{cancel.lesson_id}", cancel.day, cancel.lesson_id, amount, seg.id))
    return lines


@dataclass
class _Placed:
    """Where the credits of an account went (PAY-TAILS А6.1-А6.2)."""

    parts: Dict[Tuple[str, str], int] = field(default_factory=dict)       # (segment id, credit id) -> the amount of that credit that covers that charge
    money: Dict[str, int] = field(default_factory=dict)                   # per segment: payments and transfers in
    forgiven: Dict[str, int] = field(default_factory=dict)                # per segment: the USED part of the forgiveness
    recalculated: Dict[str, int] = field(default_factory=dict)            # per segment: the deductions for cancelled lessons
    used_by: Dict[str, int] = field(default_factory=dict)                 # forgiveness id -> the part of it that covered a charge
    leftover: List[Tuple[str, int]] = field(default_factory=list)         # money no charge has absorbed (the advance), by credit, in order


@dataclass(frozen=True)
class _World:
    """Б7.7, Б11.8: the periods of the account as they were KNOWN at ``moment`` - the events of truncation entered at or before it (a pause in the form of that moment, a leaving, a cancelled lesson): ``slot -> (the first charged day, the room)``."""

    moment: datetime
    periods: Dict[tuple, Tuple[date, int, Optional[datetime]]]


def _days_of(first: date, last: date) -> List[date]:
    return [first + timedelta(days=k) for k in range((last - first).days + 1)]


def _pause_worlds(live: Sequence[Pause], past: Sequence[Pause]) -> Callable[[datetime], Tuple[Pause, ...]]:
    """Б11.30 п. 1 as changed by Б11.35 п. 1 / Б11.36 п. 2: the pauses of the PARTICIPATION as they were known at a moment, by ONE definition on the days.  The input: the forms of humans (of every pause of the participation, also
    one a human took off: ``past`` with no ``voided_at``), the cuts of leavings that STAND (a cut counts only on a pause a human did NOT take off: a live one, or one a leaving took off whole - ``voided_at``; the cut on a pause a
    human took off is no fact of any world), and the days of the live pauses as they are today.  A day ``d`` is a day of a pause in the world of the moment ``T`` iff the last event about ``d`` written not after ``T`` (a form of a
    human that has the day; a standing cut that took it out; at one moment a cut is after a form) is a form of a human AND (a) ``d`` is a day of a live pause today, or (b) a standing cut took ``d`` out LATER than ``T``.  A live
    pause with no forms (the journal does not end in its days, or no stamp: it is read as known always) gives its days of today to EVERY world.  The world has one pause per stretch of days."""
    events: List[Tuple[datetime, int, Set[date]]] = []                   # (moment, 0 = a form of a human / 1 = a standing cut, the days)
    today: Set[date] = set()
    always: Set[date] = set()
    for p in live:
        today.update(_days_of(p.first, p.last))
        if not p.forms:
            always.update(_days_of(p.first, p.last))
    for p, is_live in ((*((p, True) for p in live), *((p, False) for p in past))):
        events += [(m, 0, set(_days_of(a, b))) for m, a, b in (p.forms or ((datetime.min, p.first, p.last),))]
        if is_live or p.voided_at is not None:
            events += [(m, 1, set(_days_of(a, b))) for m, a, b in p.cuts]
        if p.voided_at is not None and not is_live:
            events.append((p.voided_at, 1, set(_days_of(p.first, p.last))))
    events.sort(key=lambda e: e[:2])
    cut_events = [e for e in events if e[1] == 1]

    def known(moment: datetime) -> Tuple[Pause, ...]:
        last: Dict[date, int] = {}
        for at, kind, days in events:
            if at > moment:
                break
            for d in days:
                last[d] = kind
        later = [days for at, _, days in cut_events if at > moment]
        shown = {d for d, kind in last.items() if kind == 0 and (d in today or any(d in days for days in later))} | always
        out: List[Pause] = []
        for d in sorted(shown):
            if out and d == out[-1].last + timedelta(days=1):
                out[-1] = Pause(out[-1].first, d)
            else:
                out.append(Pause(d, d))
        return tuple(out)

    return known


def _pauses_known_at(live: Sequence[Pause], past: Sequence[Pause], moment: datetime) -> Tuple[Pause, ...]:
    """The pauses of the world known at ``moment`` (``_pause_worlds``)."""
    return _pause_worlds(live, past)(moment)


def cancel_entered(versions: Sequence[RecalcVersion], cancel: CentreCancel) -> datetime:
    """R4 (Б7.8 шаг 5): the moment a cancel of a lesson is KNOWN to the account: the later of the moment it was entered and the moment the setting that asks for the deduction (the version in force on the day
    of the lesson) was made - a deduction does not exist before the setting does.  ``datetime.min`` = known always."""
    moment = entered_at(cancel)
    version = _version_on(versions, cancel.day)
    return max(moment, version.entered) if version is not None and version.on else moment


def _line_cut(recalcs: Sequence[RecalcLine]) -> Dict[str, int]:
    """Per period: the sum of its deductions for the lessons the centre cancelled."""
    cut: Dict[str, int] = {}
    for line in recalcs:
        cut[line.segment_id] = cut.get(line.segment_id, 0) + line.amount
    return cut


def _line_room(recalcs: Sequence[RecalcLine]) -> Callable[[Segment], int]:
    """Б11.8 п. 7: THE place of a period on the line of the tying and in every world = what it is CHARGED minus the deductions of the period (a pause and a leaving cut the charge itself - they are events of the replay;
    a deduction cheapens the period like them: the money and the forgiveness tied to it are not more than this; the deduction itself takes its place inside the period)."""
    cut = _line_cut(recalcs)
    return lambda s: s.amount - cut.get(s.id, 0)


def place_key(s: Segment) -> tuple:
    """Б11.11: the KEY of a period in the model - its ``slot`` (the same in every world); a period with no slot (a package of an old chain) - its kind and number."""
    return s.slot if s.slot is not None else (s.kind, s.package_no, s.id if s.package_no is None else "")


def places(ledger: "Ledger") -> Dict[tuple, Tuple[int, int, int]]:
    """Б11.11: ``{place: (N, money, forgiveness used)}`` of an account, N = what the period is CHARGED minus the deductions of the period (the room of the place, as ``_line_room``)."""
    cut = _line_cut(ledger.recalcs)
    out: Dict[tuple, Tuple[int, int, int]] = {}
    for s in ledger.segments:
        n, m, f = out.get(place_key(s), (0, 0, 0))
        out[place_key(s)] = (n + s.amount - cut.get(s.id, 0), m + s.money, f + s.forgiven)
    return out


def forgiveness_became_money(before: "Ledger", after: "Ledger") -> bool:
    """Б11.11 п. 1: a correction of a price made a forgiven debt into money (or let a forgiveness pay a later month).  By the rule of the model a period that gets cheaper first lowers the forgiveness and the money of the
    family stays; the correction of a price is not an event of the model, and an OLDER forgiveness stays where it was and pushes the money out.  True when for some place ``p``: ``N_after[p] < N_before[p]`` and
    ``forgiveness_after[p] > max(0, N_after[p] - money_before[p])`` (the places of the two accounts are matched by their key)."""
    was, now = places(before), places(after)
    for key, (n_after, _money, forgiven_after) in now.items():
        n_before, money_before, _f = was.get(key, (0, 0, 0))
        if n_after < n_before and forgiven_after > max(0, n_after - money_before):
            return True
    return False


def _slots_of(segments: Sequence[Segment], recalcs: Sequence[RecalcLine] = ()) -> Dict[tuple, Tuple[date, int, Optional[datetime]]]:
    """``slot -> (the first charged day, the room, the moment the place began)``.  The moment is set for «Новые уроки» only (LEDGER-FREEZE В, п. 6): a piece of the book charged from the MOMENT of the decision «платно» (В2.2), its first
    lesson may come days later - a forgiveness entered after the decision lies on it, one entered before it does not."""
    room = _line_room(recalcs)
    return {s.slot: (s.came or (s.days[0] if s.days else s.period_start), room(s), s.decided_at if s.kind == "series" else None) for s in segments if s.slot is not None}


def _leave_moment(stay: Stay) -> Optional[datetime]:
    """The moment a leaving closed the stay: ``left_at``; a closed stay without a moment - ``NO_MOMENT`` (after all the records); an open stay - none."""
    return None if stay.last is None else (stay.left_at or NO_MOMENT)


def _stays_known_at(stays: Sequence[Stay], moment: datetime) -> Tuple[Stay, ...]:
    """Б11.8 п. 1: the stays as they were known at ``moment``: a leaving entered LATER is not there - the piece goes on to the next piece (a return) or is open."""
    ordered = sorted(stays, key=lambda x: (x.first, date.max if x.last is None else x.last))
    out: List[Stay] = []
    for k, s in enumerate(ordered):
        left = _leave_moment(s)
        if left is not None and left > moment:
            gone = None if k + 1 >= len(ordered) else max(s.last, ordered[k + 1].first - timedelta(days=1))
            out.append(replace(s, last=gone, left_at=None))
        else:
            out.append(s)
    return tuple(out)


def _worlds(inp: LedgerInput, segments: Sequence[Segment], recalcs: Sequence[RecalcLine], gen: "_Gen", total: int) -> List[_World]:
    """Б7.7 / R4 / Б11.8: the worlds of the account in the order of time: the one with the facts that have no stamp, then one after each moment a pause was entered, edited or taken off by a leaving, a leaving closed
    the stay, or a cancel of a lesson became known; the last is the account as it is (``segments``, ``recalcs``).  THE WORLD KNOWN AT ``T`` = the facts as they are now WITHOUT the events of truncation entered after ``T``
    (a pause, an edit of a pause, a cancel of a lesson, a leaving).  Only the generation of the periods (and of the deductions) is repeated (no credit is laid), the periods once per set of known facts: an account
    without a stamped fact has one world."""
    cancel_moments = {m for m in (cancel_entered(inp.recalc_versions, c) for c in inp.centre_cancels) if m != datetime.min}
    leave_moments = {m for m in (_leave_moment(s) for s in inp.stays) if m is not None}
    pauses_at = _pause_worlds(inp.pauses, inp.past_pauses)
    history = (*inp.pauses, *inp.past_pauses)
    moments = sorted({m for p in history for m, _, _ in (*p.forms, *p.cuts)} | {p.voided_at for p in inp.past_pauses if p.voided_at is not None} | cancel_moments | leave_moments)
    if not moments:
        return [_World(datetime.min, _slots_of(segments, recalcs))]
    known: Dict[datetime, Tuple[Tuple[Pause, ...], Tuple[Stay, ...]]] = {}

    def facts_at(moment: datetime) -> Tuple[Tuple[Pause, ...], Tuple[Stay, ...]]:
        if moment not in known:
            known[moment] = (pauses_at(moment), _stays_known_at(inp.stays, moment))
        return known[moment]

    now = facts_at(PROBE_MOMENT)
    sets = {facts_at(m) for m in [datetime.min, *moments]}

    def tape(facts: tuple, tape_total: int) -> Tuple[Sequence[Segment], "_Gen"]:
        b = _build_segments(replace(inp, pauses=facts[0], stays=facts[1]), tape_total, set(), gen.waiting)
        return b.segments, b.gen

    # Б7.10: the tape of a world is the LOOKUP of «what is the place of this period in that world», so it must not be as long as the credits happen to need (the replay would then depend on a payment entered LATER:
    # the second period of the world after a pause is missing on the tape of a forgiveness alone, and what lay on it would be cut).  Every world is generated again for the sum that reaches the end of the
    # LONGEST first tape counted at the NOMINAL price (a period never costs more than that): a period that exists in an older world is then on the tape of a later one; not there = it does not exist (the stay ended).
    first = {f: (segments, gen) if f == now else tape(f, total) for f in sets}
    reach = max(sum(s.nominal for s in segs) for segs, _ in first.values())
    built = {f: tape(f, reach) for f in sets}

    def known_at(moment: datetime) -> Dict[tuple, Tuple[date, int, Optional[datetime]]]:
        world_segments, world_gen = built[facts_at(moment)]
        cancels = tuple(c for c in inp.centre_cancels if cancel_entered(inp.recalc_versions, c) <= moment)
        return _slots_of(world_segments, _recalc_lines(replace(inp, centre_cancels=cancels), world_gen, world_segments))

    return [_World(m, known_at(m)) for m in [datetime.min, *moments]]


@dataclass(frozen=True)
class _Place:
    """A period of an older world, for the tying: its place (``slot``) is all the tying needs."""

    id: tuple


def _slot_at(worlds: Sequence[_World], slot: tuple, moment: datetime) -> Optional[Tuple[date, int, Optional[datetime]]]:
    """``(first charged day, room, the moment the place began)`` of the period in the world known at ``moment``; ``None`` = the period was not there."""
    known = worlds[0]
    for w in worlds:
        if w.moment > moment:
            break
        known = w
    return known.periods.get(slot)


def _was_going(worlds: Sequence[_World], slot: tuple, c: Credit) -> bool:
    """R1 in the world known at the moment of ``c``: had the period begun by the day ``c`` was entered?  A period that was not there then had not."""
    if slot == OPENING_SLOT:
        return True                                    # the opening debt is old by its nature (А7.7)
    known = _slot_at(worlds, slot, entered_at(c))
    if known is None:
        return False
    if known[2] is not None and c.created_at != datetime.min:
        return known[2] <= entered_at(c)               # «Новые уроки»: by MOMENTS - a forgiveness entered on the day of the decision BEFORE it does not lie on the piece (the first lesson of the piece is no measure: it comes later)
    return known[0] <= entered_day(c)


def _may_lie(worlds: Sequence[_World]) -> Callable[[Credit, Segment], bool]:
    """Б7.7 п. 1 (R1 in the world known at the moment): a forgiveness lies on a period only if the period had begun by the day the forgiveness was entered IN THE WORLD KNOWN AT THAT MOMENT (a pause
    entered later cannot make it «not begun» afterwards) AND has begun today (a period that has not begun charges nothing: what lay on it would be an advance made of forgiveness).  What it cannot
    be tied to burns and does not hold the line.  The debt of the opening balance is old by its nature (А7.7): always.  A package is a period like the others: its place is its number (Б7.8 п. 2)."""
    def may(c: Credit, s: Segment) -> bool:
        if c.kind != WRITEOFF or s.kind == "opening":
            return True
        return s.begun and _was_going(worlds, s.slot, c)
    return may


def _tie(segments: Sequence, credits: Sequence[Credit], amounts: Dict[str, int], capacity: Callable, may: Callable):
    """Б7.5: THE tying - a greedy line in the order of the credits; ``capacity(period)`` is the room of a period; ``may(credit, period)`` says where a credit may lie (R1: a forgiveness SKIPS a
    period it cannot lie on; what it cannot be tied to burns and does not hold the line).  Returns ``(period id -> [(credit, part)], credit id -> tied sum)``."""
    tied: Dict[str, List[Tuple[Credit, int]]] = {s.id: [] for s in segments}
    tied_total: Dict[str, int] = {c.id: 0 for c in credits}
    filled: Dict[str, int] = {s.id: 0 for s in segments}
    for c in credits:
        rest = amounts[c.id]
        for s in segments:
            if rest <= 0:
                break
            if not may(c, s):
                continue
            part = min(rest, max(0, capacity(s) - filled[s.id]))
            if part:
                tied[s.id].append((c, part))
                filled[s.id] += part
                tied_total[c.id] += part
                rest -= part
    return tied, tied_total


def _alive_forgiveness(worlds: Sequence[_World], credits: Sequence[Credit], net: Dict[str, int]) -> Dict[str, int]:
    """Б7.5 / Б7.7: the part of every forgiveness that is still ALIVE after the pauses, found by REPLAYING the moments the pauses were entered, each in its own worlds.  At the moment ``T`` (the
    world ``before`` it and the world ``after`` it): the credits entered BEFORE ``T`` are tied on the periods of the world ``before`` with the room those periods had (a forgiveness only where its period
    had begun in the world known at ITS moment); what lies above the room of the same period in the world ``after`` (a month that fell wholly into a pause has no room: 0) is cut off the forgivenesses of
    that period, the last one first (money first - А6.1); the money is not touched here.  It depends only on the credits entered before a pause and on the pauses: a payment or a forgiveness entered
    later never changes it; a pause that was taken off is not among the facts, so the forgiveness comes back (С5)."""
    alive = {c.id: net[c.id] for c in credits}
    for before_world, after_world in zip(worlds, worlds[1:]):
        before = [c for c in credits if entered_at(c) < after_world.moment]
        if not any(c.kind == WRITEOFF and alive[c.id] > 0 for c in before):
            continue
        old, new = before_world.periods, after_world.periods
        slots = [_Place(slot) for slot in old]
        amounts = {c.id: (alive[c.id] if c.kind == WRITEOFF else net[c.id]) for c in before}
        tied, _ = _tie(slots, before, amounts, lambda p: old[p.id][1], lambda c, p: c.kind != WRITEOFF or _was_going(worlds, p.id, c))
        for p in slots:
            over = sum(a for _, a in tied[p.id]) - new.get(p.id, (None, 0))[1]
            for c, a in reversed(tied[p.id]):
                if over <= 0:
                    break
                if c.kind == WRITEOFF:
                    cut = min(a, over)
                    alive[c.id] -= cut
                    over -= cut
    return alive


def _place_credits(segments: Sequence[Segment], credits: Sequence[Credit], net: Dict[str, int], recalcs: Sequence[RecalcLine], worlds: Sequence[_World]) -> _Placed:
    """PAY-TAILS А6.1-А6.2, Б7.7, Б11.8.  1) Every credit (payment, transfer in, forgiveness) is tied to a period by its ORDER ``(on, created_at, id)`` on ONE line: the place of a period is what it is CHARGED minus the
    deductions for the lessons the centre cancelled (``_line_room``; a pause and a leaving have already cut the charge); a forgiveness goes by its ALIVE sum (``_alive_forgiveness``: what the events of truncation - a pause, a
    leaving - entered after it cut off) and only on a period that had begun in the world known at the moment it was entered and has begun today (``_may_lie``): «which period is this credit for» never depends on what
    happened to the stay afterwards.  2) What is tied to a period never exceeds its place, so inside a period there is nothing to choose: the money, the deductions and the forgiveness tied to it are laid on it as they
    are (a forgiveness never covers a charge money has already paid - the money and the forgiveness together fill the place and no more); what no period holds - a forgiveness that found no place - is thrown away, it is
    not an advance, not a refund, not a payment of another period.  3) The money that no period holds is the advance (``leftover``, oldest first)."""
    may = _may_lie(worlds)
    alive = _alive_forgiveness(worlds, credits, net)
    amounts = {c.id: (alive[c.id] if c.kind == WRITEOFF else net[c.id]) for c in credits}
    tied, tied_total = _tie(segments, credits, amounts, _line_room(recalcs), may)
    out = _Placed(money={s.id: 0 for s in segments}, forgiven={s.id: 0 for s in segments}, recalculated={s.id: 0 for s in segments})
    by_segment: Dict[str, List[RecalcLine]] = {}
    for line in recalcs:
        by_segment.setdefault(line.segment_id, []).append(line)

    def put(seg_id: str, credit_id: str, amount: int) -> None:
        out.parts[(seg_id, credit_id)] = out.parts.get((seg_id, credit_id), 0) + amount

    for s in segments:
        for c, a in tied[s.id]:
            if c.kind != WRITEOFF:
                put(s.id, c.id, a)
                out.money[s.id] += a
        for line in by_segment.get(s.id, ()):
            put(s.id, line.id, line.amount)
            out.recalculated[s.id] += line.amount
        for c, a in tied[s.id]:
            if c.kind == WRITEOFF:
                put(s.id, c.id, a)
                out.forgiven[s.id] += a
                out.used_by[c.id] = out.used_by.get(c.id, 0) + a
    out.leftover = [(c.id, net[c.id] - tied_total[c.id]) for c in credits if c.kind != WRITEOFF and net[c.id] - tied_total[c.id] > 0]      # money beyond the last period (the horizon holds as many periods as the credits need: normally nothing)
    return out


def run_ledger(inp: LedgerInput) -> Ledger:
    """The account.  The recalculation is a credit too, so the future periods are generated for the money PLUS the deductions (a second pass, only when
    there is a deduction): otherwise the credit that settles beyond the running period would not find its period (``suggested_amount`` of the next one)."""
    ledger = _run(inp, False)
    if not _is_paused(_merge_pauses(inp.pauses), inp.today):
        return ledger
    waiting = _run(inp, True)          # MONEY-ISSUED Д-1.1: today is a day of a pause: the account of waiting decides ``free`` / ``refundable`` / ``owed`` / ``held_from`` ONLY (every other field is the ordinary account)
    return replace(ledger, refundable=waiting.refundable, free=waiting.free, owed=waiting.owed, held_from=waiting.held_from, held_to=waiting.held_to, held_on=waiting.held_on,
                   kept_lessons=waiting.kept_lessons, kept_from=waiting.kept_from, kept_to=waiting.kept_to)


def _kept_of(held: Sequence[Segment], recalcs: Sequence[RecalcLine]) -> Tuple[Optional[int], Optional[date], Optional[date]]:
    """MONEY-ISSUED Д-2б 2.12: the lessons of the periods a pause holds back (the lessons of their billable days, the share by lessons counts its own) less the lessons the centre cancelled with a deduction, and the first / last of them.
    ``(None, None, None)``: nothing is held, or a held period has no lessons to count (no schedule), or all of them are cancelled - the words then say the day the period begins (``held_on``)."""
    if not held:
        return None, None, None
    days: List[date] = []
    for seg in held:
        dates = seg.units if seg.units is not None else seg.lesson_dates
        if not dates:
            return None, None, None
        cut = {line.day for line in recalcs if line.segment_id == seg.id}
        days.extend(d for d in dates if d not in cut)
    return (len(days), min(days), max(days)) if days else (None, None, None)


def _run(inp: LedgerInput, waiting: bool) -> Ledger:
    ledger = _run_ledger(inp, 0, waiting)
    return _run_ledger(inp, ledger.recalculated, waiting) if ledger.recalculated else ledger


@dataclass
class _Built:
    """The periods of ONE world: the generation of the segments for the facts it is given (the facts as they are now, or as they were known at a moment - see ``_worlds``)."""

    segments: List[Segment]
    gen: "_Gen"
    opening: Optional[Opening]
    runs: List[Tuple[date, Optional[date]]]
    pause_days: List[Tuple[date, date]]
    gaps: List[Tuple[date, date]]
    windows: list
    cur_index: Optional[int]
    cal_windows: list
    les_windows: list
    lesson_costs_all: List[int]
    package_regime: Optional[Regime]
    held_all: List[CountedLesson]
    lesson_priced: List[bool]
    lesson_owner: List[Optional[str]]
    first_billable: Optional[date]
    own_first: Optional[date] = None


def _build_segments(inp: LedgerInput, total: int, flags: set, waiting: bool = False) -> _Built:
    """The segments of the account (no credit is laid yet); ``total`` = the sum of the credits that the future periods are generated for."""
    today = inp.today
    opening, floor, runs, pause_days, spans_of_stay, gaps, own, asked = _pieces_of(inp)
    gen = _Gen(inp, total, flags, waiting)
    gen.edges = _edges_of(inp.stays, runs, floor)
    windows = regime_windows(inp.regimes)
    deferred = any(w[0].defer for w in windows[1:])
    priced_days = _priced_lessons(inp) if deferred else []
    bounds = [_window_bounds(_window_starts(windows, first, priced_days, pause_days, _fresh_stay_check(inp.stays, first)) if deferred else [w[1] for w in windows])
              for first, _ in spans_of_stay]
    # the piece that tells which version is in force today (the one that holds today, else the last before it)
    ref = next((i for i, (f, l) in enumerate(spans_of_stay) if f <= today and (l is None or l >= today)), None)
    if ref is None:
        before = [i for i, (f, _) in enumerate(spans_of_stay) if f <= today]
        ref = before[-1] if before else (0 if spans_of_stay else None)
    tail = len(windows) - 1
    cur_index = None
    if ref is not None:
        started = [i for i, (lo, _) in enumerate(bounds[ref]) if lo <= today]
        cur_index = started[-1] if started else 0
        if windows[-1][0].defer and bounds[ref][-1][0] > today:
            tail = cur_index

    segments: List[Segment] = []
    if opening is not None and opening.debt_amount and opening.debt_on:
        segments.append(Segment(
            id="seg:opening", kind="opening", period_start=opening.debt_on, period_end=opening.debt_on, days=(), price=NO_PRICE,
            amount=int(opening.debt_amount), basis="opening", nominal_days=0, lessons_in_part=None, lessons_in_period=None,
            begun=True, ended=opening.debt_on < today, slot=OPENING_SLOT))
    cal_windows: List[Tuple[date, Optional[date]]] = []
    les_windows: List[Tuple[date, Optional[date]]] = []
    lesson_costs_all: List[int] = []
    package_regime: Optional[Regime] = None
    held_all: List[CountedLesson] = []
    lesson_priced: List[bool] = []     # per held lesson: a price was in force that day
    lesson_owner: List[Optional[str]] = []
    first_billable: Optional[date] = None

    for index, (regime, wlo, whi) in enumerate(windows):
        last_window = index == tail
        intervals: List[Tuple[date, Optional[date]]] = []      # the charged pieces (the pauses cut out)
        span_ivs: List[Tuple[date, Optional[date]]] = []       # the same stay with the pauses still inside (payment-date chains)
        leavings: List[bool] = []                              # per ``span_ivs`` entry: the piece ends where the STAY ended (a leaving, a transfer), not where a version of the settings ended it
        spans_here: List[Tuple[date, Optional[date]]] = []
        for (first, last), bnd in zip(spans_of_stay, bounds):
            wlo_p, whi_p = bnd[index]
            if wlo_p == date.max:
                continue
            lo = max(first, wlo_p)
            hi = last if whi_p is None else (whi_p if last is None else min(last, whi_p))
            if whi_p is None or wlo_p <= whi_p:
                spans_here.append((wlo_p, whi_p))
            if hi is not None and lo > hi:
                continue
            span_ivs.append((lo, hi))
            leavings.append(hi is not None and hi == last)
            intervals.extend(_subtract_pauses(lo, hi, pause_days))
        if not spans_of_stay:
            spans_here = [(wlo, whi)]
        elif deferred or intervals:
            # a day is looked up in the version of ITS piece: the span is clipped to the pieces it holds (pieces are apart in time,
            # and a deferred version may begin earlier for a later piece than the old one ends for an earlier piece)
            spans_here = list(intervals)
        spans_here = sorted(set(spans_here), key=lambda x: (x[0], x[1] or date.max))
        if regime.mode == LESSONS:
            les_windows.extend(x for x in spans_here if x not in les_windows)
            window_lessons = [c for c in inp.counted_lessons if any(lo <= c.day and (hi is None or c.day <= hi) for lo, hi in intervals)]
            window_lessons.sort(key=lambda c: c.day)
            if intervals:
                first_billable = min(first_billable or date.max, min(lo for lo, _ in intervals))
            so_far = sum(s.amount for s in segments)
            segs, costs, priced_flags, owners = gen.packages(regime, window_lessons, last_window, so_far)
            lesson_priced.extend(priced_flags)
            lesson_owner.extend(owners)
            segments.extend(segs)
            held_all.extend(window_lessons)
            lesson_costs_all.extend(costs)
            package_regime = regime
            continue
        cal_windows.extend(x for x in spans_here if x not in cal_windows)
        if not intervals:
            continue
        first_billable = min(first_billable or date.max, min(lo for lo, _ in intervals))
        so_far = sum(s.amount for s in segments)
        if regime.anchor == ps.FIXED_DAY:
            segments.extend(gen.fixed_day_cells(regime, intervals, so_far, span_ivs))
        else:
            for (lo, hi), leaving in zip(span_ivs, leavings):
                so_far = sum(s.amount for s in segments)
                segments.extend(gen.payment_date_chain(_first_unpaused(pause_days, lo), hi, so_far, pause_days, piece=lo, leaving=leaving))

    if own:      # ALGO-103: the day a piece was moved to -> its own first day (the forgiveness and the question of the opening read it)
        segments = [replace(x, came=max(own[x.days[0]], x.period_start) if x.by_cell else own[x.days[0]]) if x.kind == "period" and x.days and x.days[0] in own else x for x in segments]
    segments.extend(gen.series_pieces(segments))        # LEDGER-FREEZE В2: «Новые уроки» of the periods, in the same book
    segments.sort(key=lambda s: (s.kind != "opening", (s.days[0] if s.days else s.period_start), s.period_start, s.id))
    return _Built(segments, gen, opening, runs, pause_days, gaps, windows, cur_index, cal_windows, les_windows, lesson_costs_all, package_regime, held_all, lesson_priced, lesson_owner, first_billable, min([*own.values(), *asked], default=None))


def _run_ledger(inp: LedgerInput, horizon_extra: int, waiting: bool = False) -> Ledger:
    today = inp.today
    flags: set = set()
    credits = sorted(inp.credits, key=_credit_key)
    net, refunded_from, transferred_from, exceeds = apply_outflows(credits, inp.outflows)
    if exceeds:
        flags.add(F_OUTFLOW_EXCEEDS)
    total_credit = sum(net.values())
    horizon = total_credit + horizon_extra
    built = _build_segments(inp, horizon, flags, waiting)
    segments, gen, opening, runs, pause_days, gaps, windows, cur_index = built.segments, built.gen, built.opening, built.runs, built.pause_days, built.gaps, built.windows, built.cur_index
    cal_windows, les_windows, lesson_costs_all, package_regime = built.cal_windows, built.les_windows, built.lesson_costs_all, built.package_regime
    held_all, lesson_priced, lesson_owner, first_billable = built.held_all, built.lesson_priced, built.lesson_owner, built.first_billable

    # ---- PAY-F: the recalculation for the lessons the centre cancelled is one more credit (derived here, never stored): it belongs to ITS period
    recalcs = _recalc_lines(inp, gen, segments)
    stored = credits
    if recalcs:
        credits = sorted([*credits, *(line.credit() for line in recalcs)], key=_credit_key)
        net, refunded_from, transferred_from, _ = apply_outflows(credits, inp.outflows)
        total_credit = sum(net.values())

    # ---- where the credits went (PAY-TAILS: tied to the PLACES of the periods, money before forgiveness inside a period)
    # Б11.5: the worlds are needed by the forgiveness ONLY (``_may_lie`` says yes to every other credit, ``_alive_forgiveness`` skips a moment without a forgiveness before it): an account without one is one world
    worlds = _worlds(inp, segments, recalcs, gen, horizon) if any(c.kind == WRITEOFF for c in stored) else [_World(datetime.min, _slots_of(segments, recalcs))]
    placed = _place_credits(segments, stored, net, recalcs, worlds)
    # package costs per segment (for coverage)
    cost_cursor = 0
    seg_costs: Dict[str, List[int]] = {}
    for s in segments:
        if s.kind == "package":
            seg_costs[s.id] = lesson_costs_all[cost_cursor : cost_cursor + len(s.days)]
            cost_cursor += len(s.days)
    kind_of = {c.id: c.kind for c in credits}
    final: List[Segment] = []
    for s in segments:
        money, forgiven, recalculated = placed.money[s.id], placed.forgiven[s.id], placed.recalculated[s.id]
        vol = money + forgiven + recalculated
        covered = _cover(s, vol, seg_costs.get(s.id))
        partial = 0
        if covered < len(s.cells) and s.amount and not s.unpriced:
            if s.kind == "package":
                partial = vol - sum(seg_costs[s.id][:covered])
            else:
                partial = vol - (covered * s.amount) // len(s.cells)
        final.append(replace(s, money=money, forgiven=forgiven, recalculated=recalculated, covered_days=covered, partial_credit=partial))
    segments = final
    segments_used = sum(s.money + s.forgiven + s.recalculated for s in segments)

    # ---- allocations
    allocations: List[Allocation] = []
    running: Dict[str, int] = {s.id: 0 for s in segments}
    # PAY-TAILS Б11.51 С1': «what is still unpaid of the period right after this piece» is the PLACE of the period (the charge minus ALL its deductions, the future ones too: the account counts them the day the period begins) minus what lay into it so far from money and forgiveness; the deductions are credits with the date of the lesson, so the order of the pieces must not take them into the count
    deduction_ids = {line.id for line in recalcs}
    laid: Dict[str, int] = {s.id: 0 for s in segments}
    prefix_all = _prefix(lesson_costs_all)
    held_count = sum(len(s.days) for s in segments if s.kind == "package")
    base_offset = 0  # what the calendar charges before the first package absorb
    for s in segments:
        if s.kind == "package":
            break
        base_offset += s.amount
    left_of: Dict[str, int] = {}
    for credit_id, amount in placed.leftover:
        left_of[credit_id] = left_of.get(credit_id, 0) + amount
    line_pointer = segments_used
    for c in credits:
        for s in segments:
            part = placed.parts.get((s.id, c.id), 0)
            if not part:
                continue
            # lessons that cost nothing (a price of a few sum per package) are covered by the first piece
            before = _cover(s, running[s.id], seg_costs.get(s.id)) if running[s.id] else 0
            running[s.id] += part
            if c.id not in deduction_ids:
                laid[s.id] += part
            after = _cover(s, running[s.id], seg_costs.get(s.id))
            on = c.on
            if s.kind == "opening":
                bucket = PAST_DEBT
            elif s.kind == "package":
                bucket = PAST_DEBT if (s.complete_package and s.period_end <= on) else (
                    CURRENT if s.period_start <= on else ADVANCE)
            else:
                bucket = PAST_DEBT if s.period_end < on else (CURRENT if s.period_start <= on else ADVANCE)
            remaining_after = max(0, s.amount - s.recalculated - laid[s.id])
            closes = remaining_after == 0
            allocations.append(Allocation(
                credit_id=c.id, segment_id=s.id, amount=part, days=after - before, bucket=bucket, closes=closes,
                price=s.price.amount,
                label=(tx.opening_label(s.period_start, closes) if s.kind == "opening" else
                       tx.series_label(s.days, closes) if s.kind == "series" else
                       tx.allocation_label(bucket=bucket, closes=closes, start=s.period_start, end=s.period_end,
                                           package_no=s.package_no)),
                period_start=s.period_start, period_end=s.period_end,
                remaining_after=remaining_after))
        left = left_of.get(c.id, 0)
        if left > 0:        # money only: a forgiveness that no charge needed is thrown away (it has no allocation into the advance)
            extra = 0
            if prefix_all:  # lessons: how many more (not yet held) lessons this leftover pays for
                extra = max(0, bisect_right(prefix_all, line_pointer + left - base_offset) - held_count) - \
                    max(0, bisect_right(prefix_all, line_pointer - base_offset) - held_count)
            line_pointer += left
            label = tx.advance_label_lessons() if prefix_all else "Аванс на периоды, которые ещё не начались"
            allocations.append(Allocation(
                credit_id=c.id, segment_id=ADVANCE_SEGMENT, amount=left, days=extra, bucket=ADVANCE, closes=False,
                price=None, label=label, period_start=c.on, period_end=c.on))
    if recalcs:     # a recalculation is not a payment: it keeps its place on the money line but has no allocation of its own
        derived = {line.id for line in recalcs}
        allocations = [a for a in allocations if a.credit_id not in derived]

    # ---- totals
    begun = [s for s in segments if s.begun]
    charged = sum(s.amount for s in begun)
    paid = sum(c.amount for c in credits if c.kind == PAYMENT)
    transferred_in = sum(c.amount for c in credits if c.kind == TRANSFER_IN)
    written_off = sum(s.forgiven for s in segments if s.begun)            # the USED forgiveness (only on the periods that have begun: Б7.7 п. 1)
    written_off_granted = sum(c.amount for c in credits if c.kind == WRITEOFF)
    recalculated = sum(line.amount for line in recalcs)
    refunded = sum(o.amount for o in inp.outflows if o.kind == REFUND)
    transferred_out = sum(o.amount for o in inp.outflows if o.kind == TRANSFER_OUT)
    money_net = sum(v for k, v in net.items() if kind_of[k] not in NOT_CASH)
    covering = money_net + recalculated + written_off            # what covers the charges: money, deductions, the forgiveness that was USED
    debt = max(0, charged - covering)
    advance = max(0, covering - charged)
    free = covering - charged          # MONEY-ISSUED Д-1.1: with the sign; in the account of waiting the periods held by a pause are in ``charged``, so «можно вернуть» is the plus and «ожидаемый долг» the minus
    held_from = min((s.nominal_first for s in begun if s.nominal_first is not None and s.days and s.days[0] > today), default=None)
    held_to = max((s.period_end for s in begun if s.nominal_first is not None and s.days and s.days[0] > today), default=None)
    held_on = min((s.days[0] for s in begun if s.nominal_first is not None and s.days and s.days[0] > today), default=None)
    held = [s for s in begun if s.nominal_first is not None and s.days and s.days[0] > today]
    kept_lessons, kept_from, kept_to = _kept_of(held, recalcs)
    refundable = max(0, free)          # Р4: an advance is money only (an advance never exceeds the money: ``F_ADVANCE_EXCEEDS_MONEY``)
    if advance > money_net:
        flags.add(F_ADVANCE_EXCEEDS_MONEY)
    past_debt = min(sum(s.unpaid for s in begun if s.ended), debt)
    current_due = debt - past_debt

    # ---- coverage prefix ("paid until" of the opening balance is where it starts; an unpaid opening debt stops it)
    through: Optional[date] = opening.paid_until if opening is not None else None
    for s in segments:
        if s.unpriced or s.kind == "series":        # LEDGER-FREEZE В2.3: «Новые уроки» never moves «оплачено до» (the days are closed by the period): it only decides the debt and the balance
            continue
        if s.kind == "opening":
            if s.unpaid > 0:
                break
            continue
        if s.covered_days >= len(s.cells):
            if s.days:
                through = s.days[-1]
            continue
        through = s.covered_end(s.covered_days) if s.covered_days > 0 else (
            through if through is not None else s.days[0] - timedelta(days=1))
        break
    # only the continuous prefix counts for the total
    covered_prefix = 0
    for s in segments:
        if s.unpriced or s.kind == "series":
            continue
        if s.kind == "opening":
            if s.unpaid > 0:
                break
            continue
        covered_prefix += s.covered_days
        if s.covered_days < len(s.cells):
            break

    # ---- partial credit (the first segment that is not paid in full)
    partial_credit = 0
    if not prefix_all:
        for s in segments:
            if s.unpriced or s.kind in ("opening", "series"):
                continue
            if s.covered_days < len(s.cells):
                partial_credit = s.partial_credit
                break

    # ---- the lessons view
    current_regime = windows[cur_index][0] if cur_index is not None else regime_at(inp.regimes, today)
    mode = current_regime.mode
    lessons_view: Optional[LessonsView] = None
    held_lessons = held_all
    if mode == LESSONS or les_windows:
        available = covering - base_offset
        covered_lessons = bisect_right(prefix_all, available) if available >= 0 else 0
        used = sum(lesson_priced)          # lessons held under a price (the others are neither charged nor paid)
        if mode == LESSONS:
            partial_credit = max(0, available - (prefix_all[covered_lessons - 1] if covered_lessons else 0))
        flags_paid, seen = [], 0
        for ok in lesson_priced:
            flags_paid.append(ok and seen < covered_lessons)
            seen += ok
        flags_paid = tuple(flags_paid)
        lessons_view = LessonsView(
            package_size=(package_regime.package_size if package_regime else current_regime.package_size),
            covered=covered_lessons, used=used, left=max(0, covered_lessons - used),
            unpaid=max(0, used - covered_lessons), paid_flags=flags_paid)

    # ---- status
    real_pauses = _merge_pauses(inp.pauses)                    # B5: the gap of a bridged return is not a pause the student asked for
    has_event = bool(inp.credits) or opening is not None or bool(real_pauses)
    open_now = any(last is None or last >= today for _, last in runs)
    price_today = inp.price_at(today).amount
    paused_until = next((last for first, last in real_pauses if first <= today <= last), None) if open_now else None
    owed_since = None
    open_debt = next((s for s in segments if s.kind == "opening" and s.unpaid > 0), None)
    if open_debt is not None:
        owed_since = open_debt.period_start
    # m2: a student whose price is 0 stays FREE whatever pauses / openings he has - only money that was really paid (or moved in) changes that
    status = _status(inp, mode, has_event, open_now, through, lessons_view, price_today, paused_until, owed_since, pause_days,
                     has_money=bool(inp.credits))

    # ---- statement
    events: List[StatementEvent] = []
    for s in begun:
        if s.amount:
            events.append(StatementEvent(day=s.days[0] if s.days else s.period_start, rank=0,
                                         kind="opening_debt" if s.kind == "opening" else "charge", ref_id=s.id, debit=s.amount))
    if opening is not None and opening.paid_until:
        shown = min(today, max(min((r[0] for r in runs), default=today), inp.accounting_start))
        events.append(StatementEvent(day=shown, rank=0, kind="opening_paid_until", ref_id="opening:paid_until"))
    for first, last in real_pauses:
        events.append(StatementEvent(day=first, rank=4, kind="pause", ref_id=f"pause:{first.isoformat()}:{last.isoformat()}"))
    for first, last in gaps:       # R3 money R-6: the days he was out of the group inside a charged period make that period LONGER - the statement says so (a month of 32 days looks like a mistake)
        n = sum(1 for k in range((last - first).days + 1) if not _is_paused(real_pauses, first + timedelta(days=k)))
        if n:
            events.append(StatementEvent(day=first, rank=4, kind="pause", ref_id=f"gap:{first.isoformat()}:{last.isoformat()}:{n}"))
    entered: Dict[Tuple[bool, str], datetime] = {}       # (is an outflow, id) -> when it was entered; a derived credit (the recalculation) has datetime.min
    for c in credits:
        rank = 2 if c.kind == WRITEOFF else 1
        events.append(StatementEvent(day=c.on, rank=rank, kind=c.kind, ref_id=c.id, credit=placed.used_by.get(c.id, 0) if c.kind == WRITEOFF else c.amount))
        entered[(False, c.id)] = c.created_at
    for o in inp.outflows:
        events.append(StatementEvent(day=o.on, rank=3, kind=o.kind, ref_id=o.id, outflow=o.amount))
        entered[(True, o.id)] = o.created_at

    def order(e: StatementEvent):
        """One day: the charges and the opening first, then ALL the money lines in the order they were entered (so a balance after a line is a balance the student
        really had - Money-2 rule 142.5), then the pauses.  Equal moments: the old rank, then the id.  The recalculation has no moment (datetime.min): it stands
        right after the charges of its day."""
        if e.rank == 0:
            return (e.day, 0, datetime.min, 0, e.ref_id)
        if e.rank == 4:
            return (e.day, 2, datetime.min, 0, e.ref_id)
        return (e.day, 1, entered[(e.rank == 3, e.ref_id)], e.rank, e.ref_id)

    events.sort(key=order)
    bal = 0
    stmt: List[StatementEvent] = []
    for e in events:
        bal += e.credit - e.debit - e.outflow
        stmt.append(replace(e, balance_after=bal))

    covered_by, forgiven_in_last, cover_partial, cover_ahead = _cover_words(segments, opening, mode)
    ledger = Ledger(
        mode=mode, segments=tuple(segments), allocations=tuple(allocations), net_money=net,
        refunded_from=refunded_from, transferred_from=transferred_from, charged=charged, paid=paid, transferred_in=transferred_in, written_off=written_off,
        written_off_granted=written_off_granted, forgiven_used_by=dict(placed.used_by), refunded=refunded, transferred_out=transferred_out, debt=debt, past_debt=past_debt, current_due=current_due,
        advance=advance, refundable=refundable, free=free, owed=max(0, -free), held_from=held_from, held_to=held_to, held_on=held_on, kept_lessons=kept_lessons, kept_from=kept_from, kept_to=kept_to, partial_credit=partial_credit, covered_through=through,
        covered_days_total=covered_prefix, first_billable=first_billable, unpriced_from=gen.unpriced_from,
        status=status, lessons=lessons_view, statement=tuple(stmt), flags=tuple(sorted(flags)),
        counted=tuple(held_lessons), calendar_windows=tuple(cal_windows), lessons_windows=tuple(les_windows),
        lesson_owner=tuple(lesson_owner), package_costs={sid: tuple(c) for sid, c in seg_costs.items()},
        pauses=tuple(pause_days), opening=opening, recalcs=tuple(recalcs), recalculated=recalculated,
        real_pauses=tuple(real_pauses), open_now=open_now, covered_by=covered_by, forgiven_in_last=forgiven_in_last, cover_partial=cover_partial, cover_ahead=cover_ahead, own_first=built.own_first)
    return ledger


def _cover_words(segments: Sequence[Segment], opening: Optional[Opening], mode: str) -> Tuple[Optional[str], int, Optional[Tuple[int, int, int]], Optional[Tuple[Optional[date], int]]]:
    """PAY-TAILS Б5.4: ``(covered_by, forgiven_in_last, cover_partial, cover_ahead)`` of an account - read from the same prefix of covered periods as ``covered_through``.  The last covered period is the one that holds the
    date of the coverage (a period with no covered days is not it: the one before is).  Money (a payment, a transfer in) beats the forgiveness, the forgiveness beats a recalculation; the days of an opening balance with no
    covered period are ``opening``.  A date INSIDE a period that has begun (it is covered only in part) comes with ``cover_partial`` so that no text names that day.  A date inside a period that has NOT begun (Б6.4: ``420 000``
    paid and ``98 000`` ahead of the next period) comes with ``cover_ahead = (border, paid ahead)``: the words name the last day of the last period covered in full and the sum ahead, because on the first day of the next
    period the screen would ask for the rest «до» a day counted from that first day.  Nothing here changes a sum, a day or a status."""
    if mode == LESSONS:
        return None, 0, None, None
    last: Optional[Segment] = None
    partial: Optional[Tuple[int, int, int]] = None
    ahead: Optional[Tuple[Optional[date], int]] = None
    for s in segments:
        if s.unpriced or s.kind == "series":
            continue
        if s.kind == "opening":
            if s.unpaid > 0:
                break
            continue
        if s.covered_days >= len(s.cells):
            if s.days:
                last = s
            continue
        if s.covered_days > 0:
            if s.begun:         # a period that has BEGUN and is paid in part has a remainder to pay: its words are sums; days paid ahead of a period that has not begun are days
                last = s
                partial = (s.money, s.forgiven, s.amount)
            else:
                border = last.days[-1] if last is not None and last.days else (opening.paid_until if opening is not None else None)
                ahead = (border, s.money + s.forgiven)
                last = last or s
        break
    if last is None:
        return ("opening" if opening is not None and opening.paid_until is not None else None), 0, None, None
    if last.money > 0:
        return "money", last.forgiven, partial, ahead
    if last.forgiven > 0:
        return "forgiven", 0, partial, ahead
    if last.recalculated > 0:
        return "recalc", 0, partial, ahead
    return None, 0, partial, ahead


def overdue_days(through: date, today: date, pauses: Sequence[Tuple[date, date]]) -> int:
    """m1: the days after ``through`` up to ``today`` without the days of a pause (a pause never makes a student late: the count starts
    with the first CHARGED unpaid day)."""
    paused = sum((min(last, today) - max(first, through + timedelta(days=1))).days + 1
                 for first, last in pauses if last > through and first <= today)
    return max(1, (today - through).days - paused)


def _status(inp: LedgerInput, mode: str, has_event: bool, open_now: bool, through: Optional[date],
            lessons: Optional[LessonsView], price_today: Optional[int], paused_until: Optional[date] = None,
            owed_since: Optional[date] = None, pauses: Sequence[Tuple[date, date]] = (), has_money: Optional[bool] = None) -> ps.StatusResult:
    today = inp.today
    if price_today == 0 and (not (has_event if has_money is None else has_money) or mode == LESSONS):
        return ps.StatusResult(status=ps.FREE, period_mode=mode)
    if not has_event or not open_now:
        return ps.StatusResult(status=ps.NONE, period_mode=mode)
    if paused_until is not None:  # the day lies inside a pause: no "days overdue", the place is kept
        return ps.StatusResult(status=ps.PAUSED, period_mode=mode, paid_until=through, paused_until=paused_until)
    if mode == LESSONS and lessons is not None:
        left = lessons.left
        status = ps.EXPIRED if left == 0 else ps.EXPIRING if left <= inp.expiring_lessons else ps.ACTIVE
        return ps.StatusResult(status=status, period_mode=LESSONS, lessons_total=lessons.covered,
                               lessons_used=lessons.used, lessons_left=left)
    if through is None:
        if owed_since is not None:  # an opening debt and nothing paid until: the student owes since that day
            return ps.StatusResult(status=ps.EXPIRED, period_mode=CALENDAR, days_overdue=max(1, (today - owed_since).days))
        return ps.StatusResult(status=ps.NONE, period_mode=mode)
    delta = (through - today).days
    if delta < 0:
        status, left = ps.EXPIRED, None
        overdue = overdue_days(through, today, pauses)
    elif delta == 0:
        status, overdue, left = ps.ENDS_TODAY, None, 0
    elif delta <= inp.expiring_days:
        status, overdue, left = ps.EXPIRING, None, delta
    else:
        status, overdue, left = ps.ACTIVE, None, delta
    return ps.StatusResult(status=status, period_mode=CALENDAR, paid_until=through, days_overdue=overdue, days_left=left)


# ================================================================================================================
# Derived views
# ================================================================================================================


def sliced_input(inp: LedgerInput, as_of: date, moment: Optional[datetime] = None) -> LedgerInput:
    """The account as it stood on ``as_of``: later credits / outflows gone, stays closed on that day.  ``moment`` (TRANSFER-PRORATION А4): the moment of the cut - ONLY the moment the stays that are cut here are closed at (the lessons of
    ``as_of`` that began before it are theirs); the records are filtered by their DAY as before.  No moment: a virtual cut is «after all the lessons of the day» (the refund limit, the forgiveness to cancel)."""
    stays = []
    for s in inp.stays:
        if s.first > as_of:
            continue
        if moment is not None and s.joined_at is not None and s.joined_at > moment:
            continue                    # a stay that was opened AFTER the moment of the cut (a return the same day) is not there yet: the account is judged as it stood at that moment
        later = moment is not None and s.left_at is not None and s.left_at > moment          # closed after the moment of the cut: at that moment it was still open
        stays.append(replace(s, last=as_of, left_at=moment) if s.last is None or s.last > as_of or later else s)         # a virtual cut has the moment it is asked for, else none (after all the records); a stay that really ended keeps its own
    return replace(
        inp, today=as_of, stays=tuple(stays),
        credits=tuple(c for c in inp.credits if c.on <= as_of), outflows=tuple(o for o in inp.outflows if o.on <= as_of),
        counted_lessons=tuple(c for c in inp.counted_lessons if c.day <= as_of),
        centre_cancels=tuple(c for c in inp.centre_cancels if c.day <= as_of),
        pauses=tuple(p for p in inp.pauses if p.first <= as_of),
        # a pause that begins after ``as_of`` charges nothing in the slice (the stay is cut), but it was KNOWN to the credits entered while it was there: the replay of the cut needs it - it is «taken off» by the cut itself
        past_pauses=(*inp.past_pauses, *(replace(p, voided_at=NO_MOMENT) for p in inp.pauses if p.first > as_of)),
    )


def refundable_at(inp: LedgerInput, as_of: date, moment: Optional[datetime] = None) -> int:
    """What can leave the account on ``as_of`` (the money a transfer takes along); ``moment``: the moment of the cut (``sliced_input``)."""
    return run_ledger(sliced_input(inp, as_of, moment)).refundable


@dataclass(frozen=True)
class RefundLimit:
    """The most that can leave the account on a day, and the later outflow that narrows it (``None``: nothing later does)."""
    amount: int
    blocked_by: Optional[Outflow] = None
    by_judge: bool = False                       # Д-2б 2.11: a DATED refund is held by the judge of its day (the free money today would allow more)
    later_payment: Optional[date] = None         # Д-2б 2.11: the first payment entered for a day AFTER the refund's day (the money the judge could not see)


def refund_limit(inp: LedgerInput, effective_on: date) -> RefundLimit:
    """Money-1 G-13 (N13) / MONEY-ISSUED Д-1.3: what a refund DATED ``effective_on`` may take - the least of three: «можно вернуть» TODAY; the JUDGE of that date (``stood_input`` - the very world the night will judge the refund in:
    the moment is ``PROBE_MOMENT``, a refund that is already written is judged at its own ``created_at``); and for every outflow made LATER (by day and moment) the judge of ITS day less its sum, not below 0 (that outflow was
    made when the account held more: this refund comes before it and must leave it its money).  ``refundable_at`` / ``sliced_input`` stay for a leaving and a transfer."""
    ordered = sorted(inp.outflows, key=_credit_key)
    earlier = [o for o in ordered if o.on <= effective_on]
    today_free = run_ledger(inp).refundable
    judge = run_ledger(stood_input(inp, effective_on, earlier, PROBE_MOMENT)).refundable
    limit = min(today_free, judge)
    blocked_by: Optional[Outflow] = None
    for i, outflow in enumerate(ordered):
        if outflow.on <= effective_on:
            continue
        room = max(0, run_ledger(stood_input(inp, outflow.on, ordered[:i], outflow.created_at)).refundable - outflow.amount)
        if room < limit:
            limit, blocked_by = room, outflow
    by_judge = blocked_by is None and judge < today_free and effective_on < inp.today
    later = min((c.on for c in inp.credits if c.kind == PAYMENT and c.on > effective_on), default=None) if by_judge else None
    return RefundLimit(limit, blocked_by, by_judge, later)


@dataclass(frozen=True)
class OverLimit:
    """An outflow and the part of it that stands above «можно вернуть» in the world of the input (DAYOFF-2А Р2-3)."""
    outflow: Outflow
    over: int


def stood_input(inp: LedgerInput, as_of: date, outflows: Sequence[Outflow], moment: Optional[datetime] = None) -> LedgerInput:
    """MONEY-ISSUED Д-1.2 (П7): the JUDGE of the day of a refund - the account of ``as_of`` with ``outflows`` (the ones made before the judged one) taken off: ``today`` is the day, the payments and the forgivenesses are those
    dated up to it, the transfers IN (like the outflows) are those that came BEFORE it by (day, moment), the lessons of a package are those held up to it; ``moment`` = the moment of the refund (``LedgerInput.as_of_moment``: a piece
    «Новые уроки» decided after it is not there).  Everything else is as it is KNOWN NOW: the pauses, the cancellations of the centre (also of the lessons after the day), the prices, the schedule.  The participation is NOT opened
    again: a stay that ended after the day stays ended (a student who left afterwards left), a stay that began after the day or the moment is not there; a piece opened by the CANCEL of a leaving is taken when the first piece of its
    chain was there (``Stay.chain``): the pieces are not merged, but the cancelled leaving did not happen."""
    cut = (as_of, PROBE_MOMENT if moment is None else moment)

    def there(s: Stay) -> bool:
        day, at = s.chain if s.chain is not None else (s.first, s.joined_at or datetime.min)
        return day <= as_of and (moment is None or at <= moment)

    return replace(
        inp, today=as_of, stays=tuple(s for s in inp.stays if there(s)),
        credits=tuple(c for c in inp.credits if ((c.on, c.created_at) < cut if c.kind == TRANSFER_IN else c.on <= as_of)), outflows=tuple(outflows),
        counted_lessons=tuple(c for c in inp.counted_lessons if c.day <= as_of), as_of_moment=moment)


def outflows_over_limit(inp: LedgerInput) -> Tuple[OverLimit, ...]:
    """DAYOFF-2А Р2-3: the outflows (refunds, transfers out) of the account that did NOT fit in «можно вернуть» in the world of ``inp``.  Every outflow is judged the way the day it was made judged it: the account
    as it stood on ITS day (``stood_input``: today is that day) with only the outflows made before it (by ``(day, moment)``) taken off - what ``refund_limit`` asks of a new refund on its day.  What came after (a
    charge of the next period that is not paid) is not asked: it did not exist when the money left.  Fed with the world WITHOUT the deductions that are going to be taken away, it names the money that was handed out
    against them (a deduction is not cash: a refund always comes out of the payments)."""
    ordered = sorted(inp.outflows, key=_credit_key)
    found = []
    for i, outflow in enumerate(ordered):
        limit = run_ledger(stood_input(inp, outflow.on, ordered[:i], outflow.created_at)).refundable
        over = min(outflow.amount, max(0, outflow.amount - limit))
        if over > 0:
            found.append(OverLimit(outflow, over))
    return tuple(found)


def transfer_shrinks(before: LedgerInput, after: LedgerInput) -> Tuple[OverLimit, ...]:
    """DAYOFF-2А Р2-9: a transfer carries what could leave the old account that day (it is derived), so a world without the deduction carries LESS - the difference, outflow by outflow, is the money
    the destination account does not get any more (``over`` = the part of the transfer that was made of the deduction)."""
    later = {o.id: o.amount for o in after.outflows}
    return tuple(OverLimit(o, o.amount - later.get(o.id, 0)) for o in sorted(before.outflows, key=_credit_key) if o.kind == TRANSFER_OUT and o.amount > later.get(o.id, 0))


def coverage_records(ledger: Ledger, *, created_at: datetime = datetime.min) -> List[ps.PaymentRecord]:
    """Synthetic ``PaymentRecord``s for the excuse deadline: one per continuous paid range (calendar) or one package
    with ``lessons_count = covered`` (lessons)."""
    records: List[ps.PaymentRecord] = []
    if ledger.mode == LESSONS and ledger.lessons is not None:
        if ledger.lessons.covered:  # valid from "always": the pool of the counted lessons decides which ones it took
            records.append(ps.PaymentRecord(paid_on=date.min, valid_from=date.min, lessons_count=ledger.lessons.covered,
                                            created_at=created_at))
        return records
    start: Optional[date] = None
    last: Optional[date] = None
    for s in ledger.segments:
        if s.unpriced:
            continue
        if not s.days or s.covered_days <= 0:
            break
        first_day = s.days[0]
        end_day = s.covered_end(min(s.covered_days, len(s.cells))) or s.days[-1]
        if start is None:
            start = first_day
        last = end_day
        if s.covered_days < len(s.cells):
            break
    if start is not None and last is not None:
        records.append(ps.PaymentRecord(paid_on=start, valid_from=start, valid_to=last, created_at=created_at))
    return records

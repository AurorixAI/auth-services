"""
ALGO - PAY-2: the loader that turns the database into ``billing_ledger.LedgerInput`` (design §3.1).

The ONLY place where facts of the database (stays, payments, write-offs, refunds, transfers, prices, settings, schedule,
held lessons) become the input of the pure function ``run_ledger``.  A fixed number of queries whatever the number of
memberships: settings (1) + memberships (1) + stays (1) + payments / write-offs / refunds (3) + transfers (1 per hop of the
transfer chain, usually 1-2) + prices (2) + schedule (3, only when a period is incomplete under a fixed billing day) +
held lessons (2-3, only in lessons mode).

A transfer between groups is a link; the money that travels is ``refundable_at`` of the old membership on the transfer
day, computed here (memoised, sources first) and given to the new membership as a credit and to the old one as an outflow.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Callable, Collection, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from uuid import UUID

from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import Session

from src.models.auth import (
    AttendanceExcuse,
    Group,
    GroupAttendance,
    GroupAttendanceAudit,
    GroupAudit,
    GroupScheduleAudit,
    GroupScheduleOneOffLesson,
    LessonSeriesDecision,
    LessonSubstitutionRequest,
    MembershipOpeningBalance,
    MembershipPause,
    MembershipTransfer,
    OrgDayOff,
    Organization,
    Student,
    StudentGroup,
    StudentGroupPeriod,
    StudentPayment,
    StudentRefund,
    StudentWriteoff,
    User,
)

from . import billing_ledger as bl
from . import business_clock as bc
from . import membership_periods
from . import pay_due
from . import payment_status as ps
from . import pricing
from . import schedule_composition as sc
from .sql_text import contains

AUDIT_PAUSE_VOID = "membership_pause_void"      # the line of the journal that a pause was voided (by a human, or by a leaving: then it has ``via``; ``logica_service`` writes it)
LEAVE_VIA = ("leave", "transfer", "archive")      # what ended the stay, written as ``via`` on the lines a leaving makes
AUDIT_LEFT = "student_left_group"      # the line of the journal that a student left a group; a cancel of the leaving writes the same action with ``event = "leave_undone"`` (``leave_undo``)
AUDIT_PAUSE_SET = "membership_pause_set"      # the line of the journal of decisions that a pause was entered / edited (its days are in the snapshot; ``logica_service`` writes it)

logger = logging.getLogger(__name__)

LEAVE_VOID_REASON = "ученик ушёл из группы"      # the reason ``close_at_leave`` writes on a pause it takes off (the one reader / writer of the words: ``logica_service``)
MAX_TRANSFER_HOPS = 8


@dataclass(frozen=True)
class PauseCut:
    """A cut of a leaving / a transfer / an archive that STANDS (it was not cancelled): the moment, the form before it, the form after it (``None`` = the pause was taken off whole)."""

    at: datetime
    was: Tuple[date, date]
    now: Optional[Tuple[date, date]]
    via: str = "leave"                         # what made the cut: ``leave`` / ``transfer`` / ``archive`` (the words of a closed pause differ for a transfer)

    @property
    def removed(self) -> Optional[Tuple[date, date]]:
        """The days the cut took out of the pause."""
        if self.now is None:
            return self.was
        return (max(self.was[0], self.now[1] + timedelta(days=1)), self.was[1]) if self.now[1] < self.was[1] else None


@dataclass(frozen=True)
class PauseJournal:
    """Б11.30 п. 2: what the journal of decisions says of ONE pause.  ``forms``: what a HUMAN made of it - the entering and every edit, ``(moment, first, last)``; ``cut``: the cut of a leaving that stands, or ``None``;
    ``sound``: the journal ends in the days the row has now (a row written past the journal is not sound: the pause is then read as it is, known always)."""

    forms: Tuple[Tuple[datetime, date, date], ...]
    cut: Optional[PauseCut]
    sound: bool

    @property
    def leave_voided(self) -> bool:
        """A leaving took the pause off whole and nobody gave it back."""
        return self.cut is not None and self.cut.now is None


def read_pause_journal(lines: Sequence[Tuple[datetime, str, Dict[str, Any]]], *, created_at: datetime, first_day: date, last_day: date, voided: bool) -> PauseJournal:
    """THE ONE reader of the journal of a pause (the loader, the edit of a pause and the cancel of a leaving read it here: lessons 139, 140).  ``lines``: ``(moment, action, snapshot)`` of the lines of the pause, in time.
    A line that has ``via`` leave / transfer / archive AND ``was`` is a CUT (an edit of the end, or the taking off of the whole pause); ``via`` ``leave_undone`` erases the cut that stands; a line of the entering of a
    pause carried by a transfer (``via`` transfer, no ``was``) is the entering of a human, not a cut; every other line is a form of a human."""
    def days(snap: Dict[str, Any]) -> Tuple[date, date]:
        return date.fromisoformat(snap["first_day"]), date.fromisoformat(snap["last_day"])

    rest = list(lines)
    if rest and rest[0][1] == AUDIT_PAUSE_SET and not rest[0][2].get("was") and rest[0][2].get("via") != "leave_undone":     # the entering is in the journal
        forms = [(created_at, *days(rest.pop(0)[2]))]
    else:                                                                              # it is not: the first line says what the pause was
        first_was = rest[0][2].get("was") if rest else None
        forms = [(created_at, *(date.fromisoformat(d) for d in first_was))] if first_was else [(created_at, first_day, last_day)]
    cut: Optional[PauseCut] = None
    for at, action, snap in rest:
        via = snap.get("via")
        if via == "leave_undone":
            cut = None
        elif via in LEAVE_VIA and snap.get("was"):
            was = (date.fromisoformat(snap["was"][0]), date.fromisoformat(snap["was"][1]))
            cut = PauseCut(at, was, None if action == AUDIT_PAUSE_VOID else days(snap), via)
        elif action == AUDIT_PAUSE_SET:
            forms.append((at, *days(snap)))
    if cut is None:
        shown = forms[-1][1:]
    else:
        shown = cut.was if cut.now is None else cut.now
    row = (first_day, last_day)
    sound = True if voided and cut is None else shown == row                           # a pause a human took off with no cut: the row is not in the account, nothing to match
    return PauseJournal(tuple(forms), cut, sound)
BY_MOMENTS_WINDOW_DAYS = 31      # TRANSFER-PRORATION: a group has a schedule «around a day» when its weekly pattern gives a lesson within this many days of it
SCHEDULE_HORIZON_DAYS = 800  # the preload of the schedule reaches this far past today (24 future periods + slack)
FORECAST_DAYS = 400          # how far ahead the forecast of a package looks for the day of its last lesson (a package of 57 weekly lessons fits)


# ============================================================================================================
# #154: a make-up and the deduction of the lesson it makes up for
# ============================================================================================================


@dataclass(frozen=True)
class MakeupFacts:
    """The facts of ONE make-up that the deduction of a cancelled lesson waits for.  ``ahead``: the make-up is still to come or is going on - the deduction is paused for every student of the group;
    ``held``: it was held - it is lifted for the students it COUNTED for (``lifted``: in its roster with a mark that counts by rule 4.3: present / late / absent, an excused one without a confirmed
    excuse), the others keep it; ``missed``: its day has passed and the lesson is not closed (no journal row, or one left ``in_progress``) - not held, nothing is lifted (the journal entered later makes it ``held``); ``gone``: it was cancelled / deleted (the pointer is released by the cancellation; a stale one is no reason to lift anything)."""

    state: str
    day: Optional[date] = None
    lifted: frozenset = frozenset()

    def lifts(self, student_id: str, paused_days: Set[date]) -> bool:
        if self.state == "ahead":
            return True
        if self.state != "held":
            return False
        return student_id in self.lifted and (self.day is None or self.day not in paused_days)


# ============================================================================================================
# Settings
# ============================================================================================================


@dataclass(frozen=True)
class LedgerSettings:
    accounting_start: date
    regimes: Tuple[bl.Regime, ...]
    expiring_days: int
    expiring_lessons: int
    recalc_versions: Tuple[bl.RecalcVersion, ...] = ()    # PAY-F: «вычитать уроки, отменённые центром» (own history: it never splits the periods)
    pay_due_days: int = pay_due.DEFAULT_DUE_DAYS          # PAY-DUE: the term of payment of a period (days), read only by ``pay_due.classify`` - the ledger never sees it
    pay_due_lessons: int = pay_due.DEFAULT_DUE_LESSONS    # PAY-DUE: how many of the newest unpaid lessons of a package are still «к оплате»

    @property
    def current(self) -> bl.Regime:
        return self.regimes[-1]



def _moment(raw: Any) -> Optional[datetime]:
    """A naive UTC timestamp from the settings (ISO text), else None (an entry of an older version has none)."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw).replace(tzinfo=None)
    except ValueError:
        return None


def first_day_of_period(period) -> date:
    """The first day a stay is CHARGED from (Money-1 B1 «Оплата с»): ``billing_from``, else the business day he joined.  ONE function for the account, the table of the openings and the batch of
    the openings (R3 code №19: two «first days» of one stay)."""
    return period.billing_from or ps.business_date(period.joined_at)


def stay_of_period(period, marked: Callable[[date], bool] = lambda day: False, close_on: Optional[date] = None, close_at: Optional[datetime] = None) -> Optional[bl.Stay]:
    """The ledger stay of a membership period.  A stay that ended BEFORE the day he was to be charged from (written down on 21.10 «с 06.11», taken out on 22.10) charges NOTHING (R3 code №2 / money R-1:
    ``merge_stays`` used to turn the upside-down stay into the one day of ``first`` - a ghost debt of 10 000 for a student who never came).  A stay that was opened AND closed on the same business day charges
    nothing as well (Money-2 С1): the ONE place of the rule - every reader of the stays (the account, the statement, «paid until», the window, the reconciliation, the day he left another group) gets it from here.
    ``marked(day)``: does the student have a COUNTED mark of a lesson of this membership that day (``LedgerLoader.marked_of``).  ``close_on`` (Money-2 У2): the day an OPEN period is about to be closed (the window and the answer of a leaving read the account «after the leaving», before it is written): it is judged as if it ended that day.  ``close_at`` (TRANSFER-PRORATION А4): the MOMENT of that closing - the stay leaves at it, so the
    lessons of the day that began before it are the stay's (no moment: «after all the lessons of the day»).  A stay of one day in a CALENDAR mode charges its day when the group has a lesson between the moment it opened and the moment it closed (А7: by the
    schedule, never by a mark - ``marked.between``); a package and a group with no schedule go by the counted mark."""
    first = first_day_of_period(period)
    last = ps.business_date(period.left_at) if period.left_at else close_on
    if last is not None and last < first:
        return None
    if last is not None and first == last and period.joined_at is not None and ps.business_date(period.joined_at) == last and not _one_day_held(marked, period.joined_at, period.left_at or close_at, last):
        return None             # Money-2 С1 / У3: opened and closed on ONE business day (written down and taken out, there and back, on through a third group) WITHOUT a counted mark of a lesson of that day: a stay of no day - charged nothing, holds no day; with the mark the student got the lesson and the stay charges it, in every mode (the teacher is paid for it: ONE rule for the account, the statement and the payroll).  A stay with «Оплата с» earlier than the day he joined is a real, back-dated one and stays
    return bl.Stay(first, last, period.joined_at, period.left_at or close_at)


def _one_day_held(marked: Callable[[date], bool], joined_at: datetime, left_at: Optional[datetime], day: date) -> bool:
    """А7: does a stay opened and closed on ONE business day charge that day?  By the lessons between its two moments where ``marked`` knows the schedule (``_Marked.between``), else by the counted mark of the day."""
    between = getattr(marked, "between", None)
    decided = between(joined_at, left_at) if between is not None else None
    return bool(marked(day)) if decided is None else decided


def _carry_leaving(kept: bl.Stay, dropped, undone: Callable[[], Collection[datetime]]) -> bl.Stay:
    """Б11.12 п. 1 / Б11.14 п. 1: a piece of no day (``stay_of_period`` is None) that was opened by the CANCEL of the leaving of the PREVIOUS kept piece - the leaving, its cancel (a new period), the leaving again - is dropped,
    but its leaving is the LAST event of the stay: the moment of the leaving of the kept piece becomes the later of the two (an OPEN piece, judged as closed «now» by ``close_on``, leaves ``bl.NO_MOMENT``: after every record).  Else a record entered between the cancel and the second leaving would count as entered AFTER
    the leaving.  The sign is the LINE of the journal (``undone()``: the moments of the leavings a cancel took back, ``student_left_group`` / ``leave_undone``), not the dates (lesson 167): an ORDINARY return of the day
    of the leaving (the cancel is forbidden after a forgiveness) opens the same piece, and the first leaving stays the real one."""
    if kept.last is None or kept.left_at is None or dropped.joined_at is None or ps.business_date(dropped.joined_at) != kept.last:
        return kept
    if dropped.left_at is not None and dropped.left_at <= kept.left_at:
        return kept
    if membership_periods.naive_utc(kept.left_at) not in undone():          # the journal is asked only now: after the dates of the piece say it can carry the moment (Б11.18 п. 4)
        return kept
    return replace(kept, left_at=dropped.left_at if dropped.left_at is not None else bl.NO_MOMENT)       # Б11.19 п. 2: the piece is still OPEN (the window / the answer judge the closing «now»): its leaving is after every record


def stays_of_membership(membership: StudentGroup, periods: Sequence, marked: Callable[[date], bool] = lambda day: False, close_on: Optional[date] = None,
                        undone_at: Callable[[UUID], Collection[datetime]] = lambda membership_id: (), close_at: Optional[datetime] = None) -> List[bl.Stay]:
    """The ledger stays of a membership from its periods; a legacy row without periods is one stay by its own dates (NOT a membership whose only stay charges
    nothing: R3 №2).  ``undone_at(membership id)``: the moments of the leavings of the membership that a cancel took back (Б11.14 п. 1), asked ONLY when a piece falls out; the default - none, the moment is not carried.
    The readers of the DAYS (the left days, the first day) do not pass it: the carried moment moves no day."""
    journal: List[Collection[datetime]] = []          # the journal is read ONCE and only when a piece asks (lazy, the loader remembers but the rule is one question)
    def undone_of_membership() -> Collection[datetime]:
        if not journal:
            journal.append(undone_at(membership.id))
        return journal[0]

    spans: List[bl.Stay] = []
    chain: Optional[Tuple[date, datetime]] = None          # MONEY-ISSUED Д-1.2: the chain of the previous PERIOD (kept or dropped: a one-day piece that was thrown out still began the participation)
    previous = None
    for p in periods:
        mine = None
        if previous is not None and previous.left_at is not None and p.joined_at is not None and ps.business_date(previous.left_at) == ps.business_date(p.joined_at) \
                and membership_periods.naive_utc(previous.left_at) in undone_of_membership():
            mine = chain or (first_day_of_period(previous), previous.joined_at)          # opened by the CANCEL of the leaving of the previous period: it continues that chain (two cancels in a row carry the first one)
        chain, previous = mine, p
        stay = stay_of_period(p, marked, close_on, close_at)
        if stay is not None:
            spans.append(replace(stay, chain=mine) if mine is not None else stay)
        elif spans:
            spans[-1] = _carry_leaving(spans[-1], p, undone_of_membership)
    if not periods and membership.joined_at:
        return [bl.Stay(ps.business_date(membership.joined_at),
                        None if membership.is_active or not membership.left_at else ps.business_date(membership.left_at), membership.joined_at,
                        None if membership.is_active else membership.left_at)]
    return spans


def regime_from_block(block: Dict[str, Any], effective_from: date) -> bl.Regime:
    """One regime from a settings dict (``period_mode`` / ``billing_anchor`` / ``billing_day`` / ``lessons_per_payment``)."""
    mode = block.get("period_mode") or ps.CALENDAR
    anchor = block.get("billing_anchor") or ps.PAYMENT_DATE
    day = block.get("billing_day")
    size = block.get("lessons_per_payment")
    return bl.Regime(
        effective_from=effective_from,
        mode=mode if mode in (ps.CALENDAR, ps.LESSONS) else ps.CALENDAR,
        anchor=anchor if anchor in (ps.PAYMENT_DATE, ps.FIXED_DAY) else ps.PAYMENT_DATE,
        billing_day=day if isinstance(day, int) and 1 <= day <= 28 else 1,
        package_size=size if isinstance(size, int) and 1 <= size <= 60 else ps.DEFAULT_LESSONS_PER_PAYMENT,
        defer=block.get("defer") is True and effective_from != date.min,   # LOGIC-A (F12): from the start of the next period
        at=_moment(block.get("at")),   # batch 25.10: when it was saved - a student who joins after it has no running period
    )


def parse_regimes(block: Dict[str, Any]) -> Tuple[bl.Regime, ...]:
    """The regimes of an organisation: ``billing_history`` (every version, the first one from always) or the one of the
    current settings."""
    history = block.get("billing_history")
    regimes: List[bl.Regime] = []
    if isinstance(history, list):
        for entry in history:
            if not isinstance(entry, dict):
                continue
            raw = entry.get("from")
            try:
                start = date.min if raw in (None, "", "min") else date.fromisoformat(str(raw)[:10])
            except ValueError:
                continue
            regimes.append(regime_from_block(entry, start))
    if not regimes:
        return (regime_from_block(block, date.min),)
    regimes.sort(key=lambda r: r.effective_from)
    return tuple(regimes)


def regime_key(regime: bl.Regime) -> Tuple[Any, ...]:
    """What a version of the billing settings MEANS (fields that do not act in its mode are left out): a package of N lessons, the personal month, the shared month with its day."""
    if regime.mode == ps.LESSONS:
        return (ps.LESSONS, regime.package_size)
    if regime.anchor == ps.FIXED_DAY:
        return (ps.CALENDAR, ps.FIXED_DAY, regime.billing_day)
    return (ps.CALENDAR, ps.PAYMENT_DATE)


def regime_history_after(history: Any, before: Dict[str, Any], after: Dict[str, Any], today: date, at: datetime) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], bool]:
    """REGIME-PREVIEW А0/А1: THE history of the billing regimes after the owner saves ``after`` today - the one function of the saving AND of its preview (LESSONS 104, 156).

    ``(history, replaced, cancelled)``.  A new version is appended with ``defer`` (acts from the start of the NEXT period of every student).  The second saving of the SAME day:
    * replaces today's pending version and KEEPS its moment ``at`` (the moment of the decision of the centre: a student who joined between the two savings is still «after the decision», his period
      begun today goes by the new mode at once), ``replaced`` is that old version;
    * returns to the mode that acted BEFORE today's version: today's version is DELETED (``cancelled``) - a twin entry with ``defer`` would restart the personal chain of every student from the start of his next
      period (his day of the charge «31st» would slide to the 28th for good).
    ``before`` / ``after`` are the dicts of the regime fields (``period_mode`` / ``billing_anchor`` / ``billing_day`` / ``lessons_per_payment``)."""
    versions = [dict(h) for h in (history or []) if isinstance(h, dict)] or [{"from": "min", **before}]
    day = today.isoformat()
    entry = {"from": day, "defer": True, "at": at.isoformat(), **after}
    if versions[-1].get("from") != day:
        return versions + [entry], None, False
    replaced = versions[-1]
    if len(versions) >= 2 and regime_key(regime_from_block(versions[-2], date.min)) == regime_key(regime_from_block(after, date.min)):
        return versions[:-1], replaced, True
    entry["at"] = replaced.get("at") or entry["at"]
    return versions[:-1] + [entry], replaced, False


def parse_recalc(block: Dict[str, Any]) -> Tuple[bl.RecalcVersion, ...]:
    """PAY-F: ``recalc_history`` = ``[{"from": "2026-10-25", "on": true}, ...]`` (the setting «уроки, отменённые центром» with the day each value began)."""
    out: List[bl.RecalcVersion] = []
    history = block.get("recalc_history")
    for entry in history if isinstance(history, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("on"), bool):
            continue
        raw = entry.get("from")
        try:
            start = date.min if raw in (None, "", "min") else date.fromisoformat(str(raw)[:10])
        except ValueError:
            continue
        # R4 (Б7.8 шаг 5, Б7.9 п. 3): the version is made on the day it begins (``payments_service`` writes ``from`` = today and, since 22.11, ``at`` = the exact moment, as the billing history does):
        # its moment is ``at``; an older entry has none - then the START of that business day (a cancel entered the same day before the setting was switched on counts as known from the start of the day)
        stamp = _moment(entry.get("at"))
        out.append(bl.RecalcVersion(start, entry["on"], entered=datetime.min if start == date.min else (stamp or bc.lesson_instant_utc(start, 0))))
    return tuple(sorted(out, key=lambda v: v.effective_from))


def with_probe(inp: bl.LedgerInput, kind: str, on: date, amount: int, credit_id: str = "preview") -> bl.LedgerInput:
    """The input with ONE trial record on top (a payment or a forgiveness dated ``on``), entered NOW (``PROBE_MOMENT``: after everything that is known).  The one way the window of a payment
    (``PaymentService.preview``) and the nightly reconciliation (I-6) try a record on an account - nothing is written, the stand-in is not a row."""
    return replace(inp, credits=tuple(inp.credits) + (bl.Credit(credit_id, kind, on, bl.PROBE_MOMENT, amount),))


def accounting_start_of(block: Dict[str, Any], created: Optional[datetime]) -> date:
    """The accounting start: the setting, else the day the centre was created (never a retro debt for "all the history")."""
    if block.get("accounting_start_date"):
        try:
            return date.fromisoformat(str(block["accounting_start_date"])[:10])
        except ValueError:
            pass
    return ps.business_date(created) if created else ps.business_today()


def load_settings(db: Session, org_id: str) -> LedgerSettings:
    row = db.query(Organization.settings, Organization.created_at).filter(Organization.id == org_id).first()
    raw = row[0] if row else None
    created = row[1] if row else None
    block = raw.get("payments") if isinstance(raw, dict) else None
    block = dict(block) if isinstance(block, dict) else {}
    return LedgerSettings(
        accounting_start=accounting_start_of(block, created),
        regimes=parse_regimes(block),
        expiring_days=_int(block.get("expiring_days"), ps.DEFAULT_EXPIRING_DAYS),
        expiring_lessons=_int(block.get("expiring_lessons"), ps.DEFAULT_EXPIRING_LESSONS),
        recalc_versions=parse_recalc(block),
        pay_due_days=pay_due.clamp_days(block.get("pay_due_days")),
        pay_due_lessons=pay_due.clamp_lessons(block.get("pay_due_lessons")),
    )


def _int(value: Any, default: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


# ============================================================================================================
# Result
# ============================================================================================================


@dataclass
class MembershipLedger:
    membership: StudentGroup
    student: Student
    group: Group
    teacher: Optional[User]
    inp: bl.LedgerInput
    ledger: bl.Ledger
    price: pricing.Price  # the effective price today
    payments: List[StudentPayment] = field(default_factory=list)  # live, kind payment
    writeoffs: List[StudentWriteoff] = field(default_factory=list)
    refunds: List[StudentRefund] = field(default_factory=list)
    transfers_in: List[MembershipTransfer] = field(default_factory=list)
    transfers_out: List[MembershipTransfer] = field(default_factory=list)
    credit_of_transfer: Dict[str, int] = field(default_factory=dict)  # transfer id -> the sum that travelled
    pauses: List[MembershipPause] = field(default_factory=list)  # live (LOGIC-A)
    opening: Optional[MembershipOpeningBalance] = None  # the live opening balance (LOGIC-A)
    loader: Optional["LedgerLoader"] = field(default=None, repr=False, compare=False)  # PAY-F: for ``LedgerLoader.forecasts``
    due: pay_due.DueResult = field(default=pay_due.NOTHING, compare=False)  # PAY-DUE: the name of the unpaid sum («к оплате» / «долг»), the ONE answer of ``pay_due.classify``


def price_info(price: pricing.Price) -> bl.PriceInfo:
    return bl.PriceInfo(price.amount, price.source, price.valid_from, price.group_amount, price.reason)


# ============================================================================================================
# Loader
# ============================================================================================================


def _days(first: date, last: date) -> List[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def pause_journals(db: Session, org_id: str, pauses: Sequence[MembershipPause]) -> Dict[str, PauseJournal]:
    """The journals of SEVERAL pauses read by ``read_pause_journal`` (ONE query for all of them): ``{pause id: journal}``."""
    if not pauses:
        return {}
    lines: Dict[str, List[Tuple[datetime, str, Dict[str, Any]]]] = {str(p.id): [] for p in pauses}
    for action, at, snap in db.query(GroupAudit.action, GroupAudit.created_at, GroupAudit.snapshot).filter(
            GroupAudit.org_id == org_id, GroupAudit.group_id.in_({p.group_id for p in pauses}), GroupAudit.action.in_((AUDIT_PAUSE_SET, AUDIT_PAUSE_VOID)),
            GroupAudit.snapshot["pause_id"].astext.in_(list(lines))).order_by(GroupAudit.created_at, GroupAudit.id):
        lines[(snap or {}).get("pause_id")].append((at, action, snap or {}))
    return {str(p.id): read_pause_journal(lines[str(p.id)], created_at=p.created_at, first_day=p.first_day, last_day=p.last_day, voided=p.voided_at is not None) for p in pauses}


def pause_journal(db: Session, org_id: str, pause: MembershipPause) -> PauseJournal:
    """The journal of ONE pause (the edit of a pause and the cancel of a leaving ask it, the loader reads the same lines for all the pauses at once)."""
    return pause_journals(db, org_id, [pause])[str(pause.id)]


def occurrence_start(day: date, occurrence: Dict[str, Any]) -> Optional[datetime]:
    """THE place that reads the time of a lesson by the schedule: the start of a resolved occurrence on ``day`` as a naive UTC instant (the clock of ``Regime.at`` and of the stays); ``None`` = the time cannot be read.

    A lesson with no start counts as BEGUN BEFORE any moment (the order of hand-out, ``CountedLesson.start``) - the callers keep that one rule by not asking again.  Everything that needs the start of a lesson (the order of hand-out of a
    student's lessons, the book of a change «с момента сохранения», the lessons that wait for a mark) calls this."""
    from .service import AuthService  # lazy: service is heavy

    try:
        minutes, _ = AuthService._validate_lesson_time_range(occurrence.get("startTime"), occurrence.get("endTime"))
    except ValueError:
        return None
    return bc.lesson_instant_utc(day, minutes)


_START_MEMO: Dict[Tuple[date, Any, Any], Optional[datetime]] = {}


def _start_of(item: Dict[str, Any]) -> Optional[datetime]:
    """``occurrence_start`` of a resolved lesson on its own day, memoised by (day, start, end): a long pattern holds hundreds of the same time."""
    day = date.fromisoformat(item["occurrenceDate"])
    key = (day, item.get("startTime"), item.get("endTime"))
    if key in _START_MEMO:
        return _START_MEMO[key]
    if len(_START_MEMO) > 20000:
        _START_MEMO.clear()
    start = occurrence_start(day, item)
    _START_MEMO[key] = start
    return start


def starts_in(day: date, occurrences: Iterable[Dict[str, Any]]) -> Dict[str, datetime]:
    """``{lesson id: start}`` of the resolved occurrences of ``day``; a lesson whose time cannot be read is left out."""
    found: Dict[str, datetime] = {}
    for occurrence in occurrences:
        start = occurrence_start(day, occurrence)
        if start is not None:
            found[str(occurrence.get("id"))] = start
    return found


def neutral_makeup(regimes: Sequence[bl.Regime], day: date, origin: Optional[date]) -> bool:
    """#154 (АД-5): a MAKE-UP held on ``day`` in the lessons mode for a lesson of ``origin`` that was cancelled in a calendar mode (the centre changed the way of payment between them) is neutral for the package of the student -
    the month that carried the cancelled lesson has already been paid.  THE one rule: the counted lessons (``PaymentService._counted_lesson_dates``) and the lessons that wait for a mark (``regime_preview._Waiting``) both ask it."""
    return origin is not None and bl.regime_at(regimes, day).mode == ps.LESSONS and bl.regime_at(regimes, origin).mode == ps.CALENDAR


@dataclass(frozen=True)
class TransferExplained:
    """TRANSFER-PRORATION А8: the explanation of the sum of ONE transfer (``LedgerLoader.explain_transfer``); the fields the screens and the words of both statements read."""

    paid_amount: int
    kept_amount: int
    carried_amount: int
    debt_amount: int
    part_from: Optional[date]
    part_to: Optional[date]
    lessons_in_part: Optional[int]
    lessons_in_period: Optional[int]
    days_in_part: Optional[int]
    days_in_period: Optional[int]
    part_amount: Optional[int]
    price: Optional[int]
    from_group_name: str
    to_group_name: str
    past_amount: int = 0          # the charges of the earlier periods that the old group kept
    recalc_amount: int = 0        # the deduction for the lessons the centre cancelled
    forgiven_amount: int = 0      # the forgiveness that was used


class _Marked:
    """Money-2 У3 + TRANSFER-PRORATION А7: the one object the readers of the stays (``stay_of_period``) ask - ``marked(day)``: the student has a COUNTED mark of a lesson of this membership that day (a package, a group with no schedule);
    ``marked.between(joined, left)``: a stay opened at ``joined`` and closed at ``left`` (``None`` = after every lesson of the day) of ONE business day holds a lesson that BEGAN between the two moments by the schedule (a calendar mode of a group that has
    one; ``None`` = the object does not know, the mark decides)."""

    def __init__(self, loader: "LedgerLoader", mid: UUID) -> None:
        self.loader, self.mid = loader, mid

    def __call__(self, day: date) -> bool:
        return day in self.loader.marks.get(self.mid, ())

    def between(self, joined_at: datetime, left_at: Optional[datetime]) -> Optional[bool]:
        loader = self.loader
        group = loader.group_of_membership(self.mid)
        day = ps.business_date(joined_at)
        if group is None or not loader.by_moments(group, day, [bl.Stay(day, day, joined_at, left_at)]):       # the stay of ONE day: its agreement is its own joining
            return None
        if left_at is not None and loader.closed_by_cancelling_transfer(self.mid, day, membership_periods.naive_utc(left_at)):
            return None          # the stay was closed by the transfer that CANCELLED the leaving of the other group (there and back in one day): as before the pack, only the mark of the lesson makes it a day (П8 Ф3: only THAT stay - a later stay of the day, closed by another transfer, is judged by the schedule)
        lo = membership_periods.naive_utc(joined_at)
        hi = membership_periods.naive_utc(left_at) if left_at is not None else bl.NO_MOMENT
        # LEDGER-FREEZE В: «has the stay a lesson that began between the two moments» is asked of the COMPOSITION of the stay's period (the lessons its price holds; a Wednesday of a new series is no lesson of it - its own piece of the ledger), not of the bare schedule
        stays = [bl.Stay(day, day, joined_at, left_at)]
        return any(at is not None and lo <= at < hi for d, at in loader.composition_on(group, stays, day).starts(day, day, day >= bl.REGULAR_SCHEDULE_FROM))


class LedgerLoader:
    """Loads the facts of a set of memberships (and of the memberships linked to them by transfers) and runs the ledger."""

    def __init__(self, db: Session, org_id: str, today: date, settings: Optional[LedgerSettings] = None, *, recalc: bool = True, closing: Optional[Set[UUID]] = None, preview: bool = False, closing_at: Optional[datetime] = None,
                 series_assume: Optional[Dict[Tuple[UUID, str], datetime]] = None, terms: bool = True) -> None:
        """``recalc=False``: the account WITHOUT the deduction for lessons the centre cancelled (payroll reads the money of the students as it was: PAY-F, scenario 17).
        ``closing``: the memberships whose open stay is about to be closed ``today`` (Money-2 У2: the window and the answer of a leaving) - their stays are judged as closed today, by the very rule of the record; ``closing_at``: at the moment of
        the probe (А4: the lessons of today that began before it are the stay's - the window says what the record of this very moment will say).
        ``preview=True`` (the window «Изменить способ оплаты?», ``regime_preview.build_preview``): the start by the schedule is read also for the lessons of TODAY - the saving the window is about is not in the history yet."""
        self.db = db
        self.org_id = org_id
        self.today = today
        self.preview = preview
        self.closing: Set[UUID] = set(closing or ())
        self.closing_at = membership_periods.naive_utc(closing_at) if closing_at is not None else None        # TRANSFER-PRORATION А4: the MOMENT of that closing (the window: now; no moment = after all the lessons of the day)
        self.settings = settings or load_settings(db, org_id)
        self.recalc_versions = self.settings.recalc_versions if recalc else ()
        self.terms = terms          # False: the caller does not read the TERM of a debt (the coverage of a lesson for payroll): the journal of the confirmed debts is not read for it
        self._confirmed: Optional[Dict[str, List[Any]]] = None      # LEDGER-FREEZE Б2: read on the first debt that is classified
        self.cancels: Dict[UUID, List[bl.CentreCancel]] = {}      # group id -> lessons the centre cancelled (kind ``centre``)
        self._cancels_loaded: Set[UUID] = set()
        self.makeups: Dict[Tuple[UUID, date, str], MakeupFacts] = {}       # #154: (group, day, lesson) of a cancelled lesson that has a make-up -> its facts
        self.members: Dict[UUID, Tuple[StudentGroup, Student, Group, Optional[User]]] = {}
        self.stays: Dict[UUID, List[bl.Stay]] = {}
        self.chosen_days: Dict[UUID, Set[date]] = {}      # TRANSFER-PRORATION Х4: membership id -> the days a stay opened on that day with an «Оплата с» of that very day CHOSEN on purpose (charged from the START of the day, not from the moment of the joining)
        self.left_days: Dict[UUID, Dict[UUID, Set[date]]] = {}   # student id -> membership id -> the days he LEFT that membership (Money-1 G-8)
        self.left_by_moment: Dict[UUID, Dict[UUID, Set[date]]] = {}      # TRANSFER-PRORATION А3: student id -> membership id -> the days he left it that the old group does not keep by the day (``by_moments``)
        self.left_names: Dict[UUID, Dict[date, Set[str]]] = {}      # PAY-TAILS Б1.4: student id -> day -> the names of the groups he left that day (they still charged it): the note of a forecast that was moved
        self.payments: Dict[UUID, List[StudentPayment]] = {}
        self.writeoffs: Dict[UUID, List[StudentWriteoff]] = {}
        self.refunds: Dict[UUID, List[StudentRefund]] = {}
        self.pauses: Dict[UUID, List[MembershipPause]] = {}
        self.past_pauses: Dict[UUID, List[MembershipPause]] = {}       # Б11.30: the pauses that are not live - taken off by a leaving or by a human: history for the worlds (only their forms and cuts count)
        self.other_pauses: Dict[UUID, List[MembershipPause]] = {}       # ALGO-77: the LIVE pauses of the participations of a student that are NOT loaded as facts (they decide which day a participation holds, ``pause_days_of``); never mixed into ``pauses`` (a later ``_load_batch`` of the same participation would double them and ``entry.pauses`` would lie)
        self._other_pauses_read: Set[UUID] = set()
        self._chained: List[StudentPayment] = []                      # the payments read, waiting for the moments of their chains (``_load_chains``)
        self.first_moment: Dict[Any, datetime] = {}                   # payment id -> the moment of the FIRST record of its chain of corrections / restorations (Б11.1)
        self.pause_lines: Dict[str, List[Tuple[datetime, str, Dict[str, Any]]]] = {}       # pause id -> the lines of the journal of the pause (entered / edited / voided / cut), in time (Б7.7 п. 5)
        self.openings: Dict[UUID, Optional[MembershipOpeningBalance]] = {}
        self.t_in: Dict[UUID, List[MembershipTransfer]] = {}
        self.t_out: Dict[UUID, List[MembershipTransfer]] = {}
        self.transfers: Dict[UUID, MembershipTransfer] = {}
        self.out_at: Dict[Tuple[UUID, datetime], Dict[UUID, MembershipTransfer]] = {}      # ALGO-94 14.3: ``(group of the old membership, the instant of the closing)`` -> the links that closed it by a transfer
        self.periods: Dict[UUID, List[Any]] = {}                      # the periods of the loaded memberships (the moment a stay of a chain of transfers was closed is read from them)
        self._undone_by_group: Dict[UUID, Dict[UUID, Set[datetime]]] = {}      # group -> membership -> the moments of its leavings that a cancel took back
        self.books = pricing.PriceBooks()
        self.counted: Dict[UUID, List[bl.CountedLesson]] = {}
        self.mark_groups: Dict[UUID, Group] = {}      # membership id -> its group, for every membership ``load_marks`` was given (``_Marked.between`` asks the schedule of THAT group, whoever loaded the marks)
        self._back_cache: Dict[date, Dict[UUID, List[datetime]]] = {}
        self.marks: Dict[UUID, Set[date]] = {}      # Money-2 У3: membership id -> the days of its ONE-DAY stays on which the student has a counted mark of a lesson (read once per load, see ``load_marks``)
        self._x_memo: Dict[UUID, int] = {}
        self._cut_memo: Dict[UUID, Tuple[bl.LedgerInput, bl.Ledger]] = {}      # TRANSFER-PRORATION А8: the cut account a transfer was measured by (``x_of``), for its explanation
        self._emptied: Dict[UUID, datetime] = {}      # Ф1: the memberships whose closing cancels the forgiveness of a stay of no day (judged after the load) -> the moment that piece was opened
        self._x_active: Set[UUID] = set()
        self._guard_hits = 0
        self._indexed: Set[Tuple[UUID, str]] = set()
        self._centre: Dict[UUID, bool] = {}        # PAY-DUE: student id -> he is in the centre (see ``in_centre``)
        self._schedule: Optional[Any] = None          # the one-off lessons and overrides of the groups in ``_scheduled`` (it grows with every portion, see ``_occurrences``)
        self._scheduled: Set[UUID] = set()
        self._schedule_seen: Tuple[int, int] = (-1, -1)          # (members, other groups) the last pass of ``_read_schedule`` walked over
        self.other_groups: Dict[UUID, Group] = {}          # the groups of the other memberships of the students (Р-10: where they left a day), not loaded as facts
        self._moved_one_offs: Dict[Any, Set[Tuple[str, str]]] = {}   # group id -> keys (loaded per group, the loader's groups grow)
        self._lesson_days_cache: Dict[Tuple[Any, ...], Any] = {}
        self._template_memo: Dict[Any, Any] = {}      # READY1-FIX-B 4.4: the patterns of the windows of this loader (``sc.composition_of``); lives and dies with the loader
        self._audited: Set[UUID] = set()
        self._audit_rows: Dict[UUID, Tuple[Dict[str, datetime], Dict[str, List[Tuple[datetime, str]]], Dict[str, Dict[str, List[Tuple[datetime, Any]]]]]] = {}
        self._group_facts: Dict[UUID, sc.GroupFacts] = {}      # LEDGER-FREEZE А1: the facts of the composition of a group (``_facts_of``)
        self.series_assume: Dict[Tuple[UUID, str], datetime] = dict(series_assume or {})      # LEDGER-FREEZE В: ``{(group id, slot id): moment}`` - the series is read as «платно» from that moment, whatever the table says (the probe of a new series, the pairs of a series that waits)
        self._series_rows: Dict[UUID, Dict[str, Tuple[str, Optional[datetime]]]] = {}      # LEDGER-FREEZE В: group id -> {slot id: (the decision of the students, the moment of the decision «платно»)} (``series_rows``)
        self._loaded: Set[UUID] = set()
        self.chain_cut = False      # READY1-FIX-B 4.2: ``load_facts`` stopped at MAX_TRANSFER_HOPS with a linked participation still unread (a page loaded alone cannot be trusted then)
        self._series_facts: Dict[UUID, Set[Tuple[str, str]]] = {}      # READY1-FIX-B 3.4: group id -> {(day, lesson id)} the centre cancelled (``_series_cancelled``)
        self._series_copies: Dict[UUID, Tuple[Set[str], List[Tuple[str, str]], List[Tuple[str, str]]]] = {}      # group id -> (the slots read, the make-ups, the copies of a move) of the slots read so far (``_copies_of_slots``)
        self._days_off_all: Optional[List[Tuple[date, date, datetime]]] = None      # the live days off of the centre (``_days_off``)
        self._links_at: Dict[Tuple[UUID, Any], Dict[UUID, MembershipTransfer]] = {}      # (student, instant) -> the links loaded so far
        self._link_ranks: Dict[Tuple[UUID, Any], Tuple[Tuple[int, int], Dict[UUID, int]]] = {}      # (student, instant of the links) -> (what was known when it was worked out, link id -> place)

    # ---------------------------------------------------------------- selecting

    def select(self, **filters: Any) -> List[Any]:
        """The ids of the memberships a list needs (see ``_scope_query`` for the filters), in a deterministic order."""
        return [row[0] for row in self._scope_query(**filters).all()]

    def select_light(self, **filters: Any) -> List[Any]:
        """READY1-FIX-B 4.2: the same filters as ``select``, with what the sort key of a list needs: ``(membership id, student id, last name, first name, group name)``."""
        return self._scope_query(**filters).add_columns(Student.id, Student.last_name, Student.first_name, Group.name).all()

    def _scope_query(
        self,
        *,
        membership_id: Optional[UUID] = None,
        membership_ids: Optional[Iterable[UUID]] = None,
        student_id: Optional[UUID] = None,
        group_id: Optional[UUID] = None,
        group_ids: Optional[Iterable[UUID]] = None,
        teacher_id: Optional[UUID] = None,
        search: Optional[str] = None,
        scope: str = "tracked",
    ):
        """The query of the memberships a list needs (the ONE place of the filters of ``select`` and ``select_light``); the first column is the membership id.

        ``tracked``: active memberships of active groups of students who are not archived (the status lists);
        ``all``: those plus every membership that still matters for the money (a stay since the accounting start, or any
        money record) - the debt / advance of students who left or were archived stays visible.
        """
        query = (
            self.db.query(StudentGroup.id)
            .join(Student, Student.id == StudentGroup.student_id)
            .join(Group, Group.id == StudentGroup.group_id)
            .filter(Student.org_id == self.org_id, Group.org_id == self.org_id)
        )
        tracked = and_(StudentGroup.is_active.is_(True), Group.status == "active", Student.status != "archived")
        if scope == "tracked":
            query = query.filter(tracked)
        elif scope == "all":
            start = bc.business_wall_to_utc(datetime.combine(self.settings.accounting_start, datetime.min.time()))   # MN-25: left_at is UTC, the start day is a Tashkent day
            since = (
                exists().where(
                    and_(
                        StudentGroupPeriod.membership_id == StudentGroup.id,
                        or_(StudentGroupPeriod.left_at.is_(None), StudentGroupPeriod.left_at >= start),
                    )
                )
            )
            money = or_(
                exists().where(and_(StudentPayment.membership_id == StudentGroup.id, StudentPayment.voided_at.is_(None))),
                exists().where(and_(StudentWriteoff.membership_id == StudentGroup.id, StudentWriteoff.voided_at.is_(None))),
                exists().where(and_(StudentRefund.membership_id == StudentGroup.id, StudentRefund.voided_at.is_(None))),
                exists().where(and_(MembershipOpeningBalance.membership_id == StudentGroup.id, MembershipOpeningBalance.voided_at.is_(None))),
                exists().where(and_(MembershipPause.membership_id == StudentGroup.id, MembershipPause.voided_at.is_(None))),
            )
            query = query.filter(or_(tracked, since, money))
        if membership_id:
            query = query.filter(StudentGroup.id == membership_id)
        if membership_ids is not None:
            query = query.filter(StudentGroup.id.in_(list(membership_ids)))
        if student_id:
            query = query.filter(StudentGroup.student_id == student_id)
        if group_id:
            query = query.filter(StudentGroup.group_id == group_id)
        if group_ids is not None:
            query = query.filter(StudentGroup.group_id.in_(list(group_ids)))
        if teacher_id:
            query = query.filter(Group.teacher_id == teacher_id)
        for word in (search or "").split():
            pattern = contains(word)
            query = query.filter(
                or_(
                    Student.first_name.ilike(pattern, escape="\\"),
                    Student.last_name.ilike(pattern, escape="\\"),
                    Student.display_id.ilike(pattern, escape="\\"),
                )
            )
        return query

    # ---------------------------------------------------------------- loading the facts

    def load_facts(self, ids: Iterable[UUID]) -> None:
        """Facts of ``ids`` and (transitively) of every membership linked to them by a transfer."""
        wanted = [i for i in dict.fromkeys(ids) if i not in self._loaded]
        for _ in range(MAX_TRANSFER_HOPS):
            if not wanted:
                break
            self._load_batch(wanted)
            linked: Set[UUID] = set()
            for mid in wanted:
                for t in self.t_in.get(mid, []) + self.t_out.get(mid, []):
                    linked.update((t.from_membership_id, t.to_membership_id))
            wanted = [i for i in linked if i not in self._loaded]
        self.chain_cut = self.chain_cut or bool(wanted)
        if any(v.on for v in self.recalc_versions):       # after the last hop: the schedule is preloaded for ALL the groups at once
            self._load_cancels({g.id for _, _, g, _ in self.members.values()})
        self._prices()
        for mid, opened in self._emptied.items():                  # the window and the answer read the account as the closing will leave it
            gone = self.forgiveness_to_cancel(mid, opened)
            self.writeoffs[mid] = [w for w in self.writeoffs.get(mid, []) if w.id not in gone]
        self._emptied = {}

    def _load_batch(self, ids: List[UUID]) -> None:
        rows = (
            self.db.query(StudentGroup, Student, Group, User)
            .join(Student, Student.id == StudentGroup.student_id)
            .join(Group, Group.id == StudentGroup.group_id)
            .outerjoin(User, User.id == Group.teacher_id)
            .filter(StudentGroup.id.in_(ids), Student.org_id == self.org_id, Group.org_id == self.org_id)
            .all()
        )
        found = [m.id for m, *_ in rows]
        for membership, student, group, teacher in rows:
            self.members[membership.id] = (membership, student, group, teacher)
        self._loaded.update(ids)
        for mid in ids:
            self.payments.setdefault(mid, [])
            self.writeoffs.setdefault(mid, [])
            self.refunds.setdefault(mid, [])
            self.pauses.setdefault(mid, [])
            self.past_pauses.setdefault(mid, [])
            self.openings.setdefault(mid, None)
            self.t_in.setdefault(mid, [])
            self.t_out.setdefault(mid, [])
        if not found:
            return
        periods = membership_periods.periods_by_membership(self.db, found)
        self.periods.update(periods)
        for payment in self.db.query(StudentPayment).filter(
            StudentPayment.org_id == self.org_id, StudentPayment.membership_id.in_(found),
            StudentPayment.voided_at.is_(None), StudentPayment.kind == "payment",
        ):
            self.payments[payment.membership_id].append(payment)
            self._chained.append(payment)
        self._load_chains()
        for writeoff in self.db.query(StudentWriteoff).filter(
            StudentWriteoff.org_id == self.org_id, StudentWriteoff.membership_id.in_(found), StudentWriteoff.voided_at.is_(None)
        ):
            self.writeoffs[writeoff.membership_id].append(writeoff)
        for refund in self.db.query(StudentRefund).filter(
            StudentRefund.org_id == self.org_id, StudentRefund.membership_id.in_(found), StudentRefund.voided_at.is_(None)
        ):
            self.refunds[refund.membership_id].append(refund)
        entered: Dict[str, List[Tuple[datetime, str, Dict[str, Any]]]] = {}
        for pause in self.db.query(MembershipPause).filter(MembershipPause.org_id == self.org_id, MembershipPause.membership_id.in_(found)):      # Б11.30: ALL the pauses of the participation (the forms of one a human took off matter to the days of another)
            (self.pauses if pause.voided_at is None else self.past_pauses)[pause.membership_id].append(pause)
            entered[str(pause.id)] = []
        if entered:                                       # Б7.7 п. 5: the forms of the pauses in time are in the journal of decisions
            for action, at, snap in (self.db.query(GroupAudit.action, GroupAudit.created_at, GroupAudit.snapshot)
                                     .filter(GroupAudit.org_id == self.org_id, GroupAudit.group_id.in_({self.members[m][2].id for m in found}), GroupAudit.action.in_((AUDIT_PAUSE_SET, AUDIT_PAUSE_VOID)))
                                     .order_by(GroupAudit.created_at, GroupAudit.id)):
                snap = snap or {}
                if snap.get("pause_id") in entered:
                    entered[snap["pause_id"]].append((at, action, snap))
            self.pause_lines.update(entered)
        for opening in self.db.query(MembershipOpeningBalance).filter(
            MembershipOpeningBalance.org_id == self.org_id, MembershipOpeningBalance.membership_id.in_(found),
            MembershipOpeningBalance.voided_at.is_(None),
        ):
            self.openings[opening.membership_id] = opening
        self.load_marks([(self.members[m][0], self.members[m][2]) for m in found], periods)         # after the pauses (a lesson of a day of a pause is nobody's lesson)
        undone: Optional[Dict[UUID, Set[datetime]]] = None       # Б11.14 п. 1: read ONCE per list, and only when a piece of a participation falls out (an ordinary list has no new query)

        def undone_at(membership_id: UUID) -> Collection[datetime]:
            nonlocal undone
            if undone is None:
                undone = {}
                for (snap,) in (self.db.query(GroupAudit.snapshot).filter(GroupAudit.org_id == self.org_id, GroupAudit.group_id.in_({self.members[m][2].id for m in found}), GroupAudit.action == AUDIT_LEFT)):
                    snap = snap or {}
                    if snap.get("event") == "leave_undone" and snap.get("membership_id") and snap.get("left_at"):
                        undone.setdefault(UUID(str(snap["membership_id"])), set()).add(membership_periods.naive_utc(datetime.fromisoformat(snap["left_at"])))
            return undone.get(membership_id, ())

        for mid in found:
            self.chosen_days[mid] = {p.billing_from for p in periods.get(mid, []) if p.billing_from is not None and p.joined_at is not None and p.billing_from == ps.business_date(p.joined_at)}      # Х4: a day chosen on purpose = the day he joined
            self.stays[mid] = stays_of_membership(self.members[mid][0], periods.get(mid, []), self.marked_of(mid), self.today if mid in self.closing else None, undone_at, self.closing_at)
        touched: Set[Tuple[str, UUID]] = set()
        for t in self.db.query(MembershipTransfer).filter(
            MembershipTransfer.org_id == self.org_id, MembershipTransfer.voided_at.is_(None),
            or_(MembershipTransfer.from_membership_id.in_(found), MembershipTransfer.to_membership_id.in_(found)),
        ):
            self.transfers[t.id] = t
            if t.from_membership_id in self.members:
                self.out_at.setdefault((self.members[t.from_membership_id][2].id, t.at), {})[t.id] = t
            self._links_at.setdefault((t.student_id, t.at), {})[t.id] = t
            # a link is met again from its other end in a later hop: each side is indexed exactly once
            for side, mid, table in (("in", t.to_membership_id, self.t_in), ("out", t.from_membership_id, self.t_out)):
                if mid in self._loaded and (t.id, side) not in self._indexed:
                    self._indexed.add((t.id, side))
                    table[mid].append(t)
                    touched.add((side, mid))
        for side, mid in touched:
            (self.t_in if side == "in" else self.t_out)[mid].sort(key=self.link_key)
        if self._needs_lessons():
            self._load_counted([self.members[m][:3] for m in found])
        self._load_left_days(found, periods)       # after the counted lessons: for a package the day he left belongs to the group that COUNTED a lesson of his that day
        for mid in found:
            empty = [p for p in periods.get(mid, []) if mid in self.closing and p.left_at is None and p.joined_at is not None and ps.business_date(p.joined_at) == self.today
                     and stay_of_period(p, self.marked_of(mid), self.today, self.closing_at) is None]
            if empty:
                self._emptied[mid] = membership_periods.naive_utc(empty[0].joined_at)           # Money-2 У4 / Ф1: the closing will cancel the forgiveness that would stand as an advance - judged in ``load_facts`` when the prices are there

    def _load_chains(self) -> None:
        """Б11.1: a corrected or restored payment was entered when its FIRST record was: one read of the chains of the payments just loaded (``earlier_versions``: one query per step of a chain)."""
        from src.auth.payments_service import earlier_versions          # the reader of the chains lives with the payments (it imports this module: a local import)

        rows, self._chained = self._chained, []
        replaced = [p for p in rows if p.replaces_payment_id]
        before = earlier_versions(self.db, self.org_id, [p.replaces_payment_id for p in replaced]) if replaced else {}
        for p in rows:
            self.first_moment[p.id] = self.chain_start(p, before)

    @staticmethod
    def chain_start(p: Any, before: Dict[Any, StudentPayment]) -> datetime:
        """The moment of the first record of the chain that ends in ``p`` (``before`` = ``earlier_versions`` of it)."""
        moments = [p.created_at or datetime.min]
        cur, seen = before.get(p.replaces_payment_id) if p.replaces_payment_id else None, set()
        while cur is not None and cur.id not in seen:
            seen.add(cur.id)
            moments.append(cur.created_at or datetime.min)
            cur = before.get(cur.replaces_payment_id) if cur.replaces_payment_id else None
        return bl.chain_moment(moments)

    def _load_cancels(self, group_ids: Set[UUID]) -> None:
        """PAY-F: the lessons the CENTRE cancelled (``cancellation_kind = 'centre'``; a holiday, a move and an old cancellation have another kind or none) - one query.

        Only a lesson that is IN THE PRICE OF THE MONTH is kept: one of the regular schedule (the pattern, ``validFrom`` ignored - the very lessons the divisor counts) or the
        copy of a move; an extra one-off lesson was never part of the month's price, so its cancellation costs nothing."""
        wanted = group_ids - self._cancels_loaded
        for gid in wanted:
            self.cancels[gid] = []
        self._cancels_loaded |= wanted
        if not wanted:
            return
        since = self.settings.accounting_start.isoformat()
        found: Dict[UUID, List[Tuple[str, str]]] = {}
        made: Dict[Tuple[UUID, str, str], str] = {}
        for group_id, day, lesson_id, made_up_by in self.db.query(
            GroupAttendance.group_id, GroupAttendance.lesson_date, GroupAttendance.lesson_id, GroupAttendance.made_up_by,
        ).filter(
            GroupAttendance.org_id == self.org_id, GroupAttendance.group_id.in_(wanted), GroupAttendance.status == "cancelled",
            GroupAttendance.cancellation_kind == "centre", GroupAttendance.lesson_date >= since,
        ):
            found.setdefault(group_id, []).append((day, lesson_id or ""))
            if made_up_by:
                made[(group_id, day, lesson_id or "")] = made_up_by
        if made:
            self._load_makeups(made)
        moments = self._cancel_moments(wanted, since) if found else {}
        groups = {g.id: g for _, _, g, _ in self.members.values()}
        copies_of = self._cost_copies_of({gid: {lesson_id for _day, lesson_id in items} for gid, items in found.items() if gid in groups}, groups)      # wave C: one query for all the groups
        for group_id, items in found.items():
            group = groups.get(group_id)
            if group is None:
                continue
            last = max(date.fromisoformat(day) for day, _ in items)
            regular = {(o["occurrenceDate"], o["id"]) for o in self._occurrences(group, self.settings.accounting_start, last, pattern=True) if not o.get("isOneOff")}
            copies = copies_of.get(group_id, set())
            self.cancels[group_id] = [bl.CentreCancel(date.fromisoformat(day), lesson_id, entered=moments.get((group_id, day, lesson_id)) or datetime.min, start=self.starts_of(group, date.fromisoformat(day)).get(lesson_id))
                                      for day, lesson_id in items if (day, lesson_id) in regular or lesson_id in copies]

    def _cancel_moments(self, group_ids: Set[UUID], since: str) -> Dict[Tuple[UUID, str, str], datetime]:
        """R4 (Б7.8 шаг 5): the MOMENT a lesson became cancelled by the centre - one query of the journal of attendance for all the groups: the LAST record whose lesson was not cancelled before it
        (the cancel itself) or that turned the kind of the cancellation INTO ``centre`` (a holiday given back, a kind changed by hand).  A lesson cancelled in advance, when its row did not exist, has the record of its
        creation (``before_status`` is empty).  A lesson with no such record (a row older than the journal): the caller takes NO moment - «known always» by the general rule of a record without a stamp (Б11.6: the
        creation of the row is not the moment of the cancel - the row may be older than the cancel; the cancel then counts as known earlier, which only touches rows older than the journal)."""
        out: Dict[Tuple[UUID, str, str], datetime] = {}
        for group_id, day, lesson_id, before_status, details, moment in self.db.query(
            GroupAttendanceAudit.group_id, GroupAttendanceAudit.lesson_date, GroupAttendanceAudit.lesson_id, GroupAttendanceAudit.before_status, GroupAttendanceAudit.details,
            GroupAttendanceAudit.created_at,
        ).filter(
            GroupAttendanceAudit.org_id == self.org_id, GroupAttendanceAudit.group_id.in_(group_ids), GroupAttendanceAudit.after_status == "cancelled",
            GroupAttendanceAudit.lesson_date >= since,
        ):
            kind = details.get("cancellation_kind") if isinstance(details, dict) else None
            turned_to_centre = isinstance(kind, dict) and kind.get("to") == "centre"
            if before_status == "cancelled" and not turned_to_centre:
                continue
            key = (group_id, day, lesson_id or "")
            if key not in out or moment > out[key]:
                out[key] = moment
        return out

    def _cost_copies_of(self, wanted: Dict[UUID, Set[str]], groups: Dict[UUID, Group]) -> Dict[UUID, Set[str]]:
        """``{group id: the copies of a move among its ``wanted`` lesson ids whose cancellation costs the students}``: ONLY ``purpose = 'moved'`` (the copy of a regular lesson, which the month is priced by).  The copy of a move of an
        additional lesson or of a make-up is a one-off lesson of the other purpose: it was never in the price of the month (LESSONS 53).  One query for all the groups (wave C: it was one per group)."""
        candidates = {gid: {lesson_id for g, lesson_id in self._moved_copies(groups[gid]) if g == str(gid) and lesson_id in ids} for gid, ids in wanted.items()}
        candidates = {gid: copies for gid, copies in candidates.items() if copies}
        if not candidates:
            return {}
        out: Dict[UUID, Set[str]] = {}
        for gid, lesson_id in self.db.query(GroupScheduleOneOffLesson.group_id, GroupScheduleOneOffLesson.id).filter(
            GroupScheduleOneOffLesson.group_id.in_(list(candidates)), GroupScheduleOneOffLesson.id.in_(set().union(*candidates.values())), GroupScheduleOneOffLesson.purpose == "moved"):
            if lesson_id in candidates[gid]:
                out.setdefault(gid, set()).add(lesson_id)
        return out

    def _load_makeups(self, made: Dict[Tuple[UUID, str, str], str]) -> None:
        """#154: the facts of the make-ups of the cancelled lessons ``made`` (``{(group, day, lesson): make-up lesson id}``): the state of the make-up and - when it was held - the students it counted for
        (the very predicate of the package: in the roster, a mark of rule 4.3 and no confirmed excuse).  A few queries whatever the number of make-ups."""
        ids = set(made.values())
        gids = {k[0] for k in made}
        ones = {o.id: o for o in self.db.query(GroupScheduleOneOffLesson).filter(GroupScheduleOneOffLesson.id.in_(ids), GroupScheduleOneOffLesson.group_id.in_(gids)).all()}
        rows = {(r.group_id, r.lesson_id, r.lesson_date): r for r in self.db.query(GroupAttendance).filter(
            GroupAttendance.org_id == self.org_id, GroupAttendance.group_id.in_(gids), GroupAttendance.lesson_id.in_(ids)).all()}
        held_ids = [r.id for r in rows.values() if r.status == "completed"]
        confirmed = {(r.attendance_id, str(r.student_id)) for r in self.db.query(AttendanceExcuse.attendance_id, AttendanceExcuse.student_id).filter(
            AttendanceExcuse.org_id == self.org_id, AttendanceExcuse.attendance_id.in_(held_ids), AttendanceExcuse.status == "confirmed").all()} if held_ids else set()
        for (group_id, day, lesson_id), make_up in made.items():
            one = ones.get(make_up)
            row = rows.get((group_id, make_up, one.lesson_date)) if one is not None and one.group_id == group_id else None
            key = (group_id, date.fromisoformat(day), lesson_id)
            waiting = row is not None and row.status == "cancelled" and row.cancellation_kind == "unconfirmed"          # C12.1: a cancellation that WAITS for the owner moves nothing: the make-up counts as before it
            if one is None:
                self.makeups[key] = MakeupFacts("gone")
            elif one.lesson_date >= self.today.isoformat() and (row is None or row.status == "in_progress" or waiting):
                self.makeups[key] = MakeupFacts("ahead")      # still to come (or going on today)
            elif row is None or row.status == "in_progress" or waiting:
                self.makeups[key] = MakeupFacts("missed")      # the day has passed and the lesson was never closed (no row, or started and left open): «не проведена», the deduction stays; closed later, the facts lift it (LESSONS 54)
            elif row.status == "cancelled":
                self.makeups[key] = MakeupFacts("gone")
            else:
                records = row.records if isinstance(row.records, dict) else {}
                roster = {str(x.get("student_id")) for x in row.roster_snapshot if isinstance(x, dict) and x.get("student_id")} if isinstance(row.roster_snapshot, list) else set(records)
                lifted = frozenset(sid for sid in roster if ps.lesson_counts(mark=records.get(sid), excuse_status="confirmed" if (row.id, sid) in confirmed else None))
                self.makeups[key] = MakeupFacts("held", date.fromisoformat(one.lesson_date), lifted)

    def _cancels_for(self, mid: UUID, group: Group, student_id: UUID) -> Tuple[bl.CentreCancel, ...]:
        """The lessons the centre cancelled that are DEDUCTED from THIS student: those without a make-up, and those whose make-up does not count for him (he was not there, left the group, was on a pause,
        was excused with a confirmed excuse).  A function of the facts, per student - nothing is stored (LESSONS 18)."""
        sid = str(student_id)
        paused = {d for p in self.pauses.get(mid, []) for d in _days(p.first_day, p.last_day)} if any(k[0] == group.id for k in self.makeups) else set()
        out = []
        for cancel in self.cancels.get(group.id, ()):
            facts = self.makeups.get((group.id, cancel.day, cancel.lesson_id))
            if facts is not None and facts.lifts(sid, paused):
                continue
            out.append(cancel)
        return tuple(out)

    def _prices(self) -> None:
        self.books = pricing.load_books(
            self.db, {g.id for _, _, g, _ in self.members.values()}, list(self.members)
        )

    def _needs_lessons(self) -> bool:
        return any(r.mode == ps.LESSONS for r in self.settings.regimes)

    def _load_counted(self, members: Sequence[Tuple[StudentGroup, Any, Group]]) -> None:
        """The counted lessons of the given memberships (``self.counted``): the facts of the loaded ones and the days a student left the other memberships (``_load_left_days``)."""
        from .payments_service import PaymentService  # lazy: the service imports this module

        floor = min(
            (r.effective_from for r in self.settings.regimes if r.mode == ps.LESSONS), default=self.settings.accounting_start
        )
        since = max(floor, self.settings.accounting_start)
        ids = [m.id for m, _, _ in members]
        detail: Dict[UUID, List[tuple]] = {}
        PaymentService(self.db)._counted_lesson_dates(self.org_id, members, since=since, detail_out=detail)      # Б7.8 п. 2: the lessons of the days of a pause are IN the input - the ledger takes out the days of the pauses it knows (one place)
        asked = {r.effective_from for r in self.settings.regimes if r.defer and r.at is not None} | ({self.today} if self.preview else set())       # REGIME-PREVIEW правка 3 (А1): only the lessons of the day of a saving need their start by the schedule (today - only for the window: the saving it is about)
        groups = {m.id: g for m, _, g in members}
        starts: Dict[Tuple[UUID, date], Dict[str, datetime]] = {}
        for mid in ids:
            for day, lesson_id, _ in detail.get(mid, []):
                if day in asked and (groups[mid].id, day) not in starts:
                    starts[(groups[mid].id, day)] = self.starts_of(groups[mid], day)
        for mid in ids:
            self.counted[mid] = [bl.CountedLesson(day, str(lesson_id or ""), starts.get((groups[mid].id, day), {}).get(str(lesson_id or ""))) for day, lesson_id, _ in detail.get(mid, [])]

    def starts_of(self, group: Group, day: date) -> Dict[str, datetime]:
        """``{lesson id: start by the schedule}`` (naive UTC) of the lessons of the group on ``day``, on the schedule the loader has read once; a lesson whose time cannot be read is left out (``starts_in``)."""
        return starts_in(day, self._occurrences(group, day, day))

    # ---------------------------------------------------------------- the schedule (incomplete periods)

    def _read_schedule(self, group: Group) -> None:
        """The one-off lessons and the overrides of the loader's groups are read once (and again for the groups of a later portion)."""
        from .service import AuthService  # lazy: service is heavy

        seen = (len(self.members), len(self.other_groups))          # both only grow (a portion, ``_load_batch`` / the groups of the other memberships): the same size = the same members
        if group.id in self._scheduled and seen == self._schedule_seen:          # READY1-FIX-B 4.4: the group is read and nobody came since the last pass - no walk over the members
            return
        todo = [gid for gid in {g.id for _, _, g, _ in self.members.values()} | set(self.other_groups) | {group.id} if gid not in self._scheduled]
        if todo:            # Д-4: the loader is run in portions (the night reconciliation: 150 memberships at a time) - the groups of a later portion are read too, with their one-offs and overrides
            low = self.settings.accounting_start - timedelta(days=62)
            high = self.today + timedelta(days=SCHEDULE_HORIZON_DAYS)
            found = AuthService(self.db)._preload_schedule_data(todo, date_from=low, date_to=high)
            if self._schedule is None:
                self._schedule = found
            else:
                self._schedule.one_offs.update(found.one_offs)
                self._schedule.overrides.update(found.overrides)
            self._scheduled.update(todo)
        self._schedule_seen = seen          # after the read: a failed read leaves the next ask to walk again

    def _occurrences(self, group: Group, start: date, end: date, *, pattern: bool = False) -> List[Dict[str, Any]]:
        """The resolved lessons of ``group`` in ``start .. end`` (cancelled ones included; ``pattern=True``: the FULL schedule pattern, the ``validFrom`` of the slots ignored)."""
        from .service import AuthService  # lazy: service is heavy

        self._read_schedule(group)
        if pattern:
            from . import schedule_rules

            with schedule_rules.ignoring_valid_from():
                return AuthService(self.db)._resolved_occurrences_for_group(group, date_from=start, date_to=end, preloaded=self._schedule)
        return AuthService(self.db)._resolved_occurrences_for_group(group, date_from=start, date_to=end, preloaded=self._schedule)

    def _lesson_days(self, group: Group, start: date, end: date, *, pattern: bool = False, regular: bool = False) -> List[date]:
        """The lessons of ``group`` in ``start .. end`` (the days of ``_lesson_starts``, one entry per lesson); the filters are described there."""
        return [date.fromisoformat(item["occurrenceDate"]) for item in self._lesson_items(group, start, end, pattern=pattern, regular=regular)]

    def _lesson_starts(self, group: Group, start: date, end: date, *, pattern: bool = False, regular: bool = False) -> List[Tuple[date, Optional[datetime]]]:
        """THE one source of «the lessons of ``group`` in ``start .. end``» WITH their start (TRANSFER-PRORATION А1): ``(day, start by the schedule)`` - the start is the one ``occurrence_start`` reads (naive UTC, the clock of ``Stay.left_at``),
        ``None`` when it cannot be read.  The lessons are those of ``_lesson_days`` (the same list, ``_lesson_items``)."""
        key = ("starts", group.id, start, end, pattern, regular)
        if key not in self._lesson_days_cache:
            self._lesson_days_cache[key] = [(date.fromisoformat(item["occurrenceDate"]), _start_of(item)) for item in self._lesson_items(group, start, end, pattern=pattern, regular=regular)]
        return self._lesson_days_cache[key]

    def _lesson_items(self, group: Group, start: date, end: date, *, pattern: bool = False, regular: bool = False) -> List[Dict[str, Any]]:
        """The resolved lessons of ``group`` in ``start .. end`` that COUNT for a share (the one filter of ``_lesson_days`` and ``_lesson_starts``).  ``pattern=True``: the group's FULL schedule pattern, ignoring the ``validFrom`` of the slots - the
        denominator of the proration of a partial period (a partial month costs price x the student's lessons / the lessons of a full month by the schedule,
        also for a group created mid-month).  The numerator (``pattern=False``) counts only real lessons.  Archive intervals are real absence of the group:
        they cut the numerator only (PAY-TAILS R7: the full month is the denominator, the archive of a group never changes the charge of a closed stay).  ``regular=True`` (PAY-F, a cell of the «Общий месяц» from ``REGULAR_SCHEDULE_FROM``): the extra one-off lessons are left out, in the numerator and in the
        denominator alike (a copy of a move is left out in every case, a cancelled regular lesson stays)."""
        key = ("items", group.id, start, end, pattern, regular)
        if key in self._lesson_days_cache:
            return self._lesson_days_cache[key]
        # LOGIC-A (S-4, decision 3): a lesson the CENTRE cancelled still counts - the month costs the same, so the share of an incomplete
        # first period never depends on cancellations (and a late cancellation no longer rewrites a closed charge)
        occurrences = self._occurrences(group, start, end, pattern=pattern)
        # LOGIC-B2 (decision 3, neutral move): a lesson moved by a substitution decision = the CANCELLED original (counted above) + a one-off copy;
        # the copy is left out, so a move never changes the share of an incomplete first period
        moved = self._moved_copies(group)
        found = [item for item in occurrences
                 if not (item.get("isOneOff") and ((str(group.id), str(item["id"])) in moved or regular or item.get("purpose") in ("extra", "makeup")))]      # #154: an additional lesson / a make-up (its cancelled lesson is counted) change nothing
        self._lesson_days_cache[key] = found
        return found

    def _facts_of(self, group: Group) -> sc.GroupFacts:
        """LEDGER-FREEZE А1: the facts the composition of ``group`` is made from - when each slot was written down (the line ``lesson_added``), the stops of the slots as they were written (the lines ``recurring_end``) and the
        revisions; the journals of ALL the groups the loader has read are asked at once (two queries), the revisions are the ones ``_occurrences`` has already read."""
        if group.id not in self._group_facts:
            self._read_schedule(group)      # the overrides of the group are in ``self._schedule``
            wanted = [gid for gid in self._scheduled if gid not in self._audited]
            added: Dict[UUID, Dict[str, datetime]] = {gid: {} for gid in wanted}
            stops: Dict[UUID, Dict[str, List[Tuple[datetime, str]]]] = {gid: {} for gid in wanted}
            if wanted:
                for group_id, snapshot, at in self.db.query(GroupAudit.group_id, GroupAudit.snapshot, GroupAudit.created_at).filter(
                        GroupAudit.org_id == self.org_id, GroupAudit.action == sc.AUDIT_LESSON_ADDED, GroupAudit.group_id.in_(wanted)):
                    lesson_id = (snapshot or {}).get("lessonId")
                    if lesson_id and at is not None:
                        at = membership_periods.naive_utc(at)
                        added[group_id][lesson_id] = min(at, added[group_id].get(lesson_id, at))
                lines: Dict[UUID, Dict[str, Dict[str, List[Tuple[datetime, Any]]]]] = {gid: {} for gid in wanted}
                for group_id, lesson_id, scope, effective, at, after in self.db.query(GroupScheduleAudit.group_id, GroupScheduleAudit.lesson_id, GroupScheduleAudit.scope, GroupScheduleAudit.effective_date, GroupScheduleAudit.created_at,
                                                                                        GroupScheduleAudit.after_payload).filter(
                        GroupScheduleAudit.org_id == self.org_id, GroupScheduleAudit.scope.in_(("recurring_end", "recurring")), GroupScheduleAudit.group_id.in_(wanted)):
                    written = membership_periods.naive_utc(at) if at is not None else datetime.min
                    if scope == "recurring_end":
                        stops[group_id].setdefault(lesson_id, []).append((written, effective))
                    else:           # Р1: the revisions of the day / the time of a slot as they were WRITTEN (the row of a date is rewritten in place; the journal keeps every version)
                        lines[group_id].setdefault(lesson_id, {}).setdefault(effective, []).append((written, after))
                self._audited.update(wanted)
                self._audit_rows.update({gid: (added[gid], stops[gid], lines[gid]) for gid in wanted})
            added_of, stops_of, lines_of = self._audit_rows.get(group.id, ({}, {}, {}))
            overrides = self._schedule.overrides.get(group.id, []) if self._schedule is not None else []
            self._group_facts[group.id] = sc.facts_of(group, added_of, stops_of, overrides, lines_of)
        return self._group_facts[group.id]

    def series_rows(self, group: Group) -> Dict[str, Tuple[str, Optional[datetime]]]:
        """LEDGER-FREEZE В1: the decisions of the students about the weekly slots of ``group`` - ``{slot id: (students, students_at)}`` (the table ``lesson_series_decisions``; ONE query for all the groups the loader has read)."""
        if group.id not in self._series_rows:
            self._read_schedule(group)
            wanted = [gid for gid in self._scheduled if gid not in self._series_rows]
            for gid in wanted:
                self._series_rows[gid] = {}
            for row in self.db.query(LessonSeriesDecision).filter(LessonSeriesDecision.org_id == self.org_id, LessonSeriesDecision.group_id.in_(wanted)):
                self._series_rows[row.group_id][row.lesson_id] = (row.students, membership_periods.naive_utc(row.students_at) if row.students_at is not None else None)
            for (gid, slot), moment in self.series_assume.items():
                if gid in self._series_rows:
                    self._series_rows[gid][slot] = ("paid", moment)
        return self._series_rows.get(group.id, {})

    def _paid_slots_of(self, gid: UUID) -> Set[str]:
        """The slots of group ``gid`` whose series is read as «платно» from a moment (``series_rows``)."""
        return {slot for slot, (students, at) in self._series_rows.get(gid, {}).items() if students == "paid" and at is not None}

    def _series_groups(self, group: Group) -> List[UUID]:
        """READY1-FIX-B 3.4: ``group`` and every group the loader has read the series of that has a «платно» slot and whose series facts are not read yet - they are read in ONE query each (not one per group)."""
        return [gid for gid in dict.fromkeys([group.id, *self._series_rows]) if gid not in self._series_facts and (gid == group.id or self._paid_slots_of(gid))]

    def _series_cancelled(self, group: Group) -> Set[Tuple[str, str]]:
        """``{(day, lesson id)}`` of the lessons of ``group`` the centre cancelled (any day): read for all the groups with a «платно» series at once."""
        if group.id not in self._series_facts:
            todo = self._series_groups(group)
            found: Dict[UUID, Set[Tuple[str, str]]] = {gid: set() for gid in todo}
            for gid, day, lesson_id in self.db.query(GroupAttendance.group_id, GroupAttendance.lesson_date, GroupAttendance.lesson_id).filter(
                    GroupAttendance.org_id == self.org_id, GroupAttendance.group_id.in_(todo), GroupAttendance.status == "cancelled"):
                found[gid].add((day, lesson_id or ""))
            self._series_facts.update(found)
        return self._series_facts[group.id]

    def _copies_of_slots(self, group: Group, slots: Set[str]) -> Dict[str, str]:
        """LEDGER-FREEZE В3: ``{one-off lesson id: the slot it stands for}`` of the lessons of ``group`` that carry a slot of ``slots`` on - the COPY of a move (``purpose = 'moved'``: the request that moved it names the lesson) and the MAKE
        of a cancelled lesson (``made_up_lesson_id``).  A copy and a make-up inherit the decision of the series of their lesson.  Read for all the groups with a «платно» series at once (READY1-FIX-B 3.4), then cut to the slots asked."""
        if group.id not in self._series_copies or not set(slots) <= self._series_copies[group.id][0]:          # not read yet, or read for other slots only: read (this group alone in the second case)
            todo = [gid for gid in dict.fromkeys([group.id, *self._series_rows]) if gid not in self._series_copies and (gid == group.id or self._paid_slots_of(gid))] if group.id not in self._series_copies else [group.id]
            wanted = set(slots).union(*(self._paid_slots_of(gid) for gid in todo), *((self._series_copies[gid][0] for gid in todo if gid in self._series_copies)))
            made: Dict[UUID, List[Tuple[str, str]]] = {gid: [] for gid in todo}
            moved: Dict[UUID, List[Tuple[str, str]]] = {gid: [] for gid in todo}
            for gid, lesson_id, made_up in self.db.query(GroupScheduleOneOffLesson.group_id, GroupScheduleOneOffLesson.id, GroupScheduleOneOffLesson.made_up_lesson_id).filter(
                    GroupScheduleOneOffLesson.group_id.in_(todo), GroupScheduleOneOffLesson.purpose == "makeup", GroupScheduleOneOffLesson.made_up_lesson_id.in_(list(wanted))):
                made[gid].append((lesson_id, made_up))
            for gid, moved_to, original in self.db.query(LessonSubstitutionRequest.group_id, LessonSubstitutionRequest.moved_to_lesson_id, LessonSubstitutionRequest.lesson_id).filter(
                    LessonSubstitutionRequest.group_id.in_(todo), LessonSubstitutionRequest.status == "rescheduled", LessonSubstitutionRequest.moved_to_lesson_id.isnot(None), LessonSubstitutionRequest.lesson_id.in_(list(wanted))):
                moved[gid].append((moved_to, original))
            self._series_copies.update({gid: (wanted, made[gid], moved[gid]) for gid in todo})
        key = ("copies", group.id, tuple(sorted(slots)))
        if key not in self._lesson_days_cache:
            _covered, made_rows, moved_rows = self._series_copies[group.id]
            found: Dict[str, str] = {}
            for lesson_id, made_up in made_rows:
                if made_up in slots:
                    found[lesson_id] = made_up
            for moved_to, original in moved_rows:
                if original in slots:
                    found[moved_to] = original
            self._lesson_days_cache[key] = found
        return self._lesson_days_cache[key]

    def _days_off(self, start: date, end: date) -> List[Tuple[date, date, datetime]]:
        """LEDGER-FREEZE В, п. 8 / Д11: the LIVE days off of the centre (``org_days_off``) that touch ``start .. end``: ``(first day, last day, the moment it was written (naive UTC))``.  A lesson of a new series that such a day off WOULD ca
        is not in the piece «Новые уроки» (the book does not charge a day off; the cancellation
        rows of the day off are written AFTER the writing of a slot, so the INPUT of the book has to know the day by itself: the probe, the answer of the adding and the account after the writing then give one number)."""
        if self._days_off_all is None:          # READY1-FIX-B 3.4: the live days off of the centre are few: ONE query, then cut to the range asked
            self._days_off_all = [(first, last, written) for first, last, written in self.db.query(OrgDayOff.date_from, OrgDayOff.date_to, OrgDayOff.created_at).filter(OrgDayOff.org_id == self.org_id, OrgDayOff.voided_at.is_(None))]
        return [(first, last, written) for first, last, written in self._days_off_all if last >= start and first <= end]

    def series_lessons(self, group: Group, start: date, end: date) -> List[bl.SeriesLesson]:
        """LEDGER-FREEZE В2: the lessons of ``group`` in ``start .. end`` of the weekly series whose decision for the students is «платно», for the piece «Новые уроки» of the book: the regular lessons of the slot, the copy of a move
        and the make-up of such a lesson (they stand for it); a lesson the centre cancelled (any kind of cancellation: the original of a move too) is not given."""
        paid = {slot: at for slot, (students, at) in self.series_rows(group).items() if students == "paid" and at is not None}
        if not paid:
            return []
        key = ("series", group.id, start, end)
        if key not in self._lesson_days_cache:
            cancelled = {(day, lesson_id) for day, lesson_id in self._series_cancelled(group) if start.isoformat() <= day <= end.isoformat()}
            copies = self._copies_of_slots(group, set(paid))
            off = self._days_off(start, end)
            journal = {(day, lesson_id or "") for day, lesson_id in self.db.query(GroupAttendance.lesson_date, GroupAttendance.lesson_id).filter(      # a row of the journal in ANY status decides the lesson (held, going, cancelled: the usual way)
                GroupAttendance.org_id == self.org_id, GroupAttendance.group_id == group.id, GroupAttendance.lesson_date >= start.isoformat(), GroupAttendance.lesson_date <= end.isoformat())} if off else set()
            out: List[bl.SeriesLesson] = []
            for item in self._occurrences(group, start, end):
                lesson_id = str(item["id"])
                slot = copies.get(lesson_id) if item.get("isOneOff") else lesson_id
                if slot not in paid or (item["occurrenceDate"], lesson_id) in cancelled:
                    continue
                day, began = date.fromisoformat(item["occurrenceDate"]), _start_of(item)
                if off and not item.get("isOneOff") and (item["occurrenceDate"], lesson_id) not in journal and began is not None and any(first <= day <= last and began > written for first, last, written in off):
                    continue          # Д11: a day off written BEFORE the lesson began and the lesson has no row of the journal: it is the lesson the day off cancels (or would cancel) - the book does not charge it (the cancellations of the day off are written a moment later);
                                      # a lesson that began before the day off was written, a one-off lesson (a copy of a move, a make-up) and a lesson with a row of the journal are decided by the journal and the usual cancellation
                out.append(bl.SeriesLesson(slot, lesson_id, day, began, paid[slot]))
            self._lesson_days_cache[key] = out
        return self._lesson_days_cache[key]

    def series_plan(self, group: Group, slot: str, moment: datetime, start: date, end: date) -> List[Tuple[date, Optional[datetime]]]:
        """Р1: the lessons of the slot ``slot`` of ``group`` in ``start .. end`` by the schedule that stood at ``moment`` (the decision «платно»): the journal of the revisions and of the stops (``schedule_composition.slot_lessons``)."""
        key = ("plan", group.id, slot, moment, start, end)
        if key not in self._lesson_days_cache:
            self._lesson_days_cache[key] = sc.slot_lessons(self._facts_of(group), slot, moment, start, end, occurrence_start)
        return self._lesson_days_cache[key]

    def composition(self, group: Group, moment: datetime, closed_at: Optional[datetime]) -> bl.Composition:
        """LEDGER-FREEZE А1.8: THE composition of the lessons of ``group`` for a period whose agreement was made at ``moment`` (``bl.agreement``): the one function the numerator, the denominator, the price of a lesson of a deduction
        and the cancellations of regular lessons are read from.  Memoised by the agreement."""
        transfer, chain_end = self._chain_end(group, closed_at)
        key = ("composition", group.id, moment, closed_at, transfer, chain_end)
        if key not in self._lesson_days_cache:
            self._lesson_days_cache[key] = sc.composition_of(
                self._facts_of(group), moment, closed_at, lambda a, b, regular, pattern, _g=group: self._lesson_items(_g, a, b, pattern=pattern, regular=regular), _start_of, occurrence_start, self._template_memo, group.id,
                by_transfer=transfer, chain_closed_at=chain_end)
        return self._lesson_days_cache[key]

    def _chain_end(self, group: Group, closed_at: Optional[datetime]) -> Tuple[bool, Optional[datetime]]:
        """ALGO-94 (theory 14.3): ``(closed by a transfer?, the moment the chain of transfers ended)`` of the stay of ``group`` that closed at ``closed_at`` (naive UTC).  The links that carry that very instant of the closing are looked up by
        ``(group, instant)`` (``out_at``, filled where the transfers are read).  Then forward in time, stay by stay: the stay a link OPENED (its period begins at the instant of the link) is still open - the chain is open (``None``: the
        schedule as it stands now); it was closed by a leaving - the chain ended at that moment (a leaving a cancel took back is no end: the next period of the membership goes on); it was closed by another transfer - on to that link.  The moment
        is read from the PERIODS of the membership, not from ``stays`` (a stay of no day, left the same evening, is not there).  A link whose new stay is not known (beyond the hops of the loader) is an open end."""
        if closed_at is None:
            return False, None
        links = self.out_at.get((group.id, closed_at))
        if not links:
            return False, None
        ends: List[Optional[datetime]] = []
        for link in links.values():
            ends.append(self._end_after(link, {link.id}))
        return True, (None if None in ends else max(ends))

    def _end_after(self, link: MembershipTransfer, seen: Set[UUID]) -> Optional[datetime]:
        periods = self.periods.get(link.to_membership_id)
        if link.to_membership_id not in self.members or periods is None:
            return None
        at = membership_periods.naive_utc(link.at)
        index = next((i for i, p in enumerate(periods) if p.joined_at is not None and membership_periods.naive_utc(p.joined_at) == at), None)
        if index is None:
            return None
        undone = self._undone_of(self.members[link.to_membership_id][2].id).get(link.to_membership_id, ())
        while index < len(periods):
            left = periods[index].left_at
            if left is None:
                return None
            left = membership_periods.naive_utc(left)
            if left in undone and index + 1 < len(periods):
                index += 1
                continue
            onward = [t for t in self.t_out.get(link.to_membership_id, []) if t.at == left and t.id not in seen and t.at >= link.at]
            if onward:
                ends = [self._end_after(t, seen | {t.id}) for t in onward]
                return None if None in ends else max(ends)
            return left
        return None

    def _undone_of(self, group_id: UUID) -> Dict[UUID, Set[datetime]]:
        """The moments of the leavings of a group that a cancel took back (``leave_undone`` in the journal of the group), per membership - read once per group."""
        if group_id not in self._undone_by_group:
            found: Dict[UUID, Set[datetime]] = {}
            for (snap,) in self.db.query(GroupAudit.snapshot).filter(GroupAudit.org_id == self.org_id, GroupAudit.group_id == group_id, GroupAudit.action == AUDIT_LEFT):
                snap = snap or {}
                if snap.get("event") == "leave_undone" and snap.get("membership_id") and snap.get("left_at"):
                    found.setdefault(UUID(str(snap["membership_id"])), set()).add(membership_periods.naive_utc(datetime.fromisoformat(snap["left_at"])))
            self._undone_by_group[group_id] = found
        return self._undone_by_group[group_id]

    def composition_on(self, group: Group, stays: Sequence[bl.Stay], day: date) -> bl.Composition:
        """The composition of the period that holds ``day`` of a student with these ``stays`` (the readers of the loader that ask «has the group lessons around this day»: ``by_moments``, ``_holds_day``): the period of a fixed billing
        day is its cell, a personal one is taken from ``day``."""
        regime = bl.regime_at(self.settings.regimes, day)
        start = ps.billing_period_start(day, regime.billing_day) if regime.mode == ps.CALENDAR and regime.anchor == ps.FIXED_DAY else day
        return self.composition(group, *bl.agreement(stays, start, day))

    def _moved_copies(self, group: Group) -> Set[Tuple[str, str]]:
        """``{(group id, lesson id)}`` of the one-off copies that a decision «перенос» of LOGIC-B2 made (loaded for all the loader's groups at once)."""
        if group.id not in self._moved_one_offs:
            from .payroll_hooks import moved_one_off_lesson_keys

            todo = [gid for gid in {g.id for _, _, g, _ in self.members.values()} | set(self.other_groups) | {group.id} if gid not in self._moved_one_offs]
            found = moved_one_off_lesson_keys(self.db, todo)
            for gid in todo:
                self._moved_one_offs[gid] = {k for k in found if k[0] == str(gid)}
        return self._moved_one_offs[group.id]

    # ---------------------------------------------------------------- the forecast of a package (PAY-F, part 1)

    def forecasts(self, entries: Sequence["MembershipLedger"]) -> Dict[UUID, Optional[date]]:
        """«Хватит до ~ДД.ММ» of the memberships in the lessons mode: the day of the N-th FUTURE lesson of the student, N = the lessons he has paid and not yet had.

        The future lessons are those of the group's schedule from today on: without the cancelled ones (a holiday, a sick teacher; a lesson that was moved counts at its
        new date: the original is cancelled, the copy is a one-off lesson), without the days of the student's pause and without the lessons already counted.  ``None``:
        not a package, nothing left (the package is over), the student is not in the group, or the schedule does not reach that far.  It is a promise of the
        schedule, not of the money - the front says «по расписанию»."""
        wanted = [e for e in entries if e.ledger.mode == bl.LESSONS and e.ledger.lessons is not None and e.ledger.lessons.left > 0
                  and e.membership.is_active and e.group.status == "active"]
        out: Dict[UUID, Optional[date]] = {e.membership.id: None for e in entries}
        if not wanted:
            return out
        horizon = self.today + timedelta(days=FORECAST_DAYS)
        gids = {e.group.id for e in wanted}
        cancelled: Dict[UUID, Set[Tuple[str, str]]] = {gid: set() for gid in gids}
        for group_id, day, lesson_id in self.db.query(GroupAttendance.group_id, GroupAttendance.lesson_date, GroupAttendance.lesson_id).filter(
            GroupAttendance.org_id == self.org_id, GroupAttendance.group_id.in_(gids), GroupAttendance.status.in_(("cancelled", "completed")),
            GroupAttendance.lesson_date >= self.today.isoformat(), GroupAttendance.lesson_date <= horizon.isoformat(),
        ):
            cancelled[group_id].add((day, lesson_id or ""))
        upcoming: Dict[UUID, List[Tuple[date, str]]] = {}
        for e in wanted:
            if e.group.id not in upcoming:
                upcoming[e.group.id] = sorted(
                    (date.fromisoformat(o["occurrenceDate"]), o["id"]) for o in self._occurrences(e.group, self.today, horizon)
                    if (o["occurrenceDate"], o["id"]) not in cancelled[e.group.id] and o.get("purpose") != "extra")      # #154: an additional lesson does not spend the package
            held = {(c.day, c.lesson_id) for c in e.ledger.counted}
            paused = {d for p in e.pauses for d in _days(p.first_day, p.last_day)}
            begin = e.ledger.first_billable or self.today          # Money-2 С2: the package counts lessons from «Оплата с», so the forecast does too (a lesson before it is nobody's)
            coming = [d for d, lesson_id in upcoming[e.group.id] if (d, lesson_id) not in held and d not in paused and d >= begin]
            left = e.ledger.lessons.left
            out[e.membership.id] = coming[left - 1] if len(coming) >= left else None
        return out

    # ---------------------------------------------------------------- inputs

    def _load_other_pauses(self, ids: Sequence[UUID]) -> None:
        """ALGO-77: the live pauses of the participations of the student that are not loaded as facts - ONE query, only when the student has such participations (a centre where every student has one group pays nothing).  Whatever the
        participation is (open, closed, of an archived group or student): its pause decides the same day of leaving in the list of the centre, so it decides it in every single read."""
        wanted = [i for i in ids if i not in self._loaded and i not in self._other_pauses_read]
        if not wanted:
            return
        self._other_pauses_read.update(wanted)
        for mid in wanted:
            self.other_pauses.setdefault(mid, [])
        for pause in self.db.query(MembershipPause).filter(MembershipPause.org_id == self.org_id, MembershipPause.membership_id.in_(wanted), MembershipPause.voided_at.is_(None)):
            self.other_pauses[pause.membership_id].append(pause)

    def pause_days_of(self, mid: UUID) -> Set[date]:
        """THE one answer «which days of this participation are days of its live pause», for a participation loaded as facts (``pauses``) and for one that is only the OTHER participation of a student (``other_pauses``).  ``_holds_day`` and
        ``load_marks`` ask it: the day he left a group that was on a pause that day belongs to nobody, and every reader (the list, the window, the record, the night portions) must say the same."""
        if mid not in self._loaded:
            self._load_other_pauses([mid])          # ALGO-72 Д3: a participation nobody read is READ, not answered «no pauses» (a no-op for one that was read)
        pauses = self.pauses.get(mid, []) if mid in self._loaded else self.other_pauses.get(mid, [])
        return {d for p in pauses for d in _days(p.first_day, p.last_day)}

    def _load_left_days(self, found: List[UUID], periods: Dict[UUID, list]) -> None:
        """Money-1 G-8: the days a student left a group of the centre, for EVERY group of his (the other memberships are not loaded as facts, one query for their periods)."""
        students = {self.members[mid][1].id for mid in found}
        rows = self.db.query(StudentGroup, Group).join(Group, Group.id == StudentGroup.group_id).filter(StudentGroup.student_id.in_(students), Group.org_id == self.org_id).all()      # Р-10: the groups come with the memberships, and only the groups of THIS centre
        self.other_groups.update({g.id: g for _, g in rows})          # their lessons are loaded together with the lessons of the loaded groups (``_occurrences``, ``_moved_copies``)
        periods = {**periods, **membership_periods.periods_by_membership(self.db, [m.id for m, _ in rows if m.id not in periods])}
        self._load_other_pauses([m.id for m, _ in rows])          # BEFORE ``load_marks``: it keeps the first result of a participation (``self.marks``)
        self.load_marks([(m, g) for m, g in rows], periods)
        if self._needs_lessons():
            self._load_counted([(m, None, g) for m, g in rows if m.id not in self.counted])
        for membership, group in rows:
            its_stays = stays_of_membership(membership, periods.get(membership.id, []), self.marked_of(membership.id), self.today if membership.id in self.closing else None, close_at=self.closing_at)
            runs = bl.merge_stays(its_stays)      # PAY-TAILS Б5.2: the stay that is being closed TODAY holds today (the window sees what the record will see: the day is not paid twice)
            for run in runs:
                # G-8b / Р-6: the day he left belongs to that group only when it really charges the day (a stay of one day without a lesson charges nothing, G-7)
                if run[1] is not None and not bl.lessonless_day(lambda a, b, _g=group: self._lesson_days(_g, a, b), run) and self._holds_day(group, run[1], membership.id, its_stays):
                    self.left_days.setdefault(membership.student_id, {}).setdefault(membership.id, set()).add(run[1])
                    self.left_names.setdefault(membership.student_id, {}).setdefault(run[1], set()).add(group.name)
                elif run[1] is not None and not bl.lessonless_day(lambda a, b, _g=group: self._lesson_days(_g, a, b), run) and self.by_moments(group, run[1], its_stays):
                    self.left_by_moment.setdefault(membership.student_id, {}).setdefault(membership.id, set()).add(run[1])         # А3: the old group meets the next stay at the MOMENT (it keeps no day): the next stay of that day opens at its own moment

    def forgiveness_to_cancel(self, mid: UUID, opened: datetime) -> Set[UUID]:
        """Money-2 Ф1 by the MOMENT of the record (Б11.19 п. 3): of the live forgivenesses of a membership whose last piece of the stay is of NO day (it is already closed in the load, or is judged as closed by ``closing``) - the ids
        that the closing cancels: the ones ENTERED not before the piece was opened (``opened`` - the moment it was opened: a record made before the return is a record of the real stay) and that the account AFTER the closing does not
        use at all (the sum of their placings is 0 - the ledger itself says it, so the order of the buttons does not matter).  A forgiveness that covers the REAL debt of an earlier stay, or part of it, is left (the account shows
        «used N of M»).  The latest record is tried first.  ONE function for the record (``leave_service.cancel_forgiveness_of_empty_stay``) and the window (``closing``)."""
        mine = list(self.writeoffs.get(mid, []))
        cands = sorted((w for w in mine if (w.created_at or datetime.min) >= opened), key=lambda w: (w.created_at or datetime.min, str(w.id)), reverse=True)
        gone: Set[UUID] = set()
        try:
            for w in cands:
                self.writeoffs[mid] = [x for x in mine if x.id not in gone]
                self.reset_transfer_memos()
                inp = self.build_input(mid)
                if inp is not None and sum(a.amount for a in bl.run_ledger(bl.sliced_input(inp, self.today)).allocations if a.credit_id == str(w.id)) == 0:
                    gone.add(w.id)
        finally:
            self.writeoffs[mid] = mine
            self.reset_transfer_memos()
        return gone

    def reset_transfer_memos(self) -> None:
        """The sums of the transfers (``x_of``) and the accounts they were measured by (``explain_transfer``) depend on the facts of the load: whoever changes a fact (a probe, a payment taken out) forgets them here, both at once."""
        self._x_memo.clear()
        self._cut_memo.clear()

    def marked_of(self, mid: UUID) -> "_Marked":
        """Money-2 У3: ``day -> the student has a COUNTED mark of a lesson of this membership that day`` (the one predicate of the package, ``PaymentService._counted_lesson_dates``); ``.between(joined, left)`` - А7: a stay of one day in a CALENDAR
        mode by the lessons of the schedule between its two moments."""
        return _Marked(self, mid)

    def group_of_membership(self, mid: UUID) -> Optional[Group]:
        """The group of a membership for the rule of a stay of one day: the loaded member, else the one ``load_marks`` was given, else read (never a silent fall back to the mark because nobody told the loader the group)."""
        found = self.members.get(mid)
        if found is not None:
            return found[2]
        if mid not in self.mark_groups:
            membership = self.db.get(StudentGroup, mid)
            self.mark_groups[mid] = self.db.get(Group, membership.group_id) if membership is not None else None
        return self.mark_groups[mid]

    def came_back_from(self, day: date) -> Dict[UUID, List[datetime]]:
        """The memberships the student was transferred OUT of on ``day`` by a transfer that cancelled the leaving of the group he came back to (the line ``leave_undone`` of the journal names them in ``coming_from``), with the MOMENTS of those
        transfers (the stamp of the line, naive UTC) - read once per day."""
        if day not in self._back_cache:
            since = datetime.combine(day - timedelta(days=1), datetime.min.time())        # naive UTC: the business day (+5 h) lies inside the three days from here
            rows = self.db.query(GroupAudit.snapshot, GroupAudit.created_at).filter(GroupAudit.org_id == self.org_id, GroupAudit.action == AUDIT_LEFT, GroupAudit.created_at >= since, GroupAudit.created_at < since + timedelta(days=3))
            found: Dict[UUID, List[datetime]] = {}
            for snap, stamp in rows:
                if (snap or {}).get("event") == "leave_undone":
                    for x in (snap or {}).get("coming_from") or ():
                        found.setdefault(UUID(str(x)), []).append(membership_periods.naive_utc(stamp))
            self._back_cache[day] = found
        return self._back_cache[day]

    def closed_by_cancelling_transfer(self, mid: UUID, day: date, left_at: datetime) -> bool:
        """П8 Ф3: was the stay of ``mid`` that ended at ``left_at`` (naive UTC) closed by a transfer that cancelled a leaving?  The stamp of the line ``leave_undone`` IS the moment of that transfer (``try_undo`` writes it with ``at=now``, the ``now_dt`` the stay was closed with): EXACT equality, whatever the speed of the request (TRANSFER-PRORATION В1)."""
        return any(stamp == left_at for stamp in self.came_back_from(day).get(mid, ()))

    def by_moments(self, group: Group, day: date, stays: Sequence[bl.Stay]) -> bool:
        """TRANSFER-PRORATION А0/А3: is the stay of ``group`` on ``day`` cut by the MOMENTS of its lessons - a calendar mode (the personal or the common month) of a group that has a schedule?  Else (a package: the counted lessons; a group with no
        schedule: days) the old rule of the day stays."""
        return bl.regime_at(self.settings.regimes, day).mode == ps.CALENDAR and bool(self.composition_on(group, stays, day).pattern(day - timedelta(days=BY_MOMENTS_WINDOW_DAYS), day + timedelta(days=BY_MOMENTS_WINDOW_DAYS), False))      # А1.8: the lessons of the composition of the student's period

    def load_marks(self, pairs: Sequence[Tuple[StudentGroup, Group]], periods: Dict[UUID, list]) -> None:
        """Money-2 У3: the counted marks of the ONE-DAY stays (opened and closed on one business day, or the open one that is being closed today) - ONE query of the lessons of those days for all the
        memberships of the load, not one per stay; a stay of one day with such a mark charges its day (``stay_of_period``)."""
        from .payments_service import PaymentService  # lazy: the service imports this module

        wanted: Dict[UUID, Set[date]] = {}
        for membership, group in pairs:
            self.mark_groups.setdefault(membership.id, group)
            if membership.id in self.marks:
                continue
            self.marks[membership.id] = set()
            for p in periods.get(membership.id, ()):
                joined = ps.business_date(p.joined_at) if p.joined_at else None
                end = ps.business_date(p.left_at) if p.left_at else (self.today if membership.id in self.closing else None)
                if joined is not None and joined == end:
                    wanted.setdefault(membership.id, set()).add(joined)
        if not wanted:
            return
        members = [(m, None, g) for m, g in pairs if m.id in wanted]
        days = [d for ds in wanted.values() for d in ds]
        self._load_other_pauses(list(wanted))          # ALGO-72 Д3: the pauses of a participation that is neither loaded as facts nor read yet (the table of openings loads marks alone) are read here, ONE query for all of them
        skip = {mid: paused for mid in wanted if (paused := self.pause_days_of(mid))}
        detail: Dict[UUID, List[tuple]] = {}
        PaymentService(self.db)._counted_lesson_dates(self.org_id, members, since=min(days), until=max(days), detail_out=detail, exclude_days=skip, only_days=set(days))
        for mid, ds in wanted.items():
            self.marks[mid] = {day for day, _lesson, _att in detail.get(mid, ()) if day in ds}

    def _holds_day(self, group: Group, day: date, mid: UUID, stays: Optional[Sequence[bl.Stay]] = None) -> bool:
        """Money-1 Р-6 (R3 В5, Д-1): does the membership ``mid`` in ``group`` itself charge ``day``?  By a per-day share (the calendar mode without a schedule to count by) always; by lessons
        (a fixed billing day with a schedule) only when the group has a lesson that day; a PACKAGE charges only a lesson it COUNTED for the student (he is in its roster, he is marked present / late /
        absent without a confirmed excuse), so a later lesson of the day he was moved out of, a lesson the centre cancelled or an excused one holds nothing.  The ONE rule of «the day he left
        belongs to the old group» for a transfer and for a manual removal + add: a day the old group does not charge is charged by the new one, so it is neither paid twice nor lost."""
        regime = bl.regime_at(self.settings.regimes, day)
        if regime.mode == ps.LESSONS:
            paused = self.pause_days_of(mid)
            return any(c.day == day for c in self.counted.get(mid, ()) if c.day not in paused)
        stays = self.stays.get(mid, []) if stays is None else stays
        if self.by_moments(group, day, stays):      # TRANSFER-PRORATION А3 (the rule above is for a package and for a group with no schedule): a calendar mode of a group with a schedule does not hand a DAY over - the stay of the old group ends at the moment of the leaving, the new one begins at its first lesson from that moment (``by_moments``)
            return False
        if regime.mode == ps.CALENDAR:
            if regime.anchor == ps.PAYMENT_DATE:
                return True
            cell = (ps.billing_period_start(day, regime.billing_day), ps.billing_period_end(day, regime.billing_day))
            comp = self.composition_on(group, stays, day)       # А1.8: the lessons of the composition of the student's period
            if not comp.pattern(*cell, False):
                return True
            return bool(comp.starts(day, day, False))
        return bool(self._lesson_days(group, day, day))

    def _covers(self, mid: UUID, day: date) -> bool:
        """Money-2 У1: does a stay of the membership ``mid`` itself cover ``day``?  A stay of no day (opened and closed on one business day without a mark, ``stay_of_period``) covers nothing, so the day it
        «held» was never charged by it: the group a student was moved to on that day charges the day itself (written down by mistake and moved the same day, A -> B -> C in one day)."""
        return any(s.first <= day and (s.last is None or day <= s.last) for s in self.stays.get(mid, ()))

    @staticmethod
    def _begin_after(stays: List[bl.Stay], days: Set[date]) -> List[bl.Stay]:
        """A stay that begins on one of ``days`` begins the day AFTER it; a stay that was only that day is nothing."""
        moved: List[bl.Stay] = []
        for s in stays:
            if s.first not in days:
                moved.append(s)
            elif s.last is None or s.last > s.first:
                moved.append(replace(s, first=s.first + timedelta(days=1)))             # Б11.8 п. 5: the moments of the stay (joined, left) are not lost
        return moved

    def _stays_for(self, mid: UUID) -> List[bl.Stay]:
        """The stays of a membership.  The day a student left another group of the centre belongs to THAT group: a stay that began with a transfer in
        (Money-1 B6) or on the day of a manual «removed from A, added to B» (G-8) starts the day AFTER it - one day is never charged twice."""
        stays = list(self.stays.get(mid, []))
        for t in self.t_in.get(mid, []):
            day = ps.business_date(t.at)
            old = self.members.get(t.from_membership_id)           # not loaded (beyond the hops of the loader): nothing is known against the day, it stays the old group's
            stays = [replace(s, opened_by_transfer=True) if s.joined_at is not None and membership_periods.naive_utc(s.joined_at) == membership_periods.naive_utc(t.at) else s for s in stays]      # ALGO-94 14.2: the stay this transfer opened gives no «first paid day» to an agreement
            if old is None or (self._covers(t.from_membership_id, day) and self._holds_day(old[2], day, t.from_membership_id)):
                stays = self._begin_after(stays, {day})
            stays = self._opened_at(stays, {day}, t.at)          # А3: a stay that opens by a transfer has the lessons of its first day from the MOMENT of the transfer
        elsewhere = {d for other, days in self.left_days.get(self.members[mid][1].id, {}).items() if other != mid for d in days}
        stays = self._begin_after(stays, elsewhere - self.chosen_days.get(mid, set()))          # Х4: a day chosen on purpose (the screen sent a day that differs from the default) is charged from its START even when another group of the student kept that day by the day rule
        by_moments = {d for other, days in self.left_by_moment.get(self.members[mid][1].id, {}).items() if other != mid for d in days}
        return self._opened_at(stays, by_moments - self.chosen_days.get(mid, set()), None)

    @staticmethod
    def _opened_at(stays: List[bl.Stay], days: Set[date], moment: Optional[datetime]) -> List[bl.Stay]:
        """А3: the stays that begin on one of ``days`` open AT a moment (the transfer's, else their own joining): the lessons of that day that began before it are not theirs (``bl.Stay.from_at``)."""
        at = membership_periods.naive_utc(moment) if moment is not None else None
        return [replace(s, from_at=at or (membership_periods.naive_utc(s.joined_at) if s.joined_at is not None else None)) if s.first in days and s.from_at is None else s for s in stays]

    def link_key(self, link: MembershipTransfer) -> Tuple[Any, int]:
        """The place of a link of a student in time: ``(at, place among the links of the same instant)``.  Links are ordered by ``at``; when several of one student have the SAME ``at`` (a frozen clock:
        the seeding and the tests; a real instant has microseconds) the order is the CHAIN of the money, never a random uuid (stage walk D-6: «Г2 -> Г1 -> Г2» at one reading of the clock carried
        0 on the second transfer when the id of the first sorted after it, and the money stayed on a closed account): a link whose ``from`` is the ``to`` of another goes after it; in a cycle
        (G2 -> G1 and G1 -> G2) the one whose ``to`` is the account the student is in NOW goes last; what is left is ordered by ``(created_at, from, to, id)``.  ``x_of`` measures a link
        by the links BEFORE it in this order."""
        slot = (link.student_id, link.at)
        same = list(self._links_at.get(slot, {link.id: link}).values())
        stamp = (len(same), sum(1 for m in {e for t in same for e in (t.from_membership_id, t.to_membership_id)} if m in self.members))       # the links and the accounts known: both grow while the loader hops
        known = self._link_ranks.get(slot)
        if known is None or known[0] != stamp:
            known = (stamp, {t.id: place for place, t in enumerate(self._chain_order(same))})
            self._link_ranks[slot] = known
        return link.at, known[1].get(link.id, len(same))

    def _chain_order(self, links: List[MembershipTransfer]) -> List[MembershipTransfer]:
        """The links of one student at one instant, the first one first (see ``link_key``)."""
        if len(links) < 2:
            return list(links)
        active = {t.to_membership_id for t in links if t.to_membership_id in self.members and self.members[t.to_membership_id][0].is_active}
        remaining = sorted(links, key=lambda t: (t.created_at or datetime.min, str(t.from_membership_id), str(t.to_membership_id), str(t.id)))
        ordered: List[MembershipTransfer] = []
        while remaining:
            ready = [t for t in remaining if not any(o is not t and o.to_membership_id == t.from_membership_id for o in remaining)]
            if not ready:                                       # a cycle: the account the student is in now is the target of the LAST link
                ready = [t for t in remaining if t.to_membership_id not in active] or remaining
            ordered.append(ready[0])
            remaining.remove(ready[0])
        return ordered

    def x_of(self, transfer: MembershipTransfer) -> int:
        """The money a transfer carries: what could leave the old membership on the transfer day.  The old membership is
        seen as it stood JUST BEFORE this transfer (every link is ordered by ``(at, id)``, so the recursion has no cycle).
        Memoised, except a value computed while the cycle guard fired (it would be wrong and then stick)."""
        if transfer.id in self._x_memo:
            return self._x_memo[transfer.id]
        if transfer.id in self._x_active:
            self._guard_hits += 1
            return 0
        hits = self._guard_hits
        self._x_active.add(transfer.id)
        try:
            as_of = ps.business_date(transfer.at)
            inp = self.build_input(transfer.from_membership_id, as_of=as_of, before_transfer=transfer)
            sliced = bl.sliced_input(inp, as_of) if inp is not None else None
            cut = bl.run_ledger(sliced) if sliced is not None else None
            value = cut.refundable if cut is not None else 0
        finally:
            self._x_active.discard(transfer.id)
        if self._guard_hits == hits:
            self._x_memo[transfer.id] = value
            if cut is not None:
                self._cut_memo[transfer.id] = (sliced, cut)
        return value

    def explain_transfer(self, t: MembershipTransfer) -> Optional["TransferExplained"]:
        """TRANSFER-PRORATION А8: how the sum of a transfer is made - read from the SAME account of the old membership that ``x_of`` reads (one function with it, LESSONS 104): ``paid_amount`` = all the money the account had (payments and
        transfers in, less refunds and earlier transfers out), ``kept_amount`` = all its charges less the deductions and the forgiveness that was used, ``carried_amount`` = ``paid - kept`` when it is above 0 (= ``x_of``); and the share of
        the last period that the transfer cut (the days, the lessons, the sum, the price).  ``None``: the account could not be read (a cycle of links)."""
        carried = self.x_of(t)
        found = self._cut_memo.get(t.id)
        if found is None:
            return None
        sliced, cut = found
        periods = [s for s in cut.segments if s.kind == "period" and s.begun and not s.unpriced and s.days]
        last = periods[-1] if periods else None
        names = {mid: self.members[mid][2].name for mid in (t.from_membership_id, t.to_membership_id) if mid in self.members}
        paid = int(sum(cut.net_money.get(c.id, 0) for c in sliced.credits if c.kind not in bl.NOT_CASH))
        kept = int(cut.charged - cut.recalculated - cut.written_off)
        return TransferExplained(
            paid_amount=paid, kept_amount=kept, carried_amount=int(carried), debt_amount=int(cut.debt),
            part_from=last.days[0] if last else None, part_to=last.days[-1] if last else None,
            lessons_in_part=last.lessons_in_part if last is not None and last.basis == "lessons" else None,
            lessons_in_period=last.lessons_in_period if last is not None and last.basis == "lessons" else None,
            days_in_part=len(last.days) if last is not None and last.basis == "days" else None,
            days_in_period=last.nominal_days if last is not None and last.basis == "days" else None,
            part_amount=int(last.amount) if last is not None else None, price=last.price.amount if last is not None else None,
            from_group_name=names.get(t.from_membership_id, ""), to_group_name=names.get(t.to_membership_id, ""),
            past_amount=int(cut.charged - (last.amount if last is not None else 0)), recalc_amount=int(cut.recalculated), forgiven_amount=int(cut.written_off))

    def _pause_of(self, p: MembershipPause) -> bl.Pause:
        """Б11.30: the pause for the core - the forms a HUMAN made of it, the cut of a leaving that stands (the days it took out, at its moment), or the moment a leaving took it off whole (``voided_at``); a pause a human took
        off has its forms only.  ONE reader of the journal (``read_pause_journal``).  A row whose journal does not end in its days (a change nobody wrote) is read as it is, known always, and the server says so (it is
        not folded in silence: the nightly check of the rows of the pauses is a step of its own)."""
        if not p.created_at:
            return bl.Pause(p.first_day, p.last_day)
        voided = p.voided_at is not None
        journal = read_pause_journal(self.pause_lines.get(str(p.id), []), created_at=p.created_at, first_day=p.first_day, last_day=p.last_day, voided=voided)
        if not journal.sound:
            logger.warning("pause %s of membership %s: the journal does not end in the days of the row (%s - %s): the pause is read as it is, known always", p.id, p.membership_id, p.first_day, p.last_day)
            return bl.Pause(p.first_day, p.last_day, voided_at=p.voided_at if voided and journal.leave_voided else None)         # the SIGN is the journal (a cut that took the pause off whole), not the words of the reason (lesson 165)
        if journal.leave_voided:
            return bl.Pause(p.first_day, p.last_day, journal.forms, voided_at=journal.cut.at)
        removed = journal.cut.removed if journal.cut is not None else None
        return bl.Pause(p.first_day, p.last_day, journal.forms, None, ((journal.cut.at, *removed),) if removed is not None else ())

    def build_input(
        self,
        mid: UUID,
        *,
        as_of: Optional[date] = None,
        before_transfer: Optional[MembershipTransfer] = None,
        exclude_payment: Optional[UUID] = None,
        extra_credits: Sequence[bl.Credit] = (),
    ) -> Optional[bl.LedgerInput]:
        """The input of one membership.  ``as_of``: the account on that day (a slice for a transfer); ``before_transfer``:
        the transfers out that came after this one are not yet there; ``exclude_payment``: a payment being corrected."""
        if mid not in self.members:
            return None
        membership, student, group, _ = self.members[mid]
        credits: List[bl.Credit] = []
        for p in self.payments.get(mid, []):
            if p.amount and p.amount > 0 and p.id != exclude_payment:
                credits.append(bl.Credit(str(p.id), bl.PAYMENT, p.paid_on, self.first_moment.get(p.id) or p.created_at or datetime.min, int(p.amount)))
        for w in self.writeoffs.get(mid, []):
            credits.append(bl.Credit(str(w.id), bl.WRITEOFF, w.effective_on, w.created_at or datetime.min, int(w.amount)))
        outflows: List[bl.Outflow] = []
        for r in self.refunds.get(mid, []):
            outflows.append(bl.Outflow(str(r.id), bl.REFUND, r.effective_on, r.created_at or datetime.min, int(r.amount)))
        key = self.link_key(before_transfer) if before_transfer is not None else None
        for t in self.t_in.get(mid, []):
            if before_transfer is not None and self.link_key(t) >= key:
                continue  # a transfer in that came after (or with) the one being measured: not there yet
            if as_of is not None and ps.business_date(t.at) > as_of:
                continue
            amount = self.x_of(t)
            if amount > 0:
                credits.append(bl.Credit(f"tr:{t.id}", bl.TRANSFER_IN, ps.business_date(t.at), t.at, amount))
        for t in self.t_out.get(mid, []):
            if before_transfer is not None and self.link_key(t) >= key:
                continue
            if as_of is not None and ps.business_date(t.at) > as_of:
                continue
            amount = self.x_of(t)
            if amount > 0:
                outflows.append(bl.Outflow(f"tr:{t.id}", bl.TRANSFER_OUT, ps.business_date(t.at), t.at, amount))
        credits.extend(extra_credits)
        books = self.books

        def price_at(day: date, _m=mid, _g=membership.group_id) -> bl.PriceInfo:
            return price_info(books.price(_m, _g, day))

        today = as_of or self.today
        inp = bl.LedgerInput(
            today=today,
            accounting_start=self.settings.accounting_start,
            stays=tuple(self._stays_for(mid)),
            regimes=self.settings.regimes,
            price_at=price_at,
            first_priced_day=lambda day, _m=mid, _g=membership.group_id: books.first_priced_day(_m, _g, day),
            credits=tuple(credits),
            outflows=tuple(outflows),
            lesson_days=lambda a, b, _g=group: self._lesson_days(_g, a, b),
            pattern_days=lambda a, b, _g=group: self._lesson_days(_g, a, b, pattern=True),
            regular_lesson_days=lambda a, b, _g=group: self._lesson_days(_g, a, b, regular=True),
            regular_pattern_days=lambda a, b, _g=group: self._lesson_days(_g, a, b, pattern=True, regular=True),
            lesson_starts=lambda a, b, _g=group: self._lesson_starts(_g, a, b),
            regular_lesson_starts=lambda a, b, _g=group: self._lesson_starts(_g, a, b, regular=True),
            composition=lambda moment, closed, _g=group: self.composition(_g, moment, closed),
            series=lambda a, b, _g=group: self.series_lessons(_g, a, b),
            series_plan=lambda slot, moment, a, b, _g=group: self.series_plan(_g, slot, moment, a, b),
            regular_only_from=bl.REGULAR_SCHEDULE_FROM,
            counted_lessons=tuple(self.counted.get(mid, [])),
            expiring_days=self.settings.expiring_days,
            expiring_lessons=self.settings.expiring_lessons,
            pauses=tuple(self._pause_of(p) for p in self.pauses.get(mid, [])),
            past_pauses=tuple(self._pause_of(p) for p in self.past_pauses.get(mid, [])),
            opening=self._opening_of(mid, as_of=as_of, before_transfer=before_transfer),
            centre_cancels=self._cancels_for(mid, group, membership.student_id),
            recalc_versions=self.recalc_versions,
        )
        return bl.sliced_input(inp, as_of, membership_periods.naive_utc(before_transfer.at) if before_transfer is not None else None) if as_of is not None else inp      # TRANSFER-PRORATION А4: the account of a transfer is the account at ITS moment (a stay opened or closed later the same day is not there)

    def _opening_of(self, mid: UUID, *, as_of: Optional[date] = None, before_transfer: Optional[MembershipTransfer] = None) -> Optional[bl.Opening]:
        """The opening of a membership as the ledger sees it: its own row plus the «оплачено до» that came with a TRANSFER (Money-1 B6, B7 of the devil)."""
        row = self.openings.get(mid)
        carried = self._carried_paid_until(mid, as_of=as_of, before_transfer=before_transfer)
        if row is None and carried is None:
            return None
        if row is None:
            return bl.Opening(paid_until=carried)
        paid_until = max((d for d in (row.paid_until, carried) if d is not None), default=None)
        return bl.Opening(paid_until, int(row.debt_amount or 0), row.debt_on)

    def _own_paid_until(self, mid: UUID) -> Optional[date]:
        row = self.openings.get(mid)
        return row.paid_until if row is not None else None

    def _carried_paid_until(self, mid: UUID, *, as_of: Optional[date] = None, before_transfer: Optional[MembershipTransfer] = None, _hops: int = 0) -> Optional[date]:
        """Money-1 B6: the days the student had PAID FOR WITHOUT MONEY (the «оплачено до» of an opening balance - a note of a notebook) travel with him: a transfer on 25.10 from a group that was
        paid until 20.11 gives the new group a student who is paid until 20.11 (the money is carried as an advance by ``x_of``; before, the days were lost and he owed the new group at once).  Derived like
        the money (never stored): voiding the transfer takes it away.  A chain A -> B -> C carries the same days along; only days after the transfer day count (the day itself belongs to the old group)."""
        if _hops >= MAX_TRANSFER_HOPS:
            return None
        key = self.link_key(before_transfer) if before_transfer is not None else None
        best: Optional[date] = None
        for t in self.t_in.get(mid, []):
            if before_transfer is not None and self.link_key(t) >= key:
                continue
            if as_of is not None and ps.business_date(t.at) > as_of:
                continue
            until = self.paid_days_of_link(t, _hops=_hops + 1)
            if until is not None and (best is None or until > best):
                best = until
        return best

    def paid_days_of_link(self, t: MembershipTransfer, *, _hops: int = 0) -> Optional[date]:
        """The «оплачено до» that ONE transfer brings (see ``_carried_paid_until``): the day the old membership was paid until WITHOUT money, if it is after the transfer day; else ``None``."""
        src, day = t.from_membership_id, ps.business_date(t.at)
        until = max((d for d in (self._own_paid_until(src), self._carried_paid_until(src, before_transfer=t, _hops=_hops)) if d is not None), default=None)
        return until if until is not None and until > day else None

    # ---------------------------------------------------------------- results

    def run(self, ids: Sequence[UUID], *, also: Iterable[UUID] = ()) -> List[MembershipLedger]:
        """Facts -> ledgers of ``ids`` (in order); ids that do not exist are skipped.

        ``also``: more memberships whose facts are needed in the same single load (no second ``load_facts`` -> no second prices read); ledgers are built for ``ids`` only."""
        self.load_facts([*ids, *also])
        out: List[MembershipLedger] = []
        for mid in ids:
            if mid not in self.members:
                continue
            membership, student, group, teacher = self.members[mid]
            inp = self.build_input(mid)
            ledger = bl.run_ledger(inp)
            out.append(
                MembershipLedger(
                    membership=membership, student=student, group=group, teacher=teacher, inp=inp,
                    ledger=ledger, due=self.classify(ledger, student.id, mid, inp), price=self.books.price(mid, membership.group_id, self.today),
                    payments=sorted(self.payments.get(mid, []), key=lambda p: (p.paid_on, p.created_at or datetime.min)),
                    writeoffs=list(self.writeoffs.get(mid, [])), refunds=list(self.refunds.get(mid, [])),
                    transfers_in=list(self.t_in.get(mid, [])), transfers_out=list(self.t_out.get(mid, [])),
                    credit_of_transfer={str(t.id): self.x_of(t) for t in self.t_in.get(mid, []) + self.t_out.get(mid, [])},
                    pauses=sorted(self.pauses.get(mid, []), key=lambda p: p.first_day), opening=self.openings.get(mid),
                    loader=self,
                )
            )
        return out

    def in_centre(self, student_id: Any) -> bool:
        """PAY-DUE: the STUDENT is in the centre: not archived and has a live membership in an active group - one answer for all his rows, whatever filter the list has.  The memberships that are
        ``closing`` (the window of a leaving / an archive reads the state AFTER the action) do not count.  Read in ONE query for the students not asked yet."""
        sid = UUID(str(student_id))
        if sid not in self._centre:
            self._load_centre({sid} | {m[1].id for m in self.members.values()} - set(self._centre))
        return self._centre[sid]

    def _load_centre(self, student_ids: Set[UUID]) -> None:
        wanted = {sid for sid in student_ids if sid not in self._centre}
        if not wanted:
            return
        rows = (self.db.query(StudentGroup.student_id).join(Group, Group.id == StudentGroup.group_id).join(Student, Student.id == StudentGroup.student_id)
                .filter(StudentGroup.student_id.in_(wanted), StudentGroup.is_active.is_(True), Group.status == "active", Student.status != "archived",
                        Student.org_id == self.org_id))
        if self.closing:
            rows = rows.filter(StudentGroup.id.notin_(list(self.closing)))
        found = {r[0] for r in rows.distinct().all()}
        for sid in wanted:
            self._centre[sid] = sid in found

    def classify(self, ledger: bl.Ledger, student_id: Any, membership_id: Any = None, inp: Optional[bl.LedgerInput] = None) -> pay_due.DueResult:
        """PAY-DUE: the name of the unpaid sum of ``ledger`` by the settings of the centre (the ONE function ``pay_due.classify``; the ledger is untouched).  MONEY-ISSUED Д-1.5: ``inp`` = the input of the SAME world as ``ledger`` (in
        the probe of a payment the world «after»); the standing sum of a record is measured in it.  No input: the membership as it stands now."""
        return pay_due.classify(ledger, self.today, self.settings.pay_due_days, self.settings.pay_due_lessons, self.in_centre(student_id),
                                closed=membership_id is not None and UUID(str(membership_id)) in self.closing,
                                confirmed=self.confirmed_days(membership_id, ledger, inp) if self.terms and ledger.debt > 0 and membership_id is not None else ())

    def confirmed_days(self, membership_id: Any, ledger: bl.Ledger, inp: Optional[bl.LedgerInput] = None) -> List[Tuple[date, int]]:
        """LEDGER-FREEZE Б2 / MONEY-ISSUED Д-1.5: ``[(the day a part of a record was confirmed, the sum of it that STANDS)]`` of this membership in the world of ``ledger`` / ``inp``.  The journal of money is read ONCE per loader and only
        when a debt is looked at; the excess of the returns (the judge) is measured only for a membership that has records."""
        if self._confirmed is None:
            from . import recalc_issued

            self._confirmed = recalc_issued.confirmed_lines(self.db, self.org_id)
        lines = self._confirmed.get(str(membership_id))
        if not lines:
            return []
        from . import recalc_issued

        mid = UUID(str(membership_id))
        world = inp if inp is not None else self.build_input(mid)
        return recalc_issued.standing_days(self.db, lines, world, ledger)

    def load(self, **select_kwargs) -> List[MembershipLedger]:
        return self.run(self.select(**select_kwargs))

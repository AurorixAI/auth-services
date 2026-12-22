"""
ALGO - Student payments (N13 P2, PAY-2 "деньги покупают дни").

Money lives only here and in ``payments_router.py``; no student, group or profile payload carries an amount.
A payment is a SUM (``StudentPayment.amount``, a date, a method, a note); everything else - the charges of the periods, where
every payment went, "paid until", debt, advance, "is this lesson paid" - is derived by ``billing_ledger.run_ledger`` from the
facts (payments, write-offs, refunds, transfer links, stays, prices, settings).  ``ledger_service`` loads the facts in a bounded
number of queries; ``payments_views`` renders the answer in the frozen contract (``payments_schemas``).

* Nothing is ever deleted: ``void`` cancels, ``replace`` = void + insert in one transaction.
* Logs carry ids and the actor, never amounts or notes.
* Locks, in this order everywhere: student -> memberships of the student by id (the family of transfers) -> payment.  Creating a
  payment locks only its membership (money added never breaks another invariant); void / replace / write-off / refund / their
  cancellation lock the whole family and re-check after the lock.  Membership locks are FOR NO KEY UPDATE so that inserting a
  payment (foreign key: FOR KEY SHARE) does not wait.  A deadlock PostgreSQL still finds is a 409 (``deadlock_guard``).
* A transfer between groups stores a LINK (``membership_transfers``); the money that travels is derived on the transfer day, so
  correcting a payment in the old group changes what arrived in the new one (``carry_over_on_transfer`` records the link).
* Receipt numbers: ``max + 1`` inside the organisation, taken in a SAVEPOINT and retried on a unique-index conflict.  Every
  payment gets a snapshot of "where the money went at the moment" (``payment_receipt_snapshots``) for the printed receipt.
* Cheques (photos / PDFs) are kept in ``student_payment_files`` like the certificates of excuses.
"""
from __future__ import annotations

import functools
import logging
import os
import sys
import time
from types import SimpleNamespace
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any, Collection, Dict, Iterable, List, Optional, Sequence, Tuple
from uuid import UUID, uuid4

from sqlalchemy import func, insert, literal, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, defer
from sqlalchemy.orm.attributes import flag_modified

from src.core import ledger_generation as lg
from src.core import uz_pairs
from src.models.auth import (
    AttendanceExcuse,
    Group,
    GroupAttendance,
    GroupAudit,
    GroupPrice,
    GroupScheduleOneOffLesson,
    MembershipOpeningBalance,
    MembershipPause,
    MembershipPriceOverride,
    MembershipTransfer,
    Organization,
    OrgMoneyAudit,
    PayrollSheet,
    PaymentReceiptSnapshot,
    Student,
    StudentGroup,
    StudentGroupPeriod,
    StudentPayment,
    StudentPaymentFile,
    StudentRefund,
    StudentWriteoff,
    OrganizationMember,
    User,
)

from . import billing_ledger as bl
from .ops_rules import MONEY_ACCESS_DENIED
from . import business_clock as bc
from . import ledger_service as ls
from .money_journal_actions import TRACE_ACTIONS
from . import pay_due
from . import payment_status as ps
from . import payments_index as pi
from . import payments_texts as tx
from . import payments_views as pv
from . import pricing
from . import regime_preview as rp
from .closed_period import month_first, month_last
from .money_words import amount_words
from .payments_files import (
    MAX_FILE_BYTES,
    MAX_FILES_PER_PAYMENT,
    load_files,
    person_name,
    sniff_content_type,
    staff_name,
    stored_filename,
)
from .payments_schemas import (
    MAX_MONEY,
    AccountingStartBounds,
    AccountingStartImpact,
    CarriedFromOut,
    DebtAgeBasket,
    LessonsStartOpen,
    LessonsStartOpenGroup,
    CarriedOutOut,
    DueNearest,
    MembershipPaymentRow,
    OpeningBrief,
    PaymentsBuckets,
    PausedRange,
    PaymentBody,
    PaymentCreate,
    PaymentCreated,
    PaymentFileOut,
    PaymentOut,
    PaymentPreview,
    PaymentQuote,
    PaymentSettings,
    PaymentSettingsChanged,
    PayDueExample,
    PayDueImpact,
    PaymentSettingsUpdate,
    PaymentsSummary,
    PaymentStatusPage,
    PaymentVoided,
    PaymentWarningOut,
    PriceOut,
    ReceiptOut,
    RecalcOut,
    ReceiptSnapshot,
    RefundCreated,
    RefundOut,
    ReceiptState,
    RefundReceiptOut,
    RefundVoided,
    RegimeImpact,
    SnapshotPrice,
    WriteoffCreated,
    WriteoffOut,
    WriteoffVoided,
)

logger = logging.getLogger(__name__)

DEFAULT_REPLACE_REASON = "Исправлено"
RECEIPT_INDEX = "uq_student_payments_receipt_no"
IDEMPOTENCY_INDEX = "uq_student_payments_idempotency"
REFUND_NO_INDEX = "uq_student_refunds_receipt_no"
REFUND_IDEMPOTENCY_INDEX = "uq_student_refunds_idempotency"
FILE_ON_CARRY_OVER = "К деньгам, перешедшим из другой группы, чек не прикрепляется — это не денежная операция"
FILE_ON_VOIDED = "Оплата отменена — чек прикрепить нельзя"
FILE_LIMIT = f"К оплате можно приложить не более {MAX_FILES_PER_PAYMENT} файлов"
PAYROLL_COUNTS_DEDUCTION = True   # Money-1 V7: the lesson covered by the deduction for a cancelled lesson is paid to the teacher; ``scripts/payf_payroll_report.py`` switches it off to print the old answer
PRINT_DEBOUNCE_SECONDS = 3     # Money-1 V5: a double click on «Печать» is one print
RECEIPT_ATTEMPTS = 10  # max+1 under a SAVEPOINT; a conflict with a concurrent payment takes the next number
SOFT_DUPLICATE_SECONDS = 60  # the same student + date + sum within a minute is a double click
REPEAT_WINDOW_HOURS = 24     # Money-1 B9: the same sum for the same student within a day is shown as a warning (two operators, one parent); never a ban
MAX_PAID_AGO_YEARS = ps.MAX_PAID_AGO_YEARS
LARGE_OVERPAY_PERIODS = 3  # an advance of more than this many periods asks "are you sure"
WARN_PAID_AGO_DAYS = ps.WARN_PAID_AGO_DAYS
ACCOUNTING_START_AHEAD_DAYS = 31
ACCOUNTING_START_MIN = date(2020, 1, 1)
REGIME_BODY_FIELDS = ("period_mode", "billing_anchor", "billing_day", "lessons_per_payment")      # the fields of a PUT that say the WAY of counting (``_regime_fields``)

# a transfer between groups (the warning of the response of ``add_student_to_group``)
CARRY_CODE = "payment_carried_over"
PAID_DAYS_CODE = "paid_days_carried_over"      # Money-1 B6
CARRY_GENERIC_MESSAGE = "Деньги ученика перешли в новую группу"

# the audit trail of write-offs and refunds lives in ``group_audit``
AUDIT_WRITEOFF = "payment_writeoff"
AUDIT_WRITEOFF_VOID = "payment_writeoff_void"
AUDIT_REFUND = "payment_refund"
AUDIT_REFUND_VOID = "payment_refund_void"
AUDIT_PAYMENT_VOID = "payment_void"          # Money-1 V2: a cancelled payment / a corrected one leave a line of the journal of decisions, as a forgiveness and a refund do
AUDIT_PAYMENT_REPLACE = "payment_replace"
AUDIT_TRANSFER = "student_transferred"      # Money-2: a transfer carries money from one group to another - the owner sees it among the decisions, and the nightly reconciliation finds the link by its id
DECISION_ACTIONS = (AUDIT_PAYMENT_VOID, AUDIT_PAYMENT_REPLACE, AUDIT_WRITEOFF, AUDIT_WRITEOFF_VOID, AUDIT_REFUND, AUDIT_REFUND_VOID, AUDIT_TRANSFER)

# /org/payments/summary is asked by the banner and the menu of every administrator: a few seconds of cache.
# READY-1 Б 4.1: the cache is EXACT and works in two processes.  The value lives in the memory of the process; Redis holds only the GENERATIONS (the counters of the centre and the general one,
# ``src/core/ledger_generation.py``) - an entry keeps the pair of generations and the business day read BEFORE the calculation and is good only while they are the same and the time is not out.
# ONE hook on the session (``src/core/ledger_hook.py``, registered by ``src.core.database``) raises the counters after the commit of the OUTER transaction - no service forgets the cache by hand.
# Only the GET of the summary reads it (``use_cache=True`` from the router); every other caller - and every answer of a write - is the calculation with no cache.
LIGHT_STATUS_PAGE = True      # READY1-FIX-B 4.2: the tab «Все» (no debt sort, no age, no left_only) works out the ledger only for the participations of the page; False = the old full path (the tests' reference)
SUMMARY_TTL_SECONDS = float(os.getenv("PAYMENTS_SUMMARY_TTL", "15"))
_SUMMARY_CACHE: Dict[str, Tuple[float, Tuple[str, str, str], PaymentsSummary, Optional[dict]]] = {}      # org -> (valid until, (generation of the centre, general generation, business day), summary, the Uzbek pairs of its phrases: UZ-С1 п. 9)
# wave C DM-011: the counters of «остатки» (the checklist banner; NOT money: how many openings are still to enter) - the same life as the summary above: the same generations drop it
OPENINGS_SUMMARY_TTL_SECONDS = float(os.getenv("OPENINGS_SUMMARY_TTL", "30"))
_OPENINGS_SUMMARY_CACHE: Dict[str, Tuple[float, Tuple[str, str, str], Any, Optional[dict]]] = {}      # org -> (valid until, the same token, OpeningsSummary, the Uzbek pairs)


def invalidate_summary(org_id: Any = None) -> None:
    """Forget the cached summaries of THIS process (the hook calls it when the counters cannot be raised; the tests call it).  No service calls it after a write: the hook is the place."""
    _SUMMARY_CACHE.clear()
    _OPENINGS_SUMMARY_CACHE.clear()


lg.register_local_cache(invalidate_summary)


# ============================================================================
# Errors (mapped to HTTP by the router)
# ============================================================================


class PaymentError(Exception):
    status_code = 400
    code: Optional[str] = None

    def __init__(self, message: str, **extra: Any) -> None:
        self.message = message
        self.extra = extra
        super().__init__(message)

    @property
    def detail(self) -> Any:
        if not self.code:
            return self.message
        return {"code": self.code, "message": self.message, **self.extra}


class PaymentNotFound(PaymentError):
    status_code = 404


class PaymentConflict(PaymentError):
    status_code = 409


class RestoreSuperseded(PaymentConflict):
    code = "PAYMENT_RESTORE_SUPERSEDED"


class DuplicatePayment(PaymentConflict):
    code = "DUPLICATE_PAYMENT"


class AlreadyVoided(PaymentConflict):
    code = "ALREADY_VOIDED"


class NotVoided(PaymentConflict):
    """Money-2 T7: only a CANCELLED payment is restored."""

    code = "PAYMENT_NOT_VOIDED"


class AlreadyRestored(PaymentConflict):
    """Money-2 T7: a cancelled payment is restored once - a newer payment already stands in its place (restored or corrected)."""

    code = "PAYMENT_ALREADY_RESTORED"


class DuplicateWriteoff(PaymentConflict):
    code = "DUPLICATE_WRITEOFF"


class DuplicateRefund(PaymentConflict):
    code = "DUPLICATE_REFUND"


class StaleAmount(PaymentConflict):
    """Money-1 V1: the sum the person saw in the window is not the sum now (409 ``BALANCE_CHANGED`` with the fresh numbers)."""

    code = "BALANCE_CHANGED"


class VoidBreaksRefund(PaymentConflict):
    code = "VOID_BREAKS_REFUND"


class RegimePreviewStale(PaymentConflict):
    """REGIME-PREVIEW FIX1 п. 1: the window the owner confirmed was counted on ANOTHER business day (a saving of the next day is not what the window promised): 409, nothing written, «пересчитайте»."""

    code = "REGIME_PREVIEW_STALE"


class PaymentInvalid(PaymentError):
    status_code = 422


class AmountRange(PaymentInvalid):
    code = "AMOUNT_RANGE"


class PaidOnRange(PaymentInvalid):
    code = "PAID_ON_RANGE"


class MethodRequired(PaymentInvalid):
    code = "METHOD_REQUIRED"


class ReasonRequired(PaymentInvalid):
    code = "REASON_REQUIRED"


class WriteoffExceedsDebt(PaymentInvalid):
    code = "WRITEOFF_EXCEEDS_DEBT"


class RefundExceedsAdvance(PaymentInvalid):
    code = "REFUND_EXCEEDS_ADVANCE"


class AccountingStartRange(PaymentInvalid):
    code = "ACCOUNTING_START_RANGE"


class RangeTooLong(PaymentInvalid):
    code = "RANGE_TOO_LONG"


class InvalidPeriod(PaymentInvalid):
    """MN-11: the end of a period is before its start - the same 422 ``{code, message}`` on every payments report."""

    code = "INVALID_PERIOD"


class StudentArchived(PaymentConflict):
    """The student left the centre: money is not entered on his closed memberships until he is brought back
    (a payment can still be voided, and the history can be read)."""

    code = "STUDENT_ARCHIVED"


class PaymentExceedsDebt(PaymentInvalid):
    """S-5 (LOGIC-A): a student who left (or was archived) can pay his DEBT only - his account must not grow an advance."""

    code = "PAYMENT_EXCEEDS_DEBT"


class NothingToPay(PaymentInvalid):
    code = "NOTHING_TO_PAY"


class ConcurrentEdit(PaymentConflict):
    """A deadlock with another edit of the same student; nothing was written, repeat the request."""

    code = "CONCURRENT_EDIT"


class PaymentForbidden(PaymentError):
    status_code = 403


class MoneyAccessDenied(PaymentForbidden):
    """403 ``MONEY_ACCESS_DENIED``: the caller has no access to money (UZ-С4: the screen decides by the code)."""

    code = MONEY_ACCESS_DENIED


class BackdateOwnerOnly(PaymentForbidden):
    code = "BACKDATE_OWNER_ONLY"


class RestoreOwnerOnly(PaymentForbidden):
    code = "RESTORE_OWNER_ONLY"


class OpeningOwnerOnly(PaymentForbidden):
    """R3c Г1: after the launch of the accounting (``openings_state`` done / skipped) the opening balance is put, changed and cancelled by the owner only."""

    code = "OPENING_OWNER_ONLY"
    TEXT = "Учёт запущен — остаток на начало вносит и меняет владелец"


class PaymentFileTooLarge(PaymentError):
    status_code = 413


class PaymentFileUnsupported(PaymentError):
    status_code = 415


CONCURRENT_EDIT_MESSAGE = "Операция совпала с другой правкой. Повторите."
ARCHIVED_STUDENT_MESSAGE = "Ученик в архиве — сначала верните его"


def is_deadlock(exc: BaseException) -> bool:
    """PostgreSQL deadlock_detected (SQLSTATE 40P01)."""
    return isinstance(exc, OperationalError) and getattr(getattr(exc, "orig", None), "pgcode", None) == "40P01"


def deadlock_guard(method):
    """Locks are taken in one order (student -> memberships -> payment); should PostgreSQL still find a deadlock, the caller
    gets 409, never 500."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except OperationalError as exc:
            if not is_deadlock(exc):
                raise
            self.db.rollback()
            logger.warning("deadlock in %s; the request was rolled back", method.__name__)
            raise ConcurrentEdit(CONCURRENT_EDIT_MESSAGE) from exc

    return wrapper


# ============================================================================
# Helpers
# ============================================================================


def _utcnow() -> datetime:
    """Naive UTC timestamp (the convention of the other audit-like columns)."""
    return bc.utc_now()   # MN-03 / DM-005: the one clock (``set_clock`` of the tests freezes it)


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def _person(user: Optional[User]) -> Optional[str]:
    if not user:
        return None
    return staff_name(user.first_name, user.last_name)


def _num(amount: int) -> str:
    """``250 000`` (a plain space between the thousands)."""
    return tx.num(amount)


def _sum(amount: int) -> str:
    """``250 000 сум``."""
    return tx.money(amount)


def _years_ago(day: date, years: int) -> date:
    return ps._years_ago(day, years)


MAX_CHAIN_DEPTH = 8                                       # corrections of a correction of a correction ...: the chain is read this far back; a LONGER chain gives the moment of the oldest payment READ, not of the first one (Б11.12 п. 6: the limit of the reader, known)


def earlier_versions(db: Session, org_id: Any, start_ids: Iterable[Any]) -> Dict[Any, StudentPayment]:
    """The ONE reader of a correction chain (the journal history, the ceiling of a correction): every earlier version of the payments ``start_ids`` correct - the ones they replace, the ones
    those replace, ... - by id; one query per STEP of the chain, not per payment."""
    found_all: Dict[Any, StudentPayment] = {}
    frontier = [i for i in start_ids if i]
    for _depth in range(MAX_CHAIN_DEPTH):
        if not frontier:
            break
        found = db.query(StudentPayment).filter(StudentPayment.org_id == org_id, StudentPayment.id.in_(frontier)).all()
        found_all.update({o.id: o for o in found})
        frontier = [o.replaces_payment_id for o in found if o.replaces_payment_id and o.replaces_payment_id not in found_all]
    return found_all


@dataclass
class _Links:
    """Carry links of a batch of payments (LEGACY rows made before PAY-2), for the response."""

    sources: Dict[UUID, CarriedFromOut]  # original id -> {payment_id, group_name}
    targets: Dict[UUID, Optional[str]]  # stamped original id -> group its live carry-over lives in
    restored: Dict[UUID, int] = field(default_factory=dict)  # Money-2 T7: restored payment id -> the receipt number of the cancelled payment it brought back
    restorable: set = field(default_factory=set)  # R3b В3: ids of the cancelled payments THIS caller may restore (role of the caller, chain, the ceiling of a stay that has ended) - computed per page, not per row
    replaced_by: Dict[UUID, Optional[int]] = field(default_factory=dict)  # Money-2 T7: cancelled payment id -> the receipt number of the payment that stands in its place (a correction or a restoration)


@dataclass(frozen=True)
class LessonCover:
    """Whether one counted lesson is paid (``PaymentService.lesson_coverage``, read by payroll)."""

    payment_id: Optional[UUID]  # always None since PAY-2 (a lesson is covered by the account, not by one payment)
    mode: Optional[str]  # ``payment_status.CALENDAR`` / ``LESSONS``
    # Lessons mode: the size of the package of the regime the lesson belongs to (the divisor of payroll); calendar: None.
    package_size: Optional[int]
    paid: bool = False  # the lesson is paid by the money of the account (or lies before the first charged day)
    # LOGIC-A (F1, decision 5): the price of the period / package that carries the lesson (what the student is charged), and how the lesson
    # is covered: money | writeoff | before_start | unpaid | unpriced
    price: Optional[bl.PriceInfo] = None
    cover_source: str = "unpaid"
    segment_id: Optional[str] = None
    # LEDGER-FREEZE А1.7: the lesson is of a slot that is NOT in the composition of the student's period (``bl.outside_composition``): the student pays nothing for it, the payroll waits for a decision about it
    outside: bool = False
    # LEDGER-FREEZE В3: the id of the SLOT of the series the lesson stands for when it is ``outside`` (a copy of a move and a make-up stand for the lesson they copy / make up): the decision of that series decides the pair
    series: Optional[str] = None
    # ALGO-64: the days of the period / package that carries the lesson - ``(its first billable day, its last day)`` - the payroll asks the PRICE OF THE GROUP for them when the price object has none (``payroll_engine.pay_price``)
    span: Optional[Tuple[date, date]] = None


def _span_of(seg: Any) -> Optional[Tuple[date, date]]:
    return None if seg is None else (seg.days[0] if seg.days else seg.period_start, seg.period_end)


# ============================================================================
# Service
# ============================================================================


@dataclass(frozen=True)
class _Moved:
    """What a correction of a payment did to the accounts of the student (``PaymentService._moved_by_correction``)."""

    new_debts: List[Dict[str, Any]]
    advance_drops: List[Dict[str, Any]]
    debt_before: int
    debt_after: int
    advance_before: int
    advance_after: int
    days_changed: Dict[Any, set] = field(default_factory=dict)  # ALGO-77 Д1 (a pause, ``LogicaService._others``): {group id: the days the counted days of that group's account CHANGED on} - the days a closed month is judged by
    gains: List[Dict[str, Any]] = field(default_factory=list)  # Money-2 T7: the OTHER groups whose account GROWS (a restored payment brings a transferred sum back): [{membership_id, group_id, group_name, debt_fell, debt, advance_grew, advance}]

    def audit_fields(self) -> Dict[str, Any]:
        return {"debt_before": self.debt_before, "debt_after": self.debt_after, "advance_before": self.advance_before, "advance_after": self.advance_after, "new_debts": self.new_debts, "advance_drops": self.advance_drops}


class PaymentService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self._facts_memory: Optional[Dict[Any, Any]] = None

    def share_group_facts(self, memory: Dict[Any, Any]) -> None:
        """ONE write of many students (a batch of openings): the facts of the schedule of a group do not change in between, so every loader of the write keeps them in ``memory`` and a group is read once, not once for every student."""
        self._facts_memory = memory

    # ------------------------------------------------------------ settings

    def _org_settings(self, org_id: str) -> Tuple[Dict[str, Any], Optional[datetime]]:
        row = self.db.query(Organization.settings, Organization.created_at).filter(Organization.id == org_id).first()
        raw = row[0] if row else None
        block = raw.get("payments") if isinstance(raw, dict) else None
        return (dict(block) if isinstance(block, dict) else {}), (row[1] if row else None)

    def _settings_dict(self, org_id: str) -> Dict[str, Any]:
        return self._org_settings(org_id)[0]

    def get_settings(self, org_id: str) -> PaymentSettings:
        block, created = self._org_settings(org_id)
        fields = PaymentSettings.model_fields
        values = {k: block[k] for k in fields if k in block and block[k] is not None and k != "accounting_start_date"}
        try:
            settings = PaymentSettings(**values)
        except ValueError:  # a hand-edited, out-of-range value must not break the page
            logger.warning("Invalid payment settings stored for org %s; using defaults", org_id)
            settings = PaymentSettings()
        settings.accounting_start_date = ls.accounting_start_of(block, created)
        settings.centre_cancel_recalc = bl.recalc_on(ls.parse_recalc(block), date.max)       # the value of the last version
        settings.recalc_hint = tx.RECALC_HINT
        return settings

    @staticmethod
    def _regime_fields(settings: PaymentSettings) -> Dict[str, Any]:
        return {
            "period_mode": settings.period_mode, "billing_anchor": settings.billing_anchor,
            "billing_day": settings.billing_day, "lessons_per_payment": settings.lessons_per_payment,
        }

    @staticmethod
    def _regime_differs(was: Dict[str, Any], now: Dict[str, Any]) -> bool:
        """Whether the two sets of the fields of the way of counting MEAN another way (``ledger_service.regime_key``): the day of the shared month does not act in a personal month, the size of a package does not act in a
        calendar way.  A change of a field that does not act writes no entry (a twin entry with ``defer`` would restart every personal chain) and gives no window (FIX1 п. 2)."""
        return ls.regime_key(ls.regime_from_block(was, date.min)) != ls.regime_key(ls.regime_from_block(now, date.min))

    def _wanted_settings(self, before: PaymentSettings, changes: Dict[str, Any]) -> PaymentSettings:
        merged = {k: changes.get(k, getattr(before, k)) for k in PaymentSettings.model_fields if k not in ("accounting_start_date", "updated_by", "updated_at", "centre_cancel_recalc", "recalc_hint", "accounting_start_bounds")}
        return PaymentSettings(**merged)

    def _regime_changes(self, org_id: str, changes: Dict[str, Any]) -> bool:
        """Whether this PUT changes the way of counting (by meaning)."""
        before = self.get_settings(org_id)
        return self._regime_differs(self._regime_fields(before), self._regime_fields(self._wanted_settings(before, changes)))

    @deadlock_guard          # ALGO-72 А15: the branch without the check of the money handed out had no answer for a deadlock (the centre row FOR UPDATE meets a batch of openings): 409 «повторите», never 500
    def update_settings(
        self, org_id: str, actor_id: str, patch: PaymentSettingsUpdate, *, dry_run: bool = False
    ) -> PaymentSettingsChanged:
        """Change the settings (an absent field stays).  A change of the period mode / billing day / package size is appended
        to ``billing_history`` from TODAY (what was charged before is never recalculated); ``accounting_start_date`` is
        the owner's (not later than today + 31 days).  ``dry_run``: nothing is written, the result carries the ``impact``."""
        changes = patch.model_dump(exclude_none=True)
        changes.pop("confirmDebts", None)          # LEDGER-FREEZE Б1: the confirmation belongs to the route (``issued_check``), it is not a setting
        computed_on = changes.pop("preview_computed_on", None)
        today = ps.business_today()
        if computed_on is not None and computed_on != today and not dry_run and self._regime_changes(org_id, changes):
            raise RegimePreviewStale("Расчёт устарел — пересчитайте.")      # the border of the day: the window = the saving (LESSONS 104)
        due_impact = None if dry_run else self._safe_pay_due_impact(org_id, changes)
        pre = None if dry_run else self._precomputed_regime_audit(org_id, {k: v for k, v in changes.items() if k not in ("accounting_start_date", "centre_cancel_recalc")}, today)
        query = self.db.query(Organization).filter(Organization.id == org_id)
        org = query.first() if dry_run else query.with_for_update().populate_existing().first()
        if not org:
            raise PaymentNotFound("Организация не найдена")
        due_before = self.get_settings(org_id)
        due_wanted = {k: changes[k] for k in ("pay_due_days", "pay_due_lessons") if k in changes and changes[k] != getattr(due_before, k)}
        new_start: Optional[date] = changes.pop("accounting_start_date", None)
        recalc: Optional[bool] = changes.pop("centre_cancel_recalc", None)      # PAY-F: its own history (``recalc_history``), never a billing regime
        if new_start is not None:
            self._check_accounting_start(org_id, new_start, today)
            self._check_openings_for_start(org_id, new_start, self.get_settings(org_id).accounting_start_date)
        before = self.get_settings(org_id)
        block = dict(((org.settings or {}).get("payments")) or {})
        impact: Optional[AccountingStartImpact] = None
        if dry_run:
            if new_start is not None and new_start != before.accounting_start_date:
                impact = self._accounting_start_impact(org_id, new_start)
            merged = {k: changes.get(k, getattr(before, k)) for k in PaymentSettings.model_fields if k not in ("accounting_start_date", "updated_by", "updated_at", "pay_due_example", "accounting_start_bounds")}
            regime_impact = None
            wanted = PaymentSettings(**{**merged})
            if self._regime_differs(self._regime_fields(wanted), self._regime_fields(before)):
                regime_impact = self._regime_impact(org_id, before, wanted, today, block)
            return PaymentSettingsChanged(**{**before.model_dump(), "pay_due_example": self.pay_due_example(org_id, wanted.pay_due_days, wanted.pay_due_lessons)}, dry_run=True, impact=impact or AccountingStartImpact(),
                                          regime_impact=regime_impact,
                                          pay_due_impact=self._pay_due_impact(org_id, wanted.pay_due_days, wanted.pay_due_lessons) if due_wanted else None)
        if not self._regime_differs(self._regime_fields(self._wanted_settings(before, changes)), self._regime_fields(before)):
            changes = {k: v for k, v in changes.items() if k not in REGIME_BODY_FIELDS}      # правка 3 (А7): a saving that does not change the MEANING of the way writes none of its fields (an old tab, any client: a hidden field is never changed silently)
        block.update(changes)
        if new_start is not None:
            block["accounting_start_date"] = new_start.isoformat()
        elif "accounting_start_date" not in block:
            block["accounting_start_date"] = before.accounting_start_date.isoformat()  # fix the effective date
        after = PaymentSettings(**{k: block[k] for k in PaymentSettings.model_fields if k in block and block[k] is not None
                                   and k != "accounting_start_date"})
        audit: List[Tuple[str, Dict[str, Any]]] = []         # Money-1 B9: what goes to the journal of the money settings (written in the same transaction)
        if due_wanted:
            was = {"days": before.pay_due_days, "lessons": before.pay_due_lessons}
            now = {"days": after.pay_due_days, "lessons": after.pay_due_lessons}
            audit.append(("pay_due_changed", {"before": was, "after": now, "to_due": due_impact.to_due if due_impact else None, "to_debt": due_impact.to_debt if due_impact else None,
                                              "text": tx.pay_due_changed_text(was, now, due_impact.to_due if due_impact else None, due_impact.to_debt if due_impact else None)}))
        if self._regime_differs(self._regime_fields(after), self._regime_fields(before)):
            ready = pre if pre is not None and pre[0] == self._regime_fields(before) and pre[1] == self._regime_fields(after) else None      # worked out before the lock (R3 №12)
            audit.append(("billing_regime_changed", ready[2] if ready is not None else self._safe_regime_audit(org_id, before, after, today)))       # the sums are read BEFORE the new settings are written
            if self._centre_is_empty(org_id):
                # R3c Г3: nobody was ever written, paid or opened in this centre: no past exists to keep - the new regime is the ONLY one, from the start (no «defer»)
                block["billing_history"] = [{"from": "min", **self._regime_fields(after)}]
            else:
                # LOGIC-A (F12): the new regime acts for every student from the start of HIS next period - a running period is never cut.  REGIME-PREVIEW А1: the SAME function gives the preview its history
                history, _, cancelled = ls.regime_history_after(block.get("billing_history"), self._regime_fields(before), self._regime_fields(after), today, bc.utc_now())
                block["billing_history"] = history
                if cancelled and history:
                    # ALGO-46: «Вернуть прежний способ» - today's version was DELETED, so the settings are the ones of the version that stands again, ALL FOUR fields (the ones that do not act in the way - the day of the shared
                    # month in a personal month, the size of a package in a calendar one - too: the saving of the day that was taken back must leave no trace in them)
                    block.update({k: history[-1][k] for k in REGIME_BODY_FIELDS if k in history[-1]})
        if recalc is not None and recalc != before.centre_cancel_recalc:
            # PAY-F: acts for the lessons dated from today; what was cancelled before is never recalculated
            history = [dict(h) for h in (block.get("recalc_history") or []) if isinstance(h, dict)]
            entry = {"from": today.isoformat(), "on": recalc, "at": bc.utc_now().isoformat()}      # Б7.9 п. 3: the exact moment of the switch (the moment of the event of a deduction)
            if history and history[-1].get("from") == today.isoformat():
                history[-1] = entry
            else:
                history.append(entry)
            block["recalc_history"] = history
            audit.append(("centre_cancel_recalc_changed", {
                "before": before.centre_cancel_recalc, "after": recalc, "from": today.isoformat(),
                "text": f"Перерасчёт за уроки, отменённые центром: {'включён' if before.centre_cancel_recalc else 'выключен'} → {'включён' if recalc else 'выключен'}; действует на уроки с {today.strftime('%d.%m.%Y')}, "
                        f"прошлые отмены не пересчитываются"}))
        if new_start is not None and new_start != before.accounting_start_date:
            audit.append(("accounting_start_changed", {
                "before": before.accounting_start_date.isoformat(), "after": new_start.isoformat(),
                "text": f"Начало учёта оплат: {before.accounting_start_date.strftime('%d.%m.%Y')} → {new_start.strftime('%d.%m.%Y')}"}))
        block["updated_by"] = str(actor_id)
        block["updated_at"] = _utcnow().isoformat()
        org.settings = {**(org.settings or {}), "payments": block}
        flag_modified(org, "settings")
        for action, details in audit:
            self.db.add(OrgMoneyAudit(org_id=UUID(str(org_id)), actor_id=UUID(str(actor_id)), action=action, details=details, occurred_at=_utcnow()))
        self.db.commit()
        logger.info(
            "payment settings updated org=%s actor=%s fields=%s",
            org_id, actor_id, sorted(list(changes) + (["accounting_start_date"] if new_start is not None else []) + (["centre_cancel_recalc"] if recalc is not None else [])),
        )
        return PaymentSettingsChanged(**self.get_settings(org_id).model_dump())

    def pay_due_example(self, org_id: str, days: int, lessons: int) -> PayDueExample:
        """PAY-DUE: the example under the setting of the term for the values ``days`` / ``lessons``, in the words of the server: the NEXT period of the centre from the business today (a fixed day: the next such day; the payment
        date: a period that starts today), the package sentence by M and the limit of days."""
        today = ps.business_today()
        regime = bl.regime_at(ls.load_settings(self.db, org_id).regimes, today)
        start = today
        if regime.mode == bl.CALENDAR and regime.anchor == ps.FIXED_DAY:
            start = today.replace(day=regime.billing_day)
            if start <= today:
                start = (today.replace(day=1) + timedelta(days=32)).replace(day=regime.billing_day)
        period = tx.pay_due_example_period(start, days)
        package = tx.pay_due_example_package(lessons, pay_due.PACKAGE_DUE_MAX_DAYS)
        return PayDueExample(period=period, package=package, text=package if regime.mode == bl.LESSONS else period)

    def _pay_due_impact(self, org_id: str, days: int, lessons: int) -> PayDueImpact:
        """PAY-DUE 10.6: who changes name by the term ``days`` / ``lessons``: ONE run of the ledgers and two classifications (the setting never reaches the ledger); nothing is written."""
        loader = self._loader(org_id)
        now: set = set()
        then: set = set()
        for e in loader.run(loader.select(scope="all")):
            if e.due.debt_amount > 0:
                now.add(e.student.id)
            if pay_due.classify(e.ledger, loader.today, days, lessons, loader.in_centre(e.student.id)).debt_amount > 0:
                then.add(e.student.id)
        to_due, to_debt = len(now - then), len(then - now)
        return PayDueImpact(to_due=to_due, to_debt=to_debt, texts=tx.pay_due_impact_texts(to_due, to_debt))

    def _safe_pay_due_impact(self, org_id: str, changes: Dict[str, Any]) -> Optional[PayDueImpact]:
        """Read BEFORE the row of the centre is locked; the journal never stops the owner from saving (a failure = a line without the numbers)."""
        before = self.get_settings(org_id)
        if not any(k in changes and changes[k] != getattr(before, k) for k in ("pay_due_days", "pay_due_lessons")):
            return None
        try:
            return self._pay_due_impact(org_id, changes.get("pay_due_days", before.pay_due_days), changes.get("pay_due_lessons", before.pay_due_lessons))
        except Exception:
            logger.exception("the effect of the new term of payment could not be worked out org=%s", org_id)
            return None

    def _centre_is_empty(self, org_id: Any) -> bool:
        """R3c Г3: THE one «the centre is empty for money»: no membership of a student in any group of the centre (live or closed), no payment (of any kind, cancelled too) and no opening balance."""
        group_ids = self.db.query(Group.id).filter(Group.org_id == org_id)
        if self.db.query(StudentGroup.id).filter(StudentGroup.group_id.in_(group_ids)).first() is not None:
            return False
        if self.db.query(StudentPayment.id).filter(StudentPayment.org_id == org_id).first() is not None:
            return False
        return self.db.query(MembershipOpeningBalance.id).filter(MembershipOpeningBalance.org_id == org_id).first() is None

    EMPTY_CENTRE_REGIME_TEXT = rp.EMPTY_CENTRE_TEXT      # R3d Д4: the words of the journal and of the trial of an empty centre (``_centre_is_empty``)

    def _regime_when(self, org_id: str, today: date) -> Tuple[str, str]:
        """R3d Д4: ``(the day the new mode acts from, the sentence about it)`` for the journal: an empty centre - from the start (as its history says), otherwise from the start of the next period of every student."""
        if self._centre_is_empty(org_id):
            return "min", self.EMPTY_CENTRE_REGIME_TEXT
        return today.isoformat(), ""            # a centre with a past: the rule «с начала следующего периода» is said by the window, the record does not repeat it

    def _regime_headline(self, before: PaymentSettings, after: PaymentSettings) -> str:
        was, now = self._regime_fields(before), self._regime_fields(after)
        what = []
        if was["period_mode"] != now["period_mode"] or (now["period_mode"] == "calendar" and was["billing_anchor"] != now["billing_anchor"]):
            what.append(f"«{tx.mode_title(self._mode_key(was))}» → «{tx.mode_title(self._mode_key(now))}»")
        if now["period_mode"] == "calendar" and now["billing_anchor"] == "fixed_day" and was["billing_day"] != now["billing_day"] and was["billing_anchor"] == "fixed_day":
            what.append(f"день общего месяца {was['billing_day']}-е → {now['billing_day']}-е")
        if now["period_mode"] == "lessons" and was["lessons_per_payment"] != now["lessons_per_payment"] and was["period_mode"] == "lessons":
            what.append(f"уроков в пакете {was['lessons_per_payment']} → {now['lessons_per_payment']}")
        return "Способ оплаты: " + "; ".join(what) if what else "Изменены настройки способа оплаты"

    def _regime_audit(self, org_id: str, before: PaymentSettings, after: PaymentSettings, today: date) -> Dict[str, Any]:
        """The record of a change of the way the centre counts the payments (Money-1 B9): from what to what and the SAME answer the window gave (REGIME-PREVIEW А4: the summary, the sections, the special students)."""
        impact = self._regime_impact(org_id, before, after, today)
        was, now = self._regime_fields(before), self._regime_fields(after)
        details = rp.journal_details(impact.model_dump(mode="json", by_alias=True))
        if impact.cancel_today:                    # FIX1 п. 12: the record says it is a cancel: today's version is deleted, there is no entry of the history to name a day of
            return {"kind": "cancel", "before": was, "after": now, **details, "text": rp.CANCEL_JOURNAL_TEXT}
        from_day, when = self._regime_when(org_id, today)
        head = self._regime_headline(before, after)
        text = f"{head}. {when}" if from_day == "min" else f"{head}. {impact.text}"            # FIX1 п. 18: the rule «начнёт действовать …» is said by the window, not repeated in the record
        return {"kind": "change", "before": was, "after": now, "from": from_day, **details, "text": text}

    def _safe_regime_audit(self, org_id: str, before: PaymentSettings, after: PaymentSettings, today: date) -> Dict[str, Any]:
        """R3 code №1 / №12: the journal never stops the owner from saving the settings - a failure of the sums gives a record WITHOUT sums (and says so)."""
        try:
            with self.db.begin_nested():            # a SAVEPOINT: a failed read never aborts the transaction that holds the lock of the settings
                return self._regime_audit(org_id, before, after, today)
        except Exception:
            logger.exception("the sums of the change of the billing mode could not be worked out org=%s", org_id)
            from_day, when = self._regime_when(org_id, today)
            return {"kind": "change", "before": self._regime_fields(before), "after": self._regime_fields(after), "from": from_day, "sums_available": False,
                    "text": f"{self._regime_headline(before, after)}. " + (when if from_day == "min" else "Суммы по ученикам не посчитаны")}

    def _precomputed_regime_audit(self, org_id: str, changes: Dict[str, Any], today: date) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]]:
        """R3 code №12: the sums of the journal are worked out BEFORE the row of the centre is locked (they read every account of the centre; under ``FOR UPDATE`` every insert with a foreign key
        to the centre - a payment, a mark - waited for them).  ``(fields before, fields after, the record)`` or ``None`` when the way of counting does not change."""
        before = self.get_settings(org_id)
        wanted = self._wanted_settings(before, changes)
        if not self._regime_differs(self._regime_fields(wanted), self._regime_fields(before)):
            return None
        return self._regime_fields(before), self._regime_fields(wanted), self._safe_regime_audit(org_id, before, wanted, today)

    @staticmethod
    def _mode_key(fields: Dict[str, Any]) -> str:
        return "lessons" if fields["period_mode"] == "lessons" else ("fixed_day" if fields["billing_anchor"] == "fixed_day" else "payment_date")

    def settings_history(self, org_id: str, *, limit: int = 50) -> Dict[str, Any]:
        """The journal of the money settings of the centre, the newest first (Money-1 B9): who, when, what, and the sums."""
        rows = (self.db.query(OrgMoneyAudit).filter(OrgMoneyAudit.org_id == org_id, OrgMoneyAudit.action.notin_(TRACE_ACTIONS))      # the lines of the payouts and of the reconciliation are not settings
                .order_by(OrgMoneyAudit.occurred_at.desc(), OrgMoneyAudit.id.desc()).limit(max(1, min(limit, 200))).all())
        names = {u.id: person_name(u.last_name, u.first_name) for u in self.db.query(User).filter(User.id.in_({r.actor_id for r in rows if r.actor_id}))} if rows else {}
        return {"items": [{"id": str(r.id), "at": r.occurred_at.isoformat() if r.occurred_at else None, "actor_id": str(r.actor_id) if r.actor_id else None,
                           "actor_name": names.get(r.actor_id), "action": r.action, "text": (r.details or {}).get("text") or "", "details": uz_pairs.read(r.details or {})} for r in rows]}

    def _regime_impact(self, org_id: str, before: PaymentSettings, wanted: PaymentSettings, today: date, block: Optional[Dict[str, Any]] = None) -> RegimeImpact:
        """REGIME-PREVIEW: dry run of a change of the billing mode / of the day of the shared month / of the size of a package - the periods and the sums of the NEW book against the OLD one (``regime_preview``).

        The history after the saving is made by the function the saving uses (``ledger_service.regime_history_after``): a second saving of the same day replaces or cancels today's version exactly as the saving will."""
        block = self._org_settings(org_id)[0] if block is None else block
        history, replaced, cancelled = ls.regime_history_after(block.get("billing_history"), self._regime_fields(before), self._regime_fields(wanted), today, bc.utc_now())
        data = rp.build_preview(self._loader(org_id, today, preview=True), today=today, history=history, replaced=replaced, cancelled=cancelled, centre_is_empty=lambda: self._centre_is_empty(org_id))
        return RegimeImpact.model_validate(data)

    def _check_accounting_start(self, org_id: str, new_start: date, today: date) -> None:
        """The start is not before 01.01.2020, not later than today + 31 days, and never later than the earliest live money
        event of the centre (a payment, a write-off, a refund, a transfer): that money would lose its place in the account."""
        if new_start < ACCOUNTING_START_MIN:
            raise AccountingStartRange("Начало учёта оплат — не раньше 01.01.2020")
        self._check_saved_payroll(org_id, new_start)
        if new_start > today + timedelta(days=ACCOUNTING_START_AHEAD_DAYS):
            raise AccountingStartRange("Начало учёта оплат — не позже, чем через 31 день от сегодня")
        firsts = [
            self.db.query(func.min(StudentPayment.paid_on)).filter(
                StudentPayment.org_id == org_id, StudentPayment.voided_at.is_(None), StudentPayment.kind == "payment").scalar(),
            self.db.query(func.min(StudentWriteoff.effective_on)).filter(
                StudentWriteoff.org_id == org_id, StudentWriteoff.voided_at.is_(None)).scalar(),
            self.db.query(func.min(StudentRefund.effective_on)).filter(
                StudentRefund.org_id == org_id, StudentRefund.voided_at.is_(None)).scalar(),
        ]
        moved = self.db.query(func.min(MembershipTransfer.at)).filter(
            MembershipTransfer.org_id == org_id, MembershipTransfer.voided_at.is_(None)).scalar()
        if moved is not None:
            firsts.append(ps.business_date(moved))
        earliest = min((d for d in firsts if d is not None), default=None)
        if earliest is not None and new_start > earliest:
            raise AccountingStartRange(f"Есть оплаты до этой даты: {earliest.strftime('%d.%m.%Y')}")

    def _saved_payroll_months(self, org_id: str) -> List[date]:
        """LEDGER-FREEZE Б4: the first days of the months that have a SAVED sheet of the payroll (any teacher), oldest first."""
        return [m for (m,) in self.db.query(PayrollSheet.period_month).filter(PayrollSheet.org_id == org_id).distinct().order_by(PayrollSheet.period_month).all()]

    def accounting_start_bounds(self, org_id: str) -> AccountingStartBounds:
        """LEDGER-FREEZE Б4: the dates the start of the accounting may take NOW, and why the others are refused (the words of the server; the screen does not offer a date beyond them).  A month with a saved sheet of
        the payroll is never crossed: the start moves only inside the span that touches no such month.  ``min_date`` / ``max_date`` are inclusive; ``None`` - no limit on that side."""
        old = self.get_settings(org_id).accounting_start_date
        saved = self._saved_payroll_months(org_id)
        last_before = month_first(old - timedelta(days=1))         # the last month a move EARLIER would touch (the month of the day before the start)
        earlier = [m for m in saved if m <= last_before]
        later = [m for m in saved if m >= month_first(old)]
        low = min(old, (month_last(earlier[-1]) + timedelta(days=1))) if earlier else None
        high = max(old, later[0]) if later else None
        return AccountingStartBounds(
            min_date=low, max_date=high,
            min_reason=tx.accounting_start_saved_text(earlier[-1], low, earlier=True) if low is not None else None,
            max_reason=tx.accounting_start_saved_text(later[0], high, earlier=False) if high is not None else None)

    def _check_saved_payroll(self, org_id: str, new_start: date) -> None:
        """LEDGER-FREEZE Б4: a month with a saved sheet between the old and the new start (either way) is refused: the sheet is a fact the teacher was told, the accounting start would move what it was made of."""
        old = self.get_settings(org_id).accounting_start_date
        if new_start == old:
            return
        bounds = self.accounting_start_bounds(org_id)
        if new_start < old and bounds.min_date is not None and new_start < bounds.min_date:
            raise AccountingStartRange(bounds.min_reason)
        if new_start > old and bounds.max_date is not None and new_start > bounds.max_date:
            raise AccountingStartRange(bounds.max_reason)

    def _check_openings_for_start(self, org_id: str, new_start: date, old_start: date) -> None:
        """OPENING-BULK: an opening balance is a fact with dates.  Moving the start EARLIER makes the days from the new start chargeable: a debt dated
        inside them (``new_start <= debt_on < old_start``) would be counted twice (the debt and the charges of those days) - refused, remove or correct
        those openings first.  «Оплачено до» never blocks (the floor of the charges is D + 1); a later start never blocks (``openings_to_review`` warns)."""
        if new_start >= old_start:
            return
        n = self.db.query(func.count(MembershipOpeningBalance.id)).filter(
            MembershipOpeningBalance.org_id == org_id, MembershipOpeningBalance.voided_at.is_(None),
            MembershipOpeningBalance.debt_on >= new_start, MembershipOpeningBalance.debt_on < old_start).scalar()
        if n:
            raise AccountingStartRange(
                f"У {n} остатков дата долга не раньше {new_start.strftime('%d.%m.%Y')} (двойной счёт): сначала уберите или исправьте эти остатки")

    def _openings_to_review(self, org_id: str, new_start: date) -> int:
        """Openings whose «оплачено до» is before the day preceding the new start: they stay as they are (never changed silently), the owner is warned."""
        return int(self.db.query(func.count(MembershipOpeningBalance.id)).filter(
            MembershipOpeningBalance.org_id == org_id, MembershipOpeningBalance.voided_at.is_(None),
            MembershipOpeningBalance.paid_until < new_start - timedelta(days=1)).scalar() or 0)

    def _accounting_start_impact(self, org_id: str, new_start: date) -> AccountingStartImpact:
        """How many memberships get a NEW debt (and how much debt appears) if the accounting starts on ``new_start``."""
        today = ps.business_today()
        current = ls.load_settings(self.db, org_id)
        moved = replace(current, accounting_start=new_start)
        old_loader = ls.LedgerLoader(self.db, org_id, today, current)
        new_loader = ls.LedgerLoader(self.db, org_id, today, moved)
        ids = list(dict.fromkeys(old_loader.select(scope="all") + new_loader.select(scope="all")))
        old = {r.membership.id: r.ledger for r in old_loader.run(ids)}
        new = {r.membership.id: r.ledger for r in new_loader.run(ids)}
        grew = [m for m in new if new[m].debt > (old[m].debt if m in old else 0)]
        return AccountingStartImpact(
            memberships_with_new_debt=len(grew), debt_delta=sum(l.debt for l in new.values()) - sum(l.debt for l in old.values()),
            memberships_with_changed_advance=len({m for m in new if new[m].advance != (old[m].advance if m in old else 0)}),
            advance_delta=sum(l.advance for l in new.values()) - sum(l.advance for l in old.values()),
            refundable_delta=sum(l.refundable for l in new.values()) - sum(l.refundable for l in old.values()),
            openings_to_review=self._openings_to_review(org_id, new_start))

    # -------------------------------------------------------------- loading

    def _loader(self, org_id: str, today: Optional[date] = None, *, recalc: bool = True, preview: bool = False, terms: bool = True) -> ls.LedgerLoader:
        loader = ls.LedgerLoader(self.db, str(org_id), today or ps.business_today(), recalc=recalc, preview=preview, terms=terms)
        if self._facts_memory is not None:
            loader.share_group_facts(self._facts_memory)
        return loader

    # ------------------------------------------------------------ serialising

    def _users(self, ids: Iterable[Optional[UUID]]) -> Dict[UUID, User]:
        wanted = {i for i in ids if i}
        if not wanted:
            return {}
        return {u.id: u for u in self.db.query(User).filter(User.id.in_(wanted)).all()}

    def _staff_of(self, org_id: str, ids: Iterable[Optional[UUID]]) -> Dict[UUID, User]:
        """Money-1 G-9: the users of ONE centre by id - for ids that come from the caller (a filter), which may name a user of another centre.  A name of the rows of a
        centre is never in doubt (``_users``); a name that a stranger can ask for is cut at the centre."""
        wanted = {i for i in ids if i}
        if not wanted:
            return {}
        rows = (self.db.query(User).join(OrganizationMember, OrganizationMember.user_id == User.id)
                .filter(User.id.in_(wanted), OrganizationMember.org_id == org_id).all())
        return {u.id: u for u in rows}

    def _links(self, payments: Iterable[StudentPayment], actor_role: Optional[str] = None) -> _Links:
        """Where the carry-overs among ``payments`` come from and where the stamped ones went (LEGACY rows only); which of them are RESTORATIONS of a cancelled payment (Money-2 T7)."""
        payments = list(payments)
        all_payments = payments
        replaced_by: Dict[UUID, Optional[int]] = {}
        voided = [p.id for p in payments if p.voided_at is not None]
        if voided:
            for old_id, receipt_no in self.db.query(StudentPayment.replaces_payment_id, StudentPayment.receipt_no).filter(StudentPayment.replaces_payment_id.in_(voided)).order_by(StudentPayment.created_at).all():
                replaced_by.setdefault(old_id, receipt_no)
        restored: Dict[UUID, int] = {}
        replacing = [p.id for p in payments if p.replaces_payment_id]
        if replacing:
            for snapshot in self.db.query(GroupAudit.snapshot).filter(
                    GroupAudit.org_id == payments[0].org_id, GroupAudit.action == AUDIT_PAYMENT_REPLACE, GroupAudit.snapshot["event"].astext == "payment_restored",
                    GroupAudit.snapshot["new_payment_id"].astext.in_([str(i) for i in replacing])).all():
                restored[UUID(snapshot[0]["new_payment_id"])] = snapshot[0].get("receipt_no")
        payments = [p for p in payments if p.carried_from_payment_id or p.carried_out_at]
        sources: Dict[UUID, CarriedFromOut] = {}
        ids = {p.carried_from_payment_id for p in payments if p.carried_from_payment_id}
        if ids:
            for pid, name in (
                self.db.query(StudentPayment.id, Group.name)
                .join(Group, Group.id == StudentPayment.group_id)
                .filter(StudentPayment.id.in_(ids))
                .all()
            ):
                sources[pid] = CarriedFromOut(payment_id=str(pid), group_name=name or "")
        targets: Dict[UUID, Optional[str]] = {}
        stamped = {p.id for p in payments if p.carried_out_at is not None}
        if stamped:
            for source_id, name in (
                self.db.query(StudentPayment.carried_from_payment_id, Group.name)
                .join(Group, Group.id == StudentPayment.group_id)
                .filter(
                    StudentPayment.carried_from_payment_id.in_(stamped),
                    StudentPayment.voided_at.is_(None),
                )
                .order_by(StudentPayment.created_at)
                .all()
            ):
                targets[source_id] = name
        return _Links(sources, targets, restored, self._restorable_ids(all_payments, replaced_by, actor_role) if actor_role else set(), replaced_by)

    def _payment_out(
        self,
        payment: StudentPayment,
        users: Dict[UUID, User],
        links: Optional[_Links] = None,
        files: Optional[Dict[UUID, List[PaymentFileOut]]] = None,
        ledger: Optional[bl.Ledger] = None,
    ) -> PaymentOut:
        legacy = payment.valid_from is not None
        first, through = payment.valid_from, payment.valid_to
        allocation = None
        if ledger is not None and payment.voided_at is None and payment.kind == "payment" and str(payment.id) in ledger.net_money:
            allocation = pv.payment_allocation(ledger, str(payment.id))
            if not legacy:  # the old front reads a period: the first one reached and "paid until" (one release)
                first, through = pv.shim_period(ledger, str(payment.id))
        return PaymentOut(
            id=str(payment.id),
            membership_id=str(payment.membership_id),
            amount=int(payment.amount),
            currency=payment.currency,
            paid_on=payment.paid_on,
            valid_from=first,
            valid_to=through,
            lessons_count=payment.lessons_count,
            legacy_period=legacy,
            method=payment.method or "unknown",
            kind=payment.kind or "payment",
            allocation=allocation,
            note=payment.note,
            replaces_payment_id=str(payment.replaces_payment_id) if payment.replaces_payment_id else None,
            restored_from_receipt_no=links.restored.get(payment.id) if links else None,
            restorable=bool(links) and payment.id in links.restorable,
            replaced_by_receipt_no=links.replaced_by.get(payment.id) if links else None,
            receipt_no=payment.receipt_no,
            partial_period=bool(payment.partial_period),
            files=list(files.get(payment.id, ())) if files else [],
            carried_from=links.sources.get(payment.carried_from_payment_id) if links else None,
            carried_out=(
                CarriedOutOut(
                    date=ps.business_date(payment.carried_out_at), group_name=links.targets.get(payment.id)
                )
                if links and payment.carried_out_at is not None
                else None
            ),
            created_by=str(payment.created_by) if payment.created_by else None,
            created_by_name=_person(users.get(payment.created_by)),
            created_at=_iso(payment.created_at),
            voided_at=_iso(payment.voided_at),
            voided_by=str(payment.voided_by) if payment.voided_by else None,
            voided_by_name=_person(users.get(payment.voided_by)),
            void_reason=payment.void_reason,
        )

    def _rows(self, entries: Sequence[ls.MembershipLedger], tab: Optional[str] = None) -> List[MembershipPaymentRow]:
        last = {e.membership.id: (e.payments[-1] if e.payments else None) for e in entries}
        users = self._users(x for p in last.values() if p for x in (p.created_by, p.voided_by))
        files = load_files(self.db, [p.id for p in last.values() if p])
        forecast = entries[0].loader.forecasts(entries) if entries and entries[0].loader is not None else {}     # PAY-F: «хватит до» of the packages
        today = entries[0].inp.today if entries else ps.business_today()
        from . import pay_from_edit  # lazy: the correction of «Оплата с» reads the ledger service

        pay_from = pay_from_edit.lines(self.db, entries)          # ALGO-101: ``payFrom`` of every row, a fixed number of queries
        rows = []
        for e in entries:
            l, payment = e.ledger, last[e.membership.id]
            r = l.status
            rows.append(
                MembershipPaymentRow(
                    membership_id=str(e.membership.id),
                    student_id=str(e.student.id),
                    student_name=person_name(e.student.last_name, e.student.first_name) or "",
                    display_id=e.student.display_id,
                    class_level=e.student.class_level,
                    group_id=str(e.group.id),
                    group_name=e.group.name,
                    teacher_id=str(e.group.teacher_id) if e.group.teacher_id else None,
                    teacher_name=_person(e.teacher),
                    is_primary=str(e.student.group_id or "") == str(e.group.id),
                    is_active=bool(e.membership.is_active),
                    price=PriceOut(**pricing.price_dict(e.price)),
                    monthly_fee=e.price.amount,
                    status=pv.unpaid_status(e),
                    period_mode=l.mode,
                    paid_until=r.paid_until,
                    days_overdue=None if e.due.unpaid > 0 else r.days_overdue,
                    days_left=r.days_left,
                    lessons_total=r.lessons_total,
                    lessons_used=r.lessons_used,
                    lessons_left=r.lessons_left, paid_through_forecast=forecast.get(e.membership.id),
                    last_payment=self._payment_out(payment, users, None, files, l) if payment else None,
                    unpaid=l.debt, advance=l.advance,
                    partial_credit=l.partial_credit, price_missing=bl.F_PRICE_MISSING in l.flags,
                    lessons_unpaid=l.lessons.unpaid if l.lessons else 0, refundable=l.refundable, **tx.kept_fields(l),
                    writeoff_allowed=l.debt > 0,
                    paused=self._paused_range(e), opening=self._opening_brief(e),
                    price_ends_on_leave=bool(e.membership.is_active and e.price.source == pricing.SOURCE_OVERRIDE and e.price.amount is not None),
                    debt_age_bucket=pv.debt_age_basket(e.due.overdue_days) if e.due.debt_amount > 0 else None,
                    payFrom=pay_from.get(e.membership.id),
                    **dict(zip(("tab_text", "tab_sub"), pv.tab_words(e, tab))),
                    **pv.unpaid_fields(e, today),
                )
            )
        return rows

    @staticmethod
    def _paused_range(e: ls.MembershipLedger) -> Optional[PausedRange]:
        """The pause that holds today (only when the status is ``paused``)."""
        until = e.ledger.status.paused_until
        if until is None:
            return None
        today = e.inp.today
        first = next((p.first_day for p in e.pauses if p.first_day <= today <= until), today)
        return PausedRange(**{"from": min(first, today), "to": until})

    @staticmethod
    def _opening_brief(e: ls.MembershipLedger) -> Optional[OpeningBrief]:
        o = e.opening
        if o is None:
            return None
        return OpeningBrief(id=str(o.id), paid_until=o.paid_until, debt_amount=int(o.debt_amount) if o.debt_amount else None,
                            debt_on=o.debt_on)

    def _row(self, org_id: str, membership_id: UUID) -> MembershipPaymentRow:
        found = self._loader(org_id).run([membership_id])
        if not found:
            raise PaymentNotFound("Членство не найдено")
        return self._rows(found)[0]

    # -------------------------------------------------------------- reading

    def summary(self, org_id: str, *, use_cache: bool = False, use_index: bool = False, fresh: bool = False, arrived_at: Optional[float] = None) -> PaymentsSummary:
        """The counters of the menu and of the banner.  ``use_cache=True`` is for the GET of the summary ONLY (the router): a stored answer is served while the generations (Redis) and the
        business day are the same as when it was worked out and its time is not out.  The default - and every answer of a write - is the calculation, never the cache (READY-1 Б И3).
        ``use_index=True`` (ALGO-79, the router only, flag ``PAYMENTS_INDEX``): the readers who come before a calculation starts share ONE calculation of the centre, and its result is kept while nothing is
        written (``payments_index``); no old cache then.  ``fresh=True``: the reader has just written himself - never a kept result.  ``arrived_at``: ``time.monotonic()`` of the arrival of the request."""
        if use_index:
            return self._indexed(org_id, fresh, arrived_at).summary.model_copy()
        today = ps.business_today()      # ONE call of the clock: the day of the key and the ``today`` of the calculation
        token = lg.read_token(org_id, today.isoformat()) if use_cache and SUMMARY_TTL_SECONDS > 0 else None      # BEFORE the calculation: a write that lands meanwhile moves the counters past this token
        if token is not None:
            hit = _SUMMARY_CACHE.get(str(org_id))
            if hit and hit[0] > time.monotonic() and hit[1] == token:
                uz_pairs.adopt(hit[3])
                return hit[2]
        loader = self._loader(org_id, today)
        with uz_pairs.collecting() as pairs:      # UZ-С1 п. 9: the Uzbek pairs of a result that others may read are collected whatever the language of this reader (nothing without ALGO_UZ_TEXTS=1)
            # wave C MN-05: ONE select - "all" holds every tracked membership (``select``: tracked OR a stay since the start OR money), and the tracked ones are told apart by the same condition in Python
            entries = loader.run(loader.select(scope="all"))
            result = self._summary_of(entries, loader, org_id)
        uz_pairs.adopt(pairs)
        if token is not None:
            _SUMMARY_CACHE[str(org_id)] = (time.monotonic() + SUMMARY_TTL_SECONDS, token, result, pairs)
        return result

    @staticmethod
    def _is_tracked_entry(e: ls.MembershipLedger) -> bool:
        """Active membership of an active group of a student who is not archived (the same condition as the SQL of ``tracked`` in ``LedgerLoader``)."""
        return bool(e.membership.is_active is True and e.group.status == "active" and e.student.status is not None and e.student.status != "archived")

    def _summary_of(self, entries: Sequence[ls.MembershipLedger], loader: ls.LedgerLoader, org_id: str) -> PaymentsSummary:
        """The summary of the centre from the ledgers of ``scope="all"`` (the body of ``summary`` - read by the old path and by the calculation of the index)."""
        tracked = {e.membership.id for e in entries if self._is_tracked_entry(e)}
        counts = {s: 0 for s in ps.STATUSES}
        tracked_total = 0
        debt_total = due_total = advance_total = with_debt = 0
        students_debt: set = set()
        students_due: set = set()
        students_advance: set = set()
        students_paused: set = set()
        students_left_advance: set = set()      # PAY-TAILS Б5.5: the students whose advance sits on a CLOSED membership
        buckets = {pv.BUCKET_DEBTORS: 0, pv.BUCKET_TO_PAY: 0, pv.BUCKET_EXPIRING: 0, pv.BUCKET_ACTIVE: 0, pv.BUCKET_PAUSED: 0, pv.BUCKET_ADVANCE: 0}      # ROWS (memberships) per tab
        bucket_students: Dict[str, set] = {k: set() for k in buckets}                                                                   # DISTINCT students per tab
        price_missing = 0
        nearest: Optional[date] = None
        ages = {k: {"students": set(), "memberships": 0, "debt_total": 0} for k in pv.DEBT_AGE_BASKETS}      # Money-2 T18: the debtors by the age of the debt (K)
        for e in entries:
            l, d = e.ledger, e.due
            debt_total += d.debt_amount
            due_total += d.due_amount
            advance_total += l.advance
            if d.debt_amount > 0:
                with_debt += 1
                students_debt.add(e.student.id)
                basket = ages[pv.debt_age_basket(d.overdue_days)]
                basket["students"].add(e.student.id)
                basket["memberships"] += 1
                basket["debt_total"] += d.debt_amount
            if d.due_amount > 0:
                students_due.add(e.student.id)
                if d.due_until is not None and (nearest is None or d.due_until < nearest):
                    nearest = d.due_until
            if pv.in_tab(e, pv.BUCKET_ADVANCE):
                students_advance.add(e.student.id)
                buckets[pv.BUCKET_ADVANCE] += 1
                bucket_students[pv.BUCKET_ADVANCE].add(e.student.id)
                if pv.is_closed(e):
                    students_left_advance.add(e.student.id)
            for tab in (pv.BUCKET_DEBTORS, pv.BUCKET_TO_PAY):
                if pv.in_tab(e, tab):
                    buckets[tab] += 1
                    bucket_students[tab].add(e.student.id)
            calm = pv.calm_bucket(e)
            if calm:
                buckets[calm] += 1
                bucket_students[calm].add(e.student.id)
                if calm == pv.BUCKET_PAUSED:
                    students_paused.add(e.student.id)
            if e.membership.id in tracked and pv.price_missing(e) and l.status.status != ps.FREE and d.unpaid <= 0:
                price_missing += 1
            if e.membership.id not in tracked:
                continue
            tracked_total += 1
            counts[l.status.status] += 1
        from . import lessons_start as lstart

        open_groups = lstart.open_groups(self.db, org_id, entries, loader)          # ALGO-95: from the ledgers the book has just worked out - no calculation of its own
        settings = self.get_settings(org_id)
        result = PaymentsSummary(
            as_of=loader.today.isoformat(),
            ends_today=counts[ps.ENDS_TODAY],
            expiring=counts[ps.EXPIRING],
            none=counts[ps.NONE],
            active=counts[ps.ACTIVE] + counts[ps.FREE],
            free=counts[ps.FREE],
            tracked_total=tracked_total,
            period_mode=loader.settings.current.mode,
            lessons_per_payment=settings.lessons_per_payment,
            debt_total=debt_total, debtors=len(students_debt), due_total=due_total, due_students=len(students_due),
            due_nearest=DueNearest(date=nearest, text=tx.due_until_phrase(nearest, loader.today)) if nearest is not None else None,
            advance_total=advance_total, students_with_advance=len(students_advance), advance_left_students=len(students_left_advance),
            advance_text=tx.advance_card_text(len(students_advance), len(students_left_advance)), memberships_with_debt=with_debt,
            accounting_start_date=loader.settings.accounting_start,
            paused=counts[ps.PAUSED],
            buckets=PaymentsBuckets(**{k: len(v) for k, v in bucket_students.items()}), bucket_rows=PaymentsBuckets(**buckets), price_missing=price_missing, students_paused=len(students_paused),
            pay_due_days=settings.pay_due_days, pay_due_lessons=settings.pay_due_lessons, pay_due_package_max_days=pay_due.PACKAGE_DUE_MAX_DAYS,
            debt_ages=[DebtAgeBasket(bucket=k, students=len(v["students"]), memberships=v["memberships"], debt_total=v["debt_total"]) for k, v in ages.items()],
            lessonsStartOpen=LessonsStartOpen(count=len(open_groups), text=lstart.open_text(len(open_groups)), groups=[LessonsStartOpenGroup(id=str(g.id), name=g.name) for g in open_groups[:3]]) if open_groups else None,
        )
        return result

    @staticmethod
    def _sort_keys() -> Dict[str, Any]:
        """The six sort keys of the lists by the name of their kind (``pi.sort_kind`` says which kind a tab and ``sort`` use); the index stores the six of every row."""
        def name(e: ls.MembershipLedger):
            return (person_name(e.student.last_name, e.student.first_name) or "").lower(), e.group.name.lower(), str(e.membership.id)

        def advance_key(e: ls.MembershipLedger):      # PAY-TAILS Б1.1: the closed memberships first (the freshest leaving on top, the archive after them), then the open ones by the advance, the biggest first
            gone = pv.left_on(e)
            return (not pv.is_closed(e), -(gone.toordinal() if gone else 0), -e.ledger.advance, *name(e))

        def settled_key(e: ls.MembershipLedger):      # the debt first (the biggest), then «к оплате», then the advance (the biggest), then the name
            weight = 0 if e.due.debt_amount > 0 else 1 if e.due.due_amount > 0 else 2
            return (weight, -(e.ledger.advance if weight == 2 else e.due.unpaid), *name(e))

        return {
            "advance": advance_key,
            "left_open": settled_key,
            "to_pay": lambda e: (e.due.due_until or date.max, *name(e)),          # the nearest term first; the same term - by the name (stable pages)
            "debt": lambda e: (-e.due.debt_amount, -e.due.overdue_days, *name(e)),          # the biggest debt first, then the oldest (K)
            "expiring": lambda e: (e.ledger.status.days_left if e.ledger.status.days_left is not None else 10**9, *name(e)),
            "name": name,
        }

    @staticmethod
    def _sort_key(bucket: str, by_debt: bool):
        return PaymentService._sort_keys()[pi.sort_kind(bucket, by_debt)]

    def _status_page_light(self, org_id: str, *, group_id: Optional[UUID], teacher_id: Optional[UUID], search: Optional[str], limit: int, offset: int) -> Optional[PaymentStatusPage]:
        """READY1-FIX-B 4.2: the tab «Все» - the light list of the scope (the same SQL filters), sorted by the SAME ``_sort_key``, the ledger only for the page.
        A row depends on the other participations only through the chain of its transfers (read to the end, or ``chain_cut``) and on the other participations of its student (read from the base for every
        student of the page, ``_load_left_days``); if the chain was cut at MAX_TRANSFER_HOPS the answer is not trusted: None = the whole request goes the full way with a fresh loader."""
        loader = self._loader(org_id)
        rows = loader.select_light(group_id=group_id, teacher_id=teacher_id, search=search, scope="tracked")
        fake = [SimpleNamespace(membership=SimpleNamespace(id=r[0]), student=SimpleNamespace(id=r[1], last_name=r[2], first_name=r[3]), group=SimpleNamespace(name=r[4])) for r in rows]
        fake.sort(key=self._sort_key(ps.BUCKET_ALL, False))
        page = [e.membership.id for e in fake[offset : offset + limit]]
        entries = loader.run(page)          # the pauses of the OTHER participations of the student are read by the loader itself (``_load_other_pauses``, ALGO-77): no second list of ids (ALGO-72 Д3)
        if loader.chain_cut:
            return None
        return PaymentStatusPage(
            items=self._rows(entries, ps.BUCKET_ALL), total=len(fake), limit=limit, offset=offset, as_of=loader.today.isoformat(),
            students=len({e.student.id for e in fake}), amount_total=0, left_students=0, left_count=0,
        )

    def status_page(
        self,
        org_id: str,
        *,
        bucket: str = ps.BUCKET_ALL,
        group_id: Optional[UUID] = None,
        teacher_id: Optional[UUID] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        sort: Optional[str] = None,
        age: Optional[str],
        left_only: bool = False,
        use_index: bool = False,
        fresh: bool = False,
        arrived_at: Optional[float] = None,
    ) -> PaymentStatusPage:
        """``use_index=True`` (ALGO-79 C1a, the router only, flag ``PAYMENTS_INDEX``): the list is a slice of the ONE calculation of the centre the readers share (``payments_index``); a request of one group reads the
        group alone (one load of the scope ``all``: the tab and the six counters of the group come from the same load).  The default is the old way, unchanged (the reference of the tests)."""
        if use_index:
            return self._status_page_indexed(org_id, bucket=bucket, group_id=group_id, teacher_id=teacher_id, search=search, limit=limit, offset=offset, sort=sort, age=age, left_only=left_only,
                                             fresh=fresh, arrived_at=arrived_at)
        if LIGHT_STATUS_PAGE and bucket == ps.BUCKET_ALL and sort != "debt" and age is None and not left_only:
            light = self._status_page_light(org_id, group_id=group_id, teacher_id=teacher_id, search=search, limit=limit, offset=offset)
            if light is not None:
                return light
        loader = self._loader(org_id)
        if bucket == pv.BUCKET_DEBT_ALIAS:                   # the old name of the debtors tab
            bucket = pv.BUCKET_DEBTORS
        scope = "all" if bucket in pv.CLOSED_TABS else "tracked"      # the tabs of an unpaid sum, of the advance and of a group's closed memberships include a student who left / a closed participation
        entries = loader.load(group_id=group_id, teacher_id=teacher_id, search=search, scope=scope)
        if bucket in (pv.BUCKET_DEBTORS, pv.BUCKET_TO_PAY, pv.BUCKET_EXPIRING, pv.BUCKET_ACTIVE, pv.BUCKET_PAUSED, pv.BUCKET_ADVANCE, pv.BUCKET_LEFT_OPEN):
            picked = [e for e in entries if pv.in_tab(e, bucket)]
        else:
            picked = [e for e in entries if ps.in_bucket(e.ledger.status.status, bucket)]
        if age is not None:                                  # Money-2 T18: the basket of the age of the debt (a row without a debt is in none)
            picked = [e for e in picked if e.due.debt_amount > 0 and pv.debt_age_basket(e.due.overdue_days) == age]
        left_students = len({e.student.id for e in picked if pv.is_closed(e)}) if bucket == pv.BUCKET_ADVANCE else 0      # counted BEFORE ``left_only``: the toggle keeps its number
        if left_only and bucket == pv.BUCKET_ADVANCE:
            picked = [e for e in picked if pv.is_closed(e)]
        picked.sort(key=self._sort_key(bucket, sort == "debt"))
        page = picked[offset : offset + limit]
        part = ((lambda e: e.due.debt_amount) if bucket == pv.BUCKET_DEBTORS else (lambda e: e.due.due_amount) if bucket == pv.BUCKET_TO_PAY
                else (lambda e: e.ledger.advance) if bucket == pv.BUCKET_ADVANCE else (lambda e: 0))
        return PaymentStatusPage(
            items=self._rows(page, bucket), total=len(picked), limit=limit, offset=offset, as_of=loader.today.isoformat(),
            students=len({e.student.id for e in picked}), amount_total=sum(part(e) for e in picked),
            left_students=left_students, left_count=len(picked) if bucket == pv.BUCKET_LEFT_OPEN else 0,
        )

    # ---------------------------------------------------- the index (ALGO-79 C1a)

    def _indexed(self, org_id: str, fresh: bool = False, arrived_at: Optional[float] = None) -> pi.CentreResult:
        """The kept result of the centre when nothing was written since (never for ``fresh``), else the result of a calculation that starts after THIS call (``pi.COALESCER``: one calculation for all the
        readers who came before it started)."""
        bind = self.db.get_bind()
        result = pi.COALESCER.get(str(org_id), lambda at: PaymentService._lead(bind, str(org_id), at), fresh=fresh, arrived_at=arrived_at)
        uz_pairs.adopt(result.pairs)            # UZ-С1 п. 9: the phrases of a shared result come with their Uzbek pairs, from the store, from a flight, whoever counted
        return result

    @staticmethod
    def _lead(bind: Any, org_id: str, at: Any) -> pi.CentreResult:
        """What a LEADER does: his own session and connection, the snapshot of one moment (``REPEATABLE READ``, read only: the summary and every tab are equal by the sum); closed in any outcome."""
        session = Session(bind=bind)
        try:
            options = {"isolation_level": "REPEATABLE READ", "postgresql_readonly": True} if session.get_bind().dialect.name == "postgresql" else {}
            session.connection(execution_options=options)      # the FIRST command: the level is set before the first query
            return PaymentService(session)._centre_result(org_id, at)      # (the snapshot of PostgreSQL is taken by the first QUERY, not by BEGIN: the read of the settings of the centre by the loader)
        finally:
            try:
                session.rollback()
            finally:
                session.close()

    def _centre_result(self, org_id: str, at: Any = None) -> pi.CentreResult:
        """ONE calculation of the whole centre: the summary and the finished rows of every participation (``scope="all"``).  Nothing of the loader, the session or the ORM is kept in the result.
        ``at`` (the points of the leader, tests only) is called when the snapshot is open: the loader's first query - the settings of the centre - has taken it."""
        today = ps.business_today()
        loader = self._loader(org_id, today)
        if at is not None:
            at("after_snapshot")
        with uz_pairs.collecting() as pairs:      # UZ-С1 п. 9 (nothing without ALGO_UZ_TEXTS=1)
            entries = loader.run(loader.select(scope="all"))
            summary = self._summary_of(entries, loader, org_id)
            rows = self._index_rows(entries)
        return pi.CentreResult(day=today, as_of=loader.today.isoformat(), summary=summary, rows=rows, settings=loader.settings, pairs=pairs)

    INDEX_CHUNK = 400      # rows worked into their pydantic form at once (whole groups: the forecast of a package reads the schedule of a group once per run)

    def _index_rows(self, entries: Sequence[ls.MembershipLedger]) -> Tuple[pi.IndexRow, ...]:
        """The compact rows of ``entries``: the pydantic rows are made a chunk at a time and turned into their JSON bytes at once, so the full set of them never lives together with the calculation."""
        count = len(entries)
        ranks = pi.ranks_of(count, {kind: (lambda i, key=key: key(entries[i])) for kind, key in self._sort_keys().items()})
        order = sorted(range(count), key=lambda i: str(entries[i].group.id))      # a chunk is made of whole groups
        out: List[Optional[pi.IndexRow]] = [None] * count
        at = 0
        while at < count:
            stop = min(at + self.INDEX_CHUNK, count)
            while stop < count and entries[order[stop]].group.id == entries[order[stop - 1]].group.id:
                stop += 1
            chunk = order[at:stop]
            rows = self._rows([entries[i] for i in chunk])
            for i, row in zip(chunk, rows):
                e = entries[i]
                out[i] = pi.IndexRow(
                    payload=row.model_dump_json(by_alias=True).encode("utf-8"), membership_id=row.membership_id, student_id=row.student_id,
                    teacher_id=sys.intern(row.teacher_id) if row.teacher_id else None, tracked=self._is_tracked_entry(e), status=sys.intern(e.ledger.status.status),
                    tabs=pi.tabs_mask([tab for tab in pi.ROW_TABS if pv.in_tab(e, tab)]), closed=pv.is_closed(e), debt=e.due.debt_amount, due=e.due.due_amount, advance=e.ledger.advance,
                    age_bucket=row.debt_age_bucket, advance_words=pv.tab_words(e, pv.BUCKET_ADVANCE), ranks=ranks[i],
                )
            at = stop
        return tuple(out)  # type: ignore[arg-type]

    def _status_page_indexed(self, org_id: str, *, bucket: str, group_id: Optional[UUID], teacher_id: Optional[UUID], search: Optional[str], limit: int, offset: int, sort: Optional[str],
                             age: Optional[str], left_only: bool, fresh: bool = False, arrived_at: Optional[float] = None) -> PaymentStatusPage:
        if bucket == pv.BUCKET_DEBT_ALIAS:                   # the old name of the debtors tab
            bucket = pv.BUCKET_DEBTORS
        counts = group_id is not None or teacher_id is not None
        if group_id is not None:                             # a group: never the result of the centre (it would be a calculation of the centre for one group); ONE load of the scope ``all`` of the group
            loader = self._loader(org_id)
            entries = loader.load(group_id=group_id, teacher_id=teacher_id, scope="all")
            rows = self._index_rows(entries)
            wanted = {str(i) for i in loader.select(group_id=group_id, teacher_id=teacher_id, search=search, scope="all")} if search else None
            as_of = loader.today.isoformat()
        else:
            result = self._indexed(org_id, fresh, arrived_at)
            rows, as_of = result.rows, result.as_of
            wanted = {str(i) for i in ls.LedgerLoader(self.db, str(org_id), result.day, result.settings).select(search=search, scope="all")} if search else None      # the SAME SQL of the search as the old path; the settings are given: no query to build the loader
        return pi.page_of(rows, as_of=as_of, bucket=bucket, teacher_id=teacher_id, wanted=wanted, limit=limit, offset=offset, sort=sort, age=age, left_only=left_only, counts=counts)

    def student_memberships(self, org_id: str, student_id: UUID) -> List[MembershipPaymentRow]:
        student = self.db.query(Student.id).filter(Student.id == student_id, Student.org_id == org_id).first()
        if not student:
            raise PaymentNotFound("Ученик не найден")
        loader = self._loader(org_id)
        entries = loader.load(student_id=student_id, scope="all")
        # Active memberships, and closed ones only if they carry money (the ``all`` scope keeps those).
        kept = [e for e in entries if e.membership.is_active or e.payments or e.writeoffs or e.refunds or
                e.transfers_in or e.transfers_out or e.ledger.debt > 0]      # m5: a closed membership that still owes (an opening debt alone) stays on the card
        kept.sort(
            key=lambda e: (
                not (str(e.student.group_id or "") == str(e.group.id)),
                not e.membership.is_active,
                e.membership.joined_at or datetime.min,
            )
        )
        return self._rows(kept)

    def list_payments(
        self, org_id: str, membership_id: UUID, include_voided: bool = True, *, actor_role: str,       # Money-2 С4(а): the role of the asker is always named (no default of «owner»: ``restorable`` is the asker's)
    ) -> List[PaymentOut]:
        self._membership(org_id, membership_id)
        query = self.db.query(StudentPayment).filter(
            StudentPayment.org_id == org_id, StudentPayment.membership_id == membership_id
        )
        if not include_voided:
            query = query.filter(StudentPayment.voided_at.is_(None))
        payments = query.order_by(
            StudentPayment.paid_on.desc(), StudentPayment.created_at.desc(), StudentPayment.id
        ).all()
        found = self._loader(org_id).run([membership_id])
        ledger = found[0].ledger if found else None
        users = self._users(x for p in payments for x in (p.created_by, p.voided_by))
        links = self._links(payments, actor_role)
        files = load_files(self.db, [p.id for p in payments])
        return [self._payment_out(p, users, links, files, ledger) for p in payments]

    # -------------------------------------------------------------- writing

    def _membership(
        self, org_id: str, membership_id: UUID, *, lock: bool = False, writable: bool = False
    ) -> StudentGroup:
        """The membership of this organisation (``lock``: FOR NO KEY UPDATE).

        ``writable``: the caller is about to ENTER money (create / replace): refused with 409 when the student is
        archived.  A void is not "entering money" and does not ask for it.  The student's status is read by a
        statement of its own, AFTER the membership lock: the archiving holds the student and the membership together, so
        whoever wins the membership lock sees its outcome.  The student row is read, never locked here - the lock order
        student -> membership -> payment is not touched."""
        query = (
            self.db.query(StudentGroup)
            .join(Student, Student.id == StudentGroup.student_id)
            .join(Group, Group.id == StudentGroup.group_id)
            .filter(
                StudentGroup.id == membership_id,
                Student.org_id == org_id,
                Group.org_id == org_id,
            )
        )
        if lock:
            # FOR NO KEY UPDATE: still exclusive among membership editors, but it does not block the
            # FOR KEY SHARE that an insert of a payment takes on this row.
            query = query.with_for_update(of=StudentGroup, key_share=True)
        membership = query.first()
        if not membership:
            raise PaymentNotFound("Членство не найдено")
        if writable:
            status = self.db.query(Student.status).filter(Student.id == membership.student_id).scalar()
            if status == "archived":
                raise StudentArchived(ARCHIVED_STUDENT_MESSAGE)
        return membership

    def _lock_family(self, org_id: str, student_id: UUID) -> List[UUID]:
        """student -> all memberships of the student by id (the family of the transfers); returns their ids."""
        self.db.query(Student.id).filter(Student.id == student_id, Student.org_id == org_id).with_for_update(
            key_share=True).first()
        rows = (
            self.db.query(StudentGroup.id)
            .filter(StudentGroup.student_id == student_id)
            .order_by(StudentGroup.id)
            .with_for_update(key_share=True)
            .all()
        )
        return [r[0] for r in rows]

    def _lock_family_after_group(self, org_id: str, membership: Any) -> List[UUID]:
        """LEDGER-FREEZE Б1 (path 12): a refund, a forgiveness and their cancellations are judged on their own day by ``refund_limit`` - they take THE lock of the memberships of the group (``recalc_issued.lock_memberships``, ascending
        id, before anything else, the order of ``issued_check``): a correction of the past that is being checked for money handed out and a refund never run at the same moment (a refund entered between the check and
        the write of the correction would be judged by the old account)."""
        from . import recalc_issued

        recalc_issued.lock_memberships(self.db, membership.group_id)
        return self._lock_family(org_id, membership.student_id)

    def _family_check(self, org_id: str, family: Sequence[UUID]) -> None:
        """After a void / replace / refund: no outflow may exceed the money that is left (409 VOID_BREAKS_REFUND)."""
        for entry in self._loader(org_id).run(list(family)):
            if bl.F_OUTFLOW_EXCEEDS in entry.ledger.flags:
                raise VoidBreaksRefund("Сначала отмените возврат: без этой оплаты возвращать нечего")

    # ---- validation

    def _is_left(self, membership: StudentGroup) -> bool:
        """The student left this group or was archived: only a debt can be paid (S-5)."""
        if not membership.is_active:
            return True
        return self.db.query(Student.status).filter(Student.id == membership.student_id).scalar() == "archived"

    @staticmethod
    def _check_left_ceiling(amount: int, debt: int) -> None:
        if debt <= 0:
            raise NothingToPay("Ученик ушёл, неоплаченной суммы нет: принимать нечего")
        if amount > debt:
            raise PaymentExceedsDebt(f"Ученик ушёл: принять можно не больше неоплаченной суммы {_sum(debt)}", unpaid=debt)

    def _correction_ceiling(self, org_id: Any, debt_without: int, old: Optional[StudentPayment]) -> int:
        """Money-1 С1/С8 (the ONE ceiling of the correction of a payment of a student who left, the preview and the write): a correction accepts no new money, so the new sum may be as big as
        the debt without this payment or the biggest sum any version of this payment held (the one being corrected and all its predecessors in the chain), whichever is bigger (a transferred
        student has no debt of his own left - the money went to the new group; a mistaken 600 -> 200 can be put back)."""
        if old is None:                       # a plain payment of a student who left (no correction): only his debt
            return debt_without
        before = earlier_versions(self.db, org_id, [old.replaces_payment_id])      # R3b В2: a past version's sum counts only while no live payment OUTSIDE the whole chain came after that version was replaced / cancelled
        outside = self._live_outside_chain(old)
        return max([debt_without, int(old.amount)] + [int(v.amount) for v in before.values() if v.voided_at is not None and not any(at > v.voided_at for at in outside)])

    def _stay_rows(self, membership_id: Any) -> List[Tuple[Any, Any, datetime, bool]]:
        """R3b В2: ONE read of every payment of a stay - ``(id, replaces_payment_id, created_at, is a live payment of money)``; the chains of versions are cut out of it in memory."""
        return [(i, r, at, v is None and k != "legacy_carry" and c is None) for i, r, at, v, k, c in self.db.query(
            StudentPayment.id, StudentPayment.replaces_payment_id, StudentPayment.created_at, StudentPayment.voided_at, StudentPayment.kind, StudentPayment.carried_from_payment_id)
            .filter(StudentPayment.membership_id == membership_id).all()]

    @staticmethod
    def _live_outside_chain_of(payment_id: Any, rows: Sequence[Tuple[Any, Any, datetime, bool]]) -> List[datetime]:
        """R3b В2: THE one test of the relaxation «the money is not new» for a closed stay (the correction back to a bigger sum of the chain, the restoration of a cancelled payment): the creation times of
        the live payments of the stay that are NOT in the chain of ``payment_id`` - every version before it, every version after it, restorations included (they stand in the chain through
        ``replaces_payment_id``).  Whoever asks compares them with the moment a version was replaced / cancelled: a payment taken after that moment makes the bigger sum new money."""
        links: Dict[Any, set] = {}
        for i, r, _at, _live in rows:
            if r is not None:
                links.setdefault(i, set()).add(r)
                links.setdefault(r, set()).add(i)
        chain, frontier = {payment_id}, [payment_id]
        while frontier:
            frontier = [n for x in frontier for n in links.get(x, ()) if n not in chain]
            chain.update(frontier)
        return [at for i, _r, at, live in rows if live and i not in chain]

    def _live_outside_chain(self, payment: StudentPayment) -> List[datetime]:
        return self._live_outside_chain_of(payment.id, self._stay_rows(payment.membership_id))

    def _restore_superseded(self, payment: StudentPayment) -> bool:
        """R3 П3 / R3b В2: a cancelled payment of a stay that has ended cannot come back after another live payment (outside its own chain) was taken into this stay since the cancellation."""
        if payment.voided_at is None:
            return False
        membership = self.db.get(StudentGroup, payment.membership_id)
        if membership is None or not self._is_left(membership):
            return False
        return any(at > payment.voided_at for at in self._live_outside_chain(payment))

    def _voided_by_owner(self, org_id: Any, payments: Iterable[StudentPayment]) -> set:
        """R3b В3 + R3c Г2: the ids of the cancelled payments that an OWNER cancelled - by the role the journal wrote at the moment of the cancellation (``GroupAudit.actor_role`` of the line
        ``payment_void``, the latest line of the payment wins); a payment without such a line (an old record) falls back to the CURRENT role of its author.  Two queries for a whole page."""
        voided = {p.id: p.voided_by for p in payments if p.voided_by}
        if not voided:
            return set()
        wanted = {str(i) for i in voided}
        at_that_time: Dict[str, str] = {}
        for payment_id, role in (self.db.query(GroupAudit.snapshot["payment_id"].astext, GroupAudit.actor_role)
                                 .filter(GroupAudit.org_id == org_id, GroupAudit.action == AUDIT_PAYMENT_VOID, GroupAudit.snapshot["payment_id"].astext.in_(wanted))
                                 .order_by(GroupAudit.created_at).all()):
            at_that_time[payment_id] = role
        unknown = {u for i, u in voided.items() if str(i) not in at_that_time}
        owners_now = {u for (u,) in self.db.query(OrganizationMember.user_id).filter(OrganizationMember.org_id == org_id, OrganizationMember.user_id.in_(unknown), OrganizationMember.org_role == "owner").all()} if unknown else set()
        return {i for i, u in voided.items() if (at_that_time[str(i)] == "owner" if str(i) in at_that_time else u in owners_now)}

    def _restorable_ids(self, payments: Sequence[StudentPayment], replaced_by: Dict[UUID, Optional[int]], actor_role: str) -> set:
        """R3b В3 + the small thing: the ids of the cancelled payments of the page that the caller may restore - the SAME rules as the write (``_restore_blocker``, the owner's cancellation, the ceiling
        of a stay that has ended), but read ONCE per page: the stay's rows, the status of the stay and the authors' roles are read once, not per payment."""
        voided = [p for p in payments if p.voided_at is not None]
        if not voided:
            return set()
        owners = self._voided_by_owner(voided[0].org_id, voided) if actor_role != "owner" else set()
        out: set = set()
        for membership_id in {p.membership_id for p in voided}:
            membership = self.db.get(StudentGroup, membership_id)
            left = membership is not None and self._is_left(membership)
            rows = self._stay_rows(membership_id) if left else []
            for p in (v for v in voided if v.membership_id == membership_id):
                if self._restore_blocker(p, p.id in replaced_by) is not None or p.id in owners:
                    continue
                if left and any(at > p.voided_at for at in self._live_outside_chain_of(p.id, rows)):
                    continue
                out.add(p.id)
        return out

    def _check_left_correction(self, org_id: Any, amount: int, debt_without: int, old: StudentPayment) -> None:
        ceiling = self._correction_ceiling(org_id, debt_without, old)
        if amount > ceiling:
            raise PaymentExceedsDebt(f"Ученик ушёл из группы: при исправлении сумма не может быть больше {_sum(ceiling)}", unpaid=ceiling)

    @staticmethod
    def _check_amount(amount: int) -> int:
        if not isinstance(amount, int) or isinstance(amount, bool) or amount < 1 or amount > MAX_MONEY:
            raise AmountRange(f"Сумма: от 1 до {_num(MAX_MONEY)}")
        return amount

    @staticmethod
    def _check_date(day: date, today: date, what: str = "Дата оплаты") -> None:
        if day > today:
            raise PaidOnRange(f"{what} не может быть в будущем")
        if day < _years_ago(today, MAX_PAID_AGO_YEARS):
            raise PaidOnRange(f"{what} старше 3 лет")

    @staticmethod
    def _check_backdate(day: date, today: date, actor_role: str, *, changing: bool) -> None:
        """Money-2 T17 / R3 П4: the ONE rule of the age of a record - an administrator (any role but the owner) ENTERS a record dated no earlier than ``ADMIN_BACKDATE_DAYS`` days before today
        (``changing=False``) and CHANGES the money of a record not older than that (``changing=True``: the sum, the date, the cancellation); older is the owner's (403)."""
        if actor_role != "owner" and day < today - timedelta(days=ps.ADMIN_BACKDATE_DAYS):
            raise BackdateOwnerOnly(tx.backdate_owner_only_text(ps.ADMIN_BACKDATE_DAYS, changing))

    @classmethod
    def _check_backdate_days(cls, days: Iterable[Optional[date]], today: date, actor_role: str, *, changing: bool) -> None:
        """R3b В4: the same rule for a road that touches SEVERAL days (a pause, an opening balance): the OLDEST touched day decides; no day = nothing touched."""
        touched = [d for d in days if d is not None]
        if touched:
            cls._check_backdate(min(touched), today, actor_role, changing=changing)

    @staticmethod
    def _method_of(method: Optional[str], *, required: bool = False) -> str:
        if method is None:
            if required:
                raise MethodRequired("Укажите способ оплаты")
            return "other"  # the old front (one release): no method
        if method == "unknown":
            raise MethodRequired("Укажите способ оплаты")
        return method

    @staticmethod
    def _check_reason(reason: Optional[str]) -> str:
        reason = (reason or "").strip()
        if not 3 <= len(reason) <= 500:
            raise ReasonRequired("Причина: от 3 до 500 символов")
        return reason

    # ---- receipts

    def _next_receipt_no(self, org_id: str) -> int:
        """``max + 1`` inside the organisation; voided payments keep their numbers, so none is reused."""
        current = (
            self.db.query(func.max(StudentPayment.receipt_no))
            .filter(StudentPayment.org_id == org_id, StudentPayment.receipt_no.isnot(None))
            .scalar()
        )
        return int(current or 0) + 1

    def _add_with_receipt(self, org_id: str, build) -> StudentPayment:
        """Insert the payment ``build(receipt_no)`` makes under the next receipt number.

        The number is ``max + 1`` taken inside a SAVEPOINT; two concurrent payments of one centre may pick the same one, the
        unique index refuses the second, and it retries with the new maximum (at most ``RECEIPT_ATTEMPTS`` times).  No lock on
        the organisation.  A concurrent POST with the same Idempotency-Key is refused by its own unique index (409)."""
        for attempt in range(1, RECEIPT_ATTEMPTS + 1):
            payment = build(self._next_receipt_no(org_id))
            try:
                with self.db.begin_nested():
                    self.db.add(payment)
                    self.db.flush()
                return payment
            except IntegrityError as exc:
                reason = str(exc.orig)
                if IDEMPOTENCY_INDEX in reason:  # a concurrent identical request slipped past the check
                    raise DuplicatePayment("Эта оплата уже внесена") from exc
                if RECEIPT_INDEX not in reason:
                    raise
                logger.info("receipt number taken by a concurrent payment (attempt %s)", attempt)
        raise PaymentConflict("Не удалось присвоить номер квитанции. Повторите.")

    def _guard_key(self, org_id: str, key: Optional[UUID]) -> None:
        """A POST with an Idempotency-Key that already made a payment: 409 DUPLICATE_PAYMENT with that payment's id."""
        if key is None:
            return
        existing = (
            self.db.query(StudentPayment.id)
            .filter(StudentPayment.org_id == org_id, StudentPayment.idempotency_key == key)
            .first()
        )
        if existing:
            raise DuplicatePayment("Эта оплата уже внесена", payment_id=str(existing[0]))

    def _guard_duplicate(
        self, org_id: str, membership: StudentGroup, data: PaymentBody, key: Optional[UUID], *, soft: bool = True
    ) -> None:
        self._guard_key(org_id, key)
        # the same student + date + sum a moment ago is a double click - only for a request WITHOUT a key (a key says it is
        # deliberate: two equal payments with different keys both go in)
        if key is None and soft and SOFT_DUPLICATE_SECONDS > 0:
            recent = (
                self.db.query(StudentPayment.id)
                .filter(
                    StudentPayment.org_id == org_id,
                    StudentPayment.membership_id == membership.id,
                    StudentPayment.voided_at.is_(None),
                    StudentPayment.paid_on == data.paid_on,
                    StudentPayment.amount == data.amount,
                    StudentPayment.created_at >= _utcnow() - timedelta(seconds=SOFT_DUPLICATE_SECONDS),
                )
                .first()
            )
            if recent:
                raise DuplicatePayment("Такая оплата только что внесена", payment_id=str(recent[0]))

    def _insert(
        self, membership: StudentGroup, org_id: str, actor_id: str, data: PaymentBody, method: str,
        key: Optional[UUID], *, replaces: Optional[StudentPayment] = None, at: Optional[datetime] = None,
    ) -> StudentPayment:
        created_at = at or _utcnow()              # TIME-TESTS: the action gives its one moment
        return self._add_with_receipt(
            org_id,
            lambda receipt_no: StudentPayment(
                org_id=org_id,
                membership_id=membership.id,
                student_id=membership.student_id,
                group_id=membership.group_id,
                amount=data.amount,
                currency="UZS",
                paid_on=data.paid_on,
                valid_from=None,
                valid_to=None,
                lessons_count=None,
                note=data.note,
                method=method,
                kind="payment",
                idempotency_key=key,
                replaces_payment_id=replaces.id if replaces else None,
                receipt_no=receipt_no,
                partial_period=False,
                created_by=UUID(str(actor_id)),
                created_at=created_at,
            ),
        )

    def _warnings(
        self, after: bl.Ledger, credit_id: str, paid_on: date, today: date, price_today: Optional[int], *, archived: bool = False
    ) -> List[PaymentWarningOut]:
        out: List[PaymentWarningOut] = []
        if bl.F_PRICE_MISSING in after.flags:
            out.append(PaymentWarningOut(code="price_missing", message="Цена не задана: оплата пока не распределена по периодам"))
        if bl.F_HORIZON in after.flags:
            out.append(PaymentWarningOut(code="horizon_capped",
                                         message="Сумма больше, чем можно разнести по ближайшим периодам; остаток — аванс"))
        if price_today and after.advance > LARGE_OVERPAY_PERIODS * price_today:
            out.append(PaymentWarningOut(
                code="large_overpay",
                message=f"Аванс {_sum(after.advance)} — больше {LARGE_OVERPAY_PERIODS} периодов вперёд: проверьте сумму"))
        for item in pv.price_ahead(after, credit_id, price_today):
            if item.amount is not None:
                out.append(PaymentWarningOut(code="price_change_ahead", message=tx.price_change_warning(
                    item.period_from, item.period_to, item.amount, item.current_amount or 0)))
        if archived:
            out.append(PaymentWarningOut(code="left_debt_only", message="Ученик ушёл: можно оплатить только долг"))
        if (today - paid_on).days > WARN_PAID_AGO_DAYS:
            out.append(PaymentWarningOut(code="paid_over_60_days_ago", message=ps.WARNING_MESSAGES["paid_over_60_days_ago"]))
        return out

    def _repeated_payment_warning(self, org_id: str, membership_id: UUID, amount: int, *, exclude: Optional[UUID] = None) -> Optional[PaymentWarningOut]:
        """Money-1 B9 (ДЫРА-12): «Такая же оплата уже внесена сегодня в 10:15 — внести ещё одну?»: a live payment of the same student for the same sum entered within ``REPEAT_WINDOW_HOURS``.  The soft guard only caught a
        double click of ONE operator without a key (the screen always sends one); two operators with two keys made two payments and an advance of a period nobody asked for (M1)."""
        now = _utcnow()
        query = self.db.query(StudentPayment).filter(
            StudentPayment.org_id == org_id, StudentPayment.membership_id == membership_id, StudentPayment.voided_at.is_(None), StudentPayment.kind == "payment",
            StudentPayment.amount == amount, StudentPayment.created_at >= now - timedelta(hours=REPEAT_WINDOW_HOURS))
        if exclude is not None:
            query = query.filter(StudentPayment.id != exclude)
        row = query.order_by(StudentPayment.created_at.desc()).first()
        if row is None:
            return None
        return PaymentWarningOut(code="payment_repeated", message=tx.repeated_payment_text(row.created_at, now))

    def _recalc_news(self, membership_id: UUID, ledger: bl.Ledger, *, exclude_payment: Optional[UUID] = None) -> List[RecalcOut]:
        """PAY-F: the deductions for cancelled lessons that this payment is the first to take into account (the ones the previous receipt of the membership did not
        show yet): ``−46 000 сум: урок 21.10 отменён центром``.  The statement shows all of them."""
        if not ledger.recalcs:
            return []
        query = (
            self.db.query(PaymentReceiptSnapshot.snapshot)
            .join(StudentPayment, StudentPayment.id == PaymentReceiptSnapshot.payment_id)
            .filter(StudentPayment.membership_id == membership_id, StudentPayment.voided_at.is_(None))
            .order_by(StudentPayment.created_at.desc(), StudentPayment.id.desc())
        )
        if exclude_payment is not None:
            query = query.filter(StudentPayment.id != exclude_payment)
        previous = query.limit(1).scalar()
        seen = {(x.get("lesson_date"), x.get("lesson_id")) for x in (previous or {}).get("recalc") or [] if isinstance(x, dict)}
        return [pv.recalc_out(line) for line in ledger.recalcs if (line.day.isoformat(), line.lesson_id) not in seen]

    def _save_snapshot(
        self, org_id: str, payment: StudentPayment, before: bl.Ledger, after: bl.Ledger, price: pricing.Price,
        today: date, method: str,
    ) -> None:
        """Where the money went AT THE MOMENT (the printed receipt); the statement always shows the fact."""
        snap = ReceiptSnapshot(
            computed_at=payment.created_at.isoformat(), business_date=today, amount=int(payment.amount), method=method,
            allocations=pv.allocations_of(after, str(payment.id)), debt_before=before.debt, debt_after=after.debt,
            advance_after=after.advance, paid_until_before=before.status.paid_until, paid_until_after=after.status.paid_until,
            price=SnapshotPrice(amount=price.amount, source=price.source), mode=after.mode,
            recalc=self._recalc_news(payment.membership_id, after, exclude_payment=payment.id),
            money_rows=pv.money_rows(after, str(payment.id), today),
        )
        self.db.add(PaymentReceiptSnapshot(payment_id=payment.id, org_id=UUID(str(org_id)), created_at=payment.created_at,
                                           snapshot=snap.model_dump(mode="json")))

    def _created(self, org_id: str, payment: StudentPayment, before: bl.Ledger, today: date, moved: Optional["_Moved"] = None) -> PaymentCreated:
        found = self._loader(org_id, today).run([payment.membership_id])
        entry = found[0]
        users = self._users([payment.created_by])
        files = load_files(self.db, [payment.id])
        return PaymentCreated(
            payment=self._payment_out(payment, users, self._links([payment]), files, entry.ledger),
            allocation=pv.allocation_summary(before, entry.ledger, str(payment.id)),
            warnings=self._warnings(entry.ledger, str(payment.id), payment.paid_on, today, entry.price.amount)
            + [w for w in (self._repeated_payment_warning(org_id, payment.membership_id, int(payment.amount), exclude=payment.id),) if w],
            row=self._rows([entry])[0], new_debts=moved.new_debts if moved else [], advance_drops=moved.advance_drops if moved else [],
            other_gains=moved.gains if moved else [],
        )

    @deadlock_guard
    def create_payment(
        self, org_id: str, membership_id: UUID, actor_id: str, data: PaymentCreate, idempotency_key: Optional[UUID] = None, *, actor_role: str
    ) -> PaymentCreated:
        today = ps.business_today()
        try:
            self._check_amount(data.amount)
            self._check_date(data.paid_on, today)
            self._check_backdate(data.paid_on, today, actor_role, changing=False)
            method = self._method_of(data.method, required=True)      # Money-1 V5: the method is chosen, never «other» by silence
            membership = self._membership(org_id, membership_id, lock=True)
            self._guard_duplicate(org_id, membership, data, idempotency_key)
            before_entry = self._loader(org_id, today).run([membership_id])
            before = before_entry[0].ledger
            self._check_seen("pay_unpaid", data.expected_unpaid, before.debt, debt=before.debt, advance=before.advance)      # ALGO-82: the pair the window SHOWED (``due.unpaid``, ``due.advance``); under the lock of the membership, in the real pass of ``run_with_effects``
            self._check_seen("pay_advance", data.expected_advance, before.advance, advance=before.advance, debt=before.debt)
            if self._is_left(membership):
                self._check_left_ceiling(data.amount, before.debt)
            payment = self._insert(membership, org_id, actor_id, data, method, idempotency_key, at=_utcnow())
            after_entry = self._loader(org_id, today).run([membership_id])[0]
            self._save_snapshot(org_id, payment, before, after_entry.ledger, after_entry.price, today, method)
            self.db.commit()
        except PaymentError:
            self.db.rollback()
            raise
        logger.info("payment created id=%s membership=%s actor=%s", payment.id, membership_id, actor_id)
        return self._created(org_id, payment, before, today)

    def _probe_payment(self, org_id: str, payment_id: UUID) -> StudentPayment:
        """The payment without a lock: just enough to learn which rows to lock first."""
        payment = (
            self.db.query(StudentPayment)
            .filter(StudentPayment.id == payment_id, StudentPayment.org_id == org_id)
            .first()
        )
        if not payment:
            raise PaymentNotFound("Оплата не найдена")
        return payment

    def _lock_payment(self, org_id: str, payment_id: UUID) -> StudentPayment:
        payment = (
            self.db.query(StudentPayment)
            .filter(StudentPayment.id == payment_id, StudentPayment.org_id == org_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if not payment:
            raise PaymentNotFound("Оплата не найдена")
        if payment.voided_at is not None:
            raise AlreadyVoided("Оплата уже отменена", **self._voided_detail(payment))
        return payment

    def _copy_files(self, old: StudentPayment, payment: StudentPayment) -> int:
        """The photo of the cheque goes with a correction / a restoration (the old payment keeps its own copy as the trace); R3 К9: ONE ``INSERT ... SELECT`` in the database, the bytes never reach Python.  Returns the count."""
        copied = self.db.execute(insert(StudentPaymentFile).from_select(
            ["id", "org_id", "payment_id", "filename", "content_type", "size_bytes", "data", "uploaded_by", "uploaded_at"],
            select(func.gen_random_uuid(), StudentPaymentFile.org_id, literal(payment.id), StudentPaymentFile.filename, StudentPaymentFile.content_type,
                   StudentPaymentFile.size_bytes, StudentPaymentFile.data, StudentPaymentFile.uploaded_by, StudentPaymentFile.uploaded_at).where(StudentPaymentFile.payment_id == old.id)))
        return int(copied.rowcount or 0)

    @staticmethod
    def _restore_blocker(payment: StudentPayment, replaced: bool, successor_receipt_no: Optional[int] = None, successor_id: Optional[UUID] = None) -> Optional[PaymentConflict]:
        """Money-2 T7: THE one rule of «can this payment be restored»: ``None`` when it can, else the refusal - used by the write and by the flag ``restorable`` of the list (the button of the statement)."""
        if payment.kind == "legacy_carry" or payment.carried_from_payment_id is not None:
            return PaymentConflict("Деньги, перешедшие из другой группы, не восстанавливаются сами — восстановите исходную оплату в той группе, где её приняли")
        if payment.voided_at is None:
            return NotVoided("Оплата не отменена: восстанавливать нечего")
        if replaced:
            return AlreadyRestored(f"Эта оплата уже заменена оплатой № {successor_receipt_no}: восстановить её второй раз нельзя", receipt_no=successor_receipt_no, payment_id=str(successor_id) if successor_id else None)
        return None

    @deadlock_guard
    def restore_payment(
        self, org_id: str, payment_id: UUID, actor_id: str, reason: Optional[str], *, actor_role: str, consequence: Optional[Dict[str, str]] = None,
    ) -> PaymentCreated:
        """Money-2 T7: «Восстановить оплату» - the payment cancelled by mistake comes back as a NEW payment of the same sum, date of payment and method (``replaces_payment_id`` = the cancelled one: a
        restoration is a correction by the same sum, so the till, the chain of versions and the nightly reconciliation treat it as one).  The reason is mandatory; a cancelled payment is restored ONCE
        (409 ``PAYMENT_ALREADY_RESTORED``); the ceiling of a student who left does not apply - the money is not new, the cancellation took it away.  A payment that came from another group is not restored:
        its original is.  Lock order as in ``replace_payment``: student, his memberships, the payment."""
        today = ps.business_today()
        try:
            reason = self._check_reason(reason)
            probe = self._probe_payment(org_id, payment_id)
            family = self._lock_family(org_id, probe.student_id)
            membership = self._membership(org_id, probe.membership_id)
            old = (self.db.query(StudentPayment).filter(StudentPayment.id == payment_id, StudentPayment.org_id == org_id).populate_existing().with_for_update().first())
            if old is None:
                raise PaymentNotFound("Оплата не найдена")
            successor = self.db.query(StudentPayment).filter(StudentPayment.replaces_payment_id == old.id).order_by(StudentPayment.created_at).first()
            blocker = self._restore_blocker(old, successor is not None, successor.receipt_no if successor is not None else None, successor.id if successor is not None else None)
            if blocker is not None:
                raise blocker
            if actor_role != "owner" and old.id in self._voided_by_owner(org_id, [old]):      # R3b В3: the owner's cancellation is taken back by the owner only
                raise RestoreOwnerOnly("Оплату отменил владелец — восстановить может только он")
            if self._restore_superseded(old):
                raise RestoreSuperseded("После отмены в эту группу уже внесена другая оплата — восстановить нельзя: исправьте её сумму или внесите разницу")
            was = self._accounts(org_id, family)
            before = was[membership.id].ledger
            data = PaymentCreate(amount=int(old.amount), paid_on=old.paid_on, note=old.note)
            moment = _utcnow()
            payment = self._insert(membership, org_id, actor_id, data, old.method or "other", None, replaces=old, at=moment)
            files_moved = self._copy_files(old, payment)
            now = self._accounts(org_id, family)
            after_entry = now[membership.id]
            moved = self._moved_by_correction(was, now, membership.id)
            self._save_snapshot(org_id, payment, before, after_entry.ledger, after_entry.price, today, payment.method)
            self._audit(org_id, membership, actor_id, actor_role, AUDIT_PAYMENT_REPLACE, {
                "event": "payment_restored", "files_moved": files_moved,
                "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id),
                "payment_id": str(old.id), "new_payment_id": str(payment.id), "receipt_no": old.receipt_no, "new_receipt_no": payment.receipt_no,
                "amount": int(old.amount), "new_amount": int(payment.amount), "paid_on": old.paid_on.isoformat(), "new_paid_on": payment.paid_on.isoformat(),
                "method": old.method, "new_method": payment.method, "cancelled_reason": old.void_reason, "reason": reason, **moved.audit_fields()}, consequence=consequence, at=moment)
            self._family_check(org_id, family)
            self.db.commit()
        except PaymentError:
            self.db.rollback()
            raise
        logger.info("payment restored old=%s new=%s membership=%s actor=%s", payment_id, payment.id, membership.id, actor_id)
        return self._created(org_id, payment, before, today, moved=moved)

    @deadlock_guard
    def replace_payment(
        self,
        org_id: str,
        payment_id: UUID,
        actor_id: str,
        data: PaymentBody,
        reason: Optional[str] = None,
        idempotency_key: Optional[UUID] = None,
        *,
        actor_role: str,
        consequence: Optional[Dict[str, str]] = None,
    ) -> PaymentCreated:
        """Void the old payment and insert the corrected one - one transaction.  The "before" of the answer is the account
        WITHOUT the replaced payment (the same as the preview with ``replace_payment_id``).

        Lock order: student, the memberships of the student by id, then the payment."""
        today = ps.business_today()
        try:
            self._check_amount(data.amount)
            self._check_date(data.paid_on, today)
            method = self._method_of(data.method, required=True)
            reason = self._check_reason(reason)        # Money-1 V6: a correction of money says why (3..500), nothing is written without it
            self._guard_key(org_id, idempotency_key)   # a replay of this replace: the stored result, not ALREADY_VOIDED
            probe = self._probe_payment(org_id, payment_id)
            if probe.kind == "legacy_carry" or probe.carried_from_payment_id is not None:
                raise PaymentConflict("Деньги, перешедшие из другой группы, нельзя исправить — это не денежная операция",)
            family = self._lock_family(org_id, probe.student_id)
            membership = self._membership(org_id, probe.membership_id)
            old = self._lock_payment(org_id, payment_id)
            if data.paid_on != old.paid_on:               # Money-2 T17: a correction that keeps the date is not back-dating
                self._check_backdate(data.paid_on, today, actor_role, changing=False)
            if data.paid_on != old.paid_on or int(data.amount) != int(old.amount) or method != old.method:      # R3b В3: an old record changes in its NOTE only (an administrator): the method moves the expected sum of the till of today
                self._check_backdate(old.paid_on, today, actor_role, changing=True)
            was = self._accounts(org_id, family)          # Money-1 V2: the accounts WITH the old payment (the line of the journal of decisions); G-4b: of EVERY group of the student
            loader = self._loader(org_id, today)
            loader.load_facts([membership.id])
            before_inp = loader.build_input(membership.id, exclude_payment=old.id)
            before = bl.run_ledger(before_inp)
            if self._is_left(membership):
                self._check_left_correction(org_id, data.amount, before.debt, old)          # С1: the same sum (a new date, a new method) always fits
            moment = _utcnow()              # TIME-TESTS: the one moment of the action - the old row is cancelled, the new one is made, the journal line is written at it
            old.voided_at = moment
            old.voided_by = UUID(str(actor_id))
            old.void_reason = reason
            self.db.flush()
            payment = self._insert(membership, org_id, actor_id, data, method, idempotency_key, replaces=old, at=moment)
            # Money-1 V10 (ОП-09): the photo of the cheque goes with the correction (the old payment keeps its own copy as the trace); R3 К9: ONE ``INSERT ... SELECT`` in the database, the bytes never reach Python
            files_moved = self._copy_files(old, payment)
            now = self._accounts(org_id, family)
            after_entry = now[membership.id]
            moved = self._moved_by_correction(was, now, membership.id)
            self._save_snapshot(org_id, payment, before, after_entry.ledger, after_entry.price, today, method)
            self._audit(org_id, membership, actor_id, actor_role, AUDIT_PAYMENT_REPLACE, {
                "files_moved": files_moved,
                "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id),
                "payment_id": str(old.id), "new_payment_id": str(payment.id), "receipt_no": old.receipt_no, "new_receipt_no": payment.receipt_no,
                "amount": int(old.amount), "new_amount": int(payment.amount), "paid_on": old.paid_on.isoformat(), "new_paid_on": payment.paid_on.isoformat(),
                "method": old.method, "new_method": payment.method, "reason": old.void_reason, **moved.audit_fields()}, consequence=consequence, at=moment)
            self._family_check(org_id, family)
            self.db.commit()
        except PaymentError:
            self.db.rollback()
            raise
        logger.info(
            "payment replaced old=%s new=%s membership=%s actor=%s", payment_id, payment.id, membership.id, actor_id,
        )
        return self._created(org_id, payment, before, today, moved=moved)

    @deadlock_guard
    def void_payment(self, org_id: str, payment_id: UUID, actor_id: str, reason: str, *, actor_role: str, consequence: Optional[Dict[str, str]] = None) -> PaymentVoided:
        """Cancel a payment (no delete).  Under the lock of the family it is checked that no refund is left without money."""
        try:
            reason = self._check_reason(reason)
            probe = self._probe_payment(org_id, payment_id)
            if probe.kind == "legacy_carry" or probe.carried_from_payment_id is not None:   # MN-50: the same guard as ``replace_payment``
                raise PaymentConflict("Деньги, перешедшие из другой группы, нельзя отменить — это не денежная операция")
            family = self._lock_family(org_id, probe.student_id)
            membership = self._membership(org_id, probe.membership_id)
            payment = self._lock_payment(org_id, payment_id)
            self._check_backdate(payment.paid_on, ps.business_today(), actor_role, changing=True)      # R3 П4: an administrator does not cancel an old record
            was = self._accounts(org_id, family)
            moment = _utcnow()
            payment.voided_at = moment
            payment.voided_by = UUID(str(actor_id))
            payment.void_reason = reason
            self.db.flush()
            now = self._accounts(org_id, family)
            moved = self._moved_by_correction(was, now, payment.membership_id)
            self._audit(org_id, membership, actor_id, actor_role, AUDIT_PAYMENT_VOID, {
                "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id),
                "payment_id": str(payment.id), "receipt_no": payment.receipt_no, "amount": int(payment.amount), "paid_on": payment.paid_on.isoformat(),
                "method": payment.method, "reason": reason, **moved.audit_fields()}, consequence=consequence, at=moment)
            self._family_check(org_id, family)
            self.db.commit()
        except PaymentError:
            self.db.rollback()
            raise
        logger.info("payment voided id=%s actor=%s", payment_id, actor_id)
        users = self._users([payment.created_by, payment.voided_by])
        entry = self._loader(org_id).run([payment.membership_id])[0]
        return PaymentVoided(
            payment=self._payment_out(payment, users, self._links([payment], actor_role), load_files(self.db, [payment.id]), entry.ledger),
            row=self._rows([entry])[0], new_debts=moved.new_debts, advance_drops=moved.advance_drops,
        )

    def _accounts(self, org_id: str, family: Sequence[UUID]) -> Dict[UUID, Any]:
        """``{membership id: the entry with its ledger}`` of every group of the student (THE read of the accounts of a family)."""
        return {e.membership.id: e for e in self._loader(org_id, ps.business_today()).run(list(family))}

    def _moved_by_correction(self, was: Dict[UUID, Any], now: Dict[UUID, Any], own: UUID) -> "_Moved":
        """Money-1 G-4 / G-4b - ONE rule for every correction of a payment (a cancellation, a replacement): the groups whose account it moves - its own and any group where the money
        went on a transfer - and the debt it leaves in the OTHER groups (their ``transferred_in`` falls with it)."""
        touched = [m for m in was if m == own or (was[m].ledger.debt, was[m].ledger.advance) != (now[m].ledger.debt, now[m].ledger.advance)]
        new_debts, advance_drops, gains = [], [], []
        for m in touched:
            if m == own:
                continue
            fell_debt, grew_advance = int(was[m].ledger.debt - now[m].ledger.debt), int(now[m].ledger.advance - was[m].ledger.advance)
            if fell_debt > 0 or grew_advance > 0:
                group = self.db.get(Group, now[m].membership.group_id)
                gains.append({"membership_id": str(m), "group_id": str(group.id), "group_name": group.name, "debt_fell": max(fell_debt, 0), "debt": int(now[m].ledger.debt),
                              "advance_grew": max(grew_advance, 0), "advance": int(now[m].ledger.advance)})
            grown, fell = int(now[m].ledger.debt - was[m].ledger.debt), int(was[m].ledger.advance - now[m].ledger.advance)           # Р-2: what the correction ADDS to the debt of the other group; ``total`` is the debt after it
            if grown > 0:
                group = self.db.get(Group, now[m].membership.group_id)
                new_debts.append({"membership_id": str(m), "group_id": str(group.id), "group_name": group.name, "amount": grown, "total": int(now[m].ledger.debt)})
            elif grown == 0 and fell > 0:          # G3M С3: no debt yet (the charge begins later) but the advance that came with the money is smaller
                group = self.db.get(Group, now[m].membership.group_id)
                advance_drops.append({"membership_id": str(m), "group_id": str(group.id), "group_name": group.name, "amount": fell, "total": int(now[m].ledger.advance)})
        return _Moved(
            new_debts=new_debts, advance_drops=advance_drops, debt_before=sum(was[m].ledger.debt for m in touched), debt_after=sum(now[m].ledger.debt for m in touched),
            advance_before=sum(was[m].ledger.advance for m in touched), advance_after=sum(now[m].ledger.advance for m in touched), gains=gains)

    # ------------------------------------------------ write-off and refund

    def _audit(self, org_id: str, membership: StudentGroup, actor_id: str, actor_role: str, action: str,
               snapshot: Dict[str, Any], consequence: Optional[Dict[str, str]] = None, at: Optional[datetime] = None) -> GroupAudit:
        """One line of the journal of decisions, in the transaction of the action.  ``consequence`` (G3M Р3-2): the payroll sentence of the answer, worked out before the real run (``money_effects.run_with_effects(journal=True)``)."""
        snapshot = {**snapshot, **(consequence or {})}
        line = GroupAudit(
            org_id=UUID(str(org_id)), group_id=membership.group_id, actor_id=UUID(str(actor_id)),
            actor_role=actor_role if actor_role in ("owner", "admin", "teacher") else "admin",
            action=action, snapshot=snapshot, created_at=at or _utcnow(),      # the one clock (Money-1 V2: the journal of decisions reads the business day of this moment)
        )
        self.db.add(line)
        return line

    def role_of(self, org_id: str, actor_id: str) -> str:
        """The role of the author in the centre for a line of the journal (``admin`` when the author is not a member any more)."""
        role = self.db.query(OrganizationMember.org_role).filter(OrganizationMember.org_id == org_id, OrganizationMember.user_id == actor_id).scalar()
        return role if role in ("owner", "admin", "teacher") else "admin"

    def _entry_of(self, org_id: str, membership_id: UUID, today: Optional[date] = None) -> ls.MembershipLedger:
        found = self._loader(org_id, today).run([membership_id])
        if not found:
            raise PaymentNotFound("Членство не найдено")
        return found[0]

    def _writeoff_out(self, w: StudentWriteoff, used: Optional[int] = None) -> WriteoffOut:
        users = self._users([w.created_by, w.voided_by])
        return WriteoffOut(
            used=used, text=tx.forgiven_used_text(used, int(w.amount)),
            id=str(w.id), membership_id=str(w.membership_id), amount=int(w.amount), reason=w.reason,
            effective_on=w.effective_on, created_by=str(w.created_by), created_by_name=_person(users.get(w.created_by)),
            created_at=_iso(w.created_at), voided_at=_iso(w.voided_at),
            voided_by=str(w.voided_by) if w.voided_by else None, voided_by_name=_person(users.get(w.voided_by)),
            void_reason=w.void_reason,
        )

    def _refund_out(self, r: StudentRefund) -> RefundOut:
        users = self._users([r.created_by, r.voided_by])
        return RefundOut(
            id=str(r.id), membership_id=str(r.membership_id), receipt_no=r.receipt_no, amount=int(r.amount), method=r.method, reason=r.reason,
            note=r.note, effective_on=r.effective_on, created_by=str(r.created_by),
            created_by_name=_person(users.get(r.created_by)), created_at=_iso(r.created_at), voided_at=_iso(r.voided_at),
            voided_by=str(r.voided_by) if r.voided_by else None, voided_by_name=_person(users.get(r.voided_by)),
            void_reason=r.void_reason,
        )

    def _same_key(self, model, org_id: str, key: Optional[UUID]) -> Optional[UUID]:
        """The id of the record that a repeated request (the same ``Idempotency-Key``) already made, else ``None`` (Money-1 V1)."""
        if key is None:
            return None
        found = self.db.query(model.id).filter(model.org_id == org_id, model.idempotency_key == key).first()
        return found[0] if found else None

    @staticmethod
    def _check_seen(kind: str, expected: Optional[int], now: int, **fresh: int) -> None:
        """Money-1 V1: ``expected`` is what the person saw (``None``: no check - an old client); a difference is 409 with the fresh sum."""
        if expected is not None and expected != now:
            raise StaleAmount(tx.stale_text(kind, expected, now), **fresh)

    @staticmethod
    def _closes(before: bl.Ledger, after: bl.Ledger) -> Optional[Dict[str, str]]:
        """Money-1 V9: the periods whose unpaid part a forgiveness closes (the same segments of the same ledger as the debt): ``{"from", "to", "label"}`` or ``None``."""
        unpaid = {s.id: s.unpaid for s in before.segments}
        touched = [s for s in after.segments if s.kind == "period" and unpaid.get(s.id, 0) > s.unpaid]
        if not touched:
            return None
        first, last = min(s.period_start for s in touched), max(s.period_end for s in touched)
        return {"from": first.isoformat(), "to": last.isoformat(), "label": f"{tx.ddmm(first)}\u2013{tx.ddmm(last)}"}

    def _voided_detail(self, row: Any) -> Dict[str, Any]:
        users = self._users([row.voided_by])
        return {"voided_at": _iso(row.voided_at), "voided_by_name": _person(users.get(row.voided_by))}

    def _add_refund(self, org_id: str, build) -> StudentRefund:
        """Money-1 V6: insert the refund ``build(number)`` makes under the next number of the centre (``max + 1`` in a SAVEPOINT; a concurrent refund of another student that took
        the same number is refused by the unique index and the next number is tried, as with the receipts of payments)."""
        for _attempt in range(RECEIPT_ATTEMPTS):
            last = self.db.query(func.max(StudentRefund.receipt_no)).filter(StudentRefund.org_id == org_id).scalar()
            row = build(int(last or 0) + 1)
            try:
                with self.db.begin_nested():
                    self.db.add(row)
                    self.db.flush()
                return row
            except IntegrityError as exc:
                reason = str(exc.orig)
                if REFUND_IDEMPOTENCY_INDEX in reason:       # a race of two requests with one key: the record of the winner, by the key (R3 Д8)
                    twin = self._same_key(StudentRefund, org_id, row.idempotency_key)
                    raise DuplicateRefund("Этот возврат уже внесён", **({"refund_id": str(twin)} if twin else {})) from exc
                if REFUND_NO_INDEX not in reason:
                    raise
        raise PaymentConflict("Не удалось присвоить номер квитанции о возврате. Повторите.")

    def refund_receipt(self, org_id: str, refund_id: UUID) -> RefundReceiptOut:
        """The printed «Квитанция о возврате»: number, sum and sum in words, the method, the reason, who gave it, the line for the signature of the receiver (Money-1 V6)."""
        refund = self.db.query(StudentRefund).filter(StudentRefund.id == refund_id, StudentRefund.org_id == org_id).first()
        if refund is None:
            raise PaymentNotFound("Возврат не найден")
        org = self.db.query(Organization).filter(Organization.id == org_id).first()
        student = self.db.query(Student).filter(Student.id == refund.student_id, Student.org_id == org_id).first()
        group = self.db.query(Group).filter(Group.id == refund.group_id, Group.org_id == org_id).first()
        if not (org and student and group):
            raise PaymentNotFound("Возврат не найден")
        users = self._users([refund.created_by, refund.voided_by])
        return RefundReceiptOut(
            refund_id=str(refund.id), receipt_no=refund.receipt_no, receipt_label=f"В-{refund.receipt_no}" if refund.receipt_no else None,
            org_name=org.name, org_city=(org.city or "").strip() or None, org_phone=(org.phone or "").strip() or None,
            student_name=person_name(student.last_name, student.first_name) or "", display_id=student.display_id, group_name=group.name,
            amount=int(refund.amount), amount_words=amount_words(int(refund.amount)), method=refund.method, method_label=tx.method_label(refund.method),
            reason=refund.reason, note=refund.note, effective_on=refund.effective_on, created_at=_iso(refund.created_at),
            accepted_by_name=_person(users.get(refund.created_by)), voided_at=_iso(refund.voided_at), void_reason=refund.void_reason,
            voided_by_name=_person(users.get(refund.voided_by)),
            void_note=f"Возврат отменён {tx.ddmm(bc.utc_to_business_wall(refund.voided_at).date())}" if refund.voided_at else None,
            disclaimer=tx.NOT_FISCAL, signature_line=tx.REFUND_SIGNATURE)

    @deadlock_guard
    def create_writeoff(
        self, org_id: str, membership_id: UUID, actor_id: str, *, amount: Optional[int], whole: bool, reason: str,
        effective_on: Optional[date] = None, actor_role: str, expected_debt: Optional[int] = None,
        idempotency_key: Optional[UUID] = None, consequence: Optional[Dict[str, str]] = None,
    ) -> WriteoffCreated:
        """Write off a debt (≤ the debt now, or ``whole``); the reason 3..500 characters; archived students are allowed."""
        today = ps.business_today()
        try:
            reason = self._check_reason(reason)
            effective_on = effective_on or today
            self._check_date(effective_on, today, "Дата прощения")
            self._check_backdate(effective_on, today, actor_role, changing=False)
            membership = self._membership(org_id, membership_id)
            family = self._lock_family_after_group(org_id, membership)
            twin = self._same_key(StudentWriteoff, org_id, idempotency_key)
            if twin is not None:
                raise DuplicateWriteoff("Это прощение уже внесено", writeoff_id=str(twin))
            before = self._entry_of(org_id, membership_id, today).ledger
            self._check_seen("debt", expected_debt, before.debt, debt=before.debt, advance=before.advance)
            if whole:
                amount = before.debt
                if amount < 1:
                    raise WriteoffExceedsDebt("Неоплаченной суммы нет — прощать нечего", debt=0)
            if amount is None or amount < 1 or amount > MAX_MONEY:
                raise AmountRange(f"Сумма: от 1 до {_num(MAX_MONEY)}")
            if amount > before.debt:
                raise WriteoffExceedsDebt(
                    f"Простить можно не больше неоплаченной суммы: {_sum(before.debt)}" if before.debt else "Неоплаченной суммы нет — прощать нечего",
                    debt=before.debt)
            moment = _utcnow()
            row = StudentWriteoff(
                org_id=UUID(str(org_id)), membership_id=membership.id, student_id=membership.student_id,
                group_id=membership.group_id, amount=amount, reason=reason, effective_on=effective_on,
                created_by=UUID(str(actor_id)), created_at=moment, idempotency_key=idempotency_key,
            )
            self.db.add(row)
            self.db.flush()
            after = self._entry_of(org_id, membership_id, today).ledger
            self._audit(org_id, membership, actor_id, actor_role, AUDIT_WRITEOFF, {
                "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id),
                "writeoff_id": str(row.id), "amount": int(amount), "reason": reason, "effective_on": effective_on.isoformat(),
                "debt_before": before.debt, "debt_after": after.debt, "advance_before": before.advance,
                "advance_after": after.advance}, consequence=consequence, at=moment)
            self.db.commit()
        except PaymentError:
            self.db.rollback()
            raise
        logger.info("writeoff created id=%s membership=%s actor=%s", row.id, membership_id, actor_id)
        entry = self._entry_of(org_id, membership_id, today)
        return WriteoffCreated(writeoff=self._writeoff_out(row, after.forgiven_used_by.get(str(row.id), 0)), unpaid_before=before.debt, unpaid_after=after.debt, closes=self._closes(before, after),
                               row=self._rows([entry])[0])

    @deadlock_guard
    def void_writeoff(
        self, org_id: str, writeoff_id: UUID, actor_id: str, reason: str, *, actor_role: str, expected_debt: Optional[int] = None,
        consequence: Optional[Dict[str, str]] = None,
    ) -> WriteoffVoided:
        try:
            reason = self._check_reason(reason)
            probe = (
                self.db.query(StudentWriteoff)
                .filter(StudentWriteoff.id == writeoff_id, StudentWriteoff.org_id == org_id).first()
            )
            if probe is None:
                raise PaymentNotFound("Прощение не найдено")
            family = self._lock_family_after_group(org_id, probe)
            row = (
                self.db.query(StudentWriteoff).filter(StudentWriteoff.id == writeoff_id)
                .populate_existing().with_for_update().first()
            )
            if row.voided_at is not None:
                raise AlreadyVoided("Прощение уже отменено", **self._voided_detail(row))
            membership = self._membership(org_id, row.membership_id)
            today = ps.business_today()
            self._check_backdate(row.effective_on, today, actor_role, changing=True)      # R3 П4
            before = self._entry_of(org_id, row.membership_id, today).ledger
            self._check_seen("debt", expected_debt, before.debt, debt=before.debt, advance=before.advance)
            moment = _utcnow()
            row.voided_at, row.voided_by, row.void_reason = moment, UUID(str(actor_id)), reason
            self.db.flush()
            after = self._entry_of(org_id, row.membership_id, today).ledger
            self._audit(org_id, membership, actor_id, actor_role, AUDIT_WRITEOFF_VOID, {
                "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id),
                "writeoff_id": str(row.id), "amount": int(row.amount), "reason": reason, "effective_on": row.effective_on.isoformat(),
                "debt_before": before.debt, "debt_after": after.debt, "advance_before": before.advance,
                "advance_after": after.advance}, consequence=consequence, at=moment)
            self.db.commit()
        except PaymentError:
            self.db.rollback()
            raise
        logger.info("writeoff voided id=%s actor=%s", writeoff_id, actor_id)
        return WriteoffVoided(writeoff=self._writeoff_out(row),
                              row=self._rows([self._entry_of(org_id, row.membership_id)])[0])

    @deadlock_guard
    def create_refund(
        self, org_id: str, membership_id: UUID, actor_id: str, *, amount: int, method: Optional[str],
        reason: Optional[str], note: Optional[str], effective_on: Optional[date] = None, actor_role: str,
        expected_refundable: Optional[int] = None, idempotency_key: Optional[UUID] = None,
        consequence: Optional[Dict[str, str]] = None,
    ) -> RefundCreated:
        """Return an advance (≤ what can leave the account on that day); the method is mandatory."""
        today = ps.business_today()
        try:
            method = self._method_of(method, required=True)
            effective_on = effective_on or today
            self._check_date(effective_on, today, "Дата возврата")
            self._check_backdate(effective_on, today, actor_role, changing=False)
            if not isinstance(amount, int) or isinstance(amount, bool) or amount < 1 or amount > MAX_MONEY:
                raise AmountRange(f"Сумма: от 1 до {_num(MAX_MONEY)}")
            reason = self._check_reason(reason)         # Money-1 V6: money is returned for a stated reason (3..500)
            note = (note or "").strip() or None
            membership = self._membership(org_id, membership_id)
            family = self._lock_family_after_group(org_id, membership)
            loader = self._loader(org_id, today)
            loader.load_facts([membership_id])
            inp = loader.build_input(membership_id)
            twin = self._same_key(StudentRefund, org_id, idempotency_key)
            if twin is not None:
                raise DuplicateRefund("Этот возврат уже внесён", refund_id=str(twin))
            before = bl.run_ledger(inp)
            self._check_seen("refundable", expected_refundable, before.refundable, refundable=before.refundable, advance=before.advance)
            limit = bl.refund_limit(inp, effective_on)
            if amount > limit.amount:
                raise RefundExceedsAdvance(self._refund_refusal(limit, membership.id, before.transferred_out, effective_on), refundable=limit.amount)
            moment = _utcnow()
            row = self._add_refund(
                org_id, lambda number: StudentRefund(
                    org_id=UUID(str(org_id)), membership_id=membership.id, student_id=membership.student_id,
                    group_id=membership.group_id, amount=amount, method=method, reason=reason, note=note,
                    effective_on=effective_on, created_by=UUID(str(actor_id)), created_at=moment, idempotency_key=idempotency_key, receipt_no=number))
            after = self._entry_of(org_id, membership_id, today).ledger
            self._family_check(org_id, family)
            self._audit(org_id, membership, actor_id, actor_role, AUDIT_REFUND, {
                "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id),
                "refund_id": str(row.id), "amount": int(amount), "method": method, "reason": reason,
                "effective_on": effective_on.isoformat(), "debt_before": before.debt, "debt_after": after.debt,
                "advance_before": before.advance, "advance_after": after.advance}, consequence=consequence, at=moment)
            self.db.commit()
        except PaymentError:
            self.db.rollback()
            raise
        logger.info("refund created id=%s membership=%s actor=%s", row.id, membership_id, actor_id)
        entry = self._entry_of(org_id, membership_id, today)
        return RefundCreated(refund=self._refund_out(row), advance_before=before.advance, advance_after=after.advance,
                             row=self._rows([entry])[0])

    def _group_of_transfer_out(self, membership_id: UUID) -> Optional[str]:
        """Money-2 T8: the name of the group the money of this membership went to on its latest transfer (``None``: it never went anywhere)."""
        return (self.db.query(Group.name).join(StudentGroup, StudentGroup.group_id == Group.id).join(MembershipTransfer, MembershipTransfer.to_membership_id == StudentGroup.id)
                .filter(MembershipTransfer.from_membership_id == membership_id, MembershipTransfer.voided_at.is_(None)).order_by(MembershipTransfer.at.desc()).limit(1).scalar())

    def _refund_refusal(self, limit: "bl.RefundLimit", membership_id: UUID, carried: int = 0, day: Optional[date] = None) -> str:
        """Money-1 G-13: a refund that does not fit says WHY: because of the money of its own day / today, or because a later outflow was made when the account held more.
        Money-2 T8: nothing left to return because the advance went to another group on a transfer - the refusal names that group."""
        later = limit.blocked_by
        if not limit.amount and carried:                                     # PAY-TAILS Б11.21 п. 2: a transfer that carried NOTHING moved no advance: the plain «nothing to return»
            moved_to = self._group_of_transfer_out(membership_id)
            if moved_to:
                return f"Аванс ученика перешёл в группу «{moved_to}» — возврат оформите там"
        if later is None and limit.by_judge and day is not None:          # Д-2б 2.11: a refund dated back is held by the judge of its day: the day and the reason
            return tx.refund_backdated_refusal(day, limit.amount, limit.later_payment)
        if later is None:
            return f"Вернуть можно не больше {_sum(limit.amount)}" if limit.amount else tx.NOTHING_TO_REFUND
        return tx.refund_later_refusal(limit.amount, later.kind == bl.REFUND, later.on)

    @deadlock_guard
    def void_refund(
        self, org_id: str, refund_id: UUID, actor_id: str, reason: str, *, actor_role: str, expected_advance: Optional[int] = None,
        consequence: Optional[Dict[str, str]] = None,
    ) -> RefundVoided:
        try:
            reason = self._check_reason(reason)
            probe = self.db.query(StudentRefund).filter(StudentRefund.id == refund_id, StudentRefund.org_id == org_id).first()
            if probe is None:
                raise PaymentNotFound("Возврат не найден")
            self._lock_family_after_group(org_id, probe)
            row = (
                self.db.query(StudentRefund).filter(StudentRefund.id == refund_id)
                .populate_existing().with_for_update().first()
            )
            if row.voided_at is not None:
                raise AlreadyVoided("Возврат уже отменён", **self._voided_detail(row))
            membership = self._membership(org_id, row.membership_id)
            today = ps.business_today()
            self._check_backdate(row.effective_on, today, actor_role, changing=True)      # R3 П4
            before = self._entry_of(org_id, row.membership_id, today).ledger
            self._check_seen("advance", expected_advance, before.advance, advance=before.advance, debt=before.debt)
            moment = _utcnow()
            row.voided_at, row.voided_by, row.void_reason = moment, UUID(str(actor_id)), reason
            self.db.flush()
            after = self._entry_of(org_id, row.membership_id, today).ledger
            self._audit(org_id, membership, actor_id, actor_role, AUDIT_REFUND_VOID, {
                "actor_id": str(actor_id), "membership_id": str(membership.id), "student_id": str(membership.student_id),
                "refund_id": str(row.id), "amount": int(row.amount), "method": row.method, "reason": reason, "effective_on": row.effective_on.isoformat(),
                "debt_before": before.debt, "debt_after": after.debt, "advance_before": before.advance,
                "advance_after": after.advance}, consequence=consequence, at=moment)
            from . import issued_check          # lazy: it reads the accounts through this service

            issued_check.retire(self.db, org_id, [row.membership_id], actor_id=actor_id, what="возврат отменён", source={"kind": "refund_void", "refundId": str(row.id)})          # Д-2а 2.4: the excess of this refund is gone - the records that stood on it do not act any more
            self.db.commit()
        except PaymentError:
            self.db.rollback()
            raise
        logger.info("refund voided id=%s actor=%s", refund_id, actor_id)
        return RefundVoided(refund=self._refund_out(row), row=self._rows([self._entry_of(org_id, row.membership_id)])[0])

    # ------------------------------------------------ transfer between groups

    def carry_over_on_transfer(
        self,
        org_id: str,
        actor_id: Optional[str],
        sources: Sequence[StudentGroup],
        target: StudentGroup,
        *,
        detailed: bool = False,
        moment: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """Record a transfer: one LINK per closed membership (``membership_transfers``).  The money that travels is derived
        (``billing_ledger.refundable_at`` of the old membership on the transfer day), never stored - correcting a payment in the
        old group changes what arrived in the new one.

        Called by ``AuthService.add_student_to_group`` (mode ``transfer``) inside its transaction: flushes, never commits.
        ``moment`` is the instant the closed memberships get as ``left_at`` (default now).  Returns the ``warnings`` of the
        response: the sum when ``detailed`` (the caller may see money), else one generic sentence; nothing when no money moved."""
        sources = [m for m in sources if m.id != target.id]
        if not sources:
            return []
        if moment is None:
            moment = _utcnow()
        elif moment.tzinfo is not None:
            moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
        made: List[MembershipTransfer] = []
        for source in sources:
            exists = (
                self.db.query(MembershipTransfer.id)
                .filter(MembershipTransfer.from_membership_id == source.id, MembershipTransfer.to_membership_id == target.id,
                        MembershipTransfer.at == moment)
                .first()
            )
            if exists:
                continue
            link = MembershipTransfer(
                org_id=UUID(str(org_id)), student_id=UUID(str(target.student_id)), from_membership_id=source.id,
                to_membership_id=target.id, at=moment, created_by=UUID(str(actor_id)) if actor_id else None,
                created_at=moment,
            )
            self.db.add(link)
            made.append(link)
        if not made:
            return []
        self.db.flush()
        loader = self._loader(org_id, ps.business_date(moment))
        loader.load_facts([target.id] + [m.id for m in sources])
        carried_sums = [loader.x_of(t) for t in made]
        total = sum(carried_sums)
        pay_from = next((p.billing_from for p in target.periods if p.left_at is None and p.billing_from is not None), None)      # R3 Т4: the «Оплата с» that went along (it is named in the line)
        if actor_id:                      # the journal needs an author; a transfer made by the system (none today) leaves only the link
            stamps = bc.action_moments(moment)      # one line per closed membership: moment + 1 us, + 2 us ... in the order of writing (the link rows stay at ``moment``)
            for link, carried in zip(made, carried_sums):
                self._audit(org_id, target, actor_id, self.role_of(org_id, actor_id), AUDIT_TRANSFER, {
                    "actor_id": str(actor_id), "student_id": str(link.student_id), "transfer_id": str(link.id), "from_membership_id": str(link.from_membership_id),
                    "to_membership_id": str(link.to_membership_id), "amount": int(carried), "at": link.at.isoformat(),
                    "pay_from": pay_from.isoformat() if pay_from is not None else None}, at=stamps.next())
        from . import issued_check          # lazy: it reads the accounts through this service

        issued_check.retire(self.db, org_id, [target.id, *[m.id for m in sources]], actor_id=actor_id, what="перевод в другую группу", source={"kind": "transfer", "toMembershipId": str(target.id)})          # Д-2а 2.4: the old stays are closed, the money went on - the records that stood on it do not act any more
        logger.info("transfer recorded to=%s from=%s actor=%s", target.id, [str(m.id) for m in sources], actor_id)
        notes: List[Dict[str, Any]] = []
        if total > 0:
            if not detailed:
                notes.append({"code": CARRY_CODE, "message": CARRY_GENERIC_MESSAGE})
            else:
                group = self.db.query(Group.name).filter(Group.id == target.group_id).scalar() or ""
                notes.append({"code": CARRY_CODE, "message": f"Деньги ученика — {_sum(total)} — перешли в группу «{group}»", "amount": int(total)})
        # Money-1 B6: the days that were paid for without money (the «оплачено до» of an opening balance) travel too - say so, with the day
        paid_until = max((d for d in (loader.paid_days_of_link(t) for t in made) if d is not None), default=None)
        if paid_until is not None:
            notes.append({"code": PAID_DAYS_CODE, "message": f"Оплаченные дни — по {paid_until.strftime('%d.%m.%Y')} — перешли вместе с учеником", "date": paid_until.isoformat()})
        return notes

    def explain_transfers(self, org_id: str, target_id: UUID, moment: datetime) -> List[Dict[str, Any]]:
        """TRANSFER-PRORATION А8: the explanation (``payments_views.transfer_explained``) of the transfers INTO ``target_id`` made at ``moment`` - the answer of the window and of the record
        say how the sum is made.  Read from the same account as the sum (``LedgerLoader.explain_transfer``); never raises (an addition to a transfer)."""
        from . import payments_views as pv  # lazy: the views import this module

        try:
            if moment.tzinfo is not None:
                moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
            links = self.db.query(MembershipTransfer).filter(MembershipTransfer.to_membership_id == target_id, MembershipTransfer.at == moment, MembershipTransfer.voided_at.is_(None)).all()
            loader = self._loader(org_id, ps.business_date(moment))
            loader.load_facts([target_id, *[t.from_membership_id for t in links]])
            out = []
            for link in links:
                found = loader.explain_transfer(link)
                if found is not None:
                    out.append(pv.transfer_explained(found).model_dump(mode="json"))
            return out
        except Exception:
            logger.exception("could not explain the transfer into membership %s", target_id)
            return []

    # ------------------------------------------------ transfer: what the account the money lands on looks like (stage walk D-6)

    def account_after(self, org_id: str, membership_id: UUID, moment: datetime, *, first_billable: bool = False) -> Optional[Dict[str, Any]]:
        """The account of ONE membership (``charged`` / ``transferred_in`` / ``advance`` / ``debt``, the screens' ledger) as of the business day of ``moment``; with ``first_billable`` also as of the day it is first charged from
        (``Ledger.first_billable``: a transfer's new group begins with its first lesson from the moment, TRANSFER-PRORATION А3) - ``first_day`` and the sums ``charged_first`` / ``advance_first`` / ``debt_first`` of that day.  Reads only; never
        raises (the numbers are an addition to a transfer, never a part of it): ``None`` when they could not be worked out."""
        try:
            if moment.tzinfo is not None:
                moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
            day = ps.business_date(moment)

            def ledger(on: date):
                return list(self._loader(org_id, on).run([membership_id]))[0].ledger

            now = ledger(day)
            out = {"charged": int(now.charged), "transferred_in": int(now.transferred_in), "advance": int(now.advance), "debt": int(now.debt)}
            if first_billable:
                first = now.first_billable if now.first_billable is not None and now.first_billable > day else day
                if first == day:        # П4: a student who comes BACK to a group he had: the first charged day of the whole account is long past, the NEW stay is charged from its own «Оплата с» (the first lesson from the moment)
                    opened = self.db.get(StudentGroup, membership_id)
                    ahead = next((p.billing_from for p in (opened.periods if opened is not None else []) if p.left_at is None and p.billing_from is not None and p.billing_from > day), None)
                    first = ahead or day
                later = ledger(first) if first != day else now
                out.update({"first_day": first, "charged_first": int(later.charged), "advance_first": int(later.advance), "debt_first": int(later.debt)})
                running = next((seg for seg in later.segments if seg.kind == "period" and not seg.by_cell and seg.period_start < first <= seg.period_end), None)
                if running is not None:        # a BRIDGE (own month, back inside the period that was running): the period is in the account already - the window names ITS dates, not the day of the return
                    out.update({"period_from": running.period_start, "period_to": running.period_end})
            return out
        except Exception:
            logger.exception("could not work out the account of membership %s after a transfer", membership_id)
            return None

    @staticmethod
    def transfer_balance(before: Optional[Dict[str, int]], after: Optional[Dict[str, int]], group_name: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """The line of the window of a transfer about the account the money lands on (D-6, I-5: the window says what the screens will say).  ``before`` - the account the transfer lands on BEFORE it (a membership that comes back to a group it
        had; ``None`` for a new one), ``after`` - the same after it (``account_after(.., first_billable=True)``).  A group the student comes back to charges the rest of the month at once (``charged_now``): the old sentence; a NEW group: ONE
        line by the day it first charges - «В «Физика 9» с 03.12: 700 000, к оплате 485 000» (``charge`` = its charge from that day, ``due`` = what is left after the money that came).  ``None``: no numbers, or nothing is charged."""
        if after is None:
            return None
        was = before or {"charged": 0, "transferred_in": 0}
        carried = max(after["transferred_in"] - was["transferred_in"], 0)
        charged_now = max(after["charged"] - was["charged"], 0)
        first = after.get("first_day")
        charge = max(after.get("charged_first", after["charged"]) - was["charged"], 0)
        if charged_now and carried:
            out = {"carried": carried, "charged_now": charged_now, "advance": after["advance"], "debt": after["debt"]}
            out["text"] = tx.transfer_balance_text(**out, group_name=group_name)
            return out
        if not charge or first is None:
            return None
        due = max(charge - carried, 0)
        period = (after["period_from"], after["period_to"]) if after.get("period_from") else None
        return {"carried": carried, "first_day": first, "charge": charge, "due": due, "text": tx.transfer_new_group_text(group_name or "", first, charge, due, period=period)}

    # ------------------------------------------------------------ preview

    def preview(
        self, org_id: str, membership_id: UUID, *, amount: Optional[int] = None, paid_on: Optional[date] = None,
        replace_payment_id: Optional[UUID] = None, actor_role: str,
    ) -> PaymentPreview:
        """«Что закроет»: the debt and the running period today + where the typed sum would go.  Writes nothing."""
        today = ps.business_today()
        paid_on = paid_on or today
        self._check_date(paid_on, today)
        if amount is not None:
            self._check_amount(amount)
        membership = self._membership(org_id, membership_id)
        archived = self._is_left(membership)
        loader = self._loader(org_id, today)
        loader.load_facts([membership_id])
        exclude, old_payment = None, None
        if replace_payment_id is not None:
            old = self._probe_payment(org_id, replace_payment_id)
            if old.membership_id != membership.id:
                raise PaymentNotFound("Оплата не найдена")
            exclude = old.id
            old_payment = old
        if old_payment is None or old_payment.paid_on != paid_on:         # Money-2 T17: the window refuses as the write does
            self._check_backdate(paid_on, today, actor_role, changing=False)
        if old_payment is not None and amount is not None and (old_payment.paid_on != paid_on or int(amount) != int(old_payment.amount)):      # R3 П4: and an old record is not tried on for a new sum or date
            self._check_backdate(old_payment.paid_on, today, actor_role, changing=True)
        inp = loader.build_input(membership_id, exclude_payment=exclude)
        before = bl.run_ledger(inp)
        price = loader.books.price(membership_id, membership.group_id, today)
        due_before = loader.classify(before, membership.student_id, membership_id, inp)
        preview = PaymentPreview(
            as_of=today, mode=before.mode, price=PriceOut(**pricing.price_dict(price)), due=pv.due_block(before, due_before, today, archived),
            suggested_amount=self._correction_ceiling(org_id, before.debt, old_payment) if archived else self._suggested(loader, membership, before, price.amount), amount=amount, result=None,
            warnings=[], recalc=self._recalc_news(membership_id, before, exclude_payment=exclude),
        )
        warnings: List[PaymentWarningOut] = []
        if bl.F_PRICE_MISSING in before.flags:
            warnings.append(PaymentWarningOut(code="price_missing", message="Цена не задана: оплата пока не распределена по периодам"))
        if archived:
            message = (f"Ученик ушёл из группы: сумму можно исправить не больше {_sum(preview.suggested_amount)}" if old_payment is not None   # Р3-3: a correction has its own ceiling (the same function as the write)
                       else "Ученик ушёл: можно оплатить только долг")
            warnings.append(PaymentWarningOut(code="left_debt_only", message=message))
        if amount is not None:
            if old_payment is not None:        # К1 (круг 3): a correction is read on books where the NEW sum stands instead of the old one - also in the slices that fix what a transfer carried
                after_inp = self._replaced_input(org_id, today, membership, old_payment, amount, paid_on)
            else:
                after_inp = ls.with_probe(inp, bl.PAYMENT, paid_on, amount)
            after = bl.run_ledger(after_inp)
            preview.result = pv.preview_result(before, after, "preview", price.amount, due_before, loader.classify(after, membership.student_id, membership_id, after_inp), today, archived)
            more = self._warnings(after, "preview", paid_on, today, price.amount, archived=False)
            seen = {w.code for w in warnings}
            warnings.extend(w for w in more if w.code not in seen or w.code == "price_change_ahead")
            repeated = self._repeated_payment_warning(org_id, membership_id, amount, exclude=exclude)
            if repeated is not None:
                warnings.append(repeated)
        preview.warnings = warnings
        return preview

    def _replaced_input(self, org_id: str, today: date, membership: StudentGroup, old: StudentPayment, amount: int, paid_on: date) -> bl.LedgerInput:
        """The input of the membership as it will stand after the correction: the old payment is replaced by one of the new sum (credit id ``preview``) in the books themselves, so what a
        transfer out of this group carried is worked out again from them, the same as after the save.  Nothing is written (the stand-in is not an ORM row)."""
        loader = self._loader(org_id, today)
        loader.load_facts([membership.id])
        stand_in = SimpleNamespace(id="preview", amount=amount, paid_on=paid_on, created_at=bl.PROBE_MOMENT)       # the probe is entered at the end of time (as ``ls.with_probe``); the correction keeps the moment of its chain below
        loader.payments[membership.id] = [p for p in loader.payments.get(membership.id, []) if p.id != old.id] + [stand_in]
        loader.first_moment["preview"] = loader.first_moment.get(old.id) or old.created_at      # Б11.1: the correction keeps the moment of the first record of the chain
        loader.reset_transfer_memos()
        return loader.build_input(membership.id)

    @staticmethod
    def _suggested(loader, membership: StudentGroup, before: bl.Ledger, price_today: Optional[int]) -> int:
        """«Всего к оплате» (Money-1 G-15): the one number of the preview and of the old quote; a paid-exactly period suggests the price of the NEXT period, not today's."""
        start = pv.next_period_start(before)
        price_next = loader.books.price(membership.id, membership.group_id, start).amount if start is not None else None
        return pv.suggested_amount(before, price_today, price_next)

    def quote(self, org_id: str, membership_id: UUID, **_: Any) -> PaymentQuote:
        """SHIM for the old front (one release): the suggested sum is the debt; the dates are those of the first unpaid period."""
        today = ps.business_today()
        entry = self._entry_of(org_id, membership_id, today)
        l = entry.ledger
        seg = next((s for s in l.segments if s.unpaid > 0 and not s.unpriced), None)
        regime = l.mode
        current = self._loader(org_id, today).settings.current
        suggested = self._suggested(entry.loader, entry.membership, l, entry.price.amount)
        start = seg.period_start if seg else today
        end = seg.period_end if seg and regime == ps.CALENDAR else None
        text = (f"К оплате {_sum(suggested)}" if suggested else "Оплата не требуется")
        return PaymentQuote(
            mode=regime, billing_anchor=current.anchor, billing_day=current.billing_day, paid_on=today, valid_from=start,
            valid_to=end, lessons_count=current.package_size if regime == ps.LESSONS else None, partial=False,
            monthly_fee=entry.price.amount, price=PriceOut(**pricing.price_dict(entry.price)),
            suggested_amount=suggested or None, basis="full", parts=[], explanation=text,
        )

    # ------------------------------------------------------------ receipt

    def receipt(self, org_id: str, payment_id: UUID) -> ReceiptOut:
        """What the printed receipt shows (the snapshot of the moment of the payment).  A legacy carry-over: 409."""
        payment = self._probe_payment(org_id, payment_id)
        if payment.carried_from_payment_id is not None or payment.kind == "legacy_carry":
            raise PaymentConflict("Деньги перешли из другой группы — это не оплата, квитанции нет")
        if payment.receipt_no is None:  # only a row written around the application
            raise PaymentConflict("У этой оплаты нет номера квитанции")
        org = self.db.query(Organization).filter(Organization.id == org_id).first()
        student = self.db.query(Student).filter(Student.id == payment.student_id, Student.org_id == org_id).first()
        group = self.db.query(Group).filter(Group.id == payment.group_id, Group.org_id == org_id).first()
        if not (org and student and group):
            raise PaymentNotFound("Оплата не найдена")
        # The correction chain: this payment replaced another one / was replaced by another one.
        replaced_by = (
            self.db.query(StudentPayment.receipt_no)
            .filter(
                StudentPayment.org_id == org_id,
                StudentPayment.membership_id == payment.membership_id,  # a correction stays in its membership
                StudentPayment.replaces_payment_id == payment.id,
            )
            .order_by(StudentPayment.created_at.desc(), StudentPayment.id)
            .first()
        )
        replaces = (
            self.db.query(StudentPayment.receipt_no, StudentPayment.amount)
            .filter(StudentPayment.org_id == org_id, StudentPayment.id == payment.replaces_payment_id)
            .first()
            if payment.replaces_payment_id
            else None
        )
        users = self._users([payment.created_by])
        today = ps.business_today()
        entry = self._entry_of(org_id, payment.membership_id, today)
        account = entry.ledger
        cover = pv.cover_phrase(account, entry.due, pv.is_closed(entry))          # PAY-TAILS Б1.5: a day only on the border of a period, sums inside it, nothing for a closed membership
        closed = pv.is_closed(entry)
        extra_state = ReceiptState(as_of=today, debt=account.debt, advance=account.advance, paid_until=account.status.paid_until)
        state_text = tx.receipt_state_text(account.debt, account.advance, cover, partial=pv.partial_words(account, entry.due, closed) is not None, closed=closed, forward=pv.forward_phrase(account, entry.due, closed))
        snap = self.db.query(PaymentReceiptSnapshot.snapshot).filter(PaymentReceiptSnapshot.payment_id == payment.id).scalar()
        extra: Dict[str, Any] = {"valid_from": payment.valid_from, "valid_to": payment.valid_to}   # legacy receipts
        if int(payment.print_count or 0) > 0:          # LEDGER-FREEZE Б5: a COPY shows the state the original was issued with; a receipt issued before the state was kept shows none (the live account never stands in for it)
            kept = snap.get("issue_state") if isinstance(snap, dict) else None
            extra_state, state_text = (ReceiptState.model_validate(kept["state"]), kept["text"]) if isinstance(kept, dict) else (None, None)
        if isinstance(snap, dict):
            uz_pairs.remember(snap)          # UZ-С3 А2: the pairs frozen with the receipt (an Uzbek reader only)
            parsed = ReceiptSnapshot.model_validate(snap)
            moved = [x for x in parsed.allocations if x.segment_id != bl.ADVANCE_SEGMENT]
            extra.update(
                # the shim for the old front (one release): the first period the money reached and "paid until"
                valid_from=payment.valid_from or (min(x.period_from for x in moved) if moved else None),
                valid_to=payment.valid_to or parsed.paid_until_after,
                mode=parsed.mode, allocations=parsed.allocations, debt_before=parsed.debt_before,
                debt_after=parsed.debt_after, advance_after=parsed.advance_after,
                paid_until_before=parsed.paid_until_before, paid_until_after=parsed.paid_until_after,
                price_snapshot=parsed.price, recalc=parsed.recalc, money_rows=parsed.money_rows)
        return ReceiptOut(
            receipt_no=payment.receipt_no,
            org_name=org.name,
            org_city=(org.city or "").strip() or None,
            org_phone=(org.phone or "").strip() or None,
            student_name=person_name(student.last_name, student.first_name) or "",
            display_id=student.display_id,
            group_name=group.name,
            student_id=str(student.id), membership_id=str(payment.membership_id), group_id=str(group.id),
            amount=int(payment.amount),
            amount_words=amount_words(int(payment.amount)),
            currency=payment.currency,
            paid_on=payment.paid_on,
            lessons_count=payment.lessons_count,
            partial_period=bool(payment.partial_period),
            method=payment.method or "unknown",
            note=payment.note,
            accepted_by_name=_person(users.get(payment.created_by)),
            created_at=_iso(payment.created_at),
            voided_at=_iso(payment.voided_at),
            void_reason=payment.void_reason,
            issued_at=_iso(_utcnow()), state_on_issue=extra_state, receipt_state_text=state_text, is_copy=int(payment.print_count or 0) > 0, print_count=int(payment.print_count or 0),
            void_note=f"Оплата отменена {tx.ddmm(bc.utc_to_business_wall(payment.voided_at).date())}" if payment.voided_at else None,
            replaced_by_receipt_no=replaced_by[0] if replaced_by else None,
            replaces_receipt_no=replaces[0] if replaces else None,
            replaces_amount=int(replaces[1]) if replaces else None,
            **extra,
        )

    def print_receipt(self, org_id: str, payment_id: UUID) -> ReceiptOut:
        """A PRINT of the receipt (Money-1 V5): the first is the original, every next one is a «копия»; a double click within ``PRINT_DEBOUNCE_SECONDS`` is one print.
        A cancelled payment prints too (with its note)."""
        probe = self._probe_payment(org_id, payment_id)
        if probe.carried_from_payment_id is not None or probe.kind == "legacy_carry" or probe.receipt_no is None:
            return self.receipt(org_id, payment_id)                       # the same refusals as the reading
        row = (self.db.query(StudentPayment).filter(StudentPayment.id == payment_id, StudentPayment.org_id == org_id).populate_existing().with_for_update().first())
        now = _utcnow()
        before = int(row.print_count or 0)
        if row.last_printed_at is not None and (now - row.last_printed_at).total_seconds() < PRINT_DEBOUNCE_SECONDS:
            copy = before > 1                                               # the same click again: the same paper as the first
        else:
            copy = before > 0
            if before == 0:
                self._keep_issue_state(payment_id, self.receipt(org_id, payment_id))          # LEDGER-FREEZE Б5: the original is ISSUED - the state it shows is kept, every copy shows it
            row.print_count, row.last_printed_at = before + 1, now
        self.db.commit()
        out = self.receipt(org_id, payment_id)
        out.is_copy = copy
        return out

    def _keep_issue_state(self, payment_id: UUID, issued: ReceiptOut) -> None:
        """LEDGER-FREEZE Б5: the line of the state of the receipt («оплачено до…», the debt, the advance) goes into the snapshot of the receipt when the original is issued.  A payment with no snapshot (written before it) keeps none."""
        row = self.db.query(PaymentReceiptSnapshot).filter(PaymentReceiptSnapshot.payment_id == payment_id).with_for_update().first()
        if row is None or not isinstance(row.snapshot, dict) or issued.state_on_issue is None:
            return
        row.snapshot = {**row.snapshot, "issue_state": {"state": issued.state_on_issue.model_dump(mode="json"), "text": issued.receipt_state_text}}

    # ------------------------------------------------- coverage (payroll, excuses)

    def lesson_coverage(
        self,
        org_id: str,
        membership_ids: Iterable[UUID],
        first_day: date,
        last_day: date,
    ) -> Dict[Tuple[UUID, date, str], LessonCover]:
        """Is each counted lesson dated ``first_day .. last_day`` paid? (payroll)

        ``{(membership_id, lesson_date, lesson_id): LessonCover}`` for every lesson that spends a payment by rule 4.3
        (``_counted_lesson_dates``).  Paid = ``Ledger.lesson_paid``: a day before the first charged day is "grace", a calendar day
        is paid when it is not after "paid until", a lessons-mode lesson when its place in hand-out order is covered by the
        money.  LOGIC-A: the answer carries the PRICE of the segment that covers the lesson (``Ledger.lesson_cover``).  Cost: a fixed number of queries, whatever the number of memberships."""
        ids = {i for i in membership_ids if i}
        if not ids:
            return {}
        rows = (
            self.db.query(StudentGroup, Student, Group)
            .join(Student, Student.id == StudentGroup.student_id)
            .join(Group, Group.id == StudentGroup.group_id)
            .filter(StudentGroup.id.in_(ids), Group.org_id == org_id)
            .all()
        )
        if not rows:
            return {}
        detail: Dict[UUID, List[tuple]] = {}
        extra_paid: Dict[UUID, List[tuple]] = {}
        neutral: Dict[UUID, List[tuple]] = {}
        loader = self._loader(org_id, recalc=False, terms=False)       # LEDGER-FREEZE Г1: the coverage of a lesson does not read the TERM of a debt (the journal of the confirmed debts); PAY-F: the PRICE of a lesson is read from the money of the students as they paid it (the deduction for cancelled lessons is not a payment)
        entries = {e.membership.id: e for e in loader.run([m.id for m, _, _ in rows])}
        # Money-1 V7 (ЗПД-9, decision 06.11): WHETHER a lesson is paid is read from the account WITH the deduction - the centre cancelled a lesson, the student was not charged for it, so the
        # lesson he took instead is covered; the teacher held it and is paid (the centre carries the deduction itself).  Only a centre that has the setting on is read twice.
        deducted: Dict[UUID, ls.MembershipLedger] = {}
        if PAYROLL_COUNTS_DEDUCTION and any(v.on for v in loader.settings.recalc_versions):
            deducted = {e.membership.id: e for e in self._loader(org_id, recalc=True, terms=False).run([m.id for m, _, _ in rows])}
        # a lesson held on a day of a live pause is nobody's lesson (S-3): the student was not in its class
        skip = {mid: {d for p in e.pauses for d in ls._days(p.first_day, p.last_day)} for mid, e in entries.items() if e.pauses}
        self._counted_lesson_dates(org_id, rows, since=first_day, until=last_day, detail_out=detail, exclude_days=skip, extra_paid_out=extra_paid, neutral_out=neutral)
        origins, stands_for = self._one_off_origins(org_id, {g.id for _, _, g in rows}, first_day, last_day)      # LEDGER-FREEZE В3: ``stands_for`` - the lesson a copy of a move / a make-up stands for (its slot decides whether the lesson is in the price of a new series); one read with the make-up days
        regimes = loader.settings.regimes
        by_segment = {mid: {sg.id: sg for sg in e.ledger.segments} for mid, e in entries.items()}
        for mid, e in deducted.items():
            by_segment.setdefault(mid, {}).update({sg.id: sg for sg in e.ledger.segments if sg.id not in by_segment.get(mid, {})})
        out: Dict[Tuple[UUID, date, str], LessonCover] = {}
        for membership, _student, _group in rows:
            entry = entries.get(membership.id)
            for day, lesson_id, _attendance in detail.get(membership.id, ()):
                if not first_day <= day <= last_day:
                    continue
                probe = day
                origin = origins.get((membership.group_id, lesson_id or ""))
                if origin is not None and bl.regime_at(regimes, day).mode == ps.CALENDAR and bl.regime_at(regimes, origin).mode == ps.CALENDAR:
                    probe = origin          # #154 (АД-4): a make-up is covered - and priced - as the lesson it makes up for (the day of the ORIGINAL), not by the day of the payment that happens to cover its own date
                origin_lesson = stands_for.get((membership.group_id, lesson_id or ""))
                info = entry.ledger.lesson_cover(probe, lesson_id or "", origin_lesson) if entry else None
                if info is not None and not info.paid and membership.id in deducted:      # V7: not paid by the student's money, but covered once the deduction is counted
                    covered = deducted[membership.id].ledger.lesson_cover(probe, lesson_id or "", origin_lesson)
                    if covered is not None and covered.paid:
                        info = covered
                seg = by_segment[membership.id].get(info.segment_id) if info is not None and info.segment_id else None
                if seg is not None:    # M1: the mode / divisor of a lesson are those of the ledger segment that covers it (a deferred change of the regime lets the running period / package finish)
                    mode, size = (ps.LESSONS, seg.nominal_days) if seg.kind == "package" else (ps.CALENDAR, None)
                else:
                    regime = bl.regime_at(regimes, day)
                    mode, size = regime.mode, (regime.package_size if regime.mode == ps.LESSONS else None)
                paid = info.paid if info is not None else False
                out[(membership.id, day, lesson_id)] = LessonCover(
                    None, mode, size, paid,
                    info.price if info is not None else None, info.source if info is not None else "unpaid",
                    info.segment_id if info is not None else None, info.outside if info is not None else False, info.series if info is not None else None, _span_of(seg))
            for day, lesson_id, _attendance, origin in neutral.get(membership.id, ()):
                if first_day <= day <= last_day and entry is not None:      # #154 (АД-5): covered - and priced - by the calendar day of the lesson it makes up for
                    info = entry.ledger.lesson_cover(origin, lesson_id)
                    if not info.paid and membership.id in deducted:      # V7: the same as above - covered once the deduction is counted
                        covered = deducted[membership.id].ledger.lesson_cover(origin, lesson_id)
                        if covered is not None and covered.paid:
                            info = covered
                    out[(membership.id, day, lesson_id)] = LessonCover(None, ps.CALENDAR, None, info.paid, info.price, info.source, info.segment_id, span=_span_of(by_segment[membership.id].get(info.segment_id) if info.segment_id else None))
            for day, lesson_id, _attendance in extra_paid.get(membership.id, ()):
                if first_day <= day <= last_day:        # #154: an additional lesson the owner pays: the seam «before the accounting start» - the price of the day, the divisor of the month, the ledger of the student untouched
                    out[(membership.id, day, lesson_id)] = LessonCover(None, ps.CALENDAR, None, True, None, "before_start")
        return out

    def _one_off_origins(self, org_id: str, group_ids: Iterable[UUID], first_day: date, last_day: date) -> Tuple[Dict[Tuple[UUID, str], date], Dict[Tuple[UUID, str], str]]:
        """ONE read of the one-off lessons dated ``first_day .. last_day`` that are a make-up or a copy of a move: ``({(group id, make-up lesson id): date of the lesson it makes up for}``  (the same answer as
        ``_makeup_origin_days``), ``{(group id, one-off lesson id): the lesson it STANDS FOR}``) - LEDGER-FREEZE В3: they inherit the decision of the series of that lesson (a make-up: ``made_up_lesson_id``; a copy of a
        move: the request that moved it names the lesson).  One query for the lessons and, only when there is a copy, one for the requests."""
        groups = list(group_ids)
        days: Dict[Tuple[UUID, str], date] = {}
        stands: Dict[Tuple[UUID, str], str] = {}
        if not groups:
            return days, stands
        one = GroupScheduleOneOffLesson
        copies = set()
        for gid, lid, purpose, made_date, made in self.db.query(one.group_id, one.id, one.purpose, one.made_up_date, one.made_up_lesson_id).filter(
                one.org_id == org_id, one.group_id.in_(groups), one.lesson_date >= first_day.isoformat(), one.lesson_date <= last_day.isoformat(), one.purpose.in_(("makeup", "moved"))):
            if purpose == "makeup":
                if made_date:
                    days[(gid, lid)] = date.fromisoformat(made_date)
                stands[(gid, lid)] = made
            else:
                copies.add(lid)
        if copies:
            from src.models.auth import LessonSubstitutionRequest as Req

            for gid, moved_to, original in self.db.query(Req.group_id, Req.moved_to_lesson_id, Req.lesson_id).filter(Req.group_id.in_(groups), Req.status == "rescheduled", Req.moved_to_lesson_id.in_(copies)):
                stands[(gid, moved_to)] = original
        return days, stands

    def _makeup_origin_days(self, org_id: str, group_ids: Iterable[UUID], first_day: date, last_day: date) -> Dict[Tuple[UUID, str], date]:
        """``{(group id, make-up lesson id): date of the lesson it makes up for}`` of the make-ups held in ``first_day .. last_day``."""
        found = self.db.query(GroupScheduleOneOffLesson.group_id, GroupScheduleOneOffLesson.id, GroupScheduleOneOffLesson.made_up_date).filter(
            GroupScheduleOneOffLesson.org_id == org_id, GroupScheduleOneOffLesson.group_id.in_(list(group_ids)), GroupScheduleOneOffLesson.purpose == "makeup",
            GroupScheduleOneOffLesson.lesson_date >= first_day.isoformat(), GroupScheduleOneOffLesson.lesson_date <= last_day.isoformat()).all()
        return {(g, lid): date.fromisoformat(d) for g, lid, d in found if d}

    # ------------------------------------------------- counted lessons

    def _scheduled_starts(self, group: Group, day: date, preloaded: Any = None) -> Dict[str, datetime]:
        """``{lesson_id: scheduled start}`` (naive UTC) of the group's lessons on one day: the schedule (with overrides and one-off lessons) is the only place that knows a lesson's start time, and
        ``ledger_service.starts_in`` the only place that reads it (a lesson whose time cannot be read is left out: it counts as "before").  ``preloaded`` (``AuthService._preload_schedule_data``) replaces the per-group queries."""
        from .service import AuthService  # lazy: service is heavy

        return ls.starts_in(day, AuthService(self.db)._resolved_occurrences_for_group(group, date_from=day, date_to=day, preloaded=preloaded))

    def _counted_lesson_dates(
        self,
        org_id: str,
        members: Sequence[tuple],
        *,
        since: Optional[date] = None,
        until: Optional[date] = None,
        detail_out: Optional[Dict[UUID, List[tuple]]] = None,
        exclude_days: Optional[Dict[UUID, set]] = None,
        extra_paid_out: Optional[Dict[UUID, List[tuple]]] = None,
        neutral_out: Optional[Dict[UUID, List[tuple]]] = None,
        only_days: Optional[Collection[date]] = None,
    ) -> Dict[UUID, List[date]]:
        """Dates of the lessons that spend a lessons payment, per membership.  ``only_days`` (Money-2 Ф3): read only the lessons held on those days (inside ``since`` .. ``until``); the rule per lesson is the same.

        #154: an ADDITIONAL lesson (``purpose = 'extra'``) is free for every student whatever his mode of payment - it spends nothing and is never in the result (the package, the forecast, the status
        page and the coverage of payroll all read this function).  ``extra_paid_out[membership]`` receives ``(day, lesson_id, attendance_id)`` of the additional lessons the owner pays to the teacher
        (``money = 'paid'``) that the student was counted at by the same rule - payroll gives them the seam «before the accounting start» (``lesson_coverage``), the ledger of the student never sees them.

        #154 (АД-5): a MAKE-UP held in the lessons mode for a lesson that was cancelled in a calendar mode (the centre changed the way of payment between them) is neutral for the package of the
        student - the month that carried the cancelled lesson has already been paid, so the make-up spends nothing; ``neutral_out[membership]`` receives ``(day, lesson_id, attendance_id, origin day)``
        of such lessons (payroll covers them by the day of the original).

        LOGIC-A (S-3): ``exclude_days[membership]`` = the days of the live pauses of the membership - a lesson held on such a day
        spends nothing (the student is not in its roster; a lesson whose snapshot was made before the pause is cut here as well).

        Rule 4.3: the lesson is completed, the student is in its roster
        snapshot (no snapshot on a legacy lesson: being marked is enough), the
        mark is present / late / absent or an excused mark without a confirmed
        excuse.

        Payroll (N13 P3) reads the same lessons through three optional arguments: ``since`` moves the
        start of the read back (it never moves it forward), ``until`` cuts the end (lessons after it
        cannot change who covers an earlier lesson), ``detail_out[membership]`` receives
        ``(day, lesson_id, attendance_id)`` of every counted lesson in the ORDER OF HAND-OUT: by day,
        then - when a day has several lessons of the student - by scheduled start, then by lesson id.
        That is the order ``_take`` assumes ("the later lessons of the day come last") and the one
        ``lesson_coverage`` uses to say WHICH lesson of a day a package covers, so the status page
        (which counts) and payroll (which names the lessons) share one rule.
        """
        if not members:
            return {}
        group_ids = {g.id for _, _, g in members}
        if since is None:   # MN-06: nothing to read from (no ``since``) - every membership has no lessons
            return {m.id: [] for m, _, _ in members}
        earliest = since
        lessons = (
            self.db.query(
                GroupAttendance.id,
                GroupAttendance.group_id,
                GroupAttendance.lesson_date,
                GroupAttendance.lesson_id,
                GroupAttendance.records,
                GroupAttendance.roster_snapshot,
            )
            .filter(
                GroupAttendance.org_id == org_id,
                GroupAttendance.group_id.in_(group_ids),
                GroupAttendance.status == "completed",
                GroupAttendance.lesson_date >= earliest.isoformat(),
                *([GroupAttendance.lesson_date <= until.isoformat()] if until is not None else []),
                *([GroupAttendance.lesson_date.in_(sorted(d.isoformat() for d in only_days))] if only_days is not None else []),
            )
            .all()
        )
        if not lessons:
            return {}
        confirmed = {
            (row.attendance_id, str(row.student_id))
            for row in self.db.query(AttendanceExcuse.attendance_id, AttendanceExcuse.student_id)
            .filter(
                AttendanceExcuse.org_id == org_id,
                AttendanceExcuse.attendance_id.in_([lesson.id for lesson in lessons]),
                AttendanceExcuse.status == "confirmed",
            )
            .all()
        }
        extra: Dict[tuple, Optional[str]] = {}
        makeup_origin: Dict[tuple, date] = {}
        for row in self.db.query(GroupScheduleOneOffLesson.group_id, GroupScheduleOneOffLesson.id, GroupScheduleOneOffLesson.purpose, GroupScheduleOneOffLesson.money,
                                 GroupScheduleOneOffLesson.made_up_date).filter(
            GroupScheduleOneOffLesson.org_id == org_id, GroupScheduleOneOffLesson.group_id.in_(group_ids), GroupScheduleOneOffLesson.purpose.in_(("extra", "makeup")),
            GroupScheduleOneOffLesson.lesson_date >= earliest.isoformat()).all():
            if row.purpose == "extra":
                extra[(row.group_id, row.id)] = row.money
            elif row.made_up_date:
                makeup_origin[(row.group_id, row.id)] = date.fromisoformat(row.made_up_date)
        regimes = ls.load_settings(self.db, org_id).regimes if makeup_origin else None
        by_group: Dict[UUID, list] = {}
        for lesson in lessons:
            roster = None
            if isinstance(lesson.roster_snapshot, list):
                roster = {
                    str(item.get("student_id"))
                    for item in lesson.roster_snapshot
                    if isinstance(item, dict) and item.get("student_id")
                }
            by_group.setdefault(lesson.group_id, []).append((lesson, roster))

        out: Dict[UUID, List[date]] = {}
        group_of: Dict[UUID, Group] = {}
        for membership, student, group in members:
            sid = str(membership.student_id)
            dates: List[date] = []
            detail: List[tuple] = []
            for lesson, roster in by_group.get(group.id, ()):
                if roster is not None and sid not in roster:
                    continue
                records = lesson.records if isinstance(lesson.records, dict) else {}
                excuse = "confirmed" if (lesson.id, sid) in confirmed else None
                if ps.lesson_counts(mark=records.get(sid), excuse_status=excuse):
                    try:
                        lesson_day = date.fromisoformat(lesson.lesson_date)
                    except ValueError:
                        logger.warning("Skipping lesson %s with malformed date", lesson.id)
                        continue
                    if exclude_days and lesson_day in exclude_days.get(membership.id, ()):
                        continue
                    if (group.id, lesson.lesson_id) in extra:          # #154: free for the student; the teacher's seam only when the owner pays it
                        if extra_paid_out is not None and extra[(group.id, lesson.lesson_id)] == "paid":
                            extra_paid_out.setdefault(membership.id, []).append((lesson_day, lesson.lesson_id or "", lesson.id))
                        continue
                    origin = makeup_origin.get((group.id, lesson.lesson_id))
                    if ls.neutral_makeup(regimes, lesson_day, origin):
                        if neutral_out is not None:          # #154 (АД-5): the month of the cancelled lesson was paid by the calendar - the make-up in a package spends nothing
                            neutral_out.setdefault(membership.id, []).append((lesson_day, lesson.lesson_id or "", lesson.id, origin))
                        continue
                    dates.append(lesson_day)
                    detail.append((lesson_day, lesson.lesson_id or "", lesson.id))
            out[membership.id] = dates
            if detail_out is not None:
                detail_out[membership.id] = detail
                group_of[membership.id] = group
        if detail_out is not None:
            self._order_by_start(detail_out, group_of)
        return out

    def _starts_of_days(
        self, wanted: Dict[Tuple[UUID, date], Group]
    ) -> Dict[Tuple[UUID, date], Dict[str, datetime]]:
        """``{(group id, day): {lesson_id: scheduled start}}`` of several (group, day) pairs, read together.

        One preload of the schedules (two queries) whatever the number of pairs - never per day.
        """
        if not wanted:
            return {}
        from .service import AuthService  # lazy: service is heavy

        days = [day for _, day in wanted]
        preload = AuthService(self.db)._preload_schedule_data(
            list({gid for gid, _ in wanted}), date_from=min(days), date_to=max(days)
        )
        return {
            (gid, day): self._scheduled_starts(group, day, preloaded=preload)
            for (gid, day), group in wanted.items()
        }

    def _order_by_start(self, detail_out: Dict[UUID, List[tuple]], group_of: Dict[UUID, Group]) -> None:
        """Put the lessons of one day of a student in hand-out order: scheduled start, then lesson id.

        Only days with SEVERAL counted lessons of the student need the schedule (usually none); it is
        read for all of them together (two queries), never per day.  A lesson whose time cannot be read
        counts as "before", like in ``_scheduled_starts``.
        """
        several: Dict[Tuple[UUID, date], Group] = {}
        for mid, items in detail_out.items():
            if mid not in group_of:
                continue
            seen: Dict[date, int] = {}
            for day, _lesson_id, _attendance in items:
                seen[day] = seen.get(day, 0) + 1
            for day, n in seen.items():
                if n > 1:
                    several[(group_of[mid].id, day)] = group_of[mid]
        starts = self._starts_of_days(several)
        for mid, items in detail_out.items():
            if mid not in group_of:
                continue
            gid = group_of[mid].id
            items.sort(
                key=lambda item: (item[0], starts.get((gid, item[0]), {}).get(item[1], datetime.min), item[1])
            )

    # ------------------------------------------------- cheques

    def precheck_file_upload(self, org_id: str, payment_id: UUID) -> None:
        """Whether a cheque could be attached right now, WITHOUT a lock - asked before the upload body is
        parsed, so a request that cannot succeed costs nothing.  The authoritative check is ``add_file``
        under the row lock; this one only answers early: unknown payment 404, carry-over / voided / three
        cheques already 409."""
        payment = (
            self.db.query(StudentPayment)
            .filter(StudentPayment.id == payment_id, StudentPayment.org_id == org_id)
            .populate_existing()
            .first()
        )
        if payment is None:
            raise PaymentNotFound("Оплата не найдена")
        if payment.carried_from_payment_id is not None:
            raise PaymentConflict(FILE_ON_CARRY_OVER)
        if payment.voided_at is not None:
            raise PaymentConflict(FILE_ON_VOIDED)
        count = (
            self.db.query(func.count(StudentPaymentFile.id))
            .filter(StudentPaymentFile.payment_id == payment.id)
            .scalar()
            or 0
        )
        if count >= MAX_FILES_PER_PAYMENT:
            raise PaymentConflict(FILE_LIMIT)

    @deadlock_guard
    def add_file(
        self, org_id: str, payment_id: UUID, actor_id: str, data: bytes, filename: Optional[str]
    ) -> PaymentFileOut:
        """Attach a cheque (JPEG / PNG / PDF, up to 2 MB, up to 3 per payment) to a live payment."""
        payment_id = UUID(str(payment_id))
        try:
            probe = self._probe_payment(org_id, payment_id)
            if probe.carried_from_payment_id is not None:
                raise PaymentConflict(FILE_ON_CARRY_OVER)
            # Serialises uploads to one payment (the count below) with a void / replace of it.  Only this
            # row is locked, FOR NO KEY UPDATE: the insert of the file (a foreign key = FOR KEY SHARE) does
            # not wait for it, and nothing else is taken afterwards, so no lock order can be inverted.
            payment = (
                self.db.query(StudentPayment)
                .filter(StudentPayment.id == payment_id, StudentPayment.org_id == org_id)
                .populate_existing()
                .with_for_update(key_share=True)
                .first()
            )
            if payment is None:
                raise PaymentNotFound("Оплата не найдена")
            if payment.voided_at is not None:
                raise PaymentConflict(FILE_ON_VOIDED)
            if not data:
                raise PaymentInvalid("Файл пустой")
            if len(data) > MAX_FILE_BYTES:
                raise PaymentFileTooLarge("Файл слишком большой (макс. 2 МБ)")
            content_type = sniff_content_type(data)
            if not content_type:
                raise PaymentFileUnsupported("Допустимы только файлы JPEG, PNG или PDF")
            count = (
                self.db.query(func.count(StudentPaymentFile.id))
                .filter(StudentPaymentFile.payment_id == payment.id)
                .scalar()
                or 0
            )
            if count >= MAX_FILES_PER_PAYMENT:
                raise PaymentConflict(FILE_LIMIT)
            file_id = uuid4()
            stored = StudentPaymentFile(
                id=file_id,
                org_id=UUID(str(org_id)),
                payment_id=payment.id,
                filename=stored_filename(filename, content_type),
                content_type=content_type,
                size_bytes=len(data),
                data=data,
                uploaded_by=UUID(str(actor_id)),
                uploaded_at=_utcnow(),
            )
            self.db.add(stored)
            self.db.commit()
        except PaymentError:
            self.db.rollback()
            raise
        logger.info("payment file added id=%s payment=%s actor=%s", file_id, payment_id, actor_id)
        return next(f for f in load_files(self.db, [payment_id]).get(payment_id, ()) if f.id == str(file_id))

    def get_file(self, org_id: str, payment_id: UUID, file_id: UUID) -> StudentPaymentFile:
        """The cheque with its bytes (the payment must be this centre's and the file this payment's)."""
        stored = (
            self.db.query(StudentPaymentFile)
            .filter(
                StudentPaymentFile.id == file_id,
                StudentPaymentFile.payment_id == payment_id,
                StudentPaymentFile.org_id == org_id,
            )
            .first()
        )
        if not stored:
            raise PaymentNotFound("Файл не найден")
        return stored

    @deadlock_guard
    def delete_file(
        self, org_id: str, payment_id: UUID, file_id: UUID, actor_id: str, *, is_owner: bool
    ) -> None:
        """The owner, or whoever uploaded the cheque, may remove it (the bytes are not loaded)."""
        stored = (
            self.db.query(StudentPaymentFile)
            .options(defer(StudentPaymentFile.data))
            .filter(
                StudentPaymentFile.id == file_id,
                StudentPaymentFile.payment_id == payment_id,
                StudentPaymentFile.org_id == org_id,
            )
            .first()
        )
        if not stored:
            raise PaymentNotFound("Файл не найден")
        if not is_owner and str(stored.uploaded_by) != str(actor_id):
            raise PaymentForbidden("Удалить чек может владелец или тот, кто его загрузил")
        payment = self.db.query(StudentPayment).filter(StudentPayment.id == payment_id, StudentPayment.org_id == org_id).first()
        if payment is not None:                # Money-1 V10 (ОП-09): a removed cheque leaves a line (who, what), the bytes go
            self.db.add(GroupAudit(org_id=UUID(str(org_id)), group_id=payment.group_id, actor_id=UUID(str(actor_id)), actor_role="owner" if is_owner else "admin",
                                   action="payment_file_removed", snapshot={"actor_id": str(actor_id), "payment_id": str(payment_id), "receipt_no": payment.receipt_no, "file_id": str(file_id),
                                                                         "filename": stored.filename, "size_bytes": int(stored.size_bytes), "uploaded_by": str(stored.uploaded_by)}))
        self.db.delete(stored)
        self.db.commit()
        logger.info("payment file removed id=%s payment=%s actor=%s", file_id, payment_id, actor_id)


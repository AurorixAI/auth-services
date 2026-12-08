"""
ALGO - Payroll service (N13 P3).  Owner only; money lives here and in ``payroll_router.py``.

* The maths is ``payroll_engine`` (pure).  The payment rules are NOT repeated here: which lessons
  count and which payment covers them come from ``PaymentService.lesson_coverage`` - the code of the
  status page - and this module only reads attendance to know WHO taught a lesson and what each mark
  was.  A lesson is in a line if and only if the payments module counts it.
* One calculation reads the whole month for all the teachers asked for in a fixed number of queries
  (no query per teacher, group or student).
* A saved sheet is self-contained (``lines`` carry the marks) and never changes by itself.  Every
  change - fee, percent, "include unpaid", recalculation - is a new revision under ``SELECT ... FOR
  UPDATE`` and the ``revision`` the caller saw (409 ``SHEET_REVISION_CONFLICT`` otherwise); the
  history is append-only (``payroll_sheet_revisions``).  ``source_fingerprint`` hashes the data a
  calculation read, so "the data changed" is a comparison of two hashes.
* Logs carry ids and the actor, never amounts.
* The price of a lesson is the effective price of the student ON THE BUSINESS DAY OF THAT LESSON (ROADMAP #105,
  ``pricing.py``): the history of the groups and of the students' exceptions is loaded once per calculation (two
  queries) and resolved in memory for every lesson.  The data fingerprint keeps its shape for a line whose price
  did not change inside the month (so sheets saved before #105 stay "not stale"); a line whose price changed adds
  the steps of the price.  A price changed after a sheet was saved - also backdated - changes the fingerprint of
  the months it touches, so the saved sheet turns "данные изменились"; the sheet itself never changes by itself.
* The kind of lessons (``groups.lesson_type``) of a line is read from the group when the calculation
  runs, not from the day of the lesson.  Changing it is audited (``group_audit``) and flips ``stale`` of
  the sheets it touches (the kind is part of the data fingerprint), so a saved sheet never changes by
  itself and the owner is told to recalculate.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from uuid import UUID

from sqlalchemy import exists, func, text, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from src.models.auth import (
    AttendanceExcuse,
    Group,
    GroupAttendance,
    GroupScheduleOneOffLesson,
    Organization,
    OrganizationMember,
    PayrollDivisor,
    PayrollPayout,
    PayrollSheet,
    PayrollSheetRevision,
    Student,
    StudentGroup,
    User,
)

from . import business_clock as bc
from . import centre_policy
from .ops_rules import conflict
from .closed_period import open_lesson_key, unconfirmed_cancellations
from . import lesson_types
from . import payment_status as ps
from . import payments_texts
from . import payroll_engine as engine
from . import payroll_rates
from . import pricing
from .payments_files import person_name, staff_name
from .payments_service import PaymentService
from .payroll_payouts import PayrollPayoutService, lock_advance_chain
from .payroll_schemas import (
    DivisorRow,
    PayoutState,
    CalculateRequest,
    CalculateResponse,
    DiffLine,
    RateChangeOut,
    GroupBlockOut,
    LessonTypeSuggestion,
    LineOut,
    MonthOverview,
    MonthSheetRef,
    MonthTeacher,
    MonthWarnings,
    PayrollSettings,
    RevisionOut,
    SheetBrief,
    SheetCreate,
    SheetDiff,
    SheetOut,
    SheetPatch,
    SheetWarnings,
)

logger = logging.getLogger(__name__)

MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
FIRST_YEAR = 2020
FINGERPRINT_VERSION = 1
MAX_LISTED_SHEETS = 300
RATE_REQUIRED = "Не задана ставка преподавателя: укажите её в «Сотрудниках»"
PRICE_NOT_EDITABLE = "Цена меняется в «Оплаты → Цены групп» или в карточке ученика"


# ============================================================================
# Errors (mapped to HTTP by the router)
# ============================================================================


class PayrollError(Exception):
    status_code = 400
    code: Optional[str] = None

    def __init__(self, message: str, *, code: Optional[str] = None, **extra: Any) -> None:
        self.message = message
        if code:
            self.code = code
        self.extra = extra
        super().__init__(message)

    @property
    def detail(self) -> Any:
        if not self.code:
            return self.message
        return {"code": self.code, "message": self.message, **self.extra}


class PayrollNotFound(PayrollError):
    status_code = 404


class PayrollInvalid(PayrollError):
    status_code = 422


class MonthInvalid(PayrollInvalid):
    code = "MONTH_INVALID"


class DivisorRange(PayrollInvalid):
    code = "DIVISOR_RANGE"


class FingerprintRequired(PayrollInvalid):
    code = "FINGERPRINT_REQUIRED"


class PercentRequired(PayrollInvalid):
    code = "PERCENT_REQUIRED"


class PriceNotEditable(PayrollInvalid):
    code = "PRICE_NOT_EDITABLE"


def basis_words(basis: Optional[str]) -> str:
    """«за оплаченные уроки» / «за все проведённые уроки»: the words of the basis of a month (the screen shows them under the title of the list and of the sheet)."""
    return centre_policy.KEYS[centre_policy.PAYROLL_BASIS].words(basis)


def price_base_words(base: Optional[str]) -> str:
    """ALGO-64: «процент от цены группы» / «процент от цены ученика»: what price the percent of a month is taken from (the tail of the header of the sheet)."""
    return f"процент {centre_policy.KEYS[centre_policy.PAYROLL_PRICE_BASE].words(base or centre_policy.PRICE_BASE_STUDENT)}"


PRICE_HEADER_HINT_STUDENT = "Цена ученика на день каждого урока: цена его группы или индивидуальная. Здесь она не меняется — её задают в «Оплаты → Цены групп» и в карточке ученика."
PRICE_HEADER_HINT_GROUP = "Цена группы на день каждого урока: от неё считается процент преподавателя. Что платит ученик, если это другая сумма, написано под ценой. Цены задают в «Оплаты → Цены групп» и в карточке ученика."


def header_words(basis: Optional[str], base: Optional[str]) -> str:
    """ALGO-64: the header of a month in one piece: «за все проведённые уроки · процент от цены группы»."""
    return f"{basis_words(basis)} · {price_base_words(base)}"


def price_student_text(line: Dict[str, Any], price_base: str) -> Optional[str]:
    """ALGO-64 С4: the quiet line under the price of a line of a month paid «от цены группы»: «ученик платит 360 000» / «учится бесплатно» (the price of the student is another number than the base), «цена ученика: у группы цена не
    задана»; ``None`` in the other cases.  Read from the last lesson of the line that carries money (the marks of a saved sheet carry ``student_price``), so a tick of a saved sheet keeps it."""
    if price_base != centre_policy.PRICE_BASE_GROUP:
        return None
    money = [m for m in line.get("marks") or [] if m.get("state") in (engine.COUNTED, engine.EXCUSED_PENDING, engine.UNPAID) and "price" in m]
    if not money:
        return None
    last = max(money, key=lambda m: (m["date"], m.get("lesson_id") or ""))
    if last.get("group_missing"):
        return PRICE_GROUP_MISSING_TEXT
    student = last.get("student_price")
    if student is None:
        return None
    return "учится бесплатно" if student == 0 else f"ученик платит {payments_texts.num(student)}"


BASIS_REQUIRED_TEXT = "Выберите, за что платите преподавателям"
PRICE_GROUP_MISSING_TEXT = "цена ученика: у группы цена не задана"
IMMEDIATE_CHANGE_TEXT = "Начнёт действовать сразу: по зарплате ещё ничего не записано."      # the window of the owner while the first choice may still be corrected
BASIS_STEP_HINT = "Изменить можно позже в настройках."
BASIS_CHANGED_TEXT = "Настройку уже изменили: проверьте и выберите ещё раз"
BASIS_REQUIRED_TEACHER_TEXT = "Центр ещё не настроил расчёт зарплаты"


class PayrollBasisRequired(PayrollError):
    """PAYROLL-MONTH B1 (Б3): the centre has not chosen what it pays the teacher for - the payroll does not work (nothing is calculated, saved or paid) until it does.  409 ``PAYROLL_BASIS_REQUIRED``."""

    status_code = 409
    code = "PAYROLL_BASIS_REQUIRED"

    def __init__(self, message: str = BASIS_REQUIRED_TEXT) -> None:
        super().__init__(message)


class IncludeUnpaidUnavailable(PayrollError):
    """PAYROLL-MONTH B1 (Б4): in a month paid «за все проведённые уроки» every held lesson is paid - there is nobody to «начислить»: a tick sent for such a month is refused (the screen does not offer it)."""

    status_code = 409
    code = "INCLUDE_UNPAID_UNAVAILABLE"


class RevisionConflict(PayrollError):
    status_code = 409
    code = "SHEET_REVISION_CONFLICT"


_KEEP = object()        # «leave as it is» for a value that may be None


class UnconfirmedCancellations(PayrollError):
    """LESSON-RULES С8 (a gate until the pack PAYROLL-MONTH): a sheet that closes a month is refused while the teacher has cancellations in it that wait for the owner - they decide money of the students."""

    status_code = 409
    code = "UNCONFIRMED_CANCELLATIONS"


class SeriesNotDecided(PayrollError):
    """LEDGER-FREEZE В3: a sheet is not saved while a new permanent series of the teacher waits for the decision of the payroll - the lessons of it would be left out of the sheet unnoticed."""

    status_code = 409
    code = "SERIES_NOT_DECIDED"


class OpenLessonsConfirmRequired(PayrollError):
    """Money-1 R3 #21: the month is over, a lesson of the teacher is still unresolved (going on, never started): the sheet is saved only after the owner confirmed it."""

    status_code = 409
    code = "OPEN_LESSONS_CONFIRM_REQUIRED"


class RateUnusual(PayrollError):
    """Money-1 V7 (ЗП-12): a rate of 0, or more than twice / less than a half of the one in force, is a probable typo - asked again before it is written."""

    status_code = 409
    code = "RATE_UNUSUAL"


class DataChanged(PayrollError):
    """The data moved between the preview the owner looked at and the save: save nothing."""

    status_code = 409
    code = "SHEET_DATA_CHANGED"


# ============================================================================
# Helpers
# ============================================================================


def _utcnow() -> datetime:
    """Naive UTC timestamp (the convention of the other audit-like columns)."""
    return bc.utc_now()   # MN-03 / DM-005: the one clock (``set_clock`` of the tests freezes it)


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def parse_month(text: str, today: Optional[date] = None) -> Tuple[date, date]:
    """``"2026-09"`` -> (first day, last day).  A malformed month or one that has not begun yet -> 422."""
    match = MONTH_RE.match(text or "")
    if not match:
        raise MonthInvalid("Месяц указывается в формате ГГГГ-ММ, например 2026-09")
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12 or year < FIRST_YEAR:
        raise MonthInvalid("Некорректный месяц")
    first = date(year, month, 1)
    today = today or ps.business_today()
    if first > today.replace(day=1):
        raise MonthInvalid("Этот месяц ещё не наступил")
    return first, date(year, month, calendar.monthrange(year, month)[1])


def month_label(first: date) -> str:
    return first.strftime("%Y-%m")


def fingerprint_of(month: date, teacher_id: UUID, lines: List["LineSeed"]) -> str:
    """Stable hash of everything a calculation of one teacher's month read.

    Per line: the membership, the group and its kind of lessons, the price of the line on its reference day
    (``source_fee``), the pending-excuse count and every lesson column - date, id, state (counted / excused /
    unpaid / not in group) and the divisor; when the price CHANGED inside the line's lessons, also the steps of
    the price (the first day of every new price).  It is what the payments module decided about each lesson, so
    a changed mark, excuse decision, payment, price (also a backdated one), teacher snapshot or divisor changes
    the hash; names, the order of the rows and the owner's overrides do not.  A price that is the same for all the
    lessons of a line adds nothing to the item, so the hash of a sheet saved before #105 is still the hash of the
    same data.
    """
    items = []
    for line in lines:
        ident = line.identity
        item = [
            ident["membership_id"],
            ident["group_id"],
            ident["lesson_type"],
            line.source_fee,
            line.pending_excused,
            sorted(
                ([m.day.isoformat(), m.lesson_id, m.state, m.divisor or 0] for m in line.marks),
                key=lambda item: (item[0], item[1], item[2], item[3]),
            ),
        ]
        steps = engine.price_steps(line.marks)
        if len(steps) > 1:
            item.append(steps)
        items.append(item)
    items.sort(key=lambda item: (item[0], item[1], item[2]))
    blob = json.dumps(
        {"v": FINGERPRINT_VERSION, "month": month.isoformat(), "teacher": str(teacher_id), "lines": items},
        sort_keys=True,
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(blob.encode("ascii")).hexdigest()


def pay_state_of(meta: Optional[Tuple[str, Optional[str]]]) -> Optional[str]:
    """#154: the state of the TEACHER's money of one held lesson when it is not paid by the ordinary rule: an additional lesson (``purpose = 'extra'``) is ``undecided`` while ``money = 'wait'`` and
    ``no_pay`` at ``none``.  ``None`` = the ordinary rule (an ordinary lesson, any make-up - an empty one too, #159: a make-up is an official lesson - an additional lesson the owner pays: ``paid`` goes
    through the seam of ``lesson_coverage``).  ``meta`` = ``(purpose, money)``."""
    if meta is None:
        return None
    purpose, money = meta
    if purpose == "extra":
        return {"wait": engine.UNDECIDED, "none": engine.NO_PAY}.get(money)
    return None


# ---- what one calculation reads ------------------------------------------------------


@dataclass
class LineSeed:
    """A line before percent / overrides: identity, the lesson columns (each with the price of its day) and the
    price of the line on its reference day."""

    identity: Dict[str, Any]
    marks: List[engine.Mark]
    source_fee: Optional[int]
    pending_excused: int
    price_source: Optional[str] = None


@dataclass
class HeldLesson:
    """A lesson the teacher held, as ``_collect`` read it (the facts «Моя зарплата» shows: when, who was there, whom the payment of the lesson waits for) - no second read of the journal."""

    group_id: UUID
    group_name: str
    day: date
    lesson_id: str
    lesson_type: str                    # the kind of lessons of the group on the DAY of the lesson (the block of the sheet is ``(group_id, lesson_type)``)
    records: Dict[str, Any]
    roster: Optional[Set[str]]          # None = a legacy lesson without a snapshot: the marked students
    time: Optional[str]                 # «10:00–11:00» from the schedule (overrides and one-off lessons included)
    pay_state: Optional[str]            # #154: ``undecided`` / ``no_pay`` - the money of an additional lesson, else None
    pay_series: bool = False            # Д6: the lesson has a pair that waits for the decision of its NEW series (``waitingOwner`` of «Моя зарплата» shows it; «Не вошли» does not repeat it)
    series_none: bool = False           # Д6: the lesson has a pair whose series is decided «не включать»: the reason of a lesson with no paid pair is «Без оплаты — решение центра», not «Учеников в расчёте нет»


@dataclass
class TeacherSeed:
    teacher_id: UUID
    lessons_count: int = 0
    held: List[HeldLesson] = field(default_factory=list)
    lines: List[LineSeed] = field(default_factory=list)
    groups_by_type: Dict[str, Set[str]] = field(default_factory=dict)
    open_lessons: int = 0
    fingerprint: str = ""
    series_waiting: int = 0        # LEDGER-FREEZE В3: held lessons whose NEW series waits for the decision of the payroll
    undecided_lessons: int = 0     # #154: held lessons whose payment waits for a decision (an additional lesson ``wait``)
    series_pairs: Dict[Tuple[UUID, date, str], int] = field(default_factory=dict)     # Д6: ``{(group, day, lesson id): the pairs «student - lesson» that wait for the decision of the NEW series}``, from the marks of the students
    series_none: Set[Tuple[UUID, date, str]] = field(default_factory=set)             # Д6: the lessons that have a pair of a series decided «не включать»


@dataclass
class MonthSeed:
    first: date
    last: date
    divisor: int
    pay_basis: str                  # PAYROLL-MONTH B1: what the month is paid for (``paid`` | ``held``), read ONCE in ``_collect`` (``basis_at``); no default
    price_base: str = centre_policy.PRICE_BASE_STUDENT      # ALGO-64: what price the percent is taken from (``student`` | ``group``), read ONCE in ``_collect`` (``price_base_at``)
    teachers: Dict[UUID, TeacherSeed] = field(default_factory=dict)
    lessons_without_teacher: int = 0
    open_unknown: bool = False          # Money-1 A6 (П7): the check of the unfinished lessons failed - «не удалось проверить», NOT «0»
    unconfirmed: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)       # LESSON-RULES С8: the waiting cancellations of the month by teacher
    open_items: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)       # Money-1 I-4: the unfinished lessons of the month by teacher (the list the owner is warned with)


@dataclass
class _Lesson:
    attendance_id: UUID
    day: date
    lesson_id: str
    records: Dict[str, Any]
    roster: Optional[Set[str]]  # None = a legacy lesson without a snapshot: being marked is enough


@dataclass
class _Change:
    """What the owner decided about one line: ``fee`` is None when the fee of the membership applies."""

    fee: Optional[int] = None
    include_unpaid: bool = False


# ============================================================================
# Service
# ============================================================================


ADVANCE_LOOKBACK_YEARS = 2          # Money-1 R3 К10: how far back the list of a month looks for a teacher who only has an advance


class PayrollService:
    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------ settings

    def _block(self, org_id: str) -> Dict[str, Any]:
        raw = self.db.query(Organization.settings).filter(Organization.id == org_id).scalar()
        block = raw.get("payroll") if isinstance(raw, dict) else None
        return dict(block) if isinstance(block, dict) else {}

    def _divisor_rows(self, org_id: str) -> List[Tuple[date, int, datetime]]:
        """``(valid_from, divisor, created_at)`` of the history, oldest first; on one ``valid_from`` the later row wins."""
        rows = (
            self.db.query(PayrollDivisor.valid_from, PayrollDivisor.divisor, PayrollDivisor.created_at)
            .filter(PayrollDivisor.org_id == org_id)
            .order_by(PayrollDivisor.valid_from, PayrollDivisor.created_at, PayrollDivisor.id)
            .all()
        )
        return [(r[0], int(r[1]), r[2]) for r in rows]

    @staticmethod
    def _divisor_in(rows: List[Tuple[date, int, datetime]], first: date, fallback: int = engine.DEFAULT_DIVISOR) -> int:
        """The divisor of the month that begins on ``first``: the last row with ``valid_from <= first`` (a later one wins a tie)."""
        value = None
        for valid_from, divisor, _ in rows:
            if valid_from <= first:
                value = divisor
        return value if value is not None else fallback

    def get_settings(self, org_id: str) -> PayrollSettings:
        block = self._block(org_id)
        rows = self._divisor_rows(org_id)
        current_month = ps.business_today().replace(day=1)
        try:
            history: Dict[str, int] = {}
            for valid_from, divisor, _ in rows:
                history[month_label(valid_from)] = divisor           # the later row of the same month wins
            in_force = self._divisor_in(rows, current_month, block.get("divisor", engine.DEFAULT_DIVISOR))
            since = max((d for d, _, _ in rows if d <= current_month), default=None)
            return PayrollSettings(
                divisor=in_force,
                valid_from=month_label(since) if since else None,
                updated_by=block.get("updated_by"),
                updated_at=block.get("updated_at"),
                history=[DivisorRow(valid_from=m, divisor=d) for m, d in sorted(history.items())],
            )
        except ValueError:  # a hand-edited, out-of-range value must not break the page
            logger.warning("Invalid payroll settings stored for org %s; using defaults", org_id)
            return PayrollSettings()

    def divisor(self, org_id: str) -> int:
        return self.get_settings(org_id).divisor

    def divisor_at(self, org_id: str, first: date) -> int:
        """The divisor of the month that begins on ``first`` (LOGIC-A, F7)."""
        return self._divisor_in(self._divisor_rows(org_id), first, self._block(org_id).get("divisor", engine.DEFAULT_DIVISOR))

    # ---------------------------------------------------------- the basis (PAYROLL-MONTH B1)

    def basis_at(self, org_id: str, first: date, policy: Optional["centre_policy.CentrePolicy"] = None) -> Optional[str]:
        """``paid`` | ``held`` | ``None`` (not chosen) for the month that begins on ``first``.  THE ONE READ of the key in the payroll (like ``divisor_at``): ``_collect`` and the guard of the routes ask it;
        ``policy`` (``CentrePolicy.of``, one query) lets a list of months read many of them without a query each."""
        return (policy or centre_policy.CentrePolicy.of(self.db, org_id)).value(centre_policy.PAYROLL_BASIS, first)

    def price_base_at(self, org_id: str, first: date, policy: Optional["centre_policy.CentrePolicy"] = None) -> str:
        """ALGO-64: ``student`` | ``group`` for the month that begins on ``first`` - THE ONE READ of the rule «от какой цены считаем зарплату» in the payroll (``_collect`` asks it once per calculation of a month; a month
        reads the rule of ITS month, so a closed month never moves: the rule has no correction «задним числом»)."""
        return (policy or centre_policy.CentrePolicy.of(self.db, org_id)).value(centre_policy.PAYROLL_PRICE_BASE, first)

    def require_basis(self, org_id: str, first: date, message: str = BASIS_REQUIRED_TEXT, policy: Optional["centre_policy.CentrePolicy"] = None) -> str:
        basis = self.basis_at(org_id, first, policy)
        if basis is None:
            raise PayrollBasisRequired(message)
        return basis

    def basis_history(self, org_id: str, limit: int = 50) -> Dict[str, Any]:
        """The journal of the choice of the basis (the lines of this rule only): who, when, «было → стало»."""
        return centre_policy.history(self.db, org_id, limit=limit, section=centre_policy.PAYROLL_SECTION, key=centre_policy.PAYROLL_BASIS)

    def basis_view(self, org_id: str) -> Dict[str, Any]:
        """``GET /org/payroll/basis``: the value in force now, since when, the change that is waiting, and the words of the window of a change (the screen shows them, it does not make them)."""
        key = centre_policy.KEYS[centre_policy.PAYROLL_BASIS]
        today = ps.business_today()
        view = centre_policy.CentrePolicy.of(self.db, org_id).month_view(centre_policy.PAYROLL_BASIS, today)
        current, start = today.replace(day=1), centre_policy.next_month_start(today)
        value, since, pending = view["value"], view["since"], view["pending"]
        immediate = value is None or self._nothing_written(org_id)         # the first choice, or a correction while nothing is written: at once
        out: Dict[str, Any] = {
            "chosen": value is not None, "basis": value, "words": None if value is None else key.words(value), "since": None if since is None else month_label(since),
            "since_text": None if value is None else ("с самого начала" if since is None else f"с {centre_policy.month_words(since)}"), "pending": None,
            "current_month": month_label(current), "change_from": month_label(start), "change_from_text": centre_policy.month_words(start),
            "change_immediate": immediate,
            "change_text": (IMMEDIATE_CHANGE_TEXT if immediate else
                            f"Начнёт действовать с {centre_policy.month_words(start)} — со следующего месяца. {payments_texts.MONTHS_NOMINATIVE[current.month - 1].capitalize()} {current.year} "
                            "и закрытые месяцы считаются по прежнему правилу."),
            "options": [{"value": v, "words": key.words(v)} for v in key.allowed]}
        row = "Не выбрано" if value is None else key.words(value)[:1].upper() + key.words(value)[1:]
        out.update(since_line=row if value is None else f"{row} · действует {out['since_text']}", pending_line=None, cancel_label=None, step_hint=BASIS_STEP_HINT)
        if pending is not None:
            out["pending"] = {"basis": pending["value"], "words": key.words(pending["value"]), "from_month": month_label(pending["from"]), "from_text": centre_policy.month_words(pending["from"])}
            out["pending_line"] = f"С {centre_policy.month_words(pending['from'])}: {key.words(pending['value'])}"
            out["cancel_label"] = f"Отменить смену с {centre_policy.month_words(pending['from'])}"
        return out

    def set_basis(self, org_id: str, actor_id: str, basis: str, expected: Dict[str, Any]) -> Dict[str, Any]:
        """``PUT /org/payroll/basis``: the first choice acts for all the time; while nothing is written for the payroll (no sheet, no payout) a new choice CORRECTS it and acts at once; later a change acts
        from the next month (``centre_policy``); the owner's alone (the route).  The lock of the basis is taken first (exclusive): the first sheet of the centre (a save holds it shared) is either
        before the change - and the change sees it - or after it - and the sheet is saved under the new basis.  ``expected`` is what the owner saw (the value in force, the month of the waiting change,
        «сразу / со следующего месяца»): if the setting is different now, 409 ``PAYROLL_BASIS_CHANGED`` with the current state and nothing is written (checked under both locks)."""
        centre_policy.check_value(centre_policy.PAYROLL_BASIS, basis)
        self._lock_basis(org_id, shared=False)
        self._lock_org_row(org_id)
        view = self.basis_view(org_id)
        if self._seen_of(view) != expected:
            self.db.rollback()
            raise conflict("PAYROLL_BASIS_CHANGED", BASIS_CHANGED_TEXT, current=view)
        centre_policy.update(self.db, org_id, actor_id, {centre_policy.PAYROLL_BASIS: basis}, nothing_written=lambda: self._nothing_written(org_id))
        return self.basis_view(org_id)

    def cancel_basis_pending(self, org_id: str, actor_id: str, from_month: str) -> Dict[str, Any]:
        """``DELETE /org/payroll/basis/pending?from=YYYY-MM``: withdraw the waiting change that starts in exactly this month; none (it has started or was withdrawn): 409 ``PAYROLL_BASIS_CHANGED`` with the
        current state, nothing is created."""
        self._lock_basis(org_id, shared=False)
        if not centre_policy.cancel_pending(self.db, org_id, actor_id, centre_policy.PAYROLL_BASIS, from_month):
            raise conflict("PAYROLL_BASIS_CHANGED", BASIS_CHANGED_TEXT, current=self.basis_view(org_id))
        return self.basis_view(org_id)

    @staticmethod
    def _seen_of(view: Dict[str, Any]) -> Dict[str, Any]:
        """The shape of ``expected`` of the state in ``view``."""
        return {"basis": view["basis"], "pending_from": None if view["pending"] is None else view["pending"]["from_month"], "change_immediate": view["change_immediate"]}

    def _lock_org_row(self, org_id: str) -> None:
        self.db.query(Organization).filter(Organization.id == org_id).with_for_update().populate_existing().first()

    def _lock_basis(self, org_id: str, *, shared: bool) -> None:
        """The lock of the basis of the centre for the length of the transaction: a change of the basis takes it exclusive, a save of a sheet shared (saves do not wait for each other)."""
        self.db.execute(text(f"SELECT pg_advisory_xact_lock{'_shared' if shared else ''}(hashtextextended(:key, 0))"), {"key": f"payroll-basis:{org_id}"})

    def _nothing_written(self, org_id: str) -> bool:
        """``True`` while the centre has no sheet and no payout (a payout always belongs to a sheet; both are asked): the first choice of the basis may still be corrected."""
        return not (self.db.query(exists().where(PayrollSheet.org_id == org_id)).scalar() or self.db.query(exists().where(PayrollPayout.org_id == org_id)).scalar())

    def update_settings(self, org_id: str, actor_id: str, divisor: int, valid_from: Optional[str] = None) -> PayrollSettings:
        """The divisor acts from the 1st day of ``valid_from`` (a month "YYYY-MM", default: this month); earlier months keep theirs."""
        if not isinstance(divisor, int) or isinstance(divisor, bool) or not engine.MIN_DIVISOR <= divisor <= engine.MAX_DIVISOR:
            raise DivisorRange(f"Делитель: от {engine.MIN_DIVISOR} до {engine.MAX_DIVISOR}")
        today = ps.business_today()
        if valid_from:
            match = MONTH_RE.match(valid_from)
            if not match or not 1 <= int(match.group(2)) <= 12:
                raise MonthInvalid("Месяц указывается в формате ГГГГ-ММ, например 2026-09")
            month = date(int(match.group(1)), int(match.group(2)), 1)
            if month < date(2020, 1, 1):
                raise MonthInvalid("Делитель можно задать не раньше января 2020")
        else:
            month = today.replace(day=1)
        org = self.db.query(Organization).filter(Organization.id == org_id).with_for_update().populate_existing().first()
        if not org:
            raise PayrollNotFound("Организация не найдена")
        if self._divisor_at_locked(org_id, month, org) == divisor:      # the same divisor from the same month: nothing to write
            self.db.rollback()
            return self.get_settings(org_id)
        if not self._divisor_rows(org_id):   # an organisation without a history (made after the migration): the divisor so far is "always"
            before = (org.settings or {}).get("payroll", {}).get("divisor", engine.DEFAULT_DIVISOR)
            self.db.add(PayrollDivisor(org_id=UUID(str(org_id)), valid_from=date(2020, 1, 1),
                                       divisor=before if isinstance(before, int) and 1 <= before <= 31 else engine.DEFAULT_DIVISOR,
                                       note="the divisor before the history", created_at=_utcnow() - timedelta(seconds=1)))
        self.db.add(PayrollDivisor(org_id=UUID(str(org_id)), valid_from=month, divisor=divisor, created_by=UUID(str(actor_id)),
                                   created_at=_utcnow()))
        self.db.flush()
        block = dict(((org.settings or {}).get("payroll")) or {})
        block.update({"divisor": self._divisor_in(self._divisor_rows(org_id), today.replace(day=1)),   # the mirror of the current month
                      "updated_by": str(actor_id), "updated_at": _utcnow().isoformat()})
        org.settings = {**(org.settings or {}), "payroll": block}
        flag_modified(org, "settings")
        self.db.commit()
        logger.info("payroll divisor set org=%s actor=%s from=%s", org_id, actor_id, month)
        return self.get_settings(org_id)

    def _divisor_at_locked(self, org_id: str, first: date, org: Organization) -> int:
        block = (org.settings or {}).get("payroll") or {}
        return self._divisor_in(self._divisor_rows(org_id), first, block.get("divisor", engine.DEFAULT_DIVISOR))

    # ------------------------------------------------------------- reading

    def _open_lessons(self, org_id: str, first: date, last: date) -> Optional[Dict[str, List[Dict[str, Any]]]]:
        """Unfinished lessons of the month per teacher - the very list of "Незакрытые уроки".  ``None`` when the check failed (Money-1 A6: a silent 0 let the owner save a sheet that had open lessons)."""
        from .service import AuthService  # lazy: service is heavy

        try:
            actions = AuthService(self.db).get_open_attendance_actions(
                org_id, actor_id=None, is_org_admin=True, since=first, until=last, include_closed=True      # R3 #2: one month, a closed one too (its sheet names what is left)
            )
        except Exception:
            logger.exception("Could not count open lessons for org %s", org_id)
            self.db.rollback()  # nothing else has been read yet
            return None
        out: Dict[str, List[Dict[str, Any]]] = {}
        low, high = first.isoformat(), last.isoformat()
        for action in actions:
            if action.teacherId and low <= action.lessonDate <= high:
                out.setdefault(action.teacherId, []).append({"lessonDate": action.lessonDate, "groupId": str(action.groupId), "groupName": action.groupName, "lessonId": action.lessonId, "kind": action.actionType,
                                                          "teacherId": str(action.teacherId)})           # whose lesson it is: the question of the save and the list of the month name it, the front opens the journal for him
        return out

    def _lesson_times(self, groups: Iterable[Group], first: date, last: date) -> Dict[Tuple[UUID, str, str], str]:
        """``{(group, date, lesson_id): "10:00–11:00"}`` from the schedule (overrides and one-off lessons included)."""
        from .service import AuthService  # lazy: service is heavy

        groups = list(groups)
        if not groups:
            return {}
        service = AuthService(self.db)
        preload = service._preload_schedule_data([g.id for g in groups], date_from=first, date_to=last)
        times: Dict[Tuple[UUID, str, str], str] = {}
        for group in groups:
            for occurrence in service._resolved_occurrences_for_group(
                group, date_from=first, date_to=last, preloaded=preload
            ):
                start, end = occurrence.get("startTime"), occurrence.get("endTime")
                if start and end:
                    times[(group.id, occurrence["occurrenceDate"], str(occurrence["id"]))] = f"{start}–{end}"
        return times

    def _collect(
        self,
        org_id: str,
        first: date,
        last: date,
        *,
        teacher_ids: Optional[Set[UUID]] = None,
        with_open: bool = False,
        group_books: Optional[Dict[UUID, pricing.GroupBook]] = None,
        type_rows: Optional[Dict[UUID, List[Tuple[date, str]]]] = None,
        override_books: Optional[Dict[UUID, "pricing.OverrideBook"]] = None,
        price_base: Optional[str] = None,
    ) -> MonthSeed:
        """Everything the month's calculation needs, in a fixed number of queries.

        1. (``with_open``) the unfinished lessons;
        2. the completed lessons of the month (their teacher snapshot, marks and roster snapshot);
        3. their groups; 4. the memberships (and students) of those groups;
        5. the excuses of the lessons that have an "excused" mark;
        6. what pays for every counted lesson - ``PaymentService.lesson_coverage``;
        7. the schedule of those groups (lesson times);
        8. the price history of those groups and memberships (two queries) - every lesson is priced in memory.

        ``group_books`` replaces the price history of some groups ("what if", see ``sheets_changed_by_group_price``); ``type_rows``
        the history of the lesson types of some groups (``sheets_changed_by_lesson_type``).

        LOGIC-A: the divisor is the one of the MONTH (F7); the price of a lesson is the price of the period / package that carries it
        (F1: what the student is charged - ``LessonCover.price``); the kind of lessons is the one of the DAY of the lesson (F14), so the
        line of a student splits in two when the group changed its type inside the month.
        """
        policy = centre_policy.CentrePolicy.of(self.db, org_id)              # ONE read of the rules of the centre serves the basis and the price base (the budget of queries of a month is as it was)
        basis = self.require_basis(org_id, first, policy=policy)         # B1 (Б3): THE door - a centre that has not chosen what it pays for has no payroll (``PayrollBasisRequired``, 409)
        divisor = self.divisor_at(org_id, first)
        base = price_base or self.price_base_at(org_id, first, policy)         # ALGO-64: read ONCE per calculation of the month (``price_base`` = the question of the preview «what if»)
        seed = MonthSeed(first, last, divisor, basis, base)
        held = basis == centre_policy.BASIS_HELD
        by_group = base == centre_policy.PRICE_BASE_GROUP
        found = self._open_lessons(org_id, first, last) if with_open else {}
        seed.open_unknown = found is None
        seed.open_items = {t: sorted(v, key=lambda x: (x["lessonDate"], x["groupId"])) for t, v in (found or {}).items()}
        if with_open:
            seed.unconfirmed = unconfirmed_cancellations(self.db, org_id, first, last)
        open_by_teacher = {t: len(v) for t, v in (found or {}).items()}
        if teacher_ids is not None:
            open_by_teacher = {t: n for t, n in open_by_teacher.items() if t in {str(i) for i in teacher_ids}}

        query = self.db.query(
            GroupAttendance.id,
            GroupAttendance.group_id,
            GroupAttendance.lesson_date,
            GroupAttendance.lesson_id,
            GroupAttendance.records,
            GroupAttendance.roster_snapshot,
            GroupAttendance.teacher_id,
        ).filter(
            GroupAttendance.org_id == org_id,
            GroupAttendance.status == "completed",
            GroupAttendance.lesson_date >= first.isoformat(),
            GroupAttendance.lesson_date <= last.isoformat(),
        )
        if teacher_ids is not None:
            if not teacher_ids:
                return seed
            query = query.filter(GroupAttendance.teacher_id.in_(teacher_ids))
        rows = query.all()

        by_pair: Dict[Tuple[UUID, UUID], List[_Lesson]] = {}
        for row in rows:
            if row.teacher_id is None:
                seed.lessons_without_teacher += 1
                continue
            try:
                day = date.fromisoformat(row.lesson_date)
            except (TypeError, ValueError):
                logger.warning("Skipping lesson %s with malformed date", row.id)
                continue
            roster = None
            if isinstance(row.roster_snapshot, list):
                roster = {
                    str(item.get("student_id"))
                    for item in row.roster_snapshot
                    if isinstance(item, dict) and item.get("student_id")
                }
            records = row.records if isinstance(row.records, dict) else {}
            by_pair.setdefault((row.teacher_id, row.group_id), []).append(
                _Lesson(row.id, day, row.lesson_id or "", records, roster)
            )
            teacher = seed.teachers.setdefault(row.teacher_id, TeacherSeed(row.teacher_id))
            teacher.lessons_count += 1
        if not by_pair:
            for tid, count in open_by_teacher.items():
                self._open_into(seed, tid, count)
            return seed

        group_ids = {gid for _, gid in by_pair}
        groups = {
            g.id: g
            for g in self.db.query(Group).filter(Group.org_id == org_id, Group.id.in_(group_ids)).all()
        }
        wanted_students: Set[str] = set()
        for lessons in by_pair.values():
            for lesson in lessons:
                wanted_students |= lesson.roster if lesson.roster is not None else set(lesson.records)
        student_uuids = []
        for sid in wanted_students:
            try:
                student_uuids.append(UUID(sid))
            except ValueError:
                continue
        memberships: Dict[Tuple[UUID, str], Tuple[StudentGroup, Student]] = {}
        if student_uuids:
            for membership, student in (
                self.db.query(StudentGroup, Student)
                .join(Student, Student.id == StudentGroup.student_id)
                .filter(
                    Student.org_id == org_id,
                    StudentGroup.group_id.in_(group_ids),
                    StudentGroup.student_id.in_(student_uuids),
                )
                .all()
            ):
                memberships[(membership.group_id, str(membership.student_id))] = (membership, student)

        excused_lessons = {
            lesson.attendance_id
            for lessons in by_pair.values()
            for lesson in lessons
            if any(mark == "excused" for mark in lesson.records.values())
        }
        # #154: what an additional lesson / a make-up is, per lesson: the state of the TEACHER's money (``undecided`` / ``no_pay``) overrides the cover of the students
        meta = {(r.group_id, r.id): (r.purpose, r.money) for r in self.db.query(
            GroupScheduleOneOffLesson.group_id, GroupScheduleOneOffLesson.id, GroupScheduleOneOffLesson.purpose, GroupScheduleOneOffLesson.money).filter(
            GroupScheduleOneOffLesson.org_id == org_id, GroupScheduleOneOffLesson.group_id.in_(group_ids),
            GroupScheduleOneOffLesson.id.in_({lesson.lesson_id for lessons in by_pair.values() for lesson in lessons})).all()}
        series = self._series_decisions(org_id, group_ids)       # LEDGER-FREEZE В3: what the centre decided about the weekly series of these groups (the pair «student - lesson» of a new series follows it)
        pay_block: Dict[UUID, str] = {}
        for (_teacher, gid), lessons in by_pair.items():
            for lesson in lessons:
                state = pay_state_of(meta.get((gid, lesson.lesson_id)))
                if state is not None:
                    pay_block[lesson.attendance_id] = state
        excuse_status: Dict[Tuple[UUID, str], str] = {}
        if excused_lessons:
            for attendance_id, student_id, status in (
                self.db.query(AttendanceExcuse.attendance_id, AttendanceExcuse.student_id, AttendanceExcuse.status)
                .filter(AttendanceExcuse.org_id == org_id, AttendanceExcuse.attendance_id.in_(excused_lessons))
                .all()
            ):
                excuse_status[(attendance_id, str(student_id))] = status

        coverage = PaymentService(self.db).lesson_coverage(
            org_id, [membership.id for membership, _ in memberships.values()], first, last
        )
        books = pricing.load_books(self.db, group_ids, [membership.id for membership, _ in memberships.values()])
        if group_books:
            books = books.with_group_books(group_books)
        if override_books:
            books = books.with_override_books(override_books)
        times = self._lesson_times([groups[gid] for gid in group_ids if gid in groups], first, last)
        types = lesson_types.load_book(self.db, groups.values())
        for gid, rows_ in (type_rows or {}).items():
            types = types.with_group(gid, rows_)

        for (teacher_id, group_id), lessons in by_pair.items():
            group = groups.get(group_id)
            if group is None:
                continue
            lessons.sort(key=lambda lesson: (lesson.day, lesson.lesson_id))
            teacher = seed.teachers[teacher_id]
            series_wait = self._series_waiting(lessons, group_id, memberships, coverage, excuse_status, series)
            teacher.series_waiting += len(series_wait)
            teacher.undecided_lessons += sum(1 for lesson in lessons if pay_block.get(lesson.attendance_id) == engine.UNDECIDED or lesson.attendance_id in series_wait)
            month_types = {types.type_at(group.id, lesson.day) for lesson in lessons}
            split = len(month_types) > 1
            for month_type in month_types:
                teacher.groups_by_type.setdefault(month_type, set()).add(str(group.id))
            slots = sorted(
                {times[(group.id, lesson.day.isoformat(), lesson.lesson_id)]
                 for lesson in lessons if (group.id, lesson.day.isoformat(), lesson.lesson_id) in times}
            )
            lesson_time = ", ".join(slots[:3]) + (", …" if len(slots) > 3 else "") if slots else None
            teacher.held.extend(
                HeldLesson(group.id, group.name, lesson.day, lesson.lesson_id, types.type_at(group.id, lesson.day), lesson.records, lesson.roster,
                           times.get((group.id, lesson.day.isoformat(), lesson.lesson_id)), pay_block.get(lesson.attendance_id) or (engine.UNDECIDED if lesson.attendance_id in series_wait else None))
                for lesson in lessons)

            students: Set[str] = set()
            for lesson in lessons:
                students |= lesson.roster if lesson.roster is not None else set(lesson.records)
            for sid in students:
                found = memberships.get((group_id, sid))
                if found is None:
                    continue  # a student that no longer exists: there is nobody to take a fee from
                membership, student = found
                marks: List[engine.Mark] = []
                mark_type: List[str] = []
                pending_by_type: Dict[str, int] = {}
                pending = 0
                for lesson in lessons:
                    in_roster = sid in (lesson.roster if lesson.roster is not None else lesson.records)
                    mark = lesson.records.get(sid)
                    excuse = excuse_status.get((lesson.attendance_id, sid)) if mark == "excused" else None
                    blocked = pay_block.get(lesson.attendance_id)
                    if blocked is not None and in_roster and ps.lesson_counts(mark=mark, excuse_status=excuse):
                        marks.append(engine.Mark(lesson.day, lesson.lesson_id, blocked))       # #154: the student WAS there; the teacher's money of this lesson is «не решено» / «без оплаты»
                        mark_type.append(types.type_at(group.id, lesson.day))
                        continue
                    cover = coverage.get((membership.id, lesson.day, lesson.lesson_id))
                    if cover is not None and cover.outside and in_roster and ps.lesson_counts(mark=mark, excuse_status=excuse):
                        series_state = self._series_pay_state(series, group_id, cover.series)      # LEDGER-FREEZE В3: the lesson of a slot outside the composition of the student's period (``bl.outside_composition``) - the decision of its series decides the money of the teacher for THIS pair
                        if series_state is not None:
                            pair_key = (group_id, lesson.day, lesson.lesson_id)
                            if series_state == engine.UNDECIDED:
                                teacher.series_pairs[pair_key] = teacher.series_pairs.get(pair_key, 0) + 1
                            else:
                                teacher.series_none.add(pair_key)
                            marks.append(engine.Mark(lesson.day, lesson.lesson_id, series_state))      # «ждёт» (UNDECIDED) / «не платим» (NO_PAY); «включить» falls through: an ordinary held lesson
                            mark_type.append(types.type_at(group.id, lesson.day))
                            continue
                    if cover is None:  # the payments module does not count this lesson for the student
                        state = (
                            engine.EXCUSED_CONFIRMED
                            if in_roster and mark == "excused" and excuse == "confirmed"
                            else engine.NOT_IN_GROUP
                        )
                        marks.append(engine.Mark(lesson.day, lesson.lesson_id, state))
                        mark_type.append(types.type_at(group.id, lesson.day))
                        continue
                    # a package lesson: the size of the package; an unpaid one of a package student: the
                    # size of his latest package; a calendar lesson (and the rest): the centre's divisor
                    lesson_divisor = cover.package_size if cover.package_size else divisor
                    if excuse == "pending":
                        pending += 1
                        pending_by_type[types.type_at(group.id, lesson.day)] = pending_by_type.get(types.type_at(group.id, lesson.day), 0) + 1
                    paid_here = cover.paid or (by_group and cover.price is not None and cover.price.amount == 0)      # ALGO-64 С3: a free student (the price 0 of HIS period) owes nothing - his lesson is covered; asked of the price of the STUDENT, not of the base
                    if not centre_policy.lesson_counts(basis, paid_here):          # B4 / Б9.4 (the one rule): «за все проведённые уроки» does not divide the lessons into paid and not paid: the lesson of a student who did not pay counts like any other
                        state = engine.UNPAID
                    elif excuse == "pending":
                        state = engine.EXCUSED_PENDING
                    else:
                        state = engine.COUNTED
                    # F1: the base is the price of the PERIOD (package) that carries the lesson - what the student is charged;
                    # a lesson before the first charged day (accounting start / "paid until" / transfer day) has the price of its day
                    student_price, group_missing = None, False
                    if cover.price is not None:
                        price_amount, price_source = cover.price.amount, cover.price.source
                        price_amount, student_price, group_missing = self._pay_price(books, group.id, cover.price, base, cover.span or (lesson.day, None))
                    elif cover.cover_source == "before_start" or (held and cover.price is None):       # B4 / Б9.2: no price of a period (an account without a segment for the day) - the price of the day, PAID OR NOT (the sum of ``held`` does not depend on a payment), as for a lesson before the accounting
                        day_price = books.price(membership.id, membership.group_id, lesson.day)
                        price_amount, price_source = day_price.amount, "day"
                        price_amount, student_price, group_missing = self._pay_price(books, group.id, day_price, base, (lesson.day, None))
                    else:
                        price_amount, price_source = None, "none"
                    if by_group:
                        price_source = self._based_source(price_source, group_missing)
                        student_price = student_price if student_price != price_amount else None       # the mark says what the student pays only when that is another number
                    else:
                        student_price = None
                    cover_label = None if held else "unpaid" if not paid_here else (          # B4: the mark of the cover is about payments: «за все проведённые уроки» has none
                        cover.cover_source if cover.cover_source in ("money", "writeoff", "before_start") else "money")
                    marks.append(
                        engine.Mark(
                            lesson.day, lesson.lesson_id, state, lesson_divisor, price_amount, True, price_source, cover_label, student_price, group_missing
                        )
                    )
                    mark_type.append(types.type_at(group.id, lesson.day))
                by_type: Dict[str, List[engine.Mark]] = {}
                for mark_item, kind in zip(marks, mark_type):
                    by_type.setdefault(kind, []).append(mark_item)
                kinds = sorted(by_type, key=engine.LESSON_TYPES.index)
                if split:  # a type in which the student has no lesson at all gives no line (he was not in the group then)
                    real = [k for k in kinds if any(m.state != engine.NOT_IN_GROUP for m in by_type[k])]
                    kinds = real or kinds[:1]
                for kind in kinds:
                    kind_marks = by_type[kind]
                    # the price of the line on its reference day: the last lesson that carries money, else the price of the last day
                    money_marks = [m for m in kind_marks if m.carries_money and m.priced]
                    if money_marks:
                        last_money = max(money_marks, key=lambda m: (m.day, m.lesson_id))
                        ref_amount, ref_source = last_money.price, last_money.price_source
                        if ref_source == "day":   # a lesson before the accounting: the line still says whose price it was (group / exception)
                            ref_source = books.price(membership.id, membership.group_id, last_money.day).source
                            if by_group:
                                ref_source = self._based_source(ref_source, last_money.group_missing)
                    else:
                        reference = books.price(membership.id, membership.group_id, kind_marks[-1].day)
                        ref_amount, _, ref_missing = self._pay_price(books, group.id, reference, base, (kind_marks[-1].day, None))
                        ref_source = self._based_source(reference.source, ref_missing) if by_group else reference.source
                    teacher.lines.append(
                        LineSeed(
                            identity={
                                "line_key": f"{membership.id}:{kind}" if split else str(membership.id),
                                "membership_id": str(membership.id),
                                "student_id": str(student.id),
                                "student_name": person_name(student.last_name, student.first_name) or "—",
                                "display_id": student.display_id,
                                "group_id": str(group.id),
                                "group_name": group.name,
                                "lesson_type": kind,
                                "lesson_time": lesson_time,
                            },
                            marks=kind_marks,
                            source_fee=ref_amount,
                            pending_excused=pending_by_type.get(kind, 0),
                            price_source=ref_source,
                        )
                    )

        for tid, teacher in seed.teachers.items():
            for held_lesson in teacher.held:
                held_key = (held_lesson.group_id, held_lesson.day, held_lesson.lesson_id)
                held_lesson.pay_series, held_lesson.series_none = held_key in teacher.series_pairs, held_key in teacher.series_none
            teacher.lines.sort(
                key=lambda line: (
                    line.identity["group_name"].casefold(),
                    line.identity["group_id"],
                    line.identity["student_name"].casefold(),
                    line.identity["membership_id"],
                    line.identity["lesson_type"],
                )
            )
            teacher.fingerprint = fingerprint_of(first, tid, teacher.lines)
        for tid, count in open_by_teacher.items():
            self._open_into(seed, tid, count)
        return seed

    @staticmethod
    def _pay_price(books: "pricing.PriceBooks", group_id: UUID, price: Any, base: str, span: Tuple[date, Optional[date]]) -> Tuple[Optional[int], Optional[int], bool]:
        """ALGO-64: ``engine.pay_price`` with the price of the GROUP for ``span`` (the period of the lesson; the lesson's own day when it has no period) read only when the price object has none."""
        group_price = None
        if base == centre_policy.PRICE_BASE_GROUP and price is not None and price.group_amount is None:
            group_price = books.first_group_price(group_id, span[0], span[1])
        return engine.pay_price(price, base, group_price)

    @staticmethod
    def _based_source(source: Optional[str], group_missing: bool) -> Optional[str]:
        """ALGO-64: in a month paid from the price of the GROUP the line does not say «индивидуальная»: the price it was calculated from is the group's (the price of the student only when the group has none - then the old source stays)."""
        return "group" if source == "override" and not group_missing else source

    def _series_decisions(self, org_id: str, group_ids: Iterable[UUID]) -> Dict[Tuple[UUID, str], str]:
        """LEDGER-FREEZE В3: ``{(group id, slot id): the decision of the payroll}`` (``include`` / ``none`` / ``wait``) of the weekly slots of the groups - ONE query."""
        from src.models.auth import LessonSeriesDecision

        wanted = list(group_ids)
        if not wanted:
            return {}
        return {(g, lid): payroll for g, lid, payroll in self.db.query(LessonSeriesDecision.group_id, LessonSeriesDecision.lesson_id, LessonSeriesDecision.payroll).filter(
            LessonSeriesDecision.org_id == org_id, LessonSeriesDecision.group_id.in_(wanted))}

    @staticmethod
    def _series_pay_state(series: Dict[Tuple[UUID, str], str], group_id: UUID, slot: Optional[str]) -> Optional[str]:
        """LEDGER-FREEZE В3: the state of the teacher's money of a pair «student - lesson» of a NEW series: ``include`` - ``None`` (an ordinary held lesson); ``none`` - ``NO_PAY``; ``wait`` (and a slot that has no decision at all:
        nobody has decided) - ``UNDECIDED``.  The same states as an additional lesson of the owner's decision (``pay_state_of``)."""
        decided = series.get((group_id, slot or ""), "wait")
        return None if decided == "include" else engine.NO_PAY if decided == "none" else engine.UNDECIDED

    @classmethod
    def _series_waiting(cls, lessons: List["_Lesson"], group_id: UUID, memberships: Dict[Tuple[UUID, str], Tuple[Any, Any]], coverage: Dict[Any, Any], excuse_status: Dict[Tuple[UUID, str], str],
                        series: Dict[Tuple[UUID, str], str]) -> Set[UUID]:
        """LEDGER-FREEZE А1.7 / В3: the held lessons that have a student for whom the lesson is OUTSIDE the composition of his period (``LessonCover.outside``), who was counted at it, and whose series is still WAITING for the decision
        of the payroll - their teacher's money waits.  The state itself is put on the student's mark, not on the lesson: the other students of the lesson are paid as usual."""
        waiting: Set[UUID] = set()
        for lesson in lessons:
            roster = lesson.roster if lesson.roster is not None else set(lesson.records)
            for sid in roster:
                found = memberships.get((group_id, sid))
                cover = coverage.get((found[0].id, lesson.day, lesson.lesson_id)) if found is not None else None
                mark = lesson.records.get(sid)
                excuse = excuse_status.get((lesson.attendance_id, sid)) if mark == "excused" else None
                if cover is not None and cover.outside and ps.lesson_counts(mark=mark, excuse_status=excuse) and cls._series_pay_state(series, group_id, cover.series) == engine.UNDECIDED:
                    waiting.add(lesson.attendance_id)
                    break
        return waiting

    @staticmethod
    def _open_into(seed: MonthSeed, teacher_id: str, count: int) -> None:
        try:
            tid = UUID(teacher_id)
        except ValueError:
            return
        teacher = seed.teachers.setdefault(tid, TeacherSeed(tid))
        if not teacher.fingerprint:
            teacher.fingerprint = fingerprint_of(seed.first, tid, [])
        teacher.open_lessons = count

    def _names(self, ids: Iterable[Optional[UUID]]) -> Dict[UUID, Optional[str]]:
        wanted = {i for i in ids if i}
        if not wanted:
            return {}
        users = self.db.query(User).filter(User.id.in_(wanted)).all()
        from .ops_rules import name_parts

        cache = self.__dict__.setdefault("_parts_cache", {})
        cache.update({u.id: name_parts(u) for u in users})              # Money-1 Н7: the parts of the same people, from the same query (no query per sheet)
        return {u.id: staff_name(u.first_name, u.last_name) for u in users}

    def _name_parts(self, ids: Iterable[Optional[UUID]]) -> Dict[UUID, Dict[str, Optional[str]]]:
        """Money-1 Н7: ``{user: {"first_name", "last_name"}}`` - the same people as ``_names``, the parts apart."""
        from .ops_rules import name_parts

        wanted = {i for i in ids if i}
        cache = self.__dict__.setdefault("_parts_cache", {})
        missing = wanted - set(cache)
        if missing:
            cache.update({u.id: name_parts(u) for u in self.db.query(User).filter(User.id.in_(missing)).all()})
        return {i: cache[i] for i in wanted if i in cache}

    def _suggested(self, org_id: str, teacher_ids: Iterable[UUID]) -> Dict[Tuple[UUID, str], str]:
        """Percent per (teacher, kind of lessons) from the most recently saved sheet that has the kind."""
        ids = list(set(teacher_ids))
        if not ids:
            return {}
        out: Dict[Tuple[UUID, str], str] = {}
        for teacher_id, inputs in (
            self.db.query(PayrollSheet.teacher_id, PayrollSheet.percent_inputs)
            .filter(PayrollSheet.org_id == org_id, PayrollSheet.teacher_id.in_(ids))
            .order_by(PayrollSheet.updated_at.desc(), PayrollSheet.period_month.desc())
            .all()
        ):
            for lesson_type, value in (inputs or {}).items():
                if (teacher_id, lesson_type) not in out:
                    try:
                        out[(teacher_id, lesson_type)] = engine.format_percent(engine.parse_percent(value))
                    except engine.PercentError:
                        continue
        return out

    def require_teacher(self, org_id: str, teacher_id: UUID) -> User:
        """The ONE «teacher of this centre» check of the payroll routes: any other id (another centre's too) is a 404."""
        user = (
            self.db.query(User)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .filter(OrganizationMember.org_id == org_id, User.id == teacher_id)
            .first()
        )
        if user is None:
            raise PayrollNotFound("Преподаватель не найден")
        return user

    # ------------------------------------------------------------- building

    @staticmethod
    def _missing_percents(teacher: TeacherSeed, percents: Dict[str, Decimal]) -> List[str]:
        return [t for t in engine.LESSON_TYPES if t in teacher.groups_by_type and t not in percents]

    @staticmethod
    def _rate_required(missing: List[Dict[str, Any]]) -> PercentRequired:
        return PercentRequired(RATE_REQUIRED, missing=missing)

    @staticmethod
    def _has_manual_fee(lines: Optional[List[Dict[str, Any]]]) -> bool:
        """A line of the sheet carries a manual price (an old sheet): a recalculation would drop it (UX-2), so the sheet
        is "changed" - the same answer in the overview, the list, the sheet and the diff.  A JSON check, nothing is rendered."""
        return any(isinstance(line, dict) and line.get("fee_overridden") for line in lines or ())

    def _stale_by_rates(self, saved: Dict[str, str], book: payroll_rates.RateBook, teacher_id: UUID, first: date) -> bool:
        """The rate in force for the sheet's month is not the percent the sheet was calculated with."""
        return bool(saved) and bool(payroll_rates.rate_changes(saved, book.percents_at(teacher_id, first)))

    def _render(
        self,
        teacher: TeacherSeed,
        percents: Dict[str, Decimal],
        changes: Dict[str, _Change],
        divisor: int,
    ) -> List[Dict[str, Any]]:
        lines = []
        for seed in teacher.lines:
            change = changes.get(seed.identity["line_key"]) or changes.get(seed.identity["membership_id"]) or _Change()      # m12: the line first, then the membership
            lines.append(
                engine.compute_line(
                    seed.identity,
                    seed.marks,
                    source_fee=seed.source_fee,
                    fee_override=change.fee,
                    include_unpaid=change.include_unpaid,
                    percent=percents.get(seed.identity["lesson_type"]),
                    pending_excused=seed.pending_excused,
                    default_divisor=divisor,
                    price_source=seed.price_source,
                )
            )
        return lines

    @staticmethod
    def _percent_inputs(lines: List[Dict[str, Any]], percents: Dict[str, Decimal]) -> Dict[str, str]:
        """The percents the sheet used: one per kind of lessons that has a line."""
        present = {line["lesson_type"] for line in lines}
        return {t: engine.format_percent(percents[t]) for t in engine.LESSON_TYPES if t in present and t in percents}

    def _out(
        self,
        *,
        sheet: Optional[PayrollSheet],
        first: date,
        last: date,
        teacher_id: UUID,
        names: Dict[UUID, Optional[str]],
        lines: List[Dict[str, Any]],
        percent_inputs: Dict[str, str],
        divisor_default: int,
        revision: Optional[int],
        fingerprint: str,
        stale: Optional[bool],
        pay_basis: str,
        price_base: str = centre_policy.PRICE_BASE_STUDENT,
        note: Optional[str] = None,
        open_lessons: Optional[int] = None,
        payout: Optional[PayoutState] = None,
        open_lesson_items: Optional[List[Dict[str, Any]]] = None,
        unconfirmed_items: Optional[List[Dict[str, Any]]] = None,
    ) -> SheetOut:
        counters = engine.sheet_counters(lines)
        return SheetOut(
            pay_basis=pay_basis,
            pay_basis_words=basis_words(pay_basis),
            price_base=price_base,
            price_base_words=price_base_words(price_base),
            pay_header_words=header_words(pay_basis, price_base),
            price_header_hint=PRICE_HEADER_HINT_GROUP if price_base == centre_policy.PRICE_BASE_GROUP else PRICE_HEADER_HINT_STUDENT,
            id=str(sheet.id) if sheet is not None else None,
            saved=sheet is not None,
            month=month_label(first),
            period_start=first.isoformat(),
            period_end=last.isoformat(),
            month_open=ps.business_today() <= last,
            teacher_id=str(teacher_id),
            teacher_name=names.get(teacher_id),
            **{f"teacher_{k}": v for k, v in self._name_parts([teacher_id]).get(teacher_id, {}).items()},
            revision=revision,
            percents=percent_inputs,
            divisor_default=divisor_default,
            lines=[LineOut(**{**line, "line_key": line.get("line_key") or line["membership_id"], "price_student_text": price_student_text(line, price_base),
                              "group_price_missing": price_student_text(line, price_base) == PRICE_GROUP_MISSING_TEXT}) for line in lines],
            groups=[GroupBlockOut(**block) for block in engine.group_blocks(lines)],
            total_amount=counters["total_amount"],
            counted_total=counters["counted"],
            unpaid_total=counters["unpaid"],
            pending_excused_total=counters["pending_excused"],
            written_off_total=counters["written_off"],
            undecided_total=counters["undecided"],
            payout=payout,
            warnings=SheetWarnings(
                open_lessons=open_lessons,
                open_lesson_items=open_lesson_items or [],
                unconfirmed_cancellations=len(unconfirmed_items or []),
                unconfirmed_items=unconfirmed_items or [],
                pending_excused=counters["pending_excused"],
                no_fee=counters["no_fee"],
                unpaid=counters["unpaid"],
                unpaid_students=counters["unpaid_students"],
            ),
            source_fingerprint=fingerprint,
            stale=stale,
            note=note,
            created_by_name=names.get(sheet.created_by) if sheet is not None else None,
            created_at=_iso(sheet.created_at) if sheet is not None else None,
            updated_by_name=names.get(sheet.updated_by) if sheet is not None else None,
            updated_at=_iso(sheet.updated_at) if sheet is not None else None,
        )

    def _notes(self, sheets: Iterable[PayrollSheet]) -> Dict[UUID, Optional[str]]:
        """The note of the current revision of each sheet, in ONE query."""
        wanted = [(s.id, s.revision) for s in sheets]
        if not wanted:
            return {}
        return {
            sheet_id: note
            for sheet_id, note in self.db.query(PayrollSheetRevision.sheet_id, PayrollSheetRevision.change_note).filter(
                tuple_(PayrollSheetRevision.sheet_id, PayrollSheetRevision.revision).in_(wanted)
            )
        }

    def _saved_out(
        self,
        sheet: PayrollSheet,
        *,
        stale: Optional[bool],
        names: Optional[Dict[UUID, Optional[str]]] = None,
        notes: Optional[Dict[UUID, Optional[str]]] = None,
        payout: Optional[PayoutState] = None,
    ) -> SheetOut:
        first = sheet.period_month
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
        names = names or self._names([sheet.teacher_id, sheet.created_by, sheet.updated_by])
        note = (notes if notes is not None else self._notes([sheet])).get(sheet.id)
        return self._out(
            sheet=sheet,
            first=first,
            last=last,
            teacher_id=sheet.teacher_id,
            names=names,
            lines=list(sheet.lines or []),
            percent_inputs=dict(sheet.percent_inputs or {}),
            divisor_default=sheet.divisor_default,
            revision=sheet.revision,
            fingerprint=sheet.source_fingerprint,
            stale=stale,
            pay_basis=sheet.basis or centre_policy.BASIS_PAID,
            price_base=sheet.price_base or centre_policy.PRICE_BASE_STUDENT,
            note=note,
            payout=payout,
        )

    def _fresh_total(self, org_id: str, sheet: PayrollSheet, seed: Optional[MonthSeed] = None, book=None) -> Optional[int]:
        """What the sheet would total if it were recalculated now (rates of its month, the ticks of its last revision); ``None`` when it
        cannot be (a rate is missing, a line carries a manual price of an old sheet) - the target is then the saved total."""
        if self._has_manual_fee(sheet.lines):
            return None
        first = sheet.period_month
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
        seed = seed or self._collect(org_id, first, last, teacher_ids={sheet.teacher_id})
        teacher = seed.teachers.get(sheet.teacher_id) or TeacherSeed(sheet.teacher_id, fingerprint=fingerprint_of(first, sheet.teacher_id, []))
        book = book or payroll_rates.load_book(self.db, org_id, [sheet.teacher_id])
        percents = book.percents_at(sheet.teacher_id, first)
        if self._missing_percents(teacher, percents):
            return None
        return engine.sheet_total(self._render(teacher, percents, self._carried_changes(sheet), seed.divisor))

    def fresh_month(self, org_id: str, first: date, teacher_id: UUID, sheet: Optional[PayrollSheet] = None) -> Tuple[Optional[MonthSeed], Optional[List[Dict[str, Any]]]]:
        """``(seed, lines)`` of the fresh calculation of a teacher's month, the owner's way - the saved sheet's ticks («начислить») are carried (``_carried_changes``).  ``lines`` is ``None`` when a rate is missing or a manual
        price of an old sheet stands (the saved total stands; the seed is ``None`` too for the manual price, which needs no collecting).  ONE ``_collect``: the seed is what the callers need besides the lines (the held lessons, the open ones)."""
        if sheet is not None and self._has_manual_fee(sheet.lines):
            return None, None
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
        seed = self._collect(org_id, first, last, teacher_ids={teacher_id})
        teacher = seed.teachers.get(teacher_id)
        if teacher is None and sheet is None:
            return seed, []
        teacher = teacher or TeacherSeed(teacher_id, fingerprint=fingerprint_of(first, teacher_id, []))
        percents = payroll_rates.load_book(self.db, org_id, [teacher_id]).percents_at(teacher_id, first)
        if self._missing_percents(teacher, percents):
            return seed, None
        return seed, self._render(teacher, percents, self._carried_changes(sheet), seed.divisor)

    def fresh_lines(self, org_id: str, first: date, teacher_id: UUID, sheet: Optional[PayrollSheet] = None) -> Optional[List[Dict[str, Any]]]:
        """Money-1 R3 (Д1): the LINES of the fresh calculation of a teacher's month (``fresh_month`` without the seed) - a rate that is missing or a manual price of an old sheet gives ``None``.
        The one calculation behind «Моя зарплата» and the sheet of the owner (LESSONS 104)."""
        return self.fresh_month(org_id, first, teacher_id, sheet)[1]

    def fresh_month_total(self, org_id: str, first: date, teacher_id: UUID) -> Optional[int]:
        """The total of the month of a teacher as the screen computes it NOW, saved sheet or not (R3 #19: the ONE formula the estimates and the sheet share).  ``None``: a rate is missing."""
        sheet = self.db.query(PayrollSheet).filter(PayrollSheet.org_id == org_id, PayrollSheet.teacher_id == teacher_id, PayrollSheet.period_month == first).first()
        if sheet is not None:
            return self._fresh_total(org_id, sheet)
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
        seed = self._collect(org_id, first, last, teacher_ids={teacher_id})
        teacher = seed.teachers.get(teacher_id)
        if teacher is None:
            return 0
        percents = payroll_rates.load_book(self.db, org_id, [teacher_id]).percents_at(teacher_id, first)
        if self._missing_percents(teacher, percents):
            return None
        return engine.sheet_total(self._render(teacher, percents, {}, seed.divisor))

    def payout_state(self, org_id: str, sheet: PayrollSheet, seed: Optional[MonthSeed] = None, book=None) -> PayoutState:
        return PayrollPayoutService(self.db).state_for(org_id, sheet, self._fresh_total(org_id, sheet, seed, book))

    # ---------------------------------------------------------------- month

    @staticmethod
    def _has_month_work(teacher: Optional[TeacherSeed]) -> bool:
        """The teacher has a lesson (held or unfinished) in the month: something to calculate."""
        return teacher is not None and bool(teacher.lines or teacher.lessons_count or teacher.open_lessons)

    def month_overview(self, org_id: str, month: str) -> MonthOverview:
        from . import lesson_remarks  # lazy: that module imports this one

        first, last = parse_month(month)
        seed = self._collect(org_id, first, last, with_open=True)
        sheets = {
            s.teacher_id: s
            for s in self.db.query(
                PayrollSheet.id,
                PayrollSheet.teacher_id,
                PayrollSheet.revision,
                PayrollSheet.total_amount,
                PayrollSheet.source_fingerprint,
                PayrollSheet.percent_inputs,
                PayrollSheet.updated_at,
                PayrollSheet.lines,                      # m8: the carried ticks come from this row, no ``db.get`` per sheet
                PayrollSheet.lines.contains([{"fee_overridden": True}]).label("manual_fee"),
            ).filter(PayrollSheet.org_id == org_id, PayrollSheet.period_month == first)
        }
        payout_service = PayrollPayoutService(self.db)
        payouts = payout_service.payouts_of(org_id, month=first)
        teacher_ids = set(seed.teachers) | set(sheets)
        # Money-1 V7: a teacher with no lessons and no sheet in the month may still have an ADVANCE from the earlier months (paid forward, then the teacher was removed or just taught nothing):
        # he is listed with ``advance_only`` - the owner must see money that is owed back / carried on.
        window = date(first.year - ADVANCE_LOOKBACK_YEARS, first.month, 1)       # R3 К10: the history of two years, not the whole life of the centre (an advance older than that is a matter of the owner, not of the list)
        earlier = {r[0] for r in self.db.query(PayrollSheet.teacher_id).filter(PayrollSheet.org_id == org_id, PayrollSheet.period_month < first, PayrollSheet.period_month >= window).distinct().all()}
        earlier |= {r[0] for r in self.db.query(PayrollPayout.teacher_id).filter(PayrollPayout.org_id == org_id, PayrollPayout.period_month < first, PayrollPayout.period_month >= window).distinct().all()}
        carry_ids = set(sheets) | set(seed.teachers) | (earlier - teacher_ids)
        carries = payout_service.carry_ins(org_id, list(carry_ids), first)       # R3 3: the advance of the earlier months, one pair of queries for the month
        advance_only = {tid for tid in earlier - teacher_ids if carries.get(tid, 0) > 0}
        remarks = lesson_remarks.open_counts(self.db, org_id, first)       # TEACHER-PAYROLL step 2: the authors of the OPEN remarks of the month are listed (even with no lesson and no sheet) - ONE aggregate
        teacher_ids = teacher_ids | advance_only | set(remarks)
        active = {r[0] for r in self.db.query(OrganizationMember.user_id).filter(OrganizationMember.org_id == org_id, OrganizationMember.user_id.in_(teacher_ids),
                                                                                OrganizationMember.is_active.is_(True)).all()} if teacher_ids else set()
        names = self._names(teacher_ids)
        parts = self._name_parts(teacher_ids)
        suggestions = self._suggested(org_id, teacher_ids)
        book = payroll_rates.load_book(self.db, org_id, teacher_ids)
        out: List[MonthTeacher] = []
        for tid in teacher_ids:
            teacher = seed.teachers.get(tid)
            sheet = sheets.get(tid)
            if tid in advance_only:
                out.append(MonthTeacher(teacher_id=str(tid), teacher_name=names.get(tid), **{f"teacher_{k}": v for k, v in parts.get(tid, {}).items()}, advance_only=True, carry_in=carries.get(tid, 0), member_active=tid in active,
                                        open_remarks=remarks.get(tid, 0)))
                continue
            # a teacher with unfinished lessons only is listed too: the owner must see what blocks the month
            if (teacher is None or not (teacher.lessons_count or teacher.open_lessons)) and sheet is None and tid not in remarks:
                continue
            counters = engine.sheet_counters(self._render(teacher, {}, {}, seed.divisor)) if teacher else None
            types = (
                {t: len(ids) for t, ids in teacher.groups_by_type.items()}
                if teacher and teacher.groups_by_type
                else {t: 0 for t in ((sheet.percent_inputs or {}) if sheet else {})}
            )
            fresh = teacher.fingerprint if teacher and teacher.fingerprint else fingerprint_of(first, tid, [])
            in_force = book.percents_at(tid, first)
            payout = None
            if sheet is not None:
                fresh_total = None
                if not sheet.manual_fee:
                    t_seed = teacher or TeacherSeed(tid, fingerprint=fresh)
                    if not self._missing_percents(t_seed, in_force):
                        fresh_total = engine.sheet_total(self._render(t_seed, in_force, self._carried_changes(sheet), seed.divisor))
                payout = payout_service.state_in_month(org_id, tid, first, saved_total=int(sheet.total_amount), fresh_total=fresh_total, items=payouts.get((tid, first), []),
                                                       carry_in=carries.get(tid, 0))       # D-2: the SAME function as the payout block of the sheet (the open month by the fresh total)
            out.append(
                MonthTeacher(
                    teacher_id=str(tid),
                    teacher_name=names.get(tid),
                    **{f"teacher_{k}": v for k, v in parts.get(tid, {}).items()},
                    lessons_count=teacher.lessons_count if teacher else 0,
                    undecided_lessons=teacher.undecided_lessons if teacher else 0,
                    lesson_types=[
                        LessonTypeSuggestion(
                            lesson_type=t,
                            groups=types[t],
                            suggested_percent=suggestions.get((tid, t)),
                        )
                        for t in engine.LESSON_TYPES
                        if t in types
                    ],
                    rates={t: engine.format_percent(in_force[t]) for t in engine.LESSON_TYPES if t in types and t in in_force},
                    missing_rates=[t for t in engine.LESSON_TYPES if t in types and t not in in_force],
                    sheet=(
                        MonthSheetRef(
                            id=str(sheet.id),
                            revision=sheet.revision,
                            total_amount=sheet.total_amount,
                            stale=sheet.source_fingerprint != fresh
                            or bool(sheet.manual_fee)
                            or self._stale_by_rates(dict(sheet.percent_inputs or {}), book, tid, first),
                            updated_at=_iso(sheet.updated_at),
                        )
                        if sheet
                        else None
                    ),
                    payout=payout,
                    carry_in=carries.get(tid, 0), member_active=tid in active, open_remarks=remarks.get(tid, 0),
                    remark_only=sheet is None and not self._has_month_work(teacher),       # listed only because of an open remark (the same test as the one that lists a row)
                    warnings=MonthWarnings(
                        open_lessons=None if seed.open_unknown else (teacher.open_lessons if teacher else 0),
                        open_lessons_unknown=seed.open_unknown,
                        open_lesson_items=seed.open_items.get(str(tid), []),
                        unconfirmed_cancellations=len(seed.unconfirmed.get(str(tid), [])),
                        unconfirmed_items=seed.unconfirmed.get(str(tid), []),
                        pending_excused=counters["pending_excused"] if counters else 0,
                        no_fee=counters["no_fee"] if counters else 0,
                        unpaid=counters["unpaid"] if counters else 0,
                        unpaid_students=counters["unpaid_students"] if counters else 0,
                    ),
                )
            )
        out.sort(key=lambda t: ((t.teacher_name or "").casefold(), t.teacher_id))
        return MonthOverview(
            month=month_label(first),
            period_start=first.isoformat(),
            period_end=last.isoformat(),
            month_open=ps.business_today() <= last,
            divisor=seed.divisor,
            pay_basis=seed.pay_basis,
            pay_basis_words=basis_words(seed.pay_basis),
            price_base=seed.price_base,
            price_base_words=price_base_words(seed.price_base),
            pay_header_words=header_words(seed.pay_basis, seed.price_base),
            teachers=out,
            lessons_without_teacher=seed.lessons_without_teacher,
        )

    # ------------------------------------------------------------ the months whose saved pay has moved
    # the window: the 12 months before the current one (the same month of the year before .. last month)

    def changed_months(self, org_id: str) -> List[Dict[str, Any]]:
        """Money-1 (front need): ``[{"month": "2026-09", "teachers": 2}]`` - the CLOSED and REOPENED months of the last 12 (before the current one: its own list shows it) in which the fresh total of a saved
        sheet is not the saved one (``changed_by != 0`` of the payout state: THE function of the list of the month, ``_fresh_total``).  A sheet that cannot be worked out (a rate is missing, a manual price) is
        not counted - the list of the month does not say «изменилась» either.  One calculation of the month for all its teachers, never from the beginning of time; oldest month first."""
        from .closed_period import month_first, saved_sheets_in_states

        current = month_first(ps.business_today())
        sheets = saved_sheets_in_states(self.db, org_id, current.replace(year=current.year - 1), current)       # 12 months back
        by_month: Dict[date, List[PayrollSheet]] = {}
        for sheet in sheets:
            by_month.setdefault(sheet.period_month, []).append(sheet)
        out: List[Dict[str, Any]] = []
        for first in sorted(by_month):
            group = by_month[first]
            teachers = {s.teacher_id for s in group}
            last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
            try:
                seed = self._collect(org_id, first, last, teacher_ids=teachers)
            except PayrollBasisRequired:                     # the counter of the menu is never an error: a month without a basis is not «changed»
                continue
            book = payroll_rates.load_book(self.db, org_id, list(teachers))
            changed = 0
            for sheet in group:
                fresh = self._fresh_total(org_id, sheet, seed, book)
                if fresh is not None and fresh != int(sheet.total_amount):
                    changed += 1
            if changed:
                out.append({"month": first.strftime("%Y-%m"), "teachers": changed})
        return out

    # ------------------------------------------------------------ calculate

    def calculate(self, org_id: str, month: str, request: CalculateRequest) -> CalculateResponse:
        """Preview of the sheets of a month.  Writes nothing."""
        first, last = parse_month(month)
        wanted = set(request.teacher_ids) if request.teacher_ids else None
        if wanted:
            known = {
                row[0]
                for row in self.db.query(OrganizationMember.user_id).filter(
                    OrganizationMember.org_id == org_id, OrganizationMember.user_id.in_(wanted)
                )
            }
            if known != wanted:
                raise PayrollNotFound("Преподаватель не найден")
        seed = self._collect(org_id, first, last, teacher_ids=wanted, with_open=True)
        idle: Set[UUID] = set()
        if wanted and len(wanted) > 1:
            # a bulk calculation («рассчитать всех» sends the ids of the rows of the month) makes no preview for a ROW THAT IS THERE FOR A REMARK ALONE (an open remark, no lesson, no sheet in the month).  Every other
            # teacher asked by name - and ONE teacher alone - is calculated as before (a zero preview of a teacher with no lessons stays).
            from . import lesson_remarks  # lazy: that module imports this one

            remarked = lesson_remarks.open_counts(self.db, org_id, first)
            sheeted = {r[0] for r in self.db.query(PayrollSheet.teacher_id).filter(PayrollSheet.org_id == org_id, PayrollSheet.period_month == first, PayrollSheet.teacher_id.in_(wanted))}
            idle = {tid for tid in wanted - sheeted if tid in remarked and not self._has_month_work(seed.teachers.get(tid))}
            wanted = wanted - idle
            if not wanted:
                return CalculateResponse(month=month_label(first), month_open=ps.business_today() <= last, pay_basis=seed.pay_basis, pay_basis_words=basis_words(seed.pay_basis), price_base=seed.price_base,
                                    price_base_words=price_base_words(seed.price_base), pay_header_words=header_words(seed.pay_basis, seed.price_base), sheets=[])
        targets = [t for t in seed.teachers.values() if (t.lines or wanted) and t.teacher_id not in idle]
        names = self._names(
            [t.teacher_id for t in targets] + list(wanted or ())
        )
        # the percents of the request (an old front still sends them) are ignored: the rate of the MONTH decides
        book = payroll_rates.load_book(self.db, org_id, [t.teacher_id for t in targets] + list(wanted or ()))
        by_teacher: Dict[UUID, Dict[str, Decimal]] = {
            t.teacher_id: book.percents_at(t.teacher_id, first) for t in targets
        }
        for tid in wanted or ():
            by_teacher.setdefault(tid, book.percents_at(tid, first))
        missing = []
        for teacher in targets:
            for lesson_type in self._missing_percents(teacher, by_teacher.get(teacher.teacher_id, {})):
                missing.append(
                    {
                        "teacher_id": str(teacher.teacher_id),
                        "teacher_name": names.get(teacher.teacher_id),
                        "lesson_type": lesson_type,
                        "lesson_type_label": engine.LESSON_TYPE_LABELS[lesson_type],
                    }
                )
        if missing:
            raise self._rate_required(missing)
        sheets = []
        order = sorted(
            (t.teacher_id for t in targets) if not wanted else (t for t in wanted),
            key=lambda tid: ((names.get(tid) or "").casefold(), str(tid)),
        )
        for tid in order:
            teacher = seed.teachers.get(tid) or TeacherSeed(tid, fingerprint=fingerprint_of(first, tid, []))
            percents = by_teacher.get(tid, {})
            lines = self._render(teacher, percents, {}, seed.divisor)
            sheets.append(
                self._out(
                    sheet=None,
                    first=first,
                    last=last,
                    teacher_id=tid,
                    names=names,
                    lines=lines,
                    percent_inputs=self._percent_inputs(lines, percents),
                    divisor_default=seed.divisor,
                    revision=None,
                    fingerprint=teacher.fingerprint,
                    stale=None,
                    pay_basis=seed.pay_basis,
                    price_base=seed.price_base,
                    open_lessons=None if seed.open_unknown else teacher.open_lessons,
                    open_lesson_items=seed.open_items.get(str(tid), []),
                    unconfirmed_items=seed.unconfirmed.get(str(tid), []),
                )
            )
        return CalculateResponse(month=month_label(first), month_open=ps.business_today() <= last, pay_basis=seed.pay_basis, pay_basis_words=basis_words(seed.pay_basis), price_base=seed.price_base,
                                 price_base_words=price_base_words(seed.price_base), pay_header_words=header_words(seed.pay_basis, seed.price_base), sheets=sheets)

    # ----------------------------------------------------------------- save

    def _lock_sheet(self, org_id: str, sheet_id: UUID, *, lock: bool) -> PayrollSheet:
        query = self.db.query(PayrollSheet).filter(PayrollSheet.id == sheet_id, PayrollSheet.org_id == org_id)
        # populate_existing: after the wait for the lock the row is read again, never taken from the session
        sheet = (query.with_for_update().populate_existing() if lock else query).first()
        if sheet is None:
            raise PayrollNotFound("Ведомость не найдена")
        return sheet

    def _open_lessons_answer(self, org_id: str, first: date, teacher_id: UUID, answer: Optional[bool], previous: Optional[List[str]]) -> Any:
        """Money-1 R3 #21 + I-4: ONE rule for the save (POST) and the re-save (PATCH) of a sheet whose month is OVER (such a save closes the month, A1 variant C).

        U = the unresolved lessons of the teacher now, C = ``previous`` = those the owner confirmed at the last save (``payroll_sheets.confirmed_open_lessons``); the keys are ``closed_period.open_lesson_key``.
        * ``True``  -> save, C := U.
        * ``False`` -> if U has lessons that are not in C: 409 ``OPEN_LESSONS_CONFIRM_REQUIRED`` with ONLY the new ones (``count`` = their number, ``alreadyConfirmed`` = how many were confirmed before), nothing is
          written; otherwise (U is inside C) save without a question, C := U - the owner is not asked the same question again.
        * ``None`` (an old client) -> save without a question, C := C ∩ U: what was resolved leaves, nothing new is confirmed.
        Returns the C to store, or ``_KEEP`` when there is nothing to remember (the month is not over yet) or the list of the month could not be read (the old C stays)."""
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
        if last >= bc.business_today():
            return _KEEP
        waiting = unconfirmed_cancellations(self.db, org_id, first, last, teacher_id).get(str(teacher_id), [])
        if waiting:             # LESSON-RULES С8: on the SERVER, whatever the client answered (a stale tab included), on the save and on the re-save
            raise UnconfirmedCancellations(
                f"Отмен уроков, которые ждут подтверждения владельца: {len(waiting)}. Решите их в «Замены → Ждут решения», затем сохраните зарплату",
                count=len(waiting), items=waiting[:50], teacherId=str(teacher_id), month=first.strftime("%Y-%m"))
        found = self._open_lessons(org_id, first, last)
        if found is None:
            return _KEEP
        left = found.get(str(teacher_id), [])
        keys = {open_lesson_key(i["lessonDate"], i["groupId"], i["lessonId"]): i for i in left}
        confirmed = set(previous or [])
        if answer is None:
            return sorted(set(keys) & confirmed)
        if answer is False:
            new = [item for key, item in keys.items() if key not in confirmed]
            if new:
                raise OpenLessonsConfirmRequired(
                    f"Уроков без отметки, которых вы ещё не подтверждали: {len(new)}. Они не попадут в зарплату, а месяц закроется. Сохранить всё равно?",
                    count=len(new), items=new[:50], alreadyConfirmed=len(keys) - len(new))
        return sorted(keys)

    @staticmethod
    def _series_gate(teacher: "TeacherSeed") -> None:
        """В3: ONE refusal for the save and the re-save with a recalculation; the owner decides by one record in «Замены → Ждут решения»."""
        if teacher.series_waiting:
            raise SeriesNotDecided(f"Сначала решите по новым урокам. Ждут решения: {teacher.series_waiting}", count=teacher.series_waiting)

    @staticmethod
    def _conflict(current: int) -> RevisionConflict:
        return RevisionConflict(
            "Зарплату за месяц уже изменили. Обновите страницу и повторите правку.", current_revision=current
        )

    @staticmethod
    def _changes_from_body(overrides, known: Optional[Dict[str, List[str]]]) -> Dict[str, Any]:
        """``{line key or membership_id: LineOverride}``; with ``known`` (``_line_keys``) a line that is not on the sheet is a 422.

        A price on a sheet is not edited any more (UX-2): ``monthly_fee`` with a value is a 422."""
        for item in overrides or ():
            if item.monthly_fee is not None:
                raise PriceNotEditable(PRICE_NOT_EDITABLE)
            if known is not None and (
                str(item.membership_id) not in known or (item.line_key is not None and item.line_key not in known[str(item.membership_id)])
            ):
                raise PayrollInvalid("Такой строки нет в ведомости", code="LINE_NOT_FOUND")
        return {(item.line_key or str(item.membership_id)): item for item in overrides or ()}

    def save_sheet(self, org_id: str, actor_id: str, body: SheetCreate) -> SheetOut:
        """Save the calculation of a teacher's month; if a sheet exists this is its next revision.

        ``expected_fingerprint`` (the ``source_fingerprint`` of the preview the owner looked at): if the
        data moved since, nothing is saved (409 ``SHEET_DATA_CHANGED``) - the owner saves what he saw.
        On an existing sheet the decisions of its last revision (fee overrides, ticks) stay for the lines
        the request does not mention; what the request says wins, ``monthly_fee: null`` resets a fee.
        """
        first, last = parse_month(body.month)
        self.require_teacher(org_id, body.teacher_id)
        # Money-1 Г-6 (N8): the saved sheet is locked BEFORE the month is collected - a correction of a lesson holds it ``FOR SHARE`` (``closed_period._hold_open``), so what is collected here
        # is what the sheet is saved with, and the fingerprint checked below is the one of the data after the lock, not of a moment before it
        lock_advance_chain(self.db, org_id, body.teacher_id)           # Р-8: the lock of the teacher's money first (a payout takes it too), then the sheet
        self._lock_basis(org_id, shared=True)                          # Б9.3: the basis is read below under this lock: a change of the first choice (exclusive) is wholly before or wholly after this save
        self.db.query(PayrollSheet.id).filter(PayrollSheet.org_id == org_id, PayrollSheet.teacher_id == body.teacher_id, PayrollSheet.period_month == first).with_for_update().all()
        seed = self._collect(org_id, first, last, teacher_ids={body.teacher_id})
        teacher = seed.teachers.get(body.teacher_id) or TeacherSeed(
            body.teacher_id, fingerprint=fingerprint_of(first, body.teacher_id, [])
        )
        book = payroll_rates.load_book(self.db, org_id, [body.teacher_id])
        percents = book.percents_at(body.teacher_id, first)
        missing = self._missing_percents(teacher, percents)
        if missing:
            raise self._rate_required(
                [
                    {"teacher_id": str(body.teacher_id), "lesson_type": t, "lesson_type_label": engine.LESSON_TYPE_LABELS[t]}
                    for t in missing
                ]
            )
        keys = self._line_keys(s.identity for s in teacher.lines)
        given = self._changes_from_body(body.line_overrides, keys)
        self._refuse_unpaid_tick(seed.pay_basis, given)
        self._check_expected(body.expected_fingerprint, teacher.fingerprint)
        self._series_gate(teacher)
        before = self.db.query(PayrollSheet.confirmed_open_lessons).filter(PayrollSheet.org_id == org_id, PayrollSheet.teacher_id == body.teacher_id, PayrollSheet.period_month == first).scalar()
        confirmed = self._open_lessons_answer(org_id, first, body.teacher_id, body.confirm_open_lessons, before)        # the unresolved lessons the owner said «save anyway» to
        confirmed = None if confirmed is _KEEP else confirmed
        actor = UUID(str(actor_id))

        try:
            sheet = (
                self.db.query(PayrollSheet)
                .filter(
                    PayrollSheet.org_id == org_id,
                    PayrollSheet.teacher_id == body.teacher_id,
                    PayrollSheet.period_month == first,
                )
                .with_for_update()
                .populate_existing()
                .first()
            )
            if sheet is not None and body.revision != sheet.revision:
                raise self._conflict(sheet.revision)
            if sheet is None and body.revision is not None:
                raise self._conflict(0)
            now = _utcnow()      # Money-1 R3 #12: AFTER the lock of the sheet - a reopening that was waiting for us must be older than this save (``created_at < updated_at``), or the save would not close the month again
            changes = self._carried_changes(sheet)
            self._apply_overrides(changes, given, keys)
            lines = self._render(teacher, percents, changes, seed.divisor)
            inputs = self._percent_inputs(lines, percents)
            total = engine.sheet_total(lines)
            if sheet is not None:
                sheet.revision += 1
                sheet.percent_inputs = inputs
                sheet.divisor_default = seed.divisor
                sheet.lines = lines
                sheet.total_amount = total
                sheet.source_fingerprint = teacher.fingerprint
                sheet.updated_by = actor
                sheet.updated_at = now
                sheet.confirmed_open_lessons = confirmed
                sheet.basis = seed.pay_basis
                sheet.price_base = seed.price_base
            else:
                sheet = PayrollSheet(
                    org_id=UUID(str(org_id)),
                    teacher_id=body.teacher_id,
                    period_month=first,
                    percent_inputs=inputs,
                    divisor_default=seed.divisor,
                    lines=lines,
                    total_amount=total,
                    source_fingerprint=teacher.fingerprint,
                    revision=1,
                    created_by=actor,
                    created_at=now,
                    updated_by=actor,
                    updated_at=now,
                    confirmed_open_lessons=confirmed,
                    basis=seed.pay_basis,
                    price_base=seed.price_base,
                )
                self.db.add(sheet)
                self.db.flush()
            self._add_revision(sheet, actor, now, body.note)
            self.db.commit()
        except IntegrityError as exc:  # another request saved the first sheet of this month meanwhile
            self.db.rollback()
            logger.info("payroll sheet save lost a race org=%s teacher=%s", org_id, body.teacher_id)
            current = (
                self.db.query(PayrollSheet.revision)
                .filter(
                    PayrollSheet.org_id == org_id,
                    PayrollSheet.teacher_id == body.teacher_id,
                    PayrollSheet.period_month == first,
                )
                .scalar()
            )
            raise self._conflict(current or 1) from exc
        except PayrollError:
            self.db.rollback()
            raise
        logger.info(
            "payroll sheet saved org=%s sheet=%s revision=%s actor=%s", org_id, sheet.id, sheet.revision, actor_id
        )
        # wave C MN-37: the sheet was rendered from THIS collection and these rates, so its fresh total is its saved total by construction - no second collection of the month
        return self._saved_out(sheet, stale=False, payout=self.payout_state(org_id, sheet, seed, book))

    @staticmethod
    def _check_expected(expected: Optional[str], fresh: str) -> None:
        """LOGIC-A (F14): saving a calculation needs the fingerprint of the preview the owner looked at (422 ``FINGERPRINT_REQUIRED``);
        if the data moved since, nothing is saved (409 ``SHEET_DATA_CHANGED``)."""
        if not expected:
            raise FingerprintRequired("Откройте расчёт заново: сохранение без проверки данных невозможно")
        if expected != fresh:
            raise DataChanged(
                "Данные изменились после расчёта — пересчитайте и проверьте суммы", source_fingerprint=fresh
            )

    @staticmethod
    def _carried_changes(sheet: Optional[PayrollSheet]) -> Dict[str, _Change]:
        """The owner's decisions on the lines of a saved sheet that are carried to the next revision: the ticks
        "include unpaid", by membership.  A manual price of a line (an old sheet) is NOT carried (UX-2): the price
        of a new revision is the price from «Цены групп» / the card of the student."""
        return {
            (line.get("line_key") or line["membership_id"]): _Change(include_unpaid=bool(line.get("include_unpaid")))
            for line in (sheet.lines or [] if sheet is not None else [])
        }

    @staticmethod
    def _line_keys(lines) -> Dict[str, List[str]]:
        """``{membership_id: [line keys]}`` of the lines of a sheet (``lines``: dicts or seeds' identities)."""
        out: Dict[str, List[str]] = {}
        for line in lines:
            out.setdefault(line["membership_id"], []).append(line.get("line_key") or line["membership_id"])
        return out

    @staticmethod
    def _refuse_unpaid_tick(basis: str, given: Dict[str, Any]) -> None:
        """B4: a tick «начислить за неоплаченного» (``include_unpaid`` true) in a month paid «за все проведённые уроки» is 409 ``INCLUDE_UNPAID_UNAVAILABLE`` - nothing is saved; ``false`` is no tick and passes."""
        if centre_policy.lesson_counts(basis, False) and any(item.include_unpaid for item in given.values()):
            raise IncludeUnpaidUnavailable("В этом месяце платят за все проведённые уроки: отметка «начислить» не нужна")

    @staticmethod
    def _apply_overrides(changes: Dict[str, _Change], given: Dict[str, Any], keys: Optional[Dict[str, List[str]]] = None) -> None:
        """What a request says about a line wins over what the sheet had; a field it leaves out stays.

        m12: an override with a ``line_key`` is for that line only; one without it is for every line of the membership (``keys`` =
        ``_line_keys``: ``{membership_id: [line keys]}``), and the more specific one is applied last."""
        keys = keys or {}
        for key, item in sorted(given.items(), key=lambda kv: kv[1].line_key is not None):
            for target in ([item.line_key] if item.line_key else keys.get(key) or [key]):
                change = changes.setdefault(target, _Change())
                if item.include_unpaid is not None:
                    change.include_unpaid = item.include_unpaid

    def _add_revision(self, sheet: PayrollSheet, actor: UUID, now: datetime, note: Optional[str]) -> None:
        self.db.add(
            PayrollSheetRevision(
                sheet_id=sheet.id,
                revision=sheet.revision,
                percent_inputs=sheet.percent_inputs,
                lines=sheet.lines,
                total_amount=sheet.total_amount,
                changed_by=actor,
                changed_at=now,
                change_note=(note or "").strip() or None,
            )
        )

    # ---------------------------------------------------------------- patch

    def patch_sheet(self, org_id: str, actor_id: str, sheet_id: UUID, body: SheetPatch) -> SheetOut:
        """A change of a saved sheet = its next revision.

        Without ``recalculate`` the new revision is computed from the SAVED lines (fee, percent,
        "include unpaid"): attendance and payments are not read again, the data fingerprint stays.
        With it the month is read again with the rate of the sheet's month; the owner's ticks are kept, a manual
        price of an old sheet is not (the price comes from «Цены групп» / the card of the student).  Known limit
        (accepted): ``expected_fingerprint`` guards the DATA only - a rate changed between the diff and this call is
        not caught, the recalculation takes the rate in force now and the owner sees the new numbers in the answer.
        """
        if not (body.line_overrides or body.recalculate or (body.note or "").strip()):
            raise PayrollInvalid("Нечего менять", code="NOTHING_TO_CHANGE")
        # I-4: the same rule as the save (``_open_lessons_answer``); it is applied BEFORE the lock of the sheet (the list of the month is a heavy read)
        probe = self.db.query(PayrollSheet.period_month, PayrollSheet.teacher_id, PayrollSheet.confirmed_open_lessons).filter(PayrollSheet.id == sheet_id, PayrollSheet.org_id == org_id).first()
        confirmed: Any = self._open_lessons_answer(org_id, probe[0], probe[1], body.confirm_open_lessons, probe[2]) if probe is not None else _KEEP
        if probe is not None:
            lock_advance_chain(self.db, org_id, probe[1])              # Р-8: before the lock of the sheet, like a payout
            if body.recalculate:
                self._lock_basis(org_id, shared=True)                  # ALGO-64: a recalculation reads the rule of its month (the basis and the price base) and writes it into the sheet - under the same lock as a save, before the sheet (the order of the save)
        sheet = self._lock_sheet(org_id, sheet_id, lock=True)
        try:
            if body.revision != sheet.revision:
                raise self._conflict(sheet.revision)
            first = sheet.period_month
            saved_lines: List[Dict[str, Any]] = list(sheet.lines or [])
            # the percents of the body (an old front sends them) are ignored.  A recalculation takes the rate of the
            # sheet's month; a change without it (a tick) is computed from the saved lines with the saved percents
            percents = {t: engine.parse_percent(v) for t, v in (sheet.percent_inputs or {}).items()}
            seed = book = None

            if body.recalculate:
                given = self._changes_from_body(body.line_overrides, None)
                last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
                seed = self._collect(org_id, first, last, teacher_ids={sheet.teacher_id})
                teacher = seed.teachers.get(sheet.teacher_id) or TeacherSeed(
                    sheet.teacher_id, fingerprint=fingerprint_of(first, sheet.teacher_id, [])
                )
                book = payroll_rates.load_book(self.db, org_id, [sheet.teacher_id])
                percents = book.percents_at(sheet.teacher_id, first)
                missing = self._missing_percents(teacher, percents)
                if missing:
                    raise self._rate_required(
                        [
                            {"teacher_id": str(sheet.teacher_id), "lesson_type": t,
                             "lesson_type_label": engine.LESSON_TYPE_LABELS[t]}
                            for t in missing
                        ]
                    )
                changes = self._carried_changes(sheet)
                keys = self._line_keys(s.identity for s in teacher.lines)
                self._changes_from_body(body.line_overrides, keys)           # LINE_NOT_FOUND for a line (or line key) that is not on the fresh sheet
                self._refuse_unpaid_tick(seed.pay_basis, given)
                self._check_expected(body.expected_fingerprint, teacher.fingerprint)
                self._series_gate(teacher)
                self._apply_overrides(changes, given, keys)
                lines = self._render(teacher, percents, changes, seed.divisor)
                fingerprint, divisor_default = teacher.fingerprint, seed.divisor
            else:
                seed = self._seed_if_month_over(org_id, sheet)         # Г-6 (N7): a tick or a note re-saves the sheet; after the month it CLOSES it - never with data that moved since
                given = self._changes_from_body(body.line_overrides, self._line_keys(saved_lines))
                self._refuse_unpaid_tick(sheet.basis or centre_policy.BASIS_PAID, given)           # a tick of a sheet saved «за все проведённые уроки»: refused, as on the save
                lines = []
                for line in saved_lines:
                    item = given.get(line.get("line_key") or line["membership_id"]) or given.get(line["membership_id"])      # m12: the line first
                    fee_reset = item is not None and "monthly_fee" in item.model_fields_set  # null: no manual price
                    lines.append(
                        engine.recompute_line(
                            line,
                            percent=percents.get(line["lesson_type"]),
                            fee_override=None,
                            reset_fee=bool(fee_reset),
                            include_unpaid=item.include_unpaid if item is not None else None,
                            default_divisor=sheet.divisor_default,
                        )
                    )
                fingerprint, divisor_default = sheet.source_fingerprint, sheet.divisor_default

            now, actor = _utcnow(), UUID(str(actor_id))
            sheet.revision += 1
            sheet.percent_inputs = self._percent_inputs(lines, percents)
            sheet.divisor_default = divisor_default
            sheet.lines = lines
            sheet.total_amount = engine.sheet_total(lines)
            sheet.source_fingerprint = fingerprint
            if seed is not None:
                sheet.basis = seed.pay_basis                      # a recalculation is by the basis of the month; a tick of a saved sheet (no collection) keeps the basis the sheet was saved with
                sheet.price_base = seed.price_base                # ALGO-64: and by the price base of the month
            sheet.updated_by = actor
            sheet.updated_at = now
            if confirmed is not _KEEP:
                sheet.confirmed_open_lessons = confirmed
            self._add_revision(sheet, actor, now, body.note)
            self.db.commit()
        except PayrollError:
            self.db.rollback()
            raise
        except IntegrityError as exc:
            self.db.rollback()
            raise self._conflict(sheet.revision) from exc
        logger.info(
            "payroll sheet changed org=%s sheet=%s revision=%s actor=%s recalculate=%s",
            org_id, sheet_id, sheet.revision, actor_id, body.recalculate,
        )
        if not body.recalculate:        # wave C MN-37: ONE collection of the month serves the stale flag and the payout state (as ``get_sheet``); a recalculation already made it
            first = sheet.period_month
            seed = seed or self._collect(org_id, first, date(first.year, first.month, calendar.monthrange(first.year, first.month)[1]), teacher_ids={sheet.teacher_id})
            book = payroll_rates.load_book(self.db, org_id, [sheet.teacher_id])
        return self._saved_out(sheet, stale=False if body.recalculate else self._is_stale(org_id, sheet, seed, book),
                               payout=self.payout_state(org_id, sheet, seed, book))

    # ----------------------------------------------------------------- read

    @staticmethod
    def _fresh_fingerprint(seed: MonthSeed, sheet: PayrollSheet) -> str:
        teacher = seed.teachers.get(sheet.teacher_id)
        return teacher.fingerprint if teacher else fingerprint_of(sheet.period_month, sheet.teacher_id, [])

    def _seed_if_month_over(self, org_id: str, sheet: PayrollSheet) -> Optional[MonthSeed]:
        """The collection of the month of a sheet that is saved again without a recalculation - only when the month is over (that save closes it); ``DataChanged`` when the data are not the ones
        the sheet was calculated from.  Inside the month the sheet is only a stage: its ticks are free."""
        first = sheet.period_month
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
        if ps.business_today() <= last:
            return None
        seed = self._collect(org_id, first, last, teacher_ids={sheet.teacher_id})
        fresh = self._fresh_fingerprint(seed, sheet)
        book = payroll_rates.load_book(self.db, org_id, [sheet.teacher_id])
        if fresh != sheet.source_fingerprint or self._stale_by_rates(dict(sheet.percent_inputs or {}), book, sheet.teacher_id, first):      # Р-5: the rate moved since the calculation - the same refusal as the data
            raise DataChanged("Данные изменились после расчёта — пересчитайте и проверьте суммы", source_fingerprint=fresh)
        return seed

    def _is_stale(self, org_id: str, sheet: PayrollSheet, seed: Optional[MonthSeed] = None, book=None) -> bool:
        first = sheet.period_month
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
        seed = seed or self._collect(org_id, first, last, teacher_ids={sheet.teacher_id})
        if self._fresh_fingerprint(seed, sheet) != sheet.source_fingerprint or self._has_manual_fee(sheet.lines):
            return True
        book = book or payroll_rates.load_book(self.db, org_id, [sheet.teacher_id])
        return self._stale_by_rates(dict(sheet.percent_inputs or {}), book, sheet.teacher_id, first)

    def get_sheet(self, org_id: str, sheet_id: UUID) -> SheetOut:
        sheet = self._lock_sheet(org_id, sheet_id, lock=False)
        first = sheet.period_month
        seed = self._collect(org_id, first, date(first.year, first.month, calendar.monthrange(first.year, first.month)[1]), teacher_ids={sheet.teacher_id})
        book = payroll_rates.load_book(self.db, org_id, [sheet.teacher_id])     # m8: ONE collection of the month serves the stale flag and the payout state
        return self._saved_out(sheet, stale=self._is_stale(org_id, sheet, seed, book), payout=self.payout_state(org_id, sheet, seed, book))

    def list_sheets(self, org_id: str, month: Optional[str]) -> List[SheetBrief]:
        query = self.db.query(
            PayrollSheet.id,
            PayrollSheet.teacher_id,
            PayrollSheet.period_month,
            PayrollSheet.revision,
            PayrollSheet.total_amount,
            PayrollSheet.source_fingerprint,
            PayrollSheet.percent_inputs,
            PayrollSheet.lines.contains([{"fee_overridden": True}]).label("manual_fee"),
            PayrollSheet.basis,
            PayrollSheet.price_base,
            PayrollSheet.updated_by,
            PayrollSheet.updated_at,
        ).filter(PayrollSheet.org_id == org_id)
        fresh: Dict[UUID, str] = {}
        book = None
        first = None
        if month:
            first, last = parse_month(month)
            query = query.filter(PayrollSheet.period_month == first)
        rows = query.order_by(PayrollSheet.period_month.desc(), PayrollSheet.updated_at.desc()).limit(
            MAX_LISTED_SHEETS
        ).all()
        if first is not None and rows:
            seed = self._collect(org_id, first, last, teacher_ids={r.teacher_id for r in rows})
            fresh = {tid: t.fingerprint for tid, t in seed.teachers.items()}
            book = payroll_rates.load_book(self.db, org_id, {r.teacher_id for r in rows})
        names = self._names([r.teacher_id for r in rows] + [r.updated_by for r in rows])
        parts = self._name_parts([r.teacher_id for r in rows])
        return [
            SheetBrief(
                id=str(r.id),
                teacher_id=str(r.teacher_id),
                teacher_name=names.get(r.teacher_id),
                **{f"teacher_{k}": v for k, v in parts.get(r.teacher_id, {}).items()},
                month=month_label(r.period_month),
                revision=r.revision,
                total_amount=r.total_amount,
                pay_basis=r.basis or centre_policy.BASIS_PAID,
                pay_basis_words=basis_words(r.basis or centre_policy.BASIS_PAID),
                price_base=r.price_base or centre_policy.PRICE_BASE_STUDENT,
                price_base_words=price_base_words(r.price_base),
                pay_header_words=header_words(r.basis or centre_policy.BASIS_PAID, r.price_base),
                stale=(
                    fresh.get(r.teacher_id, fingerprint_of(first, r.teacher_id, [])) != r.source_fingerprint
                    or bool(r.manual_fee)
                    or self._stale_by_rates(dict(r.percent_inputs or {}), book, r.teacher_id, first)
                    if first is not None
                    else None
                ),
                updated_by_name=names.get(r.updated_by),
                updated_at=_iso(r.updated_at),
            )
            for r in rows
        ]

    def revisions(self, org_id: str, sheet_id: UUID) -> List[RevisionOut]:
        sheet = self._lock_sheet(org_id, sheet_id, lock=False)
        rows = (
            # the lines themselves are not loaded: only how many there are
            self.db.query(
                PayrollSheetRevision.revision,
                PayrollSheetRevision.total_amount,
                PayrollSheetRevision.percent_inputs,
                PayrollSheetRevision.changed_by,
                PayrollSheetRevision.changed_at,
                PayrollSheetRevision.change_note,
                func.jsonb_array_length(PayrollSheetRevision.lines).label("line_count"),
            )
            .filter(PayrollSheetRevision.sheet_id == sheet.id)
            .order_by(PayrollSheetRevision.revision.desc())
            .all()
        )
        names = self._names(r.changed_by for r in rows)
        return [
            RevisionOut(
                revision=r.revision,
                total_amount=r.total_amount,
                percents=dict(r.percent_inputs or {}),
                line_count=r.line_count or 0,
                changed_by=str(r.changed_by),
                changed_by_name=names.get(r.changed_by),
                changed_at=_iso(r.changed_at),
                change_note=r.change_note,
            )
            for r in rows
        ]

    def diff(self, org_id: str, sheet_id: UUID) -> SheetDiff:
        """What a recalculation would change: the saved lines against the current data - with the rate in force
        for the sheet's month (UX-2), the prices of «Цены групп» / of the students (a manual price of an old sheet is
        dropped, the line says so) and the ticks "include unpaid" of the sheet."""
        sheet = self._lock_sheet(org_id, sheet_id, lock=False)
        first = sheet.period_month
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
        seed = self._collect(org_id, first, last, teacher_ids={sheet.teacher_id})
        teacher = seed.teachers.get(sheet.teacher_id) or TeacherSeed(
            sheet.teacher_id, fingerprint=fingerprint_of(first, sheet.teacher_id, [])
        )
        saved = list(sheet.lines or [])
        percents = payroll_rates.load_book(self.db, org_id, [sheet.teacher_id]).percents_at(sheet.teacher_id, first)
        changes = self._carried_changes(sheet)
        fresh = self._render(teacher, percents, changes, seed.divisor)
        rows = engine.diff_lines(saved, fresh)
        self._note_dropped_fees(rows, saved, fresh)
        rate_rows = payroll_rates.rate_changes(dict(sheet.percent_inputs or {}), percents)
        saved_total, fresh_total = engine.sheet_total(saved), engine.sheet_total(fresh)
        return SheetDiff(
            sheet_id=str(sheet.id),
            revision=sheet.revision,
            stale=teacher.fingerprint != sheet.source_fingerprint
            or bool(rate_rows)
            or self._has_manual_fee(saved),
            source_fingerprint=teacher.fingerprint,
            saved_total=saved_total,
            fresh_total=fresh_total,
            delta_amount=fresh_total - saved_total,
            reasons=[payroll_rates.rate_reason(t, before, now) for t, before, now in rate_rows],
            rate_changes=[
                RateChangeOut(
                    lesson_type=t,
                    saved_percent=engine.format_percent(before),
                    fresh_percent=engine.format_percent(now) if now is not None else None,
                    message=payroll_rates.rate_reason(t, before, now),
                )
                for t, before, now in rate_rows
            ],
            lines=[DiffLine(**row) for row in rows],
        )

    @staticmethod
    def _note_dropped_fees(rows: List[Dict[str, Any]], saved: List[Dict[str, Any]], fresh: List[Dict[str, Any]]) -> bool:
        """A manual price of a saved line is not carried to a recalculation: a changed line says where the price
        comes from now («цена из «Цен групп» вместо ручной 450 000 сум»).  True when there is such a line."""
        manual = {line["membership_id"]: line for line in saved if line.get("fee_overridden")}
        source = {line["membership_id"]: line for line in fresh}
        found = False
        for row in rows:
            old = manual.get(row["membership_id"])
            new = source.get(row["membership_id"])
            if old is None or new is None or "цена в месяц" not in row["changes"]:
                continue
            was = payments_texts.money(int(old['monthly_fee'] or 0))
            origin = {
                "group": "цена из «Цен групп»",
                "override": "индивидуальная цена из карточки ученика",
            }.get(new.get("price_source"), "цена не задана")
            row["changes"].append(f"{origin} вместо ручной {was}")
            found = True
        return found

    # ---------------------------------------------------- price changes (#105)

    def sheets_changed_by_group_price(
        self, org_id: str, group_id: UUID, book: pricing.GroupBook, since: date
    ) -> List[Dict[str, Any]]:
        """Saved sheets that would turn "данные изменились" if the price history of ``group_id`` were ``book``.

        Candidates: the saved sheets of the months from ``since`` on that have a line of this group.  For each
        month the data fingerprint of those teachers is computed twice - with the prices as they are and with
        ``book`` - and a sheet is listed when the two differ (a change that touches no lesson of the sheet, or
        only a student with an individual price, leaves the fingerprint alone).  Reads only.
        """
        rows = (
            self.db.query(PayrollSheet.id, PayrollSheet.teacher_id, PayrollSheet.period_month)
            .filter(
                PayrollSheet.org_id == org_id,
                PayrollSheet.period_month >= since.replace(day=1),
                PayrollSheet.lines.contains([{"group_id": str(group_id)}]),
            )
            .order_by(PayrollSheet.period_month, PayrollSheet.teacher_id)
            .all()
        )
        by_month: Dict[date, List[Any]] = {}
        for row in rows:
            by_month.setdefault(row.period_month, []).append(row)
        names = self._names(row.teacher_id for row in rows)
        changed: List[Dict[str, Any]] = []
        for first, sheets in by_month.items():
            last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
            teachers = {row.teacher_id for row in sheets}
            try:
                now = self._collect(org_id, first, last, teacher_ids=teachers)
                then = self._collect(org_id, first, last, teacher_ids=teachers, group_books={group_id: book})
            except PayrollBasisRequired:                     # no basis: no payroll part in the answer of a price change (B1, Б3)
                continue
            for row in sheets:
                before, after = now.teachers.get(row.teacher_id), then.teachers.get(row.teacher_id)
                empty = fingerprint_of(first, row.teacher_id, [])
                if (before.fingerprint if before and before.fingerprint else empty) != (
                    after.fingerprint if after and after.fingerprint else empty
                ):
                    changed.append(
                        {
                            "sheet_id": str(row.id),
                            "month": month_label(first),
                            "teacher_id": str(row.teacher_id),
                            "teacher_name": names.get(row.teacher_id),
                        }
                    )
        return changed

    def sheets_changed_by_override(self, org_id: str, membership: StudentGroup, book: "pricing.OverrideBook", since: date) -> List[Dict[str, Any]]:
        """Saved sheets that would turn "данные изменились" if the exception history of ``membership`` were ``book`` (same comparison)."""
        sheets = (
            self.db.query(PayrollSheet.id, PayrollSheet.teacher_id, PayrollSheet.period_month)
            .filter(
                PayrollSheet.org_id == org_id,
                PayrollSheet.period_month >= since.replace(day=1),
                PayrollSheet.lines.contains([{"membership_id": str(membership.id)}]),
            )
            .order_by(PayrollSheet.period_month, PayrollSheet.teacher_id)
            .all()
        )
        names = self._names(s.teacher_id for s in sheets)
        changed: List[Dict[str, Any]] = []
        by_month: Dict[date, List[Any]] = {}
        for row in sheets:
            by_month.setdefault(row.period_month, []).append(row)
        for first, items in by_month.items():
            last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
            teachers = {row.teacher_id for row in items}
            try:
                now = self._collect(org_id, first, last, teacher_ids=teachers)
                then = self._collect(org_id, first, last, teacher_ids=teachers, override_books={membership.id: book})
            except PayrollBasisRequired:
                continue
            for row in items:
                before, after = now.teachers.get(row.teacher_id), then.teachers.get(row.teacher_id)
                empty = fingerprint_of(first, row.teacher_id, [])
                if (before.fingerprint if before and before.fingerprint else empty) != (
                    after.fingerprint if after and after.fingerprint else empty
                ):
                    changed.append({"sheet_id": str(row.id), "month": month_label(first), "teacher_id": str(row.teacher_id),
                                    "teacher_name": names.get(row.teacher_id)})
        return changed

    def sheets_changed_by_lesson_type(
        self, org_id: str, group: Group, rows: List[Tuple[date, str]], since: date
    ) -> List[Dict[str, Any]]:
        """Saved sheets that would turn "данные изменились" if the lesson-type history of ``group`` were ``rows`` (F14): the same
        two-fingerprint comparison as ``sheets_changed_by_group_price``.  Reads only."""
        sheets = (
            self.db.query(PayrollSheet.id, PayrollSheet.teacher_id, PayrollSheet.period_month)
            .filter(
                PayrollSheet.org_id == org_id,
                PayrollSheet.period_month >= since.replace(day=1),
                PayrollSheet.lines.contains([{"group_id": str(group.id)}]),
            )
            .order_by(PayrollSheet.period_month, PayrollSheet.teacher_id)
            .all()
        )
        names = self._names(s.teacher_id for s in sheets)
        changed: List[Dict[str, Any]] = []
        by_month: Dict[date, List[Any]] = {}
        for row in sheets:
            by_month.setdefault(row.period_month, []).append(row)
        for first, items in by_month.items():
            last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
            teachers = {row.teacher_id for row in items}
            try:
                now = self._collect(org_id, first, last, teacher_ids=teachers)
                then = self._collect(org_id, first, last, teacher_ids=teachers, type_rows={group.id: rows})
            except PayrollBasisRequired:
                continue
            for row in items:
                before, after = now.teachers.get(row.teacher_id), then.teachers.get(row.teacher_id)
                empty = fingerprint_of(first, row.teacher_id, [])
                if (before.fingerprint if before and before.fingerprint else empty) != (
                    after.fingerprint if after and after.fingerprint else empty
                ):
                    changed.append({"sheet_id": str(row.id), "month": month_label(first), "teacher_id": str(row.teacher_id),
                                    "teacher_name": names.get(row.teacher_id)})
        return changed

    # --------------------------------------------------------------- export

    def sheets_for_export(self, org_id: str, sheet_id: Optional[UUID], month: Optional[str], *, unsaved: Optional[List[Dict[str, Any]]] = None) -> Tuple[List[SheetOut], str]:
        """The saved sheets to put into a workbook and its month label (one sheet, or every sheet of a month).  ``unsaved`` (a month only; a list the caller passes
        in) is filled with ``{"teacher_id", "teacher_name"}`` of the teachers who held lessons in the month but have no saved sheet - from the SAME single collection of
        the month, so the export still reads the month once."""
        if sheet_id is not None:
            sheet = self._lock_sheet(org_id, sheet_id, lock=False)
            return [self._saved_out(sheet, stale=None, payout=self.payout_state(org_id, sheet))], month_label(sheet.period_month)
        first, _ = parse_month(month or "")
        rows = (
            self.db.query(PayrollSheet)
            .filter(PayrollSheet.org_id == org_id, PayrollSheet.period_month == first)
            .all()
        )
        if not rows:
            raise PayrollNotFound("За этот месяц нет сохранённых ведомостей")
        names = self._names(
            [r.teacher_id for r in rows] + [r.created_by for r in rows] + [r.updated_by for r in rows]
        )
        notes = self._notes(rows)
        # m8: ONE collection of the month (all the teachers) and one book of rates serve every sheet
        seed = self._collect(org_id, first, date(first.year, first.month, calendar.monthrange(first.year, first.month)[1]),
                             teacher_ids=None if unsaved is not None else {r.teacher_id for r in rows})
        book = payroll_rates.load_book(self.db, org_id, {r.teacher_id for r in rows})
        outs = [self._saved_out(r, stale=None, names=names, notes=notes, payout=self.payout_state(org_id, r, seed, book)) for r in rows]
        outs.sort(key=lambda o: ((o.teacher_name or "").casefold(), o.teacher_id))
        if unsaved is not None:
            saved_ids = {r.teacher_id for r in rows}
            missing = [tid for tid, t in seed.teachers.items() if tid not in saved_ids and t.lessons_count > 0]
            names_missing = self._names(missing)
            unsaved.extend(sorted(({"teacher_id": str(tid), "teacher_name": names_missing.get(tid)} for tid in missing),
                                  key=lambda x: ((x["teacher_name"] or "").casefold(), x["teacher_id"])))
        return outs, month_label(first)

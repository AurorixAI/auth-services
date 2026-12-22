"""
ALGO - the price of a group and the exception of one student (ROADMAP #105).

Until #105 the price lived in ``student_groups.monthly_fee`` only.  Now:

* ``group_prices`` - the price of a GROUP and the business day (Tashkent) from which it applies.  The price on
  day *d* is the row with the greatest ``valid_from <= d``; no such row - "цена не задана";
* ``membership_price_overrides`` - the explicit exception of ONE student: a sum with a mandatory reason, or
  ``amount NULL`` = "from this day the price of the group again".  It hangs on the membership, so it is not
  carried by a transfer: in the new group the student takes the price of the new group.

The effective price of a membership on a day is ONE rule (:meth:`PriceBooks.price`):
the last override with ``valid_from <= d`` if it exists and has an amount, else the price of the group on *d*,
else none.  It also tells where the price came from (``group`` / ``override`` / ``none``).

The meaning of the sum follows the centre's billing mode: "Цена в месяц" for calendar periods, "Цена пакета"
for lesson packages (``payments.lessons_per_payment``).

Batch loading: :func:`load_books` reads the history of any number of groups and memberships in TWO queries, after
which any number of days is resolved without the database (payroll prices every lesson of a month this way).

The old column ``student_groups.monthly_fee`` stays for the rollback only: nothing here or anywhere else in the
code reads or writes it.

Writes
------
* :meth:`PricingService.set_group_price` - one transaction under ``SELECT ... FOR NO KEY UPDATE`` of the GROUP
  row.  That is the only row a price write holds, so it can not take part in a deadlock with the membership
  writers (student -> memberships -> groups FOR UPDATE, see ``AuthService._lock_groups_for_membership_change``): a
  price write never waits for anything after it got the group lock.  ``FOR NO KEY UPDATE`` does not block the
  ``FOR KEY SHARE`` of the inserts that point at the group (attendance, payments).  The same ``valid_from`` again
  replaces the amount of that day - a deliberate correction of a row that existed when the request was made.  A row
  of that day that somebody wrote WHILE this request waited for the lock was not seen by the caller: that is a 409
  ``PRICE_CONFLICT`` ("the price was just changed, refresh and repeat"), not a silent overwrite; the same request
  twice (a double click) is simply done.  A unique-key collision that still slips through, and a deadlock, are the
  same 409, never a 500.  ``dry_run`` computes the impact and writes nothing.
* :meth:`PricingService.set_override` - refused for an archived student.  :func:`write_override` is the bare write
  used inside another transaction (adding a student to a group with an individual price): it takes NO lock of its own.

Lock order of an individual price (``set_override``): the STUDENT row, then the GROUP row, then the MEMBERSHIP, every
one FOR NO KEY UPDATE.  The writers that touch both a group and a membership of a student disagree among themselves:
``add_student_to_group`` and the archiving take student -> membership -> group (FOR UPDATE), ``LeaveService.leave``
student -> group -> membership.  They never meet, because each of them starts with the student row (FOR UPDATE /
FOR NO KEY UPDATE) and so excludes every other of them for that student - and the price write, which starts with the
same student lock, joins that exclusion.  Without it the audit row, whose foreign keys take FOR KEY SHARE on the group,
closed a cycle with ``LeaveService.leave`` (PostgreSQL broke it as 40P01).  The group comes before the
membership like in ``set_group_price`` (which holds only the group), so the price write waits for the group before it
holds anything a payment of that membership could be waiting for.  The student's status is read after the three
locks: an archiving that won the student lock is seen (409), never overwritten.  A payment (membership only, then
FOR KEY SHARE on the student) is compatible with all three.  A deadlock that PostgreSQL still finds is a 409
(``_guard``), never a 500.

Impact of a change of the group price (what the confirmation window shows): ``students_following`` (active
students of the group who follow the group price on the day the change reaches them), ``students_with_override``
(who do not) and ``stale_payroll_sheets`` - the saved payroll sheets that the write moves: LEDGER-FREEZE Д - the write is MADE (flushed,
inside its transaction) and the fingerprints of ALL the saved sheets of the centre from the month of the change on are calculated before and after it (``sheet_freeze.SheetFreeze``); a sheet whose
fingerprint differs would turn "данные изменились", and in a CLOSED month it is a 409 ``PERIOD_CLOSED`` for every kind of write (a correction or not; the window says it too, it runs the same write and rolls it back).  Payments already entered never change: the
amount is stored in the payment itself.

Audit trail
-----------
Every write of a group price and of an individual price leaves ONE row in ``group_audit`` (``group_price_set`` /
``membership_price_set``), inserted in the SAME transaction as the price row: both are committed or both are rolled
back, whatever fails in between.  That covers a new row, a same-day correction and "вернуть цену группы" (amount
NULL).  The request that changes nothing - the same amount, note / reason and ``valid_from`` as the row already there
(a double click) - writes no second audit row and does not touch the price row either.  ``snapshot`` (JSONB):

* group price: ``actor_id``, ``group_id``, ``valid_from`` (ISO date), ``old_amount``, ``new_amount``, ``note``,
  ``old_note``, ``corrected`` (the day had a row that was replaced) and ``impact`` (``students_following``,
  ``students_with_override``, ``stale_payroll_sheets`` - the numbers the confirmation window showed);
* individual price: ``actor_id``, ``group_id``, ``membership_id``, ``student_id``, ``valid_from``, ``old_amount``,
  ``old_source`` (``group`` / ``override`` / ``none``), ``new_amount`` (NULL = "the group price again"), ``reason``,
  ``old_reason``, ``corrected``.

``old_amount`` is the price in force on ``valid_from`` just BEFORE the write: the row of that very day that is being
replaced, otherwise the last step before it (NULL if there is none).  For an individual price it is the EFFECTIVE price
of the membership that day, so ``old_source`` says whether it was the group price or an exception (a replaced
"group price again" row falls to the group price).  The trail is read through the ``changes`` of the ``history`` items
(:meth:`PricingService.group_prices`, :meth:`PricingService.override_history`) - money roles only.

Cancelling a SCHEDULED price (:meth:`PricingService.cancel_group_price`, :meth:`PricingService.cancel_override`) DELETES
its row - only a row with ``valid_from`` after the business today, which no payment, status or payroll sheet can depend
on yet.  The invariant "nothing depends on a cancelled row" is strict: a group that already has a lesson (completed or
started, ``group_attendance`` not cancelled) dated on or after the row's ``valid_from`` refuses (409, checked under the
locks, which also keep a lesson from starting meanwhile); one that already acts is a 409 (a new price from the right day corrects it, with the trail above).  It takes
the same locks as the writes (the group; for an individual price student -> group -> membership) and leaves ONE
``group_price_cancelled`` / ``membership_price_cancelled`` row in ``group_audit`` in the same transaction; the
snapshot is that of the write plus ``row_id``, ``valid_from``, ``amount`` and ``note`` / ``reason`` of the deleted row.
The two GETs list the last ``CANCELLED_LIMIT`` of them, newest first, as ``cancelled`` (the row is gone, so the
``changes`` of ``history`` cannot show them).  A cancel racing a write of the same row is clean: the row is taken
under the lock, a second cancel of a row already gone is a 404.

Money never reaches a teacher: the only callers are the endpoints under ``require_payments_access`` and the
services that build money responses.  Logs carry ids and the actor, never amounts.
"""
from __future__ import annotations

import functools
import logging
from contextlib import contextmanager
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from src.models.auth import (
    Group,
    GroupAttendance,
    GroupAudit,
    GroupPrice,
    MembershipPriceOverride,
    OrganizationMember,
    Student,
    StudentGroup,
    User,
)

from . import business_clock as bc
from . import payment_status as ps
from . import payments_texts
from .payments_files import staff_name
from .sheet_freeze import SheetFreeze

logger = logging.getLogger(__name__)

SOURCE_GROUP = "group"
SOURCE_OVERRIDE = "override"
SOURCE_NONE = "none"

ACTION_GROUP_PRICE = "group_price_set"  # group_audit.action of a write of a group price
ACTION_MEMBERSHIP_PRICE = "membership_price_set"  # ... of an individual price (also "the group price again")
ACTION_GROUP_PRICE_CANCELLED = "group_price_cancelled"  # a SCHEDULED group price taken back (its row is deleted)
ACTION_MEMBERSHIP_PRICE_CANCELLED = "membership_price_cancelled"  # ... a scheduled individual price
CANCELLED_LIMIT = 20  # how many cancellations the GETs list
CANCEL_IN_FORCE_MESSAGE = "Нельзя отменить цену, которая уже действует — задайте новую с нужной даты"
CANCEL_LESSONS_MESSAGE = "Нельзя отменить: в группе уже есть проведённые уроки с этой даты — задайте новую цену"

# "Always so": the valid_from of the prices the migration made from the old per-student fees (past months are
# calculated as they were).  Also the earliest day a price can start.
EPOCH = date(2000, 1, 1)
MAX_AHEAD_DAYS = 366  # a price announced up to a year ahead
MAX_MONEY = 10_000_000_000  # the bound of every sum of the payments module
MAX_NOTE = 200
MIN_REASON = 3
MAX_REASON = 200

PRICE_CONFLICT_MESSAGE = "Цену только что изменили. Обновите страницу и повторите."
LEFT_GROUP_MARKER = "left_group"
LEFT_MARKERS = (LEFT_GROUP_MARKER, "return_group")   # LOGIC-A (F13): rows the system writes when a stay is closed / reopened
PRICE_MARKER_MESSAGE = "Эту запись создала система при уходе из группы: её нельзя отменить"
BACKDATE_LIST = 20          # students named by the refusal
IMPACT_ITEMS = 200          # items of the money impact (B3: every student who moves; the rest is counted in ``items_total``)
ARCHIVED_STUDENT_MESSAGE = "Ученик в архиве — сначала верните его"


# ============================================================================
# Errors (mapped to HTTP by the router)
# ============================================================================


class PriceError(Exception):
    status_code = 400
    code: Optional[str] = None

    def __init__(self, message: str, *, code: Optional[str] = None, **extra: Any) -> None:
        self.message = message
        self.extra = extra
        if code:
            self.code = code
        super().__init__(message)

    @property
    def detail(self) -> Any:
        return {"code": self.code, "message": self.message, **self.extra} if self.code else self.message


class PriceNotFound(PriceError):
    status_code = 404


class PriceInvalid(PriceError):
    status_code = 422


class PriceConflict(PriceError):
    status_code = 409


def _guard(method):
    """A deadlock PostgreSQL still finds is a 409 to repeat, never a 500."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except OperationalError as exc:
            if getattr(getattr(exc, "orig", None), "pgcode", None) != "40P01":
                raise
            self.db.rollback()
            logger.warning("deadlock in %s; the request was rolled back", method.__name__)
            raise PriceConflict(PRICE_CONFLICT_MESSAGE, code="PRICE_CONFLICT") from exc

    return wrapper


@contextmanager
def write_guard(db: Session):
    """LEDGER-FREEZE Г1: the catches a price write had on its own commit, for the commit that the check of the money handed out makes AFTER the action (``IssuedWatch(guard=...)``): a unique key of the price that slipped
    through and a deadlock are a 409 ``PRICE_CONFLICT`` to repeat, never a 500."""
    try:
        yield
    except IntegrityError as exc:
        db.rollback()
        logger.info("price write lost a race at the final commit")
        raise PriceConflict(PRICE_CONFLICT_MESSAGE, code="PRICE_CONFLICT") from exc
    except OperationalError as exc:
        if getattr(getattr(exc, "orig", None), "pgcode", None) != "40P01":
            raise
        db.rollback()
        logger.warning("deadlock at the final commit of a price write; the request was rolled back")
        raise PriceConflict(PRICE_CONFLICT_MESSAGE, code="PRICE_CONFLICT") from exc


# ============================================================================
# The rule: books and the effective price
# ============================================================================


def first_price_info(requested: date, valid_from: date, students_unpriced: int) -> Dict[str, Any]:
    """Money-1 B2: what the window says about the FIRST price of a group (the sentence is the server's, LESSONS 109)."""
    moved = valid_from != requested
    if moved:
        text = f"Это первая цена группы: она действует с {valid_from.strftime('%d.%m.%Y')} — с начала идущего периода у учеников, иначе он остался бы без цены"
    elif students_unpriced:
        text = f"Это первая цена группы. У {students_unpriced} {'ученика' if students_unpriced == 1 else 'учеников'} идущий период начался раньше этой даты и останется без цены"
    else:
        text = "Это первая цена группы"
    return {"requested_valid_from": requested, "valid_from": valid_from, "moved": moved, "students_without_price": students_unpriced, "text": text}


def _uuid(value: Any) -> Optional[UUID]:
    if value is None or isinstance(value, UUID):
        return value
    return UUID(str(value))


@dataclass(frozen=True)
class Price:
    """The effective price of a membership on one day.

    ``source``: ``group`` (the price of the group), ``override`` (the individual price), ``none`` (not set).
    ``valid_from`` - the day the row that gave the price started.  ``group_amount`` - the price of the group on
    that day (what the student would pay without the exception; None when the group has no price).  ``reason`` -
    the reason of an individual price.
    """

    amount: Optional[int]
    source: str
    valid_from: Optional[date] = None
    group_amount: Optional[int] = None
    reason: Optional[str] = None
    set_by_name: Optional[str] = None  # who set the individual price in force (``source`` = override)
    scheduled: Optional["ScheduledOverride"] = None  # the nearest FUTURE individual price of the membership (amount None = "the group price again")


NO_PRICE = Price(None, SOURCE_NONE)


@dataclass(frozen=True)
class ScheduledOverride:
    """A future row of the individual price of a membership (``price.scheduled`` of the money rows)."""

    row_id: str
    amount: Optional[int]
    valid_from: date
    reason: Optional[str] = None


class GroupBook:
    """The price history of ONE group: ``at(day)`` is the row with the greatest ``valid_from <= day``."""

    __slots__ = ("_days", "_amounts")

    def __init__(self, steps: Iterable[Tuple[date, int]] = ()) -> None:
        ordered = sorted(steps)
        self._days: List[date] = [day for day, _ in ordered]
        self._amounts: List[int] = [int(amount) for _, amount in ordered]

    def at(self, day: date) -> Optional[Tuple[date, int]]:
        i = bisect_right(self._days, day) - 1
        return None if i < 0 else (self._days[i], self._amounts[i])

    def has_rows(self) -> bool:
        """The history has at least one row (a row that starts in the future counts)."""
        return bool(self._days)

    def starts_after(self, day: date) -> List[date]:
        """The days after ``day`` on which a row of the history begins."""
        return self._days[bisect_right(self._days, day):]

    def with_step(self, valid_from: date, amount: int) -> "GroupBook":
        """The history with one more step (the same day is replaced) - for "what if" calculations."""
        steps = {day: value for day, value in zip(self._days, self._amounts)}
        steps[valid_from] = int(amount)
        return GroupBook(steps.items())


class OverrideBook:
    """The exception history of ONE membership: ``at(day)`` is the row with the greatest ``valid_from <= day``."""

    __slots__ = ("_days", "_rows", "_meta")

    def __init__(self, rows: Iterable[Tuple[date, Optional[int], Optional[str]]] = (),
                 meta: Optional[Dict[date, Tuple[str, Optional[str]]]] = None) -> None:
        ordered = sorted(rows, key=lambda row: row[0])
        self._days: List[date] = [row[0] for row in ordered]
        self._rows: List[Tuple[date, Optional[int], Optional[str]]] = [
            (day, None if amount is None else int(amount), reason) for day, amount, reason in ordered
        ]
        self._meta: Dict[date, Tuple[str, Optional[str]]] = meta or {}  # valid_from -> (row id, name of the author)

    def meta_at(self, day: date) -> Optional[Tuple[str, Optional[str]]]:
        """``(row id, author)`` of the row that ``at(day)`` returns."""
        row = self.at(day)
        return None if row is None else self._meta.get(row[0])

    def next_after(self, day: date) -> Optional[ScheduledOverride]:
        """The nearest row that starts AFTER ``day``."""
        i = bisect_right(self._days, day)
        if i >= len(self._rows):
            return None
        valid_from, amount, reason = self._rows[i]
        found = self._meta.get(valid_from)
        return ScheduledOverride(found[0] if found else "", amount, valid_from, reason)

    def starts_after(self, day: date) -> List[date]:
        """The days after ``day`` on which a row of the history begins."""
        return self._days[bisect_right(self._days, day):]

    def at(self, day: date) -> Optional[Tuple[date, Optional[int], Optional[str]]]:
        i = bisect_right(self._days, day) - 1
        return None if i < 0 else self._rows[i]

    def priced_before(self, day: date) -> bool:
        """``True`` when a row of the history that begins BEFORE ``day`` carries a price (a row «back to the group price» and the markers of a leaving do not)."""
        return any(amount is not None for begins, amount, _ in self._rows if begins < day)


_EMPTY_GROUP = GroupBook()
_EMPTY_OVERRIDES = OverrideBook()


@dataclass
class PriceBooks:
    """The loaded histories of a set of groups and memberships; resolves prices without the database."""

    groups: Dict[UUID, GroupBook] = field(default_factory=dict)
    overrides: Dict[UUID, OverrideBook] = field(default_factory=dict)

    def group_book(self, group_id: Any) -> GroupBook:
        return self.groups.get(_uuid(group_id), _EMPTY_GROUP)

    def override_book(self, membership_id: Any) -> OverrideBook:
        return self.overrides.get(_uuid(membership_id), _EMPTY_OVERRIDES)

    def group_price(self, group_id: Any, day: date) -> Optional[Tuple[date, int]]:
        return self.group_book(group_id).at(day)

    def price(self, membership_id: Any, group_id: Any, day: date) -> Price:
        """THE rule of the effective price (see the module docstring)."""
        group_row = self.group_book(group_id).at(day)
        group_amount = group_row[1] if group_row else None
        book = self.override_book(membership_id)
        override = book.at(day)
        scheduled = book.next_after(day)
        if override is not None and override[1] is not None:
            meta = book.meta_at(day)
            return Price(override[1], SOURCE_OVERRIDE, override[0], group_amount, override[2], meta[1] if meta else None, scheduled)
        if group_row is not None:
            return Price(group_row[1], SOURCE_GROUP, group_row[0], group_amount, scheduled=scheduled)
        return NO_PRICE if scheduled is None else Price(None, SOURCE_NONE, scheduled=scheduled)

    def first_priced_day(self, membership_id: Any, group_id: Any, after: date) -> Optional[date]:
        """Money-1 Д-2: the first day on or after ``after`` on which the membership has a price (the rows of the group and of the membership are the only days a price can appear on); ``None``: never."""
        days = sorted({after, *self.group_book(group_id).starts_after(after), *self.override_book(membership_id).starts_after(after)})
        return next((day for day in days if self.price(membership_id, group_id, day).amount is not None), None)

    def first_group_price(self, group_id: Any, first: date, end: Optional[date] = None) -> Optional[int]:
        """ALGO-64: the price of the GROUP for a period that begins on ``first`` and ends on ``end`` (``None``: no end) by the rule «the first price acts from the beginning»: the row of the group on ``first``, else the earliest row that
        begins in ``(first, end]``; ``None`` when the group has no price in the period.  Only the rows of the GROUP are read (``first_priced_day`` reads the individual ones too: it answers another question)."""
        book = self.group_book(group_id)
        row = book.at(first)
        if row is not None:
            return row[1]
        for day in book.starts_after(first):
            if end is not None and day > end:
                return None
            return book.at(day)[1]
        return None

    def earliest_group_row(self, group_id: Any, day: date) -> bool:
        """LEDGER-FREEZE review П1: a row of the group that begins on ``day`` is the EARLIEST of its book (no row begins before it).  The first price of a book acts from the start of the period that carries it, and
        for a package on every lesson without a price (the rule Г-2): writing or taking back such a row moves the past, not only the days from ``day`` on."""
        return self.group_book(group_id).at(day - timedelta(days=1)) is None

    def no_price_before(self, membership_id: Any, group_id: Any, day: date) -> bool:
        """T4 (09.12): the student has NO price on the day before ``day`` - the very question of the calculation («no price on the first day of the period / on the day of a lesson», ``billing_ledger``).  It covers the earliest row of the book
        (review П1) AND a GAP in the prices of the student (a leaving and a return into a group without a price of its own: the new period has none): a price that begins after the gap gives the lessons of the past a price, so the
        past is measured whole, not from the month of the row."""
        return self.price(membership_id, group_id, day - timedelta(days=1)).amount is None

    def with_override_books(self, books: Dict[UUID, "OverrideBook"]) -> "PriceBooks":
        """The same books with the exception history of some memberships replaced ("what if this exception were written")."""
        return PriceBooks(self.groups, {**self.overrides, **books})

    def with_group_books(self, books: Dict[UUID, GroupBook]) -> "PriceBooks":
        """The same books with some group histories replaced ("what if the price of this group were ...")."""
        return PriceBooks({**self.groups, **books}, self.overrides)


def group_has_no_price(books: PriceBooks, group_id: Any) -> bool:
    """The ONE rule of «the group has no price»: there is not a single row of its price history (a free group, price 0, and a price that starts in the future are NOT «no price»).
    Read from loaded books: the import asks it for every group of a file at once.  (``money_effects.teacher_share_text`` asks the same by one query for one group and ``openings_service`` another question - «is there a price on the first day of THIS row» - both keep their own.)"""
    return not books.group_book(group_id).has_rows()


def load_books(db: Session, group_ids: Iterable[Any], membership_ids: Iterable[Any]) -> PriceBooks:
    """Price history of many groups and memberships in TWO queries (no query per group, student or day)."""
    gids = {_uuid(g) for g in group_ids if g is not None}
    mids = {_uuid(m) for m in membership_ids if m is not None}
    group_steps: Dict[UUID, List[Tuple[date, int]]] = {g: [] for g in gids}
    override_rows: Dict[UUID, List[Tuple[date, Optional[int], Optional[str]]]] = {m: [] for m in mids}
    override_meta: Dict[UUID, Dict[date, Tuple[str, Optional[str]]]] = {m: {} for m in mids}
    if gids:
        for group_id, valid_from, amount in db.query(
            GroupPrice.group_id, GroupPrice.valid_from, GroupPrice.amount
        ).filter(GroupPrice.group_id.in_(gids)):
            group_steps[group_id].append((valid_from, int(amount)))
    if mids:
        # ONE joined query for the rows and the names of their authors (``price.set_by_name``): no query per membership
        for membership_id, valid_from, amount, reason, row_id, first_name, last_name in db.query(
            MembershipPriceOverride.membership_id,
            MembershipPriceOverride.valid_from,
            MembershipPriceOverride.amount,
            MembershipPriceOverride.reason,
            MembershipPriceOverride.id,
            User.first_name,
            User.last_name,
        ).outerjoin(User, User.id == MembershipPriceOverride.created_by).filter(MembershipPriceOverride.membership_id.in_(mids)):
            override_rows[membership_id].append((valid_from, amount, reason))
            override_meta[membership_id][valid_from] = (str(row_id), staff_name(first_name, last_name))
    return PriceBooks(
        {g: GroupBook(steps) for g, steps in group_steps.items()},
        {m: OverrideBook(rows, override_meta[m]) for m, rows in override_rows.items()},
    )


def price_dict(price: Price) -> Dict[str, Any]:
    """The ``price`` object of the money responses."""
    return {
        "amount": price.amount,
        "source": price.source,
        "valid_from": price.valid_from,
        "group_amount": price.group_amount,
        "reason": price.reason,
        "set_by_name": price.set_by_name,
        "scheduled": (
            {"row_id": price.scheduled.row_id, "amount": price.scheduled.amount, "valid_from": price.scheduled.valid_from,
             "reason": price.scheduled.reason} if price.scheduled is not None else None),
    }


# ============================================================================
# Validation
# ============================================================================


def _utcnow() -> datetime:
    return bc.utc_now()   # MN-03 / DM-005: the one clock (``set_clock`` of the tests freezes it)


def check_amount(amount: Any) -> int:
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise PriceInvalid("Сумма должна быть целым числом")
    if amount < 0 or amount > MAX_MONEY:
        raise PriceInvalid(f"Сумма — от 0 до {payments_texts.num(MAX_MONEY)}")
    return amount


def check_valid_from(valid_from: date, today: date) -> date:
    if valid_from < EPOCH:
        raise PriceInvalid("Дата «действует с» слишком далеко в прошлом")
    if valid_from > today + timedelta(days=MAX_AHEAD_DAYS):
        raise PriceInvalid("Дата «действует с» слишком далеко в будущем — не позже чем через год")
    return valid_from


def clean_text(value: Optional[str]) -> Optional[str]:
    value = (value or "").strip()
    return value or None


def unusual_change(old: Optional[int], new: int) -> bool:
    """Money-1 V3 (ОП-08): a price in times - more than twice, less than a half of the price in force, or zero when there was one - is a probable typo (3 000 000 for 300 000)."""
    if old is None or old <= 0 or new == old:
        return False
    return new == 0 or new > 2 * old or new * 2 < old


def unusual_warnings(old: Optional[int], new: int) -> List[Dict[str, str]]:
    return [{"code": "price_unusual", "text": payments_texts.price_unusual_text(int(old), int(new))}] if unusual_change(old, new) else []


def check_correction_reason(reason: Optional[str]) -> str:
    reason = clean_text(reason)
    if reason is None or len(reason) < MIN_REASON:
        raise PriceInvalid(f"Укажите причину исправления — от {MIN_REASON} до {MAX_REASON} символов", code="REASON_REQUIRED", reasonAsked=True)
    if len(reason) > MAX_REASON:
        raise PriceInvalid(f"Причина — не более {MAX_REASON} символов")
    return reason


def check_override_input(amount: Optional[int], reason: Optional[str]) -> Tuple[Optional[int], Optional[str]]:
    """The rules of an individual price: a sum needs a reason of 3..200 characters; "back to the group price" does not."""
    reason = clean_text(reason)
    if amount is None:
        if reason is not None and len(reason) > MAX_REASON:
            raise PriceInvalid(f"Причина — не более {MAX_REASON} символов")
        return None, reason
    check_amount(amount)
    if reason is None or len(reason) < MIN_REASON:
        raise PriceInvalid(
            f"Укажите причину индивидуальной цены — от {MIN_REASON} до {MAX_REASON} символов", code="REASON_REQUIRED", reasonAsked=True
        )
    if len(reason) > MAX_REASON:
        raise PriceInvalid(f"Причина — не более {MAX_REASON} символов")
    return amount, reason


def _audit_role(db: Session, org_id: UUID, actor: UUID) -> str:
    """The ``group_audit.actor_role`` of the author of a price write: his role in the centre (owner / admin - the
    only ones the money guard lets in), else admin (like ``student_archive.actor_role_for_audit``)."""
    role = (
        db.query(OrganizationMember.org_role)
        .filter(
            OrganizationMember.org_id == org_id,
            OrganizationMember.user_id == actor,
            OrganizationMember.is_active.is_(True),
        )
        .scalar()
    )
    if role in ("owner", "admin"):
        return role
    return "admin"


def _add_audit(
    db: Session,
    *,
    org_id: UUID,
    group_id: UUID,
    teacher_id: Optional[UUID],
    actor: UUID,
    action: str,
    snapshot: Dict[str, Any],
    at: datetime,
) -> GroupAudit:
    """The audit row of a price write.  Flushed, never committed: it lives and dies with the transaction of the write."""
    row = GroupAudit(
        org_id=org_id,
        group_id=group_id,
        actor_id=actor,
        actor_role=_audit_role(db, org_id, actor),
        action=action,
        assigned_teacher_id=teacher_id,
        snapshot=snapshot,
        created_at=at,
    )
    db.add(row)
    db.flush()
    return row


def enrolment_override_start(pay_from: Optional[date], today: date) -> date:
    """Money-1 С2: the day an individual price given WITH the enrolment begins - the day he is charged from when that is earlier than today (else the period from «Оплата с» would be charged by the
    group price).  Р3-1: a returning student's «Оплата с» is never before the day after his earlier stay (``billing_start.check_pay_from_after_stay``), so his older rows can not lie after it."""
    return min(pay_from, today) if pay_from is not None else today


def write_override_measured(db: Session, org_id: Any, membership: Any, actor_id: Optional[str], *, amount: Optional[int], valid_from: date, reason: Optional[str]) -> MembershipPriceOverride:
    """T4 (09.12): ``write_override`` of an individual price in the road of a transfer to the SAME group (and the like): a price that has no price before it moves the past - the saved sheets are measured whole and a closed month
    refuses with the ONE refusal ``PERIOD_CLOSED`` (the caller rolls back); a price with a price before it is written as before.  Inside the caller's transaction."""
    books = load_books(db, [membership.group_id], [membership.id])
    freeze = SheetFreeze(db, org_id, None).start() if amount is not None and books.no_price_before(membership.id, membership.group_id, valid_from) else None
    row = write_override(db, membership.id, actor_id, amount=amount, valid_from=valid_from, reason=reason)
    if freeze is not None:
        db.flush()
        freeze.measure()
        PricingService(db)._refuse_closed(freeze.closed(), org_id, actor_id)
    return row


def write_override(
    db: Session,
    membership_id: Any,
    actor_id: Optional[str],
    *,
    amount: Optional[int],
    valid_from: date,
    reason: Optional[str],
    seen_before: Optional[datetime] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> MembershipPriceOverride:
    """Insert (or, for the same day, replace) an exception row inside the caller's transaction, with its audit row.

    The caller holds the lock of the membership and has validated the input (:func:`check_override_input`).
    ``seen_before`` - the instant the request was made: a row of that day written at or after it is one the caller
    has not seen (somebody wrote it while this request waited for the lock) - 409, unless it says the same thing.
    The same ``amount`` and ``reason`` as the row of that day is a repeated request: nothing is written, no audit row.
    Otherwise ONE ``membership_price_set`` row goes to ``group_audit`` (module docstring) in the caller's
    transaction.  Nothing is committed here; a write without an author is refused (the trail has no row without one).
    """
    actor = _uuid(actor_id)
    if actor is None:
        raise ValueError("A price write needs its author: the audit trail has no row without an actor")
    mid = _uuid(membership_id)
    row = (
        db.query(MembershipPriceOverride)
        .filter(MembershipPriceOverride.membership_id == mid, MembershipPriceOverride.valid_from == valid_from)
        .first()
    )
    if row is not None:
        if row.amount == amount and (row.reason or None) == (reason or None):
            return row  # the same request twice: nothing changes, nothing to audit
        if seen_before is not None and row.created_at is not None and row.created_at >= seen_before:
            raise PriceConflict(PRICE_CONFLICT_MESSAGE, code="PRICE_CONFLICT")
    ctx = (
        db.query(StudentGroup.group_id, StudentGroup.student_id, Group.org_id, Group.teacher_id)
        .join(Group, Group.id == StudentGroup.group_id)
        .filter(StudentGroup.id == mid)
        .first()
    )
    if ctx is None:
        raise PriceNotFound("Членство не найдено")
    # what the membership paid that day before this write (the row being replaced is part of the books)
    old = load_books(db, [ctx.group_id], [mid]).price(mid, ctx.group_id, valid_from)
    corrected, old_reason = row is not None, (row.reason if row is not None else None)
    now = _utcnow()
    if row is not None:
        row.amount, row.reason, row.created_by, row.created_at = amount, reason, actor, now
    else:
        row = MembershipPriceOverride(
            membership_id=mid, amount=amount, valid_from=valid_from, reason=reason, created_by=actor, created_at=now
        )
        db.add(row)
    db.flush()
    _add_audit(
        db,
        org_id=ctx.org_id,
        group_id=ctx.group_id,
        teacher_id=ctx.teacher_id,
        actor=actor,
        action=ACTION_MEMBERSHIP_PRICE,
        snapshot={
            "actor_id": str(actor),
            "group_id": str(ctx.group_id),
            "membership_id": str(mid),
            "student_id": str(ctx.student_id),
            "valid_from": valid_from.isoformat(),
            "old_amount": old.amount,
            "old_source": old.source,
            "old_reason": old_reason,
            "new_amount": amount,
            "reason": reason,
            "corrected": corrected,
            **(extra or {}),                      # Money-1 R3 Д6: the reason and the number of the students released from the block of the payments
        },
        at=now,
    )
    return row


def cancel_rows_after(db: Session, membership_id: Any, actor_id: str, day: date, *, markers: bool, why: str) -> int:
    """Money-1 G3M Р3-1б: a stay that is closed (or re-opened) takes back the rows of the price book that no longer belong to it, inside the
    caller's transaction: the rows dated AFTER ``day`` that are not system markers (``markers=False``: the scheduled prices of the stay that
    ends), or only the ``left_group`` marker of the earlier leave (``markers=True``: the stay is re-opened before the day the marker lies on).
    Each deleted row leaves ONE ``membership_price_cancelled`` audit row (as the cancellation of a scheduled price), with ``why`` in the snapshot.
    No lessons check: the stay that ends has no lesson after ``day`` for the row to be tied to.  Returns the count."""
    actor, mid = _uuid(actor_id), _uuid(membership_id)
    if actor is None:
        raise ValueError("A price write needs its author: the audit trail has no row without an actor")

    def mine(row: MembershipPriceOverride) -> bool:
        return row.amount is None and row.reason == LEFT_GROUP_MARKER if markers else (row.reason or "") not in LEFT_MARKERS

    rows = [r for r in db.query(MembershipPriceOverride)
            .filter(MembershipPriceOverride.membership_id == mid, MembershipPriceOverride.valid_from > day)
            .order_by(MembershipPriceOverride.valid_from).all() if mine(r)]
    if not rows:
        return 0
    ctx = (
        db.query(StudentGroup.group_id, StudentGroup.student_id, Group.org_id, Group.teacher_id)
        .join(Group, Group.id == StudentGroup.group_id).filter(StudentGroup.id == mid).first()
    )
    if ctx is None:
        raise PriceNotFound("Членство не найдено")
    now = _utcnow()
    for row in rows:
        snapshot = {
            "actor_id": str(actor), "group_id": str(ctx.group_id), "membership_id": str(mid), "student_id": str(ctx.student_id),
            "row_id": str(row.id), "valid_from": row.valid_from.isoformat(), "amount": None if row.amount is None else int(row.amount),
            "reason": row.reason, "cancelled_because": why,
        }
        db.delete(row)
        db.flush()
        _add_audit(db, org_id=ctx.org_id, group_id=ctx.group_id, teacher_id=ctx.teacher_id, actor=actor,
                   action=ACTION_MEMBERSHIP_PRICE_CANCELLED, snapshot=snapshot, at=now)
    return len(rows)


# ============================================================================
# Service
# ============================================================================


class PricingService:
    def __init__(self, db: Session) -> None:
        self.db = db

    # ---------------------------------------------------------------- reading

    def _group(self, org_id: str, group_id: UUID, *, lock: bool = False) -> Group:
        query = self.db.query(Group).filter(Group.id == group_id, Group.org_id == org_id)
        if lock:
            # FOR NO KEY UPDATE: exclusive among price writers (and the FOR UPDATE of the membership changes), but
            # the FOR KEY SHARE of inserts that point at the group (attendance, payments) does not wait for it.
            query = query.with_for_update(of=Group, key_share=True).populate_existing()
        group = query.first()
        if group is None:
            raise PriceNotFound("Группа не найдена")
        return group

    def _label(self, org_id: str) -> Tuple[str, str]:
        """``(period_mode, price_label)``: what the sum means in this centre."""
        from .payments_service import PaymentService  # lazy: pulls in the status maths

        mode = PaymentService(self.db).get_settings(org_id).period_mode
        return mode, ("Цена в месяц" if mode == ps.CALENDAR else "Цена пакета")

    def _names(self, ids: Iterable[Optional[UUID]]) -> Dict[UUID, Optional[str]]:
        wanted = {i for i in ids if i}
        if not wanted:
            return {}
        return {
            u.id: staff_name(u.first_name, u.last_name)
            for u in self.db.query(User).filter(User.id.in_(wanted)).all()
        }

    def _audit_by_day(
        self, group_id: UUID, action: str, *, membership_id: Optional[UUID] = None
    ) -> Tuple[Dict[Optional[str], List[GroupAudit]], Dict[UUID, Optional[str]]]:
        """The audit rows of ``action`` of a group (of one membership), newest first, keyed by the ``valid_from`` (ISO
        date) of their snapshot - and the names of their authors.  Two queries however many rows there are."""
        query = self.db.query(GroupAudit).filter(GroupAudit.group_id == group_id, GroupAudit.action == action)
        if membership_id is not None:
            query = query.filter(GroupAudit.snapshot["membership_id"].astext == str(membership_id))
        by_day: Dict[Optional[str], List[GroupAudit]] = {}
        rows = query.order_by(GroupAudit.created_at.desc(), GroupAudit.id.desc()).all()
        for row in rows:
            by_day.setdefault((row.snapshot or {}).get("valid_from"), []).append(row)
        return by_day, self._names(row.actor_id for row in rows)

    def _cancelled(self, group_id: UUID, action: str, *, membership_id: Optional[UUID] = None) -> List[Dict[str, Any]]:
        """The last ``CANCELLED_LIMIT`` cancellations of ``action`` of a group (of one membership), newest first."""
        query = self.db.query(GroupAudit).filter(GroupAudit.group_id == group_id, GroupAudit.action == action)
        if membership_id is not None:
            query = query.filter(GroupAudit.snapshot["membership_id"].astext == str(membership_id))
        rows = query.order_by(GroupAudit.created_at.desc(), GroupAudit.id.desc()).limit(CANCELLED_LIMIT).all()
        names = self._names(row.actor_id for row in rows)
        out = []
        for row in rows:
            snap = row.snapshot or {}
            item = {
                "at": row.created_at.isoformat() if row.created_at else None,
                "actor_name": names.get(row.actor_id),
                "amount": snap.get("amount"),
                "valid_from": snap.get("valid_from"),
            }
            key = "reason" if membership_id is not None else "note"
            item[key] = snap.get(key)
            out.append(item)
        return out

    def group_prices(self, org_id: str, group_id: UUID) -> Dict[str, Any]:
        """``current`` (on the business today) and the whole ``history`` of a group, newest first.

        Every ``history`` item carries ``changes`` - the audit trail of THAT ``valid_from`` (``group_audit``, action
        ``group_price_set``), newest first: ``at`` (naive UTC, ISO), ``actor_name``, ``old_amount`` (in force on that
        day before the write; null - none), ``new_amount`` and ``note``.  The first item is the write that created the
        row, the next ones are its corrections; a row made by the migration has none.  ``cancelled`` (top level) lists the
        last scheduled prices that were taken back - ``at``, ``actor_name``, ``amount``, ``valid_from``, ``note``.
        Money roles only: the endpoint is under ``require_payments_access``."""
        group = self._group(org_id, group_id)
        today = ps.business_today()
        rows = (
            self.db.query(GroupPrice)
            .filter(GroupPrice.group_id == group.id)
            .order_by(GroupPrice.valid_from.desc())
            .all()
        )
        book = GroupBook((r.valid_from, r.amount) for r in rows)
        current = book.at(today)
        names = self._names(r.created_by for r in rows)
        mode, label = self._label(org_id)
        by_day = {r.valid_from: r for r in rows}
        trail, trail_names = self._audit_by_day(group.id, ACTION_GROUP_PRICE)
        return {
            "group_id": str(group.id),
            "group_name": group.name,
            "as_of": today.isoformat(),
            "period_mode": mode,
            "price_label": label,
            "cancelled": self._cancelled(group.id, ACTION_GROUP_PRICE_CANCELLED),
            "current": (
                {
                    "amount": current[1],
                    "valid_from": current[0],
                    "note": by_day[current[0]].note,
                }
                if current
                else None
            ),
            "history": [
                {
                    "id": str(r.id),
                    "amount": int(r.amount),
                    "valid_from": r.valid_from,
                    "note": r.note,
                    "created_by": str(r.created_by) if r.created_by else None,
                    "created_by_name": names.get(r.created_by),
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "is_current": bool(current and r.valid_from == current[0]),
                    "is_future": r.valid_from > today,
                    "changes": [
                        {
                            "at": a.created_at.isoformat() if a.created_at else None,
                            "actor_name": trail_names.get(a.actor_id),
                            "old_amount": a.snapshot.get("old_amount"),
                            "new_amount": a.snapshot.get("new_amount"),
                            "note": a.snapshot.get("note"),
                        }
                        for a in trail.get(r.valid_from.isoformat(), [])
                    ],
                }
                for r in rows
            ],
        }

    def _membership(self, org_id: str, membership_id: UUID, *, lock: bool = False) -> StudentGroup:
        query = (
            self.db.query(StudentGroup)
            .join(Student, Student.id == StudentGroup.student_id)
            .join(Group, Group.id == StudentGroup.group_id)
            .filter(StudentGroup.id == membership_id, Student.org_id == org_id, Group.org_id == org_id)
        )
        if lock:
            # FOR NO KEY UPDATE, like every other writer of the money of a membership (see PaymentService._membership)
            query = query.with_for_update(of=StudentGroup, key_share=True).populate_existing()
        membership = query.first()
        if membership is None:
            raise PriceNotFound("Членство не найдено")
        return membership

    def override_history(self, org_id: str, membership_id: UUID) -> Dict[str, Any]:
        """The exception history of a membership (newest first) and the price it has today.

        Every ``history`` item carries ``changes`` - the audit trail of THAT ``valid_from`` (``group_audit``, action
        ``membership_price_set``), newest first: ``at``, ``actor_name``, ``old_amount`` and ``old_source`` (the
        EFFECTIVE price of the membership that day before the write and where it came from: ``group`` / ``override``
        / ``none``), ``new_amount`` (null - "the group price again") and ``reason``.  ``cancelled`` (top level): the last
        scheduled individual prices that were taken back (``at``, ``actor_name``, ``amount``, ``valid_from``, ``reason``).
        Money roles only."""
        membership = self._membership(org_id, membership_id)
        today = ps.business_today()
        rows = (
            self.db.query(MembershipPriceOverride)
            .filter(MembershipPriceOverride.membership_id == membership.id)
            .order_by(MembershipPriceOverride.valid_from.desc())
            .all()
        )
        books = load_books(self.db, [membership.group_id], [membership.id])
        current = books.override_book(membership.id).at(today)
        names = self._names(r.created_by for r in rows)
        mode, label = self._label(org_id)
        trail, trail_names = self._audit_by_day(
            membership.group_id, ACTION_MEMBERSHIP_PRICE, membership_id=membership.id
        )
        return {
            "membership_id": str(membership.id),
            "group_id": str(membership.group_id),
            "as_of": today.isoformat(),
            "period_mode": mode,
            "price_label": label,
            "cancelled": self._cancelled(membership.group_id, ACTION_MEMBERSHIP_PRICE_CANCELLED, membership_id=membership.id),
            "price": price_dict(books.price(membership.id, membership.group_id, today)),
            "history": [
                {
                    "id": str(r.id),
                    "amount": None if r.amount is None else int(r.amount),
                    "valid_from": r.valid_from,
                    "reason": r.reason,
                    "created_by": str(r.created_by) if r.created_by else None,
                    "created_by_name": names.get(r.created_by),
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "is_current": bool(current and r.valid_from == current[0]),
                    "is_future": r.valid_from > today,
                    "changes": [
                        {
                            "at": a.created_at.isoformat() if a.created_at else None,
                            "actor_name": trail_names.get(a.actor_id),
                            "old_amount": a.snapshot.get("old_amount"),
                            "old_source": a.snapshot.get("old_source"),
                            "new_amount": a.snapshot.get("new_amount"),
                            "reason": a.snapshot.get("reason"),
                        }
                        for a in trail.get(r.valid_from.isoformat(), [])
                    ],
                }
                for r in rows
            ],
        }

    # ----------------------------------------------------------------- impact

    def impact(
        self,
        org_id: str,
        group: Group,
        amount: int,
        valid_from: date,
        today: date,
        *,
        owner_view: bool,
    ) -> Dict[str, Any]:
        """What a price of ``amount`` from ``valid_from`` would touch (writes nothing).

        Students are counted on the day the change reaches them, ``max(valid_from, today)``: active students of
        the group (not archived) who follow the group price, and who carry an individual price.  ``owner_view``
        adds the list of the sheets (payroll is the owner's alone); the count is always given.
        """
        rows = (
            self.db.query(StudentGroup.id)
            .join(Student, Student.id == StudentGroup.student_id)
            .filter(
                StudentGroup.group_id == group.id,
                StudentGroup.is_active.is_(True),
                Student.org_id == org_id,
                Student.status != "archived",
            )
            .all()
        )
        ids = [r[0] for r in rows]
        books = load_books(self.db, [group.id], ids)
        reach = max(valid_from, today)
        with_override = sum(
            1 for mid in ids if (o := books.override_book(mid).at(reach)) is not None and o[1] is not None
        )
        return {
            "students_following": len(ids) - with_override,
            "students_with_override": with_override,
            "stale_payroll_sheets": 0,          # LEDGER-FREEZE Д: the sheets a write moves are MEASURED by the write itself (``measured``), the window gets them from the real write inside a rolled-back transaction
            "stale_sheets": [],
        }

    @staticmethod
    def measured(impact: Dict[str, Any], changed: List[Dict[str, Any]], owner_view: bool) -> None:
        """The sheets the write moved (``SheetFreeze.measure``) into ``impact``: the count for everybody, the list for the owner alone."""
        impact["stale_payroll_sheets"] = len(changed)
        impact["stale_sheets"] = [{"sheet_id": c["sheet_id"], "month": c["month"], "teacher_id": c["teacher_id"], "teacher_name": c["teacher_name"]} for c in changed] if owner_view else []

    # --------------------------------------------- LOGIC-A: the money effect of a price (decision 4)

    def _money_ids(self, org_id: str, *, group_id: Optional[UUID] = None, membership_id: Optional[UUID] = None) -> List[UUID]:
        """The memberships a price touches: the active ones (student not archived) and the closed ones that carry money."""
        from sqlalchemy import exists, or_

        query = (
            self.db.query(StudentGroup.id)
            .join(Student, Student.id == StudentGroup.student_id)
            .join(Group, Group.id == StudentGroup.group_id)
            .filter(Student.org_id == org_id, Group.org_id == org_id)
        )
        if membership_id is not None:
            query = query.filter(StudentGroup.id == membership_id)
        else:
            from src.models.auth import MembershipTransfer, StudentPayment, StudentRefund, StudentWriteoff

            money = or_(*(
                exists().where((model.membership_id == StudentGroup.id) & (model.voided_at.is_(None)))
                for model in (StudentPayment, StudentWriteoff, StudentRefund)
            ), exists().where((MembershipTransfer.to_membership_id == StudentGroup.id) & (MembershipTransfer.voided_at.is_(None))))
            query = query.filter(
                StudentGroup.group_id == group_id,
                or_((StudentGroup.is_active.is_(True)) & (Student.status != "archived"), money),
            )
        return [r[0] for r in query.all()]

    def _lock_memberships(self, ids: Sequence[UUID]) -> None:
        """a row lock (``key_share``, as ``_lock_family``) on the memberships, ascending id (the order of ``PaymentService._lock_family``)."""
        if ids:
            self.db.query(StudentGroup.id).filter(StudentGroup.id.in_(list(ids))).order_by(StudentGroup.id).with_for_update(key_share=True).all()

    def money_impact(
        self, org_id: str, ids: Sequence[UUID], *, what_if, valid_from: date, today: date, first_price: bool = False,
    ) -> Tuple[Dict[str, Any], List[Dict[str, str]], List[Dict[str, str]]]:
        """``(PriceImpactMoney as a dict, memberships that are BLOCKED, memberships whose forgiveness would become an advance)`` - the ledger "what if" before / after.

        ``what_if(books) -> books``: the price books with the change.  A membership is blocked when the price is backdated, it already has
        money (a payment, a write-off, a refund, a transfer in) and the change alters what was CHARGED for periods that have begun
        (``first_price``: the very first price of a group is never blocked - there was nothing to rewrite, the period was free by mistake).

        Money-1 B3: the account is read on the day the change REACHES the students, ``as_of = max(valid_from, today)`` - a price announced for 01.12 says what 01.12 does to a package paid
        in advance (12 -> 10 lessons, ДЫРА-01: the window used to read the account TODAY and said «ничего не меняется»); a backdated price is read today as before.  Every student who
        moves is listed (up to ``IMPACT_ITEMS``) with the debt, the advance, «оплачено до» and the lessons of a package before -> after and a sentence; the students with an
        individual price are listed apart (their price does not follow the group).

        Б11.11 п. 1: a backdated change that makes a period cheaper where an OLDER forgiveness stays and pushes the money out (``bl.forgiveness_became_money``, by places: the forgiven debt becomes the money of the family or pays a later month) - those memberships are the
        third answer (a correction of a «typo» is refused for them: ``refuse_forgiveness_to_advance``)."""
        from dataclasses import replace

        from . import billing_ledger as bl
        from . import ledger_service as ls
        from . import money_whatif as mw
        from .payments_files import person_name

        ids = list(ids)
        backdated = valid_from < today
        reach = max(valid_from, today)
        empty = {"memberships_with_new_debt": 0, "debt_delta": 0, "memberships_with_less_advance": 0, "advance_delta": 0,
                 "days_lost_total": 0, "lessons_lost_total": 0, "next_period_students": 0, "next_period_delta_total": 0, "backdated": backdated, "as_of": reach, "items_total": 0,
                 "truncated": False, "text": mw.summary_text(0, 0, 0, 0), "items": [], "override_students": [], "override_total": 0, "override_truncated": False}
        if not ids:
            return empty, [], []
        old_loader = ls.LedgerLoader(self.db, str(org_id), today)
        old_loader.load_facts(ids)
        new_loader = ls.LedgerLoader(self.db, str(org_id), today)
        new_loader.load_facts(ids)
        new_loader.books = what_if(new_loader.books)
        items, blocked, overrides, converted = [], [], [], []
        new_debt = less_adv = days_lost = lessons_lost = next_count = 0
        debt_delta = advance_delta = next_delta = 0
        for mid in ids:
            if mid not in old_loader.members:
                continue
            inp_old, inp_new = old_loader.build_input(mid), new_loader.build_input(mid)
            if reach != today:
                inp_old, inp_new = replace(inp_old, today=reach), replace(inp_new, today=reach)
            before, after = bl.run_ledger(inp_old), bl.run_ledger(inp_new)
            membership, student, _group, _t = old_loader.members[mid]
            has_money = bool(inp_old.credits or inp_old.outflows)
            name = person_name(student.last_name, student.first_name) or "—"
            if backdated and has_money and after.charged != before.charged and not first_price:
                blocked.append({"membership_id": str(mid), "student_name": name})
            if backdated and bl.forgiveness_became_money(before, after):                      # Б11.11 п. 1: by PLACES - a place gets cheaper and the older forgiveness stays on it and pushes the money out (to the advance or to a later month)
                converted.append({"membership_id": str(mid), "student_name": name})
            price_new = new_loader.books.price(mid, membership.group_id, reach)
            if price_new.source == SOURCE_OVERRIDE and price_new.amount is not None and membership.is_active:
                group_before = old_loader.books.price(mid, membership.group_id, reach).group_amount
                if group_before != price_new.group_amount:
                    overrides.append({"membership_id": str(mid), "student_name": name, "price": price_new.amount, "group_price_before": group_before,
                                      "group_price_after": price_new.group_amount, "reason": price_new.reason,
                                      "difference_after": None if price_new.group_amount is None else price_new.amount - price_new.group_amount})
            lost = 0
            if before.covered_through and after.covered_through and after.covered_through < before.covered_through:
                lost = (before.covered_through - after.covered_through).days
            snap_before, snap_after = mw.snapshot(before), mw.snapshot(after)
            nxt = mw.next_period(inp_old, inp_new, reach, today) if membership.is_active else None     # R3 №4: the student who pays in time and whose NEXT period costs another sum
            if not mw.changed(snap_before, snap_after) and nxt is None:
                continue
            if after.debt > before.debt:
                new_debt += 1
                debt_delta += after.debt - before.debt
            if after.advance < before.advance or lost:
                less_adv += 1
                advance_delta += min(0, after.advance - before.advance)
                days_lost += lost
            lb, la = snap_before["lessons"], snap_after["lessons"]
            if lb and la and la["covered"] < lb["covered"]:
                lessons_lost += lb["covered"] - la["covered"]
            if nxt:
                next_count += 1
                next_delta += nxt["difference"]
            items.append(mw.item(mid, name, snap_before, snap_after, has_money=has_money, on=reach, next_period=nxt))
        items.sort(key=lambda i: (-(i["debt_after"] - i["debt_before"]), i["advance_after"] - i["advance_before"], i["student_name"]))
        overrides.sort(key=lambda i: i["student_name"])
        return {"memberships_with_new_debt": new_debt, "debt_delta": debt_delta, "memberships_with_less_advance": less_adv,
                "advance_delta": advance_delta, "days_lost_total": days_lost, "lessons_lost_total": lessons_lost, "next_period_students": next_count, "next_period_delta_total": next_delta,
                "backdated": backdated, "as_of": reach, "items_total": len(items), "truncated": len(items) > IMPACT_ITEMS,
                "text": mw.summary_text(len(items), debt_delta, advance_delta, days_lost, lessons_lost, next_count, next_delta),
                "items": items[:IMPACT_ITEMS], "override_students": overrides[:IMPACT_ITEMS], "override_total": len(overrides), "override_truncated": len(overrides) > IMPACT_ITEMS}, blocked, converted

    def _running_periods_without_price(self, org_id: str, ids: Sequence[UUID], today: date, valid_from: Optional[date] = None) -> Tuple[Optional[date], int]:
        """``(the earliest first billable day of the period that is running and has no price, how many students have such a period)`` - the day the FIRST price of a group must reach back to.

        Calendar modes: the first billable day of the running period (a period or a cell of the shared month that has begun and has not ended; its price is looked up on that day).  A package: the
        first lesson of the package in progress (the lessons held since the last full package; a price that begins later leaves them free).  The students who left, and the students with an individual
        price (their running period has one), are not counted."""
        from . import billing_ledger as bl
        from . import ledger_service as ls

        if not ids:
            return None, 0
        loader = ls.LedgerLoader(self.db, str(org_id), today)
        loader.load_facts(list(ids))
        starts: List[date] = []
        for mid in ids:
            if mid not in loader.members or not loader.members[mid][0].is_active:
                continue
            ledger = bl.run_ledger(loader.build_input(mid))
            running = [s for s in ledger.segments if s.kind == "period" and s.unpriced and s.begun and not s.ended
                       and (valid_from is None or valid_from <= today or s.period_end < valid_from)]       # Г-2: a price that begins inside the period prices it (the ledger)
            if running:
                starts.append(min((s.days[0] if s.days else s.period_start) for s in running))
            elif ledger.lessons is not None and ledger.lessons.package_size and ledger.mode == bl.LESSONS and ledger.counted:
                size = ledger.lessons.package_size
                position = len(ledger.counted) % size
                if position:
                    starts.append(ledger.counted[-position].day)
        return (min(starts) if starts else None), len(starts)

    @staticmethod
    def _refuse_forgiveness_to_advance(converted: List[Dict[str, str]]) -> None:
        """Б11.8 п. 9: a correction of a «typo» of a price backdated is refused when for at least one student it turns a forgiven debt into an advance (409, the list of the students)."""
        if converted:
            n = len(converted)
            raise PriceConflict(
                f"У {n} {payments_texts.plural(n, 'ученика', 'учеников', 'учеников')} исправление превратит прощённый долг в переплату. Сначала отмените прощение долга, затем исправьте цену.",
                code="PRICE_CORRECTION_FORGIVENESS", count=n, students=converted[:BACKDATE_LIST])

    @staticmethod
    def _refuse_backdate(blocked: List[Dict[str, str]]) -> None:
        if not blocked:
            return
        names = ", ".join(b["student_name"] for b in blocked[:3]) + ("…" if len(blocked) > 3 else "")
        raise PriceConflict(
            f"Нельзя изменить цену задним числом: у {len(blocked)} {'ученика' if len(blocked) == 1 else 'учеников'} уже есть оплаты за период, "
            f"который это затронет ({names}). Разницу за прошлое закройте прощением или возвратом.",
            code="PRICE_BACKDATE_WITH_PAYMENTS", students=blocked[:BACKDATE_LIST], can_correct=True)    # Money-1 V3: the window offers «Исправляю опечатку»

    # ----------------------------------------------------------------- writing

    def _check_age(self, org_id: str, actor_id: str, valid_from: date, today: date) -> None:
        """R3b В4 / R3c Г2: a price that begins more than 7 days ago re-counts the money of the past - the owner's, by the SAME function as an old payment; the role is the one of the live membership of the author."""
        from .payments_service import PaymentService

        service = PaymentService(self.db)
        service._check_backdate(valid_from, today, service.role_of(org_id, actor_id), changing=False)

    @_guard
    def set_group_price(
        self,
        org_id: str,
        group_id: UUID,
        actor_id: str,
        *,
        amount: int,
        valid_from: Optional[date] = None,
        note: Optional[str] = None,
        dry_run: bool = False,
        owner_view: bool = False,
        commit: bool = True,
        confirm_unusual: bool = False,
        correction: bool = False,
        correction_reason: Optional[str] = None,
        lock: bool = True,
        first_price_of_new_group: bool = False,
        skip_backdate_refusal: bool = False,
    ) -> Dict[str, Any]:
        """Set the price of a group from a day (default: today).  ``commit=False`` (R3 code №7): the caller owns the transaction (the creation of a group with a price) - it is flushed, not committed, and a failure rolls EVERYTHING back.  A past day is allowed - the impact says what it
        touches.  The same day again corrects the amount of that day; a row of that day written by somebody else
        while this request waited for the lock is a 409 ``PRICE_CONFLICT`` (see the module docstring).  The same
        amount and note as the row of that day (a double click) change nothing and leave no audit row; every other
        write leaves one ``group_price_set`` row in ``group_audit``, committed with the price.  ``dry_run``: only the
        impact, nothing is written and no lock is taken."""
        requested_at = _utcnow()
        today = ps.business_today()
        amount = check_amount(amount)
        valid_from = check_valid_from(valid_from or today, today)
        if not first_price_of_new_group:        # R3d Д1: a group that is being created has no past to re-count - its first price is not checked by the age (the creation asks for it explicitly)
            self._check_age(org_id, actor_id, valid_from, today)
        note = clean_text(note)
        if note is not None and len(note) > MAX_NOTE:
            raise PriceInvalid(f"Примечание — не более {MAX_NOTE} символов")
        try:
            locking = lock and not dry_run          # Money-1 R3 К2: the window (and the measurement of its effect, ``lock=False``) takes NO row lock - a payment of the group never waits for a preview
            group = self._group(org_id, group_id, lock=locking)
            money_ids = self._money_ids(org_id, group_id=group.id)
            if locking:       # m4: the family locks (the memberships of the group, ascending id - the order every money write takes) BEFORE the what-if
                self._lock_memberships(money_ids)
            # Money-1 B2 (B1 of the devil, ДЫРА-04): the FIRST price of a group acts from the start of the period that is running for each student - a period without a price on its first day
            # is not charged, so «с сегодня» used to make the running month free (and to forbid the correction: PRICE_BACKDATE_WITH_PAYMENTS)
            first_price = self.db.query(GroupPrice.id).filter(GroupPrice.group_id == group.id).first() is None
            requested_from = valid_from
            unpriced_now = 0
            if first_price:
                running_from, unpriced_now = self._running_periods_without_price(org_id, money_ids, today, valid_from)
                if running_from is not None and valid_from <= today:
                    valid_from = check_valid_from(min(valid_from, running_from), today)
            in_force = None if first_price else self.db.query(GroupPrice).filter(GroupPrice.group_id == group.id, GroupPrice.valid_from <= valid_from).order_by(GroupPrice.valid_from.desc()).first()
            warnings = unusual_warnings(None if in_force is None else int(in_force.amount), amount)
            if warnings and not dry_run and not confirm_unusual:       # Money-1 V3: «Вы уверены: 3 000 000 сум?» - the window asks first (dry_run answers ``warnings``), the server refuses the write without the yes
                raise PriceConflict(warnings[0]["text"], code="PRICE_UNUSUAL", old=int(in_force.amount), new=amount)
            impact = self.impact(org_id, group, amount, valid_from, today, owner_view=owner_view)
            impact["warnings"] = warnings
            if first_price:
                impact["first_price"] = first_price_info(requested_from, valid_from, unpriced_now)
            book = load_books(self.db, [group.id], []).group_book(group.id).with_step(valid_from, amount)
            money, blocked, converted = self.money_impact(
                org_id, money_ids, valid_from=valid_from, today=today, first_price=first_price,
                what_if=lambda books: books.with_group_books({group.id: book}))
            impact["money"] = money
            released = len(blocked) if correction else 0
            if correction:                          # Money-1 V3 (ДП-02): a typo corrected backdated although the students have payments - with a reason; the window already showed every student «было -> станет»
                same_day = self.db.query(GroupPrice).filter(GroupPrice.group_id == group.id, GroupPrice.valid_from == valid_from).first()       # R3 Д6 (a): only the correction of a record of the SAME day with another sum
                if same_day is None or int(same_day.amount) == amount:
                    raise PriceInvalid("Исправить можно только цену с той же датой «действует с» и другой суммой: для новой цены укажите новую дату", code="CORRECTION_NOT_APPLICABLE")
                self._refuse_forgiveness_to_advance(converted)                                                                                  # Б11.8 п. 9
                correction_reason = check_correction_reason(correction_reason) if not dry_run else clean_text(correction_reason)           # (в)
                impact["correction"] = {"students": released, "reason": correction_reason}
                blocked = []
            if not skip_backdate_refusal:           # ALGO-72 А8: only the rolled-back measure of the window skips it (it asks «is a closed month moved?» before «are there payments?»)
                self._refuse_backdate(blocked)      # LOGIC-A: a backdated price that rewrites charged periods with money in them
            if dry_run:
                self.db.rollback()
                return {"dry_run": True, "impact": impact, "current": None, "history": None}
            earliest = self.db.query(GroupPrice.id).filter(GroupPrice.group_id == group.id, GroupPrice.valid_from < valid_from).first() is None          # review П1: the earliest row of the book moves the PAST (the first price acts from the start of the period / on every lesson without a price)
            freeze = None if first_price_of_new_group else SheetFreeze(self.db, org_id, None if earliest else valid_from).start()          # LEDGER-FREEZE Д: the saved sheets BEFORE the write (a group that is being created has no past)
            changed: List[Dict[str, Any]] = []
            now, actor = _utcnow(), _uuid(actor_id)
            row = (
                self.db.query(GroupPrice)
                .filter(GroupPrice.group_id == group.id, GroupPrice.valid_from == valid_from)
                .first()
            )
            effective = None if row is not None else (
                self.db.query(GroupPrice).filter(GroupPrice.group_id == group.id, GroupPrice.valid_from < valid_from).order_by(GroupPrice.valid_from.desc()).first())
            if row is not None and (int(row.amount), row.note or None) == (amount, note):
                pass  # the same request twice (a double click, or one that raced and lost): nothing to write or audit
            elif effective is not None and (int(effective.amount), effective.note or None) == (amount, note):
                pass  # R3 code №6: the price in force on that day is already this one - a repeated request of a FIRST price (its day moved back the first time) is not a second row of the history
            elif row is not None and row.created_at is not None and row.created_at >= requested_at:
                # written while this request waited for the lock: the caller has not seen it
                raise PriceConflict(PRICE_CONFLICT_MESSAGE, code="PRICE_CONFLICT")
            else:
                # what was in force on that day before this write: the row being replaced, else the last step before it
                before = row or (
                    self.db.query(GroupPrice)
                    .filter(GroupPrice.group_id == group.id, GroupPrice.valid_from < valid_from)
                    .order_by(GroupPrice.valid_from.desc())
                    .first()
                )
                old_amount = None if before is None else int(before.amount)
                corrected, old_note = row is not None, (row.note if row is not None else None)
                if row is not None:
                    row.amount, row.note, row.created_by, row.created_at = amount, note, actor, now
                else:
                    self.db.add(
                        GroupPrice(
                            group_id=group.id, amount=amount, valid_from=valid_from, note=note, created_by=actor,
                            created_at=now,
                        )
                    )
                self.db.flush()
                if freeze is not None:
                    changed = freeze.measure()
                    self._refuse_closed(freeze.closed(), org_id, actor_id)          # a write that moves a saved sheet of a CLOSED month is refused whatever its kind (the caller rolls back)
                    self.measured(impact, changed, owner_view)
                _add_audit(
                    self.db,
                    org_id=group.org_id,
                    group_id=group.id,
                    teacher_id=group.teacher_id,
                    actor=actor,
                    action=ACTION_GROUP_PRICE,
                    snapshot={
                        "actor_id": str(actor),
                        "group_id": str(group.id),
                        "valid_from": valid_from.isoformat(),
                        "old_amount": old_amount,
                        "old_note": old_note,
                        "new_amount": amount,
                        "note": note,
                        "corrected": corrected,
                        "first_price": first_price,
                        "requested_valid_from": requested_from.isoformat() if requested_from != valid_from else None,
                        "correction_reason": correction_reason if correction else None,
                        "corrected_with_payments": released,
                        "impact": {
                            key: impact[key]
                            for key in ("students_following", "students_with_override", "stale_payroll_sheets")
                        },
                    },
                    at=now,
                )
            if commit:
                self.db.commit()
            else:
                self.db.flush()
        except IntegrityError as exc:  # a concurrent write of the same day slipped through
            self.db.rollback()
            logger.info("group price write lost a race group=%s", group_id)
            raise PriceConflict(PRICE_CONFLICT_MESSAGE, code="PRICE_CONFLICT") from exc
        except PriceError:
            self.db.rollback()
            raise
        except Exception:  # whatever fails after the first insert takes the price AND its audit row down together
            self.db.rollback()
            raise
        logger.info("group price set group=%s valid_from=%s actor=%s", group_id, valid_from, actor_id)
        out = self.group_prices(org_id, group_id)
        out.update({"dry_run": False, "impact": impact})
        return out

    def _refuse_closed(self, closed: Optional[Any], org_id: Any, actor_id: Any) -> None:
        """Money-1 R3 Д6 (б), LEDGER-FREEZE Д, review П5: a write of a price does not move a saved sheet of a CLOSED month of a teacher - 409 ``PERIOD_CLOSED``, the ONE refusal of a change of the money rules
        (``ClosedPeriods.month_refusal``: ``month``, ``can_reopen`` of THIS actor, ``teacherId``, ``teacherName``, ``closedOn``, ``sheetId``).
        ``closed``: ``SheetFreeze.closed()`` - the closed month of the first moved sheet, ``None`` when there is none."""
        from .closed_period import ClosedPeriods

        if closed is not None:
            text, fields = ClosedPeriods.of(self.db, org_id).month_refusal(closed, actor_id)
            raise PriceConflict(text, code="PERIOD_CLOSED", **fields)

    def _lock_membership(self, org_id: str, membership_id: UUID, *, lock: bool = True) -> Tuple[Student, StudentGroup]:
        """The lock order of an individual price (module docstring): student -> group -> membership, every one FOR NO
        KEY UPDATE.  The ids come from an unlocked read (a membership never changes its student or its group); the
        student's status is read by the caller AFTER the locks."""
        known = self._membership(org_id, membership_id)
        query = self.db.query(Student).filter(Student.id == known.student_id, Student.org_id == org_id)
        student = (query.with_for_update(key_share=True).populate_existing() if lock else query).first()
        if student is None:
            raise PriceNotFound("Членство не найдено")
        self._group(org_id, known.group_id, lock=lock)
        membership = self._membership(org_id, membership_id, lock=lock)
        if membership.student_id != student.id or membership.group_id != known.group_id:
            raise PriceConflict(PRICE_CONFLICT_MESSAGE, code="PRICE_CONFLICT")
        return student, membership

    def _refuse_if_lessons_held(self, group_id: UUID, valid_from: date) -> None:
        """409 if the group has a completed / started lesson on or after ``valid_from`` (a lesson could be priced by it)."""
        held = (
            self.db.query(GroupAttendance.id)
            .filter(
                GroupAttendance.group_id == group_id,
                GroupAttendance.lesson_date >= valid_from.isoformat(),
                GroupAttendance.status.in_(("completed", "in_progress")),
            )
            .first()
        )
        if held is not None:
            raise PriceConflict(CANCEL_LESSONS_MESSAGE)

    @_guard
    def cancel_group_price(self, org_id: str, group_id: UUID, row_id: UUID, actor_id: str) -> Dict[str, Any]:
        """Take back a SCHEDULED group price (``valid_from`` after the business today): the row is deleted and one
        ``group_price_cancelled`` audit row is written, in one transaction.  A row that already acts: 409; unknown row
        or another group's: 404.  Same lock as ``set_group_price`` (the group row)."""
        actor = _uuid(actor_id)
        today = ps.business_today()
        try:
            group = self._group(org_id, group_id, lock=True)
            row = (
                self.db.query(GroupPrice)
                .filter(GroupPrice.id == row_id, GroupPrice.group_id == group.id)
                .populate_existing()
                .first()
            )
            if row is None:
                raise PriceNotFound("Цена не найдена")
            if row.valid_from <= today:
                raise PriceConflict(CANCEL_IN_FORCE_MESSAGE)
            self._refuse_if_lessons_held(group.id, row.valid_from)
            freeze = SheetFreeze(self.db, org_id, None).start() if load_books(self.db, [group.id], []).earliest_group_row(group.id, row.valid_from) else None          # review П1: taking back the EARLIEST row of the book moves the past too
            snapshot = {
                "actor_id": str(actor),
                "group_id": str(group.id),
                "row_id": str(row.id),
                "valid_from": row.valid_from.isoformat(),
                "amount": int(row.amount),
                "note": row.note,
            }
            self.db.delete(row)
            self.db.flush()
            if freeze is not None:
                freeze.measure()
                self._refuse_closed(freeze.closed(), org_id, actor_id)
            _add_audit(
                self.db, org_id=group.org_id, group_id=group.id, teacher_id=group.teacher_id, actor=actor,
                action=ACTION_GROUP_PRICE_CANCELLED, snapshot=snapshot, at=_utcnow(),
            )
            self.db.commit()
        except PriceError:
            self.db.rollback()
            raise
        except Exception:  # the delete and its audit row go together
            self.db.rollback()
            raise
        logger.info("group price cancelled group=%s row=%s actor=%s", group_id, row_id, actor_id)
        return self.group_prices(org_id, group_id)

    @_guard
    def cancel_override(self, org_id: str, membership_id: UUID, row_id: UUID, actor_id: str) -> Dict[str, Any]:
        """Take back a SCHEDULED individual price: as :meth:`cancel_group_price`, under the locks of an individual price
        (student -> group -> membership); ``membership_price_cancelled`` goes to the audit.  An archived student's
        scheduled price may be taken back too (nothing is written for him, only removed)."""
        actor = _uuid(actor_id)
        today = ps.business_today()
        try:
            student, membership = self._lock_membership(org_id, membership_id)
            row = (
                self.db.query(MembershipPriceOverride)
                .filter(MembershipPriceOverride.id == row_id, MembershipPriceOverride.membership_id == membership.id)
                .populate_existing()
                .first()
            )
            if row is None:
                raise PriceNotFound("Цена не найдена")
            if row.amount is None and (row.reason or "") in LEFT_MARKERS:
                raise PriceConflict(PRICE_MARKER_MESSAGE, code="PRICE_MARKER")
            if row.valid_from <= today:
                raise PriceConflict(CANCEL_IN_FORCE_MESSAGE)
            self._refuse_if_lessons_held(membership.group_id, row.valid_from)
            group = self._group(org_id, membership.group_id)
            freeze = SheetFreeze(self.db, org_id, None).start() if load_books(self.db, [membership.group_id], [membership.id]).no_price_before(membership.id, membership.group_id, row.valid_from) else None          # T4: taking back a price that has no price before it (the first one, or after a GAP) moves the past (the whole book is measured); a price with a price before it - as before (not measured)
            snapshot = {
                "actor_id": str(actor),
                "group_id": str(group.id),
                "membership_id": str(membership.id),
                "student_id": str(student.id),
                "row_id": str(row.id),
                "valid_from": row.valid_from.isoformat(),
                "amount": None if row.amount is None else int(row.amount),
                "reason": row.reason,
            }
            self.db.delete(row)
            self.db.flush()
            if freeze is not None:
                freeze.measure()
                self._refuse_closed(freeze.closed(), org_id, actor_id)
            _add_audit(
                self.db, org_id=group.org_id, group_id=group.id, teacher_id=group.teacher_id, actor=actor,
                action=ACTION_MEMBERSHIP_PRICE_CANCELLED, snapshot=snapshot, at=_utcnow(),
            )
            self.db.commit()
        except PriceError:
            self.db.rollback()
            raise
        except Exception:
            self.db.rollback()
            raise
        logger.info("price override cancelled membership=%s row=%s actor=%s", membership_id, row_id, actor_id)
        return self.override_history(org_id, membership_id)

    @_guard
    def set_override(
        self,
        org_id: str,
        membership_id: UUID,
        actor_id: str,
        *,
        amount: Optional[int],
        valid_from: Optional[date] = None,
        reason: Optional[str] = None,
        dry_run: bool = False,
        owner_view: bool = False,
        confirm_unusual: bool = False,
        correction: bool = False,
        correction_reason: Optional[str] = None,
        lock: bool = True,
        skip_backdate_refusal: bool = False,
    ) -> Dict[str, Any]:
        """The individual price of a student from a day (reason mandatory), or ``amount=None``: the group price again.

        One ``membership_price_set`` row goes to ``group_audit`` in the same transaction (module docstring); the same
        amount and reason as the row of that day (a double click) change nothing and leave no audit row."""
        requested_at = _utcnow()
        today = ps.business_today()
        amount, reason = check_override_input(amount, reason)
        valid_from = check_valid_from(valid_from or today, today)
        self._check_age(org_id, actor_id, valid_from, today)
        try:
            student, membership = self._lock_membership(org_id, membership_id, lock=lock and not dry_run)       # R3 К2: no lock for a window
            if student.status == "archived":  # read after the locks: an archiving that held the student is seen
                raise PriceConflict(ARCHIVED_STUDENT_MESSAGE)
            old_books = load_books(self.db, [membership.group_id], [membership.id])
            old_book = old_books.override_book(membership.id)
            warnings = unusual_warnings(old_books.price(membership.id, membership.group_id, valid_from).amount, amount) if amount is not None else []
            if warnings and not dry_run and not confirm_unusual:                 # Money-1 V3: the same question as for the price of a group
                raise PriceConflict(warnings[0]["text"], code="PRICE_UNUSUAL", new=amount)
            rows = [(d, a, r) for d, a, r in old_book._rows if d != valid_from] + [(valid_from, amount, reason)]
            new_book = OverrideBook(rows)
            money, blocked, converted = self.money_impact(
                org_id, [membership.id], valid_from=valid_from, today=today,
                what_if=lambda books: books.with_override_books({membership.id: new_book}))
            released = len(blocked) if correction else 0
            if correction:                                                        # Money-1 V3: a typo of the individual price; R3 Д6: the same four conditions as for the price of a group
                same_day = next((r for d, r_amount, r_reason in old_book._rows if d == valid_from for r in [(r_amount, r_reason)]), None)
                if same_day is None or (same_day[0] == amount and (same_day[1] or None) == (reason or None)):
                    raise PriceInvalid("Исправить можно только цену с той же датой «действует с» и другой суммой или причиной: для новой цены укажите новую дату", code="CORRECTION_NOT_APPLICABLE")
                self._refuse_forgiveness_to_advance(converted)                                                                                  # Б11.8 п. 9
                correction_reason = check_correction_reason(correction_reason or reason) if not dry_run else clean_text(correction_reason or reason)      # also for «вернуть цену группы»
                blocked = []
            if not skip_backdate_refusal:           # ALGO-72 А8 (see ``set_group_price``)
                self._refuse_backdate(blocked)
            impact = {
                "students_following": 1 if amount is None else 0, "students_with_override": 0 if amount is None else 1,
                "stale_payroll_sheets": 0, "stale_sheets": [],          # LEDGER-FREEZE Д: measured by the write itself below (``measured``)
                "money": money, "warnings": warnings, "correction": {"students": released, "reason": reason} if correction else None}
            if dry_run:
                self.db.rollback()
                out = self.override_history(org_id, membership_id)
                out.update({"dry_run": True, "impact": impact})
                return out
            in_force = old_book.at(valid_from)
            if amount is None and reason is None and not correction and (in_force is None or in_force[1] is None) and not old_book.starts_after(valid_from):
                # LEDGER-FREEZE Г1-в: no full rollback here (it would lose what the check of the money handed out holds; nothing was written before it).  PAY-TAILS Б1.6: an EMPTY «back to the group price» (no reason) for a student who has no individual price in force (and none is scheduled) writes NOTHING - no row of the book, no line of the journal
                out = self.override_history(org_id, membership_id)
                out.update({"dry_run": False, "impact": impact})
                return out
            earliest = amount is not None and old_books.no_price_before(membership.id, membership.group_id, valid_from)          # review П1 + T4: the first price of a student, or the first after a GAP, moves the past as the first price of a group does
            freeze = SheetFreeze(self.db, org_id, None if earliest else valid_from).start()          # LEDGER-FREEZE Д: the saved sheets BEFORE the write
            write_override(
                self.db, membership.id, actor_id, amount=amount, valid_from=valid_from, reason=reason,
                seen_before=requested_at,
                extra={"correction_reason": correction_reason, "corrected_with_payments": released} if correction else None,
            )
            self.db.flush()
            self.measured(impact, freeze.measure(), owner_view)
            self._refuse_closed(freeze.closed(), org_id, actor_id)          # a write that moves a saved sheet of a CLOSED month is refused whatever its kind
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            logger.info("price override write lost a race membership=%s", membership_id)
            raise PriceConflict(PRICE_CONFLICT_MESSAGE, code="PRICE_CONFLICT") from exc
        except PriceError:
            self.db.rollback()
            raise
        except Exception:  # the exception and its audit row go together
            self.db.rollback()
            raise
        logger.info(
            "price override set membership=%s valid_from=%s cleared=%s actor=%s",
            membership_id, valid_from, amount is None, actor_id,
        )
        out = self.override_history(org_id, membership_id)
        out.update({"dry_run": False, "impact": impact})
        return out


# ============================================================================
# Groups for the money roles
# ============================================================================


def current_group_prices(db: Session, group_ids: Sequence[Any], day: Optional[date] = None) -> Dict[UUID, Optional[Dict[str, Any]]]:
    """``{group_id: {"amount", "valid_from"} | None}`` on ``day`` (default: the business today) - the
    ``price_current`` of the group list and card, for the money roles only."""
    day = day or ps.business_today()
    books = load_books(db, group_ids, [])
    out: Dict[UUID, Optional[Dict[str, Any]]] = {}
    for gid in {_uuid(g) for g in group_ids}:
        row = books.group_book(gid).at(day)
        out[gid] = {"amount": row[1], "valid_from": row[0]} if row else None
    return out

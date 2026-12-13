"""ALGO-79 C1a: one calculation of the whole centre for all the readers who came before it started (the summary and every tab of «Оплаты» are slices of it).

**Why.**  Every reader of «Оплаты» used to work the whole centre out by itself: N readers after a write = N calculations under one GIL (5 -> 5-7 s, 20 -> out of memory), and the
payment of an administrator waited behind them.  Here the readers JOIN one calculation by the moment of their arrival; nothing is stored after the answer (C1b, a later step, keeps the result
under the generation token).  No sum lives between two writes: a reader never gets the result of a calculation that started BEFORE he came.

**The moments** are serial numbers under one lock, not time.  A reader's *arrival* is taken in the service after the rights are checked and before anything is read; the *start* of a calculation is
taken right before the leader opens its snapshot (after the semaphore).  A reader joins a calculation that has not started yet, or one that started after his arrival; a calculation that has
started before him is waited for and the next one is joined (or begun).  So a reader waits for at most TWO calculations, and every write that was saved before he came is in the snapshot he reads.

**The leader** is the reader who began the calculation: it runs in his thread, in a session and a connection of its own (``REPEATABLE READ``, read only; the session of the request is not held), so
the answer to the leader's own client or a hang-up of it changes nothing.  At most ``LEADERS`` calculations run in a process at the same time (a semaphore); at most one per centre.  What the leader
publishes is made of plain values only (pydantic rows, strings, numbers): no ORM object, no session, no loader.

**Failures.**  A leader that raised: every waiter tries ONCE to become (or join) the next leader when the error is a database one (``OperationalError``) or the leader gave up before it had started
(the calculation never ran); a second failure is a 503 with ``Retry-After``.  Any other error (a bug in the data) is raised to the waiters as it is (LESSONS 248: no retry that repeats the same
mistake).  A calculation in Python cannot be interrupted, so nobody takes over a leader who is merely slow: a waiter that has waited ``CEILING_SECONDS`` gets the 503.

The store of the coalescing is an OBJECT (``CentreCoalescer``): a test can raise two of them as two processes.  The point names of ``points`` are the places a test stops a leader at
(``before_token``: the window of joining is still open; ``after_snapshot``: the snapshot is open; ``before_publish``; ``joined``: a reader has joined a calculation of another)."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from sqlalchemy.exc import OperationalError

from . import payment_status as ps
from . import payments_views as pv
from .payments_schemas import MembershipPaymentRow, PaymentsSummary, PaymentStatusPage, TabCount

logger = logging.getLogger(__name__)

LEADERS = 2                       # calculations of a whole centre at the same time in a process
CEILING_SECONDS = 20.0            # how long one reader waits for an answer (the semaphore included); then 503
BUSY_TEXT = "Сервис занят, повторите через несколько секунд"
BUSY_CODE = "server_busy"
RETRY_AFTER = "1"

# the tabs of the screen (the six counters), and every value of ``bucket`` the route takes that is told by the facts of the row (not by its status)
SCREEN_TABS = (pv.BUCKET_DEBTORS, pv.BUCKET_TO_PAY, pv.BUCKET_EXPIRING, pv.BUCKET_ACTIVE, pv.BUCKET_PAUSED, pv.BUCKET_ADVANCE)
ROW_TABS = (*SCREEN_TABS, pv.BUCKET_LEFT_OPEN)
SORT_KINDS = ("advance", "left_open", "to_pay", "debt", "expiring", "name")


def sort_kind(bucket: str, by_debt: bool) -> str:
    """Which key of the six orders the rows of ``bucket`` (the ONE dispatch: ``PaymentService._sort_key`` uses it too)."""
    if bucket == pv.BUCKET_ADVANCE:
        return "advance"
    if bucket == pv.BUCKET_LEFT_OPEN:
        return "left_open"
    if bucket == pv.BUCKET_TO_PAY:
        return "to_pay"
    if by_debt or bucket == pv.BUCKET_DEBTORS:
        return "debt"
    if bucket == pv.BUCKET_EXPIRING:
        return "expiring"
    return "name"


class PaymentsBusy(Exception):
    """No answer in time or two failed calculations in a row: the route says 503 with ``Retry-After`` (nothing was changed)."""


@dataclass(frozen=True)
class IndexRow:
    """One participation of the centre as the list needs it: the finished row and what the filters and the sorts ask (no ORM, no loader)."""
    row: MembershipPaymentRow
    membership_id: str
    student_id: str
    teacher_id: Optional[str]
    tracked: bool                          # active membership, active group, the student not archived (the scope of the lists that do not read the closed ones)
    status: str                            # ``ledger.status.status`` - the tabs ``all`` and ``none`` are told by it
    tabs: FrozenSet[str]                   # the tabs of ``ROW_TABS`` the row is in (``pv.in_tab``)
    closed: bool
    debt: int
    due: int
    advance: int
    advance_words: Tuple[Optional[str], Optional[str]]      # ``(tab_text, tab_sub)`` on the tab «Аванс»
    keys: Dict[str, tuple]                 # the sort key of every kind of ``SORT_KINDS``


@dataclass(frozen=True)
class CentreResult:
    """What one calculation of the centre gives: the summary and the rows of every tab."""
    day: date
    as_of: str
    summary: PaymentsSummary
    rows: Tuple[IndexRow, ...]
    settings: Any                          # ``LedgerSettings`` (plain values): the loader of the search of the reader is built with it, no query


# ------------------------------------------------------------------------------------------------------------------------------------ the page from rows

def _in_scope(r: IndexRow, bucket: str) -> bool:
    """The old lists load the closed participations only for the tabs of ``CLOSED_TABS``; every other tab reads the tracked ones."""
    return r.tracked or bucket in pv.CLOSED_TABS


def pick(rows: Sequence[IndexRow], bucket: str, teacher_id: Optional[Any] = None, wanted: Optional[Set[str]] = None) -> List[IndexRow]:
    """The rows of one tab of the filter - the same rule as the old path (``in_tab`` for the tabs of the facts, the status for ``all`` / ``none``)."""
    teacher = str(teacher_id) if teacher_id else None
    out = []
    for r in rows:
        if not _in_scope(r, bucket) or (teacher is not None and r.teacher_id != teacher) or (wanted is not None and r.membership_id not in wanted):
            continue
        if bucket in ROW_TABS:
            if bucket not in r.tabs:
                continue
        elif not ps.in_bucket(r.status, bucket):
            continue
        out.append(r)
    return out


def tab_counts(rows: Sequence[IndexRow], teacher_id: Optional[Any] = None) -> Dict[str, TabCount]:
    """``{tab: {students, rows}}`` of the six tabs for the filter (the search, the age and ``left_only`` do not touch them): what six requests of ``limit=1`` said."""
    out = {}
    for tab in SCREEN_TABS:
        picked = pick(rows, tab, teacher_id)
        out[tab] = TabCount(students=len({r.student_id for r in picked}), rows=len(picked))
    return out


def page_of(rows: Sequence[IndexRow], *, as_of: str, bucket: str, teacher_id: Optional[Any], wanted: Optional[Set[str]], limit: int, offset: int, sort: Optional[str],
            age: Optional[str], left_only: bool, counts: bool) -> PaymentStatusPage:
    """The answer of ``status`` from the rows of a calculation - the steps of the old path in the same order; the rows of the page are COPIES (the result is shared by many readers)."""
    picked = pick(rows, bucket, teacher_id, wanted)
    if age is not None:
        picked = [r for r in picked if r.debt > 0 and r.row.debt_age_bucket == age]
    left_students = len({r.student_id for r in picked if r.closed}) if bucket == pv.BUCKET_ADVANCE else 0      # counted BEFORE ``left_only``: the toggle keeps its number
    if left_only and bucket == pv.BUCKET_ADVANCE:
        picked = [r for r in picked if r.closed]
    kind = sort_kind(bucket, sort == "debt")
    picked.sort(key=lambda r: r.keys[kind])
    part = ((lambda r: r.debt) if bucket == pv.BUCKET_DEBTORS else (lambda r: r.due) if bucket == pv.BUCKET_TO_PAY else (lambda r: r.advance) if bucket == pv.BUCKET_ADVANCE else (lambda r: 0))
    if bucket == pv.BUCKET_ADVANCE:
        items = [r.row.model_copy(update={"tab_text": r.advance_words[0], "tab_sub": r.advance_words[1]}) for r in picked[offset: offset + limit]]
    else:
        items = [r.row.model_copy() for r in picked[offset: offset + limit]]
    return PaymentStatusPage(
        items=items, total=len(picked), limit=limit, offset=offset, as_of=as_of,
        students=len({r.student_id for r in picked}), amount_total=sum(part(r) for r in picked),
        left_students=left_students, left_count=len(picked) if bucket == pv.BUCKET_LEFT_OPEN else 0,
        tab_counts=tab_counts(rows, teacher_id) if counts else None,
    )


# ------------------------------------------------------------------------------------------------------------------------------------ the joining

class _Flight:
    """One calculation: planned (``started`` is False: readers may still join), running, finished (``result`` or ``error``)."""
    __slots__ = ("started", "start_no", "done", "result", "error")

    def __init__(self) -> None:
        self.started = False
        self.start_no = 0
        self.done = threading.Event()
        self.result: Optional[CentreResult] = None
        self.error: Optional[BaseException] = None


class _GaveUp(Exception):
    """The leader did not get his turn in time: the calculation never ran (so a waiter may take it over)."""


class _Slot:
    __slots__ = ("running", "planned")

    def __init__(self) -> None:
        self.running: Optional[_Flight] = None
        self.planned: Optional[_Flight] = None


def _retryable(error: BaseException) -> bool:
    return isinstance(error, (OperationalError, _GaveUp))


class CentreCoalescer:
    def __init__(self, leaders: int = LEADERS, ceiling: float = CEILING_SECONDS) -> None:
        self.ceiling = ceiling
        self.points: Dict[str, Callable[[], None]] = {}          # tests only: a function that runs at the named point of the leader
        self._lock = threading.Lock()
        self._no = 0
        self._slots: Dict[str, _Slot] = {}
        self._leaders = threading.BoundedSemaphore(leaders)
        self.calculations = 0                                    # started calculations (a test and the log read it)

    def at(self, name: str) -> None:
        point = self.points.get(name)
        if point is not None:
            point()

    # ---- the reader
    def get(self, org_id: str, compute: Callable[[Callable[[str], None]], CentreResult]) -> CentreResult:
        """The result of a calculation of the centre that STARTED after this call; ``compute(at)`` is what a leader runs (in his own session)."""
        deadline = time.monotonic() + self.ceiling
        with self._lock:
            self._no += 1
            arrival = self._no
        attempts = 0
        while True:
            flight, leads = self._join(str(org_id), arrival)
            if leads:
                try:
                    return self._lead(str(org_id), flight, compute, deadline)
                except Exception as exc:                         # noqa: BLE001
                    if attempts and _retryable(exc):             # he took over a failed leader and failed too: the second failure is a 503
                        raise PaymentsBusy("the calculation failed twice") from exc
                    raise
            self.at("joined")                                    # (a test counts the readers who joined a calculation before it starts)
            if not flight.done.wait(max(deadline - time.monotonic(), 0.0)):
                raise PaymentsBusy("no answer in time")
            if flight.error is None:
                assert flight.result is not None
                return flight.result
            error = flight.error
            if not _retryable(error):
                raise error                                      # the same mistake for everybody (LESSONS 248)
            attempts += 1
            if attempts >= 2:
                raise PaymentsBusy("the calculation failed twice") from error

    def _join(self, org: str, arrival: int) -> Tuple[_Flight, bool]:
        with self._lock:
            slot = self._slots.setdefault(org, _Slot())
            if slot.planned is not None:
                return slot.planned, False
            if slot.running is not None and slot.running.start_no > arrival:
                return slot.running, False                       # (a reader who tries again after a failure: this one started after his arrival)
            slot.planned = flight = _Flight()
            return flight, True

    # ---- the leader
    def _lead(self, org: str, flight: _Flight, compute: Callable[[Callable[[str], None]], CentreResult], deadline: float) -> CentreResult:
        held = False
        try:
            self._wait_turn(org, flight, deadline)
            held = self._leaders.acquire(timeout=max(deadline - time.monotonic(), 0.0))
            if not held:
                raise _GaveUp("no place for a calculation in time")
            self.at("before_token")
            with self._lock:
                slot = self._slots[org]
                if slot.running is not None:                     # cannot happen (one planned calculation per centre, its leader is us); never start a second one
                    raise _GaveUp("the centre is being calculated")
                self._no += 1
                flight.start_no, flight.started = self._no, True
                slot.running, slot.planned = flight, None
                self.calculations += 1
        except BaseException as exc:                             # before the start: the calculation never ran
            self._finish(org, flight, error=exc if isinstance(exc, Exception) else _GaveUp("interrupted"), held=held)
            if isinstance(exc, _GaveUp):
                raise PaymentsBusy("no turn in time") from exc
            raise
        try:
            result = compute(self.at)
            self.at("before_publish")
        except BaseException as exc:
            self._finish(org, flight, error=exc if isinstance(exc, Exception) else _GaveUp("interrupted"), held=True)
            raise
        self._finish(org, flight, result=result, held=True)
        return result

    def _wait_turn(self, org: str, flight: _Flight, deadline: float) -> None:
        """A calculation of this centre that has started is waited for (one at a time per centre); nothing is held meanwhile."""
        while True:
            with self._lock:
                running = self._slots[org].running
            if running is None:
                return
            if not running.done.wait(max(deadline - time.monotonic(), 0.0)):
                raise _GaveUp("the previous calculation is not over in time")

    def _finish(self, org: str, flight: _Flight, *, result: Optional[CentreResult] = None, error: Optional[BaseException] = None, held: bool) -> None:
        """Whatever happened: the place is free, the slot is clean, the waiters are woken (no calculation stays «busy for ever»)."""
        try:
            with self._lock:
                slot = self._slots.get(org)
                if slot is not None:
                    if slot.running is flight:
                        slot.running = None
                    if slot.planned is flight:
                        slot.planned = None
                    if slot.running is None and slot.planned is None:
                        del self._slots[org]
        finally:
            flight.result, flight.error = result, error
            try:
                if held:
                    self._leaders.release()
            finally:
                flight.done.set()


COALESCER = CentreCoalescer()

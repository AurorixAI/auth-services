"""ALGO-79 «Оплаты под нагрузкой»: one calculation of the whole centre for all the readers who came before it started, and its result kept for a few seconds under the generation token.

**Why.**  Every reader of «Оплаты» used to work the whole centre out by itself: N readers after a write = N calculations under one GIL (5 -> 5-7 s, 20 -> out of memory), and the payment of an
administrator waited behind them.  Here the readers JOIN one calculation by the moment of their arrival, and the result is kept (C1b) under the token of the generations for at most
``STORE_TTL_SECONDS`` from the moment the token was read.  No sum lives between two writes: a reader never gets the result of a calculation that started BEFORE he came, unless nothing was written since
(the token says so) - and a reader who has just written himself (``fresh``) never gets a kept result at all.

**The moments** are serial numbers under one lock, not time.  A reader's *arrival* is taken in the service after the rights are checked and before anything is read; the *start* of a calculation is
taken right before the leader reads the token and opens its snapshot (after the semaphore).  A reader joins a calculation that has not started yet, or one that started after his arrival; a calculation
that has started before him is waited for and the next one is joined (or begun).  So a reader waits for at most TWO calculations, and every write that was saved before he came is in the snapshot he reads.

**The token** (C1b) is ``(generation of the centre, general generation, business day, counter of this process)``: the first two are Redis counters (``core/ledger_generation``), the last one is raised by the
hook of THIS process right after the commit and BEFORE the raise in Redis, so a failed raise does not hide a write from a reader of the same process.  The leader reads it right after the start, BEFORE its
snapshot: a write that lands after the token is in no stored result.  Redis not answering (no token), ``PAYMENTS_SUMMARY_TTL=0``, a result bigger than ``MAX_BYTES`` -> nothing is kept, the joining works.

**The leader** is the reader who began the calculation: it runs in his thread, in a session and a connection of its own (``REPEATABLE READ``, read only; the session of the request is not held), so
the answer to the leader's own client or a hang-up of it changes nothing.  At most ``LEADERS`` (1) calculation runs in a process at a time; at most one per centre.  What the leader publishes is made of
plain values only (numbers, strings, bytes): no ORM object, no session, no loader, no pydantic row (the rows are kept as the JSON bytes of the list row and made into objects for the page only).

**Failures.**  A leader that raised: every waiter tries ONCE to become (or join) the next leader when the error is a database one (``OperationalError``) or the leader gave up before it had started
(the calculation never ran); a second failure is a 503 with ``Retry-After``.  Any other error (a bug in the data) is raised to the waiters as it is (LESSONS 248: no retry that repeats the same
mistake) - a COPY of it for every waiter, ``from`` the original (one object must not travel between threads).  A calculation in Python cannot be interrupted, so nobody takes over a leader who is merely
slow: a waiter that has waited until ``CEILING_SECONDS`` after the arrival of his REQUEST (the queues of ``core/overload`` included; nginx gives up at 30 s) gets the 503.

The store is an OBJECT (``CentreCoalescer``): a test can raise two of them as two processes.  The point names of ``points`` are the places a test stops a leader at
(``before_token``: the window of joining is still open; ``after_token``: the token is read; ``after_snapshot``: the snapshot is open; ``before_publish``; ``joined``: a reader has joined a calculation of another)."""
from __future__ import annotations

import copy
import logging
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy.exc import OperationalError

from src.core import ledger_generation as lg
from src.core import uz_pairs
from src.core.overload import RETRY_AFTER_SECONDS

from . import payment_status as ps
from . import payments_views as pv
from .payments_schemas import MembershipPaymentRow, PaymentsSummary, PaymentStatusPage, TabCount

logger = logging.getLogger(__name__)

LEADERS = 1                       # calculations of a whole centre at the same time in a process (the memory of a calculation is big: two at once are the out-of-memory of the run of 20 readers)
CEILING_SECONDS = 25.0            # how long one reader waits for an answer, from the arrival of his REQUEST (the queues included); nginx gives up at 30 s
STORE_TTL_SECONDS = float(os.getenv("PAYMENTS_SUMMARY_TTL", "15"))              # a kept result is good this long from the reading of its token; 0 = nothing is kept (the same setting as the old cache of the summary)
STORE_MAX_BYTES = int(os.getenv("PAYMENTS_INDEX_MAX_BYTES", str(48 * 1024 * 1024)))      # the kept results of a process together; a result bigger than this is not kept at all
STORE_MAX_ENTRIES = 8             # the kept results of a process (centres), the least recently used goes first
BUSY_TEXT = "Сервис занят, повторите через несколько секунд"
BUSY_CODE = "server_busy"
RETRY_AFTER = RETRY_AFTER_SECONDS      # the same «try again» of the queues and of the shared calculation

# the tabs of the screen (the six counters), and every value of ``bucket`` the route takes that is told by the facts of the row (not by its status)
SCREEN_TABS = (pv.BUCKET_DEBTORS, pv.BUCKET_TO_PAY, pv.BUCKET_EXPIRING, pv.BUCKET_ACTIVE, pv.BUCKET_PAUSED, pv.BUCKET_ADVANCE)
ROW_TABS = (*SCREEN_TABS, pv.BUCKET_LEFT_OPEN)
SORT_KINDS = ("advance", "left_open", "to_pay", "debt", "expiring", "name")
_TAB_BIT = {tab: 1 << i for i, tab in enumerate(ROW_TABS)}
_KIND_AT = {kind: i for i, kind in enumerate(SORT_KINDS)}
ROW_OVERHEAD_BYTES = 1300         # what a kept row weighs besides its JSON (the objects of ``IndexRow``: ~1000 at 70 rows, ~1200 when the ranks are bigger than the cached small numbers); two tests measure it
RESULT_OVERHEAD_BYTES = 60_000    # the summary and the settings of the centre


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


def tabs_mask(tabs: Sequence[str]) -> int:
    mask = 0
    for tab in tabs:
        mask |= _TAB_BIT[tab]
    return mask


@dataclass(frozen=True, slots=True)
class IndexRow:
    """One participation of the centre as the list needs it: the finished row as the JSON bytes of ``MembershipPaymentRow`` and what the filters and the sorts ask (no ORM, no loader, no pydantic object).

    ``ranks`` replace the sort keys: the place of the row among ALL the rows of the centre for every kind of ``SORT_KINDS`` (a stable sort of the keys of the old path, ties by the order of the
    calculation), so a page sorted by the rank of the kind is the page sorted by the key - and a row weighs six small numbers, not six tuples of strings."""
    payload: bytes                         # ``MembershipPaymentRow.model_dump_json(by_alias=True)`` (the words of the tab «Аванс» are not in it: ``advance_words``)
    membership_id: str
    student_id: str
    teacher_id: Optional[str]
    tracked: bool                          # active membership, active group, the student not archived (the scope of the lists that do not read the closed ones)
    status: str                            # ``ledger.status.status`` - the tabs ``all`` and ``none`` are told by it
    tabs: int                              # the bit mask of the tabs of ``ROW_TABS`` the row is in (``pv.in_tab``)
    closed: bool
    debt: int
    due: int
    advance: int
    age_bucket: Optional[str]              # ``debt_age_basket`` of the row (a row without a debt has none)
    advance_words: Tuple[Optional[str], Optional[str]]      # ``(tab_text, tab_sub)`` on the tab «Аванс»
    ranks: Tuple[int, ...]                 # the rank of the row in each order of ``SORT_KINDS``

    def has_tab(self, tab: str) -> bool:
        return bool(self.tabs & _TAB_BIT[tab])

    def row(self) -> MembershipPaymentRow:
        """A NEW object every time (the result is shared by many readers; nobody changes what another reader holds)."""
        return MembershipPaymentRow.model_validate_json(self.payload)


@dataclass(frozen=True)
class CentreResult:
    """What one calculation of the centre gives: the summary and the rows of every tab."""
    day: date
    as_of: str
    summary: PaymentsSummary
    rows: Tuple[IndexRow, ...]
    settings: Any                          # ``LedgerSettings`` (plain values): the loader of the search of the reader is built with it, no query
    pairs: Optional[Dict[str, Optional[str]]] = None      # UZ-С1 п. 9: the Uzbek pairs of the phrases of this calculation (only with ALGO_UZ_TEXTS=1); the reader of ANY language takes them with the result

    @property
    def size(self) -> int:
        """What the result weighs in memory (an estimate that is never below the measure: a test traces it)."""
        return RESULT_OVERHEAD_BYTES + sum(len(r.payload) + ROW_OVERHEAD_BYTES for r in self.rows) + uz_pairs.pairs_size(self.pairs)


# ------------------------------------------------------------------------------------------------------------------------------------ the page from rows

def _in_scope(r: IndexRow, bucket: str) -> bool:
    """The old lists load the closed participations only for the tabs of ``CLOSED_TABS``; every other tab reads the tracked ones."""
    return r.tracked or bucket in pv.CLOSED_TABS


def pick(rows: Sequence[IndexRow], bucket: str, teacher_id: Optional[Any] = None, wanted: Optional[Set[str]] = None) -> List[IndexRow]:
    """The rows of one tab of the filter - the same rule as the old path (``in_tab`` for the tabs of the facts, the status for ``all`` / ``none``)."""
    teacher = str(teacher_id) if teacher_id else None
    bit = _TAB_BIT.get(bucket)
    out = []
    for r in rows:
        if not _in_scope(r, bucket) or (teacher is not None and r.teacher_id != teacher) or (wanted is not None and r.membership_id not in wanted):
            continue
        if bit is not None:
            if not r.tabs & bit:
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
    """The answer of ``status`` from the rows of a calculation - the steps of the old path in the same order; the rows of the page are NEW objects (the result is shared by many readers)."""
    picked = pick(rows, bucket, teacher_id, wanted)
    if age is not None:
        picked = [r for r in picked if r.debt > 0 and r.age_bucket == age]
    left_students = len({r.student_id for r in picked if r.closed}) if bucket == pv.BUCKET_ADVANCE else 0      # counted BEFORE ``left_only``: the toggle keeps its number
    if left_only and bucket == pv.BUCKET_ADVANCE:
        picked = [r for r in picked if r.closed]
    rank = _KIND_AT[sort_kind(bucket, sort == "debt")]
    picked.sort(key=lambda r: r.ranks[rank])
    part = ((lambda r: r.debt) if bucket == pv.BUCKET_DEBTORS else (lambda r: r.due) if bucket == pv.BUCKET_TO_PAY else (lambda r: r.advance) if bucket == pv.BUCKET_ADVANCE else (lambda r: 0))
    if bucket == pv.BUCKET_ADVANCE:
        items = [r.row().model_copy(update={"tab_text": r.advance_words[0], "tab_sub": r.advance_words[1]}) for r in picked[offset: offset + limit]]
    else:
        items = [r.row() for r in picked[offset: offset + limit]]
    return PaymentStatusPage(
        items=items, total=len(picked), limit=limit, offset=offset, as_of=as_of,
        students=len({r.student_id for r in picked}), amount_total=sum(part(r) for r in picked),
        left_students=left_students, left_count=len(picked) if bucket == pv.BUCKET_LEFT_OPEN else 0,
        tab_counts=tab_counts(rows, teacher_id) if counts else None,
    )


def ranks_of(count: int, keys: Dict[str, Callable[[int], Any]]) -> List[Tuple[int, ...]]:
    """For every kind: the place of every row (``0..count-1``) in a STABLE sort of its key (one kind at a time: only the keys of one kind live at once)."""
    out = [[0] * len(SORT_KINDS) for _ in range(count)]
    for kind, key in keys.items():
        for place, i in enumerate(sorted(range(count), key=key)):
            out[i][_KIND_AT[kind]] = place
    return [tuple(r) for r in out]


# ------------------------------------------------------------------------------------------------------------------------------------ the joining and the store

class _Flight:
    """One calculation: planned (``started`` is False: readers may still join), running, finished (``result`` or ``error``)."""
    __slots__ = ("started", "start_no", "done", "result", "error", "fresh", "last_arrival")

    def __init__(self, fresh: bool = False, arrival: int = 0) -> None:
        self.last_arrival = arrival            # the greatest number of arrival among the readers of this plan (the leader's own and those who joined)
        self.fresh = fresh                     # a reader who has just written is among those who wait for it: it must really be calculated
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


class _Kept:
    __slots__ = ("token", "taken", "result", "size")

    def __init__(self, token: Any, taken: float, result: Any, size: int) -> None:
        self.token, self.taken, self.result, self.size = token, taken, result, size


def _retryable(error: BaseException) -> bool:
    return isinstance(error, (OperationalError, _GaveUp))


LATE_START_SECONDS = 15.0          # a calculation that begins later than this after the arrival of the request that led it is written to the log (it begins all the same: its result is kept and the retry takes it)


def _copy_of(error: BaseException) -> BaseException:
    """The mistake of a leader for ONE waiter: a new object of the same kind (the same exception object must not travel between threads: its traceback would be written by all of them)."""
    try:
        new = copy.copy(error)
        if new is not error:
            return new
    except Exception:  # noqa: BLE001
        pass
    try:                                                       # the same kind with the same state, whatever its constructor wants (a domain error keeps its code: 4xx stays 4xx)
        new = error.__class__.__new__(error.__class__)
        new.__dict__.update(getattr(error, "__dict__", {}))
        new.args = error.args
        return new
    except Exception:  # noqa: BLE001
        pass
    return RuntimeError(f"{type(error).__name__}: {error}")


def process_token(org_id: str) -> Optional[tuple]:
    """The token of THIS process now (generation of the centre, general generation, business day, counter of the process); ``None`` = Redis does not answer (nothing is kept then)."""
    return lg.read_full_token(org_id, ps.business_today().isoformat())


class CentreCoalescer:
    def __init__(self, leaders: int = LEADERS, ceiling: float = CEILING_SECONDS, *, token_reader: Optional[Callable[[str], Optional[tuple]]] = None,
                 ttl: Optional[float] = None, max_bytes: Optional[int] = None, max_entries: int = STORE_MAX_ENTRIES, clock: Callable[[], float] = time.monotonic) -> None:
        self.ceiling = ceiling
        self.points: Dict[str, Callable[[], None]] = {}          # tests only: a function that runs at the named point of the leader
        self._lock = threading.Lock()
        self._no = 0
        self._slots: Dict[str, _Slot] = {}
        self._leaders = threading.BoundedSemaphore(leaders)
        self.calculations = 0                                    # started calculations (the tests read it)
        self._token = token_reader or process_token
        self._ttl, self._max_bytes, self._max_entries = ttl, max_bytes, max_entries
        self._clock = clock                                      # the age of a kept result (a test gives its own clock; the waits of the readers are real time)
        # ACCEPTED (11.5): a write saved in ANOTHER process whose raise of the counter in Redis was lost is not seen by a reader without ``fresh`` for up to STORE_TTL_SECONDS (15 s) - the same lag the
        # old cache of the summary had; the author of the write sees it at once (the counter of his own process goes up before Redis).  ``fresh=1`` always takes the place of a leader: the screen sends
        # it only in the reads that follow its OWN write.
        self._kept: "OrderedDict[str, _Kept]" = OrderedDict()   # the least recently used first
        self._kept_bytes = 0
        self.served_from_store = 0

    def at(self, name: str) -> None:
        point = self.points.get(name)
        if point is not None:
            point()

    # ---- the store
    def _ttl_now(self) -> float:
        return STORE_TTL_SECONDS if self._ttl is None else self._ttl

    def _max_now(self) -> int:
        return STORE_MAX_BYTES if self._max_bytes is None else self._max_bytes

    def _read_token(self, org: str) -> Optional[tuple]:
        try:
            return self._token(org)
        except Exception:  # noqa: BLE001 - no token: nothing is kept, nothing is served from the store; the joining works
            logger.exception("shared calculation: the token of the generations could not be read")
            return None

    def _drop(self, org: str, entry: _Kept) -> None:
        if self._kept.get(org) is entry:
            del self._kept[org]
            self._kept_bytes -= entry.size

    def _stored(self, org: str) -> Optional[CentreResult]:
        """The kept result of the centre when NOTHING was written since it was calculated (the token is the same) and it is not older than the time of the store, counted from the reading of its token."""
        if self._ttl_now() <= 0:
            return None
        with self._lock:
            entry = self._kept.get(org)
        if entry is None:
            return None
        now_token = self._read_token(org)                         # outside the lock: it is a request to Redis
        with self._lock:
            if self._kept.get(org) is not entry:
                return None
            if self._clock() - entry.taken > self._ttl_now():
                self._drop(org, entry)
                return None
            if now_token is None or now_token != entry.token:
                if now_token is not None:                         # a write came after it: it will never be good again
                    self._drop(org, entry)
                return None
            self._kept.move_to_end(org)
            return entry.result

    def _keep(self, org: str, token: Optional[tuple], taken: float, result: Any) -> None:
        """Keep the result under the token read BEFORE its snapshot.  Nothing is kept: without a token, with the store off, for a result of another day than the token's, or one bigger than the limit."""
        if token is None or self._ttl_now() <= 0:
            return
        day = getattr(result, "day", None)
        if day is not None and len(token) > 2 and token[2] != day.isoformat():
            return                                                 # the midnight of Tashkent passed between the token and the calculation
        size = int(getattr(result, "size", 0))
        if size > self._max_now():
            return
        with self._lock:
            old = self._kept.get(org)
            if old is not None:
                self._drop(org, old)
            now = self._clock()
            for key in [k for k, e in self._kept.items() if now - e.taken > self._ttl_now()]:
                self._drop(key, self._kept[key])
            while self._kept and (self._kept_bytes + size > self._max_now() or len(self._kept) >= self._max_entries):
                key, entry = next(iter(self._kept.items()))
                self._drop(key, entry)
            self._kept[org] = _Kept(token, taken, result, size)
            self._kept_bytes += size

    def clear_store(self) -> None:
        """Forget every kept result (the hook of the generations calls it when a raise could not be made)."""
        with self._lock:
            self._kept.clear()
            self._kept_bytes = 0

    @property
    def kept_bytes(self) -> int:
        return self._kept_bytes

    @property
    def kept_orgs(self) -> List[str]:
        with self._lock:
            return list(self._kept)

    # ---- the reader
    def get(self, org_id: str, compute: Callable[[Callable[[str], None]], CentreResult], *, fresh: bool = False, arrived_at: Optional[float] = None) -> CentreResult:
        """The answer for a reader of the centre: a kept result when nothing was written since (not for ``fresh``: the reader has just written himself), else the result of a calculation that STARTED after
        this call; ``compute(at)`` is what a leader runs (in his own session).  ``arrived_at`` (``time.monotonic()``): when his request came to the application; the wait ends ``ceiling`` after it."""
        now = time.monotonic()
        deadline = (arrived_at if arrived_at is not None and arrived_at <= now else now) + self.ceiling
        org = str(org_id)
        with self._lock:
            self._no += 1
            arrival = self._no
        if not fresh:
            kept = self._stored(org)
            if kept is not None:
                with self._lock:
                    self.served_from_store += 1
                return kept
        attempts = 0
        while True:
            flight, leads = self._join(org, arrival, fresh)
            if leads:
                try:
                    return self._lead(org, flight, compute, deadline)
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
                raise _copy_of(error) from error                 # the same mistake for everybody (LESSONS 248)
            attempts += 1
            if attempts >= 2:
                raise PaymentsBusy("the calculation failed twice") from error

    def _join(self, org: str, arrival: int, fresh: bool = False) -> Tuple[_Flight, bool]:
        with self._lock:
            slot = self._slots.setdefault(org, _Slot())
            if slot.planned is not None:
                slot.planned.fresh = slot.planned.fresh or fresh
                slot.planned.last_arrival = max(slot.planned.last_arrival, arrival)
                return slot.planned, False
            if slot.running is not None and slot.running.start_no > arrival:
                return slot.running, False                       # (a reader who tries again after a failure: this one started after his arrival)
            slot.planned = flight = _Flight(fresh, arrival)
            return flight, True

    def _close_planned(self, org: str, flight: _Flight, mark: int) -> bool:
        """The planned calculation is not going to be made (a kept result serves everybody who joined it): ``False`` when a reader who needs a real calculation (``fresh``) is among them, or when
        somebody came after ``mark`` (the number taken BEFORE the store was looked at): a write may have been saved between the look and now, and he came after it."""
        with self._lock:
            if flight.fresh or flight.last_arrival > mark:
                return False
            slot = self._slots.get(org)
            if slot is not None and slot.planned is flight:
                slot.planned = None
            self.served_from_store += 1                           # counted only when the plan is really closed by the kept result
            return True

    # ---- the leader
    def _lead(self, org: str, flight: _Flight, compute: Callable[[Callable[[str], None]], CentreResult], deadline: float) -> CentreResult:
        held = False
        try:
            self._wait_turn(org, flight, deadline)
            if not flight.fresh:                                 # the calculation that ran meanwhile may have been kept, and nothing written since: all who joined this plan came before the look - they are served
                with self._lock:
                    mark = self._no                              # before the look at the store: whoever comes after it may have come after a write that lands between the look and the closing
                kept = self._stored(org)
                if kept is not None and self._close_planned(org, flight, mark):
                    self._finish(org, flight, result=kept, held=False)
                    return kept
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
            token = self._read_token(org)                        # right after the start and BEFORE the snapshot: a write that lands after this moment is in no kept result
            taken = self._clock()
            self.at("after_token")
            late = time.monotonic() - (deadline - self.ceiling)
            if late > LATE_START_SECONDS:
                logger.warning("shared calculation of the centre %s began %.1f s after the request came (queues and the previous calculation)", org, late)
            result = compute(self.at)
            self.at("before_publish")
            self._keep(org, token, taken, result)                # before the waiters are woken: nobody comes between the answer and the store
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
            self.at("waiting_turn")                              # (a test: the leader of the plan stands here, the calculation it waits for is still running)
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


def clear_stored() -> None:
    """The local cache of the generations (``lg.register_local_cache``): the kept results of THIS process are forgotten (the object is looked up now: a test may have put another one in its place)."""
    COALESCER.clear_store()


lg.register_local_cache(clear_stored)

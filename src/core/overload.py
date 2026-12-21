"""AUTH-GATE: the server keeps answering under a burst of requests.

Every route is a sync ``def``: each step of a request goes through the thread pool (``T`` = 40 places) and the request holds its database connection between
the steps. Without a limit ``C`` (30) requests hold all the connections and wait for a thread while ``T`` (40) threads wait for a connection: the whole process stands
still until the wait for a connection (30 s) runs out. Three parts keep this from happening:

* ``ConcurrencyFuse`` - a pure ASGI middleware: at most ``L`` requests are in work at the same time, the others wait for a place up to ``W`` seconds and then get a fast
  503 with ``Retry-After`` BEFORE they enter a route (a request that has entered is never cut off). A client that hangs up while it waits takes no place.
* ``pool_timeout_handler`` - a connection that is not there in ``pool_timeout`` seconds is an honest 503 (for a write: «may have been saved»), not a 500.
* ``rule_violation`` - the arithmetic that makes the deadlock impossible: ``L < T`` and ``2 * L + RESERVE <= C`` (a request can hold TWO connections: its own and the one of
  its background task; ``RESERVE`` is for the sweep of the exam release, the checks of the container and requests that would take a third connection). Checked at the start: a warning, not a refusal.
* the heavy reads (ALGO-79 C2: the summary and the tabs of «Оплаты» - a whole-centre calculation each) have a queue of their OWN that is taken BEFORE the general one: ``HTTP_HEAVY_READ_LIMIT`` places
  (default 10 of the 16) and ``HTTP_HEAVY_QUEUE_WAIT_SECONDS`` of waiting.  The general queue is strict (no overtaking): a heavy read that waited INSIDE it would hold the writes behind it, so a heavy read
  waits first outside, holding no place of the general gate, no thread and no connection.  The limit is per process; ``HTTP_CONCURRENCY_LIMIT=0`` switches it off too.

``HTTP_CONCURRENCY_LIMIT=0`` switches the fuse off (the quick rollback).
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Deque, List, Optional, Tuple

from sqlalchemy import event
from sqlalchemy.orm import Session
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.core import algo_message, request_watch
from src.core.config import get_settings

logger = logging.getLogger(__name__)

RETRY_AFTER_SECONDS = "2"
BUSY_CODE = "server_busy"
BUSY_TEXT = "Сервер занят, повторите через несколько секунд"
BUSY_WRITE_TEXT = "Сервер занят. Действие могло сохраниться — обновите страницу и проверьте, прежде чем повторять"
CONNECTION_RESERVE = 6                                   # the sweep of the exam release (2); checks of the container; requests that would take a third connection, if any appear (the reconcile script is another process with its own engine)
REPORT_SECONDS = 10.0                                    # one line of the log per this time, when there were waits or refusals
POOL_LOG_SECONDS = 1.0

# Outside the fuse: the probes of the container and of the balancer must answer while the fuse is full.
EXEMPT_PATHS = frozenset({"/health/live", "/health/ready", "/health"})
# ALGO-79 C2: the reads that calculate the whole centre (mounted at /api/v1/auth: ``payments_router`` under the prefix of ``main_v2``).
HEAVY_READ_PATHS = frozenset({
    "/api/v1/auth/org/payments/summary", "/api/v1/auth/org/payments/status",       # the summary and the tabs (``payments_index`` shares their calculation)
    "/api/v1/auth/org/payments/income", "/api/v1/auth/org/payments/balances",      # ALGO-79 stage 2: the page «Поступления» and the balances are a whole-centre calculation too (``payments_income.py``, ``payments_reports.py``)
})
ARRIVED_KEY = "arrived_at"                               # ``scope["state"][ARRIVED_KEY]``: ``time.monotonic()`` at which the request came to the application (the shared calculation counts its wait from it)
HEAVY_MARGIN = 4                                         # the places the heavy reads never take: ``heavy <= L - 4`` (writes and light reads always find room)


def fuse_settings() -> Tuple[int, float]:
    """``(L, W)`` from the settings; ``L <= 0`` is a switched-off fuse. Read at every request: a test changes the environment and clears the settings cache."""
    s = get_settings()
    return int(s.http_concurrency_limit), float(s.http_queue_wait_seconds)


def heavy_settings() -> Tuple[int, float]:
    """``(H, W_heavy)``: the places of the heavy reads and how long one waits for a place; ``H <= 0`` is off - also when the whole fuse is off."""
    s = get_settings()
    limit = int(s.http_concurrency_limit)
    if limit <= 0:
        return 0, float(s.http_heavy_queue_wait_seconds)
    return min(int(s.http_heavy_read_limit), limit - HEAVY_MARGIN), float(s.http_heavy_queue_wait_seconds)      # the rule ``H <= L - 4`` is kept, not only warned about (<= 0: off)


def rule_violation(limit: int, threads: int, connections: int, heavy: int = 0) -> Optional[str]:
    """The text of the broken rule ``L < T and 2 * L + RESERVE <= C and H <= L - 4``, or ``None`` (also for a switched-off fuse)."""
    if limit <= 0:
        return None
    problems = []
    if heavy > limit - HEAVY_MARGIN and heavy > 0:
        problems.append(f"heavy reads H={heavy} must be at most L-{HEAVY_MARGIN}={limit - HEAVY_MARGIN}")
    if limit >= threads:
        problems.append(f"L={limit} must be less than the thread pool T={threads}")
    if 2 * limit + CONNECTION_RESERVE > connections:
        problems.append(f"2*L+{CONNECTION_RESERVE}={2 * limit + CONNECTION_RESERVE} exceeds the connection pool C={connections}")
    return "; ".join(problems) or None


def warn_if_rule_broken() -> Optional[str]:
    s = get_settings()
    text = rule_violation(int(s.http_concurrency_limit), int(s.thread_pool_size), int(s.db_pool_size) + int(s.db_max_overflow), int(s.http_heavy_read_limit))
    if text:
        logger.warning("overload rule broken (the server starts anyway): %s - a burst of requests can freeze the server", text)
    return text


WORKER_CONNECTION_BUDGET = 90                             # of max_connections=100 of the database: the rest is for the sweep, the checks, the scripts


def warn_if_workers_exceed_connections() -> Optional[str]:
    """READY1-FIX-B 13.1: the number of gunicorn workers (``WEB_CONCURRENCY``, one process when it is not set or is junk) times the pool of one process
    (``DB_POOL_SIZE + DB_MAX_OVERFLOW``) must stay within ``WORKER_CONNECTION_BUDGET``.  A warning, not a refusal (like the rule above)."""
    import os

    try:
        workers = max(1, int((os.environ.get("WEB_CONCURRENCY") or "1").strip()))
    except ValueError:
        workers = 1
    s = get_settings()
    per_process = int(s.db_pool_size) + int(s.db_max_overflow)
    total = workers * per_process
    if total <= WORKER_CONNECTION_BUDGET:
        return None
    text = f"WEB_CONCURRENCY={workers} x (DB_POOL_SIZE + DB_MAX_OVERFLOW = {per_process}) = {total} connections, more than {WORKER_CONNECTION_BUDGET} of the 100 the database allows"
    logger.warning("worker pools too big (the server starts anyway): %s - under a burst the database can refuse connections", text)
    return text


# ---------------------------------------------------------------------------------------------------------------------------- numbers for the log
class Stats:
    """What the fuse saw since the last line of the log. No addresses, names or tokens - only counts."""

    def __init__(self) -> None:
        self.waited = 0
        self.refused = 0
        self.dropped = 0                                 # the client hung up while it waited for a place
        self.max_queue = 0
        self._timer: Optional[asyncio.TimerHandle] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def note(self, loop: asyncio.AbstractEventLoop) -> None:
        """Arm the report: the line comes ``REPORT_SECONDS`` after the first event, so there is never more than one line per that time and no count stays unreported."""
        if self._timer is None or self._loop is not loop or self._timer.cancelled():   # (a timer of another, closed loop never fires)
            self._loop = loop
            self._timer = loop.call_later(REPORT_SECONDS, self.flush)

    def flush(self) -> None:
        self._timer = None
        if not (self.waited or self.refused or self.dropped):
            return
        logger.warning(
            "request fuse in the last %ds: waited for a place %d, refused with 503 %d, hung up while waiting %d, longest queue %d, in work now %d (in background after the answer %d)",
            int(REPORT_SECONDS), self.waited, self.refused, self.dropped, self.max_queue, request_watch.in_work(), request_watch.in_background(),
        )
        self.waited = self.refused = self.dropped = self.max_queue = 0


STATS = Stats()


# ---------------------------------------------------------------------------------------------------------------------------- the gate
class _Gate:
    """``limit`` places; a place that is freed goes straight to the one who waited longest (no queue jumping)."""

    def __init__(self, limit: int, loop: asyncio.AbstractEventLoop) -> None:
        self.limit = limit
        self.loop = loop
        self.active = 0
        self.waiters: Deque[asyncio.Future] = deque()

    def try_take(self) -> bool:
        if self.active < self.limit and not self.waiters:
            self.active += 1
            return True
        return False

    def release(self) -> None:
        self.active -= 1
        while self.waiters:
            waiter = self.waiters.popleft()
            if not waiter.done():
                self.active += 1                          # the place is handed over together with the result
                waiter.set_result(True)
                return

    def enqueue(self) -> asyncio.Future:
        waiter = self.loop.create_future()
        self.waiters.append(waiter)
        return waiter

    def leave(self, waiter: asyncio.Future) -> None:
        """The one who waits gives up: a place handed to him already is passed on, otherwise he just leaves the queue."""
        if waiter.done() and not waiter.cancelled():
            self.release()
        else:
            waiter.cancel()
            try:
                self.waiters.remove(waiter)
            except ValueError:
                pass


async def _watch(receive: Receive, buffered: List[Message]) -> bool:
    """While the request waits for a place: ``True`` when the client hangs up. The first message of a body (the whole body of an ordinary request) is kept for the route
    (``buffered``); a body that goes on (an upload) is not read further - its hang-up is seen later, by the route."""
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return True
        buffered.append(message)
        if message.get("more_body"):
            return False


def _ending_with_answer(send: Send, entry: "request_watch.Entry") -> Send:
    """ALGO-72 А3 / MONEY-ISSUED Д-3 (VI-4): the time of a long request stops when the LAST part of the answer is sent, not after the background tasks (the person has the answer already): ``request_watch.answer_sent``
    writes the line of a slow answer and marks the entry «ответ отдан» - it STAYS in the registry, because the place of the fuse is held until the tasks are done (a hung task is seen by the watchdog and counted in
    «in work»).  ``request_watch.end`` takes it out after the app returns, at the very moment the place goes back."""
    async def wrapped(message: Message) -> None:
        await send(message)
        if message.get("type") == "http.response.body" and not message.get("more_body", False):
            request_watch.answer_sent(entry)
    return wrapped


class ConcurrencyFuse:
    def __init__(self, app: ASGIApp, settings: Optional[Callable[[], Tuple[int, float]]] = None, heavy: Optional[Callable[[], Tuple[int, float]]] = None) -> None:
        self.app = app
        self._settings = settings or fuse_settings
        self._heavy_settings = heavy or (heavy_settings if settings is None else (lambda: (0, 0.0)))      # a test that gives its own settings has no heavy queue unless it asks for one
        self._gate: Optional[_Gate] = None
        self._heavy_gate: Optional[_Gate] = None

    def _gate_for(self, limit: int) -> _Gate:
        loop = asyncio.get_running_loop()
        gate = self._gate
        if gate is None or gate.loop is not loop or gate.limit != limit:
            gate = self._gate = _Gate(limit, loop)        # a new loop (a test) or a new limit; the requests of the old gate release into it
        return gate

    def _heavy_gate_for(self, limit: int) -> _Gate:
        loop = asyncio.get_running_loop()
        gate = self._heavy_gate
        if gate is None or gate.loop is not loop or gate.limit != limit:
            gate = self._heavy_gate = _Gate(limit, loop)
        return gate

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return
        limit, wait = self._settings()
        if limit <= 0:
            entry = request_watch.begin(scope, 0.0, asyncio.get_running_loop())
            marker = _COMMITS.set([])
            try:
                await self.app(scope, receive, _ending_with_answer(send, entry))
            finally:
                _COMMITS.reset(marker)
                request_watch.end(entry)
            return
        gate = self._gate_for(limit)
        buffered: List[Message] = []
        asked = request_watch.clock()
        heavy_gate: Optional[_Gate] = None
        waited = False
        if scope.get("method") == "GET" and scope.get("path") in HEAVY_READ_PATHS:
            scope.setdefault("state", {})[ARRIVED_KEY] = time.monotonic()      # BEFORE any waiting: the total wait of the shared calculation (stage 2: 25 s, nginx 30 s) counts from here
            heavy_limit, heavy_wait = self._heavy_settings()
            if heavy_limit > 0:                          # ALGO-79 C2: the queue of the heavy reads, BEFORE the general one; nothing of the general gate is held while we wait here
                heavy_gate = self._heavy_gate_for(heavy_limit)
                if not heavy_gate.try_take():
                    waited = True
                    outcome = await self._wait_for_place(heavy_gate, receive, heavy_wait, buffered, _request_id_of(scope))
                    if outcome != "taken":
                        await self._refuse(send, hung_up=outcome == "hung_up")
                        return
        general_held = False
        try:                                             # ONE place of exit: the heavy place (taken above) and the general one go back here, once each, in whatever way this block ends (a cancel included)
            if not gate.try_take():
                waited = True
                outcome = await self._wait_for_place(gate, receive, wait, buffered, _request_id_of(scope))
                if outcome != "taken":
                    await self._refuse(send, hung_up=outcome == "hung_up")
                    return
            general_held = True
            entry = request_watch.begin(scope, request_watch.clock() - asked, gate.loop)   # READY-1: the journal of long requests and the watchdog see it from here
            marker = _COMMITS.set([])
            try:
                await self.app(scope, _replaying(buffered, receive, waited), _ending_with_answer(send, entry))
            finally:
                _COMMITS.reset(marker)
                request_watch.end(entry)
        finally:
            if general_held:
                gate.release()
            if heavy_gate is not None:
                heavy_gate.release()

    async def _wait_for_place(self, gate: _Gate, receive: Receive, wait: float, buffered: List[Message], request_id: str = "-") -> str:
        """``"taken"`` (the place is ours), ``"timeout"`` or ``"hung_up"``. A cancel of the task goes through (it is never swallowed here)."""
        STATS.waited += 1
        waiter = gate.enqueue()
        STATS.max_queue = max(STATS.max_queue, len(gate.waiters))
        STATS.note(gate.loop)
        watcher = gate.loop.create_task(_watch(receive, buffered))
        outcome: Optional[str] = None
        try:
            outcome = await self._until_decided(gate, waiter, watcher, wait)
        finally:
            try:
                await _stop(watcher, request_id)
            except BaseException:                         # a cancel that came while the watcher was stopped: a place already handed over goes back
                if outcome == "taken":
                    gate.release()
                if watcher.done():                        # the watcher is left to end by itself: its outcome is read by someone in any case
                    _take_outcome(watcher)
                else:
                    watcher.add_done_callback(_take_outcome)
                raise
        return outcome

    @staticmethod
    async def _until_decided(gate: _Gate, waiter: asyncio.Future, watcher: asyncio.Task, wait: float) -> str:
        try:
            deadline = gate.loop.time() + wait
            pending = {waiter, watcher}
            while True:
                remaining = deadline - gate.loop.time()
                if remaining > 0:
                    await asyncio.wait(pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
                if watcher.done() and not watcher.cancelled() and watcher.exception() is None and watcher.result() is True:
                    gate.leave(waiter)
                    return "hung_up"
                if waiter.done() and not waiter.cancelled():
                    return "taken"
                if remaining <= 0:
                    gate.leave(waiter)
                    return "timeout"
                pending = {waiter}                        # the watcher stopped without a hang-up (a body that goes on): wait for the place alone
        except BaseException:
            gate.leave(waiter)
            raise

    @staticmethod
    async def _refuse(send: Send, *, hung_up: bool) -> None:
        if hung_up:
            STATS.dropped += 1
        else:
            STATS.refused += 1
        body = json.dumps({"detail": BUSY_TEXT, "code": BUSY_CODE, "nothing_written": True}, ensure_ascii=False).encode("utf-8")
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"retry-after", RETRY_AFTER_SECONDS.encode()),
            *(([(algo_message.HEADER.lower().encode(), algo_message.VALUE.encode())]) if algo_message.is_ours(BUSY_TEXT) else []),
        ]
        try:                                              # a hung-up client does not read it; the middleware around still wants an answer
            await send({"type": "http.response.start", "status": 503, "headers": headers})
            await send({"type": "http.response.body", "body": body})
        except Exception:                                 # noqa: BLE001
            pass


STOP_BUDGET_SECONDS = 1.0                                # the watcher of the queue is cancelled again and again for at most this long, then it is left alone
STOP_STEP_SECONDS = 0.05


def _request_id_of(scope: Scope) -> str:
    state = scope.get("state")
    request_id = state.get("request_id") if isinstance(state, dict) else None
    return str(request_id) if request_id else "-"


def _take_outcome(watcher: asyncio.Task) -> None:
    """Read the outcome of the watcher, so nobody gets «Task exception was never retrieved»."""
    if not watcher.cancelled():
        watcher.exception()


async def _stop(watcher: asyncio.Task, request_id: str = "-") -> None:
    """Stop the watcher of the queue and take its outcome. It never waits without a limit (READY-1 A-6): a cancel can be swallowed by a ``receive`` that has a cancel scope of its own
    (anyio), then the watcher goes on to wait for the hang-up of the client - so the cancel is repeated every ``STOP_STEP_SECONDS``, for ``STOP_BUDGET_SECONDS`` at most. A watcher that still
    lives after that is left (its outcome is read when it ends), ONE line of the log says so and the request goes on: the quiet fallback must shout.
    A cancel of OUR task is not swallowed: ``asyncio.wait`` raises it at once."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + STOP_BUDGET_SECONDS
    while not watcher.done():
        watcher.cancel()
        await asyncio.wait({watcher}, timeout=STOP_STEP_SECONDS)
        if loop.time() >= deadline:
            break
    if watcher.done():
        _take_outcome(watcher)
        return
    watcher.add_done_callback(_take_outcome)
    logger.warning("fuse watcher did not stop in %.1f s, left running: request_id=%s", STOP_BUDGET_SECONDS, request_id)


def _replaying(buffered: List[Message], receive: Receive, waited: bool = False) -> Receive:
    """What was read while the request waited goes to the route first, then the rest of the body from the client. A request that waited always gets the wrapper: a watcher that was
    left alive (``_stop``) may still append a message to ``buffered`` later, and every call looks into the buffer first. A request that did not wait gets its own ``receive``."""
    if not buffered and not waited:
        return receive

    async def replay() -> Message:
        if buffered:
            return buffered.pop(0)
        return await receive()

    return replay


# ---------------------------------------------------------------------------------------------------------------------------- a connection that is not there
_last_pool_log = 0.0


async def pool_timeout_handler(request: Request, exc: Exception) -> JSONResponse:
    """``sqlalchemy.exc.TimeoutError``: no connection in ``pool_timeout`` seconds. After the rule above this is an alarm, not the norm; one line of the log per second."""
    global _last_pool_log
    now = time.monotonic()
    if now - _last_pool_log >= POOL_LOG_SECONDS:
        _last_pool_log = now
        logger.warning("database pool: no connection in time (%s %s)", request.method, request.url.path)
    reading = request.method in ("GET", "HEAD", "OPTIONS")
    return JSONResponse(
        status_code=503,
        content={"detail": BUSY_TEXT if reading else BUSY_WRITE_TEXT, "code": BUSY_CODE},
        headers=algo_message.with_mark({"Retry-After": RETRY_AFTER_SECONDS}, BUSY_TEXT if reading else BUSY_WRITE_TEXT),
    )


# ---------------------------------------------------------------------------------------------------------------------------- a statement or a lock wait that ran out its limit
DB_LIMIT_SQLSTATES = frozenset({"57014", "55P03"})        # query_canceled (statement_timeout), lock_not_available (lock_timeout)
DB_LIMIT_CODE = "db_timeout"
DB_LIMIT_WRITE_TEXT = "Не сохранено, повторите"
DB_LIMIT_READ_TEXT = "Сервер не успел ответить, повторите"
DB_LIMIT_SAVED_TEXT = "Действие сохранено, но сервер не успел показать результат — обновите страницу"
DB_LIMIT_RETRY_AFTER = "5"


# READY-1 A-2: did THIS request already commit?  The list is made by the fuse for the request; the threads of the route copy the context, so they append to the same list
_COMMITS: contextvars.ContextVar[Optional[List[bool]]] = contextvars.ContextVar("request_commits", default=None)


@event.listens_for(Session, "after_commit")
def _note_commit(session: Session) -> None:
    """A real commit of a session (not the release of a savepoint: the transaction is still open then)."""
    holder = _COMMITS.get()
    if holder is not None and session.get_nested_transaction() is None:
        holder.append(True)


def committed_in_request() -> bool:
    return bool(_COMMITS.get())


def is_db_limit(exc: BaseException) -> bool:
    """``OperationalError`` of a cancelled statement / of a lock wait that ran out (READY-1: ``statement_timeout`` 120 s, ``lock_timeout`` 60 s in the engine of the application)."""
    return getattr(getattr(exc, "orig", None), "pgcode", None) in DB_LIMIT_SQLSTATES


async def db_limit_handler(request: Request, exc: Exception) -> JSONResponse:
    """The transaction of the request was rolled back as a whole (the session of the route rolls back on any exception): nothing was saved, so the text says so and the screen may repeat it - unless the request had already committed (A-2): then the action IS saved and the text says that."""
    reading = request.method in ("GET", "HEAD", "OPTIONS")
    saved = not reading and committed_in_request()        # the cancel came after the commit of this request: the action IS saved (A-2)
    logger.warning(
        "database limit: %s %s request_id=%s sqlstate=%s - rolled back, answered 503",
        request.method, request.url.path, getattr(request.state, "request_id", "-"), getattr(getattr(exc, "orig", None), "pgcode", None),
    )
    return JSONResponse(
        status_code=503,
        content={"detail": DB_LIMIT_READ_TEXT if reading else DB_LIMIT_SAVED_TEXT if saved else DB_LIMIT_WRITE_TEXT, "code": DB_LIMIT_CODE},
        headers=algo_message.with_mark({"Retry-After": DB_LIMIT_RETRY_AFTER}, DB_LIMIT_READ_TEXT if reading else DB_LIMIT_SAVED_TEXT if saved else DB_LIMIT_WRITE_TEXT),
    )

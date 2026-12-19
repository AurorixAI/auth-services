"""READY-1 (A2): the journal of long requests and the watchdog of a request that does not come back.

The load run of 10.12 lost one request (nginx 504 after 30 s, nothing in the journal of auth: a line is written only when a request ENDS). Two parts:

* the journal of long requests - a request that took more than ``SLOW_SECONDS`` (waiting for a place of the fuse + work) ends with one WARNING: method, path WITHOUT the values of
  its parameters, ``request_id``, the wait for the place, the time in work;
* the watchdog - a thread of its own, every ``SCAN_SECONDS``: a request in work more than ``STUCK_SECONDS`` is an ERROR with ``request_id``, path and seconds, and after it the evidence: the stacks of
  ALL threads, the list of tasks of the event loop (asked from the loop with ``call_soon_threadsafe``, an answer is waited for ``LOOP_WAIT_SECONDS``; no answer is an ERROR of its own: the loop is
  blocked) and a snapshot of ``pg_stat_activity`` (state, wait, ages, the operator cut to 60 characters with its literals and numbers masked - no personal data). Not more than once per ``DUMP_EVERY_SECONDS``.

The watchdog holds no lock and never touches a request: the registry is one dict that the loop changes (``begin`` / ``end``: one assignment) and the thread only copies (``dict.copy`` is atomic).
"""
from __future__ import annotations

import asyncio
import logging
import re
import sys
import threading
import time
import traceback
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

SLOW_SECONDS = 5.0
STUCK_SECONDS = 20.0
STUCK_SECONDS_IMPORT_COMMIT = 110.0      # REL-7 п.4: the write of an import of up to 500 rows takes up to ~50 s and may take 100 s (M41); the proxy answers at 120 s - the line «too long» is for what outlives THAT
SCAN_SECONDS = 5.0
DUMP_EVERY_SECONDS = 60.0
LOOP_WAIT_SECONDS = 1.0
MAX_REQUESTS_IN_RECORD = 10
MAX_STACK_FRAMES = 25
MAX_TASK_LINES = 60
OPERATOR_CHARS = 60

clock: Callable[[], float] = time.monotonic          # a test replaces it with its own clock


# ---------------------------------------------------------------------------------------------------------------------------- what is in work
class Entry:
    __slots__ = ("scope", "loop", "started", "waited", "answered")

    def __init__(self, scope: Dict[str, Any], loop: Optional[asyncio.AbstractEventLoop], started: float, waited: float) -> None:
        self.scope = scope
        self.loop = loop
        self.started = started                         # the moment the request got its place (work starts here)
        self.waited = waited                           # seconds that it waited for the place of the fuse
        self.answered: Optional[float] = None          # MONEY-ISSUED Д-3 (VI-4): the moment the LAST part of the answer was sent; the entry stays in the registry (the place of the fuse is held) until the background tasks are done

    @property
    def method(self) -> str:
        return str(self.scope.get("method") or "-")

    @property
    def request_id(self) -> str:
        state = self.scope.get("state")
        rid = state.get("request_id") if isinstance(state, dict) else None
        return str(rid) if rid else "-"

    @property
    def path(self) -> str:
        return route_path(self.scope)

    @property
    def stuck_after(self) -> float:
        """Seconds of work after which the request is «stuck»: one number for every route, the write of an import has its own (under the term of the proxy)."""
        return STUCK_SECONDS_IMPORT_COMMIT if self.method == "POST" and self.path.endswith("/org/import/commit") else STUCK_SECONDS


_ACTIVE: Dict[int, Entry] = {}

_SEGMENT_WITH_VALUE = re.compile(r"(?!v\d+$)[^/]*\d[^/]*|[^/]{20,}")


def route_path(scope: Dict[str, Any]) -> str:
    """The path of the route with ``{parameter}`` names (``/org/groups/{group_id}``), never the values. A route that was not found (404, a path that no route matched): every segment with a digit or
    longer than 19 characters (ids, codes, tokens) becomes ``{}``."""
    route = scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str) and template:
        return template
    parts = str(scope.get("path") or "/").split("/")
    return "/".join("{}" if _SEGMENT_WITH_VALUE.fullmatch(p) else p for p in parts)


def begin(scope: Dict[str, Any], waited: float, loop: Optional[asyncio.AbstractEventLoop] = None) -> Entry:
    entry = Entry(scope, loop, clock(), waited)
    _ACTIVE[id(entry)] = entry
    return entry


def answer_sent(entry: Entry) -> None:
    """MONEY-ISSUED Д-3 (VI-4): the LAST part of the answer is sent - the person has it.  A request that was slow UNTIL the answer is one WARNING now (the time to the answer: the background tasks do not count into it); the entry
    stays in the registry marked «ответ отдан» (``answered``): the place of the fuse is held until the tasks are done, so the count «in work» and the watchdog still see it.  Never raises; the second call writes nothing."""
    if entry.answered is not None or id(entry) not in _ACTIVE:
        return
    entry.answered = clock()
    _slow_line(entry)


def _slow_line(entry: Entry) -> None:
    try:
        worked = (entry.answered if entry.answered is not None else clock()) - entry.started
        if entry.waited + worked > SLOW_SECONDS:
            logger.warning(
                "slow request %s %s request_id=%s waited_for_place=%.1fs in_work=%.1fs",
                entry.method, entry.path, entry.request_id, entry.waited, worked,
            )
    except Exception:                                  # noqa: BLE001
        pass


def end(entry: Entry) -> None:
    """Take the request out of the registry (after the background tasks, when the place of the fuse goes back); a request that was slow and was not answered before is one WARNING.  Never raises: the journal must not break an answer."""
    if _ACTIVE.pop(id(entry), None) is None:           # already ended: the second call writes nothing
        return
    if entry.answered is None:                         # (the answer was not seen - an error before it: the time is the whole of it)
        _slow_line(entry)


def in_work() -> int:
    """Requests that hold a place right now, the ones in the background after the answer included (for the line of the fuse)."""
    return len(_ACTIVE)


def in_background() -> int:
    """Of them: the ones whose answer is given and whose background tasks are not done."""
    return sum(1 for e in _ACTIVE.copy().values() if e.answered is not None)


# ---------------------------------------------------------------------------------------------------------------------------- evidence
def format_thread_stacks(skip_ident: Optional[int] = None) -> str:
    names = {t.ident: t.name for t in threading.enumerate()}
    blocks: List[str] = []
    for ident, frame in sorted(sys._current_frames().items()):
        if ident == skip_ident:
            continue
        stack = "".join(traceback.format_stack(frame, limit=MAX_STACK_FRAMES)).rstrip()
        blocks.append(f"--- thread {names.get(ident, '?')} ({ident})\n{stack}")
    return "\n".join(blocks)


def _task_lines(loop: asyncio.AbstractEventLoop) -> List[str]:
    lines: List[str] = []
    for task in asyncio.all_tasks(loop):
        coro = task.get_coro()
        name = getattr(coro, "__qualname__", None) or type(coro).__name__
        where = ""
        try:
            stack = task.get_stack(limit=1)
            if stack:
                where = f" at {stack[0].f_code.co_filename.rsplit('/', 1)[-1]}:{stack[0].f_lineno}"
        except Exception:                              # noqa: BLE001
            pass
        lines.append(f"{name}{where}{' (done)' if task.done() else ''}")
    lines.sort()
    return lines


def collect_tasks(loop: Optional[asyncio.AbstractEventLoop]) -> Optional[List[str]]:
    """The tasks of the loop, asked FROM the loop (``call_soon_threadsafe``); ``None`` when the loop did not answer in ``LOOP_WAIT_SECONDS`` (it is blocked) or is closed."""
    if loop is None or loop.is_closed():
        return None
    holder: List[List[str]] = []
    done = threading.Event()

    def ask() -> None:
        try:
            holder.append(_task_lines(loop))
        finally:
            done.set()

    try:
        loop.call_soon_threadsafe(ask)
    except RuntimeError:                               # the loop closed meanwhile
        return None
    if not done.wait(LOOP_WAIT_SECONDS) or not holder:
        return None
    return holder[0]


_LITERAL = re.compile(r"'(?:[^']|'')*'|'[^']*$")
_NUMBER = re.compile(r"\b\d+(?:\.\d+)?\b")


def mask_operator(sql: Optional[str]) -> str:
    """The beginning of an operator for the journal: literals and numbers masked, spaces collapsed, ``OPERATOR_CHARS`` characters. Values of a query (names, e-mails, ids) are not for a journal."""
    text = _NUMBER.sub("?", _LITERAL.sub("'?'", sql or ""))
    return re.sub(r"\s+", " ", text).strip()[:OPERATOR_CHARS]


_PG_SQL = """
SELECT pid, state, wait_event_type, wait_event,
       round(EXTRACT(EPOCH FROM (now() - query_start))::numeric, 1) AS query_age_s,
       round(EXTRACT(EPOCH FROM (now() - xact_start))::numeric, 1) AS xact_age_s,
       pg_blocking_pids(pid) AS blocked_by,
       left(query, 400) AS operator
FROM pg_stat_activity
WHERE datname = current_database() AND pid <> pg_backend_pid() AND state IS DISTINCT FROM 'idle'
ORDER BY xact_start NULLS LAST
LIMIT 40
"""


def pg_snapshot() -> List[str]:
    """Who works, who waits and for whom in the database of the application: one short connection of its own (the pool may be exhausted just now), a limit of 3 s. States, waits, ages and the beginning of
    the operator (masked) - nothing else. Never raises: a snapshot that could not be taken is a line saying so (with the class of the error only: the text of a connection error carries hosts)."""
    try:
        from sqlalchemy import create_engine, text
        from sqlalchemy.pool import NullPool

        from src.core.config import get_settings
        from src.core.db_timezone import _is_postgres, utc_connect_args

        url = get_settings().database_url
        if not _is_postgres(url):
            return ["pg_stat_activity: not a PostgreSQL database"]
        args = utc_connect_args(url, {"connect_timeout": 3})
        args["options"] = f"{args.get('options', '')} -c statement_timeout=3000".strip()
        engine = create_engine(url, poolclass=NullPool, connect_args=args)
        try:
            with engine.connect() as conn:
                rows = conn.execute(text(_PG_SQL)).mappings().all()
        finally:
            engine.dispose()
        lines = [
            f"pid={r['pid']} state={r['state']} wait={r['wait_event_type']}/{r['wait_event']} query_age_s={r['query_age_s']} xact_age_s={r['xact_age_s']} "
            f"blocked_by={list(r['blocked_by'] or [])} operator={mask_operator(r['operator'])!r}"
            for r in rows
        ]
        return lines or ["pg_stat_activity: no active sessions"]
    except Exception as exc:                           # noqa: BLE001
        return [f"pg_stat_activity: not taken ({type(exc).__name__})"]


# ---------------------------------------------------------------------------------------------------------------------------- the watchdog
class Watchdog:
    def __init__(self, snapshot: Optional[Callable[[], List[str]]] = None) -> None:
        self._snapshot = snapshot or pg_snapshot
        self._last_dump: Optional[float] = None
        self._reported: set = set()                    # (id, start time) of the stuck requests whose line is already written (A-4)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def scan(self) -> bool:
        """One round (the thread calls it every ``SCAN_SECONDS``; a test calls it with its own clock). ``True`` when the evidence was written."""
        now = clock()
        active = _ACTIVE.copy()
        self._reported &= {(k, e.started) for k, e in active.items()}   # a request that has ended is forgotten; the key has the start time: CPython reuses the id of a freed object (A-4)
        stuck = sorted((e for e in active.values() if now - (e.started if e.answered is None else e.answered) > (e.stuck_after if e.answered is None else STUCK_SECONDS)), key=lambda e: e.started)          # VI-4: after the answer the time counts from the answer
        if not stuck:
            return False
        heavy = self._last_dump is None or now - self._last_dump >= DUMP_EVERY_SECONDS
        # A-4: the line about a stuck request is written at once, for a NEW one even inside the minute; only the evidence below (stacks, tasks, the database) waits for its minute
        shown = stuck[:MAX_REQUESTS_IN_RECORD] if heavy else [e for e in stuck if (id(e), e.started) not in self._reported][:MAX_REQUESTS_IN_RECORD]
        for entry in shown:
            self._reported.add((id(entry), entry.started))
            if entry.answered is not None:          # VI-4: the answer is given, a background task holds the place of the fuse
                logger.error(
                    "background task after the answer holds a place too long (фоновая задача): %s %s request_id=%s answered_after=%.1fs in_background=%.1fs; in work now %d (in background %d), stuck %d",
                    entry.method, entry.path, entry.request_id, entry.answered - entry.started, now - entry.answered, in_work(), in_background(), len(stuck),
                )
                continue
            logger.error(
                "request in work too long: %s %s request_id=%s in_work=%.1fs waited_for_place=%.1fs; in work now %d, stuck %d",
                entry.method, entry.path, entry.request_id, now - entry.started, entry.waited, in_work(), len(stuck),
            )
        if not heavy:
            return False
        self._last_dump = now
        me = threading.get_ident()
        logger.error("request watchdog: stacks of all threads\n%s", format_thread_stacks(skip_ident=me))
        tasks = collect_tasks(stuck[0].loop)
        if tasks is None:
            logger.error("request watchdog: the event loop did not answer in %.0f s - the event loop is blocked (цикл событий заблокирован)", LOOP_WAIT_SECONDS)
        else:
            shown = tasks[:MAX_TASK_LINES]
            logger.error("request watchdog: %d asyncio tasks\n%s%s", len(tasks), "\n".join(shown), f"\n... and {len(tasks) - len(shown)} more" if len(tasks) > len(shown) else "")
        logger.error("request watchdog: pg_stat_activity\n%s", "\n".join(self._snapshot()))
        return True

    def _run(self) -> None:
        while not self._stop.wait(SCAN_SECONDS):
            try:
                self.scan()
            except Exception:                          # noqa: BLE001 - the watchdog never dies of its own error
                logger.exception("request watchdog: a round failed")

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="request-watchdog", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None


WATCHDOG = Watchdog()

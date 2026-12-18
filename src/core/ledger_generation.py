"""READY-1 Б 4.1: the GENERATIONS of the ledger of a centre - the counters that make the cache of the summaries exact and good for two processes.

Redis holds only counters: ``<prefix>:ledger-gen:<org>`` (a write of the centre) and ``<prefix>:ledger-gen:all`` (a write that touches every centre or whose centre is not known: a price of a group, a bulk
statement, the test clock).  The prefix is ``algo:<APP_ENV>:`` (the compose of every environment has its own Redis; the name of the environment keeps a shared one apart too).  The cache itself lives in
the memory of each process and keeps the pair of generations (and the business day) read BEFORE the calculation: it is good only while they are the same.

Redis unavailable -> ``read_token`` answers ``None`` (no cache: the calculation every time, right but slower), one WARNING a minute.  ``bump`` never raises (it runs after the commit of a payment that is
saved already): a failure is a WARNING (one an interval), the raise is kept and sent with the next success, and the cache of THIS process is cleared (the other process may lag by the time of its cache, 15 s - accepted, ROADMAP READY-1 Б 4.1)."""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Iterable, List, Optional, Tuple

from src.core import redis_client
from src.core.config import get_settings

logger = logging.getLogger(__name__)

WARN_EVERY_SECONDS = 60.0
DIRECT_RETRY_SECONDS = 2.0        # READY1-FIX-B 12.3+: after a failed direct attempt the next one comes not sooner (a dead Redis costs the timeout of the client, 0.5 s, on EVERY write otherwise)
Token = Tuple[str, str, str]      # (generation of the centre, general generation, business day)

_lock = threading.Lock()
_last_warning = float("-inf")
_direct_blocked_until = float("-inf")
_local_caches: List[Callable[[], None]] = []


def _now() -> float:
    return time.monotonic()


def key_prefix() -> str:
    return f"algo:{get_settings().app_env or 'dev'}:ledger-gen:"


def org_key(org_id) -> str:
    return f"{key_prefix()}{org_id}"


def all_key() -> str:
    return f"{key_prefix()}all"


def register_local_cache(clear: Callable[[], None]) -> None:
    """A function that forgets the cache of THIS process (the cache lives in a service module, the hook must not import it)."""
    if clear not in _local_caches:
        _local_caches.append(clear)


class LocalGenerations:
    """ALGO-79 C1b: the counter of THIS process by centre (and a general one).  A write of this process raises it right after the commit and BEFORE the raise in Redis, so a reader of this process sees
    his own process's write even when Redis does not answer; it is part of the token of a stored result.  Two objects stand for two processes in a test."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._orgs: dict = {}
        self._general = 0

    def raise_(self, org_ids: Iterable = (), general: bool = False) -> None:
        with self._lock:
            for org in org_ids:
                self._orgs[str(org)] = self._orgs.get(str(org), 0) + 1
            if general:
                self._general += 1

    def raise_all(self) -> None:
        """Every stored result of this process is out of date (the local caches were cleared)."""
        with self._lock:
            self._general += 1

    def read(self, org_id) -> Tuple[int, int]:
        with self._lock:
            return self._orgs.get(str(org_id), 0), self._general


LOCAL = LocalGenerations()


def read_full_token(org_id, day: str, local: Optional[LocalGenerations] = None) -> Optional[Tuple[str, str, str, Tuple[int, int]]]:
    """``read_token`` plus the local counter of the process (read FIRST: a write that lands between the two reads moves the counter of Redis past the token as well); ``None`` = Redis is not available."""
    mine = (local or LOCAL).read(org_id)
    token = read_token(org_id, day)
    return None if token is None else (*token, mine)


def local_bump(org_ids: Iterable, general: bool = False) -> None:
    """After the commit, BEFORE ``bump`` (a failed raise in Redis does not hide the write from this process).  Never raises."""
    try:
        LOCAL.raise_([str(o) for o in org_ids], general)
    except Exception:  # noqa: BLE001 - the data is saved already
        logger.exception("ledger generations: the local counter could not be raised")
        LOCAL.raise_all()


def clear_local_caches() -> None:
    LOCAL.raise_all()
    for clear in list(_local_caches):
        try:
            clear()
        except Exception:  # noqa: BLE001 - never break the caller
            logger.exception("ledger cache: the local cache could not be cleared")


def _warn(reason: str) -> None:
    """One WARNING a minute (LESSONS 248: a silent fallback must be seen, and a request must not write a line)."""
    global _last_warning
    now = _now()
    with _lock:
        if now - _last_warning < WARN_EVERY_SECONDS:
            return
        _last_warning = now
    logger.warning("ledger summary cache is off: %s (the summaries are worked out on every ask)", reason)


def read_token(org_id, day: str) -> Optional[Token]:
    """The generations of the centre and the general one, NOW, with the business day; ``None`` = Redis is not available, do not cache."""
    r = redis_client.get_redis()
    if r is None:
        _warn("Redis is not available")
        return None
    try:
        mine, general = r.mget([org_key(org_id), all_key()])
    except Exception as exc:  # noqa: BLE001 - any failure of the store means "no cache"
        redis_client.mark_down(exc)
        _warn(f"Redis failed ({type(exc).__name__})")
        return None
    return (mine or "0", general or "0", day)


_pending_orgs: set = set()        # raises that were skipped or failed: sent with the next successful attempt (of ANY centre) - a lost raise would leave the other process with a stale summary
_pending_general = False


def _fail(reason: str, orgs, general: bool) -> None:
    """The failure way: keep the raise for later, one WARNING an interval (``_warn``), forget the cache of THIS process."""
    global _pending_general
    with _lock:
        _pending_orgs.update(orgs)
        _pending_general = _pending_general or general
    _warn(reason)
    clear_local_caches()


def bump(org_ids: Iterable, general: bool = False) -> None:
    """Raise the counters of the centres (and the general one), with the raises that failed before.  Never raises.

    Known narrow race (accepted): thread A, after a successful send, clears the set of the pending centres; thread B has just added a FAILED raise of the same centre
    in between -> it is wiped.  The consequence is bounded by the cache lifetime of the summaries (15 s)."""
    global _direct_blocked_until, _pending_general
    try:
        orgs = [str(o) for o in org_ids]
    except Exception:  # noqa: BLE001
        orgs = []
    try:
        if not orgs and not general:
            return
        if _now() < _direct_blocked_until:          # a direct attempt failed a moment ago: no new wait for the timeout, the failure way at once
            _fail("Redis did not answer a moment ago (the raise is kept and sent later)", orgs, general)
            return
        with _lock:
            send_orgs = set(orgs) | _pending_orgs
            send_general = general or _pending_general
        r = redis_client.get_redis_direct()         # READY1-FIX-B 12.3: its own client, past the «down» mark of the others, no retries, short timeouts
        if r is None:
            _fail("Redis is not available", orgs, general)
            return
        pipe = r.pipeline(transaction=False)
        for org in sorted(send_orgs):
            pipe.incr(org_key(org))
        if send_general:
            pipe.incr(all_key())
        pipe.execute()
        with _lock:
            _pending_orgs.difference_update(send_orgs)
            _pending_general = False if send_general else _pending_general
        _direct_blocked_until = float("-inf")
    except Exception as exc:  # noqa: BLE001 - the data is saved already; a 500 now would be a lie
        _direct_blocked_until = _now() + DIRECT_RETRY_SECONDS
        _fail(f"the generation could not be raised ({type(exc).__name__}: {exc}); the other process may serve a stale summary until its cache expires", orgs, general)


def reset_for_tests() -> None:
    global _last_warning, _direct_blocked_until, _pending_general
    _last_warning = float("-inf")
    _direct_blocked_until = float("-inf")
    _pending_orgs.clear()
    _pending_general = False

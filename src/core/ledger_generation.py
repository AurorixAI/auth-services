"""READY-1 Б 4.1: the GENERATIONS of the ledger of a centre - the counters that make the cache of the summaries exact and good for two processes.

Redis holds only counters: ``<prefix>:ledger-gen:<org>`` (a write of the centre) and ``<prefix>:ledger-gen:all`` (a write that touches every centre or whose centre is not known: a price of a group, a bulk
statement, the test clock).  The prefix is ``algo:<APP_ENV>:`` (the compose of every environment has its own Redis; the name of the environment keeps a shared one apart too).  The cache itself lives in
the memory of each process and keeps the pair of generations (and the business day) read BEFORE the calculation: it is good only while they are the same.

Redis unavailable -> ``read_token`` answers ``None`` (no cache: the calculation every time, right but slower), one WARNING a minute.  ``bump`` never raises (it runs after the commit of a payment that is
saved already): a failure is an ERROR and the cache of THIS process is cleared (the other process may lag by the time of its cache, 15 s - accepted, ROADMAP READY-1 Б 4.1)."""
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
ERROR_EVERY_SECONDS = 60.0
Token = Tuple[str, str, str]      # (generation of the centre, general generation, business day)

_lock = threading.Lock()
_last_warning = float("-inf")
_last_error = float("-inf")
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


def clear_local_caches() -> None:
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


def _error(reason: str) -> None:
    """One ERROR a minute: with a dead Redis every write fails, and a line per write would bury the log."""
    global _last_error
    now = _now()
    with _lock:
        if now - _last_error < ERROR_EVERY_SECONDS:
            return
        _last_error = now
    logger.error("ledger summary cache: %s; the other process may serve a stale summary until its cache expires", reason)


def _fail(reason: str) -> None:
    _error(reason)
    clear_local_caches()


def bump(org_ids: Iterable, general: bool = False) -> None:
    """Raise the counters of the centres (and the general one).  Never raises."""
    global _direct_blocked_until
    try:
        orgs = [str(o) for o in org_ids]
        if not orgs and not general:
            return
        if _now() < _direct_blocked_until:          # a direct attempt failed a moment ago: no new wait for the timeout, the failure way at once
            _fail("Redis did not answer a moment ago: the attempt is not repeated for 2 s")
            return
        r = redis_client.get_redis_direct()         # READY1-FIX-B 12.3: past the «down» mark of the others (one failed read must not silence the raises of the next 15 s); the timeouts of the client are short
        if r is None:
            _warn("Redis is not available")
            clear_local_caches()
            return
        pipe = r.pipeline(transaction=False)
        for org in orgs:
            pipe.incr(org_key(org))
        if general:
            pipe.incr(all_key())
        pipe.execute()
        _direct_blocked_until = float("-inf")
    except Exception as exc:  # noqa: BLE001 - the data is saved already; a 500 now would be a lie
        _direct_blocked_until = _now() + DIRECT_RETRY_SECONDS
        _error(f"the generation could not be raised ({type(exc).__name__}: {exc})")
        try:
            redis_client.mark_down(exc)
        except Exception:  # noqa: BLE001
            pass
        clear_local_caches()


def reset_for_tests() -> None:
    global _last_warning, _last_error, _direct_blocked_until
    _last_warning = float("-inf")
    _last_error = float("-inf")
    _direct_blocked_until = float("-inf")

"""The one lazily created Redis client for short-lived counters (rate limits, login throttle).

The compose files give the service its own Redis (``REDIS_URL``); ``redis`` is a declared dependency.
A counter store must never take the service down with it, so:

* connect/read timeouts are short (a dead Redis costs the first call at most ~1 s (0.5 s timeout, one retry without a pause), once; the ledger counters have their own client with 0.3 s and no retries);
* after a failure the client is reported as absent (``None``) for ``RETRY_AFTER_FAILURE_SECONDS``, so
  callers run on their per-process in-memory fallback instead of paying the timeout on every request;
* nothing here raises: callers get a client or ``None``.
"""
from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger(__name__)

RETRY_AFTER_FAILURE_SECONDS = 15.0
_SOCKET_TIMEOUT_SECONDS = 0.5
_DIRECT_TIMEOUT_SECONDS = 0.3   # the client of the counters of the ledger: no retries, a failed attempt costs at most this (READY1-FIX-B 12.3)

_lock = threading.Lock()
_client = None
_direct_client = None
_down_until = 0.0


def _now() -> float:
    return time.monotonic()


def get_redis():
    """The shared client, or None while Redis is unavailable (callers fall back to process memory)."""
    if _now() < _down_until:
        return None
    return _make_client()


def get_redis_direct():
    """A client of its OWN, WITHOUT the «down» pause and WITHOUT retries (READY1-FIX-B 12.3): for the counters of the generations of the ledger, a write that must be tried
    even right after a failure of another call (a skipped raise leaves the other process with a stale summary).  redis-py retries a failed call 10 times by default (2.5-11 s);
    here ``Retry(NoBackoff(), 0)`` and 0.3 s timeouts: a failed attempt costs at most about 0.3 s.  The shared client ``get_redis`` is not touched.  ``None`` only when the client cannot be made."""
    global _direct_client
    if _direct_client is not None:
        return _direct_client
    with _lock:
        if _direct_client is not None:
            return _direct_client
        try:
            import redis
            from redis.backoff import NoBackoff
            from redis.retry import Retry

            from src.core.config import get_settings

            _direct_client = redis.Redis.from_url(
                get_settings().redis_url,
                socket_connect_timeout=_DIRECT_TIMEOUT_SECONDS,
                socket_timeout=_DIRECT_TIMEOUT_SECONDS,
                retry=Retry(NoBackoff(), 0),
                decode_responses=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis client for the ledger counters could not be made (%s: %s)", type(exc).__name__, exc)
            return None
    return _direct_client


def _make_client():
    global _client
    if _client is not None:
        return _client
    with _lock:
        if _client is not None:
            return _client
        try:
            import redis  # imported here: a missing package must degrade to memory, not break startup

            from src.core.config import get_settings

            from redis.backoff import NoBackoff
            from redis.retry import Retry

            _client = redis.Redis.from_url(
                get_settings().redis_url,
                socket_connect_timeout=_SOCKET_TIMEOUT_SECONDS,
                socket_timeout=_SOCKET_TIMEOUT_SECONDS,
                retry=Retry(NoBackoff(), 1),    # one retry without a pause (the default of older redis-py: 10 with pauses = 2-7 s a call)
                decode_responses=True,
            )
        except Exception as exc:  # noqa: BLE001 - any failure here means "no Redis"
            mark_down(exc)
            return None
    return _client


def mark_down(error: BaseException) -> None:
    """Report that a Redis call failed: callers use memory for the next RETRY_AFTER_FAILURE_SECONDS."""
    global _down_until
    first = _now() >= _down_until
    _down_until = _now() + RETRY_AFTER_FAILURE_SECONDS
    if first:  # one line per outage, not one per request; ERROR (ALGO-72 А5): ALGO-68 puts the alert rule on this line - the counters of the protection from guessing are in the memory of the process now
        logger.error(
            "Redis unavailable (%s: %s): rate limits and login throttling fall back to per-process memory",
            type(error).__name__,
            error,
        )


def reset_for_tests() -> None:
    """Forget the client and any 'down' mark (tests swap the client or the clock)."""
    global _client, _direct_client, _down_until
    with _lock:
        _client = None
        _direct_client = None
        _down_until = 0.0

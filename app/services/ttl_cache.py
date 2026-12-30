"""A small in-process cache for slow external lookups (Yahoo, TSP).

Pages used to call Yahoo Finance and download the TSP CSV on every load, and a
failed lookup was retried by every caller, each waiting out its own timeout
(ROADMAP P0-5, P0-6, PERF-8). Values live in this process only: the web app is
one uvicorn process, and the Celery worker keeps its own copy.

Failures are cached too, for a shorter time, so an outage costs one timeout per
``failure_ttl`` instead of one per page load.
"""
import time
from collections.abc import Awaitable, Callable
from typing import Any

_MISSING = object()
_entries: dict[Any, tuple[float, Any]] = {}


def get(key: Any) -> Any:
    """Return the cached value, or ``_MISSING`` when absent or expired."""
    entry = _entries.get(key)
    if entry is None:
        return _MISSING
    expires_at, value = entry
    if time.monotonic() >= expires_at:
        _entries.pop(key, None)
        return _MISSING
    return value


def put(key: Any, value: Any, ttl: float) -> None:
    _entries[key] = (time.monotonic() + ttl, value)


async def cached(
    key: Any,
    fetch: Callable[[], Awaitable[Any]],
    *,
    ttl: float,
    failure_ttl: float,
    is_failure: Callable[[Any], bool] = lambda value: value is None,
) -> Any:
    """Return ``fetch()``'s result, reusing it for ``ttl`` seconds.

    A result for which ``is_failure`` is true, or an exception (re-raised), is
    remembered for ``failure_ttl`` seconds instead. A remembered exception comes
    back as the failure value ``None``.
    """
    value = get(key)
    if value is not _MISSING:
        return value
    try:
        value = await fetch()
    except Exception:
        put(key, None, failure_ttl)
        raise
    put(key, value, failure_ttl if is_failure(value) else ttl)
    return value


def invalidate(key: Any) -> None:
    _entries.pop(key, None)


def clear() -> None:
    """Forget everything (tests)."""
    _entries.clear()

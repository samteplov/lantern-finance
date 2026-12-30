"""How long requests and outside calls take (ROADMAP ENG-10).

Lines go to the ``app.timing`` logger, so they show in Dozzle with the rest of
the app's log. Slow ones are logged as warnings:
- each request: ``request GET /reports 200 84.2ms`` (no query string, so
  search terms never reach the log; /static and /health are skipped);
- each outside call: ``external yahoo.price VTI 412.0ms ok``.
"""
import logging
import time
from contextlib import contextmanager

logger = logging.getLogger("app.timing")

SLOW_REQUEST_MS = 1000
SLOW_EXTERNAL_MS = 3000
SKIP_PREFIXES = ("/static/", "/health", "/favicon.ico")


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


@contextmanager
def timed(what: str, detail: str = ""):
    """Time an outside call: ``with timed("tsp.csv"): ...``. Re-raises errors."""
    start = time.perf_counter()
    outcome = "ok"
    try:
        yield
    except BaseException:
        outcome = "error"
        raise
    finally:
        ms = _ms(start)
        level = logging.WARNING if ms > SLOW_EXTERNAL_MS else logging.INFO
        logger.log(level, "external %s %s%.1fms %s", what, f"{detail} " if detail else "", ms, outcome)


class RequestTimingMiddleware:
    """Pure ASGI (no BaseHTTPMiddleware), so streamed responses aren't buffered."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path", "").startswith(SKIP_PREFIXES):
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        status = {"code": 500}

        async def capture(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)
        try:
            await self.app(scope, receive, capture)
        finally:
            ms = _ms(start)
            level = logging.WARNING if ms > SLOW_REQUEST_MS else logging.INFO
            logger.log(level, "request %s %s %s %.1fms", scope.get("method"), scope.get("path"), status["code"], ms)

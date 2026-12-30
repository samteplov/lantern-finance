"""Reject oversized uploads before they are read (ROADMAP B-11).

Starlette parses a multipart body, spooling the whole file to disk, before the
route runs, so the routes' own size checks only ran after a 2 GB upload had
been written. This middleware answers a declared ``Content-Length`` over the
limit without reading the body, and stops reading a body without a declared
length as soon as it passes the limit.

Each rule answers in the format its route already uses for "too large".
"""
import re
from collections.abc import Callable
from dataclasses import dataclass

from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Multipart boundaries, headers and the other form fields.
MULTIPART_OVERHEAD = 64 * 1024


@dataclass(frozen=True)
class UploadLimit:
    method: str
    path: re.Pattern
    max_bytes: int
    response: Callable[[], Response]


class _TooLarge(Exception):
    pass


def _contains_too_large(exc: BaseException) -> bool:
    if isinstance(exc, _TooLarge):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_contains_too_large(inner) for inner in exc.exceptions)
    return False


class UploadSizeLimitMiddleware:
    def __init__(self, app: ASGIApp, limits: list[UploadLimit]):
        self.app = app
        self.limits = limits

    def _limit_for(self, scope: Scope) -> UploadLimit | None:
        for limit in self.limits:
            if scope.get("method") == limit.method and limit.path.fullmatch(scope.get("path", "")):
                return limit
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = self._limit_for(scope) if scope["type"] == "http" else None
        if limit is None:
            await self.app(scope, receive, send)
            return

        declared = None
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
        if declared is not None and declared > limit.max_bytes:
            await limit.response()(scope, receive, send)
            return

        received = 0
        exceeded = False
        forwarded = False

        async def limited_receive() -> Message:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit.max_bytes:
                    exceeded = True
                    raise _TooLarge()
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal forwarded
            # Once the limit is passed, whatever the app answers (FastAPI turns
            # the aborted read into "error parsing the body") is replaced.
            if exceeded and not forwarded:
                return
            forwarded = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except BaseException as exc:
            if not (exceeded or _contains_too_large(exc)) or forwarded:
                raise
        if exceeded and not forwarded:
            await limit.response()(scope, receive, send)

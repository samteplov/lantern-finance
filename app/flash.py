"""One-time success messages shown on the next page load (ROADMAP UI-14).

Most actions finish with HX-Refresh or a redirect, so a message sent with the
response itself would be lost in the reload. ``flash()`` leaves it in a short-
lived signed cookie of its own; base.html pops and shows it on the next full
page. It isn't kept in the session: writing the session re-signs that cookie,
which would quietly turn SESSION_MAX_AGE_DAYS into a sliding window.
"""
from itsdangerous import BadSignature, URLSafeTimedSerializer
from starlette.datastructures import MutableHeaders
from starlette.requests import HTTPConnection

COOKIE_NAME = "ft_flash"
MAX_AGE_SECONDS = 300
MAX_LENGTH = 200
_ENABLED = "flash_enabled"
_INCOMING = "flash_in"
_OUTGOING = "flash_out"
_POPPED = "flash_popped"


def _state(request) -> dict | None:
    # Handlers called directly in tests, and apps without FlashMiddleware,
    # have no flash state: the message is then skipped.
    state = getattr(request, "scope", {}).get("state")
    return state if isinstance(state, dict) and state.get(_ENABLED) else None


def flash(request, message: str) -> None:
    state = _state(request)
    if state is not None:
        state[_OUTGOING] = message[:MAX_LENGTH]


def pop_flash(request) -> str | None:
    state = _state(request)
    if state is None:
        return None
    message = state.pop(_INCOMING, None)
    if message is not None:
        state[_POPPED] = True
    return message


class FlashMiddleware:
    """Reads the flash cookie into request state and writes or clears it."""

    def __init__(self, app, secret_key: str, https_only: bool = True):
        self.app = app
        self.serializer = URLSafeTimedSerializer(secret_key, salt="flash-message")
        self.secure = "; Secure" if https_only else ""

    def _cookie(self, value: str, max_age: int) -> str:
        return f"{COOKIE_NAME}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax{self.secure}"

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        state[_ENABLED] = True
        raw = HTTPConnection(scope).cookies.get(COOKIE_NAME)
        valid = False
        if raw:
            try:
                state[_INCOMING] = str(self.serializer.loads(raw, max_age=MAX_AGE_SECONDS))[:MAX_LENGTH]
                valid = True
            except BadSignature:  # also expired
                pass

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                outgoing = state.get(_OUTGOING)
                if outgoing is not None:
                    headers.append("Set-Cookie", self._cookie(self.serializer.dumps(outgoing), MAX_AGE_SECONDS))
                elif raw and (state.get(_POPPED) or not valid):
                    headers.append("Set-Cookie", self._cookie("", 0))
            await send(message)

        await self.app(scope, receive, send_wrapper)

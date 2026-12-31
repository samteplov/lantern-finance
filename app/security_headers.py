"""Headers every response carries (security review, 12-31).

- No framing: a page of the app inside another page (clickjacking). The
  session cookie is SameSite=Lax, but the monitoring dashboards on other ports
  of the same host are the same site, so a frame there would be signed in.
- nosniff: browsers never guess a different content type than the one sent.
- Referrer: full URLs (which can hold filters) go only to this site.

A strict Content-Security-Policy isn't set: the templates still use inline
scripts and handlers. ``frame-ancestors`` is the part that works today.
"""
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SECURITY_HEADERS = {
    b"x-frame-options": b"DENY",
    b"content-security-policy": b"frame-ancestors 'none'",
    b"x-content-type-options": b"nosniff",
    b"referrer-policy": b"same-origin",
}


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers.extend((name, value) for name, value in SECURITY_HEADERS.items() if name not in present)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)

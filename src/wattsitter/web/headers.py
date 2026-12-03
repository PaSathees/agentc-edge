"""Security headers on every answer the web app gives (Phase 6, SECURITY.md).

- No framing: another site cannot show a page in a hidden frame and trick a tap. This
  matters most with a Tailscale login, which comes with every request, not as a cookie.
- A content policy: the browser runs only the hub's own script files, never text inside
  a page, and never eval. So a name or a model reply that slipped past escaping still
  could not run. Inline style attributes are allowed: the pages use a few, and a style
  cannot run code.
- No referrer: links carry tokens (read links, said links), so they never leave the page.
- No type guessing: a file is only what the hub says it is.
"""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

POLICY = "; ".join((
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))  # fmt: skip
HEADERS = {
    "Content-Security-Policy": POLICY,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class SecurityHeaders:
    """Adds HEADERS to every answer, the host check's refusals too (so add it last)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":  # pragma: no cover (the app has no websockets)
            await self.app(scope, receive, send)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in HEADERS.items():
                    headers[name] = value
            await send(message)

        await self.app(scope, receive, with_headers)

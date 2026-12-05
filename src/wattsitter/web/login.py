"""Who may use the web pages, and on which addresses (Phase 4: before a tap can switch a plug).

Two ways in; either one is enough:
- Tailscale. Tailscale Serve runs on the hub and tells the app who is asking, in the
  Tailscale-User-Login header. The header is trusted only on a request from the hub itself,
  so nobody on the home network can fake it. WATTSITTER_TAILSCALE_USER says who may enter. So
  never put another proxy in front of the app on the hub: it would be trusted too.
- Password. WATTSITTER_PASSWORD in .env. The login page sets a signed cookie for 30 days.
  Sign out ends every such cookie, copies too: each Sign out starts a new round of logins,
  and a cookie is signed for its round (S19).

With neither set (a first start) the pages stay open, and shadow mode cannot be turned off,
so nothing is ever written to a plug. The phone's buttons need no login: each one carries
its own signed, single-use token.

The host check blocks DNS rebinding: a web page that renames itself to the hub's address so
a browser on the home network talks to the hub for it. Only the hub's own names and plain
IP addresses are answered.
"""

import hashlib
import hmac
import ipaddress
import os
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from sqlite3 import Connection
from typing import Annotated
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from wattsitter import config, notify, store
from wattsitter.web.deps import Db, Now, Secret, pages

COOKIE = "wattsitter_login"
DAYS = 30  # a login lasts this long on one browser
LONG_ENOUGH = 12  # Settings warns below this: one guess a second finds a short password
TAILSCALE_HEADER = "tailscale-user-login"
ROUND = "login_round"  # app.db setting: how many times the owner has signed out
LOCAL = ("127.0.0.1", "::1")  # Tailscale Serve reaches the app from the hub itself
NAMES = ("localhost", "testserver")  # testserver: the name FastAPI's test client uses

router = APIRouter()
GUESS = threading.Lock()
LAST_WRONG = [0.0]  # time.monotonic() of the last wrong password


@dataclass(frozen=True)
class Login:
    password: str = ""
    tailscale: frozenset[str] = frozenset()

    @property
    def set(self) -> bool:
        """Is any way in configured? Without one, the pages are open and nothing is written."""
        return bool(self.password or self.tailscale)


def login() -> Login:
    """The ways in, from .env."""
    return Login(*config.logins())


Ways = Annotated[Login, Depends(login)]


def owner_only(request: Request, ways: Ways, key: Secret, now: Now, data: Db) -> None:
    """For every page but the phone's buttons. A page asks for a login; a form or a
    stream gets 401, as it cannot show the login page."""
    if not ways.set or is_owner(request, ways, key, now, _round(data)):
        return
    if request.method == "GET" and "hx-request" not in request.headers:
        back = quote(request.url.path, safe="/")
        raise HTTPException(303, headers={"Location": f"/login?next={back}"})
    raise HTTPException(401, "Log in again: open the page and sign in.")


def is_owner(request: Request, ways: Ways, key: str, now: datetime, round_: str) -> bool:
    user = request.headers.get(TAILSCALE_HEADER, "").lower()
    from_hub = request.client is not None and request.client.host in LOCAL
    if user and from_hub and user in ways.tailscale:
        return True
    cookie = request.cookies.get(COOKIE, "")
    return bool(ways.password) and _valid(cookie, key, now, ways.password, round_)


Owner = Depends(owner_only)


def signed_in(request: Request, ways: Login, key: str, now: datetime, data: Db) -> str:
    """Who is in, for Settings: "" with no login set; "tailscale:USER"; else the day the
    password cookie ends, "until:2026-12-02"."""
    if not ways.set:
        return ""
    user = request.headers.get(TAILSCALE_HEADER, "").lower()
    if user and request.client is not None and request.client.host in LOCAL:
        return f"tailscale:{user}"
    until, _, _ = request.cookies.get(COOKIE, "").partition(".")
    good = until.isdigit() and _valid(request.cookies[COOKIE], key, now, ways.password,
                                      _round(data))  # fmt: skip
    return f"until:{datetime.fromtimestamp(int(until), UTC):%Y-%m-%d}" if good else ""


@router.post("/logout", dependencies=[Depends(owner_only)])
def sign_out(tok: Annotated[str, Form()], key: Secret, data: Db) -> RedirectResponse:
    """End every login cookie, this browser's and any copy. (A Tailscale login has none.)"""
    if not notify.valid(key, tok, "logout"):
        raise HTTPException(403, "Not a form from this hub")
    db, site = data
    store.set_setting(db, site_id=site, key=ROUND, value=str(int(_round(data)) + 1))
    done = RedirectResponse("/login", status_code=303)
    done.delete_cookie(COOKIE, httponly=True, samesite="lax")
    return done


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, ways: Ways, next: str = "/") -> HTMLResponse:  # noqa: A002
    return _page(request, ways, _safe(next), "")


@router.post("/login", response_class=HTMLResponse)
def sign_in(request: Request, ways: Ways, key: Secret, now: Now, data: Db,
            password: Annotated[str, Form()], next: Annotated[str, Form()] = "/"
            ) -> Response:  # fmt: skip  # noqa: A002
    with GUESS:  # one wrong guess a second for the whole hub; no thread waits
        if time.monotonic() - LAST_WRONG[0] < 1:
            return _page(request, ways, _safe(next), "Wait a second, then try again.", status=429)
        if not ways.password or not hmac.compare_digest(password.encode(),
                                                        ways.password.encode()):  # fmt: skip
            LAST_WRONG[0] = time.monotonic()
            return _page(request, ways, _safe(next), "That is not the password.", status=401)
    done = RedirectResponse(_safe(next), status_code=303)
    until = int((now + timedelta(days=DAYS)).timestamp())
    tok = _sign(key, until, ways.password, _round(data))
    done.set_cookie(COOKIE, f"{until}.{tok}", max_age=DAYS * 86400, httponly=True,
                    samesite="lax", secure=_https(request))  # fmt: skip
    return done


def _sign(key: str, until: int | str, password: str, round_: str) -> str:
    """The cookie's signature, tied to the password and the round: a new password or a Sign
    out signs everyone out."""
    pw = hashlib.sha256(password.encode()).hexdigest()[:16]
    return notify.token(key, "login", until, pw, *([round_] if round_ != "0" else []))


def _round(data: tuple[Connection, int]) -> str:
    db, site = data
    return store.setting(db, site_id=site, key=ROUND) or "0"


def _page(request: Request, ways: Login, next: str, error: str, status: int = 200  # noqa: A002
          ) -> HTMLResponse:  # fmt: skip
    return pages.TemplateResponse(request, "login.html", {
        "title": "Sign in", "page": "", "next": next, "error": error,
        "password": bool(ways.password)}, status_code=status)  # fmt: skip


def _valid(cookie: str, key: str, now: datetime, password: str, round_: str) -> bool:
    until, _, tok = cookie.partition(".")
    return (
        until.isdigit()
        and int(until) > now.timestamp()
        and hmac.compare_digest(_sign(key, until, password, round_), tok)
    )


def _safe(path: str) -> str:
    """Go back only to a page on this hub: "/setup", never "//evil.example" or "https://..."."""
    return path if path.startswith("/") and not path.startswith(("//", "/\\")) else "/"


def _https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def allowed_host(host: str) -> bool:
    """A plain IP address, localhost, the hub's name from WATTSITTER_HUB, or one in
    WATTSITTER_HOSTS."""
    name = (urlsplit(f"//{host}").hostname or "").rstrip(".")
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    hub = urlsplit(os.environ.get("WATTSITTER_HUB", "")).hostname or ""
    extra = os.environ.get("WATTSITTER_HOSTS", "").split(",")
    return name in {*NAMES, hub.lower(), *(h.strip().lower() for h in extra)} - {""}


class HostCheck:
    """Answers only requests made for one of the hub's own addresses (see allowed_host)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not allowed_host(Headers(scope=scope).get("host", "")):
            await PlainTextResponse("Unknown host name. Add it to WATTSITTER_HOSTS in .env.", 400)(
                scope, receive, send
            )
            return
        await self.app(scope, receive, send)

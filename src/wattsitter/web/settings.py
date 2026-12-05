"""Settings (Min-Settings, S6b): what the owner may change in the app, and, with a lock, what
only config.toml sets.

In the app: watch-only mode and the day it ends, quiet hours, ntfy on or off, which kinds of
notice reach the phone, a test push, and the monthly goal. In config.toml only, shown with a
lock: how much Wattsitter may do, the price, grid carbon and the AI spend limit. Those shape
what the agents may do and spend, so a login can never raise them (ADR-011).
"""

from datetime import date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from wattsitter import __version__, config, goal, limits, notify, prefs, readings, store
from wattsitter.config import Config
from wattsitter.notify import NotSent
from wattsitter.owner import Quiet
from wattsitter.web.deps import (
    NEEDS_LOGIN,
    STARTED,
    Cfg,
    Db,
    Field,
    Now,
    OnOff,
    Raw,
    Say,
    Secret,
    Shell,
    Tok,
    pages,
    require,
)
from wattsitter.web.login import LONG_ENOUGH, Owner, Ways, signed_in

router = APIRouter(dependencies=[Owner])
YEAR = timedelta(days=366)  # watch-only mode ends within a year
SAID = {"sent": "Sent. Check your phone.", "nohub": "Not sent: set WATTSITTER_HUB in .env first.",
        "down": "Not sent: ntfy did not take it. Is it running on the hub?"}  # fmt: skip
# ?said= names one of these, so a link from elsewhere cannot put its own words on the page


@router.get("/settings", response_class=HTMLResponse, dependencies=[Shell])
def settings_page(request: Request, cfg: Cfg, raw: Raw, key: Secret, ways: Ways, now: Now,
                  data: Db, said: str = "") -> HTMLResponse:  # fmt: skip
    db, site = data
    rates = config.rates(raw)
    return pages.TemplateResponse(request, "settings.html", {
        "title": "Settings", "page": "settings", "watch_only": store.watch_only(db, site_id=site),
        "until": prefs.watch_only_until(db, site_id=site),
        "tomorrow": _today(cfg, now) + timedelta(days=1),
        "login": ways.set, "short": 0 < len(ways.password) < LONG_ENOUGH,
        "tok": notify.token(key, "watch_only"),
        "set_tok": notify.token(key, "settings"), "out_tok": notify.token(key, "logout"),
        "quiet": prefs.quiet_hours(db, site_id=site), "pushes": prefs.pushes(db, site_id=site),
        "ntfy": prefs.ntfy(db, site_id=site), "labels": prefs.PUSHES, "senders": prefs.SENDER,
        "phone": bool(cfg.owner), "phones": prefs.PHONES,
        "phone_kind": prefs.phone(db, site_id=site), "said": SAID.get(said, ""),
        "goal": cfg.goal, "carbon": bool(raw.factor), "lkr": rates.lkr, "kg": rates.kg,
        "month_usd": raw.budget.month_usd,
        "who": who(signed_in(request, ways, key, now, data), ways.set),
        "version": __version__, "up": up_words((now - STARTED).total_seconds())})  # fmt: skip


def who(code: str, login: bool) -> tuple[str, bool]:
    """Who is signed in, in words, and whether Sign out does anything."""
    kind, _, value = code.partition(":")
    if kind == "until":
        day = date.fromisoformat(value)
        return f"until {day.day} {day:%b}, on this browser", True
    if kind == "tailscale":
        return f"through Tailscale as {value}", False
    if login:  # pragma: no cover (the pages ask for a login first)
        return "", False
    return "No login is set: anyone on your network can open these pages.", False


def up_words(seconds: float) -> str:
    """How long the app is up, in plain words."""
    hours = int(seconds // 3600)
    if hours < 1:
        return "just started"
    if hours < 24:  # noqa: PLR2004
        return f"up {hours} hour{'s' if hours != 1 else ''}"
    days = hours // 24
    return f"up {days} day{'s' if days != 1 else ''}"


def _today(cfg: Config, now: datetime) -> date:
    return now.astimezone(ZoneInfo(cfg.tz)).date()


def _back(said: str = "") -> RedirectResponse:
    return RedirectResponse(f"/settings?said={said}" if said else "/settings", status_code=303)


@router.post("/settings/quiet")
def quiet(start: Field, end: Field, tok: Tok, key: Secret, data: Db) -> RedirectResponse:
    require(key, tok, "settings")
    try:
        hours = Quiet.parse(f"{start}-{end}")
    except ValueError as err:
        raise HTTPException(422, "Quiet hours: two different times, as HH:MM") from err
    db, site = data
    prefs.set_quiet(db, site_id=site, hours=hours)
    return _back()


@router.post("/settings/quiet/on")
def quiet_on(on: OnOff, tok: Tok, key: Secret, data: Db) -> RedirectResponse:
    """Quiet hours on or off. Off: notifications at any time; the times stay for later."""
    require(key, tok, "settings")
    db, site = data
    prefs.set_quiet_on(db, site_id=site, on=on == "on")
    return _back()


@router.post("/settings/push")
def push(kind: Field, on: OnOff, tok: Tok, key: Secret, data: Db) -> RedirectResponse:
    require(key, tok, "settings")
    if kind not in prefs.PUSHES:
        raise HTTPException(422, f"A kind: {', '.join(prefs.PUSHES)}")
    db, site = data
    prefs.set_push(db, site_id=site, kind=kind, on=on == "on")
    return _back()


@router.post("/settings/ntfy")
def ntfy(on: OnOff, tok: Tok, key: Secret, data: Db) -> RedirectResponse:
    """S4: ntfy on or off. Off keeps every notice in the app only."""
    require(key, tok, "settings")
    db, site = data
    prefs.set_ntfy(db, site_id=site, on=on == "on")
    return _back()


@router.post("/settings/phone")
def set_phone(kind: Field, tok: Tok, key: Secret, data: Db) -> RedirectResponse:
    """The owner's phone: how a push shows its agent (an emoji or a picture)."""
    require(key, tok, "settings")
    if kind not in prefs.PHONES:
        raise HTTPException(422, f"A phone: {', '.join(prefs.PHONES)}")
    db, site = data
    prefs.set_phone(db, site_id=site, kind=kind)
    return _back()


@router.post("/settings/test")
def test_push(tok: Tok, key: Secret, cfg: Cfg, say: Say, now: Now) -> RedirectResponse:
    """The same message as `wattsitter ping`: a test push from the hub, with a tap test."""
    require(key, tok, "settings")
    if say is None:
        return _back("nohub")
    hub = cfg.owner.inbox_url if cfg.owner else ""
    try:
        say(notify.ping(hub=hub, secret=key, at=f"{now.astimezone(ZoneInfo(cfg.tz)):%H:%M}"))
    except NotSent:
        return _back("down")
    return _back("sent")


@router.post("/settings/goal")
def set_goal(kg: Field, tok: Tok, key: Secret, raw: Raw, now: Now, data: Db) -> RedirectResponse:
    """The monthly goal in kg CO2e; the month's status is worked out again for it."""
    require(key, tok, "settings")
    if not raw.factor:
        raise HTTPException(409, "A goal is in kg CO2e: set [carbon] in config.toml first.")
    try:
        value = float(kg)
    except ValueError:
        value = 0.0
    low, high = prefs.GOAL_KG
    if not low <= value <= high:
        raise HTTPException(422, f"A goal from {low:g} to {high:g} kg CO2e a month")
    db, site = data
    prefs.set_goal_kg(db, site_id=site, kg=value)
    cfg = limits.limited(raw, db, site)
    if cfg.energy_db.exists():
        energy = readings.connect(cfg.energy_db)
        try:
            found = goal.status(energy, cfg, now=now)
        finally:
            energy.close()
        if found:
            store.set_setting(db, site_id=site, key="goal_status", value=found.to_json())
    return _back()


@router.post("/watch-only")
def watch_only(
    on: OnOff, tok: Tok, key: Secret, now: Now, ways: Ways, data: Db
) -> RedirectResponse:
    """Watch-only mode on or off. Off needs a login first: else anyone who can open the page
    could switch plugs."""
    require(key, tok, "watch_only")
    if on == "off" and not ways.set:
        raise HTTPException(409, NEEDS_LOGIN)
    db, site = data
    store.set_watch_only(db, site_id=site, on=on == "on", now=now)
    prefs.set_watch_only_until(db, site_id=site, day=None)  # an end date belongs to one stretch
    return _back()


@router.post("/watch-only/until")
def watch_only_until(tok: Tok, key: Secret, cfg: Cfg, now: Now, ways: Ways, data: Db,
               until: Annotated[str, Form()] = "") -> RedirectResponse:  # fmt: skip
    """The day watch-only mode ends ("" clears it). Ending it lets taps switch devices, so it
    needs a login, as turning it off does."""
    require(key, tok, "watch_only")
    if not ways.set:
        raise HTTPException(409, NEEDS_LOGIN)
    day = None
    if until:
        try:
            day = date.fromisoformat(until)
        except ValueError:
            raise HTTPException(422, "A day as YYYY-MM-DD") from None
        today = _today(cfg, now)
        if not today < day <= today + YEAR:
            raise HTTPException(422, "A day after today, within a year")
    db, site = data
    prefs.set_watch_only_until(db, site_id=site, day=day)
    return _back()


def ends(day: date | None) -> str:
    """ "Ends 7 Dec." or ""."""
    return f"Ends {day.day} {day:%b}." if day else ""


pages.env.filters["ends"] = ends

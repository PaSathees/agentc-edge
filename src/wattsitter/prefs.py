"""The owner's settings kept in app.db (UI v2 S6b): quiet hours, which kinds reach the phone,
when watch-only mode ends, the monthly goal, and the owner's phone (how a push shows its
agent: an emoji on an iPhone, a picture on Android).

None of these can widen what Wattsitter may do: access, the AI spend limit and the rates stay
in config.toml (ADR-011). A missing or broken value reads as its default, which changes
nothing for an install that never opens Settings.
"""

import sqlite3
from datetime import date
from sqlite3 import Connection

from wattsitter import store
from wattsitter.config import Config
from wattsitter.owner import NIGHT, Quiet

PUSHES = {"ask": "Needs you", "alert": "Outages and plan", "note": "Notes"}  # the switches
SWITCH = {"ask": "ask", "alert": "alert", "plan": "alert", "note": "note"}  # notice kind ->
GOAL_KG = (1.0, 10000.0)  # a monthly goal outside this is a typo
PHONES = {"iphone": "iPhone", "android": "Android"}  # ntfy shows icons on Android only


def quiet_hours(db: Connection, *, site_id: int) -> Quiet:
    try:
        return Quiet.parse(store.setting(db, site_id=site_id, key="quiet") or "")
    except ValueError:
        return NIGHT


def set_quiet(db: Connection, *, site_id: int, hours: Quiet) -> None:
    store.set_setting(db, site_id=site_id, key="quiet", value=str(hours))


def pushes(db: Connection, *, site_id: int) -> dict[str, bool]:
    """Which kinds of notice reach the phone; all on unless the owner turned one off."""
    return {k: store.setting(db, site_id=site_id, key=f"push:{k}") != "off" for k in PUSHES}


def push_on(db: Connection, *, site_id: int, kind: str) -> bool:
    """Does a notice of this kind go to the phone? A plan goes with outages."""
    return pushes(db, site_id=site_id)[SWITCH[kind]]


def set_push(db: Connection, *, site_id: int, kind: str, on: bool) -> None:
    if kind not in PUSHES:
        raise ValueError(f"push kind is one of {', '.join(PUSHES)}, not {kind!r}")
    store.set_setting(db, site_id=site_id, key=f"push:{kind}", value="on" if on else "off")


def shadow_until(db: Connection, *, site_id: int) -> date | None:
    """The day watch-only mode ends (at local midnight); None: no end set."""
    try:
        return date.fromisoformat(store.setting(db, site_id=site_id, key="shadow_until") or "")
    except ValueError:
        return None


def set_shadow_until(db: Connection, *, site_id: int, day: date | None) -> None:
    store.set_setting(db, site_id=site_id, key="shadow_until", value=day.isoformat() if day else "")


def goal_kg(db: Connection, *, site_id: int) -> float | None:
    """The monthly goal set in the app, in kg CO2e; None: config.toml's (if any)."""
    try:
        return float(store.setting(db, site_id=site_id, key="goal_kg") or "")
    except ValueError:
        return None


def set_goal_kg(db: Connection, *, site_id: int, kg: float) -> None:
    store.set_setting(db, site_id=site_id, key="goal_kg", value=f"{kg:g}")


def phone(db: Connection, *, site_id: int) -> str:
    """The owner's phone, "iphone" (the default) or "android"."""
    kind = store.setting(db, site_id=site_id, key="phone") or ""
    return kind if kind in PHONES else "iphone"


def set_phone(db: Connection, *, site_id: int, kind: str) -> None:
    store.set_setting(db, site_id=site_id, key="phone", value=kind)


def phone_of(cfg: Config) -> str:
    """The phone, read from app.db when a push goes (pushes are few). "iphone" if app.db or
    the site is not there yet: a push still goes, with the emoji."""
    try:
        db = store.open_app(cfg.app_db)
    except sqlite3.Error:
        return "iphone"
    try:  # site_id and setting read an app.db with no tables yet as "not set"
        site = store.site_id(db, name=cfg.site)
        return phone(db, site_id=site) if site is not None else "iphone"
    finally:
        db.close()

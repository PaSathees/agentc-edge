"""The owner's settings kept in app.db (UI v2 S6b): quiet hours, whether ntfy is on and which
kinds reach the phone, when watch-only mode ends, the monthly goal, and the owner's phone (how
a push shows its agent: an emoji on an iPhone, a picture on Android).

None of these can widen what Wattsitter may do: access, the AI spend limit and the rates stay
in config.toml (ADR-011). A missing or broken value reads as its default, which changes
nothing for an install that never opens Settings.
"""

import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from sqlite3 import Connection

from wattsitter import store
from wattsitter.config import Config
from wattsitter.owner import NIGHT, Quiet

# S5: one switch per kind, named by the agent that sends it
PUSHES = {"ask": "Housemate needs you", "alert": "Hub outages", "plan": "Planner weekly plan",
          "note": "Housemate daily notes"}  # fmt: skip
SENDER = {"ask": "housemate", "alert": "hub", "plan": "planner", "note": "housemate"}
OFF_UNTIL_ON = ("note",)  # notes show its work and ask nothing, so they stay in the app
GOAL_KG = (1.0, 10000.0)  # a monthly goal outside this is a typo
PHONES = {"iphone": "iPhone", "android": "Android"}  # ntfy shows icons on Android only


def quiet_hours(db: Connection, *, site_id: int) -> Quiet:
    """The owner's quiet hours; off (notifications at any time) keeps the times for later."""
    try:
        hours = Quiet.parse(store.setting(db, site_id=site_id, key="quiet") or "")
    except ValueError:
        hours = NIGHT
    return replace(hours, on=store.setting(db, site_id=site_id, key="quiet_on") != "off")


def set_quiet_on(db: Connection, *, site_id: int, on: bool) -> None:
    store.set_setting(db, site_id=site_id, key="quiet_on", value="on" if on else "off")


def set_quiet(db: Connection, *, site_id: int, hours: Quiet) -> None:
    store.set_setting(db, site_id=site_id, key="quiet", value=str(hours))


def ntfy(db: Connection, *, site_id: int) -> bool:
    """Do notices go to the phone through ntfy at all? On unless the owner turned it off;
    off keeps every notice in the app only."""
    return store.setting(db, site_id=site_id, key="ntfy") != "off"


def set_ntfy(db: Connection, *, site_id: int, on: bool) -> None:
    store.set_setting(db, site_id=site_id, key="ntfy", value="on" if on else "off")


def pushes(db: Connection, *, site_id: int) -> dict[str, bool]:
    """Which kinds of notice reach the phone. Daily notes are off until the owner turns them
    on; the rest are on until the owner turns one off."""
    found = {k: store.setting(db, site_id=site_id, key=f"push:{k}") for k in PUSHES}
    return {k: v == "on" if k in OFF_UNTIL_ON else v != "off" for k, v in found.items()}


def push_on(db: Connection, *, site_id: int, kind: str) -> bool:
    """Does a notice of this kind go to the phone? Only with ntfy on and its switch on."""
    return ntfy(db, site_id=site_id) and pushes(db, site_id=site_id)[kind]


def set_push(db: Connection, *, site_id: int, kind: str, on: bool) -> None:
    if kind not in PUSHES:
        raise ValueError(f"push kind is one of {', '.join(PUSHES)}, not {kind!r}")
    store.set_setting(db, site_id=site_id, key=f"push:{kind}", value="on" if on else "off")


def watch_only_until(db: Connection, *, site_id: int) -> date | None:
    """The day watch-only mode ends (at local midnight); None: no end set."""
    try:
        return date.fromisoformat(store.setting(db, site_id=site_id, key="watch_only_until") or "")
    except ValueError:
        return None


def set_watch_only_until(db: Connection, *, site_id: int, day: date | None) -> None:
    store.set_setting(
        db, site_id=site_id, key="watch_only_until", value=day.isoformat() if day else ""
    )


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
    return _read(cfg, phone, "iphone")


def ntfy_of(cfg: Config) -> bool:
    """Is ntfy on, read from app.db when the web app would push (the "Done" after a tap)."""
    return _read(cfg, ntfy, default=True)


def _read[T](cfg: Config, read: Callable[..., T], default: T) -> T:
    """One setting, read from app.db on its own; the default if app.db or the site is not
    there yet."""
    try:
        db = store.open_app(cfg.app_db)
    except sqlite3.Error:
        return default
    try:  # site_id and setting read an app.db with no tables yet as "not set"
        site = store.site_id(db, name=cfg.site)
        return read(db, site_id=site) if site is not None else default
    finally:
        db.close()

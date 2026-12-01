"""Devices (Phase 7 S3): every plug as a tile, grouped by room, and one page per device with
its power, its automations on a 24 hour line, and its card to edit in place.

What a device is (its card) lives in app.db, so the owner edits it here. What the agent may
do (access, timer slots) stays in config.toml and is only shown: a login to the app can
never widen what the agent may switch.
"""

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Annotated, Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from agentc import actuator, config, house, limits, notify, readings, store
from agentc.config import Config
from agentc.devices.base import Plug, PlugError, Timer, describe
from agentc.web import home
from agentc.web.deps import Cfg, Connect, Db, Now, Raw, Secret, Shell, Tok, known, pages
from agentc.web.login import Owner, Ways

router = APIRouter(dependencies=[Owner])
NOW_FROM = timedelta(minutes=5)  # watts older than this are "no reading now"
TILE_HOURS = timedelta(hours=2)  # the small line on each tile
DAY = 1440  # minutes
ACCESS_WORDS = {"none": "Nothing", "advice": "Ask me", "write": "Switch"}
OTHER = "Other places"  # devices with no room yet: shown last
Field = Annotated[str, Form()]


@router.get("/setup", response_class=HTMLResponse, dependencies=[Shell])
def devices_page(request: Request, cfg: Cfg, key: Secret, ways: Ways, now: Now, data: Db,
                 connect: Connect, said: str = "") -> HTMLResponse:  # fmt: skip
    """Every plug seen, as tiles grouped by room, with the house's watts now. On top, shadow
    mode."""
    db, site = data
    macs = store.plug_macs(db, site_id=site)
    watts, states = _watts(cfg, now), _states(cfg, connect)
    shadow = store.shadow(db, site_id=site)
    rooms: dict[str, list[dict[str, Any]]] = {}
    for plug in (p for p in cfg.plugs if p in macs):
        card = store.load_card(db, mac=macs[plug])
        tile = _tile(cfg, plug, card, watts.get(plug), states.get(plug), key, now)
        rooms.setdefault(card.room or OTHER, []).append(tile)
    writable = [config.device(cfg, p).name for p in cfg.plugs
                if config.device(cfg, p).access == "write"]  # fmt: skip
    groups = [{"name": name, "id": _slug(name), "tiles": tiles,
               "watts": _total([t["watts"] for t in tiles]),
               "look": next((t["look"] for t in tiles if t["look"]), "")}
              for name, tiles in sorted(rooms.items(), key=lambda r: r[0] == OTHER)]  # fmt: skip
    return pages.TemplateResponse(request, "devices.html", {
        "title": "Devices", "page": "setup", "rooms": groups, "writable": writable,
        "total": _total(list(watts.values())), "count": len(macs),
        "said": said[:300], "shadow": shadow, "login": ways.set,
        "tok": notify.token(key, "shadow")})  # fmt: skip


@router.get("/devices/{plug}", response_class=HTMLResponse, dependencies=[Shell])
def device_page(request: Request, plug: str, cfg: Cfg, raw: Raw, key: Secret, now: Now,
                data: Db, connect: Connect, said: str = "") -> HTMLResponse:  # fmt: skip
    """One device: power now and its last day, its automations, what the agent may do, its
    card to edit, and its habits."""
    db, site = data
    mac = _mac(cfg, db, site, plug)
    device, card = config.device(cfg, plug), store.load_card(db, mac=mac)
    zone = ZoneInfo(cfg.tz)
    weekday = (now.astimezone(zone).weekday() + 1) % 7  # Sunday first, as Tasmota
    timers = [t for t in store.load_timers(db, mac=mac) if t.enable]
    on = _states(cfg, connect).get(plug) if device.access == "write" else None
    slots = f"{min(device.slots)} to {max(device.slots)}"
    return pages.TemplateResponse(request, "device.html", {
        "title": device.name, "page": "setup", "plug": plug, "said": said[:300],
        "tile": _tile(cfg, plug, card, _watts(cfg, now).get(plug), on, key, now),
        "day": _line(cfg, plug, now - timedelta(days=1), now),
        "spans": [{"left": round(a / DAY * 100, 1), "width": round((b - a) / DAY * 100, 1)}
                  for a, b in spans(timers, weekday=weekday)],
        "marks": marks(timers, weekday=weekday),
        "timers": [{"text": describe(t), "why": card.why.get(t.slot, ""),
                    "ours": t.slot in device.slots} for t in timers],
        "timers_on": store.timers_on(db, mac=mac), "card": card, "kinds": house.KINDS,
        "access": device.access, "ceiling": config.device(raw, plug).access, "words": ACCESS_WORDS,
        "limited": mac in store.access_limits(db, site_id=site), "slots": slots,
        "access_tok": notify.token(key, "access", plug),
        "habits": [h for _, h in store.habits(db, mac=mac)],
        "shadow": store.shadow(db, site_id=site),
        "card_tok": notify.token(key, "card", plug)})  # fmt: skip


@router.post("/devices/{plug}/card")
def save_card(plug: str, tok: Tok, kind: Field, room: Field = "", what: Field = "",
              notes: Field = "", must_run: Field = "auto", *, cfg: Cfg, key: Secret, now: Now,
              data: Db) -> RedirectResponse:  # fmt: skip
    """The owner edits what the device is. Only these fields; the agent's access stays in
    config.toml."""
    db, site = data
    mac = _mac(cfg, db, site, plug)
    if not notify.valid(key, tok, "card", plug):
        raise HTTPException(403, "Not a form from this hub")
    fields = [f"kind={kind}", f"room={room}", f"what={what}", f"notes={notes}"]
    try:
        card = house.updated(store.load_card(db, mac=mac), fields)
        if must_run != "auto":
            card = house.updated(card, [f"must_run={must_run}"])
        else:
            card = replace(card, must_run=None)
    except ValueError as err:
        raise HTTPException(422, str(err)) from None
    store.save_card(db, site_id=site, mac=mac, card=card, now=now)
    return RedirectResponse(f"/devices/{plug}?said={quote('Saved.')}", status_code=303)


@router.post("/devices/{plug}/access")
def set_access(plug: str, tok: Tok, level: Field, raw: Raw, key: Secret, now: Now, data: Db
               ) -> RedirectResponse:  # fmt: skip
    """The owner lowers what the agent may do with this device, up to config.toml's level.
    Choosing that level itself clears the app's limit."""
    db, site = data
    mac = _mac(raw, db, site, plug)
    if not notify.valid(key, tok, "access", plug):
        raise HTTPException(403, "Not a form from this hub")
    ceiling = config.device(raw, plug).access
    if level not in ACCESS_WORDS or limits.lower(level, ceiling) != level:
        raise HTTPException(422, f"config.toml allows up to {ACCESS_WORDS[ceiling]} here")
    store.set_access_limit(db, site_id=site, mac=mac, level=None if level == ceiling else level,
                           now=now)  # fmt: skip
    said = f"Wattsitter may now: {ACCESS_WORDS[level]}."
    return RedirectResponse(f"/devices/{plug}?said={quote(said)}", status_code=303)


@router.post("/switch/{plug}")
def switch(plug: str, on: Field, tok: Tok, cfg: Cfg, key: Secret, now: Now, data: Db,
           connect: Connect, back: Field = "") -> RedirectResponse:  # fmt: skip
    """The owner switches a device on or off from Devices or its page (ADR-008, amended): the
    same Actuator and checks as a tap on a question. Answers with a redirect back, so a
    reload cannot send the switch again."""
    if not notify.valid(key, tok, "switch", plug):
        raise HTTPException(403, "Not a form from this hub")
    if on not in ("on", "off") or plug not in cfg.plugs:
        raise HTTPException(422, "A known plug, and on or off")
    db, site = data
    done = actuator.switch(db, cfg, site_id=site, plug=plug, on=on == "on", why="devices",
                           now=now, connect=connect)  # fmt: skip
    page = f"/devices/{plug}" if back == "device" else "/setup"
    return RedirectResponse(f"{page}?said={quote(done)}", status_code=303)


@router.post("/shadow")
def shadow(on: Field, tok: Tok, key: Secret, now: Now, ways: Ways, data: Db) -> RedirectResponse:
    """The owner turns shadow mode on or off. Off needs a login first: else anyone who can
    open the page could switch plugs."""
    if not notify.valid(key, tok, "shadow"):
        raise HTTPException(403, "Not a form from this hub")
    if on not in ("on", "off"):
        raise HTTPException(422, "on or off")
    if on == "off" and not ways.set:
        raise HTTPException(409, "Set a login in .env first: AGENTC_PASSWORD or"
                            " AGENTC_TAILSCALE_USER.")  # fmt: skip
    db, site = data
    store.set_shadow(db, site_id=site, on=on == "on", now=now)
    return RedirectResponse("/setup", status_code=303)


def spans(timers: Sequence[Timer], *, weekday: int) -> list[tuple[int, int]]:
    """When the timers keep the plug on during one day (Sunday = 0), as (from, to) minutes.
    The day starts as the last timer before it left the plug (searching back a week)."""
    state = False
    for back in range(1, 8):
        if before := _fires(timers, (weekday - back) % 7):
            state = before[-1][1]
            break
    out, start = [], 0 if state else None
    for minute, on in _fires(timers, weekday):
        if on and start is None:
            start = minute
        elif not on and start is not None:
            out.append((start, minute))
            start = None
    if start is not None:
        out.append((start, DAY))
    return [(a, b) for a, b in out if b > a]


def marks(timers: Sequence[Timer], *, weekday: int) -> list[dict[str, Any]]:
    """Where each of the day's on and off timers sits on the line, in % of the day."""
    return [{"at": round(_minute(t) / DAY * 100, 1), "on": t.action == 1, "time": t.time}
            for t in timers if _today(t, weekday)]  # fmt: skip


def _fires(timers: Sequence[Timer], weekday: int) -> list[tuple[int, bool]]:
    return sorted((_minute(t), t.action == 1) for t in timers if _today(t, weekday))


def _today(t: Timer, weekday: int) -> bool:
    return t.enable and t.mode == 0 and t.action in (0, 1) and t.days[weekday] != "0"


def _minute(t: Timer) -> int:
    h, m = map(int, t.time.split(":"))
    return h * 60 + m


def _tile(cfg: Config, plug: str, card: house.Card, watts: float | None, on: bool | None,
          key: str, now: datetime) -> dict[str, Any]:  # fmt: skip
    """One plug as a tile: name, look, watts now, a small line of its last two hours, and a
    switch when the agent may write and the plug answered."""
    device = config.device(cfg, plug)
    line, _ = home.spark([w for _, w in _power(cfg, plug, now - TILE_HOURS, now)], 56, 18)
    return {**home.look(cfg, plug, card), "plug": plug, "watts": watts, "line": line,
            "summary": ", ".join(x for x in (card.what, card.room) if x),
            "write": device.access == "write", "on": on, "known": known(card),
            "tok": notify.token(key, "switch", plug)}  # fmt: skip


def _line(cfg: Config, plug: str, start: datetime, end: datetime) -> dict[str, str] | None:
    """One plug's last day as a line, in quarter-hour means."""
    steps: dict[datetime, list[float]] = {}
    for at, w in _power(cfg, plug, start, end):
        steps.setdefault(at.replace(minute=at.minute // 15 * 15, second=0), []).append(w)
    line, area = home.spark([sum(ws) / len(ws) for ws in steps.values()])
    return {"line": line, "area": area} if line else None


def _power(cfg: Config, plug: str, start: datetime, end: datetime) -> list[tuple[datetime, float]]:
    if not cfg.energy_db.exists():
        return []
    energy = readings.connect(cfg.energy_db)
    try:
        return readings.power(energy, plug=plug, start=start, end=end)
    finally:
        energy.close()


def _watts(cfg: Config, now: datetime) -> dict[str, float | None]:
    """Each plug's watts in the logger's last round, if it came in the last 5 minutes."""
    if not cfg.energy_db.exists():
        return {}
    energy = readings.connect(cfg.energy_db)
    try:
        return readings.latest(energy, since=now - NOW_FROM)
    finally:
        energy.close()


def _states(cfg: Config, connect: Callable[[str], Plug]) -> dict[str, bool | None]:
    """Is each write device's relay on? Asked live, all at once; None if it did not answer."""
    plugs = [p for p in cfg.plugs if config.device(cfg, p).access == "write"]

    def ask(plug: str) -> bool | None:
        try:
            return connect(cfg.plugs[plug]).power()
        except PlugError:
            return None

    with ThreadPoolExecutor(max_workers=max(len(plugs), 1)) as pool:
        return dict(zip(plugs, pool.map(ask, plugs), strict=True))


def _mac(cfg: Config, db: Any, site: int, plug: str) -> str:
    mac = store.plug_macs(db, site_id=site).get(plug)
    if plug not in cfg.plugs or mac is None:
        raise HTTPException(404, f"No plug {plug} here")
    return mac


def _total(watts: list[float | None]) -> int | None:
    """Watts added up; None when no plug had a reading now."""
    got = [w for w in watts if w is not None]
    return round(sum(got)) if got else None


def _slug(name: str) -> str:
    return "room-" + "-".join("".join(c if c.isalnum() else " " for c in name.lower()).split())

"""Devices (Phase 7 S3, S3b-2, S3b-3): every plug as a compact row in the owner's groups, and
one page per device that reads first: its power against a usual day, its automations, the
habits Wattsitter learned, what Wattsitter can do, and what it is. Edit opens the card's form
on its own page. A row's second line shows the first that applies: a warning, a running
countdown, the next timer, else what the device is.

What a device is (its card) lives in app.db, so the owner edits it here. What the agent may
do (access, timer slots) stays in config.toml and is only shown: a login to the app can
never widen what the agent may switch.
"""

import math
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from wattsitter import (
    actuator,
    agent_tools,
    calc,
    config,
    house,
    limits,
    notify,
    prefs,
    readings,
    store,
)
from wattsitter.config import Config
from wattsitter.devices.base import Plug, PlugError, Timer, describe
from wattsitter.web import home
from wattsitter.web.deps import (
    Cfg,
    Connect,
    Db,
    Now,
    Raw,
    Secret,
    Shell,
    Tok,
    known,
    pages,
    toast,
    toast_url,
)
from wattsitter.web.login import Owner, Ways

router = APIRouter(dependencies=[Owner])
NOW_FROM = timedelta(minutes=5)  # watts older than this are "no reading now"
DAY = 1440  # minutes
QUARTERS = DAY // 15  # the chart's points: one a quarter hour
CHART = (326, 64)  # the chart's box, width and height
ACCESS_WORDS = {"none": "Nothing", "advice": "Suggest", "write": "Switch"}
ACCESS_MEANS = {  # what each level lets Wattsitter do, in plain words
    "none": "Nothing: it only watches this plug. It will not ask or switch.",
    "advice": "Suggest: it asks you first and never switches this plug.",
    "write": "Switch: it can turn this plug off when you tap OK, and set timers {slots}.",
}
STAYS_ON = "Switch: it can set timers {slots}, but never turns this plug off."
SOURCE = {  # where a habit came from, as its chip: an agent's animal, else an icon
    "tap": {"icon": "check", "label": "Your tap"},
    "chat": {"agent": "assistant", "label": "Assistant chat"},
    "setup": {"agent": "assistant", "label": "You taught it"},
}
ON_W = readings.STANDBY_W  # a relay on under this is standby; no relay known: this or more is on
DAY_SHORT = ("Su", "Mo", "Tu", "We", "Th", "Fr", "Sa")  # Tasmota's order: Sunday first
Field = Annotated[str, Form()]


@router.get("/setup", response_class=HTMLResponse, dependencies=[Shell])
def devices_page(request: Request, cfg: Cfg, key: Secret, now: Now, data: Db, connect: Connect,
                 said: str = "", sig: str = "") -> HTMLResponse:  # fmt: skip
    """Every plug seen, as compact rows in the owner's groups. On top, Watch-only mode when
    it is on; an Edit beside each group heading (UI review D1, D2)."""
    db, site = data
    zone = ZoneInfo(cfg.tz)
    plugs = placed(cfg, db, site)
    (watts, relays), states, last = _now(cfg, now), _states(cfg, connect), _last_good(cfg, now)
    rows = {mac: _row(cfg, db, site, plug, mac, card, watts.get(plug), states.get(plug),
                      last.get(plug), key, now, zone, relay=relays.get(plug))
            for mac, (plug, card) in plugs.items()}  # fmt: skip
    groups = [{"name": g.name, "rows": [rows[m] for m in g.macs if m in rows]}
              for g in store.groups(db, site_id=site)]  # fmt: skip
    return pages.TemplateResponse(request, "devices.html", {
        "title": "Devices", "page": "setup", "groups": [g for g in groups if g["rows"]],
        "said": toast(said, sig, key), "shadow": store.shadow(db, site_id=site)})  # fmt: skip


def placed(cfg: Config, db: Any, site: int) -> dict[str, tuple[str, house.Card]]:
    """The plugs to show, as {mac: (plug, card)} in config order, each put in a group first
    (the first open makes the groups from the cards' rooms)."""
    macs = store.plug_macs(db, site_id=site)
    plugs = {macs[p]: (p, store.load_card(db, mac=macs[p])) for p in cfg.plugs if p in macs}
    store.place(db, site_id=site, rooms={mac: card.room for mac, (_, card) in plugs.items()})
    return plugs


@router.get("/devices/{plug}", response_class=HTMLResponse, dependencies=[Shell])
def device_page(request: Request, plug: str, cfg: Cfg, raw: Raw, key: Secret, now: Now,
                data: Db, connect: Connect, said: str = "", sig: str = ""
                ) -> HTMLResponse:  # fmt: skip
    """One device, read first, top to bottom: its header and switch, its power against a usual
    day, its automations, the habits learned, what Wattsitter can do, and About."""
    db, site = data
    mac = _mac(cfg, db, site, plug)
    device, card = config.device(cfg, plug), store.load_card(db, mac=mac)
    zone = ZoneInfo(cfg.tz)
    weekday = (now.astimezone(zone).weekday() + 1) % 7  # Sunday first, as Tasmota
    timers = [t for t in store.load_timers(db, mac=mac) if t.enable]
    on = _states(cfg, connect).get(plug) if device.access == "write" else None
    found, relayed = _now(cfg, now)
    watts, relay = found.get(plug), relayed.get(plug)
    slots = f"{min(device.slots)} to {max(device.slots)}"
    ceiling = config.device(raw, plug).access
    return pages.TemplateResponse(request, "device.html", {
        "title": device.name, "page": "setup", "plug": plug, "said": toast(said, sig, key),
        "head": {**home.look(cfg, plug, card), "watts": watts, "on": on,
                 "write": device.access == "write",
                 "state": state(on if on is not None else relay, watts),
                 "room": card.room, "tok": notify.token(key, "switch", plug)},
        "chart": chart(cfg, plug, now, zone),
        "spans": [{"left": round(a / DAY * 100, 1), "width": round((b - a) / DAY * 100, 1),
                   "text": f"on {_hm(a)} to {_hm(b)}"} for a, b in spans(timers, weekday=weekday)],
        "marks": marks(timers, weekday=weekday),
        "timers": [timer_row(t, card.why.get(t.slot, ""), ours=t.slot in device.slots)
                   for t in timers],
        "timers_on": store.timers_on(db, mac=mac),
        "habits": [habit_row(hid, h) for hid, h in store.habits(db, mac=mac)],
        "habit_tok": notify.token(key, "habit", plug),
        "access": device.access, "ceiling": ceiling, "words": ACCESS_WORDS,
        "means": (STAYS_ON if device.access == "write" and house.runs_always(card, device.must_run)
                  else ACCESS_MEANS[device.access]).format(slots=slots),
        "stays_on": stays_on(card, device.must_run),
        "limited": mac in store.access_limits(db, site_id=site),
        "access_tok": notify.token(key, "access", plug),
        "about": about(card, device.must_run),
        "shadow": store.shadow(db, site_id=site)})  # fmt: skip


@router.get("/devices/{plug}/edit", response_class=HTMLResponse, dependencies=[Shell])
def edit_page(request: Request, plug: str, cfg: Cfg, data: Db, key: Secret) -> HTMLResponse:
    """The card's form, on its own page: Save comes back to the device."""
    db, site = data
    mac = _mac(cfg, db, site, plug)
    return pages.TemplateResponse(request, "device_edit.html", {
        "title": f"Edit {config.device(cfg, plug).name}", "page": "setup", "plug": plug,
        "name": config.device(cfg, plug).name, "ip": cfg.plugs[plug],
        "card": store.load_card(db, mac=mac), "locked": config.device(cfg, plug).must_run,
        "kinds": [(k, home.KIND_ICON.get(k, "plug"), home.LOOK.get(k, "")) for k in house.KINDS],
        "card_tok": notify.token(key, "card", plug)})  # fmt: skip


@router.post("/devices/{plug}/habits/{habit_id}/forget")
def forget(plug: str, habit_id: int, tok: Tok, cfg: Cfg, key: Secret, now: Now, data: Db
           ) -> RedirectResponse:  # fmt: skip
    """The owner says a habit is no longer true for this device. Wattsitter may ask again."""
    db, site = data
    mac = _mac(cfg, db, site, plug)
    if not notify.valid(key, tok, "habit", plug):
        raise HTTPException(403, "Not a form from this hub")
    habit = dict(store.habits(db, mac=mac)).get(habit_id)
    if habit is None:
        raise HTTPException(404, "No such habit on this device")
    store.end_habit(db, habit_id=habit_id, now=now)
    said = f"Forgotten: {habit.text}. Wattsitter may ask about it again."
    return RedirectResponse(toast_url(f"/devices/{plug}", said, key), status_code=303)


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
    return RedirectResponse(toast_url(f"/devices/{plug}", "Saved.", key), status_code=303)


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
    return RedirectResponse(toast_url(f"/devices/{plug}", said, key), status_code=303)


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
    done = actuator.switch(db, cfg, site_id=site, plug=plug, on=on == "on", why=actuator.OWNER_TAP,
                           now=now, connect=connect)  # fmt: skip
    page = f"/devices/{plug}" if back == "device" else "/setup"
    return RedirectResponse(toast_url(page, done, key), status_code=303)


@router.post("/shadow")
def shadow(on: Field, tok: Tok, key: Secret, now: Now, ways: Ways, data: Db) -> RedirectResponse:
    """The owner turns shadow mode on or off. Off needs a login first: else anyone who can
    open the page could switch plugs."""
    if not notify.valid(key, tok, "shadow"):
        raise HTTPException(403, "Not a form from this hub")
    if on not in ("on", "off"):
        raise HTTPException(422, "on or off")
    if on == "off" and not ways.set:
        raise HTTPException(409, "Set a login in .env first: WATTSITTER_PASSWORD or"
                            " WATTSITTER_TAILSCALE_USER.")  # fmt: skip
    db, site = data
    store.set_shadow(db, site_id=site, on=on == "on", now=now)
    prefs.set_shadow_until(db, site_id=site, day=None)  # an end date belongs to one stretch
    return RedirectResponse("/settings", status_code=303)


def chart(cfg: Config, plug: str, now: datetime, zone: ZoneInfo) -> dict[str, Any] | None:
    """One plug's last 24 hours as a line in quarter-hour means, with a usual day on the same
    scale (the mean of the 7 days before, quarter by quarter), the top value, time marks at
    0, 8 and 16 hours in, the kWh used, the change against usual and its kg CO2e. None
    with no reading."""
    if not cfg.energy_db.exists():
        return None
    start = now - timedelta(days=1)
    energy = readings.connect(cfg.energy_db)
    try:
        steps = _quarters(readings.power(energy, plug=plug, start=start, end=now), start)
        past: dict[int, list[float]] = {}
        for d in range(1, home.USUAL_DAYS + 1):
            back = timedelta(days=d)
            got = readings.power(energy, plug=plug, start=start - back, end=now - back)
            for q, w in _quarters(got, start - back).items():
                past.setdefault(q, []).append(w)
        kwh = agent_tools.used_kwh(energy, plug, start, now)
    finally:
        energy.close()
    if not steps:
        return None
    usual = {q: sum(ws) / len(ws) for q, ws in past.items()}
    top = max([*steps.values(), *usual.values()])
    shared = [q for q in steps if q in usual]
    return {
        "line": home.path(sorted(steps.items()), QUARTERS - 1, top, *CHART),
        "usual": home.path(sorted(usual.items()), QUARTERS - 1, top, *CHART),
        "top": round(top), "kwh": kwh,
        "marks": [(home.hm(start + timedelta(hours=h), zone), round(h / 24 * 100, 1))
                  for h in (0, 8, 16)],  # time, % from the left
        "change": home.change([steps[q] for q in shared], [usual[q] for q in shared]),
        "kg": calc.kgco2e(kwh, cfg.factor) if cfg.factor else None,
    }  # fmt: skip


def timer_row(t: Timer, why: str, *, ours: bool) -> dict[str, Any]:
    """One timer for the device page: on or off with its time and days; a sunrise, sunset
    or other timer in words."""
    plain = t.mode == 0 and t.action in (0, 1)
    return {"plain": plain, "on": t.action == 1, "time": t.time, "days": days_text(t.days),
            "text": describe(t), "why": why, "ours": ours}  # fmt: skip


def habit_row(hid: int, h: house.Habit) -> dict[str, Any]:
    """One habit: its words, its window and days as a time chip, where it came from as a
    chip, and how many signals it explained."""
    return {"id": hid, "text": h.text, "window": f"{h.start}–{h.end}", "days": days_text(h.days),
            "source": SOURCE[h.source], "matched": h.matched}  # fmt: skip


def stays_on(card: house.Card, floor: bool = False) -> str | None:
    """The line under the access control when the device must stay on: Wattsitter never
    switches it off, whatever its access. None when it may be switched off."""
    if not house.runs_always(card, floor):
        return None
    why = ("set in config.toml" if floor else
           f"from its type: {card.kind}" if card.must_run is None else "you set this")  # fmt: skip
    return f"Never switched off: it must stay on ({why})."


def about(card: house.Card, floor: bool = False) -> list[tuple[str, str]]:
    """What the device is, as label and words. Must stay on says when it comes from the
    type or config.toml, not the owner, and what it does."""
    run = "yes" if house.runs_always(card, floor) else "no"
    if floor:
        run += " (set in config.toml)"
    elif card.must_run is None:
        run += " (from its type)"
    if house.runs_always(card, floor):
        run += "\nNever switched off, and no unusual-use alerts."
    return [("Type", card.kind), ("Room", card.room or "Not set"),
            ("Plugged in", card.what or "Not set yet"), ("Notes", card.notes or "None"),
            ("Must stay on", run)]  # fmt: skip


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


def days_text(days: str) -> str:
    """Tasmota's days (7 marks, Sunday first) as words: daily, weekdays, weekends, else two
    letters a day, Monday first: "Mo We Fr"."""
    on = {i for i, c in enumerate(days) if c != "0"}
    if on == set(range(7)):
        return "daily"
    if on == {1, 2, 3, 4, 5}:
        return "weekdays"
    if on == {0, 6}:
        return "weekends"
    return " ".join(DAY_SHORT[i] for i in (1, 2, 3, 4, 5, 6, 0) if i in on)


def next_timer(timers: Sequence[Timer], *, local: datetime) -> tuple[Timer, int] | None:
    """The next enabled on or off timer to fire after `local` (plug time), and how many other
    enabled timers there are. Sunrise and sunset timers count but are never "next"."""
    enabled = [t for t in timers if t.enable]
    waits = [(w, t) for t in enabled if (w := _wait(t, local)) is not None]
    if not waits:
        return None
    return min(waits, key=lambda wt: wt[0])[1], len(enabled) - 1


def countdown(last: tuple[datetime, bool] | None, auto_off_s: float | None,
              now: datetime) -> str | None:  # fmt: skip
    """The plug's own auto-off (PulseTime), running since Wattsitter last switched it on.
    None when nothing runs."""
    if last is None or not last[1] or not auto_off_s:
        return None
    left = (last[0] + timedelta(seconds=auto_off_s) - now).total_seconds()
    if left <= 0:
        return None
    hours, mins = divmod(math.ceil(left / 60), 60)
    return "turns off in " + " ".join(x for x in (hours and f"{hours} h", mins and f"{mins} min")
                                      if x)  # fmt: skip


def warning(*, write: bool, on: bool | None, watts: float | None, last: datetime | None,
            now: datetime, zone: ZoneInfo) -> str | None:  # fmt: skip
    """What is wrong with a device now, in plain words; None if nothing."""
    if write and on is None:
        return "Not answering"
    if watts is None:
        return f"No reading since {home.since(last, now, zone)}" if last else "No reading now"
    return None


def line(*, warning: str | None, countdown: str | None, timer: tuple[Timer, int] | None,
         what: str) -> dict[str, Any]:  # fmt: skip
    """A row's second line: the first that applies of a warning, a running countdown, the
    next timer, and the card's words."""
    if warning:
        return {"kind": "warn", "text": warning}
    if countdown:
        return {"kind": "countdown", "text": countdown}
    if timer:
        t, more = timer
        return {"kind": "timer", "on": t.action == 1, "time": t.time,
                "days": days_text(t.days), "more": more}  # fmt: skip
    return {"kind": "text", "text": what or "Not set up yet"}


def state(on: bool | None, watts: float | None) -> str | None:
    """On, standby or off for the row's icon, from the relay: a relay on under ON_W is
    standby. With no relay known, ON_W or more is on. None with neither: not known."""
    if on is None:
        return None if watts is None else "on" if watts >= ON_W else "off"
    if not on:
        return "off"
    return "standby" if watts is not None and watts < ON_W else "on"


def _wait(t: Timer, local: datetime) -> int | None:
    """Minutes until an on or off timer next fires after `local`; None if it never does."""
    if t.mode != 0 or t.action not in (0, 1):
        return None
    weekday, minute = (local.weekday() + 1) % 7, local.hour * 60 + local.minute
    for ahead in range(8):  # 7: the same time a week on
        if t.days[(weekday + ahead) % 7] != "0" and (w := ahead * DAY + _minute(t) - minute) > 0:
            return w
    return None


def _row(cfg: Config, db: Any, site: int, plug: str, mac: str, card: house.Card,
         watts: float | None, on: bool | None, last: datetime | None, key: str, now: datetime,
         zone: ZoneInfo, *, relay: bool | None = None) -> dict[str, Any]:  # fmt: skip
    """One plug as a compact row: icon, name, second line, watts, and its switch or state.
    on: the write device's relay asked live; relay: as the logger last read it."""
    write = config.device(cfg, plug).access == "write"
    timers = store.load_timers(db, mac=mac) if store.timers_on(db, mac=mac) else []
    running = None if on is False else countdown(store.last_switch(db, site_id=site, plug=plug),
                                                 store.load_automations(db, mac=mac).auto_off_s,
                                                 now)  # fmt: skip
    second = line(warning=warning(write=write, on=on, watts=watts, last=last, now=now, zone=zone),
                  countdown=running, timer=next_timer(timers, local=now.astimezone(zone)),
                  what=card.what)  # fmt: skip
    return {**home.look(cfg, plug, card), "plug": plug, "watts": watts, "write": write,
            "on": on, "state": state(on if on is not None else relay, watts), "line": second,
            "tok": notify.token(key, "switch", plug), "setup": not known(card)}  # fmt: skip


def _quarters(rows: list[tuple[datetime, float]], start: datetime) -> dict[int, float]:
    """Minute readings as quarter-hour means, by the quarter's number from start."""
    steps: dict[int, list[float]] = {}
    for at, w in rows:
        steps.setdefault(int((at - start) / readings.QUARTER), []).append(w)
    return {q: sum(ws) / len(ws) for q, ws in steps.items()}


def _hm(minute: int) -> str:
    """Minutes into the day as "06:00"; the day's end is "24:00"."""
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _now(cfg: Config, now: datetime) -> tuple[dict[str, float | None], dict[str, bool | None]]:
    """Each plug's watts and relay in the logger's last round, if it came in the last 5
    minutes."""
    if not cfg.energy_db.exists():
        return {}, {}
    energy = readings.connect(cfg.energy_db)
    try:
        since = now - NOW_FROM
        return readings.latest(energy, since=since), readings.relays(energy, since=since)
    finally:
        energy.close()


def _last_good(cfg: Config, now: datetime) -> dict[str, datetime]:
    """Each plug's newest good reading in the last day."""
    if not cfg.energy_db.exists():
        return {}
    energy = readings.connect(cfg.energy_db)
    try:
        return readings.last_good(energy, start=now - timedelta(days=1), end=now)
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

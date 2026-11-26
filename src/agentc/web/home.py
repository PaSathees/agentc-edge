"""Home (was the inbox): the month against the goal, today's power, what needs the owner,
and the last day's notes. Phase 7 S2 lays them out as the design system's cards.

Numbers come from code (goal status, readings); this file only shapes them for the page:
the ring's arcs, the power line's points, and each device's look (kind colour and icon).
"""

import math
from datetime import datetime, timedelta
from sqlite3 import Connection
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from agentc import actuator, config, goal, jobs, notify, readings, store
from agentc.config import Config
from agentc.owner import Question
from agentc.web import login, plan
from agentc.web.deps import Cfg, Db, Now, Secret, known, pages

router = APIRouter()

CIRCLE = 276.5  # the ring's length: 2 pi r for r = 44 in its 100-unit box
STALE = timedelta(minutes=10)  # no reading for this long: say so on top
NOW_FROM = timedelta(minutes=5)  # "watts now" is the newest round this recent
# The design system's five kinds, from the card's kind; other kinds stay neutral
LOOK = {"media": "media", "computer": "desk", "charger": "charger", "light": "light",
        "heater": "maker", "printer": "maker"}  # fmt: skip
KIND_ICON = {"media": "tv", "computer": "monitor", "charger": "battery", "light": "bulb",
             "heater": "flame", "printer": "box"}  # fmt: skip
DOES_ICON = {"switch_off_now": "power", "save_habit": "check", "remind_later": "clock",
             "nothing": "x"}  # fmt: skip
SITE = {"name": "Home", "look": "", "icon": "plan"}  # a note about the whole house


@router.get("/", response_class=HTMLResponse, dependencies=[login.Owner])
def home(request: Request, cfg: Cfg, key: Secret, now: Now, data: Db) -> HTMLResponse:
    """The goal, today's power, the open questions that are due, what can be put back,
    devices still to set up, and the last day's notes (newest first)."""
    db, site = data
    zone = ZoneInfo(cfg.tz)
    macs = store.plug_macs(db, site_id=site)
    cards = {mac: store.load_card(db, mac=mac) for mac in macs.values()}
    devices = {mac: look(cfg, plug, cards[mac]) for plug, mac in macs.items()}
    due = [q for q in store.questions(db, site_id=site, status="open") if q.send_at <= now]
    notes = store.notes_since(db, site_id=site, since=now - jobs.NOTES_SINCE)
    month = plan.month_status(db, cfg, site, now)
    return pages.TemplateResponse(request, "inbox.html", {
        "title": "Home", "page": "inbox",
        "questions": [question(q, devices, key, zone) for q in due],
        "notes": [{**devices.get(mac or "", SITE), "text": text, "at": _hm(at, zone)}
                  for at, mac, text in reversed(notes)],
        "unknown": [(plug, devices[mac]["name"]) for plug, mac in macs.items()
                    if not known(cards[mac])],
        "undo": undo_rows(db, cfg, key, site, since=now - actuator.UNDO_FOR),
        "month": month and {**ring(month), "line": month.text(tz=cfg.tz), "state": month.state},
        "plan_open": plan.open_count(db, site)[0], "shadow": store.shadow(db, site_id=site),
        "today": today(cfg, now, zone), "stale": stale(cfg, now, zone)})  # fmt: skip


def question(q: Question, devices: dict[str, dict[str, str]], key: str, zone: ZoneInfo
             ) -> dict[str, Any]:  # fmt: skip
    """One due question as a card: its device, time, text and a button per choice."""
    choices = [{"label": c.label, "url": notify.answer_url("", key, q.id, n),
                "icon": DOES_ICON.get(c.does, "check"), "primary": c.does == "switch_off_now"}
               for n, c in enumerate(q.decision.choices, 1)]  # fmt: skip
    return {**devices.get(q.plug_mac, SITE), "text": q.decision.text, "at": _hm(q.send_at, zone),
            "choices": choices}  # fmt: skip


def look(cfg: Config, plug: str, card: Any) -> dict[str, str]:
    """A device's name, kind colour class and icon."""
    kind = card.kind if card else "other"
    return {"name": config.device(cfg, plug).name, "look": LOOK.get(kind, ""),
            "icon": KIND_ICON.get(kind, "plug")}  # fmt: skip


def ring(month: goal.Status) -> dict[str, float]:
    """The goal ring's arcs: the circle is the larger of "heading to" and the goal; used is
    filled; the part past the goal is marked; a tick sits at the goal."""
    scale = max(month.projected_kg, month.goal_kg)
    at = month.goal_kg / scale
    angle = 2 * math.pi * at
    over = max(month.projected_kg - month.goal_kg, 0.0)
    return {
        "scale": scale, "used": round(CIRCLE * month.used_kg / scale, 1),
        "over": round(CIRCLE * over / scale, 1), "over_at": round(CIRCLE * at, 1),
        "x1": round(50 + 36 * math.sin(angle), 1), "y1": round(50 - 36 * math.cos(angle), 1),
        "x2": round(50 + 52 * math.sin(angle), 1), "y2": round(50 - 52 * math.cos(angle), 1),
        "used_kg": month.used_kg, "goal_kg": month.goal_kg, "projected_kg": month.projected_kg,
    }  # fmt: skip


def spark(points: list[float], width: int = 326, height: int = 64) -> tuple[str, str]:
    """A line through the points across the box, and the same line closed down to the
    bottom as an area. Zero sits at the bottom; 2px stay free top and bottom."""
    if len(points) < 2:
        return "", ""
    lo, hi = min(0.0, *points), max(points)
    room = height - 4
    ys = [height - 2 - ((p - lo) / (hi - lo) * room if hi > lo else 0) for p in points]
    xs = [i * width / (len(points) - 1) for i in range(len(points))]
    line = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in zip(xs, ys, strict=True))
    return line, f"{line} L{xs[-1]:.1f} {height} L0.0 {height} Z"


def today(cfg: Config, now: datetime, zone: ZoneInfo) -> dict[str, Any] | None:
    """The house's power since midnight as a line (from its first reading), its peak, and the
    watts now."""
    if not cfg.energy_db.exists():
        return None
    energy = readings.connect(cfg.energy_db)
    try:
        midnight = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
        steps = readings.house_power(energy, start=midnight, end=now)
        latest = readings.latest(energy, since=now - NOW_FROM)
    finally:
        energy.close()
    if not steps:
        return None
    line, area = spark([w for _, w in steps])
    peak_at, peak = max(steps, key=lambda s: s[1])
    now_w = sum(w for w in latest.values() if w is not None) if latest else None
    return {
        "line": line,
        "area": area,
        "peak": round(peak),
        "peak_at": _hm(peak_at, zone),
        "now_w": None if now_w is None else round(now_w),
        "from": _hm(steps[0][0], zone),
        "to": _hm(now, zone),
    }


def stale(cfg: Config, now: datetime, zone: ZoneInfo) -> str:
    """ "06:20" when the newest reading is older than STALE; "" when fresh or none yet."""
    if not cfg.energy_db.exists():
        return ""
    energy = readings.connect(cfg.energy_db)
    try:
        last = readings.last_round(energy, end=now)
    finally:
        energy.close()
    return _hm(last, zone) if last and now - last > STALE else ""


def undo_rows(db: Connection, cfg: Config, key: str, site: int, *, since: datetime,
              hub: str = "") -> list[tuple[str, str]]:  # fmt: skip
    """Each switch off since a time that can be undone, as (device name, undo url)."""
    return [(config.device(cfg, plug).name, notify.undo_url(hub, key, wid))
            for wid, plug in store.undoable(db, site_id=site, since=since)]  # fmt: skip


def _hm(at: datetime, zone: ZoneInfo) -> str:
    return f"{at.astimezone(zone):%H:%M}"

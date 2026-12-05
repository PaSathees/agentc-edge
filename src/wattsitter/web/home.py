"""Home (was the inbox), Minimal since S3b-1: the logo, banners only when something is
wrong, the month against the goal as one line and a thin bar, today's power against a usual
day, what needs the owner, and the last notes with the agent that wrote them.

Numbers come from code (goal status, readings); this file only shapes them for the page:
the bar's widths, the power lines' points, and each device's look (kind colour and icon).
"""

from datetime import datetime, timedelta
from sqlite3 import Connection
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from wattsitter import actuator, config, goal, jobs, notify, prefs, readings, store
from wattsitter.config import Config
from wattsitter.owner import Question
from wattsitter.web import login, plan, story
from wattsitter.web.deps import Cfg, Db, Now, Secret, Shell, known, pages, toast

router = APIRouter()

STALE = timedelta(minutes=10)  # no reading for this long: say so on top
GONE = timedelta(days=1)  # a plug quiet for longer is gone, not stale: no banner
NOW_FROM = timedelta(minutes=5)  # "watts now" is the newest round this recent
USUAL_DAYS = 7  # "usual" is the mean of this many days before today
# The design system's five kinds, from the card's kind; other kinds stay neutral
LOOK = {"media": "media", "computer": "desk", "charger": "charger", "light": "light",
        "heater": "maker", "printer": "maker"}  # fmt: skip
KIND_ICON = {"media": "tv", "computer": "monitor", "charger": "battery", "light": "bulb",
             "heater": "flame", "printer": "box", "fridge": "fridge", "fan": "fan",
             "router": "router", "kitchen": "pot"}  # fmt: skip
DOES_ICON = {"switch_off_now": "power", "save_habit": "check", "remind_later": "clock",
             "nothing": "x"}  # fmt: skip
ON_FROM = readings.STANDBY_W  # W: with no relay known, this or more is on (as on Devices)
ON_MAX = 4  # Devices on now lists this many, most W first
SITE = {"name": "Home", "look": "", "icon": "plan"}  # a note about the whole house
AGENT = {"agent": "housemate", "code": "hub"}  # who wrote a note, as its animal
CHIP = {"note": "Noted", "ignore": "Ignored"}  # what the housemate did with an event
SWITCHED_BY = {"question": "housemate", "ask": "assistant"}  # a switch off's why, as its animal


@router.get("/", response_class=HTMLResponse, dependencies=[login.Owner, Shell])
def home(request: Request, cfg: Cfg, key: Secret, now: Now, data: Db, said: str = "",
         sig: str = "") -> HTMLResponse:  # fmt: skip
    """Banners, then the story (F11): the goal, what Wattsitter did, the next step; then the
    open questions that are due, what can be put back, devices still to set up, and the
    last three notes (newest first). Questions come before the story's last two parts."""
    db, site = data
    zone = ZoneInfo(cfg.tz)
    macs = store.plug_macs(db, site_id=site)
    cards = {mac: store.load_card(db, mac=mac) for mac in macs.values()}
    devices = {mac: look(cfg, plug, cards[mac]) for plug, mac in macs.items()}
    due = [q for q in store.questions(db, site_id=site, status="open") if q.send_at <= now]
    month = plan.month_status(db, cfg, site, now)
    down = store.ai_down_since(db, site_id=site)
    logger, plugs = stale(cfg, now, zone, macs)
    return pages.TemplateResponse(request, "inbox.html", {
        "title": "Home", "page": "inbox", "watching": len(macs), "said": toast(said, sig, key),
        "questions": [question(q, devices, key, zone) for q in due],
        "notes": (notes := note_rows(db, devices, site, now, zone)[:3]),
        "notes_title": "Today's notes" if all(n["today"] for n in notes)
                       else "Notes since yesterday",
        "unknown": [(plug, devices[mac]["name"]) for plug, mac in macs.items()
                    if not known(cards[mac])],
        "undo": agent_offs(db, cfg, key, site, now, zone),
        "month": month and {**goal_view(month), "line": month.text(tz=cfg.tz),
                            "gap": story.gap_line(month)},
        "did": story.did(db, cfg, site, now), "next": story.next_step(db, cfg, site, key, month),
        "shadow": store.shadow(db, site_id=site),
        "until": prefs.shadow_until(db, site_id=site),
        "down": down and since(down, now, zone), "stale": logger, "stale_plugs": plugs,
        "today": today(cfg, now, zone), "ask_tok": notify.token(key, "ask"),
        "on_now": on_now(cfg, now, macs, devices, cards),
        "spend": spend(db, cfg, site, now)})  # fmt: skip


def on_now(cfg: Config, now: datetime, macs: dict[str, str], devices: dict[str, dict[str, str]],
           cards: dict[str, Any]) -> list[dict[str, Any]]:  # fmt: skip
    """Plugs on in the newest round (from the readings, no plug calls), most W first: look,
    what is plugged in, the watts, and standby (relay on under ON_FROM W). On is the relay;
    with no relay read, ON_FROM W or more."""
    if not cfg.energy_db.exists():
        return []
    energy = readings.connect(cfg.energy_db)
    try:
        latest = readings.latest(energy, since=now - NOW_FROM)
        relays = readings.relays(energy, since=now - NOW_FROM)
    finally:
        energy.close()

    def is_on(plug: str, w: float | None) -> bool:
        relay = relays.get(plug)
        return relay if relay is not None else w is not None and w >= ON_FROM

    on = sorted(((w or 0.0, plug) for plug, w in latest.items()
                 if plug in macs and is_on(plug, w)), reverse=True)  # fmt: skip
    return [{**devices[macs[plug]], "plug": plug, "w": round(w), "standby": w < ON_FROM,
             "what": cards[macs[plug]].what if cards[macs[plug]] else ""}
            for w, plug in on[:ON_MAX]]  # fmt: skip


def spend(db: Connection, cfg: Config, site: int, now: datetime) -> dict[str, Any]:
    """This month's model cost against the [budget] limit, as text and a % of the bar."""
    first = now.astimezone(ZoneInfo(cfg.tz)).replace(day=1, hour=0, minute=0, second=0,
                                                     microsecond=0)  # fmt: skip
    used = store.llm_usd(db, site_id=site, since=first)
    limit = cfg.budget.month_usd
    return {"used": f"${used:.2f}", "limit": f"${limit:.2f}",
            "part": min(100, round(100 * used / limit)) if limit > 0 else 100}  # fmt: skip


def note_rows(db: Connection, devices: dict[str, dict[str, str]], site: int, now: datetime,
              zone: ZoneInfo) -> list[dict[str, Any]]:  # fmt: skip
    """The last day's notes and ignores, newest first: device look, text, a chip (Noted or
    Ignored), time, the agent's animal and, for the housemate's own, its run (F10: tap a note
    to read it all, then See in Logs)."""
    notes = store.notes_since(db, site_id=site, since=now - jobs.NOTES_SINCE)
    day = now.astimezone(zone).date()

    def row(at: datetime, mac: str | None, text: str, who: str, ref: str | None, action: str
            ) -> dict[str, Any]:  # fmt: skip
        today = at.astimezone(zone).date() == day
        return {
            **devices.get(mac or "", SITE),
            "text": text,
            "chip": CHIP[action],
            "agent": AGENT.get(who, "hub"),
            "today": today,
            "run": ref if who == "agent" and (ref or "").startswith("event:") else "",
            "at": hm(at, zone) if today else f"Yesterday {hm(at, zone)}",
        }

    return [row(*n) for n in reversed(notes)]


def question(q: Question, devices: dict[str, dict[str, str]], key: str, zone: ZoneInfo
             ) -> dict[str, Any]:  # fmt: skip
    """One due question as a card: its device, time, text and a button per choice."""
    choices = [{"label": c.label, "url": notify.answer_url("", key, q.id, n),
                "icon": DOES_ICON.get(c.does, "check"), "primary": c.does == "switch_off_now"}
               for n, c in enumerate(q.decision.choices, 1)]  # fmt: skip
    return {**devices.get(q.plug_mac, SITE), "text": q.decision.text, "at": hm(q.send_at, zone),
            "choices": choices, "why": f"/ask/why/{q.id}"}  # fmt: skip


def looks(cfg: Config, db: Connection, site: int) -> dict[str, dict[str, str]]:
    """Each plug's look by its mac: name, kind colour and icon."""
    macs = store.plug_macs(db, site_id=site)
    return {mac: look(cfg, plug, store.load_card(db, mac=mac)) for plug, mac in macs.items()}


def look(cfg: Config, plug: str, card: Any) -> dict[str, str]:
    """A device's name, kind colour class and icon."""
    kind = card.kind if card else "other"
    return {"name": config.device(cfg, plug).name, "look": LOOK.get(kind, ""),
            "icon": KIND_ICON.get(kind, "plug")}  # fmt: skip


def goal_view(month: goal.Status) -> dict[str, Any]:
    """What the goal bar macro (_goal.html) needs: the bar, the state and if it is over."""
    return {**bar(month), "state": month.state, "over": month.gap_kg > 0}


def bar(month: goal.Status) -> dict[str, float]:
    """The goal bar, as % of its length: the longer of "heading to" and the goal fills it;
    used is solid, the rest of the way it heads is dashed, and a mark sits at the goal."""
    scale = max(month.projected_kg, month.goal_kg)
    return {  # H1: the part over the goal is marked from the goal to where it heads
        "used": round(100 * month.used_kg / scale, 1),
        "heading": round(100 * month.projected_kg / scale, 1),
        "goal": round(100 * month.goal_kg / scale, 1),
        "used_kg": month.used_kg, "goal_kg": month.goal_kg, "projected_kg": month.projected_kg,
    }  # fmt: skip


def change(today: list[float], usual: list[float]) -> int | None:
    """Today against usual over the same quarter hours, in whole %; None with no usual."""
    n = min(len(today), len(usual))
    base = sum(usual[:n])
    return round(100 * (sum(today[:n]) / base - 1)) if base > 0 else None


def today(cfg: Config, now: datetime, zone: ZoneInfo) -> dict[str, Any] | None:
    """The house's power since midnight as a small line, a usual day's line on the same
    scale (the mean of the last USUAL_DAYS days at the same quarter hours), the change
    against usual, and the watts now."""
    if not cfg.energy_db.exists():
        return None
    energy = readings.connect(cfg.energy_db)
    try:
        midnight = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
        steps = _slots(readings.house_power(energy, start=midnight, end=now), midnight)
        past: dict[int, list[float]] = {}
        for d in range(1, USUAL_DAYS + 1):
            day = timedelta(days=d)
            got = readings.house_power(energy, start=midnight - day, end=now - day)
            for slot, w in _slots(got, midnight - day).items():
                past.setdefault(slot, []).append(w)
        latest = readings.latest(energy, since=now - NOW_FROM)
    finally:
        energy.close()
    if not steps:
        return None
    usual = {slot: sum(ws) / len(ws) for slot, ws in past.items()}
    shared = [slot for slot in steps if slot in usual]
    last = max(max(steps), 1)
    top = max([*steps.values(), *usual.values()])
    now_w = sum(w for w in latest.values() if w is not None) if latest else None
    return {
        "line": path([(s, steps[s]) for s in sorted(steps)], last, top),
        "usual": path([(s, usual[s]) for s in sorted(usual) if s <= last], last, top),
        "change": change([steps[s] for s in shared], [usual[s] for s in shared]),
        "now_w": None if now_w is None else round(now_w),
    }


def _slots(steps: list[tuple[datetime, float]], midnight: datetime) -> dict[int, float]:
    """Quarter hours since midnight, by their number (0 is 00:00 to 00:15)."""
    return {int((at - midnight) / readings.QUARTER): w for at, w in steps}


def path(points: list[tuple[int, float]], last: int, top: float, width: int = 64,
          height: int = 18) -> str:  # fmt: skip
    """A line through (quarter hour, watts) points in a box, zero at the bottom. It breaks
    where quarter hours are missing, so a gap in the readings is not drawn as a ramp."""
    if len(points) < 2:
        return ""
    room = height - 4
    out, before = [], None
    for s, w in points:
        x, y = s * width / last, height - 2 - (w / top * room if top > 0 else 0)
        out.append(f"{'L' if before == s - 1 else 'M'}{x:.1f} {y:.1f}")
        before = s
    return " ".join(out)


def stale(cfg: Config, now: datetime, zone: ZoneInfo, macs: dict[str, str]
          ) -> tuple[str, list[tuple[str, str, str]]]:  # fmt: skip
    """What has gone quiet: ("06:20", []) when the logger's newest round is older than STALE;
    else ("", plugs) with each known plug whose newest good reading is older, as (plug,
    name, "14:03"). ("", []) when all is fresh or there is no reading yet."""
    if not cfg.energy_db.exists():
        return "", []
    energy = readings.connect(cfg.energy_db)
    try:
        last = readings.last_round(energy, end=now)
        good = readings.last_good(energy, start=now - GONE, end=now)
    finally:
        energy.close()
    if last is None:
        return "", []
    if now - last > STALE:
        return since(last, now, zone), []
    return "", [(plug, config.device(cfg, plug).name, since(good[plug], now, zone))
                for plug in macs if plug in good and now - good[plug] > STALE]  # fmt: skip


def agent_offs(db: Connection, cfg: Config, key: str, site: int, now: datetime,
               zone: ZoneInfo) -> list[dict[str, str]]:  # fmt: skip
    """H4: each switch off an agent made that can still be undone, with the agent's animal
    and when. The owner's own taps (on Devices) and undos are not listed: they know."""
    return [{"name": config.device(cfg, plug).name, "url": notify.undo_url("", key, wid),
             "who": who, "at": since(at, now, zone)}
            for wid, plug, why, at in store.undoable_why(db, site_id=site,
                                                         since=now - actuator.UNDO_FOR)
            if (who := SWITCHED_BY.get(why.split(":")[0]))]  # fmt: skip


def undo_rows(db: Connection, cfg: Config, key: str, site: int, *, since: datetime,
              hub: str = "") -> list[tuple[str, str]]:  # fmt: skip
    """Each switch off since a time that can be undone, as (device name, undo url)."""
    return [(config.device(cfg, plug).name, notify.undo_url(hub, key, wid))
            for wid, plug in store.undoable(db, site_id=site, since=since)]  # fmt: skip


def since(at: datetime, now: datetime, zone: ZoneInfo) -> str:
    """ "14:03" today; "Sat 14:03" on an earlier day, so it never reads as today."""
    local = at.astimezone(zone)
    return hm(at, zone) if local.date() == now.astimezone(zone).date() else f"{local:%a %H:%M}"


def hm(at: datetime, zone: ZoneInfo) -> str:
    return f"{at.astimezone(zone):%H:%M}"

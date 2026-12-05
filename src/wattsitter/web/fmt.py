"""How the pages say things, shared by every tab: a device's look, times, kWh, kg and LKR
in words, and the month against the goal. Pages import this; it imports no page.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from sqlite3 import Connection
from typing import Any
from zoneinfo import ZoneInfo

from markupsafe import Markup, escape

from wattsitter import config, goal, jobs, store
from wattsitter.config import Config

USUAL_DAYS = 7  # "usual" is the mean of this many days before today
# The design system's five kinds, from the card's kind; other kinds stay neutral
LOOK = {"media": "media", "computer": "desk", "charger": "charger", "light": "light",
        "heater": "maker", "printer": "maker"}  # fmt: skip
KIND_ICON = {"media": "tv", "computer": "monitor", "charger": "battery", "light": "bulb",
             "heater": "flame", "printer": "box", "fridge": "fridge", "fan": "fan",
             "router": "router", "kitchen": "pot"}  # fmt: skip
SWITCHED_BY = {"question": "housemate", "ask": "assistant"}  # a switch off's why, as its animal


def look(cfg: Config, plug: str, card: Any) -> dict[str, str]:
    """A device's name, kind colour class and icon."""
    kind = card.kind if card else "other"
    return {"name": config.device(cfg, plug).name, "look": LOOK.get(kind, ""),
            "icon": KIND_ICON.get(kind, "plug")}  # fmt: skip


def looks(cfg: Config, db: Connection, site: int) -> dict[str, dict[str, str]]:
    """Each plug's look by its mac: name, kind colour and icon."""
    macs = store.plug_macs(db, site_id=site)
    return {mac: look(cfg, plug, store.load_card(db, mac=mac)) for plug, mac in macs.items()}


def since(at: datetime, now: datetime, zone: ZoneInfo) -> str:
    """ "14:03" today; "Sat 14:03" on an earlier day, so it never reads as today."""
    local = at.astimezone(zone)
    return hm(at, zone) if local.date() == now.astimezone(zone).date() else f"{local:%a %H:%M}"


def hm(at: datetime, zone: ZoneInfo) -> str:
    return f"{at.astimezone(zone):%H:%M}"


def change(today: list[float], usual: list[float]) -> int | None:
    """Today against usual over the same quarter hours, in whole %; None with no usual."""
    n = min(len(today), len(usual))
    base = sum(usual[:n])
    return round(100 * (sum(today[:n]) / base - 1)) if base > 0 else None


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


@dataclass(frozen=True)
class Worth:
    """kWh with its LKR and kg CO2e at the config rates; None where a rate is not set."""

    kwh: float
    lkr: float | None
    kg: float | None


def worth(kwh: float, r: config.Rates) -> Worth:
    return Worth(kwh, kwh * r.lkr if r.lkr is not None else None,
                 kwh * r.kg if r.kg is not None else None)  # fmt: skip


def num(x: float) -> str:
    """ "60" for 60.0, "4.5" for 4.5: scale marks and goals."""
    return f"{x:.1f}".removesuffix(".0")


def kwh_words(x: float) -> str:
    return f"{x:,.1f} kWh" if abs(x) >= 10 else f"{x:.2f} kWh"  # noqa: PLR2004


def kg_words(x: float) -> str:
    return f"{x:,.1f} kg" if abs(x) >= 10 else f"{x:.2f} kg"  # noqa: PLR2004


def lkr_words(x: float) -> str:
    return f"LKR {x:,.0f}"


def saving_words(kwh: float, r: config.Rates) -> str:
    """ "1.43 kWh, LKR 73": a saving for a chat's header."""
    w = worth(kwh, r)
    return kwh_words(kwh) + (f", {lkr_words(w.lkr)}" if w.lkr is not None else "")


def saving_parts(kwh: float | None, r: config.Rates) -> tuple[str, str]:
    """A fix's saving as its big number ("−0.40 kg", or kWh without a carbon factor) and
    the rest ("−0.95 kWh · LKR 49"); ("", "") when it is not known."""
    if kwh is None:
        return "", ""
    w = worth(kwh, r)
    sign = "−" if kwh >= 0 else "+"  # a change that costs says so on every number
    big = f"{sign}{kg_words(abs(w.kg))}" if w.kg is not None else f"{sign}{kwh_words(abs(kwh))}"
    small = [f"{sign}{kwh_words(abs(kwh))}"] if w.kg is not None else []
    small += [f"{'+' if kwh < 0 else ''}{lkr_words(abs(w.lkr))}"] if w.lkr is not None else []
    return big, " · ".join(small)


def month_status(db: Connection, cfg: Config, site: int, now: datetime) -> goal.Status | None:
    """The month against the goal as the daily job last saw it; None if there is no goal,
    or the status is last month's or for an old goal."""
    month = jobs.goal_status(db, site_id=site) if cfg.goal else None
    if (month is None or cfg.goal is None
            or month.month != f"{now.astimezone(ZoneInfo(cfg.tz)):%Y-%m}"
            or month.goal_kg != cfg.goal.month_kg):  # fmt: skip
        return None
    return month


BULLET = re.compile(r"^\s*[-*•]\s+(.*)$")
NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
HEADING = re.compile(r"^#{1,6}\s+(.*)$")
BOLD = re.compile(r"\*\*(\S(?:.*?\S)?)\*\*")


def rich(text: str) -> Markup:
    """A model's reply as HTML: **bold**, "- " and "1. " lists, headings as bold lines, and
    paragraphs. All else is escaped first, so a reply can never add a link or a script."""
    out: list[str] = []
    lines: list[str] = []  # the paragraph being read
    kind = ""  # the list being read: "ul", "ol" or ""

    def close() -> None:
        nonlocal kind
        if lines:
            out.append("<p>" + "<br>".join(lines) + "</p>")
            lines.clear()
        if kind:
            out.append(f"</{kind}>")
            kind = ""

    for raw in text.strip().splitlines():
        line = BOLD.sub(r"<strong>\1</strong>", str(escape(raw.rstrip())))
        bullet, numbered = BULLET.match(line), NUMBERED.match(line)
        if item := bullet or numbered:
            want = "ul" if bullet else "ol"
            if want != kind:
                close()
                out.append(f"<{want}>")
                kind = want
            out.append(f"<li>{item[1]}</li>")
        elif not line.strip():
            close()
        elif head := HEADING.match(line):
            close()
            out.append(f"<p><strong>{head[1]}</strong></p>")
        else:
            if kind:
                close()
            lines.append(line)
    close()
    return Markup("".join(out))

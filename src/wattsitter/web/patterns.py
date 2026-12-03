"""The Patterns charts (Phase 7 S7): /patterns as a page (the phone's link), and its charts
alone for the desktop Home, which loads them after the page shows (HTMX).

The stats come from wattsitter.patterns; this file only shapes them for SVG: points in a box
from 0 to 100 high, each chart its own width. Text stays in HTML, outside the SVG, so it
never stretches; lines keep their width (non-scaling stroke).
"""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from sqlite3 import Connection
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from wattsitter import config, store
from wattsitter import patterns as stats
from wattsitter.config import Config
from wattsitter.web import home, login
from wattsitter.web.deps import Cfg, Db, Now, Shell, pages

router = APIRouter()

H = 100  # every chart's box is 100 high; y = 0 is the top
HOUR_W = 10  # chart 1: 24 hours, 10 wide each
DAY_W = 10  # charts 4 and 5: one day 10 wide
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@router.get("/patterns", response_class=HTMLResponse, dependencies=[login.Owner, Shell])
def patterns_page(request: Request, cfg: Cfg, now: Now, data: Db) -> HTMLResponse:
    """The five charts: a page of its own, or the charts alone for Home (an HTMX request)."""
    db, site = data
    part = request.headers.get("HX-Request") == "true"
    page = pages.TemplateResponse(request, "_patterns.html" if part else "patterns.html", {
        "title": "Patterns", "page": "inbox", **view(cfg, db, site, now)})  # fmt: skip
    page.headers["Vary"] = "HX-Request"  # two answers at one URL: never cache one as the other
    return page


def view(cfg: Config, db: Connection, site: int, now: datetime) -> dict[str, Any]:
    """Everything the charts need, from the readings."""
    zone = ZoneInfo(cfg.tz)
    past, today = stats.load(cfg.energy_db, zone, now)
    local = now.astimezone(zone)
    day = local.date()
    hours = stats.hourly(past.house, zone)
    recent = {d: h for d, h in hours.items() if d >= day - timedelta(days=stats.BAND_DAYS)}
    now_hours = stats.hourly(today.house, zone).get(day, {})
    both = stats.merge(past, today)
    # Tonight's 02:00 to 05:00 counts once it is over; before that its low is not known yet
    lows = stats.nights(both.house if local.hour >= stats.NIGHT[1] else past.house, zone)
    return {
        "usual": usual(stats.band(recent, now_hours, done=local.hour), now_hours),
        "heat": heat(stats.heatmap(recent)),
        "yesterday": yesterday(past, day, names(cfg, db, site)),
        "share": share(stats.share(stats.plug_kwh(both.kwh)), names(cfg, db, site)),
        "days": days(past, today.kwh.get(day), day),
        "floor": floor(stats.floor(lows), config.rates(cfg).lkr),
    }  # fmt: skip


def names(cfg: Config, db: Connection, site: int) -> dict[str, dict[str, str]]:
    """Each plug's name and kind colour, by plug; a plug the app has not seen gets its
    config name and no colour."""
    looks = home.looks(cfg, db, site)
    return {plug: looks[mac] for plug, mac in store.plug_macs(db, site_id=site).items()}


def y(w: float, top: float) -> float:
    """A value's height in the box: top at 4, zero at the bottom."""
    return round(H - w / top * (H - 4), 1)


def line(points: Sequence[tuple[float, float | None]], top: float) -> str:
    """An SVG path through (x, value) points; None breaks the line."""
    out, pen = [], False
    for x, w in points:
        if w is None:
            pen = False
            continue
        out.append(f"{'L' if pen else 'M'}{x:g} {y(w, top):g}")
        pen = True
    return " ".join(out)


def hm(h: int) -> str:
    """An hour as "03:00"."""
    return f"{h:02d}:00"


def hours(hs: Sequence[int]) -> str:
    """Hours as "03:00, 04:00": at most 4, then "and N more"."""
    shown = ", ".join(hm(h) for h in hs[:4])
    return shown + (f" and {len(hs) - 4} more" if len(hs) > 4 else "")


def kwh(k: float) -> str:
    """kWh with 2 digits that matter: "12", "4.7", "0.48"."""
    return f"{k:.0f}" if k >= 10 else f"{k:.1f}" if k >= 1 else f"{k:.2f}"


def day_text(d: date) -> str:
    """A date as "18 Nov"."""
    return f"{d.day} {d:%b}"


# 1. Power today vs usual


def usual(b: stats.Band, today: Mapping[int, float]) -> dict[str, Any]:
    """Band, median and today's line by hour (points at the middle of each hour)."""
    top, ticks = stats.scale(max([*today.values(), *(x[2] for x in b.hours if x)], default=0))
    mid = [h * HOUR_W + HOUR_W / 2 for h in range(24)]
    shaded, run = [], []  # one closed shape for each run of hours that have a band
    for h in range(25):
        if h < 24 and (x := b.hours[h]):
            run.append((mid[h], x))
        elif run:
            shaded.append(_shape(run, top))
            run = []
    above = [h for h, side in b.outside if side == "above"]
    below = [h for h, side in b.outside if side == "below"]
    if b.days < stats.MIN_DAYS:
        said = f"Needs {stats.MIN_DAYS} days of readings to know usual. {b.days} so far."
    elif b.outside:
        parts = [f"Above usual at {hours(above)}."] if above else []
        said = " ".join([*parts, *([f"Below usual at {hours(below)}."] if below else [])])
    else:
        said = "Today stays inside the usual range so far."
    return {
        "width": 24 * HOUR_W, "band": shaded, "said": said, "top": top,
        "ticks": [(t, y(t, top)) for t in ticks],  # y is a % of the height (H is 100)
        "median": line([(mid[h], x and x[1]) for h, x in enumerate(b.hours)], top),
        "today": line([(mid[h], today.get(h)) for h in range(24)], top),
        "marks": [(mid[h], y(today[h], top), side, hm(h)) for h, side in b.outside],
        "rows": [(hm(h), today.get(h), b.hours[h]) for h in range(24)
                 if h in today or b.hours[h]],
        "days": b.days,
    }  # fmt: skip


def _shape(run: list[tuple[float, tuple[float, float, float]]], top: float) -> str:
    """The band over a run of hours: along the 90th percentile, back along the 10th. A
    single hour is drawn 8 wide, so it shows."""
    if len(run) == 1:
        x, b = run[0]
        run = [(x - 4, b), (x + 4, b)]
    up = " L".join(f"{x:g} {y(b[2], top):g}" for x, b in run)
    down = " L".join(f"{x:g} {y(b[0], top):g}" for x, b in reversed(run))
    return f"M{up} L{down} Z"


# 2. When power is used


def heat(grid: list[list[float | None]]) -> dict[str, Any]:
    """Cells with their shade (0.08 to 1 of the green, low to high) and the busiest and
    quietest hour."""
    known = [(w, d, h) for d, row in enumerate(grid) for h, w in enumerate(row) if w is not None]
    if not known:
        return {"cells": [], "said": "No readings yet.", "rows": []}
    lo, hi = min(known)[0], max(known)[0]
    cells = [{"x": h, "y": d, "shade": round(0.08 + 0.92 * (w - lo) / (hi - lo), 2)
              if hi > lo else 0.5, "title": f"{WEEKDAYS[d]} {hm(h)}, {w:.0f} W average"}
             for w, d, h in known]  # fmt: skip
    busy, quiet = max(known), min(known)
    said = (f"Busiest: {WEEKDAYS[busy[1]]} {hm(busy[2])} ({busy[0]:.0f} W). "
            f"Quietest: {WEEKDAYS[quiet[1]]} {hm(quiet[2])} ({quiet[0]:.0f} W).")  # fmt: skip
    rows = [(WEEKDAYS[d], [None if w is None else round(w) for w in row])
            for d, row in enumerate(grid)]  # fmt: skip
    return {"cells": cells, "said": said, "rows": rows}


# 3. Who uses the most


def share(slices: list[stats.Slice], looks: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """Bars as a part of the biggest, with the plug's name, kind colour and %."""
    if not slices:
        return {"bars": [], "said": "No energy counted yet."}
    biggest = slices[0].part
    bars = [{"name": f"{s.others} others" if s.others else
             looks.get(s.plug, {}).get("name", s.plug),
             "look": "" if s.others else looks.get(s.plug, {}).get("look", ""),
             "width": round(100 * s.part / biggest, 1), "pct": round(100 * s.part),
             "kwh": kwh(s.kwh)} for s in slices]  # fmt: skip
    n = stats.half(slices)
    said = (f"{bars[0]['name']} alone uses half the energy." if n == 1
            else f"The top {n} plugs use half the energy." if n
            else f"No {stats.TOP} plugs use half the energy: use is spread out.")  # fmt: skip
    return {"bars": bars, "said": said}


# 3b. Yesterday by device (F5): the first question, "which device used most yesterday"


def yesterday(past: stats.Digest, day: date, looks: Mapping[str, Mapping[str, str]]
              ) -> dict[str, Any]:  # fmt: skip
    """Each plug's kWh yesterday, the biggest first, as bars against the biggest."""
    before = day - timedelta(days=1)
    used = sorted(((k, p) for p, k in past.kwh.get(before, {}).items() if k > 0), reverse=True)
    if not used:
        return {"bars": [], "said": f"No readings for yesterday, {day_text(before)}.",
                "day": day_text(before)}  # fmt: skip
    bars = [{"name": looks.get(p, {}).get("name", p), "look": looks.get(p, {}).get("look", ""),
             "width": round(100 * k / used[0][0], 1), "kwh": kwh(k)} for k, p in used]  # fmt: skip
    said = (f"{bars[0]['name']} used the most yesterday ({day_text(before)}): "
            f"{bars[0]['kwh']} kWh.")  # fmt: skip
    if before not in past.full_days():
        said += " Part day: some readings are missing."
    return {"bars": bars, "said": said, "day": day_text(before)}


# 4. Energy per day


def days(past: stats.Digest, today: Mapping[str, float] | None, day: date) -> dict[str, Any]:
    """Bars for the last DAYS days (by date, gaps left empty) and today so far; the 7-day
    average; the flag line at mean + 2 spreads, drawn once flags can show. Only full days
    count for the stats; a part day (the logger stopped) is drawn light, like today."""
    totals = {d: sum(p.values()) for d, p in past.kwh.items() if d < day}
    full = past.full_days()
    d = stats.per_day({k: v for k, v in totals.items() if k in full})
    first = day - timedelta(days=stats.DAYS)
    so_far = sum(today.values()) if today else None
    line_at = d.mean + 2 * d.spread if d.mean is not None and d.spread is not None else None
    flags_on = d.full >= stats.MIN_DAYS
    shown_line = line_at if flags_on and line_at is not None else 0.0
    top, grid = stats.scale(max([*totals.values(), so_far or 0.0, shown_line]))
    avg = dict(zip([k for k, _ in d.kwh], d.average, strict=True))
    bars = [{"x": (k - first).days * DAY_W + 1, "y": y(v, top), "h": round(H - y(v, top), 1),
             "day": day_text(k) + ("" if k in full else " (part day)"), "kwh": kwh(v),
             "flag": k in d.flagged, "today": k not in full, "avg": avg.get(k)}
            for k, v in sorted(totals.items())]  # fmt: skip
    if so_far is not None:
        bars.append({"x": stats.DAYS * DAY_W + 1, "y": y(so_far, top), "flag": False,
                     "h": round(H - y(so_far, top), 1), "day": "today so far",
                     "kwh": kwh(so_far), "today": True, "avg": None})  # fmt: skip
    width = (stats.DAYS + 1) * DAY_W
    biggest = max(bars[:-1] if so_far is not None else bars, key=lambda b: b["h"], default=None)
    for b in bars:  # value labels: today and the biggest day, as a % of the box
        b["label"] = "today" if b["day"] == "today so far" else (
            "max" if b is biggest else "")  # fmt: skip
        b["left"] = max(8.0, round(100 * (b["x"] + 4) / width, 1))  # clear of the ticks
    if not flags_on:
        said = f"Flags start after {stats.MIN_DAYS} full days. {d.full} so far."
    elif len(d.flagged) == 1:
        k = d.flagged[0]
        said = (f"{day_text(k)} stands out: {kwh(totals[k])} kWh, "
                f"the mean is {kwh(d.mean or 0)}.")  # fmt: skip
    elif d.flagged:
        said = f"{len(d.flagged)} days stand out: {', '.join(map(day_text, d.flagged))}."
    else:
        said = "No day stands out."
    dates = [first + timedelta(days=n) for n in range(stats.DAYS)]  # None breaks the line
    return {
        "width": width, "bars": bars, "said": said,
        "ticks": [(kwh(t), y(t, top)) for t in grid],
        "average": line([(n * DAY_W + DAY_W / 2, avg.get(k)) for n, k in enumerate(dates)], top),
        "flag_y": y(shown_line, top) if shown_line else None,
        "mean": None if d.mean is None else kwh(d.mean),
        "spread": None if d.spread is None else kwh(d.spread), "first": day_text(first),
        "rows": [(b["day"], b["kwh"], None if b["avg"] is None else kwh(b["avg"]))
                 for b in bars],
    }  # fmt: skip


# 5. Standby floor


def floor(f: stats.Floor | None, lkr: float | None) -> dict[str, Any]:
    """The nights' lows as a line, the median dashed, the last 3 nights marked on a rise."""
    if f is None:
        return {"said": "Needs a night of readings (02:00 to 05:00).", "median": None}
    first = f.nights[0][0]
    top, _ = stats.scale(max(w for _, w in f.nights))
    pts = [((d - first).days * DAY_W + DAY_W / 2, w) for d, w in f.nights]
    width = max((f.nights[-1][0] - first).days + 1, 2) * DAY_W
    lit = pts[-3:] if f.rise is not None else []
    said = (f"Up {f.rise:.0f} W in the last 3 nights. Something may be left on."
            if f.rise is not None else
            "The floor is what runs when nobody uses anything.")  # fmt: skip
    return {
        "median": round(f.median), "kwh_month": kwh(f.kwh_month), "width": width,
        "lkr": None if lkr is None else f"{round(f.kwh_month * lkr):,}",
        "line": line(pts, top), "median_y": y(f.median, top), "rise": f.rise,
        "marks": [(x, y(w, top)) for x, w in lit], "said": said,
        "rows": [(day_text(d), round(w)) for d, w in f.nights],
    }  # fmt: skip

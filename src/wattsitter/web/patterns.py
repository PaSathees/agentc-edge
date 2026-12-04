"""The Patterns charts (Phase 7 S7): /patterns, a place of its own in the nav.

One range control on top (UI review PT1). Day and a date: the two day charts (against a
usual day, by device) show that date, and the four span charts the 30 days up to it. This
week, This month or Custom: the span charts cover that range, and the day charts its last
day.

The stats come from wattsitter.patterns; this file only shapes them for SVG: points in a box
from 0 to 100 high, each chart its own width. Text stays in HTML, outside the SVG, so it
never stretches; lines keep their width (non-scaling stroke).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from sqlite3 import Connection
from typing import Any
from urllib.parse import urlencode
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


MAX_DAYS = 92  # a custom range is at most this long: about a quarter
SPANS = {"30d": "Last 30 days", "week": "This week", "month": "This month", "custom": "Custom"}


@dataclass(frozen=True)
class Span:
    """The range the range charts cover: its kind and its first and last day (both in)."""

    kind: str
    first: date
    last: date


@dataclass(frozen=True)
class Unit:
    """What the energy is shown in: kWh, or its cost or carbon (one factor per kWh)."""

    key: str
    word: str
    factor: float
    icon: str = "bolt"

    def num(self, v: float) -> str:
        """A number in this unit: LKR in whole rupees from 10 up, the rest like kWh."""
        if self.key == "lkr":
            return f"{v:,.0f}" if v >= 10 else f"{v:.1f}"
        return kwh(v)

    def said(self, v: float) -> str:
        """ "LKR 120", "0.48 kWh", "0.31 kg CO2e"."""
        return f"LKR {self.num(v)}" if self.key == "lkr" else f"{self.num(v)} {self.word}"

    def hourly(self, w: float) -> float:
        """An hour's average W in this unit: W for energy (W over an hour is Wh), else the
        hour's cost or carbon."""
        return w if self.key == "kwh" else w / 1000 * self.factor

    def per_hour(self, v: float, top: bool = False) -> str:
        """An hourly value as text: "75 W", or "2.0" with " LKR/h" on the top tick."""
        if self.key == "kwh":
            return f"{v:.0f} W"
        return self.num(v) + (f" {self.word}/h" if top else "")


KWH = Unit("kwh", "kWh", 1.0)


def units(cfg: Config) -> list[Unit]:
    """kWh, and LKR and kg CO2e when config.toml has their rates."""
    r = config.rates(cfg)
    return [KWH, *([Unit("lkr", "LKR", r.lkr, "coins")] if r.lkr else []),
            *([Unit("kg", "kg CO2e", r.kg, "leaf")] if r.kg else [])]  # fmt: skip


def day_of(text: str, today: date) -> date:
    """The day charts' day from the query; odd or future dates become today."""
    try:
        return min(date.fromisoformat(text), today)
    except ValueError:
        return today


def span_of(r: str, start: str, end: str, today: date) -> Span:
    """The range from the query; anything odd is the last 30 days. A custom range starts at
    most MAX_DAYS before its end."""
    if r == "week":
        return Span(r, today - timedelta(days=today.weekday()), today)
    if r == "month":
        return Span(r, today.replace(day=1), today)
    if r == "custom":
        a = day_of(start, today) if start else today - timedelta(days=6)
        b = day_of(end, today)
        a, b = sorted((a, b))
        return Span(r, max(a, b - timedelta(days=MAX_DAYS - 1)), b)
    return Span("30d", today - timedelta(days=stats.DAYS - 1), today)


def href(q: Mapping[str, str], **change: str) -> str:
    """This page's link with some query values changed; empty values are left out."""
    return "/patterns?" + urlencode({k: v for k, v in {**q, **change}.items() if v})


@router.get("/patterns", response_class=HTMLResponse, dependencies=[login.Owner, Shell])
def patterns_page(request: Request, cfg: Cfg, now: Now, data: Db, day: str = "", r: str = "",
                  start: str = "", end: str = "", u: str = "") -> HTMLResponse:  # fmt: skip
    """The charts: a place of its own in the nav (N1), the Hub's data. Day charts on top
    for one day; range charts under them for a range; one unit for both."""
    db, site = data
    today = now.astimezone(ZoneInfo(cfg.tz)).date()
    d, span = day_of(day, today), span_of(r, start, end, today)
    have = units(cfg)
    unit = next((x for x in have if x.key == u), KWH)
    custom = span.kind == "custom"
    q = {"day": str(d) if d != today else "", "r": "" if span.kind == "30d" else span.kind,
         "start": str(span.first) if custom else "", "end": str(span.last) if custom else "",
         "u": "" if unit is KWH else unit.key}  # fmt: skip
    return pages.TemplateResponse(request, "patterns.html", {
        "title": "Patterns", "page": "patterns", "today": today, "day": d, "span": span,
        "q": q, "unit": unit,
        "units": [(x, href(q, u=x.key if x is not KWH else "")) for x in have],
        "spans": [(k, word, href(q, r=k if k != "30d" else "", start="", end="")
                   if k != "custom" else href(q, r=k, start=str(span.first), end=str(span.last)))
                  for k, word in SPANS.items()],
        "span_title": f"Over {SPANS[span.kind][0].lower()}{SPANS[span.kind][1:]}"
                      if not custom else f"From {day_text(span.first)} to {day_text(span.last)}",
        "span_text": f"{day_text(span.first)} to {day_text(span.last)}",
        **view(cfg, db, site, now, d, span, unit)})  # fmt: skip


def day_name(d: date, today: date) -> str:
    """ "Today", "Yesterday" or "Wed 3 Dec"."""
    return ("Today" if d == today else "Yesterday" if d == today - timedelta(days=1)
            else f"{d:%a} {day_text(d)}")  # fmt: skip


def view(cfg: Config, db: Connection, site: int, now: datetime, day: date, span: Span,
         unit: Unit = KWH) -> dict[str, Any]:  # fmt: skip
    """Everything the charts need: the day charts from the day and the BAND_DAYS before it
    (for usual), the range charts from the span."""
    zone = ZoneInfo(cfg.tz)
    local = now.astimezone(zone)
    today = local.date()
    first = min(span.first, day - timedelta(days=stats.BAND_DAYS))
    both = stats.merge(*stats.load(cfg.energy_db, zone, now, first, max(span.last, day)))
    hours = stats.hourly(both.house, zone)
    recent = {d: h for d, h in hours.items()
              if day - timedelta(days=stats.BAND_DAYS) <= d < day}  # fmt: skip

    def inside(d: date) -> bool:
        return span.first <= d <= span.last

    house = {at: q for at, q in both.house.items() if inside(at.astimezone(zone).date())}
    lows = stats.nights(house, zone)
    if local.hour < stats.NIGHT[1]:  # tonight counts once it is over
        lows.pop(today, None)
    looks = names(cfg, db, site)
    said_day = day_name(day, today)
    day_hours = hours.get(day, {})
    done = local.hour if day == today else 24
    return {
        "day_name": said_day,
        "day_title": f"{said_day} ({day_text(day)})" if said_day == "Yesterday" else said_day,
        "usual": usual(stats.band(recent, day_hours, done=done), day_hours, said_day, unit),
        "heat": heat(stats.heatmap({d: h for d, h in hours.items() if inside(d)}), unit),
        "device": by_device(both, day, today, looks, unit),
        "share": share(stats.share(stats.plug_kwh({d: k for d, k in both.kwh.items()
                                                   if inside(d)})), looks, unit),  # fmt: skip
        "days": days(both, span.first, span.last, today, unit),
        "floor": floor(stats.floor(lows), unit),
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


def usual(b: stats.Band, today: Mapping[int, float], name: str = "Today", unit: Unit = KWH
          ) -> dict[str, Any]:  # fmt: skip
    """Band, median and the day's line by hour (points at the middle of each hour), in the
    unit per hour; name: the day in words ("Today", "Wed 3 Dec")."""
    s = unit.hourly
    today = {h: s(w) for h, w in today.items()}
    b = stats.Band([None if x is None else (s(x[0]), s(x[1]), s(x[2])) for x in b.hours],
                   b.outside, b.days)  # fmt: skip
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
        said = f"{name} stays inside the usual range{' so far' if name == 'Today' else ''}."
    return {
        "width": 24 * HOUR_W, "band": shaded, "said": said, "top": top,
        "ticks": [(unit.per_hour(t, t == ticks[-1]), y(t, top)) for t in ticks],  # y: % high
        "median": line([(mid[h], x and x[1]) for h, x in enumerate(b.hours)], top),
        "today": line([(mid[h], today.get(h)) for h in range(24)], top),
        "marks": [(mid[h], y(today[h], top), side, hm(h)) for h, side in b.outside],
        "rows": [row(hm(h), today.get(h), b.hours[h], unit) for h in range(24)
                 if h in today or b.hours[h]],
        "days": b.days,
    }  # fmt: skip


def row(at: str, v: float | None, x: tuple[float, float, float] | None, unit: Unit
        ) -> tuple[str, str, str, str]:  # fmt: skip
    """One hour of the numbers table: the day, usual, and the normal range."""
    return (at, cell(v, unit), cell(x and x[1], unit),
            f"{cell(x[0], unit)} to {cell(x[2], unit)}" if x else "–")  # fmt: skip


def cell(v: float | None, unit: Unit) -> str:
    """A table cell for an hourly value: a dash when there is none."""
    return "–" if v is None else f"{v:.0f}" if unit.key == "kwh" else unit.num(v)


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


def heat(grid: list[list[float | None]], unit: Unit = KWH) -> dict[str, Any]:
    """Cells with their shade (0.08 to 1 of the green, low to high) and the busiest and
    quietest hour, in the unit per hour."""
    grid = [[None if w is None else unit.hourly(w) for w in row] for row in grid]
    known = [(w, d, h) for d, row in enumerate(grid) for h, w in enumerate(row) if w is not None]
    if not known:
        return {"cells": [], "said": "No readings yet.", "rows": []}
    lo, hi = min(known)[0], max(known)[0]
    cells = [{"x": h, "y": d, "shade": round(0.08 + 0.92 * (w - lo) / (hi - lo), 2)
              if hi > lo else 0.5,
              "title": f"{WEEKDAYS[d]} {hm(h)}, {unit.per_hour(w, True)} average"}
             for w, d, h in known]  # fmt: skip
    busy, quiet = max(known), min(known)
    said = (
        f"Busiest: {WEEKDAYS[busy[1]]} {hm(busy[2])} ({unit.per_hour(busy[0], True)}). "
        f"Quietest: {WEEKDAYS[quiet[1]]} {hm(quiet[2])} ({unit.per_hour(quiet[0], True)})."
    )
    rows = [(WEEKDAYS[d], [cell(w, unit) for w in row])
            for d, row in enumerate(grid)]  # fmt: skip
    return {"cells": cells, "said": said, "rows": rows}


# 3. Who uses the most


def share(slices: list[stats.Slice], looks: Mapping[str, Mapping[str, str]], unit: Unit = KWH
          ) -> dict[str, Any]:  # fmt: skip
    """Bars as a part of the biggest, with the plug's name, kind colour, % and amount."""
    if not slices:
        return {"bars": [], "said": "No energy counted yet."}
    biggest = slices[0].part
    bars = [{"name": f"{s.others} others" if s.others else
             looks.get(s.plug, {}).get("name", s.plug),
             "look": "" if s.others else looks.get(s.plug, {}).get("look", ""),
             "width": round(100 * s.part / biggest, 1), "pct": round(100 * s.part),
             "v": unit.num(s.kwh * unit.factor)} for s in slices]  # fmt: skip
    n = stats.half(slices)
    said = (f"{bars[0]['name']} alone uses half the energy." if n == 1
            else f"The top {n} plugs use half the energy." if n
            else f"No {stats.TOP} plugs use half the energy: use is spread out.")  # fmt: skip
    return {"bars": bars, "said": said}


# 3b. By device (F5): "which device used most" on the picked day (Today: so far)


def by_device(d: stats.Digest, day: date, today: date, looks: Mapping[str, Mapping[str, str]],
              unit: Unit = KWH) -> dict[str, Any]:  # fmt: skip
    """Each plug's energy on a day, the biggest first, as bars against the biggest, with
    its share of the day."""
    name = day_name(day, today)
    used = sorted(((k, p) for p, k in d.kwh.get(day, {}).items() if k > 0), reverse=True)
    if not used:
        words = name.lower() if day >= today - timedelta(days=1) else name  # "for today"
        return {"bars": [], "said": f"No readings for {words}."}
    total = sum(k for k, _ in used)
    bars = [{"name": looks.get(p, {}).get("name", p), "look": looks.get(p, {}).get("look", ""),
             "width": round(100 * k / used[0][0], 1), "v": unit.num(k * unit.factor),
             "pct": round(100 * k / total)} for k, p in used]  # fmt: skip
    said = f"{bars[0]['name']} used the most: {unit.said(used[0][0] * unit.factor)}."
    if day != today and day not in d.full_days():
        said += " Part day: some readings are missing."
    return {"bars": bars, "said": said}


# 4. Energy per day


def days(d: stats.Digest, first: date, last: date, today: date, unit: Unit = KWH
         ) -> dict[str, Any]:  # fmt: skip
    """A bar for each day from first to last (gaps left empty; today so far, pale); the
    7-day average; the flag line at mean + 2 spreads, drawn once flags can show. Only full
    days count for the stats; a part day (the logger stopped) is drawn light, like today."""
    n = (last - first).days + 1
    totals = {k: sum(p.values()) * unit.factor for k, p in d.kwh.items() if first <= k <= last}
    full = d.full_days() - {today}
    st = stats.per_day({k: v for k, v in totals.items() if k in full})
    line_at = st.mean + 2 * st.spread if st.mean is not None and st.spread is not None else None
    flags_on = st.full >= stats.MIN_DAYS
    shown_line = line_at if flags_on and line_at is not None else 0.0
    top, grid = stats.scale(max([*totals.values(), shown_line]))
    avg = dict(zip([k for k, _ in st.kwh], st.average, strict=True))
    bars = [{"x": (k - first).days * DAY_W + 1, "y": y(v, top), "h": round(H - y(v, top), 1),
             "day": "today so far" if k == today else day_text(k) + (
                 "" if k in full else " (part day)"),
             "v": unit.num(v), "flag": k in st.flagged, "today": k not in full, "avg": avg.get(k)}
            for k, v in sorted(totals.items())]  # fmt: skip
    width = n * DAY_W
    biggest = max([b for b in bars if b["day"] != "today so far"], key=lambda b: b["h"],
                  default=None)  # fmt: skip
    for b in bars:  # value labels: today and the biggest day, as a % of the box
        b["label"] = "today" if b["day"] == "today so far" else (
            "max" if b is biggest else "")  # fmt: skip
        b["left"] = max(8.0, round(100 * (b["x"] + 4) / width, 1))  # clear of the ticks
    if not flags_on:
        said = f"Flags start after {stats.MIN_DAYS} full days. {st.full} so far."
    elif len(st.flagged) == 1:
        k = st.flagged[0]
        said = (f"{day_text(k)} stands out: {unit.said(totals[k])}, "
                f"the mean is {unit.num(st.mean or 0)}.")  # fmt: skip
    elif st.flagged:
        said = f"{len(st.flagged)} days stand out: {', '.join(map(day_text, st.flagged))}."
    else:
        said = "No day stands out."
    dates = [first + timedelta(days=i) for i in range(n)]  # None breaks the line
    return {
        "width": width, "bars": bars, "said": said,
        "ticks": [(unit.num(t), y(t, top)) for t in grid],
        "average": line([(i * DAY_W + DAY_W / 2, avg.get(k)) for i, k in enumerate(dates)], top),
        "flag_y": y(shown_line, top) if shown_line else None,
        "mean": None if st.mean is None else unit.num(st.mean),
        "spread": None if st.spread is None else unit.num(st.spread), "first": day_text(first),
        "last": "today" if last == today else day_text(last),
        "rows": [(b["day"], b["v"], None if b["avg"] is None else unit.num(b["avg"]))
                 for b in bars],
    }  # fmt: skip


# 5. Standby floor


def floor(f: stats.Floor | None, unit: Unit = KWH) -> dict[str, Any]:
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
        "month": unit.num(f.kwh_month * unit.factor),
        "line": line(pts, top), "median_y": y(f.median, top), "rise": f.rise,
        "marks": [(x, y(w, top)) for x, w in lit], "said": said,
        "rows": [(day_text(d), round(w)) for d, w in f.nights],
    }  # fmt: skip

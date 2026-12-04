"""Patterns (Phase 7 S7): the stats behind the desktop Home's charts, from energy.db.

Each plug's mean W per quarter hour is read once (readings.plug_quarters), then folded into a
`Digest`: the house's W per quarter hour (with how many plugs answered) and each plug's kWh
per local day. The past days are kept in memory for the day; today is read each time, so
the page stays fast on the hub. Everything else here is plain maths on those numbers.
"""

import math
import statistics
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from wattsitter import readings

BAND_DAYS = 28  # usual and the heatmap: 4 whole weeks, so each weekday counts 4 times
DAYS = 30  # the share, energy per day and the standby floor
MIN_DAYS = 7  # fewer days than this: no band, no flags, no 7-day average
TOP = 5  # the share names this many plugs, then "N others"
NIGHT = (2, 5)  # the standby floor's window, 02:00 to 05:00 local
RISE_W, RISE_PART = 5.0, 0.10  # a rise: this many W and this part above the earlier nights
HOURS_PER_QUARTER = 0.25
FULL_DAY = 90  # quarter hours of 96: a day with fewer had a gap, so it is not a full day

Quarter = tuple[float, int]  # the house's W in a quarter hour, and how many plugs answered


@dataclass(frozen=True)
class Digest:
    """Quarter hours, folded: house W by quarter (UTC start), kWh by local day and plug, and
    how many quarter hours each local day has readings for."""

    house: dict[datetime, Quarter] = field(default_factory=dict)
    kwh: dict[date, dict[str, float]] = field(default_factory=dict)
    quarters: dict[date, int] = field(default_factory=dict)

    def full_days(self) -> set[date]:
        """The days with readings in at least FULL_DAY quarter hours."""
        return {d for d, n in self.quarters.items() if n >= FULL_DAY}


def digest(rows: Iterable[tuple[str, datetime, float]], zone: ZoneInfo) -> Digest:
    """(plug, quarter start, mean W) rows as house totals and kWh per local day."""
    house: dict[datetime, Quarter] = {}
    kwh: dict[date, dict[str, float]] = {}
    quarters: dict[date, int] = {}
    for plug, at, w in rows:
        total, n = house.get(at, (0.0, 0))
        house[at] = (total + w, n + 1)
        local = at.astimezone(zone).date()
        if n == 0:
            quarters[local] = quarters.get(local, 0) + 1
        day = kwh.setdefault(local, {})
        day[plug] = day.get(plug, 0.0) + w * HOURS_PER_QUARTER / 1000
    return Digest(house, kwh, quarters)


def merge(a: Digest, b: Digest) -> Digest:
    """Two digests of different times as one (the past and today)."""
    kwh = {d: dict(plugs) for d, plugs in a.kwh.items()}
    for d, plugs in b.kwh.items():
        kwh.setdefault(d, {}).update(plugs)
    return Digest({**a.house, **b.house}, kwh, {**a.quarters, **b.quarters})


CACHE: dict[tuple[str, str, date, date, date], Digest] = {}
LOCK = threading.Lock()  # the web runs pages in threads: one read at a time
KEEP = 8  # spans kept for today (Patterns' range control asks for a few)


def load(path: Path, zone: ZoneInfo, now: datetime, first: date | None = None,
         last: date | None = None) -> tuple[Digest, Digest]:  # fmt: skip
    """The days from first to last, as (the whole days before today, today until the last
    whole quarter hour: an open quarter would count as a whole one). By default the DAYS
    days before today, and today. Each span's past is read once a day; today each time,
    and only when the span reaches it."""
    midnight = now.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    day = midnight.date()
    first = first or day - timedelta(days=DAYS)
    last = min(last or day, day)
    if not path.exists():
        return Digest(), Digest()
    start = midnight - timedelta(days=(day - first).days)
    end = midnight - timedelta(days=(day - last).days - 1) if last < day else midnight
    key = (str(path), zone.key, day, first, last)
    whole = midnight + (now - midnight) // readings.QUARTER * readings.QUARTER
    energy = readings.connect(path)
    try:
        with LOCK:
            if (past := CACHE.get(key)) is None:
                for old in [k for k in CACHE if k[2] != day]:  # a new day: the old spans go
                    del CACHE[old]
                while len(CACHE) >= KEEP:  # too many spans: the oldest goes
                    del CACHE[next(iter(CACHE))]
                past = digest(readings.plug_quarters(energy, start=start, end=end), zone)
                CACHE[key] = past
        today = (digest(readings.plug_quarters(energy, start=midnight, end=whole), zone)
                 if last == day else Digest())  # fmt: skip
    finally:
        energy.close()
    return past, today


def percentile(values: Sequence[float], p: float) -> float:
    """The p-th percentile (0 to 100), linear between the two nearest ranks, as a
    spreadsheet's PERCENTILE does. ValueError with no values."""
    if not values:
        raise ValueError("no values")
    s = sorted(values)
    rank = (len(s) - 1) * p / 100
    low = math.floor(rank)
    high = min(low + 1, len(s) - 1)
    return s[low] + (s[high] - s[low]) * (rank - low)


def hourly(house: Mapping[datetime, Quarter], zone: ZoneInfo) -> dict[date, dict[int, float]]:
    """The house's mean W by local day and hour, from the quarter hours it has."""
    sums: dict[date, dict[int, list[float]]] = {}
    for at, (w, _) in house.items():
        local = at.astimezone(zone)
        sums.setdefault(local.date(), {}).setdefault(local.hour, []).append(w)
    return {d: {h: sum(ws) / len(ws) for h, ws in hours.items()} for d, hours in sums.items()}


# 1. Power today vs usual


@dataclass(frozen=True)
class Band:
    """Usual by hour: (10th percentile, median, 90th percentile), None with fewer than
    MIN_DAYS days at that hour; today's finished hours outside it; how many days it knows."""

    hours: list[tuple[float, float, float] | None]
    outside: list[tuple[int, str]]  # (hour, "above" or "below")
    days: int


def band(days: Mapping[date, Mapping[int, float]], today: Mapping[int, float], *, done: int
         ) -> Band:  # fmt: skip
    """The normal band from past days' hours; today's hours before `done` are checked."""
    hours: list[tuple[float, float, float] | None] = []
    for h in range(24):
        ws = [d[h] for d in days.values() if h in d]
        hours.append((percentile(ws, 10), percentile(ws, 50), percentile(ws, 90))
                     if len(ws) >= MIN_DAYS else None)  # fmt: skip
    outside = []
    for h, w in sorted(today.items()):
        if h < done and (b := hours[h]) is not None and not b[0] <= w <= b[2]:
            outside.append((h, "above" if w > b[2] else "below"))
    return Band(hours, outside, len(days))


# 2. When power is used


def heatmap(days: Mapping[date, Mapping[int, float]]) -> list[list[float | None]]:
    """Mean W by weekday (Monday first) and hour; None where no day has that hour."""
    sums: list[list[list[float]]] = [[[] for _ in range(24)] for _ in range(7)]
    for d, hours in days.items():
        for h, w in hours.items():
            sums[d.weekday()][h].append(w)
    return [[sum(ws) / len(ws) if ws else None for ws in row] for row in sums]


# 3. Who uses the most


@dataclass(frozen=True)
class Slice:
    """One plug's part of the energy; `others` > 0 is the rest, that many plugs together."""

    plug: str
    kwh: float
    part: float
    others: int = 0


def plug_kwh(kwh: Mapping[date, Mapping[str, float]]) -> dict[str, float]:
    """Each plug's kWh over all the days given."""
    out: dict[str, float] = {}
    for plugs in kwh.values():
        for plug, k in plugs.items():
            out[plug] = out.get(plug, 0.0) + k
    return out


def share(kwh: Mapping[str, float], top: int = TOP) -> list[Slice]:
    """Each plug's part of the total, most first: the top plugs, then the rest as one
    "others" slice (only when more than one plug is left). Empty with no energy."""
    total = sum(kwh.values())
    if total <= 0:
        return []
    ranked = sorted(kwh.items(), key=lambda pk: (-pk[1], pk[0]))
    named = ranked if len(ranked) <= top + 1 else ranked[:top]
    out = [Slice(plug, k, k / total) for plug, k in named]
    if rest := ranked[len(named) :]:
        k = sum(r for _, r in rest)
        out.append(Slice("", k, k / total, others=len(rest)))
    return out


def half(slices: Sequence[Slice]) -> int:
    """How many of the named top plugs use half the energy together; 0 with none, or when
    half needs the "others" slice too."""
    got = 0.0
    for n, s in enumerate(slices, 1):
        if s.others:
            return 0
        got += s.part
        if got >= 0.5:
            return n
    return 0


# 4. Energy per day


@dataclass(frozen=True)
class Days:
    """kWh per full day (gaps skipped), the 7-day average (of the full days among the 7
    dates ending on that day), the mean and spread (sample standard deviation) and the
    days above mean + 2 spreads (flagged from MIN_DAYS full days on)."""

    kwh: list[tuple[date, float]]
    average: list[float | None]
    mean: float | None
    spread: float | None
    flagged: list[date]
    full: int


def per_day(totals: Mapping[date, float]) -> Days:
    """The days' stats. Pass full days only: today is not over, so it is not here. The
    average starts once the days span 7 dates."""
    kwh = sorted(totals.items())
    values = [k for _, k in kwh]
    first = kwh[0][0] if kwh else None
    average: list[float | None] = []
    for d, _ in kwh:
        week = [k for day, k in kwh if d - timedelta(days=MIN_DAYS - 1) <= day <= d]
        span = first is not None and (d - first).days >= MIN_DAYS - 1
        average.append(sum(week) / len(week) if span else None)
    mean = statistics.fmean(values) if values else None
    spread = statistics.stdev(values) if len(values) >= 2 else None
    flagged = []
    if mean is not None and spread is not None and len(values) >= MIN_DAYS:
        flagged = [d for d, k in kwh if k > mean + 2 * spread]
    return Days(kwh, average, mean, spread, flagged, len(values))


# 5. Standby floor


def nights(house: Mapping[datetime, Quarter], zone: ZoneInfo) -> dict[date, float]:
    """Each night's lowest house W from 02:00 to 05:00 local. Only quarter hours where every
    plug seen that night answered count, and a night needs half its quarter hours."""
    seen: dict[date, list[Quarter]] = {}
    for at, q in house.items():
        local = at.astimezone(zone)
        if NIGHT[0] <= local.hour < NIGHT[1]:
            seen.setdefault(local.date(), []).append(q)
    need = (NIGHT[1] - NIGHT[0]) * 2  # half of 4 quarter hours an hour
    out = {}
    for d, qs in seen.items():
        most = max(n for _, n in qs)
        full = [w for w, n in qs if n == most]
        if len(full) >= need:
            out[d] = min(full)
    return out


@dataclass(frozen=True)
class Floor:
    """The nights' lows, oldest first, their median, and a recent rise in W (None if none)."""

    nights: list[tuple[date, float]]
    median: float
    rise: float | None

    @property
    def kwh_month(self) -> float:
        """What the floor uses in 30 days, running all day."""
        return self.median * 24 * DAYS / 1000


def floor(lows: Mapping[date, float]) -> Floor | None:
    """The standby floor; a rise needs MIN_DAYS earlier nights and each of the last 3 nights
    above their median by RISE_W and RISE_PART. None with no nights."""
    if not lows:
        return None
    ordered = sorted(lows.items())
    values = [w for _, w in ordered]
    rise = None
    if len(values) >= MIN_DAYS + 3:
        base, last = statistics.median(values[:-3]), values[-3:]
        if all(w >= base + max(RISE_W, RISE_PART * base) for w in last):
            rise = statistics.median(last) - base
    return Floor(ordered, statistics.median(values), rise)


# Chart scales


def scale(top: float) -> tuple[float, list[float]]:
    """A nice top for an axis and its 3 grid lines (steps of 1, 2, 2.5 or 5 times a power
    of ten). (1.0, []) when there is nothing to draw."""
    if top <= 0:
        return 1.0, []
    raw = top / 3
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    n = math.ceil(top / step - 1e-9)
    return step * n, [step * k for k in range(1, n + 1)]

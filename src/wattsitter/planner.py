"""The weekly Planner's code half (ADR-010, Phase 5b): what a timer change would have done,
and whether a plan item may reach the owner.

The model chooses and explains; code measures. what_if replays the plug's last 14 days of
real readings twice, minute by minute: as its timers ran, and as they would run after the
change. Minutes the change would switch off save what the plug really drew then; minutes
it would switch on cost about its standby. It also counts the days the device was in use
in the new off time: a change that would have cut real use is never ready to do, only an
option to talk over.
"""

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from sqlite3 import Connection
from typing import NamedTuple
from zoneinfo import ZoneInfo

from wattsitter import learn, readings
from wattsitter.agent_tools import worth
from wattsitter.checks import breaks
from wattsitter.config import Config, Device
from wattsitter.devices.base import DAY_SETS, Timer, day_bits, days_words, describe
from wattsitter.house import Card, runs_always

DAYS = 14  # days of readings a change is replayed on
MINUTES = 24 * 60
DISCUSS_DAYS = 3  # in use in the new off time on 1 to this many days: an option to talk over;
# more: blocked. On 0 days it is ready: the owner can just say Do it
ITEMS = 3  # plan items a week, at most
SMALL = 0.005  # kWh a month: less than this is no saving at all
NOT_NOW = timedelta(days=14)  # a "Not now" keeps the same change away this long (F10: was 30)
DISRUPTION_WH = 100  # one unit of disruption counts as this many Wh a month to the solver
KINDS = ("move_timer", "add_pair", "remove_timer")


@dataclass(frozen=True)
class Change:
    """One change to a plug's timers, as the Planner proposes it.

    move_timer: timer `slot` to `time`, same days and action; `from_time` is its time when
    planned, so a later hand change is never written over. add_pair: off at `off`, on at
    `on`, on `days` (a DAY_SETS name or 7 chars, Sunday first), in free slots the device
    allows. remove_timer: timer
    `slot` is cleared."""

    kind: str
    slot: int | None = None
    time: str | None = None
    off: str | None = None
    on: str | None = None
    days: str | None = None
    from_time: str | None = None

    def __post_init__(self) -> None:
        """One spelling for days, so a Not now matches however they came: a set's name
        when one fits ("0111110" is kept as "weekdays")."""
        named = next((n for n, b in DAY_SETS.items() if b == self.days), None)
        if named:
            object.__setattr__(self, "days", named)

    def to_json(self) -> str:
        return json.dumps({k: v for k, v in asdict(self).items() if v is not None},
                          sort_keys=True)  # fmt: skip

    def apply(self, timers: Sequence[Timer]) -> list[Timer]:
        """The plug's timers after this change. Slot 0 marks a pair's not-yet-chosen slots."""
        if self.kind == "add_pair" and self.off and self.on and (bits := day_bits(self.days or "")):
            return [*timers, Timer(0, True, 0, self.on, 0, bits, True, 1, 1),
                    Timer(0, True, 0, self.off, 0, bits, True, 1, 0)]  # fmt: skip
        out = []
        for t in timers:
            if t.slot == self.slot and self.kind == "move_timer" and self.time:
                t = Timer(t.slot, t.enable, t.mode, self.time, t.window, t.days, t.repeat,
                          t.output, t.action)  # fmt: skip
            if t.slot == self.slot and self.kind == "remove_timer":
                continue
            out.append(t)
        return out


@dataclass(frozen=True)
class WhatIf:
    """What a change would have done over the days replayed, per 30 days."""

    saved_kwh: float  # drawn in the new off time
    added_kwh: float  # standby in the new on time
    used_days: int  # days the device was in use in the new off time
    seen_days: int  # days with readings
    worth: str  # the net saving priced: "0.9 kWh, LKR 40.1, 0.4 kgCO2e"
    watts: float = 0.0  # what it drew on average in the new off time, from the readings
    span: str = ""  # the new off time in words: "from 23:00 to 08:00, every day"

    @property
    def net_kwh(self) -> float:
        return self.saved_kwh - self.added_kwh

    def text(self) -> str:
        if not self.seen_days:
            return "No readings in the last 14 days, so no saving can be worked out."
        use = f"In use in the new off time on {self.used_days} of {self.seen_days} days."
        if abs(self.net_kwh) < SMALL:
            return f"No saving: it uses about the same. {use}"
        verb = "Saves" if self.net_kwh > 0 else "Costs"
        return f"{verb} about {self.worth} a month. {use}"

    def draws(self) -> str:
        """The watts behind the saving, for the owner: "Draws about 18 W from 23:00 to
        08:00, every day. Not in use then on any of the last 14 days." "" with no saving."""
        if not self.seen_days or self.net_kwh < SMALL:
            return ""
        use = (f"In use then on {self.used_days} of {self.seen_days} days." if self.used_days
               else f"Not in use then on any of the last {self.seen_days} days.")  # fmt: skip
        return f"Draws about {watts_words(self.watts)} {self.span or 'in the new off time'}. {use}"


def watts_words(w: float) -> str:
    """ "1.4 W" under 10 W, else whole watts ("18 W"); never "2.0 W"."""
    text = f"{w:.1f}".removesuffix(".0") if w < 10 else f"{w:.0f}"  # noqa: PLR2004
    return f"{text} W"


def relay(timers: Sequence[Timer], day: date) -> list[bool | None]:
    """The relay minute by minute on one local day, as these timers drive it: True on,
    False off, None when no timer has acted yet (the owner's own doing). Each day starts
    as the last timer of the days before left it, looking back a week."""
    state: bool | None = None
    for back in range(7, 0, -1):
        for _, on in _events(timers, day - timedelta(days=back)):
            state = on
    events = dict(_events(timers, day))
    out = []
    for minute in range(MINUTES):
        state = events.get(minute, state)
        out.append(state)
    return out


@dataclass(frozen=True)
class History:
    """One plug's DAYS local days of readings before `end`: read once, then shared by every
    change the Planner weighs on that plug."""

    zone: ZoneInfo
    first: date  # the first day replayed
    last: date  # the day of `end`, not replayed
    watts: dict[date, dict[int, float]]  # day, then minute of the day: watts
    standby: float  # 0.0 when the readings show no levels
    in_use: float  # at or above this, someone was using it


def history(energy: Connection, cfg: Config, device: Device, plug: str, *,
            end: datetime) -> History:  # fmt: skip
    zone = ZoneInfo(cfg.tz)
    last = end.astimezone(zone).date()
    first = last - timedelta(days=DAYS)
    start = datetime.combine(first, datetime.min.time(), zone)
    rows = readings.power(energy, plug=plug, start=start, end=start + timedelta(days=DAYS))
    watts: dict[date, dict[int, float]] = defaultdict(dict)
    for at, w in rows:
        local = at.astimezone(zone)
        watts[local.date()][local.hour * 60 + local.minute] = w
    lv = learn.levels([w for _, w in rows])
    standby = lv.standby if lv else 0.0
    in_use = (standby if lv else device.policy.on_w) + device.policy.use_w
    return History(zone, first, last, dict(watts), standby, in_use)


def what_if(h: History, cfg: Config, timers: Sequence[Timer], change: Change) -> WhatIf:
    """Replay the history's days with and without the change."""
    zone, first, last, watts = h.zone, h.first, h.last, h.watts
    start = datetime.combine(first, datetime.min.time(), zone)
    standby, in_use = h.standby, h.in_use
    after = change.apply(timers)
    saved = added = off_w = 0.0
    off_n = 0  # minutes in the new off time with a reading
    used: set[date] = set()
    first_off: datetime | None = None
    for n in range(DAYS):
        day = first + timedelta(days=n)
        now, new = relay(timers, day), relay(after, day)
        for minute in range(MINUTES):
            was_on = now[minute] is not False  # no timer acting: as the readings show
            will_be = was_on if new[minute] is None else new[minute]
            if was_on and not will_be:
                w = watts.get(day, {}).get(minute, 0.0)
                saved += w / 60
                if minute in watts.get(day, {}):
                    off_w, off_n = off_w + w, off_n + 1
                if w >= in_use:
                    used.add(day)
                if first_off is None:
                    first_off = datetime.combine(day, datetime.min.time(), zone) + timedelta(
                        minutes=minute
                    )
            elif not was_on and will_be:
                added += standby / 60
    seen = sum(1 for d in watts if first <= d < last)
    month = 30 / seen / 1000 if seen else 0.0
    net = (saved - added) * month
    return WhatIf(saved * month, added * month, len(used), seen,
                  worth(cfg, abs(net), first_off or start, digits=2),
                  off_w / off_n if off_n else 0.0, _span(change, timers))  # fmt: skip


def _span(change: Change, timers: Sequence[Timer]) -> str:
    """The new off time in words, from the change: a pair's off to on; a moved off timer
    from its new time to its old; a moved on timer from its old time to its new. "" for a
    removed timer."""
    t = next((t for t in timers if t.slot == change.slot and t.enable), None)
    if change.kind == "add_pair":
        start, end, bits = change.off, change.on, day_bits(change.days or "")
    elif change.kind == "move_timer" and t is not None:
        start, end = (t.time, change.time) if t.action == 1 else (change.time, t.time)
        bits = t.days
    else:
        return ""
    return f"from {start} to {end}, {days_words(bits or '1111111')}"


def check_item(change: Change, *, device: Device, card: Card, timers: Sequence[Timer],
               timers_on: bool, result: WhatIf, refused: Sequence[str]) -> str | None:  # fmt: skip
    """Why a plan item may not reach the owner, or None. Cheap checks first."""
    name = device.name
    if device.access != "write":
        return (f"access: {name} is set to {device.access}. A plan item needs write, set by"
                " the owner in config.toml")  # fmt: skip
    if runs_always(card, device.must_run):
        return f"must run: {name} must always run, so its timers are left alone"
    if change.kind not in KINDS:
        return f"format: a change is one of {', '.join(KINDS)}"
    if why := _shape(change, timers, device):
        return why
    if not timers_on:
        return f"timers: {name}'s plug has its Timers switch off, so no timer fires"
    off = _off_time(change, timers)
    if off and (hard := [r for r in device.rules if r.hard and breaks(off, r)]):
        return f"rule: {hard[0].text}"
    if change.to_json() in refused:
        return f"not now: the owner said Not now to this in the last {NOT_NOW.days} days"
    if result.used_days > DISCUSS_DAYS:
        return (f"used: {name} was in use in the new off time on {result.used_days} of"
                f" {result.seen_days} days")  # fmt: skip
    if result.net_kwh < SMALL:
        return "no saving: it would not use less"
    return None


def ready(result: WhatIf) -> bool:
    """Can the owner just say Do it? Only if it would never have cut real use. Else it is an
    option to talk over in the chat, with no Do it."""
    return result.used_days == 0


def check_plan(changes: Sequence[Change]) -> str | None:
    """Rules for the plan as a whole."""
    if len(changes) > ITEMS:
        return f"format: at most {ITEMS} items a week"
    if len({c.to_json() for c in changes}) < len(changes):
        return "format: the same change twice"
    return None


def _shape(change: Change, timers: Sequence[Timer], device: Device) -> str | None:
    """Is the change well formed for this plug?"""
    by_slot = {t.slot: t for t in timers if t.enable}
    if change.kind in ("move_timer", "remove_timer"):
        t = by_slot.get(change.slot or 0)
        if t is None:
            return f"format: no set timer {change.slot} on this plug"
        if t.mode != 0:
            return "format: only timers set at a clock time can change, not sunrise or sunset"
        if change.kind == "move_timer":
            if not _hhmm(change.time):
                return "format: a time is HH:MM"
            if change.time == t.time:
                return "format: the new time is the same as now"
        return None
    if not (_hhmm(change.off) and _hhmm(change.on)) or not day_bits(change.days or ""):
        return (f"format: a pair needs off and on as HH:MM, and days: {', '.join(DAY_SETS)}"
                " or 7 of 0 and 1, Sunday first")  # fmt: skip
    if change.off == change.on:
        return "format: off and on are the same time"
    free = [s for s in device.slots if s not in by_slot]
    if len(free) < 2:
        return f"slots: {device.name} has no 2 free timer slots it allows"
    return None


def _off_time(change: Change, timers: Sequence[Timer]) -> str | None:
    """The new time the change switches the device off, if it does."""
    if change.kind == "add_pair":
        return change.off
    if change.kind == "move_timer":
        t = next(t for t in timers if t.slot == change.slot and t.enable)
        return change.time if t.action == 0 else None
    return None


def before_after(change: Change, timers: Sequence[Timer]) -> tuple[str, str]:
    """The change in the owner's words: what it is now, and what it will be."""
    by_slot = {t.slot: t for t in timers}
    if change.kind == "add_pair":
        days = days_words(day_bits(change.days or "") or "1111111")
        return "No timer", f"Off at {change.off}, on at {change.on}, {days}"
    t = by_slot[change.slot or 0]
    if change.kind == "remove_timer":
        return describe(t), "No timer"
    moved = Timer(t.slot, t.enable, t.mode, change.time or t.time, t.window, t.days, t.repeat,
                  t.output, t.action)  # fmt: skip
    return describe(t), describe(moved)


def _events(timers: Sequence[Timer], day: date) -> list[tuple[int, bool]]:
    """(minute, switches on?) for each clock timer that acts on this day, in order."""
    sunday_first = (day.weekday() + 1) % 7
    out = []
    for t in timers:
        if not t.enable or t.mode != 0 or t.action not in (0, 1) or not _hhmm(t.time):
            continue
        if t.days[sunday_first] in "0-":
            continue
        h, m = map(int, t.time.split(":"))
        out.append((h * 60 + m, t.action == 1))
    return sorted(out)


def _hhmm(value: str | None) -> bool:
    if not value or len(value) != 5 or value[2] != ":":
        return False
    h, m = value[:2], value[3:]
    return h.isdigit() and m.isdigit() and int(h) < 24 and int(m) < 60


# the week's set of changes, chosen by a solver (ADR-003, 5b4)


@dataclass(frozen=True)
class Candidate:
    """One change code found and priced: a timer change, or an action for the owner."""

    id: str  # "c1", "c2", ...: how the Planner names it
    plug: str
    mac: str
    device: str  # the owner's name for it
    change: Change | None  # None: an action the owner does
    action: str  # the action in the owner's words, or "" for a timer change
    wh: int  # Wh a month it saves, from readings (whole numbers: the solver counts in them)
    cost: int  # disruption: 0 ready, +1 a day it cut real use, +1 a new pair, +2 an action
    spot: str  # what it changes: a timer, a plug's new pair, or the device for an action
    ready: bool
    saving: str  # what_if's words, or the action's
    draws: str = ""  # the watts behind it, in words (WhatIf.draws or Idle.draws)


def choose(cands: Sequence[Candidate], *, gap_wh: int, items: int = ITEMS) -> list[Candidate]:
    """The set that best closes the gap: the least (shortfall + DISRUPTION_WH x disruption),
    then the most saving. So a change that cuts real use once must save 100 Wh more than one
    that does not, and an action for the owner (2 units) at least 200 Wh. One change per
    spot, at most `items`. With no gap (on track), only free changes. CP-SAT runs
    single-threaded, so the same candidates give the same set every time."""
    from ortools.sat.python import cp_model  # noqa: PLC0415 (only the weekly job loads it)

    cands = [c for c in cands if c.wh > 0]
    if not cands:
        return []
    m = cp_model.CpModel()
    x = {c.id: m.new_bool_var(c.id) for c in cands}
    for spot in {c.spot for c in cands}:
        m.add_at_most_one(x[c.id] for c in cands if c.spot == spot)
    m.add(sum(x.values()) <= items)
    saved = sum(c.wh * x[c.id] for c in cands)
    gap = max(gap_wh, 0)
    short = m.new_int_var(0, gap, "short")
    m.add(short >= gap - saved)
    cost = sum(c.cost * x[c.id] for c in cands)
    tie = sum(c.wh for c in cands) + 1  # the saving only breaks ties
    m.minimize((short + DISRUPTION_WH * cost) * tie - saved)
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    solver.parameters.max_time_in_seconds = 10
    got = solver.solve(m)
    if got == cp_model.MODEL_INVALID:  # numbers past what the solver can hold: never silent
        raise ValueError("the savings or the gap are too large to weigh")
    if got not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return []  # pragma: no cover (an empty set is always allowed, so never)
    return [c for c in cands if solver.value(x[c.id])]


def shortfall_wh(chosen: Sequence[Candidate], *, gap_wh: int) -> int:
    return max(gap_wh - sum(c.wh for c in chosen), 0)


class Idle(NamedTuple):
    """A device left idling over the last DAYS days: on, but not in use."""

    wh: int  # Wh a month it drew then
    days: int  # the days it was seen
    draws: str  # the watts behind it, for the owner; "" if it never idled


def idle(energy: Connection, device: Device, plug: str, *, end: datetime) -> Idle:
    """What the plug drew while on but not in use: above off (0.5 W) and below its in-use
    level. One read of the readings gives the saving and its words. draws reads like "Draws
    about 1.4 W while idle, about 19 hours a day." """
    seen, span = _idle(energy, device, plug, end=end)
    if not span:
        return Idle(0, 0, "")
    wh, days = round(sum(seen) / 60 * 30 / span), round(span)
    if not seen:
        return Idle(wh, days, "")
    hours = len(seen) / 60 / span
    often = "under 1 hour" if hours < 1 else f"about {hours:.0f} hour{'s' if hours >= 1.5 else ''}"
    watts = watts_words(sum(seen) / len(seen))
    return Idle(wh, days, f"Draws about {watts} while idle, {often} a day.")


def _idle(energy: Connection, device: Device, plug: str, *, end: datetime
          ) -> tuple[list[float], float]:  # fmt: skip
    """The minute readings it idled at over the last DAYS days, and the days they span."""
    rows = readings.power(energy, plug=plug, start=end - timedelta(days=DAYS), end=end)
    if not rows:
        return [], 0.0
    lv = learn.levels([w for _, w in rows])
    in_use = (lv.standby if lv else device.policy.on_w) + device.policy.use_w
    span = (rows[-1][0] - rows[0][0] + timedelta(minutes=1)) / timedelta(days=1)  # not dates
    return [w for _, w in rows if learn.OFF_W < w < in_use], span

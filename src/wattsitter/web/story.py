"""Home tells the story (F11): am I on track, what Wattsitter saved, and what to do next.

Every saving is an estimate, not measured. A Planner fix saves what the Planner worked out
for it, in Wh a month, from the readings it replayed (plan_items.wh); an undone fix is open
again, so it does not count. A switch off by an agent saves the plug's watts for as long as
it stayed off (off_wh).
"""

import calendar
from datetime import datetime, timedelta
from sqlite3 import Connection
from typing import Any
from zoneinfo import ZoneInfo

from wattsitter import config, goal, readings, store
from wattsitter.config import Config
from wattsitter.web import plan


def gap_line(month: goal.Status) -> str:
    """The goal in one plain line: how far over or under, by the month's last day."""
    y, m = map(int, month.month.split("-"))
    end = f"{calendar.monthrange(y, m)[1]} {calendar.month_abbr[m]}"
    kg = plan.kg_words(abs(month.gap_kg))  # 2 places under 10 kg: never "0.0 kg over"
    if kg == "0.00 kg":
        return f"About on the goal by {end} at this pace."
    if month.gap_kg > 0:
        return f"About {kg} over by {end} at this pace."
    return f"About {kg} under the goal by {end} at this pace."


OFF_CAP = timedelta(hours=8)  # a switch off counts at most this long: about a night
BEFORE = timedelta(minutes=15)  # its watts are the mean of this long before it
SWITCHED_BY = {"question": "housemate", "ask": "assistant"}  # why, as the agent's animal


def did(db: Connection, cfg: Config, site: int, now: datetime) -> dict[str, Any]:
    """What Wattsitter did this month (H3), all estimates: the saving in kg, kWh and LKR as
    tiles, then a tile per agent. The Planner's fixes save what it worked out for each, a
    month, from every week's plan. A switch off by the Housemate or the Assistant saves the
    plug's watts before it, for as long as it stayed off (until switched back on, or now),
    at most OFF_CAP. Your own taps on Devices are yours, so they are not counted."""
    r = config.rates(cfg)
    done = [i for i in store.done_items(db, site_id=site, limit=-1) if i.wh is not None]
    first = now.astimezone(ZoneInfo(cfg.tz)).replace(day=1, hour=0, minute=0, second=0,
                                                     microsecond=0)  # fmt: skip
    offs = [(SWITCHED_BY[why.split(":")[0]], wh) for why, wh in off_wh(db, cfg, site, first, now)
            if why.split(":")[0] in SWITCHED_BY]  # fmt: skip
    planner_kwh = sum(i.wh or 0 for i in done) / 1000
    by = {a: [wh for who, wh in offs if who == a] for a in SWITCHED_BY.values()}
    kwh = planner_kwh + sum(wh for _, wh in offs) / 1000
    w = plan.worth(kwh, r)
    plans = len({i.plan_id for i in done})
    tiles = [{"agent": "planner", "n": len(done),
              "what": "fix" if len(done) == 1 else "fixes", "from": plural(plans, "plan", "plans"),
              "kwh": planner_kwh}] if done else []  # fmt: skip
    tiles += [{"agent": a, "n": len(whs), "from": "", "kwh": sum(whs) / 1000,
               "what": "switch-off" if len(whs) == 1 else "switch-offs"}
              for a, whs in by.items() if whs]  # fmt: skip
    for t in tiles:  # each agent's share, in the saving's lead unit
        share = plan.worth(t.pop("kwh"), r)
        t["share"] = (plan.kg_words(share.kg) if share.kg is not None
                      else plan.kwh_words(share.kwh))  # fmt: skip
    saved = [(plan.kg_words(w.kg).removesuffix(" kg"), "kg CO2e")] if w.kg is not None else []
    saved += [(plan.kwh_words(kwh).removesuffix(" kWh"), "kWh")]
    saved += [(f"{w.lkr:,.0f}", "LKR")] if w.lkr is not None else []
    return {"saved": saved if tiles else [], "who": tiles}


def off_wh(db: Connection, cfg: Config, site: int, since: datetime, now: datetime
           ) -> list[tuple[str, float]]:  # fmt: skip
    """Each switch off since a time with the Wh it saved, as (why, Wh): the plug's mean
    watts in the BEFORE minutes before it, times the hours it stayed off, at most OFF_CAP."""
    offs = store.switch_offs(db, site_id=site, since=since)
    if not offs or not cfg.energy_db.exists():
        return [(why, 0.0) for _, why, _, _ in offs]
    energy = readings.connect(cfg.energy_db)
    try:
        out = []
        for plug, why, at, back in offs:
            got = [w for _, w in readings.power(energy, plug=plug, start=at - BEFORE, end=at)]
            off = min(back or now, at + OFF_CAP) - at
            out.append((why, (sum(got) / len(got) if got else 0.0) * off / timedelta(hours=1)))
        return out
    finally:
        energy.close()


def plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def next_step(db: Connection, cfg: Config, site: int, key: str,
              month: goal.Status | None) -> dict[str, Any] | None:  # fmt: skip
    """The open fix that saves the most, with its buttons (one you can do first, before one
    to talk over); how many more; and, when the month is over the goal, how much of the gap
    all the open fixes close."""
    latest = store.latest_plan(db, site_id=site)
    found = store.plan_items(db, plan_id=latest[0]) if latest else []
    items = [i for i in found if i.status == "open"]
    if not items:
        return None
    r = config.rates(cfg)
    looks = plan.looks_of(cfg, db, site)
    cards = [plan.fix_card(i, looks, key, r) for i in items]
    card = max(cards, key=lambda c: (c["primary"] is not None, c["kwh"] or 0))
    closes = ""
    if month and month.gap_kg > 0 and r.kg is not None:
        kg = sum(i.wh or 0 for i in items) / 1000 * r.kg
        gap = plan.kg_words(month.gap_kg)
        one = len(items) == 1
        who = "This fix" if one else f"All {len(items)} open fixes"
        if kg <= 0:
            closes = f"{who} {'does' if one else 'do'} not close any of the {gap} gap."
        elif kg < month.gap_kg:
            closes = f"{who} close{'s' if one else ''} {plan.kg_words(kg)} of the {gap} gap."
    return {**card, "more": len(items) - 1, "closes": closes}

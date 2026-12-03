"""Home tells the story (F11): am I on track, what Wattsitter did, and what to do next.

The saving is an estimate: each fix you did saves what the Planner worked out for it, in Wh
a month, from the readings it replayed (plan_items.wh). It is not measured. An undone fix is
open again, so it does not count.
"""

import calendar
from datetime import datetime
from sqlite3 import Connection
from typing import Any
from zoneinfo import ZoneInfo

from wattsitter import config, goal, store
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


def did(db: Connection, cfg: Config, site: int, now: datetime) -> dict[str, Any]:
    """What Wattsitter did: the fixes in place and what they save a month (an estimate),
    then this month's AI runs and questions."""
    r = config.rates(cfg)
    done = [i for i in store.done_items(db, site_id=site, limit=-1) if i.wh is not None]
    kwh = sum(i.wh or 0 for i in done) / 1000
    first = now.astimezone(ZoneInfo(cfg.tz)).replace(day=1, hour=0, minute=0, second=0,
                                                     microsecond=0)  # fmt: skip
    runs = {c[1] for c in store.llm_calls(db, site_id=site, since=first)}
    asked = store.count_questions(db, site_id=site, start=first, end=now)
    w = plan.worth(kwh, r)
    big = plan.kg_words(w.kg) if w.kg is not None else plan.kwh_words(kwh)
    rest = [plan.kwh_words(kwh)] if w.kg is not None else []
    rest += [plan.lkr_words(w.lkr)] if w.lkr is not None else []
    return {"fixes": len(done), "big": big, "rest": " · ".join(rest), "runs": len(runs),
            "asked": asked}  # fmt: skip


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

"""The Plan tab (5b5, Minimal look S4): the week's plan, with Do it, Done and Not now.

Do it sends a timer change through the Actuator, with all its checks; Done marks an action
the owner does by hand; Not now keeps a change away for 14 days, or until the owner allows
it again from Paused (F10). An item that cut real use
is only to talk over: Not now, but no Do it. A timer change can be put back for a day.
Every form carries a token signed with the secret, and answers with a redirect, so a reload
cannot send it again. The message the redirect carries is signed too, so a link from
anywhere else cannot put its own words on the page.
"""

import json
import math
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from sqlite3 import Connection
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from wattsitter import actuator, config, goal, jobs, notify, planner, store
from wattsitter.config import Config
from wattsitter.web import home
from wattsitter.web.deps import (
    Cfg,
    Connect,
    Db,
    Now,
    Secret,
    Shell,
    Tok,
    came_from,
    pages,
    toast,
    toast_url,
)
from wattsitter.web.login import Owner

router = APIRouter(dependencies=[Owner])
DOES = ("do", "done", "not_now")
SAID = {"done": "Marked done.",
        "not_now": f"Not now: it will not come back for {planner.NOT_NOW.days} days."
                   " Paused lists it.",
        "allow": "Allowed again: the next plan may suggest it."}  # fmt: skip
SENDING = threading.Lock()  # one Do it at a time: a double tap must not send a change twice
SENDS = ("move_timer", "add_pair")  # the changes Do it can send


def month_status(db: Connection, cfg: Config, site: int, now: datetime) -> goal.Status | None:
    """The month against the goal as the daily job last saw it; None if there is no goal,
    or the status is last month's or for an old goal."""
    month = jobs.goal_status(db, site_id=site) if cfg.goal else None
    if (month is None or cfg.goal is None
            or month.month != f"{now.astimezone(ZoneInfo(cfg.tz)):%Y-%m}"
            or month.goal_kg != cfg.goal.month_kg):  # fmt: skip
        return None
    return month


@router.get("/plan", response_class=HTMLResponse, dependencies=[Shell])
def plan_page(request: Request, cfg: Cfg, key: Secret, now: Now, data: Db, said: str = "",
              sig: str = "") -> HTMLResponse:  # fmt: skip
    """The newest plan (Minimal, S4): the month against the goal in kWh, LKR and kg, each
    open fix with its saving, the watts behind it and its buttons, then what was done."""
    db, site = data
    zone = ZoneInfo(cfg.tz)
    r = config.rates(cfg)
    looks = looks_of(cfg, db, site)
    latest = store.latest_plan(db, site_id=site)
    items = store.plan_items(db, plan_id=latest[0]) if latest else []
    fixes = [fix_card(i, looks, key, r) for i in items if i.status == "open"]
    undo = {wid: {"name": config.device(cfg, plug).name, "what": _what(detail),
                  "until": f"{(at + actuator.UNDO_FOR).astimezone(zone):%a %d %b %H:%M}",
                  "url": f"/plan/undo/{wid}", "tok": notify.token(key, "plan_undo", wid),
                  "item": _item_of(detail)}
            for wid, plug, detail, at in _undoable(db, site, now)}  # fmt: skip
    by_item = {u["item"]: wid for wid, u in undo.items() if u["item"] is not None}
    # every done fix, from every plan: Home's saving counts them all
    earlier = [{**fix_card(i, looks, key, r), "undo": undo.pop(by_item[i.id], None)
                if i.id in by_item else None,  # the fix and its undo are one row
                "when": f"Done {datetime.fromisoformat(i.decided).astimezone(zone):%d %b}"}
               for i in store.done_items(db, site_id=site, limit=-1)]  # fmt: skip
    paused = [{**fix_card(i, looks, key, r), "allow": {"url": f"/plan/{i.id}/allow",
               "tok": notify.token(key, "plan", i.id, "allow")},
               "until": f"{_until(i.decided).astimezone(zone):%d %b}"}
              for i in store.paused_items(db, site_id=site,
                                          since=now - planner.NOT_NOW)]  # fmt: skip
    status = month_status(db, cfg, site, now)
    # the biggest saving first; each says how much of the month's gap it closes
    fixes.sort(key=lambda f: -(f["kwh"] if f["kwh"] is not None else -math.inf))
    for f in fixes:
        f["gap"] = gap_share(f["kg"], status)
    month = status if latest and r.kg is not None else None
    made = ""
    if latest:
        at = datetime.fromisoformat(latest[3]).astimezone(zone)
        made = f"{at:%A %H:%M}" if now - at < timedelta(days=7) else f"{at:%d %b %H:%M}"
    return pages.TemplateResponse(request, "plan.html", {
        "title": "Plan", "page": "plan", "plan": latest, "made": made,
        "summary": latest[2] if latest else "",
        "goal": home.goal_view(status) if status else None,
        "past": [past_row(p, db, zone) for p in store.plans(db, site_id=site)[1:]],
        "fixes": fixes, "earlier": earlier, "undo": list(undo.values()),
        "paused": paused, "said": toast(said, sig, key),
        "month": _month(month, fixes, r) if month else None})  # fmt: skip


# numbers: every LKR and kg is kWh x one rate from config.toml, so the rows always add up


@dataclass(frozen=True)
class Worth:
    """kWh with its LKR and kg CO2e at the config rates; None where a rate is not set."""

    kwh: float
    lkr: float | None
    kg: float | None


def worth(kwh: float, r: config.Rates) -> Worth:
    return Worth(kwh, kwh * r.lkr if r.lkr is not None else None,
                 kwh * r.kg if r.kg is not None else None)  # fmt: skip


def month_table(as_is_kwh: float, saves_kwh: list[float], r: config.Rates
                ) -> dict[str, Worth]:  # fmt: skip
    """The month as is, with all the fixes, and what they save: You save is the fixes' sum,
    With all is As is less it, in every row."""
    save = sum(saves_kwh)
    return {"as_is": worth(as_is_kwh, r), "with_all": worth(as_is_kwh - save, r),
            "save": worth(save, r)}  # fmt: skip


def scale(values: list[float]) -> tuple[float, float]:
    """Where the bars start and end. They start at a round number at or under 85% of the
    smallest value (half steps of the biggest value's power of ten), so small differences
    show; the biggest value fills 90% of the bar."""
    low_v, high = min(values), max(values)
    step = 10 ** math.floor(math.log10(high)) / 2 if high > 0 else 1.0
    low = max(math.floor(0.85 * low_v / step) * step, 0.0)
    return low, (low + (high - low) / 0.9 if high > low else low + step)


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


# Who acts on a to-do card, as its tag: Wattsitter sends it, the owner does it, or a talk first
TAGS: dict[str, dict[str, str] | None] = {
    "do": {"kind": "auto", "icon": "clock", "text": "Wattsitter sets it"},
    "done": {"kind": "hand", "icon": "check", "text": "You do this"},
    "talk": {"kind": "talk", "icon": "ask", "text": "Talk first"}, "": None}  # fmt: skip


def saves_words(kwh: float | None, w: Worth) -> str:
    """A to-do card's saving in words: "Saves 0.15 kg", or "Costs ..." for one that adds."""
    if kwh is None:
        return ""
    amount = kg_words(abs(w.kg)) if w.kg is not None else kwh_words(abs(kwh))
    return f"{'Saves' if kwh >= 0 else 'Costs'} {amount}"


def saves_small(kwh: float | None, w: Worth) -> str:
    """The rest of a to-do card's saving, no signs: "0.36 kWh · LKR 37"."""
    if kwh is None:
        return ""
    small = [kwh_words(abs(kwh))] if w.kg is not None else []
    small += [lkr_words(abs(w.lkr))] if w.lkr is not None else []
    return " · ".join(small)


def gap_share(kg: float | None, status: goal.Status | None) -> str:
    """How far one fix gets the month to its goal: "Closes 15% of the gap"."""
    if kg is None or kg <= 0 or status is None or status.gap_kg <= 0:
        return ""
    share = kg / status.gap_kg
    if share >= 1:
        return "Closes the whole gap"
    return f"Closes {max(round(share * 100), 1)}% of the gap"


def _month(month: goal.Status, fixes: list[dict[str, Any]], r: config.Rates) -> dict[str, Any]:
    """The month card. Only fixes with a number count in With all N (With the fix for one)."""
    saves = [f["kwh"] for f in fixes if f["kwh"] is not None]
    t = month_table(month.projected_kwh, saves, r)
    n = len(saves)
    both = "With the fix" if n == 1 else f"With all {n}"
    bars = [("As is", t["as_is"].kg or 0.0, "as-is")]
    bars += [(both, t["with_all"].kg or 0.0, "with-all")] if n else []
    kgs = [kg for _, kg, _ in bars]
    low, top = scale([*kgs, month.goal_kg])

    def at(v: float) -> float:
        return round(min(max((v - low) / (top - low) * 100, 0.0), 100.0), 1)

    cols = [("As is", t["as_is"]), *([(both, t["with_all"]),
                                      ("You save", t["save"])] if n else [])]  # fmt: skip
    rows = [("Energy", [kwh_words(c.kwh) for _, c in cols])]
    if r.lkr is not None:
        rows.append(("Cost", [lkr_words(c.lkr or 0.0) for _, c in cols]))
    rows.append(("CO2e", [kg_words(c.kg or 0.0) for _, c in cols]))
    rates = [f"LKR {r.lkr:.0f}/kWh"] if r.lkr is not None else []
    rates.append(f"{r.kg or 0.0:.2f} kg CO2e/kWh")
    label = (f"{goal.month_name(month.month)} in kg CO2e: heading to {kgs[0]:.1f}"
             + (f", {kgs[1]:.1f} {both.lower()}" if n else "")
             + f", goal {num(month.goal_kg)}. The scale starts at {num(low)}.")  # fmt: skip
    # P1: the goal bar above says where the month heads; bars here only to compare a plan
    return {"bars": [(c, kg, at(kg), cls) for c, kg, cls in bars] if n else [],
            "goal": num(month.goal_kg), "mark": at(month.goal_kg), "label": label,
            "heads": [c for c, _ in cols], "rows": rows, "low": num(low),
            "rates": " · ".join(rates),
            "no_price": r.lkr is None}  # fmt: skip


def looks_of(cfg: Config, db: Connection, site: int) -> dict[str, dict[str, str]]:
    """Each plug's look (name, kind colour, icon) by its MAC."""
    return {mac: home.look(cfg, plug, store.load_card(db, mac=mac))
            for plug, mac in store.plug_macs(db, site_id=site).items()}  # fmt: skip


def fix_card(i: store.PlanItem, looks: dict[str, dict[str, str]], key: str,
         r: config.Rates) -> dict[str, Any]:  # fmt: skip
    """One item as a card: its look, what changes, the saving and its buttons."""
    change = json.loads(i.change)
    kind = change.get("kind")
    kwh = i.wh / 1000 if i.wh is not None else None
    w = worth(kwh, r) if kwh is not None else Worth(0.0, None, None)
    big, small = saving_parts(kwh, r)
    move = None
    if kind == "move_timer" and change.get("from_time"):
        move = {"on": not i.was.lower().startswith("off"), "old": change["from_time"],
                "new": change.get("time", "")}  # fmt: skip
    primary = (("do", "Do it") if i.ready and kind in SENDS
               else ("done", "Done it") if kind == "action" else None)  # fmt: skip
    talk = not i.ready and kind != "action"
    buttons = {
        does: {
            "label": label,
            "url": f"/plan/{i.id}/{does}",
            "tok": notify.token(key, "plan", i.id, does),
        }
        for does, label in ([primary] if primary else []) + [("not_now", "Not now")]
    }
    return {"id": i.id, **looks.get(i.plug_mac, {"name": "?", "look": "", "icon": "plug"}),
            "what": change.get("do", "") if kind == "action" else i.becomes, "move": move,
            "kwh": kwh, "lkr": w.lkr, "big": big, "small": small,
            "lkr_words": lkr_words(abs(w.lkr)) if w.lkr is not None else "",
            "saves": saves_words(kwh, w), "saves_small": saves_small(kwh, w),
            "tag": TAGS["talk" if talk else "do" if primary and primary[0] == "do"
                        else "done" if primary else ""],
            "kg": w.kg, "gap": "",
            "line": i.draws or i.why, "why": i.why if i.draws else "", "talk": talk,
            "primary": buttons.get(primary[0]) if primary else None,
            "not_now": buttons["not_now"]}  # fmt: skip


# an old plan's item, in words; a newer plan expires the open ones
PAST = {"done": "Done", "not_now": "Not now", "failed": "Did not work",
        "expired": "Not answered", "open": "Open"}  # fmt: skip


def past_row(p: tuple[int, str, str, str], db: Connection, zone: ZoneInfo) -> dict[str, Any]:
    """One older plan in the list (P2): its week, when it was made, and how it went."""
    items = store.plan_items(db, plan_id=p[0])
    done = sum(i.status == "done" for i in items)
    count = f"{len(items)} change{'s' * (len(items) != 1)}" if items else "No changes"
    return {"id": p[0], "week": f"Week of {datetime.fromisoformat(p[1]):%d %b}",
            "made": f"{datetime.fromisoformat(p[3]).astimezone(zone):%a %d %b}",
            "how": f"{count} · {done} done" if items else count}  # fmt: skip


@router.get("/plan/past/{plan_id}", response_class=HTMLResponse, dependencies=[Shell])
def past_page(request: Request, plan_id: int, cfg: Cfg, key: Secret, data: Db
              ) -> HTMLResponse:  # fmt: skip
    """An older plan (P2), to read: what the Planner said then, and what came of each item."""
    db, site = data
    found = [p for p in store.plans(db, site_id=site) if p[0] == plan_id]
    if not found:
        raise HTTPException(404, "No such plan")
    zone = ZoneInfo(cfg.tz)
    looks, r = looks_of(cfg, db, site), config.rates(cfg)
    items = [{**fix_card(i, looks, key, r), "status": i.status, "said": PAST[i.status]
              + (f" {datetime.fromisoformat(i.decided).astimezone(zone):%d %b}"
                 if i.status == "done" else "")}
             for i in store.plan_items(db, plan_id=plan_id)]  # fmt: skip
    row = past_row(found[0], db, zone)
    done = [i for i in store.plan_items(db, plan_id=plan_id) if i.status == "done"]
    kwh = sum(i.wh or 0 for i in done) / 1000
    w = worth(kwh, r)
    row |= {"n": len(items), "done": len(done),
            "saved": kg_words(w.kg) if w.kg is not None else kwh_words(kwh),
            "lkr": lkr_words(w.lkr) if w.lkr is not None else ""}  # fmt: skip
    return pages.TemplateResponse(request, "plan_past.html", {
        "title": f"Plan, {row['week'].lower()}", "page": "plan", "row": row,
        "summary": found[0][2], "items": items})  # fmt: skip


@router.post("/plan/undo/{write_id}")  # before /plan/{item_id}/{does}: that would match it
def undo(request: Request, write_id: int, tok: Tok, cfg: Cfg, key: Secret, now: Now,
         data: Db, connect: Connect) -> RedirectResponse:  # fmt: skip
    """Put a plug's timers back as they were before a change, for a day after it."""
    if not notify.valid(key, tok, "plan_undo", write_id):
        raise HTTPException(403, "Not a form from this hub")
    db, site = data
    with SENDING:
        found = {wid: (plug, detail) for wid, plug, detail, _ in _undoable(db, site, now)}
        if write_id not in found:
            raise HTTPException(409, "It was changed again since, or it is over a day old.")
        plug, detail = found[write_id]
        text = actuator.put_back(db, cfg, site_id=site, plug=plug, write_id=write_id,
                                 old=detail["old"], new=detail.get("new"), now=now,
                                 connect=connect)  # fmt: skip
        if text.startswith("Done") and (item := _item_of(detail)) is not None:
            store.reopen_item(db, site_id=site, item_id=item)  # undone: to do again
    return _back(request, text, key)


def _item_of(detail: dict[str, str]) -> int | None:
    """The plan item a timer change was for, from its audit why ("plan:12 ...")."""
    m = re.match(r"plan:(\d+)\b", detail.get("why", ""))
    return int(m[1]) if m else None


def _until(decided: str) -> datetime:
    """When a Not now said then stops keeping its change away."""
    return datetime.fromisoformat(decided) + planner.NOT_NOW


@router.post("/plan/{item_id}/allow")  # before /plan/{item_id}/{does}: that would match it
def allow(request: Request, item_id: int, tok: Tok, key: Secret, now: Now, data: Db
          ) -> RedirectResponse:  # fmt: skip
    """Allow again (F10): take back a Not now, so the next plan may suggest the change."""
    if not notify.valid(key, tok, "plan", item_id, "allow"):
        raise HTTPException(403, "Not a form from this hub")
    db, site = data
    with SENDING:
        item = store.plan_item(db, site_id=site, item_id=item_id)
        if item is None:
            raise HTTPException(404, "No such plan item")
        paused = {i.id for i in store.paused_items(db, site_id=site, since=now - planner.NOT_NOW)}
        if item_id not in paused:
            return _back(request, "Nothing changed: this item is not paused.", key)
        store.allow_again(db, site_id=site, item_id=item_id, now=now)
    return _back(request, SAID["allow"], key)


@router.post("/plan/{item_id}/{does}")
def decide(request: Request, item_id: int, does: str, tok: Tok, cfg: Cfg, key: Secret,
           now: Now, data: Db, connect: Connect) -> RedirectResponse:  # fmt: skip
    """Do it, Done or Not now on one item. An item already closed is left as it is. Only a
    change that went through closes it: one recorded in shadow mode, refused or failed
    stays open, to do for real later."""
    if does not in DOES or not notify.valid(key, tok, "plan", item_id, does):
        raise HTTPException(403, "Not a form from this hub")
    db, site = data
    with SENDING:  # read the status and act on it as one step
        item = store.plan_item(db, site_id=site, item_id=item_id)
        if item is None:
            raise HTTPException(404, "No such plan item")
        if item.status != "open":
            status = item.status.replace("_", " ")
            return _back(request, f"Nothing changed: this item is {status} already.", key)
        change = json.loads(item.change)
        action = change.get("kind") == "action"
        if does == "do" and (action or not item.ready):
            raise HTTPException(409, "Only a ready timer change can be done from here.")
        if does == "done" and not action:
            raise HTTPException(409, "Done is for an action you do by hand; use Do it.")
        if does != "do":
            store.decide_item(db, item_id=item_id, status=does, now=now)
            return _back(request, SAID[does], key)
        plug = next((p for p, m in store.plug_macs(db, site_id=site).items()
                     if m == item.plug_mac), None)  # fmt: skip
        if plug is None or plug not in cfg.plugs:
            return _back(request, "Not sent: that plug is not in config.toml any more.", key)
        text = send(db, cfg, site, plug, planner.Change(**change), f"plan:{item_id}", now,
                     connect)  # fmt: skip
        if text.startswith("Done"):
            store.decide_item(db, item_id=item_id, status="done", now=now)
    return _back(request, text, key)


def send(db: Connection, cfg: Config, site: int, plug: str, c: planner.Change, why: str,
          now: datetime, connect: Connect) -> str:  # fmt: skip
    if c.kind == "move_timer" and c.slot is not None and c.time:
        return actuator.move_timer(db, cfg, site_id=site, plug=plug, slot=c.slot, time=c.time,
                                   why=why, now=now, was=c.from_time, connect=connect)  # fmt: skip
    if c.kind == "add_pair" and c.off and c.on and c.days:
        return actuator.set_timer(db, cfg, site_id=site, plug=plug, off=c.off, on=c.on,
                                  days=c.days, why=why, now=now, connect=connect)  # fmt: skip
    raise HTTPException(409, "This change cannot be sent from here yet.")


def _undoable(db: Connection, site: int, now: datetime
              ) -> list[tuple[int, str, dict[str, str], datetime]]:  # fmt: skip
    """Timer changes from the last day that can be put back (those that kept the old
    timers), with when each was made."""
    rows = store.timer_undoable(db, site_id=site, since=now - actuator.UNDO_FOR)
    return [row for row in rows if row[2].get("old")]


def _what(detail: dict[str, str]) -> str:
    if detail.get("does") == "move_timer":
        return f"timer {detail.get('slot')} moved to {detail.get('time')}"
    return f"off at {detail.get('off')}, on at {detail.get('on')}"


def _back(request: Request, said: str, key: str) -> RedirectResponse:
    """Back to the page with a toast: Home when the tap came from Home's Next step, else
    Plan. A background tap redraws that page in place."""
    page = "/" if came_from(request) == "/" else "/plan"
    return RedirectResponse(toast_url(page, said, key), status_code=303)

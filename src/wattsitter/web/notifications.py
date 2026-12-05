"""Notifications (UI v2 S6b): every notice, Today and Earlier, newest first.

A row is unread until the owner opens it (here or from its phone push), answers it, or taps
Mark all read; opening the list reads nothing. The bell counts the same unread rows. Each row
opens through its read link, GET /n/{ids}/{tok}: signed with the secret, so it needs no login
(it only marks read), and the page it then opens asks for the login as usual.
"""

from datetime import datetime
from sqlite3 import Connection
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from wattsitter import jobs, notify, prefs, store
from wattsitter.store import Notice
from wattsitter.web import home, login
from wattsitter.web.deps import Cfg, Db, Now, Secret, Shell, Tok, pages

router = APIRouter()
SHOW = {"all": "All", "ask": "Needs you", "alert": "Alerts", "plan": "Plan"}  # the filters
SHOW_AGENT = {"ask": "housemate", "alert": "hub", "plan": "planner"}  # NO2: each chip's animal


@router.get("/notifications", response_class=HTMLResponse, dependencies=[login.Owner, Shell])
def notifications(request: Request, cfg: Cfg, key: Secret, now: Now, data: Db,
                  show: str = "all") -> HTMLResponse:  # fmt: skip
    db, site = data
    show = show if show in SHOW else "all"
    zone, devices = ZoneInfo(cfg.tz), home.looks(cfg, db, site)
    notes_push = bool(cfg.owner) and prefs.push_on(db, site_id=site, kind="note")
    found = store.notices(db, site_id=site, now=now, kind=None if show == "all" else show)
    today = now.astimezone(zone).date()
    items = [row(db, n, devices, key, now, zone, notes_push) for n in found]
    return pages.TemplateResponse(request, "notifications.html", {
        "title": "Notifications", "page": "notifications", "filters": SHOW, "show": show,
        "chip_agent": SHOW_AGENT,
        "today": [i for n, i in zip(found, items, strict=True)
                  if n.at.astimezone(zone).date() == today],
        "earlier": [i for n, i in zip(found, items, strict=True)
                    if n.at.astimezone(zone).date() != today],
        "unread": request.state.bell, "tok": notify.token(key, "notices")})  # fmt: skip


def row(db: Connection, n: Notice, devices: dict[str, dict[str, str]], key: str, now: datetime,
        zone: ZoneInfo, notes_push: bool) -> dict[str, Any]:  # fmt: skip
    """One notice as a row: its device look (or none, for the whole home), title, short line,
    time, where it went, and an open question's choices."""
    device = devices.get(n.mac or "", {})
    item = {**device, "id": n.id, "kind": n.kind, "agent": n.agent, "unread": n.read is None,
            "title": n.title or device.get("name", "Home"), "text": n.text,
            "at": home.since(n.at, now, zone), "via": via(n, notes_push),
            "href": notify.read_url("", key, [n.id]), "choices": [], "picked": ""}  # fmt: skip
    if n.kind == "ask":
        q = store.get_question(db, question_id=int(n.ref.partition(":")[2]))
        if q and q.status == "open":
            item["choices"] = home.question(q, devices, key, zone)["choices"]
        elif q and q.answer:
            item["picked"] = f"You picked {q.decision.choices[q.answer - 1].label}."
        elif q and q.status == "expired" and n.phone != "sent":  # NO4: closed before it went
            item["via"] = ("closed", "")
            item["picked"] = closed(db, n)
    return item


def via(n: Notice, notes_push: bool) -> tuple[str, str]:
    """Where it went, as an icon and the words a screen reader hears (NO3): the phone and the
    app, the app only, or the evening summary still to come (its time shows).
    notes_push: a phone is set up and Notes is on."""
    if n.phone == "sent":
        return "phone", "sent to phone and app"
    if n.kind == "note" and n.phone == "" and notes_push:
        return "later", f"to phone at {jobs.SUMMARY_AT:%H:%M}"
    return "app", "in app only"


def closed(db: Connection, n: Notice) -> str:
    """Why a question closed before it reached the phone: its device was off by morning,
    else it grew too old to ask."""
    if store.audited(db, action="off_by_morning", ref=n.ref):
        return "Closed: off by morning, nothing to ask."
    return "Closed: too old to ask."


@router.post("/notifications/read", dependencies=[login.Owner])
def read_all(tok: Tok, key: Secret, now: Now, data: Db) -> RedirectResponse:
    """Mark all read."""
    if not notify.valid(key, tok, "notices"):
        raise HTTPException(403, "Not a form from this hub")
    db, site = data
    store.read_notices(db, site_id=site, now=now)
    return RedirectResponse("/notifications", status_code=303)


@router.get("/n/{ids}/{tok}")
def opened(ids: str, tok: str, key: Secret, now: Now, data: Db) -> RedirectResponse:
    """A notice opened, here or from its phone push: mark it read, then show it. Several
    (the night's questions), or a question, open the list, where they can be answered."""
    if not notify.valid(key, tok, "read", ids):
        raise HTTPException(403, "Not a link from this hub")
    numbers = ids.split(",")
    if not all(x.isdigit() for x in numbers) or len(numbers) > notify.READ_MAX:
        raise HTTPException(404, "No such notice")
    db, site = data
    found = store.notices_by_id(db, site_id=site, ids=[int(x) for x in numbers])
    if not found:
        raise HTTPException(404, "No such notice")
    store.read_notices(db, site_id=site, now=now, ids=[n.id for n in found])
    one = found[0] if len(found) == 1 and found[0].kind != "ask" else None
    return RedirectResponse(one.link if one and one.link else "/notifications", status_code=303)

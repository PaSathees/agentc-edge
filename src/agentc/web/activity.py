"""Activity and Notifications as simple lists (S3b-1), so the tab and the bell lead
somewhere. The full Activity page comes in S3b-4, the full Notifications page in S6b."""

from sqlite3 import Connection
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from agentc import store
from agentc.config import Config
from agentc.web import home, login
from agentc.web.deps import SEEN, Cfg, Db, Now, Shell, pages, unread

router = APIRouter()


@router.get("/activity", response_class=HTMLResponse, dependencies=[login.Owner, Shell])
def activity(request: Request, cfg: Cfg, now: Now, data: Db) -> HTMLResponse:
    """Every note of the last day, newest first, with the agent that wrote it."""
    db, site = data
    notes = home.note_rows(db, _devices(cfg, db, site), site, now, ZoneInfo(cfg.tz))
    return pages.TemplateResponse(
        request, "activity.html", {"title": "Activity", "page": "activity", "notes": notes}
    )


@router.get("/notifications", response_class=HTMLResponse, dependencies=[login.Owner, Shell])
def notifications(request: Request, cfg: Cfg, now: Now, data: Db) -> HTMLResponse:
    """The questions that wait for the owner and the last day's notes; opening this page
    marks the notes as seen, so the bell counts only what comes after."""
    db, site = data
    zone, devices = ZoneInfo(cfg.tz), _devices(cfg, db, site)
    waiting = [q for q in store.questions(db, site_id=site, status="open") if q.send_at <= now]
    store.set_setting(db, site_id=site, key=SEEN, value=now.isoformat())
    request.state.bell = unread(db, site, now)  # seen now: the bell shows only what waits
    return pages.TemplateResponse(request, "notifications.html", {
        "title": "Notifications", "page": "notifications",
        "questions": [{**devices.get(q.plug_mac, home.SITE), "text": q.decision.text,
                       "at": home.hm(q.send_at, zone)} for q in waiting],
        "notes": home.note_rows(db, devices, site, now, zone)})  # fmt: skip


def _devices(cfg: Config, db: Connection, site: int) -> dict[str, dict[str, str]]:
    """Each plug's look by its mac: name, kind colour and icon."""
    macs = store.plug_macs(db, site_id=site)
    return {mac: home.look(cfg, plug, store.load_card(db, mac=mac)) for plug, mac in macs.items()}

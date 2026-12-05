"""What every page needs, as FastAPI dependencies: the config, the secret, app.db for one
request, the clock and the model. Tests swap them with `app.dependency_overrides`."""

import hashlib
import os
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from sqlite3 import Connection
from typing import Annotated, Literal
from urllib.parse import quote, urlparse

import anthropic
from fastapi import Depends, Form, HTTPException, Request
from fastapi.templating import Jinja2Templates

from wattsitter import config, house, limits, llm, notify, prefs, store
from wattsitter.config import Config
from wattsitter.devices.base import Plug, days_words
from wattsitter.devices.tasmota import TasmotaPlug
from wattsitter.llm import StepSend
from wattsitter.notify import Publish
from wattsitter.web import fmt, icons

# One tap's read-and-act at a time across the app (Do it, the chats' drafts): a double tap
# must not send a change twice
ONE_TAP = threading.Lock()

WEB = Path(__file__).parent
STARTED = datetime.now(UTC)  # when this web app started: Settings shows how long it is up


def _shell(request: Request) -> dict[str, int | None]:
    """What the shell shows on every page: the bell's count, set by `Shell` (None: no count)."""
    return {"bell": getattr(request.state, "bell", None)}


pages = Jinja2Templates(directory=WEB / "templates", context_processors=[_shell])  # escapes
pages.env.filters["days"] = days_words  # "0111110" -> "Monday to Friday"
pages.env.filters["runs_always"] = house.runs_always  # the owner's word, else its kind
pages.env.filters["rich"] = fmt.rich  # a model's **bold** and lists as HTML


def asset_stamp(static: Path) -> str:
    """A short stamp of the CSS and script files' contents, put on their links (?v=) so a
    phone fetches them again after a deploy instead of keeping the old ones in its cache."""
    digest = hashlib.sha256()
    for f in sorted([*static.glob("*.css"), *static.glob("*.js")]):
        digest.update(f.read_bytes())
    return digest.hexdigest()[:10]


pages.env.globals["v"] = asset_stamp(WEB / "static")
pages.env.globals["icon"] = icons.icon


def toast_icon(said: str) -> str:
    """A tick for what was done; a warning if any line was refused or failed."""
    bad = ("Not sent", "Not done", "Could not")
    return "alert" if any(line.startswith(bad) for line in said.splitlines()) else "check"


pages.env.globals["toast_icon"] = toast_icon

TOO_LONG = 300  # characters of a message shown in a toast


def toast_url(path: str, said: str, key: str) -> str:
    """A page with a toast on top: the text and its signature, so a link cannot put any
    words on the page."""
    said = said[:TOO_LONG]
    return f"{path}?said={quote(said)}&sig={notify.token(key, 'said', said)}"


def toast(said: str, sig: str, key: str) -> str:
    """The toast's text, if its signature holds; else none."""
    return said[:TOO_LONG] if notify.valid(key, sig, "said", said) else ""


def came_from(request: Request) -> str:
    """The page a background (HTMX) tap came from, by its path; "" for a plain form post."""
    return urlparse(request.headers.get("HX-Current-URL", "")).path


def settings() -> Config:
    """config.toml, from WATTSITTER_CONFIG (default: the working folder's)."""
    return config.load(os.environ.get("WATTSITTER_CONFIG", "config.toml"))


Raw = Annotated[Config, Depends(settings)]  # config.toml as written, before the app's limits


def secret(cfg: Annotated[Config, Depends(settings)]) -> str:
    """The key that signs the buttons: WATTSITTER_SECRET, else the data folder's own."""
    return config.secret(cfg)


def publisher(cfg: Annotated[Config, Depends(settings)],
              key: Annotated[str, Depends(secret)]) -> Publish | None:  # fmt: skip
    """ntfy, to say back what a tap did. None without WATTSITTER_HUB, or with ntfy off in
    Settings (then nothing goes to the phone)."""
    if not cfg.owner or not prefs.ntfy_of(cfg):
        return None
    return notify.ntfy(cfg.owner, key, phone=lambda: prefs.phone_of(cfg))


def database(cfg: Annotated[Config, Depends(settings)]) -> Iterator[tuple[Connection, int]]:
    """app.db for one request, and the site's id; closed after. The jobs make the tables."""
    db = store.open_app(cfg.app_db)
    try:
        if (site := store.site_id(db, name=cfg.site)) is None:
            raise HTTPException(503, "Starting: no data yet. Try again in a minute.")
        yield db, site
    finally:
        db.close()


def mac_of(cfg: Config, db: Connection, site: int, plug: str) -> str:
    """The MAC of a plug in config.toml that the app has reached; else 404."""
    if plug not in cfg.plugs or (mac := store.plug_macs(db, site_id=site).get(plug)) is None:
        raise HTTPException(404, f"No plug {plug} seen yet")
    return mac


def require(key: str, tok: str, *parts: object) -> None:
    """A form's token must be this hub's, for this purpose: else 403 and nothing changes."""
    if not notify.valid(key, tok, *parts):
        raise HTTPException(403, "Not a form from this hub")


def from_here(request: Request) -> bool:
    """Did this GET come from the hub's own pages, or a typed address? The browser says so in
    Sec-Fetch-Site. A link on another site says "cross-site": a GET that writes then changes
    nothing (S22). An old browser sends no header, so it counts as here."""
    return request.headers.get("sec-fetch-site", "none") in ("same-origin", "none")


def clock() -> datetime:
    return datetime.now(UTC)


def stepper() -> StepSend | None:
    """The model, for the setup chat. None without ANTHROPIC_API_KEY."""
    return llm.claude_step(anthropic.Anthropic()) if os.environ.get("ANTHROPIC_API_KEY") else None


def connect() -> Callable[[str], Plug]:
    """How the pages reach a plug: over HTTP, with a short wait, so one plug that is off the
    network cannot hold the page for long."""
    return lambda ip: TasmotaPlug(ip, timeout_s=2.0)


def known(card: house.Card) -> bool:
    """Has the owner said anything about this device yet?"""
    return card != house.Card()


def effective(cfg: Raw, data: Annotated[tuple[Connection, int], Depends(database)]) -> Config:
    """config.toml with each device's access lowered to the owner's limit in the app."""
    db, site = data
    return limits.limited(cfg, db, site)


Cfg = Annotated[Config, Depends(effective)]
Secret = Annotated[str, Depends(secret)]
Now = Annotated[datetime, Depends(clock)]
Say = Annotated[Publish | None, Depends(publisher)]
Db = Annotated[tuple[Connection, int], Depends(database)]
Model = Annotated[StepSend | None, Depends(stepper)]
Tok = Annotated[str, Form()]
Field = Annotated[str, Form()]  # any other form field
OnOff = Annotated[Literal["on", "off"], Form()]  # a switch: anything else is a 422
NEEDS_LOGIN = "Set a login in .env first: WATTSITTER_PASSWORD or WATTSITTER_TAILSCALE_USER."
Connect = Annotated[Callable[[str], Plug], Depends(connect)]


def bell(request: Request, data: Db, now: Now) -> None:
    """The bell's count, for the shell (see _shell): the unread notices due by now, the same
    rows that have a dot on the Notifications page."""
    db, site = data
    request.state.bell = store.unread_notices(db, site_id=site, now=now)


Shell = Depends(bell)  # on every page that has the tabs

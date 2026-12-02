"""What every page needs, as FastAPI dependencies: the config, the secret, app.db for one
request, the clock and the model. Tests swap them with `app.dependency_overrides`."""

import hashlib
import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from sqlite3 import Connection
from typing import Annotated

import anthropic
from fastapi import Depends, Form, HTTPException, Request
from fastapi.templating import Jinja2Templates

from agentc import config, house, jobs, limits, llm, notify, store
from agentc.config import Config
from agentc.devices.base import Plug, days_words
from agentc.devices.tasmota import TasmotaPlug
from agentc.llm import StepSend
from agentc.notify import Publish
from agentc.web import icons

WEB = Path(__file__).parent
SEEN = "notifications_seen"  # setting: when the owner last opened the bell


def _shell(request: Request) -> dict[str, int | None]:
    """What the shell shows on every page: the bell's count, set by `Shell` (None: no count)."""
    return {"bell": getattr(request.state, "bell", None)}


pages = Jinja2Templates(directory=WEB / "templates", context_processors=[_shell])  # escapes
pages.env.filters["days"] = days_words  # "0111110" -> "Monday to Friday"
pages.env.filters["runs_always"] = house.runs_always  # the owner's word, else its kind


def asset_stamp(static: Path) -> str:
    """A short stamp of the CSS and script files' contents, put on their links (?v=) so a
    phone fetches them again after a deploy instead of keeping the old ones in its cache."""
    digest = hashlib.sha256()
    for f in sorted([*static.glob("*.css"), *static.glob("*.js")]):
        digest.update(f.read_bytes())
    return digest.hexdigest()[:10]


pages.env.globals["v"] = asset_stamp(WEB / "static")
pages.env.globals["icon"] = icons.icon


def settings() -> Config:
    """config.toml, from AGENTC_CONFIG (default: the working folder's)."""
    return config.load(os.environ.get("AGENTC_CONFIG", "config.toml"))


Raw = Annotated[Config, Depends(settings)]  # config.toml as written, before the app's limits


def secret(cfg: Annotated[Config, Depends(settings)]) -> str:
    """The key that signs the buttons: AGENTC_SECRET, else the data folder's own."""
    return config.secret(cfg)


def publisher(cfg: Annotated[Config, Depends(settings)],
              key: Annotated[str, Depends(secret)]) -> Publish | None:  # fmt: skip
    """ntfy, to say back what a tap did. None without AGENTC_HUB."""
    return notify.ntfy(cfg.owner, key) if cfg.owner else None


def database(cfg: Annotated[Config, Depends(settings)]) -> Iterator[tuple[Connection, int]]:
    """app.db for one request, and the site's id; closed after. The jobs make the tables."""
    db = store.open_app(cfg.app_db)
    try:
        if (site := store.site_id(db, name=cfg.site)) is None:
            raise HTTPException(503, "Starting: no data yet. Try again in a minute.")
        yield db, site
    finally:
        db.close()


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
Connect = Annotated[Callable[[str], Plug], Depends(connect)]


def unread(db: Connection, site: int, now: datetime) -> int:
    """The bell's count: questions due and still open, and the notes of the last day that
    came after the owner last opened the bell."""
    due = sum(q.send_at <= now for q in store.questions(db, site_id=site, status="open"))
    since = now - jobs.NOTES_SINCE
    if seen := store.setting(db, site_id=site, key=SEEN):
        since = max(since, datetime.fromisoformat(seen))
    return due + len(store.notes_since(db, site_id=site, since=since))


def bell(request: Request, data: Db, now: Now) -> None:
    """Count what the bell shows, for the shell (see _shell)."""
    request.state.bell = unread(*data, now)


Shell = Depends(bell)  # on every page that has the tabs

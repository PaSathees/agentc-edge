"""The web app: Home (web/home.py), the taps from the phone, and the setup chat (web/chat.py).

Pages need the owner's login (web/login.py): Tailscale or a password. The phone's buttons
need none: each carries a token signed with the secret, so a guessed address does nothing,
and once a question is answered its token does nothing either. The jobs run apart from this
app (`wattsitter run`).
"""

from datetime import date, datetime
from sqlite3 import Connection

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from wattsitter import __version__, actuator, config, jobs, notify, store
from wattsitter.config import Config
from wattsitter.notify import Message, NotSent, Publish
from wattsitter.web import (
    activity,
    assistant,
    chat,
    devices,
    groups,
    headers,
    home,
    login,
    notifications,
    patterns,
    plan,
    review,
)
from wattsitter.web import settings as settings_page
from wattsitter.web.deps import (  # noqa: F401 (re-exported: tests override these)
    WEB,
    Cfg,
    Db,
    Now,
    Say,
    Secret,
    came_from,
    clock,
    connect,
    database,
    known,
    pages,
    publisher,
    secret,
    settings,
    stepper,
    toast_url,
)

config.refuse_old_names()
app = FastAPI(title="Wattsitter", version=__version__)
app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")
app.add_middleware(login.HostCheck)
app.add_middleware(headers.SecurityHeaders)  # added last, so it wraps the host check too
app.include_router(login.router)
app.include_router(home.router)
app.include_router(patterns.router)
app.include_router(activity.router)
app.include_router(notifications.router)
app.include_router(devices.router)
app.include_router(groups.router)
app.include_router(settings_page.router)
app.include_router(chat.router)
app.include_router(assistant.router)
app.include_router(review.router)  # before plan: /plan/talk/... must not match /plan/{id}/...
app.include_router(plan.router)


@app.exception_handler(actuator.CannotSend)
def cannot_send(_: Request, err: actuator.CannotSend) -> JSONResponse:
    return JSONResponse({"detail": str(err)}, status_code=409)


Tapped = Response  # the done page, or back to Home with a toast (FastAPI takes no union)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check for the hub's service manager and CI."""
    return {"status": "ok", "version": __version__}


@app.post("/answer/{question_id}/{choice}/{tok}", response_class=HTMLResponse)
def answer(request: Request, question_id: int, choice: int, tok: str, cfg: Cfg, key: Secret,
           now: Now, say: Say, data: Db) -> Tapped:  # fmt: skip
    """A tap on one choice of one question."""
    if not notify.valid(key, tok, question_id, choice):
        raise HTTPException(403, "Not a button from this hub")
    db, site = data
    try:
        done = jobs.answer(db, cfg, site_id=site, question_id=question_id, choice=choice,
                           now=now)  # fmt: skip
    except LookupError as err:
        raise HTTPException(409, err.args[0]) from None
    return _done(request, key, done, say, _switched(db, cfg, key, site, now), _hub(cfg))


@app.post("/undo/{write_id}/{tok}", response_class=HTMLResponse)
def undo(request: Request, write_id: int, tok: str, cfg: Cfg, key: Secret, now: Now, say: Say,
         data: Db) -> Tapped:  # fmt: skip
    """Switch a plug back on after a switch off, from the inbox or the phone."""
    if not notify.valid(key, tok, "undo", write_id):
        raise HTTPException(403, "Not a button from this hub")
    db, site = data
    found = dict(store.undoable(db, site_id=site, since=now - actuator.UNDO_FOR))
    if (plug := found.get(write_id)) is None:
        raise HTTPException(409, "It was changed again since, or it is over a day old.")
    done = actuator.switch(db, cfg, site_id=site, plug=plug, on=True, why=f"undo:{write_id}",
                           now=now)  # fmt: skip
    return _done(request, key, done, say)


@app.post("/ping/{tok}", response_class=HTMLResponse)
def ping(request: Request, tok: str, key: Secret, say: Say) -> Tapped:
    """The phone's tap test (`wattsitter ping`): answers with a message back."""
    if not notify.valid(key, tok, "ping"):
        raise HTTPException(403, "Not a button from this hub")
    return _done(request, key, "Tap works: the phone reached the hub.", say)


@app.post("/night/{night}/{does}/{tok}", response_class=HTMLResponse)
def answer_night(request: Request, night: date, does: str, tok: str, cfg: Cfg, key: Secret,
                 now: Now, say: Say, data: Db) -> Tapped:  # fmt: skip
    """One tap for the night's questions, from the morning message."""
    if not notify.valid(key, tok, night, does):
        raise HTTPException(403, "Not a button from this hub")
    db, site = data
    try:
        done = jobs.answer_night(db, cfg, site_id=site, night=night, does=does, now=now)
    except LookupError as err:
        raise HTTPException(409, err.args[0]) from None
    return _done(request, key, done, say, _switched(db, cfg, key, site, now), _hub(cfg))


def _hub(cfg: Config) -> str:
    return cfg.owner.inbox_url if cfg.owner else ""


def _switched(db: Connection, cfg: Config, key: str, site: int, now: datetime
              ) -> list[tuple[str, str]]:  # fmt: skip
    """Undo buttons for what this tap switched off: its rows are stamped with its time."""
    return home.undo_rows(db, cfg, key, site, since=now)


def _done(request: Request, key: str, text: str, say: Publish | None,
          undo: list[tuple[str, str]] | None = None, hub: str = ""
          ) -> Tapped:  # fmt: skip
    """What the tap did: as a page and as a quiet message (the phone), with a button to
    switch back on anything it switched off. hub: the phone's address for the hub. A tap on
    Home (in the background, UI review) goes back to Home with a toast: Home's Actions has
    the Switch back on."""
    undo = undo or []
    if say:
        buttons = tuple(
            notify.Button(f"Switch {name} back on", f"{hub}{url}") for name, url in undo
        )
        try:
            say(Message("Done", text, buttons[: notify.MAX_BUTTONS], quiet=True))
        except NotSent:
            pass  # the answer is saved; only the echo is lost
    if came_from(request) == "/":
        return RedirectResponse(toast_url("/", text, key), status_code=303)
    return pages.TemplateResponse(request, "done.html", {
        "title": "Done", "page": "inbox", "lines": text.splitlines(), "back": "/", "undo": undo,
        "back_label": "Back to the inbox"})  # fmt: skip

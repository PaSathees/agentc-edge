"""The Ask tab (5d): the Assistant's chat. One running chat for the home. The tab itself
(/ask/new) starts a fresh one, with starters, and lists the recent ones (F2). The talk
streams as in the other chats (web/chat.py). A draft is done only by the
owner's tap: a habit is saved, a timer change and a switch off go through the Actuator.

The chat can be about one device (S5): /ask?plug=X from its page, or Why? on a Home
question, which also shows the Housemate's own reason, written by code.
"""

import threading
from datetime import datetime, timedelta
from html import escape
from sqlite3 import Connection
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from wattsitter import actuator, assistant, config, notify, store, words
from wattsitter.config import Config
from wattsitter.llm import StepSend
from wattsitter.web import chat, plan
from wattsitter.web.deps import Cfg, Connect, Db, Model, Now, Secret, Shell, Tok, from_here, pages
from wattsitter.web.login import Owner

router = APIRouter(dependencies=[Owner])
BASE = "/ask"


@router.get("/ask", response_class=HTMLResponse, dependencies=[Shell])
def ask_page(request: Request, cfg: Cfg, key: Secret, now: Now, data: Db,
             plug: str | None = None) -> HTMLResponse:  # fmt: skip
    """The Assistant's chat: the talk so far and a draft if there is one. ?plug=X makes it
    about that device; ?plug= about any device again."""
    db, site = data
    chat_id, _ = _open(db, site, now)
    if plug is not None and from_here(request):
        mac = store.plug_macs(db, site_id=site).get(plug) if plug else None
        if plug and (plug not in cfg.plugs or mac is None):
            raise HTTPException(404, f"No plug {plug} seen yet")
        store.set_focus(db, chat_id=chat_id, mac=mac)
    about = _about(cfg, db, site, chat_id)
    turns = chat.log(db, site, chat_id)
    fresh = all(t.role == "agent" for t in turns)
    return pages.TemplateResponse(request, "chat.html", {
        **_view(db, chat_id, key), "title": "Ask", "page": "ask", "name": "Ask",
        "animal": "assistant", "turns": turns, "waiting": turns[-1].role == "owner",
        "subtitle": f"About {about}" if about else "",  # A1: plain Ask has its title only
        "hint": f"Ask about {about}" if about else "Ask about any device",
        "clear": "/ask?plug=" if about else "", "back": "/", "back_label": "Back",
        "no_restart": True, "starters": STARTERS if fresh else (),
        "recent": _recent(cfg, db, site) if fresh else []})  # fmt: skip


@router.get("/ask/new", dependencies=[Shell])
def new(request: Request, now: Now, data: Db) -> RedirectResponse:
    """The Ask tab: a fresh chat. The open one is closed and listed under Recent if the
    owner asked something in it. It is kept while a reply runs, or is about to start: the
    owner's message came in the last REPLY_DUE (its page opens the reply just after)."""
    db, site = data
    if not from_here(request):
        return RedirectResponse(BASE, status_code=303)
    chat_id, _ = _open(db, site, now)
    with chat.RUNS_LOCK:
        asked = any(r == "owner" for _, r, _ in store.turns(db, chat_id=chat_id))
        if not _busy(db, chat_id, now) and asked:
            store.close_chat(db, chat_id=chat_id, status="closed")
    return RedirectResponse(BASE, status_code=303)


@router.get("/ask/chats/{chat_id}", response_model=None, dependencies=[Shell])
def past(request: Request, chat_id: int, key: Secret, now: Now, data: Db
         ) -> HTMLResponse | RedirectResponse:  # fmt: skip
    """A past chat, to read back, with Continue this chat. The open one is the Ask tab."""
    db, site = data
    if chat_id == store.open_assistant(db, site_id=site, now=now):
        return RedirectResponse(BASE, status_code=303)
    _past_or_404(db, site, chat_id)
    return pages.TemplateResponse(request, "ask_past.html", {
        "title": "Ask", "page": "ask", "turns": chat.log(db, site, chat_id), "chat_id": chat_id,
        "tok": notify.token(key, "ask"), "turn_animal": "assistant", "joins": True})  # fmt: skip


@router.post("/ask/chats/{chat_id}/continue")
def resume(chat_id: int, tok: Tok, key: Secret, now: Now, data: Db) -> RedirectResponse:
    """Continue a past chat (F9): it becomes the Ask tab's chat again, and the open one goes
    under Recent. Not while the open chat's reply runs or is about to start."""
    _check(key, tok)
    db, site = data
    _past_or_404(db, site, chat_id)
    open_id, _ = _open(db, site, now)
    with chat.RUNS_LOCK:
        if not _busy(db, open_id, now):
            store.reopen_assistant(db, site_id=site, chat_id=chat_id)
    return RedirectResponse(BASE, status_code=303)


def _past_or_404(db: Connection, site: int, chat_id: int) -> None:
    if chat_id not in {i for i, _, _ in store.past_assistant(db, site_id=site, limit=-1)}:
        raise HTTPException(404, "No such chat")


def _busy(db: Connection, chat_id: int, now: datetime) -> bool:
    """Is a reply running in the chat, or about to start: the owner's message came in the
    last REPLY_DUE (its page opens the reply just after)? Call it under chat.RUNS_LOCK: the
    chat is read there, so a message sent a moment before counts."""
    talk = store.turns(db, chat_id=chat_id)
    at = store.last_turn_at(db, chat_id=chat_id)
    due = bool(talk) and talk[-1][1] == "owner" and at is not None and now - at < REPLY_DUE
    return chat_id in chat.RUNS or due


REPLY_DUE = timedelta(minutes=2)  # a message this new has its reply about to start
STARTERS = ("What is on now?", "Which device used most yesterday?", "Am I on track this month?")


def _recent(cfg: Config, db: Connection, site: int) -> list[tuple[int, str, str]]:
    """The recent chats: (id, the day in words, the first question)."""
    tz = ZoneInfo(cfg.tz)
    return [(i, datetime.fromisoformat(at).astimezone(tz).strftime("%-d %b"), q)
            for i, at, q in store.past_assistant(db, site_id=site)]  # fmt: skip


@router.post("/ask/say", response_class=HTMLResponse)
def say(request: Request, text: Annotated[str, Form()], tok: Tok, key: Secret, now: Now,
        data: Db) -> HTMLResponse:  # fmt: skip
    """The owner's message: saved, then shown with a reply that streams in."""
    _check(key, tok)
    if not (text := text.strip()) or len(text) > chat.TEXT_MAX:
        raise HTTPException(422, f"Say something, in under {chat.TEXT_MAX} characters.")
    db, site = data
    chat_id, _ = _open(db, site, now)
    with chat.RUNS_LOCK:  # one step with Why?
        if store.chat_log(db, chat_id=chat_id)[-1].role == "owner":
            raise HTTPException(409, "Wait for the reply to your last message first.")
        store.add_turn(db, chat_id=chat_id, site_id=site, role="owner", text=text, now=now)
    return pages.TemplateResponse(request, "_said.html", {
        "t": chat.Turn("owner", text), "tok": tok, "base": BASE,
        "turn_animal": "assistant"})  # fmt: skip


@router.get("/ask/reply")
def reply(tok: str, cfg: Cfg, key: Secret, now: Now, model: Model,
          data: Db) -> StreamingResponse:  # fmt: skip
    """The Assistant's answer to the owner's last message, streamed; one run per chat."""
    _check(key, tok)
    db, site = data
    chat_id, talk = _open(db, site, now)
    args = (cfg, site, chat_id, talk, _about(cfg, db, site, chat_id), now, model)
    return chat.start_reply(chat_id, chat.log(db, site, chat_id), _view(db, chat_id, key),
                            lambda run: threading.Thread(target=_answer, args=(*args, run),
                                                         daemon=True).start())  # fmt: skip


@router.post("/ask/act", response_class=HTMLResponse)
def act(tok: Tok, cfg: Cfg, key: Secret, now: Now, data: Db, connect: Connect) -> HTMLResponse:
    """The owner's tap on the draft: save the habit, do the timer change, or switch off."""
    _check(key, tok)
    db, site = data
    with plan.SENDING:  # one tap at a time, across the app
        chat_id, talk = _open(db, site, now)
        with chat.RUNS_LOCK:
            if chat_id in chat.RUNS or talk[-1][0] == "owner":  # a reply is due: its draft
                raise HTTPException(409, "Wait for the reply first.")
        found = store.chat(db, chat_id=chat_id)
        if found is None or found.draft is None:
            raise HTTPException(409, "Nothing to do: no draft in this chat.")
        d = assistant.Draft.from_json(found.draft)
        text = _do(db, cfg, site, chat_id, d, now, connect)
        store.set_draft(db, chat_id=chat_id, draft=None)
        store.clear_reads(db, chat_id=chat_id)  # the house may have changed: read it again
        store.add_turn(db, chat_id=chat_id, site_id=site, role="agent", text=text, now=now)
    return HTMLResponse(f'<section class="card"><p>{escape(text)}</p></section>')


@router.post("/ask/why/{question_id}")
def why(question_id: int, tok: Tok, cfg: Cfg, key: Secret, now: Now,
        data: Db) -> RedirectResponse:  # fmt: skip
    """Why? on a Home question: the owner asks, and the Housemate's own reason answers,
    written by code (no model call). The chat is then about that device. Nothing is
    written while a reply is due, or twice in a row for the same question."""
    _check(key, tok)
    db, site = data
    q = next((q for q in store.questions(db, site_id=site) if q.id == question_id), None)
    if q is None:
        raise HTTPException(404, "No such question")
    macs = {m: p for p, m in store.plug_macs(db, site_id=site).items() if p in cfg.plugs}
    names = {m: config.device(cfg, p).name for m, p in macs.items()}
    chat_id, _ = _open(db, site, now)
    run_id = f"event:{q.event_id}"
    with chat.RUNS_LOCK:  # one step with /ask/say, so a message never loses its reply
        last = store.chat_log(db, chat_id=chat_id)[-1]
        if last.role == "agent" and last.run_id != run_id:  # else a reply is due, or done
            e = store.get_event(db, event_id=q.event_id)
            saw = f"I saw this: {words.event_words(e, names, tz=cfg.tz)}. " if e else ""
            name = names.get(q.plug_mac, "this device")
            store.set_focus(db, chat_id=chat_id, mac=q.plug_mac if q.plug_mac in macs else None)
            store.add_turn(db, chat_id=chat_id, site_id=site, role="owner",
                           text=f"Why did you ask about {name}?", now=now)  # fmt: skip
            text = f"{saw}So I asked you: {q.decision.text}"
            store.add_turn(db, chat_id=chat_id, site_id=site, role="agent", text=text, now=now,
                           run_id=run_id)  # fmt: skip
    return RedirectResponse(BASE, status_code=303)


def _do(db: Connection, cfg: Config, site: int, chat_id: int, d: assistant.Draft,
        now: datetime, connect: Connect) -> str:  # fmt: skip
    if d.plug not in cfg.plugs:
        return "Not done: that device is not in config.toml any more."
    if d.action == "habit":
        try:
            return assistant.save_habit(db, d, site_id=site, now=now)
        except LookupError as err:
            return str(err)
    if d.action == "switch_off":
        text = actuator.switch(db, cfg, site_id=site, plug=d.plug, on=False,
                               why=f"ask:{chat_id}", now=now, connect=connect)  # fmt: skip
        return f"{text} Switch it back on from the inbox for a day." if text.startswith(
            "Done") else text  # fmt: skip
    if d.change is None:
        raise HTTPException(409, "Nothing to do: the draft has no change.")
    text = plan.send(db, cfg, site, d.plug, d.change, f"ask:{chat_id}", now, connect)
    return f"{text} You can put it back on the Plan tab for a day." if text.startswith(
        "Done") else text  # fmt: skip


def _check(key: str, tok: str) -> None:
    if not notify.valid(key, tok, "ask"):
        raise HTTPException(403, "Not a form from this hub")


def _open(db: Connection, site: int, now: datetime) -> tuple[int, list[tuple[str, str]]]:
    """The open chat and its talk; a new chat starts with the greeting, which code writes."""
    chat_id = store.open_assistant(db, site_id=site, now=now)
    if not store.turns(db, chat_id=chat_id):
        store.add_turn(db, chat_id=chat_id, site_id=site, role="agent",
                       text=assistant.GREETING, now=now)  # fmt: skip
    return chat_id, [(role, text) for _, role, text in store.turns(db, chat_id=chat_id)]


def _about(cfg: Config, db: Connection, site: int, chat_id: int) -> str:
    """The name of the device the chat is about; "" for any device (or one gone from
    config.toml)."""
    found = store.chat(db, chat_id=chat_id)
    plug = next((p for p, m in store.plug_macs(db, site_id=site).items()
                 if found and m == found.plug_mac and p in cfg.plugs), "")  # fmt: skip
    return config.device(cfg, plug).name if plug else ""


def _view(db: Connection, chat_id: int, key: str) -> dict[str, Any]:
    found = store.chat(db, chat_id=chat_id)
    try:
        draft = assistant.Draft.from_json(found.draft) if found and found.draft else None
    except (KeyError, TypeError, ValueError):  # a draft from an older version: drop it
        draft = None
    return {"draft": draft, "draft_tpl": "_ask_draft.html", "tok": notify.token(key, "ask"),
            "base": BASE, "turn_animal": "assistant", "joins": True}  # fmt: skip


def _answer(cfg: Config, site: int, chat_id: int, talk: list[tuple[str, str]], about: str,
            now: datetime, model: StepSend | None, run: chat.Run) -> None:  # fmt: skip
    run_id = f"ask:{chat_id}:{len(talk)}"
    chat.answer_with(cfg, site, chat_id, now, model, run, run_id, lambda t, brain, earlier, say:
                     assistant.reply(talk, tools=t, llm=brain, run_id=run_id, on_event=say,
                                     earlier=earlier, device=about))  # fmt: skip

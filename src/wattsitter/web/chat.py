"""The setup chat's pages (FR-30): the owner describes a device; only Save writes its card.

A reply runs once per chat, in its own thread, and streams to the page as Server-Sent
Events: "step" (what it is looking at), "text" (its words as they come), "done" (the
finished answer). A reload, a second tab or a dropped connection joins the run in
progress instead of starting another one, so no reply is paid for twice.

The three chats (this one, Ask and the plan chat) share this file's reply loop and one
template (UI v2 S5): each answer says which agent wrote it, what it checked, and links its
run on the Activity page.
"""

import queue
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from html import escape
from sqlite3 import Connection
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from wattsitter import config, llm, notify, readings, store, trace
from wattsitter.agents import setup
from wattsitter.agents.tools import Tools
from wattsitter.config import Config
from wattsitter.devices.base import describe
from wattsitter.llm import OverBudget, StepSend, Unreachable
from wattsitter.web.deps import (
    Cfg,
    Db,
    Field,
    Model,
    Now,
    Secret,
    Shell,
    Tok,
    known,
    mac_of,
    pages,
    require,
)
from wattsitter.web.login import Owner

router = APIRouter(dependencies=[Owner])  # every chat page and form needs the login
AT_ONCE = threading.BoundedSemaphore(2)  # model replies running at once, on the whole hub
WAIT_S = 120  # a stream gives up after this long with no news
TEXT_MAX = 1000  # characters in one owner message
Event = tuple[str, Any]
CHIPS = {"device": "device info", "power": "its power", "usual": "usual week",
         "house_now": "whole house", "past_signals": "what happened before",
         "cost": "what it used", "month": "the month",
         "try_change": "tried the change"}  # fmt: skip
PLANNERS = {"month", "try_change"}  # the Planner's tools: in Ask, the Planner joined


@dataclass(frozen=True)
class Turn:
    """One message as a chat shows it."""

    role: str  # owner or agent
    text: str
    steps: tuple[str, ...] = ()  # the tools the agent used, in order
    run_id: str = ""  # its run; "": code wrote it
    secs: float | None = None  # its run's model time; None: no calls saved, so no links

    @property
    def chips(self) -> list[str]:
        """Each tool once, in words, "×2" when used twice."""
        seen = list(dict.fromkeys(self.steps))
        return [CHIPS.get(s, s.replace("_", " ")) + (f" ×{n}" if (n := self.steps.count(s)) > 1
                                                     else "") for s in seen]  # fmt: skip

    @property
    def planner(self) -> bool:
        return bool(PLANNERS & set(self.steps))


def log(db: Connection, site: int, chat_id: int) -> list[Turn]:
    """A chat's messages with their steps, and the time of each run that has calls."""
    turns = store.chat_log(db, chat_id=chat_id)
    secs = store.run_seconds(db, site_id=site, run_ids=[t.run_id for t in turns if t.run_id])
    return [Turn(t.role, t.text, t.steps, t.run_id, secs.get(t.run_id)) for t in turns]


class Run:
    """One reply in progress, shared by every stream that asks for it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.seen: list[Event] = []
        self.listeners: list[queue.Queue[Event | None]] = []
        self.over = False

    def put(self, event: Event) -> None:
        with self.lock:
            self.seen.append(event)
            for q in self.listeners:
                q.put(event)

    def finish(self) -> None:
        with self.lock:
            self.over = True
            for q in self.listeners:
                q.put(None)

    def listen(self) -> "queue.Queue[Event | None]":
        """A queue with everything said so far, then the rest as it comes."""
        with self.lock:
            q: queue.Queue[Event | None] = queue.Queue()
            for event in self.seen:
                q.put(event)
            if self.over:
                q.put(None)
            self.listeners.append(q)
            return q


AGENT = {"ask": "assistant", "review": "review", "setup": "setup"}  # a run's agent, by run_id
CAUSE = {"ask": "your question"}  # what starts a chat reply; else "your message"
RUNS: dict[int, Run] = {}  # chat id -> its reply in progress
RUNS_LOCK = threading.Lock()


@router.get("/setup/{plug}", response_class=HTMLResponse, dependencies=[Shell])
def setup_page(request: Request, plug: str, cfg: Cfg, key: Secret, now: Now,
               data: Db) -> HTMLResponse:  # fmt: skip
    """The setup chat for one plug ("Teach it something new" on its page): the talk so far,
    a draft card if there is one."""
    db, site = data
    mac = mac_of(cfg, db, site, plug)
    chat, _ = _open(cfg, db, site, plug, mac, now)
    name = config.device(cfg, plug).name
    turns = log(db, site, chat)
    return pages.TemplateResponse(request, "chat.html", {
        **_view(cfg, db, plug, mac, chat, key), "title": f"Teach: {name}", "page": "setup",
        "back": f"/devices/{plug}", "back_label": f"Back to {name}", "animal": "assistant",
        "heading": "Teach it something new", "hint": "Tell it about this device",
        "subtitle": f"About the {name}. Saved to its card when you say so.",
        "saved": _saved(db, mac), "timers": _timers(db, mac),
        "turns": turns, "waiting": turns[-1].role == "owner"})  # fmt: skip


def said(text: str) -> str:
    """The owner's message, trimmed; a 422 if it is empty or too long. Called before a chat
    is opened, so a bad message makes nothing."""
    if not (text := text.strip()) or len(text) > TEXT_MAX:
        raise HTTPException(422, f"Say something, in under {TEXT_MAX} characters.")
    return text


def take(request: Request, data: tuple[Connection, int], chat_id: int, text: str, *, tok: str,
         base: str, animal: str, now: datetime) -> HTMLResponse:  # fmt: skip
    """The owner's message in any chat: saved, then shown with a reply that streams in. One
    message waits for its reply: a second is a 409. Checked and saved as one step under
    RUNS_LOCK, so two quick sends cannot both pass. The text is checked first (`said`)."""
    db, site = data
    with RUNS_LOCK:
        if store.turns(db, chat_id=chat_id)[-1][1] == "owner":
            raise HTTPException(409, "Wait for the reply to your last message first.")
        store.add_turn(db, chat_id=chat_id, site_id=site, role="owner", text=text, now=now)
    return pages.TemplateResponse(
        request,
        "_said.html",
        {"t": Turn("owner", text), "tok": tok, "base": base, "turn_animal": animal},
    )


@router.post("/setup/{plug}/say", response_class=HTMLResponse)
def say(request: Request, plug: str, text: Field, tok: Tok, cfg: Cfg, key: Secret, now: Now,
        data: Db) -> HTMLResponse:  # fmt: skip
    require(key, tok, "setup", plug)
    text = said(text)
    db, site = data
    chat, _ = _open(cfg, db, site, plug, mac_of(cfg, db, site, plug), now)  # greeted if new
    return take(request, data, chat, text, tok=tok, base=f"/setup/{plug}", animal="assistant",
                now=now)  # fmt: skip


@router.get("/setup/{plug}/reply")
def reply(plug: str, tok: str, cfg: Cfg, key: Secret, now: Now, model: Model,
          data: Db) -> StreamingResponse:  # fmt: skip
    """The agent's answer to the owner's last message, streamed (see the module's notes)."""
    require(key, tok, "setup", plug)
    db, site = data
    mac = mac_of(cfg, db, site, plug)
    chat, talk = _open(cfg, db, site, plug, mac, now)
    view = _view(cfg, db, plug, mac, chat, key)
    draft, run_id = view["draft"], f"setup:{chat}:{len(talk)}"

    def work(t: Tools, brain: "llm.Llm", earlier: Sequence[tuple[str, str]], say: Callable[
            [str, str], None]) -> setup.Reply:  # fmt: skip
        return setup.reply(talk, plug, tools=t, llm=brain, run_id=run_id, draft=draft,
                           on_event=say, earlier=earlier)  # fmt: skip

    return start_reply(chat, log(db, site, chat), view, lambda run: threading.Thread(
        target=answer_with, args=(cfg, site, chat, now, model, run, run_id, work),
        kwargs={"tools": lambda t: t, "keep_draft": True}, daemon=True).start())  # fmt: skip


@router.post("/setup/{plug}/save", response_class=HTMLResponse)
def save(plug: str, tok: Tok, cfg: Cfg, key: Secret, now: Now, data: Db) -> HTMLResponse:
    """The owner's Save: code checks the draft and writes the card and its habits."""
    require(key, tok, "setup", plug)
    db, site = data
    chat = store.open_chat(db, site_id=site, mac=mac_of(cfg, db, site, plug), kind="setup", now=now)
    try:
        said = setup.save(db, cfg, site_id=site, chat_id=chat, now=now)
    except LookupError as err:
        raise HTTPException(409, err.args[0]) from None
    back = f'<a href="/devices/{escape(plug)}">Back to {escape(config.device(cfg, plug).name)}</a>'
    return HTMLResponse(f'<section class="card"><p>{escape(said)}</p>{back}</section>')


@router.post("/setup/{plug}/restart")
def restart(plug: str, tok: Tok, cfg: Cfg, key: Secret, now: Now, data: Db) -> RedirectResponse:
    """Start the chat again: this one is closed, unsaved."""
    require(key, tok, "setup", plug)
    db, site = data
    chat = store.open_chat(db, site_id=site, mac=mac_of(cfg, db, site, plug), kind="setup", now=now)
    store.close_chat(db, chat_id=chat, status="closed")
    return RedirectResponse(f"/setup/{plug}", status_code=303)


def _open(cfg: Config, db: Connection, site: int, plug: str, mac: str, now: datetime
          ) -> tuple[int, list[tuple[str, str]]]:  # fmt: skip
    """The plug's open chat and its talk; a new chat starts with the greeting."""
    chat = store.open_chat(db, site_id=site, mac=mac, kind="setup", now=now)
    if not store.turns(db, chat_id=chat):
        greet = setup.greeting(config.device(cfg, plug).name, store.load_card(db, mac=mac))
        store.add_turn(db, chat_id=chat, site_id=site, role="agent", text=greet, now=now)
    return chat, [(role, text) for _, role, text in store.turns(db, chat_id=chat)]


def _saved(db: Connection, mac: str) -> setup.Draft | None:
    """The card saved now, with its habits, shown under the greeting when editing. None for
    a device not set up yet."""
    c = store.load_card(db, mac=mac)
    return setup.Draft(c, tuple(h for _, h in store.habits(db, mac=mac))) if known(c) else None


def _timers(db: Connection, mac: str) -> list[str]:
    """The plug's set timers in plain words, with what each is for when known."""
    why = store.load_card(db, mac=mac).why
    return [f"Timer {t.slot}: {describe(t)}" + (f" ({why[t.slot]})" if t.slot in why else "")
            for t in store.load_timers(db, mac=mac) if t.enable]  # fmt: skip


def _view(cfg: Config, db: Connection, plug: str, mac: str, chat: int, key: str
          ) -> dict[str, Any]:  # fmt: skip
    found = store.chat(db, chat_id=chat)
    raw = found.draft if found else None
    draft = setup.Draft.from_json(raw, base=store.load_card(db, mac=mac)) if raw else None
    return {"plug": plug, "name": config.device(cfg, plug).name, "draft": draft,
            "tok": notify.token(key, "setup", plug), "base": f"/setup/{plug}",
            "draft_tpl": "_draft.html", "turn_animal": "assistant", "log_chat": chat}  # fmt: skip


def end(chat: int, run: Run) -> None:
    with RUNS_LOCK:
        if RUNS.get(chat) is run:
            del RUNS[chat]
    run.finish()


def drain(listen: "queue.Queue[Event | None]") -> Iterator[Event]:
    """The run's events, until it ends. If it goes quiet too long, say so and stop."""
    while True:
        try:
            event = listen.get(timeout=WAIT_S)
        except queue.Empty:
            yield (
                "done",
                (Turn("agent", "This is taking too long. Reload the page to see the reply."), None),
            )
            return
        if event is None:
            return
        yield event


def stream(news: Iterator[Event], view: dict[str, Any]) -> StreamingResponse:
    """Events as Server-Sent Events. "done" carries the finished answer, rendered."""

    def events() -> Iterator[str]:
        for kind, payload in news:
            if kind != "done":
                yield _event(kind, str(escape(payload)))
                continue
            turn, draft = payload
            try:
                html = pages.get_template("_answer.html").render(
                    {**view, "t": turn, "draft": draft}
                )
            except Exception as err:  # never end without "done": the page would reconnect
                html = (
                    f'<div class="bubble agent">Could not show the reply: {escape(str(err))}</div>'
                )
            yield _event("done", html.strip("\n"))

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})  # fmt: skip


def _event(kind: str, data: str) -> str:
    """One SSE event. A carriage return would end a line early, so it is dropped."""
    lines = "".join(f"data: {line}\n" for line in data.replace("\r", "").split("\n"))
    return f"event: {kind}\n{lines}\n"


Work = Callable[[Any, "llm.Llm", Sequence[tuple[str, str]], Callable[[str, str], None]], Any]


def answer_with(cfg: Config, site: int, chat_id: int, now: datetime, model: StepSend | None,
                run: Run, run_id: str, work: Work, *,
                tools: Callable[[Tools], Any] | None = None, keep_draft: bool = False
                ) -> None:  # fmt: skip
    """Run one reply of any chat in its own thread, with its own database connections.
    work(tools, llm, earlier reads, on_event) gives the agent's reply. tools: the chat's
    tools from the base ones (the Planner's by default). keep_draft: a reply with no draft
    keeps the one before (the setup chat's card). The reply, its steps, run, reads and draft
    are saved; a failure is said, not saved, so sending again retries it."""
    db = energy = None
    if not AT_ONCE.acquire(blocking=False):
        run.put(("done", (Turn("agent", "Busy with another reply. Send it again in a moment."),
                          None)))  # fmt: skip
        end(chat_id, run)
        return
    try:
        if model is None:
            raise LookupError("No ANTHROPIC_API_KEY in .env: the chat needs the model.")
        if not cfg.energy_db.exists():
            raise LookupError("No readings yet: the logger starts them within a minute.")
        db, energy = store.open_app(cfg.app_db), readings.connect(cfg.energy_db)
        brain = llm.Llm(db, site, cfg.tz, cfg.tiers, cfg.budget, model)
        found = store.chat(db, chat_id=chat_id)
        base = Tools(db, energy, cfg, site, now)
        kind, said = run_id.partition(":")[0], store.turns(db, chat_id=chat_id)
        with trace.run(db, site_id=site, run_id=run_id, agent=AGENT.get(kind, kind),
                       cause=CAUSE.get(kind, "your message"), now=now,
                       signal=said[-1][2] if said else "") as t:  # fmt: skip
            r = work((tools or planner_tools)(base), brain, found.reads if found else (),
                     lambda kind, text: run.put((kind, text)))  # fmt: skip
            store.add_reads(db, chat_id=chat_id, reads=r.reads)
            store.add_turn(db, chat_id=chat_id, site_id=site, role="agent", text=r.text,
                           now=now, steps=r.tools, run_id=run_id)  # fmt: skip
            trace.note("send", "reply", output=r.text)
            t.outcome = "drafted a change" if r.draft else "answered"
        if r.draft or not keep_draft:
            store.set_draft(db, chat_id=chat_id, draft=r.draft.to_json() if r.draft else None)
        secs = store.run_seconds(db, site_id=site, run_ids=[run_id]).get(run_id)
        run.put(("done", (Turn("agent", r.text, tuple(r.tools), run_id, secs), r.draft)))
    except OverBudget as err:
        why = ("This month's model budget is used up." if "month" in str(err)
               else "That reply hit its cost cap. Try a shorter message.")  # fmt: skip
        run.put(("done", (Turn("agent", why), None)))
    except Unreachable:
        run.put(("done", (Turn("agent", "I can't reach the model now. Send it again later."),
                          None)))  # fmt: skip
    except Exception as err:  # e.g. no key, no readings yet: say it, keep the chat
        run.put(("done", (Turn("agent", f"Something went wrong: {err}"), None)))
    finally:
        AT_ONCE.release()
        for conn in (db, energy):
            if conn is not None:
                conn.close()
        end(chat_id, run)


def planner_tools(base: Tools) -> Any:  # noqa: ANN401
    """The Planner's tools for this week, which both chats read with."""
    from wattsitter.agents import review

    return review.tools_for(base)


def start_reply(chat_id: int, turns: list[Turn], view: dict[str, Any],
                begin: Callable[[Run], None]) -> StreamingResponse:  # fmt: skip
    """The reply stream for a chat: the last answer again if there is one (a reload), else
    one run per chat, joined by every stream that asks. begin(run) starts its thread."""
    if turns[-1].role == "agent":
        return stream(iter([("done", (turns[-1], view["draft"]))]), view)
    with RUNS_LOCK:
        run, started = RUNS.get(chat_id), False
        if run is None:
            run, started = Run(), True
            RUNS[chat_id] = run
    listen = run.listen()
    if started:
        begin(run)
    return stream(drain(listen), view)

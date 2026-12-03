"""The weekly review chat's pages (5c): talk one plan item over, or the whole plan.

/plan/talk/{scope}: scope is an item's number, or "all" for the whole plan. The talk and
its streaming work as in the setup chat (web/chat.py). The agent's draft is done only by
the owner's tap on it, through the same Actuator and checks as Do it on the Plan tab.
"""

import threading
from datetime import datetime
from html import escape
from sqlite3 import Connection
from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from wattsitter import config, notify, readings, review, store
from wattsitter.agent_tools import Tools
from wattsitter.config import Config
from wattsitter.llm import StepSend
from wattsitter.web import chat, plan
from wattsitter.web.deps import Cfg, Connect, Db, Model, Now, Secret, Shell, Tok, pages
from wattsitter.web.login import Owner

router = APIRouter(dependencies=[Owner])


@router.get("/plan/talk/{scope}", response_class=HTMLResponse, dependencies=[Shell])
def talk_page(request: Request, scope: str, cfg: Cfg, key: Secret, now: Now,
              data: Db) -> HTMLResponse:  # fmt: skip
    """The chat about one item, or the whole plan: the talk so far and a draft if any."""
    db, site = data
    s = _scope(db, site, scope)
    chat_id, _ = _open(cfg, db, site, s, now)
    turns = chat.log(db, site, chat_id)
    return pages.TemplateResponse(request, "chat.html", {
        **_view(cfg, db, site, scope, s, chat_id, key), "title": "Talk it over",
        "page": "plan", "turns": turns, "waiting": turns[-1].role == "owner", "back": "/plan",
        "back_label": "Back to the plan", "animal": "planner",
        "hint": "Ask about the plan"})  # fmt: skip


@router.post("/plan/talk/{scope}/say", response_class=HTMLResponse)
def say(request: Request, scope: str, text: Annotated[str, Form()], tok: Tok, cfg: Cfg,
        key: Secret, now: Now, data: Db) -> HTMLResponse:  # fmt: skip
    """The owner's message: saved, then shown with a reply that streams in."""
    _check(key, tok, scope)
    if not (text := text.strip()) or len(text) > chat.TEXT_MAX:
        raise HTTPException(422, f"Say something, in under {chat.TEXT_MAX} characters.")
    db, site = data
    chat_id, talk = _open(cfg, db, site, _scope(db, site, scope), now)
    if talk[-1][0] == "owner":
        raise HTTPException(409, "Wait for the reply to your last message first.")
    store.add_turn(db, chat_id=chat_id, site_id=site, role="owner", text=text, now=now)
    return pages.TemplateResponse(request, "_said.html", {
        "t": chat.Turn("owner", text), "tok": tok, "base": f"/plan/talk/{scope}",
        "turn_animal": "planner"})  # fmt: skip


@router.get("/plan/talk/{scope}/reply")
def reply(scope: str, tok: str, cfg: Cfg, key: Secret, now: Now, model: Model,
          data: Db) -> StreamingResponse:  # fmt: skip
    """The agent's answer to the owner's last message, streamed; one run per chat."""
    _check(key, tok, scope)
    db, site = data
    s = _scope(db, site, scope)
    chat_id, talk = _open(cfg, db, site, s, now)
    view = _view(cfg, db, site, scope, s, chat_id, key)
    args = (cfg, site, s, chat_id, talk, now, model)
    return chat.start_reply(chat_id, chat.log(db, site, chat_id), view, lambda run:
                            threading.Thread(target=_answer, args=(*args, run),
                                             daemon=True).start())  # fmt: skip


@router.post("/plan/talk/{scope}/act", response_class=HTMLResponse)
def act(scope: str, tok: Tok, cfg: Cfg, key: Secret, now: Now, data: Db,
        connect: Connect) -> HTMLResponse:  # fmt: skip
    """The owner's tap on the draft: do the change, do it anyway, or keep it as it is."""
    _check(key, tok, scope)
    db, site = data
    with plan.SENDING:  # one tap at a time, as on the Plan tab
        chat_id, talk = _open(cfg, db, site, _scope(db, site, scope), now)
        with chat.RUNS_LOCK:
            if chat_id in chat.RUNS or talk[-1][0] == "owner":  # a reply is due: its draft
                raise HTTPException(409, "Wait for the reply first.")
        found = store.chat(db, chat_id=chat_id)
        if found is None or found.draft is None:
            raise HTTPException(409, "Nothing to do: no draft in this chat.")
        d = review.Draft.from_json(found.draft)
        item = store.plan_item(db, site_id=site, item_id=d.item)
        if item is None or item.status != "open":
            text = "Nothing changed: that item is closed already."
        elif d.action == "keep":
            store.decide_item(db, item_id=d.item, status="not_now", now=now, reason=d.reason)
            text = "Kept as it is. Your reason goes into next week's plan."
        elif d.plug not in cfg.plugs or d.change is None:
            text = "Not sent: that plug is not in config.toml any more."
        else:
            why = f"plan:{d.item} review:{chat_id}"  # plan: so an undo reopens the item
            text = plan.send(db, cfg, site, d.plug, d.change, why, now, connect)
            if text.startswith("Done"):
                store.decide_item(db, item_id=d.item, status="done", now=now)
                store.set_item_result(
                    db,
                    item_id=d.item,
                    change=d.change.to_json(),
                    wh=d.wh,
                    becomes=d.after or item.becomes,
                    draws=d.draws,
                )  # what was done, not what was planned
        store.set_draft(db, chat_id=chat_id, draft=None)
        store.clear_reads(db, chat_id=chat_id)
        store.add_turn(db, chat_id=chat_id, site_id=site, role="agent", text=text, now=now)
    return HTMLResponse(f'<section class="card"><p>{escape(text)}</p>'
                        '<a href="/plan">Back to the plan</a></section>')  # fmt: skip


@router.post("/plan/talk/{scope}/drop", response_class=HTMLResponse)
def drop(scope: str, tok: Tok, cfg: Cfg, key: Secret, now: Now, data: Db) -> HTMLResponse:
    """Keep the old one: the card goes, nothing changes, and the fix stays on the plan."""
    _check(key, tok, scope)
    db, site = data
    with plan.SENDING:
        chat_id, talk = _open(cfg, db, site, _scope(db, site, scope), now)
        found = store.chat(db, chat_id=chat_id)
        with chat.RUNS_LOCK:
            if chat_id in chat.RUNS or talk[-1][0] == "owner":
                raise HTTPException(409, "Wait for the reply first.")
        if found is None or found.draft is None:
            raise HTTPException(409, "Nothing to drop: no change card in this chat.")
        keep = review.Draft.from_json(found.draft).action == "keep"
        text = (
            "Left on the plan. Nothing changed." if keep else "Kept the old one. Nothing changed."
        )
        store.set_draft(db, chat_id=chat_id, draft=None)
        store.add_turn(db, chat_id=chat_id, site_id=site, role="agent", text=text, now=now)
    return HTMLResponse(f'<section class="card"><p>{escape(text)}</p>'
                        '<a href="/plan">Back to the plan</a></section>')  # fmt: skip


@router.post("/plan/talk/{scope}/restart")
def restart(scope: str, tok: Tok, cfg: Cfg, key: Secret, now: Now,
            data: Db) -> RedirectResponse:  # fmt: skip
    """Start the chat again: this one is closed."""
    _check(key, tok, scope)
    db, site = data
    chat_id, _ = _open(cfg, db, site, _scope(db, site, scope), now)
    store.close_chat(db, chat_id=chat_id, status="closed")
    return RedirectResponse(f"/plan/talk/{scope}", status_code=303)


def _check(key: str, tok: str, scope: str) -> None:
    if not notify.valid(key, tok, "review", scope):
        raise HTTPException(403, "Not a form from this hub")


def _scope(db: Connection, site: int, scope: str) -> review.Scope:
    """The newest plan, and the item asked for ("all": the whole plan)."""
    latest = store.latest_plan(db, site_id=site)
    if latest is None:
        raise HTTPException(404, "No plan yet")
    if scope == "all":
        return review.Scope(latest[0], None)
    ids = {i.id for i in store.plan_items(db, plan_id=latest[0])}
    if not scope.isdigit() or int(scope) not in ids:
        raise HTTPException(404, "No such item in this week's plan")
    return review.Scope(latest[0], int(scope))


def _tools(cfg: Config, db: Connection, site: int, now: datetime) -> Any:  # noqa: ANN401
    energy = readings.connect(cfg.energy_db)
    try:
        return review.tools_for(Tools(db, energy, cfg, site, now)), energy
    except BaseException:  # pragma: no cover (tools_for only builds a dataclass)
        energy.close()
        raise


def _open(cfg: Config, db: Connection, site: int, s: review.Scope, now: datetime
          ) -> tuple[int, list[tuple[str, str]]]:  # fmt: skip
    """The open chat and its talk; a new chat starts with the greeting, which code writes."""
    chat_id = store.open_review(db, site_id=site, plan_id=s.plan_id, item_id=s.item_id, now=now)
    if not store.turns(db, chat_id=chat_id):
        t, energy = _tools(cfg, db, site, now)
        try:
            greet = review.greeting(t, s)
        finally:
            energy.close()
        store.add_turn(db, chat_id=chat_id, site_id=site, role="agent", text=greet, now=now)
    return chat_id, [(role, text) for _, role, text in store.turns(db, chat_id=chat_id)]


def _view(cfg: Config, db: Connection, site: int, scope: str, s: review.Scope, chat_id: int,
          key: str) -> dict[str, Any]:  # fmt: skip
    found = store.chat(db, chat_id=chat_id)
    draft = review.Draft.from_json(found.draft) if found and found.draft else None
    r = config.rates(cfg)
    items = store.plan_items(db, plan_id=s.plan_id)
    if s.item_id is None:
        fixes = [i for i in items if i.status == "open"]
        n = len(fixes)
        name, count = "Talk about the plan", f"{n} fix{'es' if n != 1 else ''} · save"
    else:
        fixes = [next(i for i in items if i.id == s.item_id)]
        plug = next((p for p, m in store.plug_macs(db, site_id=site).items()
                     if m == fixes[0].plug_mac), "")  # fmt: skip
        name, count = (config.device(cfg, plug).name if plug in cfg.plugs else "?",
                       "One fix · saves")  # fmt: skip
    known = [i.wh for i in fixes if i.wh is not None]
    total = f" {plan.saving_words(sum(known) / 1000, r)} a month" if known else ""
    if not known:  # no number known: none said
        count = count.removesuffix(" · save").removesuffix(" · saves")
    big, small = plan.saving_parts(draft.wh / 1000 if draft and draft.wh else None, r)
    return {"name": name, "subtitle": f"{count}{total}",
            "draft": draft, "draft_tpl": "_plan_draft.html", "draft_big": big,
            "draft_small": small, "turn_animal": "planner",
            "tok": notify.token(key, "review", scope), "base": f"/plan/talk/{scope}"}  # fmt: skip


def _answer(cfg: Config, site: int, s: review.Scope, chat_id: int, talk: list[tuple[str, str]],
            now: datetime, model: StepSend | None, run: chat.Run) -> None:  # fmt: skip
    run_id = f"review:{chat_id}:{len(talk)}"
    chat.answer_with(cfg, site, chat_id, now, model, run, run_id, lambda t, brain, earlier, say:
                     review.reply(talk, s, tools=t, llm=brain, run_id=run_id, on_event=say,
                                  earlier=earlier))  # fmt: skip

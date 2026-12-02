"""Activity (Phase 7 S3b-4, S6): what the agents did and what it cost, so the owner can
check them. Built from the model calls (llm_calls), the run traces and their steps (S6,
ADR-012) and the events. Also the simple Notifications list (S3b-1; full page S6b).

A run is every call and trace with the same run_id; it belongs to the day it started. A run
from before S6 has calls only. An outage is a time the hub could not do its work: the AI
offline (2 or more failed calls in a row, like the Home banner), lost contact with the
plugs, or the logger stopped."""

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from sqlite3 import Connection
from typing import Any, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from agentc import evals, notify, readings, store, trace, words
from agentc.config import Config
from agentc.web import home, login
from agentc.web.chat import CHIPS
from agentc.web.deps import SEEN, Cfg, Db, Now, Secret, Shell, Tok, pages, unread

router = APIRouter()

Period = Literal["today", "week", "month"]
PERIODS: dict[str, str] = {"today": "Today", "week": "Week", "month": "Month"}
LOOKBACK = timedelta(days=1)  # read calls this much before the period: an outage may span it
HUB_LOOKBACK = timedelta(days=31)  # a hub outage this old may still be going
HUB_OUTAGES = ("no_contact", "logger_stopped")  # one plug offline stays on Devices
LIST_MAX = 100  # the run list shows this many, newest first
ASK_MAX = 60  # a question as a run's title is cut after this many letters
ANIMAL = {"housemate": "housemate", "planner": "planner", "review": "planner",
          "assistant": "assistant", "setup": "assistant"}  # fmt: skip
NAME = {"housemate": "Housemate", "planner": "Planner", "assistant": "Assistant", "hub": "Hub"}
OUTAGE = {"ai": "AI offline", "no_contact": "Lost contact with the plugs",
          "logger_stopped": "Logger stopped"}  # fmt: skip
CHIP = {
    "ask": ("asked you", "warn"),
    "propose": ("asked you", "warn"),
    "note": ("noted", ""),
    "dropped": ("no answer", ""),
}  # what came of a Housemate run, from its audit row
TITLE = {"left_on": "{name} still on at {at}", "unusual_use": "{name} on at an unusual time",
         "automation_drift": "{name}: a timer did nothing", "override": "{name} on after its timer",
         "change_point": "{name}: a new device?", "goal_drift": "Heading over the goal",
         "timer_mismatch": "{name}: timers changed on the plug"}  # fmt: skip
CAUSE = {
    "left_on": "left on",
    "unusual_use": "unusual use",
    "automation_drift": "timer did nothing",
    "override": "on after its timer",
    "change_point": "a new device?",
}  # what started a Housemate run, in words
STEP = {
    "trigger": "start",
    "model": "AI step",
    "tool": "tool",
    "check": "check",
    "send": "message",
    "skip": "stop",
}  # a step's kind in words
WAITING = "waiting for the AI"  # a run's outcome when an AI outage stopped it
SAVED = "saved_cases.json"  # Save as test case writes here, next to app.db
RUN_TITLE = {
    "event": "Housemate run",
    "plan": "Weekly plan",
    "setup": "Teach chat",
    "review": "Review chat",
}


@dataclass(frozen=True)
class Call:
    """One model call, without its prompt and output. Missing tokens or cost count as 0."""

    id: int
    run_id: str
    agent: str
    model: str
    tokens_in: int
    tokens_out: int
    usd: float
    ms: int
    at: datetime
    ok: bool  # False: the call failed (no output)


@dataclass
class Run:
    """Every call and trace of one run, oldest first. A run from before S6 has no trace; a
    skipped one has no calls."""

    run_id: str
    calls: list[Call] = field(default_factory=list[Call])
    traces: list[store.TraceRow] = field(default_factory=list[store.TraceRow])

    @property
    def start(self) -> datetime:
        return min([*(c.at for c in self.calls[:1]), *(t.at for t in self.traces[:1])])

    @property
    def ms(self) -> int:
        """Its traces' own time, tools and all; before S6, its calls' times added up."""
        if self.traces:
            return sum(t.ms for t in self.traces)
        return sum(c.ms for c in self.calls)

    @property
    def tokens_in(self) -> int:
        return sum(c.tokens_in for c in self.calls)

    @property
    def tokens_out(self) -> int:
        return sum(c.tokens_out for c in self.calls)

    @property
    def usd(self) -> float:
        return sum(c.usd for c in self.calls)

    @property
    def failed(self) -> bool:
        return not all(c.ok for c in self.calls)

    @property
    def agent(self) -> str:
        return self.calls[0].agent if self.calls else self.traces[0].agent

    @property
    def animal(self) -> str:
        return ANIMAL.get(self.agent, "hub")

    @property
    def models(self) -> list[str]:
        return list(dict.fromkeys(short_model(c.model) for c in self.calls))


@dataclass(frozen=True)
class Outage:
    kind: str  # ai, no_contact or logger_stopped
    key: str  # ai-<start as a Unix time> or event-<id>: its page
    start: datetime
    end: datetime | None  # None: still going
    failed: int = 0  # failed model calls in it (AI offline only)


@dataclass(frozen=True)
class Activity:
    calls: list[Call]  # in the period, oldest first
    runs: list[Run]  # that started in the period, newest first
    outages: list[Outage]  # that touch the period, newest first


# Reading the data


def start_of(period: str, now: datetime, zone: ZoneInfo) -> datetime:
    """Where a period starts: local midnight today, 6 days before it, or on the 1st."""
    day = now.astimezone(zone).date()
    day = {"week": day - timedelta(days=6), "month": day.replace(day=1)}.get(period, day)
    return datetime.combine(day, time(), zone).astimezone(UTC)


def load(db: Connection, site: int, start: datetime, now: datetime,
         energy: Path | None = None) -> Activity:  # fmt: skip
    """The calls, runs and outages of [start, now]. energy: energy.db, for when the
    readings came back after a hub outage; without it a hub outage is still going."""
    every = [_call(row) for row in store.llm_calls(db, site_id=site, since=start - LOOKBACK)]
    every = [c for c in every if c.at <= now]
    runs: dict[str, Run] = {}
    for c in every:
        runs.setdefault(c.run_id, Run(c.run_id)).calls.append(c)
    for tr in store.traces_since(db, site_id=site, since=start - LOOKBACK):
        if tr.at <= now:
            runs.setdefault(tr.run_id, Run(tr.run_id)).traces.append(tr)
    outages = ai_outages(every) + _hub_outages(db, site, start - HUB_LOOKBACK, energy)
    return Activity(
        calls=[c for c in every if c.at >= start],
        runs=sorted((r for r in runs.values() if r.start >= start), key=lambda r: r.start,
                    reverse=True),
        outages=sorted((o for o in outages if o.end is None or o.end > start),
                       key=lambda o: o.start, reverse=True),
    )  # fmt: skip


def _call(row: store.CallRow) -> Call:
    cid, run, agent, model, tin, tout, usd, ms, at, ok = row
    return Call(cid, run, agent, model, tin or 0, tout or 0, usd or 0.0, ms or 0,
                datetime.fromisoformat(at), ok)  # fmt: skip


def ai_outages(calls: list[Call]) -> list[Outage]:
    """Each streak of 2 or more failed calls, from the first one to the next call that
    worked (still going if none did). One failed call alone is a blip, not an outage.
    Its key is the first failed call's id, so its page finds exactly this outage."""
    found, streak = [], list[Call]()
    for c in [*calls, None]:
        if c is not None and not c.ok:
            streak.append(c)
            continue
        if len(streak) >= 2:
            end = c.at if c else None
            found.append(Outage("ai", f"ai-{streak[0].id}", streak[0].at, end, len(streak)))
        streak = []
    return found


def _hub_outages(db: Connection, site: int, since: datetime, energy: Path | None
                 ) -> list[Outage]:  # fmt: skip
    """Lost contact and logger stopped, each until the first reading that worked after it."""
    events = store.events_since(db, site_id=site, kinds=HUB_OUTAGES, since=since)
    return [Outage(e.kind, f"event-{eid}", e.start, _back(energy, e.start)) for eid, e in events]


def _back(energy: Path | None, after: datetime) -> datetime | None:
    if energy is None or not energy.exists():
        return None
    con = readings.connect(energy)
    try:
        return readings.back_after(con, after=after)
    finally:
        con.close()


# The numbers


def percentile(values: list[int], p: int) -> int | None:
    """The value p in 100 are at or below, by nearest rank (p50: half the runs finish within
    it; p95: 95 in 100 do). None with no values."""
    if not values:
        return None
    ranked = sorted(values)
    return ranked[max(0, math.ceil(p * len(ranked) / 100) - 1)]


def offline(outages: Iterable[Outage], start: datetime, end: datetime) -> timedelta:
    """How long the hub was out in [start, end]: overlapping outages count once."""
    spans = sorted((max(o.start, start), min(o.end or end, end)) for o in outages)
    total, reach = timedelta(0), start
    for a, b in spans:
        a = max(a, reach)
        if b > a:
            total, reach = total + (b - a), b
    return total


def money(usd: float) -> str:
    """US dollars, with enough places that a small cost does not read as $0."""
    if usd == 0:
        return "$0"
    if usd >= 0.1:
        return f"${usd:.2f}"
    text = (f"{usd:.3f}" if usd >= 0.01 else f"{usd:.4f}").rstrip("0")
    return "<$0.0001" if text == "0." else f"${text}"


def short(n: int) -> str:
    """850, 5.9 k, 1.42 M."""
    if n < 1000:
        return str(n)
    return f"{n / 1000:.1f} k" if n < 1_000_000 else f"{n / 1_000_000:.2f} M"


def tokens(n: int) -> str:
    return f"{short(n)} tok" if n else "no tokens"


def took(ms: int) -> str:
    """60 ms, 4.2 s, 22 s, 1 min 5 s."""
    if ms < 1000:
        return f"{ms} ms"
    if ms < 60_000:
        return f"{ms / 1000:.1f}".removesuffix(".0") + " s"
    return f"{ms // 60_000} min {round(ms % 60_000 / 1000)} s"


def length(span: timedelta) -> str:
    """12 min, 2 h, 4 h 28 min."""
    h, m = divmod(round(span.total_seconds() / 60), 60)
    return f"{h} h {m} min" if h and m else f"{h} h" if h else f"{m} min"


def short_model(model: str) -> str:
    """claude-haiku-5-5 reads Haiku; an unknown model keeps its id."""
    return next((n.capitalize() for n in ("haiku", "sonnet", "opus", "fable") if n in model),
                model)  # fmt: skip


# The pages


@router.get("/activity", response_class=HTMLResponse, dependencies=[login.Owner, Shell])
def activity(request: Request, cfg: Cfg, now: Now, data: Db, period: Period = "today",
             show: str = "all") -> HTMLResponse:  # fmt: skip
    """The period's cost and numbers, cost by model and by agent, and the runs and outages,
    newest first, grouped by day. show: all, asked, errors or a model (e.g. haiku)."""
    db, site = data
    zone, start = ZoneInfo(cfg.tz), start_of(period, now, ZoneInfo(cfg.tz))
    act = load(db, site, start, now, cfg.energy_db)
    actions = store.last_actions(db, site_id=site, refs=[r.run_id for r in act.runs])
    models = sorted({short_model(c.model) for c in act.calls})
    shown = [r for r in act.runs if _keep(r, show, actions)]
    titles = _titles(db, site, shown[:LIST_MAX], _names(cfg, db, site), zone)
    rows = [_run_row(r, titles[r.run_id], actions) for r in shown[:LIST_MAX]]
    if show == "all":
        rows += [_outage_row(o, now, zone) for o in act.outages]
    month = store.llm_usd(db, site_id=site, since=start_of("month", now, zone))
    return pages.TemplateResponse(request, "activity.html", {
        "title": "Activity", "page": "activity", "period": period, "show": show,
        "periods": PERIODS, "filters": [("all", "All"), ("asked", "Asked you"),
                                        ("errors", "Errors"), *((m.lower(), m) for m in models)],
        "sum": _summary(act, start, now, zone, period), "month": money(month),
        "limit": money(cfg.budget.month_usd),
        "used": min(100, round(month / max(cfg.budget.month_usd, 0.01) * 100)),
        "by_model": _by_model(act.calls), "by_agent": _by_agent(act, actions),
        "days": _by_day(rows, now, zone), "cut": len(shown) > LIST_MAX and len(shown),
        "most": LIST_MAX, "any_runs": bool(act.runs)})  # fmt: skip


@router.get("/activity/runs/{run_id:path}", response_class=HTMLResponse,
            dependencies=[login.Owner, Shell])  # fmt: skip
def run_page(request: Request, run_id: str, cfg: Cfg, now: Now, data: Db, key: Secret,
             step: int = 0, saved: int = 0) -> HTMLResponse:  # fmt: skip
    """One run: its chips and numbers, its steps as bars and the chosen one (?step=N); a run
    from before S6 shows each AI call with its new input and its output."""
    db, site = data
    found = store.run_calls(db, site_id=site, run_id=run_id)
    traces = store.run_traces(db, site_id=site, run_id=run_id)
    if not found and not traces:
        raise HTTPException(404, "No such run.")
    zone = ZoneInfo(cfg.tz)
    run = Run(run_id, [_call(row) for row, _, _ in found], traces)
    actions = store.last_actions(db, site_id=site, refs=[run_id])
    title = _titles(db, site, [run], _names(cfg, db, site), zone)[run_id]
    calls = {c.id: _ai_step(c, prompt, output) for c, (_, prompt, output) in
             zip(run.calls, found, strict=True)}  # fmt: skip
    chip = _chip(run, actions)
    last = traces[-1] if traces else None
    view: dict[str, Any] = {
        "title": title, "page": "activity", "run": run, "animal": run.animal,
        "who": NAME[run.animal], "at": home.since(run.start, now, zone), "chip": chip,
        "models": list(dict.fromkeys(c.model for c in run.calls)), "steps": list(calls.values()),
        "grid": [("time", took(run.ms)), ("AI calls", str(len(run.calls))),
                 ("tokens", short(run.tokens_in + run.tokens_out)), ("cost", money(run.usd))],
        "saved": f"RUN-{run_id}" if saved else "",
        "tok": notify.token(key, "case", run_id) if found and not run.failed else ""}  # fmt: skip
    if last is not None:
        view |= _step_bars(last, calls, step, len(traces))
        view["chips"] = [
            *(short_model(m) for m in view["models"]),
            f"trigger: {_cause(last.cause)}",
            *([last.outcome] if last.outcome and last.outcome != chip[0] else []),
        ]
    return pages.TemplateResponse(request, "activity_run.html", view)


@router.post("/activity/runs/{run_id:path}/save", dependencies=[login.Owner])
def save_case(run_id: str, tok: Tok, cfg: Cfg, key: Secret, data: Db) -> RedirectResponse:
    """Keep this run as a test case (S6): its replies in the recorded evals' shape."""
    if not notify.valid(key, tok, "case", run_id):
        raise HTTPException(403, "Not a form from this hub")
    db, site = data
    run = Run(run_id, [_call(r) for r, _, _ in store.run_calls(db, site_id=site, run_id=run_id)])
    try:
        expect = _chip(run, store.last_actions(db, site_id=site, refs=[run_id]))[0]
        evals.save_case(db, site_id=site, run_id=run_id, expect=expect,
                        path=cfg.app_db.parent / SAVED)  # fmt: skip
    except (LookupError, IndexError):
        raise HTTPException(404, "No run with answers to keep.") from None
    except ValueError:  # saved_cases.json is not JSON: left as it is for the owner to fix
        raise HTTPException(409, f"{SAVED} could not be read.") from None
    return RedirectResponse(f"/activity/runs/{quote(run_id, safe='')}?saved=1", status_code=303)


@router.get("/activity/outages/{key}", response_class=HTMLResponse,
            dependencies=[login.Owner, Shell])  # fmt: skip
def outage_page(request: Request, key: str, cfg: Cfg, now: Now, data: Db) -> HTMLResponse:
    """One outage: when it started and ended, and what happened in it."""
    db, site = data
    zone, names = ZoneInfo(cfg.tz), _names(cfg, db, site)
    kind, _, ref = key.partition("-")
    if not ref.isdigit():
        raise HTTPException(404, "No such outage.")
    steps: list[dict[str, Any]] = []
    if kind == "ai":
        since = store.llm_call_at(db, site_id=site, call_id=int(ref))
        calls = [_call(row) for row in store.llm_calls(db, site_id=site, since=since or now)]
        out = next((o for o in ai_outages(calls) if o.key == key), None)
        if out is None:
            raise HTTPException(404, "No such outage.")
        end = out.end or now
        failed = [c for c in calls if not c.ok and out.start <= c.at < end]
        waited = [tr for tr in store.traces_since(db, site_id=site, since=out.start - LOOKBACK)
                  if tr.outcome == WAITING and tr.at < end
                  and tr.at + timedelta(milliseconds=tr.ms) >= out.start]  # fmt: skip
        titles = _titles(db, site, [Run(c.run_id, [c]) for c in failed]
                         + [Run(tr.run_id, traces=[tr]) for tr in waited], names, zone)  # fmt: skip
        steps += [
            {
                "at": home.since(c.at, now, zone),
                "text": "AI call failed",
                "run": titles[c.run_id],
                "href": c.run_id,
                "when": c.at,
            }
            for c in failed
        ]
        steps += [{"at": home.since(tr.at, now, zone), "text": "Alert waited",
                   "run": titles[tr.run_id], "href": tr.run_id, "when": tr.at}
                  for tr in waited]  # fmt: skip
        steps.sort(key=lambda s: s["when"])
        back = "AI back"
    else:
        e = store.events_by_id(db, site_id=site, ids=[int(ref)]).get(int(ref))
        e = e if kind == "event" else None
        if e is None or e.kind not in HUB_OUTAGES:
            raise HTTPException(404, "No such outage.")
        out = Outage(e.kind, key, e.start, _back(cfg.energy_db, e.start))
        steps.append({"at": home.since(e.start, now, zone),
                      "text": words.event_words(e, names, tz=cfg.tz)})  # fmt: skip
        back = "Readings back"
    if out.end is not None:
        steps.append({"at": home.since(out.end, now, zone), "text": back})
    return pages.TemplateResponse(request, "activity_outage.html", {
        "title": OUTAGE[out.kind], "page": "activity", "when": _when(out, now, zone),
        "steps": steps, "going": out.end is None})  # fmt: skip


# What the pages show


def _names(cfg: Config, db: Connection, site: int) -> dict[str, str]:
    """Each plug's device name by its mac."""
    return {mac: look["name"] for mac, look in _devices(cfg, db, site).items()}


def _keep(run: Run, show: str, actions: dict[str, str]) -> bool:
    if show == "all":
        return True
    if show == "asked":
        return _chip(run, actions)[0] == "asked you"
    if show == "errors":
        return run.failed
    return show in (m.lower() for m in run.models)


def _chip(run: Run, actions: dict[str, str]) -> tuple[str, str]:
    """The status chip: its words and its look (bad, warn or plain)."""
    if run.calls and not run.calls[-1].ok:
        return "failed", "bad"
    if not run.calls:  # stopped before any AI call: skipped, or over budget
        outcome = run.traces[-1].outcome or "done"
        return outcome, "warn" if outcome == WAITING else ""
    if run.animal == "housemate":
        action = actions.get(run.run_id)
        return CHIP.get(action, (action, "")) if action else ("done", "")
    return ("plan", "") if run.calls[0].agent == "planner" else ("answered", "")


def _titles(db: Connection, site: int, runs: list[Run], names: dict[str, str], zone: ZoneInfo
            ) -> dict[str, str]:  # fmt: skip
    """Each run in a few words: its event, its question, or what kind of run it is. The
    events and the questions' prompts are read in one query each, not one a row."""
    ids = {r.run_id: int(ref) for r in runs
           if (p := r.run_id.partition(":"))[0] == "event" and (ref := p[2]).isdigit()}  # fmt: skip
    events = store.events_by_id(db, site_id=site, ids=list(ids.values()))
    asks = [r.calls[0].id for r in runs if r.run_id.startswith("ask:") and r.calls]
    prompts = store.llm_prompts(db, call_ids=asks)
    titles: dict[str, str] = {}
    for r in runs:
        kind = r.run_id.partition(":")[0]
        e = events.get(ids.get(r.run_id, -1))
        if kind == "event" and e is not None:
            words_ = TITLE.get(e.kind, e.kind.replace("_", " ").capitalize())
            at = home.hm(e.start, zone)
            titles[r.run_id] = words_.format(name=names.get(e.plug_mac or "", "Home"), at=at)
        elif kind == "ask":
            titles[r.run_id] = _question(prompts.get(r.calls[0].id, "") if r.calls else "")
        else:
            titles[r.run_id] = RUN_TITLE.get(kind, r.run_id)
    return titles


def _load(text: str) -> Any:
    """Stored JSON; the text itself if it is not JSON."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def _messages(prompt: str) -> list[Any]:
    """The conversation in a saved prompt; empty if it has none."""
    data = _load(prompt)
    messages = data.get("messages") if isinstance(data, dict) else None
    return messages if isinstance(messages, list) else []


def _question(prompt: str) -> str:
    """The owner's question in an Ask run: the last thing they typed, in quotes."""
    for m in reversed(_messages(prompt)):
        if isinstance(m, dict) and m.get("role") == "user":
            content = m.get("content", "")
            said = content if isinstance(content, str) else trace.text_of(content, only_text=True)
            if said:
                return f"“{said[:ASK_MAX]}…”" if len(said) > ASK_MAX else f"“{said}”"
    return "Question"


def _new_input(prompt: str) -> str:
    """What is new in this step: the last message of the conversation."""
    messages = _messages(prompt)
    last = messages[-1] if messages else None
    return trace.text_of(last.get("content", "")) if isinstance(last, dict) else "(nothing new)"


def _output(output: str | None) -> str | None:
    """The reply's words and tool calls; None when the call failed."""
    return None if output is None else trace.text_of(_load(output)) or "(no text)"


def _pretty(prompt: str) -> str:
    """The whole saved prompt, laid out to read; as saved if it is not JSON."""
    data = _load(prompt)
    return data if isinstance(data, str) else json.dumps(data, indent=2, ensure_ascii=False)


def _ai_step(c: Call, prompt: str, output: str | None) -> dict[str, Any]:
    """One AI call as the page shows it: numbers, the new input, the output, the prompt."""
    return {"model": short_model(c.model), "tin": c.tokens_in, "tout": c.tokens_out,
            "took": took(c.ms), "usd": money(c.usd), "ok": c.ok, "input": _new_input(prompt),
            "output": _output(output), "prompt": _pretty(prompt)}  # fmt: skip


def _step_bars(tr: store.TraceRow, calls: dict[int, dict[str, Any]], chosen: int, tries: int
          ) -> dict[str, Any]:  # fmt: skip
    """The newest try's steps as bars, placed by start and length in % of the run, and the
    chosen step (?step=N): the first AI step by default, else the first step."""
    span, n = max(tr.ms, 1), 0
    rows = []
    for s in tr.steps:
        n += s.kind == "model"
        if s.kind == "model":
            name = f"AI step {n}"
        else:  # tools as the chat chips say them; the trigger as its chip
            plain = s.name.replace("_", " ")
            name = _cause(s.name) if s.kind == "trigger" else CHIPS.get(s.name, plain)
        rows.append({"seq": s.seq, "kind": s.kind, "name": name, "sub": s.kind == "tool",
                     "left": _pct(s.at_ms, span), "width": _pct(s.ms, span), "took": took(s.ms),
                     "step": s, "ai": calls.get(s.call_id or -1)})  # fmt: skip
    if not rows:  # no steps kept: the page shows the AI calls as before S6
        return {"bars": [], "pick": None, "stop": None, "repeats": "", "tries": tries,
                "kind_words": STEP}  # fmt: skip
    pick = next((r for r in rows if r["seq"] == chosen), None) or next(
        (r for r in rows if r["kind"] == "model"), rows[0])  # fmt: skip
    stop = next((s for s in tr.steps if s.kind == "skip"), None)
    return {"bars": rows, "pick": pick, "stop": stop, "repeats": tr.repeats, "tries": tries,
            "kind_words": STEP}  # fmt: skip


def _cause(cause: str) -> str:
    """What started a run, in words: "left_on" reads "left on"."""
    return CAUSE.get(cause, cause.replace("_", " "))


def _pct(ms: int, span: int) -> str:
    """A share of the run as CSS, e.g. 68.8%."""
    return f"{min(100.0, ms / span * 100):.1f}".removesuffix(".0") + "%"


def _run_row(run: Run, title: str, actions: dict[str, str]) -> dict[str, Any]:
    """A run as a row. A run that failed and then worked says how many calls failed."""
    chip, look = _chip(run, actions)
    bad = sum(not c.ok for c in run.calls)
    if not run.calls:
        parts = ["no AI call", took(run.ms)]
    else:
        parts = [
            " + ".join(run.models),
            tokens(run.tokens_in + run.tokens_out),
            took(run.ms),
            money(run.usd),
            *([f"{bad} failed"] if bad and run.calls[-1].ok else []),
        ]
    return {"at": run.start, "kind": "run", "href": run.run_id, "animal": run.animal,
            "title": title, "line": " · ".join(parts), "chip": chip, "look": look}  # fmt: skip


def _outage_row(o: Outage, now: datetime, zone: ZoneInfo) -> dict[str, Any]:
    span = length((o.end or now) - o.start) + ("" if o.end else " so far")
    line = f"{o.failed} failed calls · {span}" if o.kind == "ai" else span
    when = (f"{home.since(o.start, now, zone)} to {home.since(o.end, now, zone)}" if o.end
            else f"since {home.since(o.start, now, zone)}")  # fmt: skip
    return {
        "at": o.start,
        "kind": "outage",
        "href": o.key,
        "animal": "hub",
        "title": f"{OUTAGE[o.kind]} {when}",
        "line": line,
        "chip": "outage",
        "look": "out",
    }


def _when(o: Outage, now: datetime, zone: ZoneInfo) -> str:
    if o.end is None:
        return f"since {home.since(o.start, now, zone)} · {length(now - o.start)} so far"
    return (f"{home.since(o.start, now, zone)} to {home.since(o.end, now, zone)}"
            f" · {length(o.end - o.start)}")  # fmt: skip


def _by_day(rows: list[dict[str, Any]], now: datetime, zone: ZoneInfo
            ) -> list[tuple[str, list[dict[str, Any]]]]:  # fmt: skip
    """The rows newest first, under a heading for each local day."""
    today, days = now.astimezone(zone).date(), dict[str, list[dict[str, Any]]]()
    for row in sorted(rows, key=lambda r: r["at"], reverse=True):
        d = row["at"].astimezone(zone).date()
        label = {today: "Today", today - timedelta(days=1): "Yesterday"}.get(
            d, f"{d:%A} {d.day} {d:%b}")  # fmt: skip
        days.setdefault(label, []).append(row)
    return list(days.items())


def _summary(act: Activity, start: datetime, now: datetime, zone: ZoneInfo, period: str
             ) -> dict[str, Any]:  # fmt: skip
    times = [r.ms for r in act.runs]
    p50, p95 = percentile(times, 50), percentile(times, 95)
    tin, tout = sum(c.tokens_in for c in act.calls), sum(c.tokens_out for c in act.calls)
    outs = act.outages
    return {
        "usd": money(sum(c.usd for c in act.calls)), "bars": _bars(act.calls, start, now, zone,
                                                                    period),
        "stats": [("runs", "runs", str(len(act.runs)), ""),
                  ("calls", "AI calls", str(len(act.calls)), ""),
                  ("tokens", "tokens", short(tin + tout), f"{short(tin)} in · {short(tout)} out"),
                  ("p50", "time p50", "none" if p50 is None else took(p50), ""),
                  ("p95", "time p95", "none" if p95 is None else took(p95), ""),
                  ("errors", "errors", str(sum(not c.ok for c in act.calls)), "failed calls"),
                  ("offline", "offline", length(offline(outs, start, now)),
                   f"{len(outs)} outage{'' if len(outs) == 1 else 's'}")],
    }  # fmt: skip


def _bars(calls: list[Call], start: datetime, now: datetime, zone: ZoneInfo, period: str
          ) -> dict[str, Any]:  # fmt: skip
    """Cost per hour (Today) or per day (Week, Month), as bar heights in % of the top one."""
    local, first = now.astimezone(zone), start.astimezone(zone)
    if period == "today":
        slots = [f"{h:02d}:00" for h in range(24)]
        slot = [f"{c.at.astimezone(zone).hour:02d}:00" for c in calls]
    else:
        days = (local.date() - first.date()).days + 1
        slots = [_day(first + timedelta(days=i)) for i in range(days)]
        slot = [_day(c.at.astimezone(zone)) for c in calls]
    cost = dict.fromkeys(slots, 0.0)
    for name, c in zip(slot, calls, strict=True):
        cost[name] += c.usd
    top = max(cost.values())
    return {"bars": [(name, round(v / top * 100) if top else 0, money(v))
                     for name, v in cost.items()],
            "first": slots[0], "last": slots[-1]}  # fmt: skip


def _day(at: datetime) -> str:
    return f"{at.day} {at:%b}"


def _by_model(calls: list[Call]) -> list[dict[str, Any]]:
    """Cost by model, the biggest first: calls, tokens and which agents used it."""
    total, groups = sum(c.usd for c in calls), dict[str, list[Call]]()
    for c in calls:
        groups.setdefault(short_model(c.model), []).append(c)
    rows = []
    for model, cs in groups.items():
        usd = sum(c.usd for c in cs)
        agents = ", ".join(dict.fromkeys(NAME[ANIMAL.get(c.agent, "hub")] for c in cs))
        n = f"{len(cs)} call{'' if len(cs) == 1 else 's'}"
        rows.append({"model": model, "usd": usd, "cost": money(usd),
                     "share": round(usd / total * 100) if total else 0,
                     "line": f"{n} · {tokens(sum(c.tokens_in + c.tokens_out for c in cs))}"
                             f" · {agents}"})  # fmt: skip
    return sorted(rows, key=lambda r: -r["usd"])


def _by_agent(act: Activity, actions: dict[str, str]) -> list[dict[str, Any]]:
    """Cost by agent, the biggest first, as its animal: runs, how often it asked you and its
    average time. From the period's calls, so it adds up to the summary's cost."""
    groups = dict[str, list[Call]]()
    for c in act.calls:
        groups.setdefault(ANIMAL.get(c.agent, "hub"), []).append(c)
    runs = {r.run_id: r for r in act.runs}
    rows = []
    for animal, cs in groups.items():
        ids = {c.run_id for c in cs}
        asked = sum(_chip(runs[i], actions)[0] == "asked you" for i in ids if i in runs)
        parts = [f"{len(ids)} run{'' if len(ids) == 1 else 's'}",
                 *([f"{asked} asked you"] if asked else []),
                 f"{took(sum(c.ms for c in cs) // len(ids))} avg"]  # fmt: skip
        usd = sum(c.usd for c in cs)
        rows.append({"animal": animal, "name": NAME[animal], "usd": usd, "cost": money(usd),
                     "line": " · ".join(parts)})  # fmt: skip
    return sorted(rows, key=lambda r: -r["usd"])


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

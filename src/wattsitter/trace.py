"""Run traces (ADR-012): every agent run kept as steps, so the owner can check it.

`run(...)` opens one run; inside it, `step(...)` times one step, and the shared doors call
it for the agents: each model call (llm.py) and each tool read (agent_tools.py). Steps stay
in memory and are written in one go when the run ends. A failed write is logged and the run
goes on: tracing never changes what an agent decides, and never stops it. With no run open
(evals, the CLI), nothing is kept.

Also what is safe to keep or send: `private` hides addresses (they never reach a model,
NFR-14); `short` hides secrets too and cuts long text.
"""

import json
import logging
import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from wattsitter import store

IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
MAC = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b")
SECRET = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}|\bBearer\s+\S+", re.IGNORECASE)  # API keys
NAMED = re.compile(  # the value after key=, token: or "password": (JSON too)
    r'\b((?:api[_-]?key|key|token|secret|password)"?\s*[=:]\s*"?)[^\s",}]+', re.IGNORECASE
)
TEXT_MAX = 400  # a step's input or output is cut after this many characters
STOPPED = {"Unreachable": "waiting for the AI", "OverBudget": "over budget"}  # else "failed"
log = logging.getLogger(__name__)
perf = time.perf_counter  # the clock for lengths; a test can swap it


def private(text: str) -> str:
    """Hide IP and MAC addresses: they never reach a model (NFR-14)."""
    return MAC.sub("[mac]", IP.sub("[ip]", text))


def short(value: object) -> str:
    """Text safe to keep and show: addresses and secrets hidden, cut at TEXT_MAX."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = NAMED.sub(r"\1[secret]", SECRET.sub("[secret]", private(text)))
    return text if len(text) <= TEXT_MAX else text[:TEXT_MAX] + "…"


def text_of(content: Any, only_text: bool = False) -> str:  # noqa: ANN401 (stored JSON)
    """Content blocks as plain text: words, tool calls and tool results; thinking left out.
    Anything else shows as its JSON. only_text: the words alone."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return json.dumps(content, ensure_ascii=False)
    out: list[str] = []
    for b in content:
        kind = b.get("type") if isinstance(b, dict) else None
        if kind == "text":
            out.append(str(b.get("text", "")))
        elif only_text or kind == "thinking":
            continue
        elif kind == "tool_use":
            out.append(f"{b.get('name', '?')} {json.dumps(b.get('input', {}), ensure_ascii=False)}")
        elif kind == "tool_result":
            body = b.get("content", "")
            out.append("[tool result] " + (body if isinstance(body, str) else json.dumps(body)))
        else:
            out.append(json.dumps(b, ensure_ascii=False))
    return "\n".join(out)


@dataclass
class Mark:
    """What a step found: its output and how it ended. Set by the code inside the step."""

    output: str = ""
    status: str = "ok"  # ok, error or blocked

    def done(self, output: str, *, error: bool = False) -> None:
        self.output, self.status = output, "error" if error else "ok"

    def blocked(self, why: str) -> None:
        """A check that stopped something; "" means it passed."""
        self.output, self.status = (why, "blocked") if why else ("passed", "ok")


@dataclass
class Trace:
    """One run in progress. outcome and repeats are set by the agent's code as it goes."""

    db: sqlite3.Connection
    site_id: int
    run_id: str
    agent: str
    cause: str
    at: datetime
    t0: float
    outcome: str = ""
    repeats: str = ""
    steps: list[store.StepRow] = field(default_factory=list[store.StepRow])
    busy: bool = False  # a step is open: one inside it is not kept

    def add(self, kind: str, name: str, start: float, ms: int, *, given: object = "",
            output: object = "", status: str = "ok", call_id: int | None = None
            ) -> None:  # fmt: skip
        try:
            at = max(0, round((start - self.t0) * 1000))
            self.steps.append(store.StepRow(len(self.steps) + 1, kind, name, at, ms, call_id,
                                            status, short(given), short(output)))  # fmt: skip
        except Exception as err:  # never break the run for its trace
            log.warning("a step of run %s not kept: %s: %s", self.run_id, type(err).__name__, err)


_open: ContextVar[Trace | None] = ContextVar("trace", default=None)


def current() -> Trace | None:
    """The run open in this thread, if any."""
    return _open.get()


@contextmanager
def run(db: sqlite3.Connection, *, site_id: int, run_id: str, agent: str, cause: str,
        now: datetime, signal: object = "") -> Iterator[Trace]:  # fmt: skip
    """One agent run. Its first step is the trigger: cause, with the signal as its input.
    An error inside still keeps the steps (outcome from STOPPED) and goes on up."""
    t = Trace(db, site_id, run_id, agent, cause, now, perf())
    t.add("trigger", cause, t.t0, 0, given=signal)
    token = _open.set(t)
    try:
        yield t
    except BaseException as err:
        t.outcome = t.outcome or STOPPED.get(type(err).__name__, "failed")
        raise
    finally:
        _open.reset(token)
        _save(t, max(1, round((perf() - t.t0) * 1000)))


def _save(t: Trace, ms: int) -> None:
    ms = max([ms, *(s.at_ms + s.ms for s in t.steps)])  # a step's rounding never spills over
    try:
        store.add_trace(t.db, site_id=t.site_id, run_id=t.run_id, agent=t.agent, cause=t.cause,
                        outcome=t.outcome, repeats=t.repeats, at=t.at, ms=ms,
                        steps=t.steps)  # fmt: skip
    except Exception as err:  # never break the run for its trace
        log.warning("steps of run %s not saved: %s: %s", t.run_id, type(err).__name__, err)


@contextmanager
def step(kind: str, name: str, given: object = "") -> Iterator[Mark]:
    """Time one step of the open run. With no run open, or inside another step, it is not
    kept. An error inside marks it and goes on up."""
    t, mark = current(), Mark()
    if t is None or t.busy:
        yield mark
        return
    t.busy, start = True, perf()
    try:
        yield mark
    except BaseException as err:
        mark.done(f"{type(err).__name__}: {err}", error=True)
        raise
    finally:
        t.busy = False
        t.add(kind, name, start, round((perf() - start) * 1000), given=given, output=mark.output,
              status=mark.status)  # fmt: skip


def note(kind: str, name: str, *, given: object = "", output: object = "",
         status: str = "ok") -> None:  # fmt: skip
    """A step that takes no time, like a skip or a saved question."""
    if (t := current()) is not None and not t.busy:
        t.add(kind, name, perf(), 0, given=given, output=output, status=status)


def model(call_id: int, *, start: float, ms: int, given: object, output: object,
          ok: bool) -> None:  # fmt: skip
    """A model call, already in llm_calls as call_id (its tokens and cost live there)."""
    if (t := current()) is not None and not t.busy:
        t.add("model", "model", start, ms, given=given, output=output,
              status="ok" if ok else "error", call_id=call_id)  # fmt: skip


def outcome(text: str, *, repeats: str = "") -> None:
    """What came of the open run, and the earlier run it repeats, if any."""
    if (t := current()) is not None:
        t.outcome, t.repeats = text, repeats or t.repeats

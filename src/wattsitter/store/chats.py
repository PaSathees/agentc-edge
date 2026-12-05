"""Model calls, chats and their turns, and the traces of agent runs."""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from wattsitter.store._sql import _utc


def add_llm_call(
    db: sqlite3.Connection, *, site_id: int, at: datetime, run_id: str, agent: str, model: str,
    prompt_version: str, prompt: str, output: str | None, tokens_in: int | None,
    tokens_out: int | None, usd: float | None, latency_ms: int,
) -> int:  # fmt: skip
    """Save the trace of one model call (FR-27); return its id. output None = the call failed."""
    with db:
        (cid,) = db.execute(
            "INSERT INTO llm_calls (site_id, run_id, agent, model, prompt_version, prompt, output,"
            " tokens_in, tokens_out, usd, latency_ms, ts_utc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (site_id, run_id, agent, model, prompt_version, prompt, output, tokens_in, tokens_out,
             usd, latency_ms, _utc(at)),
        ).fetchone()  # fmt: skip
    return cid


def llm_usd(
    db: sqlite3.Connection, *, site_id: int, since: datetime | None = None,
    run_id: str | None = None,
) -> float:  # fmt: skip
    """USD spent on model calls: since a time, in one run, or both (FR-28 budget)."""
    sql = """SELECT COALESCE(SUM(usd), 0) FROM llm_calls WHERE site_id = ?
             AND ts_utc >= COALESCE(?, ts_utc) AND run_id = COALESCE(?, run_id)"""
    after = _utc(since) if since else None
    (usd,) = db.execute(sql, (site_id, after, run_id)).fetchone()
    return usd


def ai_down_since(db: sqlite3.Connection, *, site_id: int) -> datetime | None:
    """When the model calls started failing (see ai_down)."""
    down = ai_down(db, site_id=site_id)
    return down[1] if down else None


def ai_down(db: sqlite3.Connection, *, site_id: int) -> tuple[int, datetime, datetime] | None:
    """The first failed call after the newest one that worked, its time, and the time of the
    second failure (when it became an outage: one timeout is not one). None while the
    newest call worked, or before any call."""
    sql = """SELECT id, ts_utc FROM llm_calls
             WHERE site_id = ? AND output IS NULL
             AND ts_utc > COALESCE((SELECT MAX(ts_utc) FROM llm_calls
                                    WHERE site_id = ? AND output IS NOT NULL), '')
             ORDER BY ts_utc, id LIMIT 2"""
    rows = db.execute(sql, (site_id, site_id)).fetchall()
    if len(rows) < 2:  # noqa: PLR2004
        return None
    return rows[0][0], datetime.fromisoformat(rows[0][1]), datetime.fromisoformat(rows[1][1])


CallRow = tuple[int, str, str, str, int | None, int | None, float | None, int, str, bool]


def llm_calls(db: sqlite3.Connection, *, site_id: int, since: datetime) -> list[CallRow]:
    """Model calls since a time, oldest first, without prompt and output (Activity, S3b-4):
    (id, run_id, agent, model, tokens_in, tokens_out, usd, latency_ms, ts_utc, worked)."""
    sql = """SELECT id, run_id, agent, model, tokens_in, tokens_out, usd, latency_ms, ts_utc,
                    output IS NOT NULL FROM llm_calls
             WHERE site_id = ? AND ts_utc >= ? ORDER BY ts_utc, id"""
    rows = db.execute(sql, (site_id, _utc(since)))
    return [(*row[:9], bool(row[9])) for row in rows]


def run_calls(
    db: sqlite3.Connection, *, site_id: int, run_id: str
) -> list[tuple[CallRow, str, str | None]]:
    """One run's calls, oldest first, each with its prompt and output (the run page)."""
    sql = """SELECT id, run_id, agent, model, tokens_in, tokens_out, usd, latency_ms, ts_utc,
                    output IS NOT NULL, prompt, output FROM llm_calls
             WHERE site_id = ? AND run_id = ? ORDER BY ts_utc, id"""
    rows = db.execute(sql, (site_id, run_id))
    return [((*row[:9], bool(row[9])), row[10], row[11]) for row in rows]


def llm_prompts(db: sqlite3.Connection, *, call_ids: list[int]) -> dict[int, str]:
    """Some calls' prompts by id, as saved (JSON: system and messages)."""
    found: dict[int, str] = {}
    for i in range(0, len(call_ids), 500):  # SQLite caps the number of ? in one query
        part = call_ids[i : i + 500]
        sql = f"SELECT id, prompt FROM llm_calls WHERE id IN ({', '.join('?' * len(part))})"
        found.update(db.execute(sql, part).fetchall())
    return found


def llm_call_at(db: sqlite3.Connection, *, site_id: int, call_id: int) -> datetime | None:
    """When one call of this site was made; None if there is no such call."""
    sql = "SELECT ts_utc FROM llm_calls WHERE id = ? AND site_id = ?"
    row = db.execute(sql, (call_id, site_id)).fetchone()
    return datetime.fromisoformat(row[0]) if row else None


def open_chat(db: sqlite3.Connection, *, site_id: int, mac: str, kind: str, now: datetime) -> int:
    """The plug's open chat of this kind, or a new one. Returns its id."""
    with db:
        row = db.execute("SELECT id FROM chats WHERE plug_mac = ? AND kind = ? AND status = 'open'"
                         " ORDER BY id DESC LIMIT 1", (mac, kind)).fetchone()  # fmt: skip
        if row:
            return row[0]
        cur = db.execute("INSERT INTO chats (site_id, plug_mac, kind, created) VALUES (?, ?, ?, ?)",
                         (site_id, mac, kind, _utc(now)))  # fmt: skip
    return cur.lastrowid or 0


def open_review(db: sqlite3.Connection, *, site_id: int, plan_id: int, item_id: int | None,
                now: datetime) -> int:  # fmt: skip
    """The open review chat for one plan item, or for the whole plan (item_id None), or a
    new one. Returns its id."""
    with db:
        row = db.execute("SELECT id FROM chats WHERE kind = 'review' AND status = 'open'"
                         " AND plan_id = ? AND item_id IS ? ORDER BY id DESC LIMIT 1",
                         (plan_id, item_id)).fetchone()  # fmt: skip
        if row:
            return row[0]
        cur = db.execute("INSERT INTO chats (site_id, kind, created, plan_id, item_id)"
                         " VALUES (?, 'review', ?, ?, ?)",
                         (site_id, _utc(now), plan_id, item_id))  # fmt: skip
    return cur.lastrowid or 0


def open_assistant(db: sqlite3.Connection, *, site_id: int, now: datetime) -> int:
    """The site's open Assistant chat, or a new one. Returns its id. The look and the new
    chat are one step, so two pages opened at once share one chat."""
    db.execute("BEGIN IMMEDIATE")
    try:
        sql = """SELECT id FROM chats WHERE kind = 'assistant' AND status = 'open'
                 AND site_id = ? ORDER BY id DESC LIMIT 1"""
        row = db.execute(sql, (site_id,)).fetchone()
        found = row[0] if row else db.execute(
            "INSERT INTO chats (site_id, kind, created) VALUES (?, 'assistant', ?)",
            (site_id, _utc(now))).lastrowid or 0  # fmt: skip
        db.commit()
    except BaseException:  # pragma: no cover (a failed insert: nothing half done)
        db.rollback()
        raise
    return found


def last_turn_at(db: sqlite3.Connection, *, chat_id: int) -> datetime | None:
    """When the chat's newest message was written; None for an empty chat."""
    row = db.execute("SELECT MAX(ts_utc) FROM chat_turns WHERE chat_id = ?", (chat_id,)).fetchone()
    return datetime.fromisoformat(row[0]) if row[0] else None


def past_assistant(db: sqlite3.Connection, *, site_id: int, limit: int = 5
                   ) -> list[tuple[int, str, str]]:  # fmt: skip
    """The newest closed Assistant chats the owner asked something in: (id, created, the
    first question), newest first. The Ask tab lists them as "Recent"."""
    sql = """SELECT c.id, c.created, (SELECT t.text FROM chat_turns t WHERE t.chat_id = c.id
                                      AND t.role = 'owner' ORDER BY t.id LIMIT 1) AS q
             FROM chats c WHERE c.kind = 'assistant' AND c.status = 'closed'
             AND c.site_id = ? AND q IS NOT NULL ORDER BY c.id DESC LIMIT ?"""
    return [(i, at, q) for i, at, q in db.execute(sql, (site_id, limit))]


def reopen_assistant(db: sqlite3.Connection, *, site_id: int, chat_id: int) -> None:
    """A past chat becomes the open one again (F9); the chat that was open is closed. One
    step, so the site never has two open chats. Its old draft goes: it may be days old."""
    with db:
        db.execute("""UPDATE chats SET status = 'closed' WHERE kind = 'assistant'
                      AND status = 'open' AND site_id = ? AND id != ?""",
                   (site_id, chat_id))  # fmt: skip
        db.execute("""UPDATE chats SET status = 'open', draft = NULL WHERE kind = 'assistant'
                      AND status = 'closed' AND site_id = ? AND id = ?""",
                   (site_id, chat_id))  # fmt: skip


def add_turn(db: sqlite3.Connection, *, chat_id: int, site_id: int, role: str, text: str,
             now: datetime, steps: Sequence[str] = (), run_id: str = "") -> int:  # fmt: skip
    """One message. An agent's answer keeps the tools it used and its run."""
    with db:
        at = _utc(now)
        row = (chat_id, site_id, role, text, at, json.dumps(list(steps)), run_id)
        cur = db.execute("INSERT INTO chat_turns (chat_id, site_id, role, text, ts_utc, steps,"
                         " run_id) VALUES (?, ?, ?, ?, ?, ?, ?)", row)  # fmt: skip
    return cur.lastrowid or 0


def turns(db: sqlite3.Connection, *, chat_id: int) -> list[tuple[int, str, str]]:
    """A chat's messages as (id, role, text), oldest first."""
    sql = "SELECT id, role, text FROM chat_turns WHERE chat_id = ? ORDER BY id"
    return [tuple(r) for r in db.execute(sql, (chat_id,))]  # type: ignore[misc]


@dataclass(frozen=True)
class ChatTurn:
    """One message as the page shows it."""

    role: str  # owner or agent
    text: str
    steps: tuple[str, ...] = ()  # the tools the agent used, in order
    run_id: str = ""  # its run on the Activity page; "": none


def chat_log(db: sqlite3.Connection, *, chat_id: int) -> list[ChatTurn]:
    """A chat's messages with their steps and runs, oldest first."""
    sql = "SELECT role, text, steps, run_id FROM chat_turns WHERE chat_id = ? ORDER BY id"
    return [ChatTurn(role, text, tuple(json.loads(steps)), run_id)
            for role, text, steps, run_id in db.execute(sql, (chat_id,))]  # fmt: skip


def run_seconds(db: sqlite3.Connection, *, site_id: int, run_ids: Sequence[str]
                ) -> dict[str, float]:  # fmt: skip
    """Each run's model time in seconds, the sum of its calls; a run with no calls is left out."""
    if not run_ids:
        return {}
    marks = ", ".join("?" * len(run_ids))  # a chat holds far fewer than SQLite's 999
    sql = f"""SELECT run_id, SUM(latency_ms) FROM llm_calls WHERE site_id = ?
               AND run_id IN ({marks}) GROUP BY run_id"""
    return {run: round(ms / 1000, 1) for run, ms in db.execute(sql, (site_id, *run_ids))}


@dataclass(frozen=True)
class StepRow:
    """One step of a run (ADR-012). at_ms: from the run's start. call_id: its llm_calls row,
    for a model step. given and output: short, with addresses and secrets hidden."""

    seq: int
    kind: str  # trigger, model, tool, check, send or skip
    name: str
    at_ms: int
    ms: int
    call_id: int | None
    status: str  # ok, error or blocked
    given: str
    output: str


@dataclass(frozen=True)
class TraceRow:
    """One try of a run, with its steps (empty when listed without them)."""

    id: int
    run_id: str
    agent: str
    cause: str
    outcome: str
    repeats: str  # the run a skipped run repeats; "" if none
    at: datetime
    ms: int
    steps: tuple[StepRow, ...] = ()


TRACE_FIELDS = "id, run_id, agent, cause, outcome, repeats, ts_utc, ms"


STEP_FIELDS = "seq, kind, name, at_ms, ms, call_id, status, given, output"


def add_trace(
    db: sqlite3.Connection, *, site_id: int, run_id: str, agent: str, cause: str, outcome: str,
    repeats: str, at: datetime, ms: int, steps: Sequence[StepRow],
) -> int:  # fmt: skip
    """Keep one run try and all its steps, in one transaction; return its id."""
    with db:
        (tid,) = db.execute(
            "INSERT INTO traces (site_id, run_id, agent, cause, outcome, repeats, ts_utc, ms)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (site_id, run_id, agent, cause, outcome, repeats, _utc(at), ms),
        ).fetchone()
        db.executemany(
            f"INSERT INTO steps (trace_id, {STEP_FIELDS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(tid, *(getattr(s, f) for f in STEP_FIELDS.split(", "))) for s in steps],
        )
    return tid


def _trace(row: tuple[Any, ...], steps: tuple[StepRow, ...] = ()) -> TraceRow:
    tid, run, agent, cause, outcome, repeats, ts, ms = row
    return TraceRow(tid, run, agent, cause, outcome, repeats, datetime.fromisoformat(ts), ms, steps)


def run_traces(db: sqlite3.Connection, *, site_id: int, run_id: str) -> list[TraceRow]:
    """Every try of one run, oldest first, each with its steps in order."""
    sql = f"SELECT {TRACE_FIELDS} FROM traces WHERE site_id = ? AND run_id = ? ORDER BY ts_utc, id"
    found = []
    for row in db.execute(sql, (site_id, run_id)).fetchall():
        rows = db.execute(f"SELECT {STEP_FIELDS} FROM steps WHERE trace_id = ? ORDER BY seq",
                          (row[0],))  # fmt: skip
        found.append(_trace(row, tuple(StepRow(*s) for s in rows)))
    return found


def traces_since(db: sqlite3.Connection, *, site_id: int, since: datetime) -> list[TraceRow]:
    """Run tries since a time, oldest first, without their steps (the Activity list)."""
    sql = f"""SELECT {TRACE_FIELDS} FROM traces WHERE site_id = ? AND ts_utc >= ?
              ORDER BY ts_utc, id"""
    return [_trace(r) for r in db.execute(sql, (site_id, _utc(since)))]


def prune_traces(db: sqlite3.Connection, *, site_id: int, before: datetime) -> int:
    """Delete the run tries older than `before`, with their steps; return how many."""
    old = "SELECT id FROM traces WHERE site_id = ? AND ts_utc < ?"
    args = (site_id, _utc(before))
    with db:
        db.execute(f"DELETE FROM steps WHERE trace_id IN ({old})", args)
        return db.execute("DELETE FROM traces WHERE site_id = ? AND ts_utc < ?", args).rowcount


def set_focus(db: sqlite3.Connection, *, chat_id: int, mac: str | None) -> None:
    """The device an Ask chat is about; None: any device."""
    with db:
        db.execute("UPDATE chats SET plug_mac = ? WHERE id = ?", (mac, chat_id))


def set_draft(db: sqlite3.Connection, *, chat_id: int, draft: dict[str, Any] | None) -> None:
    with db:
        db.execute("UPDATE chats SET draft = ? WHERE id = ?",
                   (json.dumps(draft) if draft is not None else None, chat_id))  # fmt: skip


@dataclass(frozen=True)
class Chat:
    plug_mac: str  # "" for a review chat
    status: str  # open, saved or closed
    draft: dict[str, Any] | None  # what the agent proposed last; None: none yet
    reads: tuple[tuple[str, str], ...] = ()  # (what it asked a tool, the result), oldest first
    plan_id: int | None = None  # a review chat's plan
    item_id: int | None = None  # a review chat's item; None: the whole plan
    kind: str = ""  # setup, review or assistant
    site_id: int = 0


def chat(db: sqlite3.Connection, *, chat_id: int) -> Chat | None:
    """One chat, or None."""
    sql = ("SELECT plug_mac, status, draft, reads, plan_id, item_id, kind, site_id FROM chats"
           " WHERE id = ?")  # fmt: skip
    if (row := db.execute(sql, (chat_id,)).fetchone()) is None:
        return None
    reads = tuple((a, r) for a, r in json.loads(row[3])) if row[3] else ()
    return Chat(row[0] or "", row[1], json.loads(row[2]) if row[2] else None, reads, row[4],
                row[5], row[6], row[7])  # fmt: skip


def clear_reads(db: sqlite3.Connection, *, chat_id: int) -> None:
    """Forget what the agent read in this chat: after a tap changed the house, it reads again."""
    with db:
        db.execute("UPDATE chats SET reads = NULL WHERE id = ?", (chat_id,))


def add_reads(db: sqlite3.Connection, *, chat_id: int, reads: Sequence[tuple[str, str]]) -> None:
    """Keep what the agent read in this chat, so its next reply has it without reading again."""
    if not reads:
        return
    with db:
        (raw,) = db.execute("SELECT reads FROM chats WHERE id = ?", (chat_id,)).fetchone()
        kept = [*(json.loads(raw) if raw else []), *(list(r) for r in reads)]
        db.execute("UPDATE chats SET reads = ? WHERE id = ?", (json.dumps(kept), chat_id))


def close_chat(db: sqlite3.Connection, *, chat_id: int, status: str) -> None:
    """saved: the owner saved the draft. closed: started again, or left."""
    with db:
        db.execute(
            "UPDATE chats SET status = ? WHERE id = ? AND status = 'open'", (status, chat_id)
        )

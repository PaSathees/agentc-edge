"""The only module that runs SQL on app.db (decision ADR-006). Tables: docs/design/data.md.

Times are ISO 8601 text in UTC; profiles and timers use the site's local time.
JSON columns hold text written with json.dumps.
"""

import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from wattsitter.calc import ProfileHour
from wattsitter.devices.base import Automations, PlugRule, Timer
from wattsitter.house import SOURCES, Card, Habit
from wattsitter.owner import Choice, Decision, Question
from wattsitter.readings import utc_bounds
from wattsitter.watcher import Event

# 2: thresholds a row. 3: events.tries. 4: cards, habits. 5: automations. 6: questions.
# 7: questions.sent. 8: unused v1 tables dropped. 9: chats. 10: chats.reads. 11: plans
# 12: plan_items.was and becomes. 13: review chats (chats.plan_id, item_id), plan_items.reason
# 14: assistant chats. 15: groups, group_plugs. 16: habits.matched. 17: plan_items.wh, draws
# 18: chat_turns.steps, run_id. 19: traces, steps. 20: notices. 21: the new name in old notes
SCHEMA_VERSION = 21
UNUSED = ("writes", "proposals", "placements", "rules", "weather", "goals", "factors")

SCHEMA = """
-- One home or plant room; every other row belongs to one
CREATE TABLE IF NOT EXISTS sites (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    tz        TEXT NOT NULL
);
-- The hardware, keyed by MAC; name matches readings.plug in energy.db
CREATE TABLE IF NOT EXISTS plugs (
    mac         TEXT PRIMARY KEY,
    site_id     INTEGER NOT NULL REFERENCES sites(id),
    name        TEXT NOT NULL,
    ip          TEXT,
    first_seen  TEXT,
    last_seen   TEXT,
    reachable   INTEGER NOT NULL DEFAULT 1 CHECK (reachable IN (0, 1)),
    last_error  TEXT,
    timers_on   INTEGER CHECK (timers_on IN (0, 1))  -- the plug's global Timers switch
);
-- Last read of each plug's 16 Tasmota timers; fields as Tasmota names them
CREATE TABLE IF NOT EXISTS timers (
    site_id  INTEGER NOT NULL REFERENCES sites(id),
    plug_mac TEXT NOT NULL REFERENCES plugs(mac),
    slot     INTEGER NOT NULL CHECK (slot BETWEEN 1 AND 16),
    enable   INTEGER NOT NULL DEFAULT 0 CHECK (enable IN (0, 1)),
    mode     INTEGER NOT NULL DEFAULT 0 CHECK (mode IN (0, 1, 2)),
    time     TEXT NOT NULL DEFAULT '00:00',
    window   INTEGER NOT NULL DEFAULT 0 CHECK (window BETWEEN 0 AND 15),
    days     TEXT NOT NULL DEFAULT '0000000',
    repeat   INTEGER NOT NULL DEFAULT 1 CHECK (repeat IN (0, 1)),
    output   INTEGER NOT NULL DEFAULT 1,
    action   INTEGER NOT NULL DEFAULT 0 CHECK (action BETWEEN 0 AND 3),
    source   TEXT NOT NULL DEFAULT 'import' CHECK (source IN ('import', 'actuator', 'owner')),
    read_at  TEXT,
    PRIMARY KEY (plug_mac, slot)
);
-- Usual power per plug for each hour of the week (0 = Monday 00:00)
CREATE TABLE IF NOT EXISTS profiles (
    site_id   INTEGER NOT NULL REFERENCES sites(id),
    plug_mac  TEXT NOT NULL REFERENCES plugs(mac),
    hour      INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 167),
    median_w  REAL NOT NULL,
    on_share  REAL NOT NULL,
    days_used INTEGER NOT NULL,
    PRIMARY KEY (plug_mac, hour)
);
-- Values learned per plug, each with why (e.g. its standby level)
CREATE TABLE IF NOT EXISTS thresholds (
    site_id  INTEGER NOT NULL REFERENCES sites(id),
    plug_mac TEXT NOT NULL REFERENCES plugs(mac),
    name     TEXT NOT NULL,
    value    REAL NOT NULL,
    why      TEXT NOT NULL,
    at       TEXT NOT NULL,
    PRIMARY KEY (plug_mac, name)
);
-- The signals; dedupe (plug + kind + day) stops repeats
CREATE TABLE IF NOT EXISTS events (
    id        INTEGER PRIMARY KEY,
    site_id   INTEGER NOT NULL REFERENCES sites(id),
    kind      TEXT NOT NULL,
    plug_mac  TEXT REFERENCES plugs(mac),
    start_utc TEXT NOT NULL,
    facts     TEXT NOT NULL DEFAULT '{}',
    status    TEXT NOT NULL DEFAULT 'new',  -- new, done (looked at), skipped or parked
    tries     INTEGER NOT NULL DEFAULT 0,  -- failed attempts to answer it
    dedupe    TEXT NOT NULL UNIQUE
);
-- Append-only history of every change, by code, agent or owner
CREATE TABLE IF NOT EXISTS audit (
    id      INTEGER PRIMARY KEY,
    site_id INTEGER NOT NULL REFERENCES sites(id),
    ts_utc  TEXT NOT NULL,
    actor   TEXT NOT NULL CHECK (actor IN ('code', 'agent', 'owner')),
    action  TEXT NOT NULL,
    ref     TEXT,
    detail  TEXT NOT NULL DEFAULT '{}'
);
-- Every model call: prompt, output, tokens, cost (trace and budget)
CREATE TABLE IF NOT EXISTS llm_calls (
    id             INTEGER PRIMARY KEY,
    site_id        INTEGER NOT NULL REFERENCES sites(id),
    run_id         TEXT NOT NULL,
    agent          TEXT NOT NULL,
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    prompt         TEXT NOT NULL,
    output         TEXT,
    tokens_in      INTEGER,
    tokens_out     INTEGER,
    usd            REAL,
    latency_ms     INTEGER,
    ts_utc         TEXT NOT NULL
);
-- What the device on each plug is: the house model's card (FR-30). One row a plug
CREATE TABLE IF NOT EXISTS cards (
    plug_mac TEXT PRIMARY KEY REFERENCES plugs(mac),
    site_id  INTEGER NOT NULL REFERENCES sites(id),
    kind     TEXT NOT NULL,
    room     TEXT NOT NULL,
    what     TEXT NOT NULL,
    notes    TEXT NOT NULL,
    must_run INTEGER CHECK (must_run IN (0, 1)),  -- NULL: from the kind
    why      TEXT NOT NULL DEFAULT '{}',  -- JSON: timer slot -> what it is for
    updated  TEXT NOT NULL
);
-- What each plug does on its own besides timers: auto-off and rules; read with the timers
CREATE TABLE IF NOT EXISTS automations (
    plug_mac   TEXT PRIMARY KEY REFERENCES plugs(mac),
    site_id    INTEGER NOT NULL REFERENCES sites(id),
    auto_off_s REAL,  -- NULL: no auto-off
    rules      TEXT NOT NULL DEFAULT '[]',  -- JSON: [[n, on, text], ...]
    read_at    TEXT NOT NULL
);
-- What is normal for the owner, from their answers (FR-33); ended habits are kept
CREATE TABLE IF NOT EXISTS habits (
    id       INTEGER PRIMARY KEY,
    site_id  INTEGER NOT NULL REFERENCES sites(id),
    plug_mac TEXT NOT NULL REFERENCES plugs(mac),
    text     TEXT NOT NULL,
    days     TEXT NOT NULL,  -- 7 chars, Sunday first, as Tasmota
    start    TEXT NOT NULL,  -- local HH:MM
    end_hm   TEXT NOT NULL,  -- local HH:MM; earlier than start = the next day
    source   TEXT NOT NULL CHECK (source IN ('tap', 'chat', 'setup')),
    created  TEXT NOT NULL,
    ended    TEXT,  -- set when the owner ends it; NULL = active
    matched  INTEGER NOT NULL DEFAULT 0  -- signals it explained, so none was looked at
);
-- What the housemate asks or proposes, and the owner's answer (FR-36)
CREATE TABLE IF NOT EXISTS questions (
    id       INTEGER PRIMARY KEY,
    site_id  INTEGER NOT NULL REFERENCES sites(id),
    event_id INTEGER NOT NULL REFERENCES events(id),
    plug_mac TEXT NOT NULL REFERENCES plugs(mac),
    action   TEXT NOT NULL CHECK (action IN ('ask', 'propose')),
    text     TEXT NOT NULL,
    choices  TEXT NOT NULL,  -- JSON: [{label, does, off, on, days}, ...]
    status   TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'expired')),
    send_at  TEXT NOT NULL,  -- when it may reach the owner: at once, or 07:00 after the night
    created  TEXT NOT NULL,
    answer   INTEGER,  -- the choice picked, from 1
    answered TEXT,
    sent     TEXT  -- when it went to the phone; NULL: not yet
);
-- A conversation with the owner, e.g. the setup chat for one plug; the draft card waits
-- here until the owner saves it
CREATE TABLE IF NOT EXISTS chats (
    id       INTEGER PRIMARY KEY,
    site_id  INTEGER NOT NULL REFERENCES sites(id),
    plug_mac TEXT REFERENCES plugs(mac),  -- setup: its plug; assistant: the device it is about
    kind     TEXT NOT NULL CHECK (kind IN ('setup', 'review', 'assistant')),
    status   TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'saved', 'closed')),
    draft    TEXT,  -- JSON: what the agent proposed last (a card, or a plan change); NULL: none
    created  TEXT NOT NULL,
    reads    TEXT,  -- JSON: [[what it asked a tool, the result], ...], so it reads each once
    plan_id  INTEGER REFERENCES plans(id),  -- review: the plan talked over
    item_id  INTEGER REFERENCES plan_items(id)  -- review: the item; NULL: the whole plan
);
-- Each message in a chat, in order
CREATE TABLE IF NOT EXISTS chat_turns (
    id      INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL REFERENCES chats(id),
    site_id INTEGER NOT NULL REFERENCES sites(id),
    role    TEXT NOT NULL CHECK (role IN ('owner', 'agent')),
    text    TEXT NOT NULL,
    ts_utc  TEXT NOT NULL,
    steps   TEXT NOT NULL DEFAULT '[]',  -- JSON: the tools the agent used for this answer
    run_id  TEXT NOT NULL DEFAULT ''  -- its run in llm_calls; '': none (code wrote it)
);
-- The weekly Planner's plan (ADR-010): a few items, each one change to one plug's timers
CREATE TABLE IF NOT EXISTS plans (
    id       INTEGER PRIMARY KEY,
    site_id  INTEGER NOT NULL REFERENCES sites(id),
    week     TEXT NOT NULL,  -- the Monday the week planned from began (local date)
    summary  TEXT NOT NULL,  -- one or two sentences on the week, for the Sunday message
    created  TEXT NOT NULL,
    UNIQUE (site_id, week)
);
CREATE TABLE IF NOT EXISTS plan_items (
    id       INTEGER PRIMARY KEY,
    plan_id  INTEGER NOT NULL REFERENCES plans(id),
    site_id  INTEGER NOT NULL REFERENCES sites(id),
    plug_mac TEXT NOT NULL REFERENCES plugs(mac),
    change   TEXT NOT NULL,  -- JSON: planner.Change
    why      TEXT NOT NULL,  -- the Planner's reason, in the owner's words
    saving   TEXT NOT NULL,  -- what_if's text: the saving and the days in use
    ready    INTEGER NOT NULL DEFAULT 1,  -- 0: it cut real use, so only to talk over
    was      TEXT NOT NULL DEFAULT '',  -- the timer as it was when planned, in words
    becomes  TEXT NOT NULL DEFAULT '',  -- the timer after the change, in words
    reason   TEXT NOT NULL DEFAULT '',  -- the owner's reason for Not now, from the chat
    wh       INTEGER,  -- Wh a month it saves (net; below 0 it costs); NULL: not known
    draws    TEXT NOT NULL DEFAULT '',  -- the watts behind the saving, in words
    status   TEXT NOT NULL DEFAULT 'open'
             CHECK (status IN ('open', 'done', 'not_now', 'failed', 'expired')),
    decided  TEXT
);
-- The owner's groups on the Devices page, in their order (UI v2 S3b-2)
CREATE TABLE IF NOT EXISTS groups (
    id      INTEGER PRIMARY KEY,
    site_id INTEGER NOT NULL REFERENCES sites(id),
    name    TEXT NOT NULL,
    pos     INTEGER NOT NULL,
    UNIQUE (site_id, name)
);
-- Which group each plug is in: one row a plug, so a device is in one group only
CREATE TABLE IF NOT EXISTS group_plugs (
    plug_mac TEXT PRIMARY KEY REFERENCES plugs(mac),
    group_id INTEGER NOT NULL REFERENCES groups(id),
    pos      INTEGER NOT NULL
);
-- One try of an agent run: what started it, what came of it, how long (S6, ADR-012)
CREATE TABLE IF NOT EXISTS traces (
    id      INTEGER PRIMARY KEY,
    site_id INTEGER NOT NULL REFERENCES sites(id),
    run_id  TEXT NOT NULL,
    agent   TEXT NOT NULL,
    cause   TEXT NOT NULL,
    outcome TEXT NOT NULL DEFAULT '',
    repeats TEXT NOT NULL DEFAULT '',
    ts_utc  TEXT NOT NULL,
    ms      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS traces_run ON traces (site_id, run_id);
CREATE INDEX IF NOT EXISTS traces_time ON traces (site_id, ts_utc);
-- Its steps in order; a model step links its llm_calls row (tokens and cost live there)
CREATE TABLE IF NOT EXISTS steps (
    trace_id INTEGER NOT NULL REFERENCES traces(id) ON DELETE CASCADE,
    seq      INTEGER NOT NULL,
    kind     TEXT NOT NULL
             CHECK (kind IN ('trigger', 'model', 'tool', 'check', 'send', 'skip')),
    name     TEXT NOT NULL,
    at_ms    INTEGER NOT NULL,
    ms       INTEGER NOT NULL,
    call_id  INTEGER,
    status   TEXT NOT NULL CHECK (status IN ('ok', 'error', 'blocked')),
    given    TEXT NOT NULL DEFAULT '',
    output   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (trace_id, seq)
);
-- Each thing Wattsitter told the owner (UI v2 S6b): the bell and the Notifications page
CREATE TABLE IF NOT EXISTS notices (
    id       INTEGER PRIMARY KEY,
    site_id  INTEGER NOT NULL REFERENCES sites(id),
    at       TEXT NOT NULL,  -- when it reaches the owner (UTC); a question's send_at
    kind     TEXT NOT NULL CHECK (kind IN ('ask', 'alert', 'plan', 'note')),
    agent    TEXT NOT NULL,  -- housemate, planner or hub: the animal shown
    plug_mac TEXT,  -- the device it is about; NULL for the whole home
    title    TEXT NOT NULL DEFAULT '',  -- '': the device's name
    text     TEXT NOT NULL,
    link     TEXT NOT NULL DEFAULT '',  -- the page it opens
    ref      TEXT NOT NULL,  -- question:N, audit:N, plan:WEEK, outage:KEY
    phone    TEXT NOT NULL DEFAULT '' CHECK (phone IN ('', 'sent', 'app')),  -- '': not yet
    read     TEXT,  -- when the owner read it (UTC)
    UNIQUE (site_id, ref)
);
-- Shadow mode, pause, caps; key-value
CREATE TABLE IF NOT EXISTS settings (
    site_id INTEGER NOT NULL REFERENCES sites(id),
    key     TEXT NOT NULL,
    value   TEXT NOT NULL,
    PRIMARY KEY (site_id, key)
);
"""


def open_app(path: str | Path) -> sqlite3.Connection:
    """Open app.db as it is, with no schema change: for each web request."""
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA busy_timeout = 5000")
    return db


def connect(path: str | Path) -> sqlite3.Connection:
    """Open app.db, creating any missing table. Safe to call on every start."""
    db = open_app(path)
    db.execute("PRAGMA journal_mode = WAL")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == 1:
        db.execute("DROP TABLE IF EXISTS thresholds")  # version 1's shape; never written to
    if version < 8:  # version 1 tables, never used now; Phase 4 adds back what it needs
        for table in UNUSED:
            db.execute(f"DROP TABLE IF EXISTS {table}")
    if _old_chats(db):  # before 14: a CHECK can change only by a new table
        _rebuild_chats(db)
    db.executescript(SCHEMA)
    if 0 < version < 20:  # noqa: PLR2004
        _copy_notices(db)  # 20; the version goes up only after it, so a failed copy runs again
    if 0 < version < 21:  # noqa: PLR2004
        _new_name_in_notes(db)  # 21
    if "tries" not in [col[1] for col in db.execute("PRAGMA table_info(events)")]:
        db.execute("ALTER TABLE events ADD COLUMN tries INTEGER NOT NULL DEFAULT 0")  # before 3
    if "sent" not in [col[1] for col in db.execute("PRAGMA table_info(questions)")]:
        db.execute("ALTER TABLE questions ADD COLUMN sent TEXT")  # before 7
    if "ready" not in [col[1] for col in db.execute("PRAGMA table_info(plan_items)")]:
        db.execute("ALTER TABLE plan_items ADD COLUMN ready INTEGER NOT NULL DEFAULT 1")
    if "was" not in [col[1] for col in db.execute("PRAGMA table_info(plan_items)")]:
        db.execute("ALTER TABLE plan_items ADD COLUMN was TEXT NOT NULL DEFAULT ''")  # before 12
        db.execute("ALTER TABLE plan_items ADD COLUMN becomes TEXT NOT NULL DEFAULT ''")
    if "reason" not in [col[1] for col in db.execute("PRAGMA table_info(plan_items)")]:
        db.execute("ALTER TABLE plan_items ADD COLUMN reason TEXT NOT NULL DEFAULT ''")  # 13
    if "matched" not in [col[1] for col in db.execute("PRAGMA table_info(habits)")]:
        db.execute("ALTER TABLE habits ADD COLUMN matched INTEGER NOT NULL DEFAULT 0")  # 16
    if not {"wh", "draws"} <= set(_columns(db, "plan_items")):
        _add_wh(db)  # 17
    if not {"steps", "run_id"} <= set(_columns(db, "chat_turns")):
        _add_steps(db)  # 18
    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return db


def _new_name_in_notes(db: sqlite3.Connection) -> None:
    """Schema 21 (ADR-013): the timer notes the app wrote take the new name. Notes the owner
    wrote stay as they are."""
    old, new = "by AgentC after your tap", "by Wattsitter after your tap"
    with db:
        db.execute("UPDATE cards SET why = replace(why, ?, ?) WHERE instr(why, ?) > 0",
                   (old, new, old))  # fmt: skip


def _old_chats(db: sqlite3.Connection) -> bool:
    """An older chats table: without the review columns (13) or the assistant kind (14)."""
    row = db.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'chats'")
    sql = (row.fetchone() or [""])[0]
    return bool(sql) and ("plan_id" not in sql or "'assistant'" not in sql)


def _rebuild_chats(db: sqlite3.Connection) -> None:
    """Today's chats table, with every chat kept: SQLite's way to change a CHECK. All in one
    transaction, so a stop half way leaves the old table as it was."""
    db.execute("PRAGMA foreign_keys = OFF")  # chat_turns points at chats while it is swapped
    try:
        db.execute("BEGIN IMMEDIATE")  # a second process waits, then finds it done
        try:
            if _old_chats(db):
                start = SCHEMA.index("CREATE TABLE IF NOT EXISTS chats (")
                table = SCHEMA[start : SCHEMA.index("\n);", start) + 3]  # a comment has ");"
                db.execute("DROP TABLE IF EXISTS chats_new")
                db.execute(table.replace("IF NOT EXISTS chats", "chats_new"))
                have = [c[1] for c in db.execute("PRAGMA table_info(chats)")]
                cols = ", ".join(c for c in ("id", "site_id", "plug_mac", "kind", "status",
                                             "draft", "created", "reads", "plan_id",
                                             "item_id") if c in have)  # fmt: skip
                db.execute(f"INSERT INTO chats_new ({cols}) SELECT {cols} FROM chats")
                db.execute("DROP TABLE chats")
                db.execute("ALTER TABLE chats_new RENAME TO chats")
            db.commit()
        except BaseException:
            db.rollback()
            raise
    finally:
        db.execute("PRAGMA foreign_keys = ON")


def add_site(db: sqlite3.Connection, *, name: str, tz: str) -> int:
    """Return the site's id. Add the site the first time we see its name."""
    with db:
        row = db.execute("SELECT id FROM sites WHERE name = ?", (name,)).fetchone()
        if row is None:
            sql = "INSERT INTO sites (name, tz) VALUES (?, ?) RETURNING id"
            row = db.execute(sql, (name, tz)).fetchone()
    return row[0]


def site_id(db: sqlite3.Connection, *, name: str) -> int | None:
    """The site's id, or None if it is not there yet (or app.db is not made yet)."""
    try:
        row = db.execute("SELECT id FROM sites WHERE name = ?", (name,)).fetchone()
    except sqlite3.OperationalError:  # no tables yet: the jobs make them on their first start
        return None
    return row[0] if row else None


def plug_mac(db: sqlite3.Connection, *, name: str) -> str | None:
    """The MAC of the plug with this name, or None if we never reached it."""
    sql = "SELECT mac FROM plugs WHERE name = ? ORDER BY last_seen DESC LIMIT 1"
    row = db.execute(sql, (name,)).fetchone()
    return row[0] if row else None


def timers_on(db: sqlite3.Connection, *, mac: str) -> bool:
    """Is the plug's Timers switch on? If it is off, no timer on the plug fires.
    Not read yet counts as on: the import reads it on every pass."""
    row = db.execute("SELECT timers_on FROM plugs WHERE mac = ?", (mac,)).fetchone()
    return not row or row[0] is None or bool(row[0])


def plug_macs(db: sqlite3.Connection, *, site_id: int) -> dict[str, str]:
    """Every plug the app has reached: name -> MAC."""
    sql = "SELECT name, mac FROM plugs WHERE site_id = ? ORDER BY name"
    return dict(db.execute(sql, (site_id,)).fetchall())


def new_plugs(db: sqlite3.Connection, *, site_id: int, since: datetime) -> dict[str, str]:
    """Plugs first seen at or after `since`: name -> MAC. Times are compared as times, as
    a plug's first_seen keeps the offset it was written with."""
    sql = "SELECT name, mac, first_seen FROM plugs WHERE site_id = ? ORDER BY name"
    return {name: mac for name, mac, at in db.execute(sql, (site_id,))
            if at and datetime.fromisoformat(at) >= since}  # fmt: skip


def plug_seen(
    db: sqlite3.Connection, *, site_id: int, mac: str, name: str, ip: str,
    timers_on: bool, now: datetime,
) -> None:  # fmt: skip
    """Record a plug that answered: insert it, or update it and clear any error."""
    with db:
        db.execute(
            """INSERT INTO plugs (mac, site_id, name, ip, first_seen, last_seen, timers_on)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (mac) DO UPDATE SET name = excluded.name, ip = excluded.ip,
                 last_seen = excluded.last_seen, timers_on = excluded.timers_on,
                 reachable = 1, last_error = NULL""",
            (mac, site_id, name, ip, now.isoformat(), now.isoformat(), timers_on),
        )


def plug_failed(db: sqlite3.Connection, *, name: str, error: str) -> None:
    """Mark a known plug unreachable. A plug never seen has no MAC yet, so no row."""
    with db:
        db.execute("UPDATE plugs SET reachable = 0, last_error = ? WHERE name = ?", (error, name))


TIMER_FIELDS = "slot, enable, mode, time, window, days, repeat, output, action"


def save_timers(
    db: sqlite3.Connection, *, site_id: int, mac: str, timers: list[Timer], now: datetime
) -> None:
    """Replace a plug's stored timers with what was just read from it."""
    rows = [(site_id, mac, now.isoformat(), *_timer_values(t)) for t in timers]
    with db:  # one transaction: all 16 or none
        db.execute("DELETE FROM timers WHERE plug_mac = ?", (mac,))
        db.executemany(
            f"INSERT INTO timers (site_id, plug_mac, read_at, {TIMER_FIELDS})"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )


def load_timers(db: sqlite3.Connection, *, mac: str) -> list[Timer]:
    sql = f"SELECT {TIMER_FIELDS} FROM timers WHERE plug_mac = ? ORDER BY slot"
    return [
        Timer(slot, bool(en), mode, time, window, days, bool(rep), output, action)
        for slot, en, mode, time, window, days, rep, output, action in db.execute(sql, (mac,))
    ]


def _timer_values(t: Timer) -> tuple[int | str, ...]:
    return (t.slot, int(t.enable), t.mode, t.time, t.window, t.days, int(t.repeat),
            t.output, t.action)  # fmt: skip


PROFILE_FIELDS = "hour, median_w, on_share, days_used"


def save_profile(
    db: sqlite3.Connection, *, site_id: int, mac: str, profile: list[ProfileHour]
) -> None:
    """Replace a plug's stored profile with a freshly built one."""
    rows = [(site_id, mac, p.hour, p.median_w, p.on_share, p.days_used) for p in profile]
    with db:  # one transaction: the old profile or the new one, never a mix
        db.execute("DELETE FROM profiles WHERE plug_mac = ?", (mac,))
        db.executemany(
            f"INSERT INTO profiles (site_id, plug_mac, {PROFILE_FIELDS}) VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )


def load_profile(db: sqlite3.Connection, *, mac: str) -> list[ProfileHour]:
    sql = f"SELECT {PROFILE_FIELDS} FROM profiles WHERE plug_mac = ? ORDER BY hour"
    return [ProfileHour(*row) for row in db.execute(sql, (mac,))]


def save_learned(
    db: sqlite3.Connection, *, site_id: int, mac: str, values: dict[str, tuple[float, str]],
    at: datetime,
) -> None:  # fmt: skip
    """Replace a plug's learned policy values (name -> value, why). Empty: none learned."""
    when = at.astimezone(UTC).isoformat()
    rows = [(site_id, mac, name, v, why, when) for name, (v, why) in values.items()]
    with db:
        db.execute("DELETE FROM thresholds WHERE plug_mac = ?", (mac,))
        db.executemany("INSERT INTO thresholds VALUES (?, ?, ?, ?, ?, ?)", rows)


def learned(db: sqlite3.Connection, *, mac: str) -> dict[str, tuple[float, str]]:
    """A plug's learned policy values: name -> (value, why)."""
    sql = "SELECT name, value, why FROM thresholds WHERE plug_mac = ? ORDER BY name"
    return {name: (value, why) for name, value, why in db.execute(sql, (mac,))}


def add_audit(
    db: sqlite3.Connection, *, site_id: int, at: datetime, actor: str, action: str, ref: str,
    detail: dict[str, str],
) -> int:  # fmt: skip
    """Add a line to the history of changes, e.g. why a draft was blocked. Never edited.
    Returns its id. A note is also a notice for the owner, written with it."""
    with db:
        cur = db.execute(
            "INSERT INTO audit (site_id, ts_utc, actor, action, ref, detail)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (site_id, at.astimezone(UTC).isoformat(), actor, action, ref, json.dumps(detail)),
        )
        if action == "note":
            _note_notice(db, site_id, cur.lastrowid or 0, at, actor, ref, detail.get("text", ""))
    return cur.lastrowid or 0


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
             usd, latency_ms, at.astimezone(UTC).isoformat()),
        ).fetchone()  # fmt: skip
    return cid


def llm_usd(
    db: sqlite3.Connection, *, site_id: int, since: datetime | None = None,
    run_id: str | None = None,
) -> float:  # fmt: skip
    """USD spent on model calls: since a time, in one run, or both (FR-28 budget)."""
    sql = """SELECT COALESCE(SUM(usd), 0) FROM llm_calls WHERE site_id = ?
             AND ts_utc >= COALESCE(?, ts_utc) AND run_id = COALESCE(?, run_id)"""
    after = since.astimezone(UTC).isoformat() if since else None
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
    rows = db.execute(sql, (site_id, since.astimezone(UTC).isoformat()))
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


def last_actions(db: sqlite3.Connection, *, site_id: int, refs: list[str]) -> dict[str, str]:
    """The newest audit action of each ref (a run's id, e.g. event:12): what came of it."""
    found: dict[str, str] = {}
    for i in range(0, len(refs), 500):  # SQLite caps the number of ? in one query
        part = refs[i : i + 500]
        sql = f"""SELECT ref, action FROM audit WHERE site_id = ?
                  AND ref IN ({", ".join("?" * len(part))}) ORDER BY id"""
        found.update(db.execute(sql, (site_id, *part)).fetchall())
    return found


def events_since(
    db: sqlite3.Connection, *, site_id: int, kinds: tuple[str, ...], since: datetime
) -> list[tuple[int, Event]]:
    """Events of these kinds that started since a time, as (id, event), oldest first."""
    sql = f"""SELECT id, kind, plug_mac, start_utc, facts FROM events
              WHERE site_id = ? AND kind IN ({", ".join("?" * len(kinds))}) AND start_utc >= ?
              ORDER BY start_utc, id"""
    rows = db.execute(sql, (site_id, *kinds, since.astimezone(UTC).isoformat()))
    return [(eid, _event(*row)) for eid, *row in rows]


def events_by_id(db: sqlite3.Connection, *, site_id: int, ids: list[int]) -> dict[int, Event]:
    """Some events of this site by their ids."""
    found: dict[int, Event] = {}
    for i in range(0, len(ids), 500):  # SQLite caps the number of ? in one query
        part = ids[i : i + 500]
        sql = f"""SELECT id, kind, plug_mac, start_utc, facts FROM events
                  WHERE site_id = ? AND id IN ({", ".join("?" * len(part))})"""
        found.update((eid, _event(*row)) for eid, *row in db.execute(sql, (site_id, *part)))
    return found


def add_event(db: sqlite3.Connection, *, site_id: int, event: Event, dedupe: str) -> bool:
    """Save an event. False if one with the same key is already saved."""
    with db:
        cur = db.execute(
            "INSERT OR IGNORE INTO events (site_id, kind, plug_mac, start_utc, facts, dedupe)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (site_id, event.kind, event.plug_mac, event.start.astimezone(UTC).isoformat(),
             json.dumps(event.facts), dedupe),
        )  # fmt: skip
    return cur.rowcount == 1


def load_events(db: sqlite3.Connection, *, site_id: int) -> list[Event]:
    sql = "SELECT kind, plug_mac, start_utc, facts FROM events WHERE site_id = ? ORDER BY id"
    return [_event(*row) for row in db.execute(sql, (site_id,))]


def get_event(db: sqlite3.Connection, *, event_id: int) -> Event | None:
    """One event by its id."""
    sql = "SELECT kind, plug_mac, start_utc, facts FROM events WHERE id = ?"
    row = db.execute(sql, (event_id,)).fetchone()
    return _event(*row) if row else None


def new_events(db: sqlite3.Connection, *, site_id: int, kind: str) -> list[tuple[int, Event]]:
    """Events of one kind that nothing has handled yet, as (id, event), oldest first."""
    sql = """SELECT id, kind, plug_mac, start_utc, facts FROM events
             WHERE site_id = ? AND kind = ? AND status = 'new' ORDER BY id"""
    return [(eid, _event(*row)) for eid, *row in db.execute(sql, (site_id, kind))]


def event_done(db: sqlite3.Connection, *, event_id: int, status: str = "done",
               habit_id: int | None = None) -> None:  # fmt: skip
    """Mark a new event handled: done (looked at) or skipped. What came of it is in audit.
    A habit that explained it counts one more match, in the same transaction and only if
    the event was still new, so a second pass over the same event never counts it twice."""
    with db:
        sql = "UPDATE events SET status = ? WHERE id = ? AND status = 'new'"
        if db.execute(sql, (status, event_id)).rowcount and habit_id is not None:
            db.execute("UPDATE habits SET matched = matched + 1 WHERE id = ?", (habit_id,))


def recent_events(
    db: sqlite3.Connection, *, site_id: int, mac: str, kind: str, since: datetime
) -> list[tuple[int, str, Event]]:
    """This plug's events of one kind that started since `since`, as (id, status, event)."""
    sql = """SELECT id, status, kind, plug_mac, start_utc, facts FROM events
             WHERE site_id = ? AND plug_mac = ? AND kind = ? AND start_utc >= ? ORDER BY id"""
    rows = db.execute(sql, (site_id, mac, kind, since.astimezone(UTC).isoformat()))
    return [(eid, status, _event(*row)) for eid, status, *row in rows]


def event_failed(db: sqlite3.Connection, *, event_id: int, limit: int) -> bool:
    """Count one failed try. At `limit` tries the event is parked: no more tries. True if so."""
    with db:
        db.execute("UPDATE events SET tries = tries + 1 WHERE id = ?", (event_id,))
        db.execute("UPDATE events SET status = 'parked' WHERE id = ? AND tries >= ?",
                   (event_id, limit))  # fmt: skip
    (status,) = db.execute("SELECT status FROM events WHERE id = ?", (event_id,)).fetchone()
    return status == "parked"


def save_card(db: sqlite3.Connection, *, site_id: int, mac: str, card: Card, now: datetime) -> None:
    """Save the card for the device on a plug, replacing the one before."""
    must = None if card.must_run is None else int(card.must_run)
    with db:
        db.execute(
            "INSERT OR REPLACE INTO cards (plug_mac, site_id, kind, room, what, notes, must_run,"
            " why, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mac, site_id, card.kind, card.room, card.what, card.notes, must,
             json.dumps({str(k): v for k, v in card.why.items()}),
             now.astimezone(UTC).isoformat()),
        )  # fmt: skip


def load_card(db: sqlite3.Connection, *, mac: str) -> Card:
    """The plug's card; an empty one if the owner has said nothing yet."""
    sql = "SELECT kind, room, what, notes, must_run, why FROM cards WHERE plug_mac = ?"
    if (row := db.execute(sql, (mac,)).fetchone()) is None:
        return Card()
    kind, room, what, notes, must, why = row
    return Card(kind, room, what, notes, None if must is None else bool(must),
                {int(k): v for k, v in json.loads(why).items()})  # fmt: skip


def save_automations(
    db: sqlite3.Connection, *, site_id: int, mac: str, automations: Automations, now: datetime
) -> None:
    """Replace what was last read of the plug's own automations."""
    rules = json.dumps([[r.n, r.on, r.text] for r in automations.rules])
    with db:
        db.execute(
            "INSERT OR REPLACE INTO automations (plug_mac, site_id, auto_off_s, rules, read_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (mac, site_id, automations.auto_off_s, rules, now.astimezone(UTC).isoformat()),
        )


def load_automations(db: sqlite3.Connection, *, mac: str) -> Automations:
    """The plug's own automations as last read; none if never read."""
    sql = "SELECT auto_off_s, rules FROM automations WHERE plug_mac = ?"
    if (row := db.execute(sql, (mac,)).fetchone()) is None:
        return Automations(None, ())
    return Automations(row[0], tuple(PlugRule(n, on, text) for n, on, text in json.loads(row[1])))


def add_habit(
    db: sqlite3.Connection, *, site_id: int, mac: str, habit: Habit, now: datetime
) -> int:
    """Save a habit for a plug; return its id."""
    if habit.source not in SOURCES:
        raise ValueError(f"habit source must be one of {', '.join(SOURCES)}, not {habit.source!r}")
    with db:
        cur = db.execute(
            "INSERT INTO habits (site_id, plug_mac, text, days, start, end_hm, source, created)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (site_id, mac, habit.text, habit.days, habit.start, habit.end, habit.source,
             now.astimezone(UTC).isoformat()),
        )  # fmt: skip
    return cur.lastrowid or 0


def habits(db: sqlite3.Connection, *, mac: str) -> list[tuple[int, Habit]]:
    """A plug's active habits as (id, habit), oldest first."""
    sql = """SELECT id, text, days, start, end_hm, source, matched FROM habits
             WHERE plug_mac = ? AND ended IS NULL ORDER BY id"""
    return [(hid, Habit(*row)) for hid, *row in db.execute(sql, (mac,))]


def end_habit(db: sqlite3.Connection, *, habit_id: int, now: datetime) -> None:
    """The owner says a habit is no longer true. The row stays, for the audit trail."""
    with db:
        db.execute("UPDATE habits SET ended = ? WHERE id = ?",
                   (now.astimezone(UTC).isoformat(), habit_id))  # fmt: skip


def add_question(
    db: sqlite3.Connection, *, site_id: int, event_id: int, mac: str, decision: Decision,
    send_at: datetime, now: datetime,
) -> int | None:  # fmt: skip
    """Save an ask or a proposal for the owner; return its id. Its event is marked done in
    the same transaction, so a restart never asks about the same event twice. None: another
    run handled the event first, so nothing is saved."""
    choices = json.dumps([c.__dict__ for c in decision.choices])
    with db:
        taken = db.execute("UPDATE events SET status = 'done' WHERE id = ? AND status = 'new'",
                           (event_id,)).rowcount  # fmt: skip
        if taken == 0:
            return None
        cur = db.execute(
            "INSERT INTO questions (site_id, event_id, plug_mac, action, text, choices, send_at,"
            " created) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (site_id, event_id, mac, decision.action, decision.text, choices,
             send_at.astimezone(UTC).isoformat(), now.astimezone(UTC).isoformat()),
        )  # fmt: skip
        _add_notice(db, site_id, send_at, "ask", "housemate", f"question:{cur.lastrowid}",
                    decision.text, mac=mac, link=f"/activity/runs/event:{event_id}")  # fmt: skip
    return cur.lastrowid or 0


QUESTION = "SELECT id, event_id, plug_mac, action, text, choices, status, send_at, answer"


def questions(db: sqlite3.Connection, *, site_id: int, status: str | None = None) -> list[Question]:
    """Questions, oldest first: all of them, or one status."""
    sql = f"""{QUESTION} FROM questions
              WHERE site_id = ? AND status = COALESCE(?, status) ORDER BY id"""
    return [_question(*row) for row in db.execute(sql, (site_id, status))]


def get_question(db: sqlite3.Connection, *, question_id: int) -> Question | None:
    row = db.execute(f"{QUESTION} FROM questions WHERE id = ?", (question_id,)).fetchone()
    return _question(*row) if row else None


def count_questions(
    db: sqlite3.Connection, *, site_id: int, start: datetime, end: datetime,
    mac: str | None = None,
) -> int:  # fmt: skip
    """Questions due to reach the owner from start to end: all plugs, or one."""
    sql = """SELECT COUNT(*) FROM questions WHERE site_id = ? AND send_at >= ? AND send_at < ?
             AND plug_mac = COALESCE(?, plug_mac)"""
    return db.execute(sql, (site_id, *utc_bounds(start, end), mac)).fetchone()[0]


def answer_question(
    db: sqlite3.Connection, *, question_id: int, answer: int, now: datetime
) -> bool:
    """Record the answer if the question is still open. False if it was not (a second tap)."""
    with db:
        cur = db.execute("UPDATE questions SET status = 'answered', answer = ?, answered = ?"
                         " WHERE id = ? AND status = 'open'",
                         (answer, now.astimezone(UTC).isoformat(), question_id))  # fmt: skip
        if cur.rowcount == 1:
            _read_questions(db, now, "id = ?", (question_id,))
    return cur.rowcount == 1


def ask_again(db: sqlite3.Connection, *, question_id: int, at: datetime) -> None:
    """Remind later: the question is open again from `at`."""
    with db:
        db.execute("UPDATE questions SET status = 'open', send_at = ?, sent = NULL WHERE id = ?",
                   (at.astimezone(UTC).isoformat(), question_id))  # fmt: skip
        db.execute("""UPDATE notices SET at = ?, read = NULL, phone = '' WHERE ref = ?
                      AND site_id = (SELECT site_id FROM questions WHERE id = ?)""",
                   (at.astimezone(UTC).isoformat(), f"question:{question_id}",
                    question_id))  # fmt: skip


def expire_questions(db: sqlite3.Connection, *, site_id: int, before: datetime) -> int:
    """Open questions due before `before` are stale: expire them, and read their notices.
    How many."""
    stale = "site_id = ? AND status = 'open' AND send_at < ?"
    args = (site_id, before.astimezone(UTC).isoformat())
    with db:
        _read_questions(db, before, stale, args)
        cur = db.execute(f"UPDATE questions SET status = 'expired' WHERE {stale}", args)
    return cur.rowcount


def _question(qid: int, eid: int, mac: str, action: str, text: str, choices: str, status: str,
              send_at: str, answer: int | None) -> Question:  # fmt: skip
    d = Decision(action, text, tuple(Choice(**c) for c in json.loads(choices)))
    return Question(qid, eid, mac, d, status, datetime.fromisoformat(send_at), answer)


def due_questions(db: sqlite3.Connection, *, site_id: int, now: datetime) -> list[Question]:
    """Open questions due by now and not sent yet, oldest first."""
    sql = f"""{QUESTION} FROM questions WHERE site_id = ? AND status = 'open' AND sent IS NULL
              AND send_at <= ? ORDER BY id"""
    return [_question(*row) for row in db.execute(sql, (site_id, now.astimezone(UTC).isoformat()))]


def mark_sent(db: sqlite3.Connection, *, question_ids: list[int], now: datetime) -> None:
    with db:
        db.executemany("UPDATE questions SET sent = ? WHERE id = ?",
                       [(now.astimezone(UTC).isoformat(), q) for q in question_ids])  # fmt: skip


def close_question(db: sqlite3.Connection, *, question_id: int) -> None:
    """Expire one open question: it no longer needs an answer (e.g. off by morning)."""
    with db:
        cur = db.execute("UPDATE questions SET status = 'expired' WHERE id = ? AND status = 'open'",
                         (question_id,))  # fmt: skip
        if cur.rowcount:
            row = db.execute("SELECT send_at FROM questions WHERE id = ?", (question_id,))
            _read_questions(db, datetime.fromisoformat(row.fetchone()[0]), "id = ?",
                            (question_id,))  # fmt: skip


def audit_since(
    db: sqlite3.Connection, *, site_id: int, action: str, since: datetime
) -> list[dict[str, str]]:
    """The detail of each audit row of one action since a time, oldest first."""
    sql = """SELECT detail FROM audit WHERE site_id = ? AND action = ? AND ts_utc >= ?
             ORDER BY id"""
    rows = db.execute(sql, (site_id, action, since.astimezone(UTC).isoformat()))
    return [json.loads(d) for (d,) in rows]


def audited(db: sqlite3.Connection, *, action: str, ref: str) -> bool:
    """Is there an audit row of this action about this ref? (Why a question closed: a
    question's ref holds its id, so it names one site's row.)"""
    sql = "SELECT 1 FROM audit WHERE action = ? AND ref = ? LIMIT 1"
    return db.execute(sql, (action, ref)).fetchone() is not None


def notes_since(
    db: sqlite3.Connection, *, site_id: int, since: datetime
) -> list[tuple[datetime, str | None, str, str, str | None, str]]:
    """Notes and ignores since a time, oldest first, as (when, the plug's mac or None, text,
    who wrote it, what it names, note or ignore). An agent's note names its event (also its
    run's id, F10), the Actuator's its plug, and the goal job's the site. Who: "agent" (the
    housemate) or "code" (the hub)."""
    sql = """SELECT a.ts_utc, COALESCE(e.plug_mac, p.mac), json_extract(a.detail, '$.text'),
                    a.actor, a.ref, a.action
             FROM audit a
             LEFT JOIN events e ON a.ref = 'event:' || e.id
             LEFT JOIN plugs p ON a.ref = 'plug:' || p.name AND p.site_id = a.site_id
             WHERE a.site_id = ? AND a.action IN ('note', 'ignore') AND a.ts_utc >= ?
             ORDER BY a.id"""
    rows = db.execute(sql, (site_id, since.astimezone(UTC).isoformat()))
    return [(datetime.fromisoformat(ts), mac, text, who, ref, action)
            for ts, mac, text, who, ref, action in rows]  # fmt: skip


def has_event(db: sqlite3.Connection, *, site_id: int, kind: str, since: datetime) -> bool:
    """Was an event of this kind raised for a time at or after `since`?"""
    sql = "SELECT 1 FROM events WHERE site_id = ? AND kind = ? AND start_utc >= ? LIMIT 1"
    return (
        db.execute(sql, (site_id, kind, since.astimezone(UTC).isoformat())).fetchone() is not None
    )


def count_events(db: sqlite3.Connection, *, site_id: int, status: str) -> int:
    sql = "SELECT COUNT(*) FROM events WHERE site_id = ? AND status = ?"
    return db.execute(sql, (site_id, status)).fetchone()[0]


def _event(kind: str, mac: str | None, start: str, facts: str) -> Event:
    return Event(kind, mac, datetime.fromisoformat(start), json.loads(facts))


def last_run(db: sqlite3.Connection, *, site_id: int, job: str) -> datetime | None:
    """When a job last ran, or None if it never has."""
    sql = "SELECT value FROM settings WHERE site_id = ? AND key = ?"
    row = db.execute(sql, (site_id, f"last_run:{job}")).fetchone()
    return datetime.fromisoformat(row[0]) if row else None


def set_last_run(db: sqlite3.Connection, *, site_id: int, job: str, at: datetime) -> None:
    with db:
        db.execute(
            "INSERT OR REPLACE INTO settings (site_id, key, value) VALUES (?, ?, ?)",
            (site_id, f"last_run:{job}", at.isoformat()),
        )


def last_event_start(
    db: sqlite3.Connection, *, site_id: int, kind: str, plug_mac: str | None
) -> datetime | None:
    """When the latest event of this kind for this plug started (plug None = the site)."""
    sql = "SELECT MAX(start_utc) FROM events WHERE site_id = ? AND kind = ? AND plug_mac IS ?"
    (start,) = db.execute(sql, (site_id, kind, plug_mac)).fetchone()
    return datetime.fromisoformat(start) if start else None


# chats: the setup chat (and later the main chat)


def open_chat(db: sqlite3.Connection, *, site_id: int, mac: str, kind: str, now: datetime) -> int:
    """The plug's open chat of this kind, or a new one. Returns its id."""
    with db:
        row = db.execute("SELECT id FROM chats WHERE plug_mac = ? AND kind = ? AND status = 'open'"
                         " ORDER BY id DESC LIMIT 1", (mac, kind)).fetchone()  # fmt: skip
        if row:
            return row[0]
        cur = db.execute("INSERT INTO chats (site_id, plug_mac, kind, created) VALUES (?, ?, ?, ?)",
                         (site_id, mac, kind, now.astimezone(UTC).isoformat()))  # fmt: skip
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
                         (site_id, now.astimezone(UTC).isoformat(), plan_id, item_id))  # fmt: skip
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
            (site_id, now.astimezone(UTC).isoformat())).lastrowid or 0  # fmt: skip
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
        at = now.astimezone(UTC).isoformat()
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
            (site_id, run_id, agent, cause, outcome, repeats, at.astimezone(UTC).isoformat(), ms),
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
    return [_trace(r) for r in db.execute(sql, (site_id, since.astimezone(UTC).isoformat()))]


def prune_traces(db: sqlite3.Connection, *, site_id: int, before: datetime) -> int:
    """Delete the run tries older than `before`, with their steps; return how many."""
    old = "SELECT id FROM traces WHERE site_id = ? AND ts_utc < ?"
    args = (site_id, before.astimezone(UTC).isoformat())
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


def chat(db: sqlite3.Connection, *, chat_id: int) -> Chat | None:
    """One chat, or None."""
    sql = "SELECT plug_mac, status, draft, reads, plan_id, item_id FROM chats WHERE id = ?"
    if (row := db.execute(sql, (chat_id,)).fetchone()) is None:
        return None
    reads = tuple((a, r) for a, r in json.loads(row[3])) if row[3] else ()
    return Chat(row[0] or "", row[1], json.loads(row[2]) if row[2] else None, reads, row[4],
                row[5])  # fmt: skip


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


# writes to plugs: each one is an audit row (FR-21), so the history is the record


def shadow(db: sqlite3.Connection, *, site_id: int) -> bool:
    """Is shadow mode on? On until the owner turns it off: answers are recorded, not written."""
    sql = "SELECT value FROM settings WHERE site_id = ? AND key = 'shadow'"
    row = db.execute(sql, (site_id,)).fetchone()
    return row is None or row[0] == "on"


def set_shadow(db: sqlite3.Connection, *, site_id: int, on: bool, now: datetime) -> None:
    with db:
        db.execute("INSERT INTO settings (site_id, key, value) VALUES (?, 'shadow', ?)"
                   " ON CONFLICT (site_id, key) DO UPDATE SET value = excluded.value",
                   (site_id, "on" if on else "off"))  # fmt: skip
    add_audit(db, site_id=site_id, at=now, actor="owner", action="shadow", ref="site",
              detail={"shadow": "on" if on else "off"})  # fmt: skip


def count_writes(db: sqlite3.Connection, *, site_id: int, plug: str, since: datetime,
                 why: str | None = None, same: bool = True) -> int:  # fmt: skip
    """Writes sent to a plug since a time, failed ones too: each one reached the plug. With
    `why`: only those with that why (same), or only those without it (not same)."""
    sql = """SELECT COUNT(*) FROM audit WHERE site_id = ? AND ref = ? AND ts_utc >= ?
             AND action IN ('write', 'write_failed')"""
    args: list[str | int] = [site_id, f"plug:{plug}", since.astimezone(UTC).isoformat()]
    if why is not None:
        sql += f" AND COALESCE(json_extract(detail, '$.why'), '') {'=' if same else '!='} ?"
        args.append(why)
    return db.execute(sql, args).fetchone()[0]


def undoable(db: sqlite3.Connection, *, site_id: int, since: datetime) -> list[tuple[int, str]]:
    """Switch-offs since a time with nothing written to that plug after them, as
    (audit id, plug), oldest first: each can still be undone. A failed switch off counts
    (the relay may be off with only the read-back lost); a failed later write does not (a
    failed undo keeps its button, to try again)."""
    sql = """SELECT a.id, substr(a.ref, 6) FROM audit a
             WHERE a.site_id = ? AND a.action IN ('write', 'write_failed') AND a.ts_utc >= ?
               AND json_extract(a.detail, '$.does') = 'switch_off'
               AND NOT EXISTS (SELECT 1 FROM audit b WHERE b.site_id = a.site_id
                               AND b.ref = a.ref AND b.id > a.id AND b.action = 'write')
             ORDER BY a.id"""
    return [(i, p) for i, p in db.execute(sql, (site_id, since.astimezone(UTC).isoformat()))]


def switch_offs(db: sqlite3.Connection, *, site_id: int, since: datetime
                ) -> list[tuple[str, str, datetime, datetime | None]]:  # fmt: skip
    """Each switch off since a time, oldest first, as (plug, why, when, when it was next
    written to: switched back on, or None while it is still off). Why: "question:3" (the
    Housemate, after you answered), "ask:1" (the Assistant), "devices" (your own tap)."""
    sql = """SELECT substr(a.ref, 6), COALESCE(json_extract(a.detail, '$.why'), ''), a.ts_utc,
                    (SELECT MIN(b.ts_utc) FROM audit b WHERE b.site_id = a.site_id
                     AND b.ref = a.ref AND b.id > a.id AND b.action = 'write')
             FROM audit a
             WHERE a.site_id = ? AND a.action = 'write' AND a.ts_utc >= ?
               AND json_extract(a.detail, '$.does') = 'switch_off' ORDER BY a.id"""
    rows = db.execute(sql, (site_id, since.astimezone(UTC).isoformat()))
    return [(plug, why, datetime.fromisoformat(at), datetime.fromisoformat(back) if back else None)
            for plug, why, at, back in rows]  # fmt: skip


def undoable_why(db: sqlite3.Connection, *, site_id: int, since: datetime
                 ) -> list[tuple[int, str, str, datetime]]:  # fmt: skip
    """The same switch-offs as undoable, with why each was made and when, as (audit id,
    plug, why, when): Home lists only the ones an agent made."""
    sql = """SELECT a.id, substr(a.ref, 6), json_extract(a.detail, '$.why'), a.ts_utc
             FROM audit a WHERE a.id IN (%s) ORDER BY a.id"""
    ids = [i for i, _ in undoable(db, site_id=site_id, since=since)]
    rows = db.execute(sql % ",".join("?" * len(ids)), ids)
    return [(i, p, why or "", datetime.fromisoformat(ts)) for i, p, why, ts in rows]


# the weekly plan (Phase 5b)


@dataclass(frozen=True)
class PlanItem:
    id: int
    plan_id: int
    plug_mac: str
    change: str  # JSON, read with planner.Change
    why: str
    saving: str
    status: str  # open, done, not_now, failed or expired
    ready: bool = True  # False: it would have cut real use, so only to talk over
    was: str = ""  # the timer as it was when planned, in words ("" for an action)
    becomes: str = ""  # the timer after the change, in words
    decided: str = ""  # when it was done, said Not now to, failed or expired (UTC ISO)
    wh: int | None = None  # Wh a month it saves (net); None for an old item with no number
    draws: str = ""  # the watts behind the saving, in words


# mac, change, why, saving, ready, was, becomes, wh, draws
PlanRow = tuple[str, str, str, str, bool, str, str, int | None, str]
ITEM_FIELDS = ("id, plan_id, plug_mac, change, why, saving, status, ready, was, becomes, decided,"
               " wh, draws")  # fmt: skip
SAVING = re.compile(r"\b(Saves|Costs) about (\d+(?:\.\d+)?) kWh")  # an old item's words


def add_plan(db: sqlite3.Connection, *, site_id: int, week: str, summary: str,
             items: Sequence[PlanRow], now: datetime) -> int | None:  # fmt: skip
    """Save a week's plan with its items, in one go; the open items of older plans expire.
    None if that week has a plan already: the Planner runs once a week."""
    with db:
        sql = "INSERT OR IGNORE INTO plans (site_id, week, summary, created) VALUES (?, ?, ?, ?)"
        cur = db.execute(sql, (site_id, week, summary, now.isoformat()))
        if not cur.rowcount:
            return None
        plan = cur.lastrowid or 0
        db.execute("UPDATE plan_items SET status = 'expired', decided = ? WHERE site_id = ?"
                   " AND status = 'open' AND plan_id != ?",
                   (now.isoformat(), site_id, plan))  # fmt: skip
        db.executemany("INSERT INTO plan_items (plan_id, site_id, plug_mac, change, why, saving,"
                       " ready, was, becomes, wh, draws) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       [(plan, site_id, *item) for item in items])  # fmt: skip
    return plan


def latest_plan(db: sqlite3.Connection, *, site_id: int) -> tuple[int, str, str, str] | None:
    """The newest plan as (id, week, summary, created), or None before the first one."""
    sql = """SELECT id, week, summary, created FROM plans WHERE site_id = ?
             ORDER BY week DESC LIMIT 1"""
    row = db.execute(sql, (site_id,)).fetchone()
    return (row[0], row[1], row[2], row[3]) if row else None


def plans(db: sqlite3.Connection, *, site_id: int) -> list[tuple[int, str, str, str]]:
    """Every plan as (id, week, summary, created), the newest first."""
    sql = "SELECT id, week, summary, created FROM plans WHERE site_id = ? ORDER BY week DESC"
    return [(r[0], r[1], r[2], r[3]) for r in db.execute(sql, (site_id,))]


def has_plan(db: sqlite3.Connection, *, site_id: int, week: str) -> bool:
    sql = "SELECT 1 FROM plans WHERE site_id = ? AND week = ?"
    return db.execute(sql, (site_id, week)).fetchone() is not None


def _item(row: tuple[Any, ...]) -> PlanItem:
    i, p, mac, c, why, saving, status, ready, was, becomes, decided, wh, draws = row
    return PlanItem(i, p, mac, c, why, saving, status, bool(ready), was, becomes, decided or "",
                    wh, draws)  # fmt: skip


def _columns(db: sqlite3.Connection, table: str) -> list[str]:
    return [col[1] for col in db.execute(f"PRAGMA table_info({table})")]


def _add_wh(db: sqlite3.Connection) -> None:
    """Schema 17: each item's saving as a number. Older items get it from their words
    ("Saves about 0.95 kWh": 950 Wh); words with no kWh leave it NULL. One transaction:
    a stop half way changes nothing, and a second process waits, then finds it done."""
    db.execute("BEGIN IMMEDIATE")
    try:
        have = _columns(db, "plan_items")
        if "wh" not in have:
            db.execute("ALTER TABLE plan_items ADD COLUMN wh INTEGER")
            for item, saving in db.execute("SELECT id, saving FROM plan_items").fetchall():
                if m := SAVING.search(saving):
                    wh = round(float(m[2]) * 1000) * (-1 if m[1] == "Costs" else 1)
                    db.execute("UPDATE plan_items SET wh = ? WHERE id = ?", (wh, item))
        if "draws" not in have:
            db.execute("ALTER TABLE plan_items ADD COLUMN draws TEXT NOT NULL DEFAULT ''")
        db.commit()
    except BaseException:  # pragma: no cover (a disk or lock error mid-way)
        db.rollback()
        raise


def _add_steps(db: sqlite3.Connection) -> None:
    """Schema 18: each message's steps and run, empty for older ones. One locked step, as
    in _add_wh."""
    db.execute("BEGIN IMMEDIATE")
    try:
        have = _columns(db, "chat_turns")
        if "steps" not in have:
            db.execute("ALTER TABLE chat_turns ADD COLUMN steps TEXT NOT NULL DEFAULT '[]'")
        if "run_id" not in have:
            db.execute("ALTER TABLE chat_turns ADD COLUMN run_id TEXT NOT NULL DEFAULT ''")
        db.commit()
    except BaseException:  # pragma: no cover (a disk or lock error mid-way)
        db.rollback()
        raise


def plan_items(db: sqlite3.Connection, *, plan_id: int) -> list[PlanItem]:
    sql = f"SELECT {ITEM_FIELDS} FROM plan_items WHERE plan_id = ? ORDER BY id"
    return [_item(row) for row in db.execute(sql, (plan_id,))]


# F10: a Not now can be taken back. The item stays not_now (its history is kept); an audit row
# says the owner allowed it again, and the Not now lookups leave it out from then on.
NOT_ALLOWED = """NOT EXISTS (SELECT 1 FROM audit a WHERE a.action = 'allow_again'
                                     AND a.ref = 'plan_item:' || plan_items.id)"""


def paused_items(db: sqlite3.Connection, *, site_id: int, since: datetime) -> list[PlanItem]:
    """The Not nows still keeping a change away: said since a time, not allowed again, the
    newest first. The Plan page lists them under Paused."""
    sql = f"""SELECT {ITEM_FIELDS} FROM plan_items WHERE site_id = ? AND status = 'not_now'
              AND decided >= ? AND {NOT_ALLOWED} ORDER BY decided DESC, id DESC"""
    return [_item(row) for row in db.execute(sql, (site_id, since.isoformat()))]


def allow_again(db: sqlite3.Connection, *, site_id: int, item_id: int, now: datetime) -> None:
    """The owner takes back a Not now: the next plan may suggest that change again."""
    add_audit(db, site_id=site_id, at=now, actor="owner", action="allow_again",
              ref=f"plan_item:{item_id}", detail={})  # fmt: skip


def done_items(db: sqlite3.Connection, *, site_id: int, limit: int = 10) -> list[PlanItem]:
    """The items done, from any plan, the last done first: the Plan page's Earlier."""
    sql = f"""SELECT {ITEM_FIELDS} FROM plan_items WHERE site_id = ? AND status = 'done'
              ORDER BY decided DESC, id DESC LIMIT ?"""
    return [_item(row) for row in db.execute(sql, (site_id, limit))]


def plan_item(db: sqlite3.Connection, *, site_id: int, item_id: int) -> PlanItem | None:
    sql = f"SELECT {ITEM_FIELDS} FROM plan_items WHERE site_id = ? AND id = ?"
    row = db.execute(sql, (site_id, item_id)).fetchone()
    return _item(row) if row else None


def decide_item(db: sqlite3.Connection, *, item_id: int, status: str, now: datetime,
                reason: str = "") -> bool:  # fmt: skip
    """Close an open item: done, not_now, failed or expired, with the owner's reason if the
    chat heard one. False if it was not open: a second tap does nothing."""
    with db:
        cur = db.execute("UPDATE plan_items SET status = ?, decided = ?, reason = ? WHERE id = ?"
                         " AND status = 'open'",
                         (status, now.isoformat(), reason, item_id))  # fmt: skip
    return cur.rowcount == 1


def set_item_result(db: sqlite3.Connection, *, item_id: int, change: str, wh: int | None,
                    becomes: str, draws: str) -> None:  # fmt: skip
    """What was really done for an item, when the chat changed it before Use this."""
    with db:
        db.execute("UPDATE plan_items SET change = ?, wh = ?, becomes = ?, draws = ? WHERE id = ?",
                   (change, wh, becomes, draws, item_id))  # fmt: skip


def reopen_item(db: sqlite3.Connection, *, site_id: int, item_id: int) -> bool:
    """A done item back to open, after its timer change was undone. False if not done."""
    with db:
        cur = db.execute("UPDATE plan_items SET status = 'open', decided = NULL WHERE id = ?"
                         " AND site_id = ? AND status = 'done'", (item_id, site_id))  # fmt: skip
    return cur.rowcount == 1


def timer_undoable(db: sqlite3.Connection, *, site_id: int, since: datetime
                   ) -> list[tuple[int, str, dict[str, str], datetime]]:  # fmt: skip
    """Timer changes since a time with nothing written to that plug after them, as (audit id,
    plug, detail, when), oldest first: each can still be put back. Only writes that went through:
    a failed one put the old timers back itself."""
    sql = """SELECT a.id, substr(a.ref, 6), a.detail, a.ts_utc FROM audit a
             WHERE a.site_id = ? AND a.action = 'write' AND a.ts_utc >= ?
               AND json_extract(a.detail, '$.does') IN ('set_timer', 'move_timer')
               AND NOT EXISTS (SELECT 1 FROM audit b WHERE b.site_id = a.site_id
                               AND b.ref = a.ref AND b.id > a.id AND b.action = 'write')
             ORDER BY a.id"""
    rows = db.execute(sql, (site_id, since.astimezone(UTC).isoformat()))
    return [(i, p, json.loads(d), datetime.fromisoformat(t)) for i, p, d, t in rows]


def reasons(db: sqlite3.Connection, *, mac: str, since: datetime) -> list[tuple[str, str]]:
    """The owner's Not nows on this plug since a time that came with a reason, as (change
    JSON, reason): the next plans read them."""
    sql = f"""SELECT change, reason FROM plan_items WHERE plug_mac = ? AND status = 'not_now'
             AND reason != '' AND decided >= ? AND {NOT_ALLOWED} ORDER BY id"""
    return [(c, r) for c, r in db.execute(sql, (mac, since.isoformat()))]


def refused(db: sqlite3.Connection, *, mac: str, since: datetime) -> list[str]:
    """The changes the owner said Not now to on this plug since a time (change JSON), less
    those they allowed again (F10)."""
    sql = f"""SELECT change FROM plan_items WHERE plug_mac = ? AND status = 'not_now'
             AND decided >= ? AND {NOT_ALLOWED} ORDER BY id"""
    return [c for (c,) in db.execute(sql, (mac, since.isoformat()))]


def setting(db: sqlite3.Connection, *, site_id: int, key: str) -> str | None:
    row = db.execute("SELECT value FROM settings WHERE site_id = ? AND key = ?",
                     (site_id, key)).fetchone()  # fmt: skip
    return row[0] if row else None


def access_limits(db: sqlite3.Connection, *, site_id: int) -> dict[str, str]:
    """The owner's access limits set in the app, as {mac: level}. See limits.py."""
    sql = "SELECT key, value FROM settings WHERE site_id = ? AND key LIKE 'access:%'"
    return {key.removeprefix("access:"): value for key, value in db.execute(sql, (site_id,))}


def set_access_limit(
    db: sqlite3.Connection, *, site_id: int, mac: str, level: str | None, now: datetime
) -> None:
    """Lower a device's access in the app; None goes back to what config.toml says. Audited."""
    with db:
        if level is None:
            db.execute("DELETE FROM settings WHERE site_id = ? AND key = ?",
                       (site_id, f"access:{mac}"))  # fmt: skip
        else:
            db.execute("INSERT INTO settings (site_id, key, value) VALUES (?, ?, ?)"
                       " ON CONFLICT (site_id, key) DO UPDATE SET value = excluded.value",
                       (site_id, f"access:{mac}", level))  # fmt: skip
    add_audit(db, site_id=site_id, at=now, actor="owner", action="access_limit",
              ref=f"plug_mac:{mac}", detail={"level": level or "config"})  # fmt: skip


def set_setting(db: sqlite3.Connection, *, site_id: int, key: str, value: str) -> None:
    with db:
        db.execute("INSERT INTO settings (site_id, key, value) VALUES (?, ?, ?)"
                   " ON CONFLICT (site_id, key) DO UPDATE SET value = excluded.value",
                   (site_id, key, value))  # fmt: skip


# notices (UI v2 S6b): each thing told to the owner, read in the app or from the phone


@dataclass(frozen=True)
class Notice:
    id: int
    at: datetime
    kind: str  # ask, alert, plan or note
    agent: str  # housemate, planner or hub
    mac: str | None
    title: str  # "": the device's name
    text: str
    link: str
    ref: str
    phone: str  # "": not decided yet; "sent"; "app": kept in the app only
    read: datetime | None


NOTICE = "SELECT id, at, kind, agent, plug_mac, title, text, link, ref, phone, read FROM notices"
NOTE_LINKS = {"site": "/plan", "settings": "/settings"}  # a whole-home note opens this page


def add_notice(
    db: sqlite3.Connection, *, site_id: int, at: datetime, kind: str, agent: str, ref: str,
    text: str, title: str = "", mac: str | None = None, link: str = "",
) -> int | None:  # fmt: skip
    """Keep a notice; its id. None: this ref has one already."""
    with db:
        return _add_notice(db, site_id, at, kind, agent, ref, text, title=title, mac=mac,
                           link=link)  # fmt: skip


def _add_notice(
    db: sqlite3.Connection, site_id: int, at: datetime, kind: str, agent: str, ref: str,
    text: str, *, title: str = "", mac: str | None = None, link: str = "", read: str | None = None,
) -> int | None:  # fmt: skip
    row = db.execute(
        "INSERT OR IGNORE INTO notices (site_id, at, kind, agent, plug_mac, title, text, link,"
        " ref, read) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
        (site_id, at.astimezone(UTC).isoformat(), kind, agent, mac, title, text, link, ref, read),
    ).fetchone()  # fmt: skip
    return row[0] if row else None


def _note_notice(db: sqlite3.Connection, site_id: int, audit_id: int, at: datetime, actor: str,
                 ref: str, text: str, read: str | None = None) -> None:  # fmt: skip
    """A note as a notice: the housemate's opens its run, a plug's its device, the rest
    their page. Its device comes from its event or its plug."""
    kind, _, key = ref.partition(":")
    mac, link = None, NOTE_LINKS.get(ref, "")
    if kind == "event":
        row = db.execute("SELECT plug_mac FROM events WHERE id = ?", (key,)).fetchone()
        mac, link = row and row[0], f"/activity/runs/{ref}"
    elif kind == "plug":
        row = db.execute("SELECT mac FROM plugs WHERE name = ? AND site_id = ?",
                         (key, site_id)).fetchone()  # fmt: skip
        mac, link = row and row[0], f"/devices/{key}"
    _add_notice(db, site_id, at, "note", "housemate" if actor == "agent" else "hub",
                f"audit:{audit_id}", text, mac=mac, link=link, read=read)  # fmt: skip


def _read_questions(db: sqlite3.Connection, at: datetime, where: str, args: Sequence[Any]
                    ) -> None:  # fmt: skip
    """Read the notices of the questions that match `where`: they need no answer now."""
    db.execute(f"""UPDATE notices SET read = ? WHERE read IS NULL AND ref IN
                   (SELECT 'question:' || id FROM questions WHERE {where})""",
               (at.astimezone(UTC).isoformat(), *args))  # fmt: skip


def _copy_notices(db: sqlite3.Connection) -> None:
    """Schema 20: the open questions and the last day's notes become notices; notes from
    before the owner last opened the bell are read already."""
    now = datetime.now(UTC)
    with db:
        for site_id, qid, eid, mac, text, send_at in db.execute(
            "SELECT site_id, id, event_id, plug_mac, text, send_at FROM questions"
            " WHERE status = 'open'"
        ).fetchall():  # fmt: skip
            _add_notice(db, site_id, datetime.fromisoformat(send_at), "ask", "housemate",
                        f"question:{qid}", text, mac=mac,
                        link=f"/activity/runs/event:{eid}")  # fmt: skip
        for aid, site_id, ts, actor, ref, text, seen in db.execute(
            """SELECT a.id, a.site_id, a.ts_utc, a.actor, a.ref, json_extract(a.detail, '$.text'),
                      s.value FROM audit a
               LEFT JOIN settings s ON s.site_id = a.site_id AND s.key = 'notifications_seen'
               WHERE a.action = 'note' AND a.ts_utc >= ?""",
            ((now - timedelta(days=1)).isoformat(),),
        ).fetchall():  # fmt: skip
            read = seen if seen and seen >= ts else None
            _note_notice(db, site_id, aid, datetime.fromisoformat(ts), actor, ref, text or "",
                         read)  # fmt: skip


def notices(db: sqlite3.Connection, *, site_id: int, now: datetime, kind: str | None = None,
            limit: int = 200) -> list[Notice]:  # fmt: skip
    """Notices due by now, newest first: all, or one kind."""
    sql = f"""{NOTICE} WHERE site_id = ? AND at <= ? AND kind = COALESCE(?, kind)
              ORDER BY at DESC, id DESC LIMIT ?"""
    return [_notice(row) for row in db.execute(sql, (site_id, now.astimezone(UTC).isoformat(),
                                                      kind, limit))]  # fmt: skip


def _notice(row: tuple[Any, ...]) -> Notice:
    nid, at, kind, agent, mac, title, text, link, ref, phone, read = row
    return Notice(nid, datetime.fromisoformat(at), kind, agent, mac, title, text, link, ref,
                  phone, datetime.fromisoformat(read) if read else None)  # fmt: skip


def unread_notices(db: sqlite3.Connection, *, site_id: int, now: datetime) -> int:
    """The bell: notices due by now that the owner has not read."""
    sql = "SELECT COUNT(*) FROM notices WHERE site_id = ? AND at <= ? AND read IS NULL"
    return db.execute(sql, (site_id, now.astimezone(UTC).isoformat())).fetchone()[0]


def read_notices(db: sqlite3.Connection, *, site_id: int, now: datetime,
                 ids: Sequence[int] | None = None) -> int:  # fmt: skip
    """Mark these notices read (None: every one due by now); how many were unread."""
    sql = "UPDATE notices SET read = ? WHERE site_id = ? AND read IS NULL AND at <= ?"
    args: list[Any] = [now.astimezone(UTC).isoformat(), site_id, now.astimezone(UTC).isoformat()]
    if ids is not None and not ids:
        return 0
    if ids is not None:
        sql += f" AND id IN ({', '.join('?' * len(ids))})"
        args += ids
    with db:
        return db.execute(sql, args).rowcount


def notice_ids(db: sqlite3.Connection, *, site_id: int, refs: Sequence[str]) -> list[int]:
    """The ids of the notices with these refs, in id order."""
    if not refs:
        return []
    sql = f"SELECT id FROM notices WHERE site_id = ? AND ref IN ({', '.join('?' * len(refs))})"
    return sorted(i for (i,) in db.execute(sql, (site_id, *refs)))


def notices_by_id(db: sqlite3.Connection, *, site_id: int, ids: Sequence[int]) -> list[Notice]:
    sql = f"{NOTICE} WHERE site_id = ? AND id IN ({', '.join('?' * len(ids))}) ORDER BY id"
    return [_notice(row) for row in db.execute(sql, (site_id, *ids))]


def pending_notices(db: sqlite3.Connection, *, site_id: int, kinds: Sequence[str]
                    ) -> list[Notice]:  # fmt: skip
    """Notices of these kinds not yet sent to the phone or kept in the app, oldest first."""
    sql = f"""{NOTICE} WHERE site_id = ? AND phone = '' AND kind IN ({", ".join("?" * len(kinds))})
              ORDER BY at, id"""
    return [_notice(row) for row in db.execute(sql, (site_id, *kinds))]


def set_phone(db: sqlite3.Connection, *, ids: Sequence[int], phone: str) -> None:
    """Sent to the phone ("sent"), or kept in the app only ("app")."""
    with db:
        db.executemany("UPDATE notices SET phone = ? WHERE id = ?", [(phone, i) for i in ids])


def prune_notices(db: sqlite3.Connection, *, site_id: int, before: datetime) -> int:
    with db:
        return db.execute("DELETE FROM notices WHERE site_id = ? AND at < ?",
                          (site_id, before.astimezone(UTC).isoformat())).rowcount  # fmt: skip


# groups on the Devices page (UI v2 S3b-2): the owner's names and order


OTHER = "Other"  # the group for devices with no room on their card
NAME_MAX = 40


@dataclass(frozen=True)
class Group:
    id: int
    name: str
    macs: list[str]  # its plugs, in the owner's order


def groups(db: sqlite3.Connection, *, site_id: int) -> list[Group]:
    """The site's groups in order, each with its plugs in order."""
    rows = db.execute("SELECT id, name FROM groups WHERE site_id = ? ORDER BY pos, id",
                      (site_id,)).fetchall()  # fmt: skip
    out = [Group(gid, name, []) for gid, name in rows]
    by_id = {g.id: g for g in out}
    sql = """SELECT p.group_id, p.plug_mac FROM group_plugs p JOIN groups g ON g.id = p.group_id
             WHERE g.site_id = ? ORDER BY p.pos, p.plug_mac"""
    for gid, mac in db.execute(sql, (site_id,)):
        by_id[gid].macs.append(mac)
    return out


def place(db: sqlite3.Connection, *, site_id: int, rooms: dict[str, str]) -> None:
    """Put each plug that is in no group yet into the group named like its card's room (any
    case), else into "Other". The first time, this makes the groups: rooms A to Z, then
    Other. Later, a missing group is added at the end. `rooms` is {mac: room}, in order, and
    is every plug shown: a plug left out (gone from config.toml) leaves its group, so a group
    never looks empty while it holds a hidden plug. One write transaction, so two first
    opens at once cannot both make the groups."""
    db.execute("BEGIN IMMEDIATE")
    try:
        have = groups(db, site_id=site_id)
        gone = [mac for g in have for mac in g.macs if mac not in rooms]
        db.executemany("DELETE FROM group_plugs WHERE plug_mac = ?", [(m,) for m in gone])
        placed = {mac for g in have for mac in g.macs}
        new = [mac for mac in rooms if mac not in placed]
        names = {mac: _title(" ".join(rooms[mac].split())[:NAME_MAX]) or OTHER for mac in new}
        ids = {g.name.casefold(): g.id for g in have}
        if not have:  # the first open: every room in order (one per name, any case), Other last
            firsts = {n.casefold(): n for n in reversed(names.values()) if n != OTHER}
            for key in sorted(firsts):
                ids[key] = _insert_group(db, site_id, firsts[key])
        for mac in new:
            key = names[mac].casefold()
            if key not in ids:
                ids[key] = _insert_group(db, site_id, names[mac])
            db.execute("INSERT INTO group_plugs (plug_mac, group_id, pos) VALUES (?, ?,"
                       " (SELECT COALESCE(MAX(pos), -1) + 1 FROM group_plugs WHERE group_id = ?))",
                       (mac, ids[key], ids[key]))  # fmt: skip
        db.commit()
    except BaseException:
        db.rollback()
        raise


def add_group(db: sqlite3.Connection, *, site_id: int, name: str) -> int:
    """A new empty group at the end. ValueError if the name is blank, too long or taken."""
    name = _name_ok(db, site_id, name, skip=None)
    with db:
        return _insert_group(db, site_id, name)


def rename_group(db: sqlite3.Connection, *, site_id: int, group_id: int, name: str) -> None:
    """KeyError if the group is not this site's; ValueError as for add_group."""
    _group(db, site_id, group_id)
    name = _name_ok(db, site_id, name, skip=group_id)
    with db:
        db.execute("UPDATE groups SET name = ? WHERE id = ?", (name, group_id))


def remove_group(db: sqlite3.Connection, *, site_id: int, group_id: int) -> bool:
    """Remove a group with no devices. False if it has some, or is not this site's."""
    with db:
        cur = db.execute("DELETE FROM groups WHERE id = ? AND site_id = ? AND NOT EXISTS"
                         " (SELECT 1 FROM group_plugs WHERE group_id = groups.id)",
                         (group_id, site_id))  # fmt: skip
    return cur.rowcount == 1


def move_plug(db: sqlite3.Connection, *, site_id: int, mac: str, group_id: int,
              before: str | None) -> None:  # fmt: skip
    """Put a plug into a group, just before another plug there, or last with None. It leaves
    the group it was in. KeyError for a group, plug or `before` that is not there."""
    _group(db, site_id, group_id)
    if mac not in plug_macs(db, site_id=site_id).values():
        raise KeyError(mac)
    sql = "SELECT plug_mac FROM group_plugs WHERE group_id = ? ORDER BY pos, plug_mac"
    order = [m for (m,) in db.execute(sql, (group_id,)) if m != mac]
    if before is not None and before not in order:
        if before == mac:
            return  # dropped on itself
        raise KeyError(before)
    order.insert(len(order) if before is None else order.index(before), mac)
    with db:
        db.execute("DELETE FROM group_plugs WHERE plug_mac = ?", (mac,))
        db.executemany("INSERT INTO group_plugs (plug_mac, group_id, pos) VALUES (?, ?, ?)"
                       " ON CONFLICT (plug_mac) DO UPDATE SET pos = excluded.pos",
                       [(m, group_id, i) for i, m in enumerate(order)])  # fmt: skip


def move_group(db: sqlite3.Connection, *, site_id: int, group_id: int, before: int | None) -> None:
    """Put a whole group just before another one, or last with None. KeyError if either
    is not this site's."""
    order = [g.id for g in groups(db, site_id=site_id)]
    if group_id not in order or (before is not None and before not in order):
        raise KeyError(group_id)
    if before == group_id:
        return
    order.remove(group_id)
    order.insert(len(order) if before is None else order.index(before), group_id)
    with db:
        db.executemany("UPDATE groups SET pos = ? WHERE id = ?",
                       [(i, gid) for i, gid in enumerate(order)])  # fmt: skip


def step_plug(db: sqlite3.Connection, *, site_id: int, mac: str, up: bool) -> None:
    """Move a plug one place up or down: the up and down buttons, for keyboards and any
    phone. At the top or bottom of its group it goes into the group above or below. KeyError
    if the plug is in no group."""
    gs = groups(db, site_id=site_id)
    gi = next((i for i, g in enumerate(gs) if mac in g.macs), None)
    if gi is None:
        raise KeyError(mac)
    macs = gs[gi].macs
    at = macs.index(mac)
    if up and at > 0:
        move_plug(db, site_id=site_id, mac=mac, group_id=gs[gi].id, before=macs[at - 1])
    elif up and gi > 0:
        move_plug(db, site_id=site_id, mac=mac, group_id=gs[gi - 1].id, before=None)
    elif not up and at < len(macs) - 1:
        after = macs[at + 2] if at + 2 < len(macs) else None
        move_plug(db, site_id=site_id, mac=mac, group_id=gs[gi].id, before=after)
    elif not up and gi < len(gs) - 1:
        below = gs[gi + 1]
        move_plug(db, site_id=site_id, mac=mac, group_id=below.id,
                  before=below.macs[0] if below.macs else None)  # fmt: skip


def step_group(db: sqlite3.Connection, *, site_id: int, group_id: int, up: bool) -> None:
    """Move a group one place up or down; it stays put at the ends. KeyError if not found."""
    order = [g.id for g in groups(db, site_id=site_id)]
    if group_id not in order:
        raise KeyError(group_id)
    at = order.index(group_id)
    if up and at > 0:
        move_group(db, site_id=site_id, group_id=group_id, before=order[at - 1])
    elif not up and at < len(order) - 1:
        after = order[at + 2] if at + 2 < len(order) else None
        move_group(db, site_id=site_id, group_id=group_id, before=after)


def last_switch(db: sqlite3.Connection, *, site_id: int, plug: str) -> tuple[datetime, bool] | None:
    """When Wattsitter last switched this plug, and to on (True) or off. None if never."""
    sql = """SELECT ts_utc, json_extract(detail, '$.does') FROM audit
             WHERE site_id = ? AND action = 'write' AND ref = ?
             AND json_extract(detail, '$.does') IN ('switch_on', 'switch_off')
             ORDER BY ts_utc DESC LIMIT 1"""
    row = db.execute(sql, (site_id, f"plug:{plug}")).fetchone()
    return (datetime.fromisoformat(row[0]), row[1] == "switch_on") if row else None


def _insert_group(db: sqlite3.Connection, site_id: int, name: str) -> int:
    cur = db.execute("INSERT INTO groups (site_id, name, pos) VALUES (?, ?,"
                     " (SELECT COALESCE(MAX(pos), -1) + 1 FROM groups WHERE site_id = ?))",
                     (site_id, name, site_id))  # fmt: skip
    return cur.lastrowid or 0


def _group(db: sqlite3.Connection, site_id: int, group_id: int) -> None:
    row = db.execute("SELECT 1 FROM groups WHERE id = ? AND site_id = ?", (group_id, site_id))
    if row.fetchone() is None:
        raise KeyError(group_id)


def _name_ok(db: sqlite3.Connection, site_id: int, name: str, *, skip: int | None) -> str:
    name = " ".join(name.split())
    if not 0 < len(name) <= NAME_MAX:
        raise ValueError(f"A group name is 1 to {NAME_MAX} letters")
    for gid, other in db.execute("SELECT id, name FROM groups WHERE site_id = ?", (site_id,)):
        if gid != skip and other.casefold() == name.casefold():
            raise ValueError(f"There is a group called {other} already")
    return name


def _title(room: str) -> str:
    """A room as a group name: its first letter in capitals, "living room" to "Living room"."""
    return room[:1].upper() + room[1:]

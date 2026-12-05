"""Opening app.db: the schema, and the steps that bring an older file up to date."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from wattsitter.store._sql import _columns
from wattsitter.store.notices import _add_notice, _note_notice
from wattsitter.store.plans import SAVING

# 2: thresholds a row. 3: events.tries. 4: cards, habits. 5: automations. 6: questions.
# 7: questions.sent. 8: unused v1 tables dropped. 9: chats. 10: chats.reads. 11: plans
# 12: plan_items.was and becomes. 13: review chats (chats.plan_id, item_id), plan_items.reason
# 14: assistant chats. 15: groups, group_plugs. 16: habits.matched. 17: plan_items.wh, draws
# 18: chat_turns.steps, run_id. 19: traces, steps. 20: notices. 21: the new name in old notes
# 22: shadow mode is watch-only mode in settings and the audit trail
SCHEMA_VERSION = 22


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
-- Watch-only mode, pause, caps; key-value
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


def file_of(db: sqlite3.Connection) -> str:
    """The app.db file this connection has open; "" for one in memory (tests)."""
    return db.execute("PRAGMA database_list").fetchone()[2]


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
    if 0 < version < 22:  # noqa: PLR2004
        _watch_only(db)  # 22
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


def _watch_only(db: sqlite3.Connection) -> None:
    """Schema 22: shadow mode is called watch-only mode in the code too. The owner's choice,
    its end date and the audit rows take the new names, so nothing changes for the owner. A
    new key written first (by the web app, which does not upgrade) is newer, so it stays."""
    with db:
        for old, new in (("shadow", "watch_only"), ("shadow_until", "watch_only_until")):
            db.execute("UPDATE OR IGNORE settings SET key = ? WHERE key = ?", (new, old))
            db.execute("DELETE FROM settings WHERE key = ?", (old,))
        db.execute("""UPDATE audit SET action = 'watch_only', detail = json_object('watch_only',
                      json_extract(detail, '$.shadow')) WHERE action = 'shadow'""")
        db.execute("UPDATE audit SET action = 'watch_only_action' WHERE action = 'shadow_action'")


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

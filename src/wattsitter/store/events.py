"""Signals (events), the owner's questions, and the audit trail with its notes."""

import json
import sqlite3
from datetime import datetime

from wattsitter.owner import Choice, Decision, Question
from wattsitter.readings import utc_bounds
from wattsitter.signals import Event
from wattsitter.store._sql import _utc
from wattsitter.store.notices import _add_notice, _note_notice, _read_questions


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
            (site_id, _utc(at), actor, action, ref, json.dumps(detail)),
        )
        if action == "note":
            _note_notice(db, site_id, cur.lastrowid or 0, at, actor, ref, detail.get("text", ""))
    return cur.lastrowid or 0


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
    rows = db.execute(sql, (site_id, *kinds, _utc(since)))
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
            (site_id, event.kind, event.plug_mac, _utc(event.start),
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
    rows = db.execute(sql, (site_id, mac, kind, _utc(since)))
    return [(eid, status, _event(*row)) for eid, status, *row in rows]


def event_failed(db: sqlite3.Connection, *, event_id: int, limit: int) -> bool:
    """Count one failed try. At `limit` tries the event is parked: no more tries. True if so."""
    with db:
        db.execute("UPDATE events SET tries = tries + 1 WHERE id = ?", (event_id,))
        db.execute("UPDATE events SET status = 'parked' WHERE id = ? AND tries >= ?",
                   (event_id, limit))  # fmt: skip
    (status,) = db.execute("SELECT status FROM events WHERE id = ?", (event_id,)).fetchone()
    return status == "parked"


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
             _utc(send_at), _utc(now)),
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
                         (answer, _utc(now), question_id))  # fmt: skip
        if cur.rowcount == 1:
            _read_questions(db, now, "id = ?", (question_id,))
    return cur.rowcount == 1


def ask_again(db: sqlite3.Connection, *, question_id: int, at: datetime) -> None:
    """Remind later: the question is open again from `at`."""
    with db:
        db.execute("UPDATE questions SET status = 'open', send_at = ?, sent = NULL WHERE id = ?",
                   (_utc(at), question_id))  # fmt: skip
        db.execute("""UPDATE notices SET at = ?, read = NULL, phone = '' WHERE ref = ?
                      AND site_id = (SELECT site_id FROM questions WHERE id = ?)""",
                   (_utc(at), f"question:{question_id}",
                    question_id))  # fmt: skip


def expire_questions(db: sqlite3.Connection, *, site_id: int, before: datetime) -> int:
    """Open questions due before `before` are stale: expire them, and read their notices.
    How many."""
    stale = "site_id = ? AND status = 'open' AND send_at < ?"
    args = (site_id, _utc(before))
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
    return [_question(*row) for row in db.execute(sql, (site_id, _utc(now)))]


def mark_sent(db: sqlite3.Connection, *, question_ids: list[int], now: datetime) -> None:
    with db:
        db.executemany("UPDATE questions SET sent = ? WHERE id = ?",
                       [(_utc(now), q) for q in question_ids])  # fmt: skip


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
    rows = db.execute(sql, (site_id, action, _utc(since)))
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
    rows = db.execute(sql, (site_id, _utc(since)))
    return [(datetime.fromisoformat(ts), mac, text, who, ref, action)
            for ts, mac, text, who, ref, action in rows]  # fmt: skip


def has_event(db: sqlite3.Connection, *, site_id: int, kind: str, since: datetime) -> bool:
    """Was an event of this kind raised for a time at or after `since`?"""
    sql = "SELECT 1 FROM events WHERE site_id = ? AND kind = ? AND start_utc >= ? LIMIT 1"
    return db.execute(sql, (site_id, kind, _utc(since))).fetchone() is not None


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

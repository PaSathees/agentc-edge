"""Writes to plugs (what can be undone), and the weekly plan with its items."""

import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from wattsitter.store._sql import _utc
from wattsitter.store.events import add_audit


def watch_only(db: sqlite3.Connection, *, site_id: int) -> bool:
    """Is watch-only mode on? On until the owner turns it off: answers are recorded, not written."""
    sql = "SELECT value FROM settings WHERE site_id = ? AND key = 'watch_only'"
    row = db.execute(sql, (site_id,)).fetchone()
    return row is None or row[0] == "on"


def set_watch_only(db: sqlite3.Connection, *, site_id: int, on: bool, now: datetime) -> None:
    with db:
        db.execute("INSERT INTO settings (site_id, key, value) VALUES (?, 'watch_only', ?)"
                   " ON CONFLICT (site_id, key) DO UPDATE SET value = excluded.value",
                   (site_id, "on" if on else "off"))  # fmt: skip
    add_audit(db, site_id=site_id, at=now, actor="owner", action="watch_only", ref="site",
              detail={"watch_only": "on" if on else "off"})  # fmt: skip


def count_writes(db: sqlite3.Connection, *, site_id: int, plug: str, since: datetime,
                 why: str | None = None, same: bool = True) -> int:  # fmt: skip
    """Writes sent to a plug since a time, failed ones too: each one reached the plug. With
    `why`: only those with that why (same), or only those without it (not same)."""
    sql = """SELECT COUNT(*) FROM audit WHERE site_id = ? AND ref = ? AND ts_utc >= ?
             AND action IN ('write', 'write_failed')"""
    args: list[str | int] = [site_id, f"plug:{plug}", _utc(since)]
    if why is not None:
        sql += f" AND COALESCE(json_extract(detail, '$.why'), '') {'=' if same else '!='} ?"
        args.append(why)
    return db.execute(sql, args).fetchone()[0]


LAST_WRITE = """NOT EXISTS (SELECT 1 FROM audit b WHERE b.site_id = a.site_id
                               AND b.ref = a.ref AND b.id > a.id AND b.action = 'write')"""


def undoable_why(db: sqlite3.Connection, *, site_id: int, since: datetime
                 ) -> list[tuple[int, str, str, datetime]]:  # fmt: skip
    """Switch-offs since a time with nothing written to that plug after them, as (audit id,
    plug, why, when), oldest first: each can still be undone. A failed switch off counts
    (the relay may be off with only the read-back lost); a failed later write does not (a
    failed undo keeps its button, to try again). Home lists only the ones an agent made."""
    sql = f"""SELECT a.id, substr(a.ref, 6), json_extract(a.detail, '$.why'), a.ts_utc
              FROM audit a
              WHERE a.site_id = ? AND a.action IN ('write', 'write_failed') AND a.ts_utc >= ?
                AND json_extract(a.detail, '$.does') = 'switch_off' AND {LAST_WRITE}
              ORDER BY a.id"""
    rows = db.execute(sql, (site_id, _utc(since)))
    return [(i, p, why or "", datetime.fromisoformat(ts)) for i, p, why, ts in rows]


def undoable(db: sqlite3.Connection, *, site_id: int, since: datetime) -> list[tuple[int, str]]:
    """undoable_why, as (audit id, plug)."""
    return [(i, p) for i, p, _, _ in undoable_why(db, site_id=site_id, since=since)]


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
    rows = db.execute(sql, (site_id, _utc(since)))
    return [(plug, why, datetime.fromisoformat(at), datetime.fromisoformat(back) if back else None)
            for plug, why, at, back in rows]  # fmt: skip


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
    sql = f"""SELECT a.id, substr(a.ref, 6), a.detail, a.ts_utc FROM audit a
             WHERE a.site_id = ? AND a.action = 'write' AND a.ts_utc >= ?
               AND json_extract(a.detail, '$.does') IN ('set_timer', 'move_timer')
               AND {LAST_WRITE}
             ORDER BY a.id"""
    rows = db.execute(sql, (site_id, _utc(since)))
    return [(i, p, json.loads(d), datetime.fromisoformat(t)) for i, p, d, t in rows]


def not_nows(db: sqlite3.Connection, *, mac: str, since: datetime) -> list[tuple[str, str]]:
    """The owner's Not nows on this plug since a time, less those they allowed again (F10),
    as (change JSON, reason or "")."""
    sql = f"""SELECT change, reason FROM plan_items WHERE plug_mac = ? AND status = 'not_now'
             AND decided >= ? AND {NOT_ALLOWED} ORDER BY id"""
    return [(c, r) for c, r in db.execute(sql, (mac, since.isoformat()))]


def reasons(db: sqlite3.Connection, *, mac: str, since: datetime) -> list[tuple[str, str]]:
    """The Not nows that came with a reason: the next plans read them."""
    return [(c, r) for c, r in not_nows(db, mac=mac, since=since) if r]


def refused(db: sqlite3.Connection, *, mac: str, since: datetime) -> list[str]:
    """The changes the owner said Not now to (change JSON)."""
    return [c for c, _ in not_nows(db, mac=mac, since=since)]

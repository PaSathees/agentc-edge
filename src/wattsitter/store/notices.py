"""Notices: each thing told to the owner, read in the app or from the phone."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from wattsitter.store._sql import _utc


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
        (site_id, _utc(at), kind, agent, mac, title, text, link, ref, read),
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
               (_utc(at), *args))  # fmt: skip


def notices(db: sqlite3.Connection, *, site_id: int, now: datetime, kind: str | None = None,
            limit: int = 200) -> list[Notice]:  # fmt: skip
    """Notices due by now, newest first: all, or one kind."""
    sql = f"""{NOTICE} WHERE site_id = ? AND at <= ? AND kind = COALESCE(?, kind)
              ORDER BY at DESC, id DESC LIMIT ?"""
    return [_notice(row) for row in db.execute(sql, (site_id, _utc(now),
                                                      kind, limit))]  # fmt: skip


def _notice(row: tuple[Any, ...]) -> Notice:
    nid, at, kind, agent, mac, title, text, link, ref, phone, read = row
    return Notice(nid, datetime.fromisoformat(at), kind, agent, mac, title, text, link, ref,
                  phone, datetime.fromisoformat(read) if read else None)  # fmt: skip


def unread_notices(db: sqlite3.Connection, *, site_id: int, now: datetime) -> int:
    """The bell: notices due by now that the owner has not read."""
    sql = "SELECT COUNT(*) FROM notices WHERE site_id = ? AND at <= ? AND read IS NULL"
    return db.execute(sql, (site_id, _utc(now))).fetchone()[0]


def read_notices(db: sqlite3.Connection, *, site_id: int, now: datetime,
                 ids: Sequence[int] | None = None) -> int:  # fmt: skip
    """Mark these notices read (None: every one due by now); how many were unread."""
    sql = "UPDATE notices SET read = ? WHERE site_id = ? AND read IS NULL AND at <= ?"
    args: list[Any] = [_utc(now), site_id, _utc(now)]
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
                          (site_id, _utc(before))).rowcount  # fmt: skip

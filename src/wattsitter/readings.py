"""energy.db, read only. It belongs to the logger: the app never writes it (ADR-006).

Each row is one plug's reading in one logger round, with its time as UTC ISO text.
"""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

QUARTER = timedelta(minutes=15)
MAX_GAP = timedelta(minutes=5)  # a longer gap in readings restarts the count
STANDBY_W = 1.0  # a relay on under this is standby; with no relay known, this or more is on


def connect(path: str | Path) -> sqlite3.Connection:
    """Open energy.db read-only. Any write through this connection fails."""
    return sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True)


def power(
    db: sqlite3.Connection, *, plug: str, start: datetime, end: datetime
) -> list[tuple[datetime, float]]:
    """One plug's minute readings in [start, end), oldest first; failed reads skipped."""
    sql = """SELECT ts_utc, power_w FROM readings
             WHERE plug = ? AND ts_utc >= ? AND ts_utc < ? AND power_w IS NOT NULL
             ORDER BY ts_utc"""
    rows = db.execute(sql, (plug, *utc_bounds(start, end)))
    return [(datetime.fromisoformat(ts), w) for ts, w in rows]


def counter(
    db: sqlite3.Connection, *, plug: str, start: datetime, end: datetime
) -> list[tuple[datetime, float]]:
    """The plug's own energy meter (total kWh) in [start, end), oldest first."""
    sql = """SELECT ts_utc, total_kwh FROM readings
             WHERE plug = ? AND ts_utc >= ? AND ts_utc < ? AND total_kwh IS NOT NULL
             ORDER BY ts_utc"""
    rows = db.execute(sql, (plug, *utc_bounds(start, end)))
    return [(datetime.fromisoformat(ts), total) for ts, total in rows]


def last_rounds(
    db: sqlite3.Connection, *, n: int, end: datetime
) -> list[tuple[datetime, dict[str, bool]]]:
    """The logger's last n rounds before `end`, oldest first: which plugs answered."""
    sql = """SELECT ts_utc, plug, error IS NULL FROM readings
             WHERE ts_utc IN (SELECT DISTINCT ts_utc FROM readings
                              WHERE ts_utc < ? ORDER BY ts_utc DESC LIMIT ?)
             ORDER BY ts_utc"""
    rounds: dict[str, dict[str, bool]] = {}
    for ts, plug, answered in db.execute(sql, (end.astimezone(UTC).isoformat(), n)):
        rounds.setdefault(ts, {})[plug] = bool(answered)
    return [(datetime.fromisoformat(ts), plugs) for ts, plugs in rounds.items()]


def last_round(db: sqlite3.Connection, *, end: datetime) -> datetime | None:
    """When the logger's newest round before `end` was, failed reads included. None if none."""
    sql = "SELECT MAX(ts_utc) FROM readings WHERE ts_utc < ?"
    (ts,) = db.execute(sql, (end.astimezone(UTC).isoformat(),)).fetchone()
    return datetime.fromisoformat(ts) if ts else None


def last_good(db: sqlite3.Connection, *, start: datetime, end: datetime) -> dict[str, datetime]:
    """Each plug's newest reading in [start, end) that worked. A plug with none is left out."""
    sql = """SELECT plug, MAX(ts_utc) FROM readings WHERE ts_utc >= ? AND ts_utc < ?
             AND error IS NULL GROUP BY plug"""
    rows = db.execute(sql, utc_bounds(start, end))
    return {plug: datetime.fromisoformat(ts) for plug, ts in rows}


def answered(db: sqlite3.Connection, *, plug: str | None, start: datetime, end: datetime) -> bool:
    """Did this plug (or, with None, any plug) answer at least once in [start, end)?"""
    sql = "SELECT 1 FROM readings WHERE ts_utc >= ? AND ts_utc < ? AND error IS NULL"
    args: tuple[str, ...] = utc_bounds(start, end)
    if plug is not None:
        sql, args = sql + " AND plug = ?", (*args, plug)
    return db.execute(sql + " LIMIT 1", args).fetchone() is not None


def back_after(db: sqlite3.Connection, *, after: datetime) -> datetime | None:
    """The first reading after a time that worked, from any plug: when the logger and the
    plugs were back. None if none came yet."""
    sql = "SELECT MIN(ts_utc) FROM readings WHERE ts_utc > ? AND error IS NULL"
    (ts,) = db.execute(sql, (after.astimezone(UTC).isoformat(),)).fetchone()
    return datetime.fromisoformat(ts) if ts else None


def relays(db: sqlite3.Connection, *, since: datetime) -> dict[str, bool | None]:
    """Each plug's relay in the logger's newest round since a time (the round `latest`
    reads): None when it was not read. Empty with no such round, or an energy.db from
    before the relay column."""
    if not _has_relay(db):
        return {}
    sql = """SELECT plug, relay FROM readings
             WHERE ts_utc = (SELECT MAX(ts_utc) FROM readings WHERE ts_utc >= ?)"""
    rows = db.execute(sql, (since.astimezone(UTC).isoformat(),))
    return {plug: None if r is None else bool(r) for plug, r in rows}


def relay(db: sqlite3.Connection, *, plug: str, start: datetime, end: datetime) -> bool | None:
    """One plug's relay at its newest reading in [start, end); None if not read or none."""
    if not _has_relay(db):
        return None
    sql = """SELECT relay FROM readings WHERE plug = ? AND ts_utc >= ? AND ts_utc < ?
             ORDER BY ts_utc DESC LIMIT 1"""
    row = db.execute(sql, (plug, *utc_bounds(start, end))).fetchone()
    return None if row is None or row[0] is None else bool(row[0])


def _has_relay(db: sqlite3.Connection) -> bool:
    return "relay" in [r[1] for r in db.execute("PRAGMA table_info(readings)")]


def utc_bounds(start: datetime, end: datetime) -> tuple[str, str]:
    """[start, end) as UTC text, to compare with the stored times."""
    # Stored as UTC ISO text, so the bounds must be UTC text too for the comparison to hold
    return start.astimezone(UTC).isoformat(), end.astimezone(UTC).isoformat()


def latest(db: sqlite3.Connection, *, since: datetime) -> dict[str, float | None]:
    """Each plug's watts in the logger's newest round since a time; None for a failed read.
    Empty if no round came since then."""
    sql = """SELECT plug, power_w FROM readings
             WHERE ts_utc = (SELECT MAX(ts_utc) FROM readings WHERE ts_utc >= ?)"""
    return dict(db.execute(sql, (since.astimezone(UTC).isoformat(),)).fetchall())


def plug_quarters(
    db: sqlite3.Connection, *, start: datetime, end: datetime
) -> list[tuple[str, datetime, float]]:
    """Each plug's mean W per quarter hour in [start, end), as (plug, quarter start, W),
    oldest first. One query, so a month of readings is read in one pass (Patterns)."""
    secs = int(QUARTER.total_seconds())
    sql = """SELECT plug, CAST(strftime('%s', ts_utc) AS INTEGER) / ? AS b, AVG(power_w)
             FROM readings WHERE ts_utc >= ? AND ts_utc < ? AND power_w IS NOT NULL
             GROUP BY b, plug ORDER BY b, plug"""
    rows = db.execute(sql, (secs, *utc_bounds(start, end)))
    return [(plug, datetime.fromtimestamp(b * secs, UTC), w) for plug, b, w in rows]


def house_power(
    db: sqlite3.Connection, *, start: datetime, end: datetime, step: timedelta = QUARTER
) -> list[tuple[datetime, float]]:
    """The whole house's watts in [start, end), one value per step (a quarter hour): each
    plug's mean in the step, added up. Failed reads skipped; steps with no reading left out."""
    secs = int(step.total_seconds())
    sql = """SELECT b, SUM(w) FROM (
               SELECT plug, CAST(strftime('%s', ts_utc) AS INTEGER) / ? AS b, AVG(power_w) AS w
               FROM readings WHERE ts_utc >= ? AND ts_utc < ? AND power_w IS NOT NULL
               GROUP BY plug, b)
             GROUP BY b ORDER BY b"""
    rows = db.execute(sql, (secs, *utc_bounds(start, end)))
    return [(datetime.fromtimestamp(b * secs, UTC), w) for b, w in rows]


def used_kwh(energy: sqlite3.Connection, plug: str, start: datetime, end: datetime) -> float:
    """kWh a plug drew from start to end, from its minute readings (gaps over 5 min skipped)."""
    rows = power(energy, plug=plug, start=start, end=end)
    return sum(w * min(_next(rows, i, end) - at, MAX_GAP).total_seconds()
               for i, (at, w) in enumerate(rows)) / 3600 / 1000  # fmt: skip


def _next(rows: list[tuple[datetime, float]], i: int, end: datetime) -> datetime:
    """When reading i stops counting: the next reading, else a minute later (but not past end)."""
    if i + 1 < len(rows):
        return rows[i + 1][0]
    return min(rows[i][0] + timedelta(minutes=1), end.astimezone(UTC))

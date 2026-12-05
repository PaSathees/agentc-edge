"""Small helpers every part of the store uses."""

import sqlite3
from datetime import UTC, datetime


def _utc(at: datetime) -> str:
    """A time as stored: ISO 8601 in UTC."""
    return at.astimezone(UTC).isoformat()


def _columns(db: sqlite3.Connection, table: str) -> list[str]:
    return [col[1] for col in db.execute(f"PRAGMA table_info({table})")]

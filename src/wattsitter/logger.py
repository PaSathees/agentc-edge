"""The logger: one reading from every plug each minute into energy.db (`wattsitter log`).

Each reading is the plug's energy (Tasmota `Status 8`), then its relay (`Power`) in a
second call: a relay that cannot be read never costs the reading. An energy.db from before
the relay column gains it in place on start (no copy of the rows).

Standard library only, and apart from the rest of the app but for the plugs' fetch, so it
keeps recording when anything else breaks. The app only ever reads energy.db (ADR-006).
"""

import http.client
import json
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from wattsitter.devices.base import fetch

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    ts_utc          TEXT NOT NULL,
    plug            TEXT NOT NULL,
    plug_time       TEXT,
    power_w         REAL,
    apparent_va     REAL,
    reactive_var    REAL,
    factor          REAL,
    voltage_v       REAL,
    current_a       REAL,
    total_kwh       REAL,
    error           TEXT,
    relay           INTEGER,
    PRIMARY KEY (ts_utc, plug)
)
"""
TIMEOUT_S = 5
INTERVAL_S = 60
INSERT = """INSERT OR IGNORE INTO readings (ts_utc, plug, plug_time, power_w, apparent_va,
    reactive_var, factor, voltage_v, current_a, total_kwh, error, relay)
    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"""
ENERGY = ("Power", "ApparentPower", "ReactivePower", "Factor", "Voltage", "Current", "Total")

# ts_utc, plug, plug_time, 7 energy readings, error (None when the read worked), relay
# (1 on, 0 off, None not read)
Row = tuple[str, str, str | None, *tuple[float | None, ...], str | None, int | None]
ERROR = 3 + len(ENERGY)  # where a Row keeps its error (the relay comes after it)
READ_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError,
               http.client.HTTPException)  # fmt: skip


def open_db(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.executescript(SCHEMA)
    if "relay" not in [r[1] for r in db.execute("PRAGMA table_info(readings)")]:
        db.execute("ALTER TABLE readings ADD COLUMN relay INTEGER")  # in place, rows kept
    return db


def read_plug(name: str, ip: str, ts_utc: str, *, timeout_s: float = TIMEOUT_S) -> Row:
    """One plug's energy readings (Tasmota `Status 8`). A failed read is a row with an error."""
    url = f"http://{ip}/cm?cmnd=Status%208"
    try:
        with fetch(url, timeout_s=timeout_s) as resp:
            sns = json.load(resp)["StatusSNS"]
        e = sns["ENERGY"]
        energy = (ts_utc, name, sns["Time"], *(e[k] for k in ENERGY), None)
    except READ_ERRORS as err:
        return (ts_utc, name, None, *([None] * len(ENERGY)), f"{type(err).__name__}: {err}",
                None)  # fmt: skip
    return (*energy, read_relay(ip, timeout_s=timeout_s))


def read_relay(ip: str, *, timeout_s: float = TIMEOUT_S) -> int | None:
    """The relay (Tasmota `Power`): 1 on, 0 off, None if it did not answer or said neither."""
    try:
        with fetch(f"http://{ip}/cm?cmnd=Power", timeout_s=timeout_s) as resp:
            got = json.load(resp)
        return {"ON": 1, "OFF": 0}.get(got.get("POWER", got.get("POWER1")))
    except READ_ERRORS:
        return None


def poll_all(plugs: dict[str, str], ts_utc: str, *, timeout_s: float = TIMEOUT_S) -> list[Row]:
    """Every plug at once, so one slow plug never delays the minute."""
    with ThreadPoolExecutor(max_workers=max(len(plugs), 1)) as pool:
        return list(pool.map(lambda p: read_plug(p[0], p[1], ts_utc, timeout_s=timeout_s),
                             plugs.items()))  # fmt: skip


def run(
    db_path: str | Path, plugs: dict[str, str], *, rounds: int | None = None,
    sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time,
) -> None:  # fmt: skip
    """Read every plug on each whole minute, forever (or `rounds` times, for tests)."""
    db, tick, done = open_db(db_path), 0.0, 0
    while rounds is None or done < rounds:
        tick = max(tick + INTERVAL_S, (clock() // INTERVAL_S + 1) * INTERVAL_S)
        sleep(max(0.0, tick - clock()))
        ts_utc = datetime.fromtimestamp(tick, UTC).isoformat()
        rows = poll_all(plugs, ts_utc)
        with db:
            db.executemany(INSERT, rows)
        failed = [r[1] for r in rows if r[ERROR]]
        print(ts_utc, f"ok={len(rows) - len(failed)}", f"failed={failed}", flush=True)
        done += 1

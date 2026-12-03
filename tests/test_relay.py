"""F1: "on" and "off" mean the plug's relay, for every device (Phase 6 UI fixes).

The logger keeps the relay with each reading, in its own call after the energy read, so a
failed relay read never costs a reading. Pages and the Assistant read it from there;
"standby" is a relay on under 1 W. Each Devices row shows the plug's own name.
"""

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from tests.fake_tasmota import FakePlug
from tests.test_agent_tools import tools  # noqa: F401 (the fixture)
from tests.test_app import NOW, client  # noqa: F401 (the fixture)
from wattsitter import app as web
from wattsitter import logger, readings, store
from wattsitter.web import devices

T = "2026-11-23T10:00:00+00:00"


@pytest.fixture
def plug():
    p = FakePlug(power_w=0.3, mac="AA:00:00:00:00:07")
    p.start()
    yield p
    p.stop()


# --- the logger


@pytest.mark.parametrize(("relay_on", "kept"), [(True, 1), (False, 0)])
def test_a_read_keeps_the_relay_after_the_energy(plug, relay_on, kept):
    plug.relay_on = relay_on
    row = logger.read_plug("Plug-7", plug.ip, T)
    assert row[3] == 0.3 and row[-2] is None and row[-1] == kept
    assert plug.commands == ["Status 8", "Power"]  # energy first, unchanged


def test_a_relay_that_cannot_be_read_still_keeps_the_energy(plug):
    plug.no_power = True  # answers Status 8, not Power
    row = logger.read_plug("Plug-7", plug.ip, T)
    assert row[3] == 0.3 and row[-2] is None and row[-1] is None


def test_a_relay_call_that_fails_is_none_not_an_error():
    assert logger.read_relay("127.0.0.1:1", timeout_s=1) is None


def test_a_plug_that_does_not_answer_has_no_relay_either():
    row = logger.read_plug("Plug-9", "127.0.0.1:1", T, timeout_s=1)
    assert str(row[-2]).startswith("URLError") and row[-1] is None


def test_an_old_energy_db_gains_the_relay_column_and_keeps_every_row(tmp_path):
    path = tmp_path / "energy.db"
    old = sqlite3.connect(path)
    old.executescript(logger.SCHEMA.replace("    relay           INTEGER,\n", ""))
    old.execute("INSERT INTO readings (ts_utc, plug, power_w) VALUES (?, 'Plug-1', 5.0)", (T,))
    old.commit()
    old.close()
    db = logger.open_db(path)
    cols = [r[1] for r in db.execute("PRAGMA table_info(readings)")]
    assert cols[-1] == "relay"
    assert db.execute("SELECT plug, power_w, relay FROM readings").fetchall() == [
        ("Plug-1", 5.0, None)
    ]
    logger.open_db(path).close()  # a second start changes nothing


def test_each_round_saves_the_relay(plug, tmp_path):
    plug.relay_on = True
    now = [1_000_030.0]
    logger.run(tmp_path / "energy.db", {"Plug-7": plug.ip}, rounds=1,
               sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])  # fmt: skip
    got = sqlite3.connect(tmp_path / "energy.db").execute("SELECT plug, relay FROM readings")
    assert got.fetchall() == [("Plug-7", 1)]


# --- reading it back


def _energy(tmp_path, rows):
    path = tmp_path / "energy.db"
    logger.open_db(path).close()
    with sqlite3.connect(path) as db:
        db.executemany("INSERT INTO readings (ts_utc, plug, power_w, relay) VALUES (?,?,?,?)",
                       rows)  # fmt: skip
    return readings.connect(path)


def test_relays_come_from_the_newest_round(tmp_path):
    old, new = "2026-11-23T09:59:00+00:00", T
    db = _energy(tmp_path, [(old, "Plug-1", 0.0, 0), (new, "Plug-1", 0.0, 1),
                            (new, "Plug-2", 0.0, 0), (new, "Plug-3", None, None)])  # fmt: skip
    since = datetime(2026, 11, 23, 9, 58, tzinfo=UTC)
    assert readings.relays(db, since=since) == {"Plug-1": True, "Plug-2": False, "Plug-3": None}
    assert readings.relays(db, since=since + timedelta(hours=1)) == {}  # no round since


def test_an_energy_db_from_before_the_column_has_no_relays(tmp_path):
    path = tmp_path / "energy.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE readings (ts_utc, plug, power_w, error)")
    assert readings.relays(readings.connect(path), since=NOW) == {}


# --- the state a row shows


def test_state_is_the_relay_with_standby_under_1_w():
    assert devices.state(True, 40.0) == "on"
    assert devices.state(True, 0.3) == "standby" and devices.state(True, 0.0) == "standby"
    assert devices.state(True, None) == "on"  # the relay answered, the energy did not
    assert devices.state(False, 0.0) == "off"
    assert devices.state(None, 40.0) == "on" and devices.state(None, 0.4) == "off"  # no relay
    assert devices.state(None, None) is None


def relay_reading(watts, relay, plug="Plug-1"):
    """One logger round in the test app's energy.db, with the relay column added."""
    energy = web.app.dependency_overrides[web.settings]().energy_db
    with sqlite3.connect(energy) as e:
        if "relay" not in [r[1] for r in e.execute("PRAGMA table_info(readings)")]:
            e.execute("ALTER TABLE readings ADD COLUMN relay INTEGER")
        e.execute("INSERT INTO readings (ts_utc, plug, power_w, error, relay)"
                  " VALUES (?, ?, ?, NULL, ?)",
                  ((NOW - timedelta(minutes=1)).isoformat(), plug, watts, relay))  # fmt: skip


def flat(text: str) -> str:
    return " ".join(text.split())


def test_a_device_on_at_0_w_shows_standby_not_off(client):  # noqa: F811
    c, _, _ = client
    relay_reading(0.0, 1)
    rows = flat(c.get("/setup").text)
    assert 'aria-label="standby"' in rows and 'aria-label="off"' not in rows
    assert 'aria-label="standby"' in flat(c.get("/devices/Plug-1").text)


def test_a_relay_off_shows_off(client):  # noqa: F811
    c, _, _ = client
    relay_reading(0.0, 0)
    assert 'aria-label="off"' in flat(c.get("/setup").text)


def test_each_row_shows_the_plugs_own_name(client):  # noqa: F811
    c, _, _ = client
    rows = flat(c.get("/setup").text)
    assert '<span class="plug-id">Plug-1</span>' in rows


def test_home_lists_a_device_on_at_0_w_as_on_now_in_standby(client):  # noqa: F811
    c, db, _ = client
    store.plug_seen(db, site_id=1, mac="BB", name="Plug-2", ip="192.0.2.12", timers_on=True,
                    now=NOW)  # fmt: skip
    relay_reading(0.0, 1)
    relay_reading(0.0, 0, plug="Plug-2")
    page = flat(c.get("/").text)
    assert 'href="/devices/Plug-1"' in page and "standby" in page
    assert 'href="/devices/Plug-2"' not in page.split("Devices on now")[1].split("</section>")[0]


# --- the Assistant's and the housemate's view


def test_house_now_says_on_off_and_standby_from_the_relay(tools):  # noqa: F811
    db = sqlite3.connect(tools.energy.execute("PRAGMA database_list").fetchone()[2])
    db.execute("ALTER TABLE readings ADD COLUMN relay INTEGER")
    db.execute("UPDATE readings SET relay = 1 WHERE plug = 'Plug-1'")
    db.execute("UPDATE readings SET relay = 1 WHERE plug = 'Plug-2'")
    db.commit()
    assert tools.run("house_now", {}) == "Desk 2: on, 5 W\n3D printer: on, 0 W (standby)"
    db.execute("UPDATE readings SET relay = 0 WHERE plug = 'Plug-2'")
    db.commit()
    assert tools.run("house_now", {}).endswith("3D printer: off, 0 W")

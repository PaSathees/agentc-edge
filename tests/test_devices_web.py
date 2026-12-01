"""Devices and one device's page (Phase 7 S3): tiles by room, the automations line, and
editing the card in the app."""

import sqlite3
from datetime import timedelta

from agentc import app as web
from agentc import notify, store
from agentc.devices.base import Timer
from agentc.house import Card
from agentc.web import devices
from tests.test_actions_web import live  # noqa: F401 (a fixture)
from tests.test_app import KEY, NOW, client  # noqa: F401 (a fixture)

ON6 = Timer(1, True, 0, "06:00", 0, "1111111", True, 1, 1)
OFF1 = Timer(2, True, 0, "01:00", 0, "1111111", True, 1, 0)


def reading(watts, ago=1, plug="Plug-1"):
    energy = web.app.dependency_overrides[web.settings]().energy_db
    with sqlite3.connect(energy) as e:
        e.execute("INSERT INTO readings VALUES (?, ?, ?, NULL)",
                  ((NOW - timedelta(minutes=ago)).isoformat(), plug, watts))  # fmt: skip


# the parts, alone


def test_the_day_line_turns_timers_into_on_spans():
    assert devices.spans([ON6, OFF1], weekday=1) == [(0, 60), (360, 1440)]  # on overnight
    assert devices.spans([OFF1, ON6], weekday=1) == [(0, 60), (360, 1440)]  # any order
    weekdays = Timer(3, True, 0, "08:00", 0, "0111110", True, 1, 1)
    off18 = Timer(4, True, 0, "18:00", 0, "0111110", True, 1, 0)
    assert devices.spans([weekdays, off18], weekday=1) == [(480, 1080)]  # a Monday
    assert devices.spans([weekdays, off18], weekday=0) == []  # Sunday: off all day
    assert devices.spans([], weekday=3) == []
    assert devices.spans([Timer(5, False, 0, "06:00", 0, "1111111", True, 1, 1)], weekday=1) == []


def test_marks_are_where_each_timer_fires_on_the_line():
    assert devices.marks([ON6, OFF1], weekday=1) == [
        {"at": 25.0, "on": True, "time": "06:00"},
        {"at": 4.2, "on": False, "time": "01:00"},
    ]


# the Devices page


def test_devices_are_tiles_grouped_by_room_with_their_kind(client):  # noqa: F811
    c, db, _ = client
    store.save_card(db, site_id=1, mac="AA", now=NOW, card=Card("media", room="living room"))
    reading(6.4)
    page = " ".join(c.get("/setup").text.split())
    assert '<article class="tile kind-media' in page and 'href="/devices/Plug-1"' in page
    assert 'id="room-living-room"' in page and 'href="#room-living-room"' in page
    assert ">6 W<" in page and "W now" in page


def test_with_no_reading_now_devices_say_so_not_zero(client):  # noqa: F811
    c, _, _ = client
    page = c.get("/setup").text
    assert "no readings now" in page and "0 W now" not in page and ">–<" in page


def test_a_write_device_has_a_real_switch_and_shadow_mode_dashes_it(live):  # noqa: F811
    c, db, _, _ = live
    page = c.get("/setup").text
    tok = notify.token(KEY, "switch", "Plug-1")
    assert 'class="switch"' in page and 'role="switch" aria-checked="true"' in page
    assert f'value="{tok}"' in page and 'action="/switch/Plug-1"' in page
    store.set_shadow(db, site_id=1, on=True, now=NOW)
    assert 'class="switch shadow"' in c.get("/setup").text


# one device's page


def test_the_device_page_shows_its_card_power_timers_and_access(live):  # noqa: F811
    c, db, _, _ = live
    store.save_timers(db, site_id=1, mac="AA", now=NOW, timers=[ON6, OFF1])
    store.save_card(db, site_id=1, mac="AA", now=NOW,
                    card=Card("media", room="living room", why={2: "night off"}))  # fmt: skip
    reading(6.0)
    page = " ".join(c.get("/devices/Plug-1").text.split())
    assert "<title>Desk 2 · Wattsitter</title>" in page and ">6 W<" in page
    assert 'class="timeline"' in page and 'style="left:25.0%;width:75.0%"' in page
    assert "On at 06:00, every day" in page and "night off" in page
    assert "Switch" in page and "config.toml" in page  # access: shown, set in config.toml
    assert 'value="living room"' in page and '<option value="media" selected>' in page
    assert 'href="/setup/Plug-1"' in page  # edit by chat


def test_saving_the_card_from_the_page_changes_it(live):  # noqa: F811
    c, db, _, _ = live
    tok = notify.token(KEY, "card", "Plug-1")
    form = {"tok": tok, "kind": "computer", "room": "study", "what": "monitor", "notes": "",
            "must_run": "no"}  # fmt: skip
    r = c.post("/devices/Plug-1/card", data=form, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/devices/Plug-1?said=Saved.")
    saved = store.load_card(db, mac="AA")
    assert (saved.kind, saved.room, saved.what, saved.must_run) == (
        "computer", "study", "monitor", False)  # fmt: skip
    c.post("/devices/Plug-1/card", data={**form, "must_run": "auto"})
    assert store.load_card(db, mac="AA").must_run is None  # back to "from its kind"
    assert c.post("/devices/Plug-1/card", data={**form, "tok": "x"}).status_code == 403
    assert c.post("/devices/Plug-1/card", data={**form, "kind": "rocket"}).status_code == 422
    assert c.post("/devices/Plug-9/card", data={**form}).status_code == 404


def test_an_unknown_device_page_is_not_found(client):  # noqa: F811
    c, _, _ = client
    assert c.get("/devices/Plug-77").status_code == 404


def test_the_switch_from_a_device_page_comes_back_to_it(live):  # noqa: F811
    c, _, _, plug = live
    tok = notify.token(KEY, "switch", "Plug-1")
    r = c.post("/switch/Plug-1", data={"on": "off", "tok": tok, "back": "device"},
               follow_redirects=False)  # fmt: skip
    assert r.headers["location"].startswith("/devices/Plug-1?said=") and not plug.relay_on

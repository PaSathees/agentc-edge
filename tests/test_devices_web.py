"""Devices and one device's page (Phase 7 S3): tiles by room, the automations line, and
editing the card in the app."""

import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.test_app import KEY, NOW
from wattsitter import app as web
from wattsitter import house, notify, store
from wattsitter.config import Device
from wattsitter.devices.base import Automations, Timer
from wattsitter.house import Card, Habit
from wattsitter.web import devices
from wattsitter.web.deps import toast_url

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


# a row's second line and state (S3b-2): the parts, alone

LOCAL = datetime(2026, 11, 2, 7, 0, tzinfo=ZoneInfo("Asia/Colombo"))  # a Monday, 07:00
ON730 = Timer(3, True, 0, "07:30", 0, "0111110", True, 1, 1)  # weekdays


@pytest.mark.parametrize(("days", "text"), [
    ("1111111", "daily"), ("0111110", "weekdays"), ("1000001", "weekends"),
    ("0101010", "Mo We Fr"), ("1100000", "Mo Su"), ("00000A0", "Fr"), ("0000000", "")])  # fmt: skip
def test_timer_days_read_as_words_or_two_letters_monday_first(days, text):
    assert devices.days_text(days) == text


def test_the_next_timer_is_the_next_on_or_off_to_fire_with_a_count_of_the_rest():
    sunrise = Timer(4, True, 1, "00:00", 0, "1111111", True, 1, 1)  # counted, never "next"
    off = Timer(5, False, 0, "07:10", 0, "1111111", True, 1, 0)  # not enabled: left out
    assert devices.next_timer([OFF1, ON730, sunrise, off], local=LOCAL) == (ON730, 2)
    later = LOCAL.replace(hour=8)
    assert devices.next_timer([ON730, OFF1], local=later) == (OFF1, 1)  # tomorrow 01:00
    friday = LOCAL.replace(day=6, hour=8)
    assert devices.next_timer([ON730], local=friday) == (ON730, 0)  # Monday next week
    assert devices.next_timer([ON730], local=LOCAL.replace(minute=30)) == (ON730, 0)  # now: a week
    assert devices.next_timer([sunrise, off], local=LOCAL) is None
    never = Timer(6, True, 0, "09:00", 0, "0000000", True, 1, 1)  # no day ticked
    assert devices.next_timer([never], local=LOCAL) is None
    assert devices.next_timer([], local=LOCAL) is None


def test_a_countdown_runs_while_the_plugs_auto_off_has_time_left():
    on_at = (LOCAL - timedelta(hours=1), True)
    assert devices.countdown(on_at, 7920.0, LOCAL) == "turns off in 1 h 12 min"
    assert devices.countdown(on_at, 4320.0, LOCAL) == "turns off in 12 min"
    assert devices.countdown(on_at, 7200.0, LOCAL) == "turns off in 1 h"
    assert devices.countdown(on_at, 3600.0, LOCAL) is None  # ran out
    assert devices.countdown(on_at, None, LOCAL) is None  # no auto-off
    assert devices.countdown((on_at[0], False), 7920.0, LOCAL) is None  # last switch was off
    assert devices.countdown(None, 7920.0, LOCAL) is None


def test_a_warning_says_what_is_wrong_in_plain_words():
    zone = ZoneInfo("Asia/Colombo")
    seen = LOCAL.replace(hour=6, minute=3)
    assert devices.warning(write=True, on=None, watts=5.0, last=seen, now=LOCAL,
                           zone=zone) == "Not answering"  # fmt: skip
    assert devices.warning(write=False, on=None, watts=None, last=seen, now=LOCAL,
                           zone=zone) == "No reading since 06:03"  # fmt: skip
    assert devices.warning(write=False, on=None, watts=None, last=None, now=LOCAL,
                           zone=zone) == "No reading now"  # fmt: skip
    assert devices.warning(write=True, on=True, watts=5.0, last=seen, now=LOCAL, zone=zone) is None


def test_the_second_line_is_the_first_that_applies():
    timer = (ON730, 1)
    assert devices.line(warning="Not answering", countdown="turns off in 5 min", timer=timer,
                        what="a TV") == {"kind": "warn", "text": "Not answering"}  # fmt: skip
    assert devices.line(warning=None, countdown="turns off in 5 min", timer=timer, what="a TV"
                        ) == {"kind": "countdown", "text": "turns off in 5 min"}  # fmt: skip
    assert devices.line(warning=None, countdown=None, timer=timer, what="a TV") == {
        "kind": "timer", "on": True, "time": "07:30", "days": "weekdays", "more": 1}  # fmt: skip
    assert devices.line(warning=None, countdown=None, timer=None, what="a TV") == {
        "kind": "text", "text": "a TV"}  # fmt: skip
    assert devices.line(warning=None, countdown=None, timer=None, what="") == {
        "kind": "text", "text": "Not set up yet"}  # fmt: skip


def test_on_and_off_come_from_the_relay_else_from_the_watts():
    assert devices.state(True, 0.0) == "standby" and devices.state(False, 40.0) == "off"
    assert devices.state(None, 1.0) == "on" and devices.state(None, 0.4) == "off"
    assert devices.state(None, None) is None


# the Devices page (S3b-2): rows by group


def test_devices_are_rows_in_the_owners_groups_with_their_kind_colour(client):
    c, db, _ = client
    store.save_card(db, site_id=1, mac="AA", now=NOW,
                    card=Card("media", room="living room", what="the TV box"))  # fmt: skip
    reading(6.4)
    page = " ".join(c.get("/setup").text.split())
    assert '<h2 class="grp">Living room</h2>' in page and page.count('href="/groups"') == 1  # D1
    assert 'class="row kind-media"' in page and 'href="/devices/Plug-1"' in page
    assert "the TV box" in page and ">6 W<" in page and "6 W</b>" not in page  # no total (D1)
    assert 'aria-label="on"' in page  # read only: the state as an icon with a word
    assert [g.name for g in store.groups(db, site_id=1)] == ["Living room"]  # made on first open


def test_the_header_is_the_title_alone_and_one_edit_groups_link_sits_below_it(client):
    c, _, _ = client
    page = " ".join(c.get("/setup").text.split())
    assert '<div class="title-row"><h1>Devices</h1></div>' in page  # D1: no watts or count
    assert page.count('href="/settings"') == 3  # watch-only row, sidebar, gear: no Settings row
    assert page.count("Edit groups") == 1 and '<a class="edit-groups" href="/groups">' in page
    assert 'action="/watch-only"' not in page  # the switch itself lives on Settings now


def test_the_watch_only_row_shows_only_when_watch_only_is_on(client):
    c, db, _ = client
    store.set_watch_only(db, site_id=1, on=False, now=NOW)
    assert "Watch-only mode" not in c.get("/setup").text
    store.set_watch_only(db, site_id=1, on=True, now=NOW)
    page = " ".join(c.get("/setup").text.split())
    assert "Watch-only mode" in page and page.count('href="/settings"') == 3


def test_with_no_reading_now_a_row_says_so_not_zero(client):
    c, db, _ = client
    store.save_card(db, site_id=1, mac="AA", now=NOW, card=Card("media"))  # set up: watts show
    page = " ".join(c.get("/setup").text.split())
    assert "0 W now" not in page and ">–<" in page
    assert "No reading now" in page and 'aria-label="on"' not in page
    assert 'aria-label="off"' not in page  # no reading: no state either way


def test_a_row_shows_its_next_timer_with_days_and_the_count_of_the_rest(client):
    c, db, _ = client
    store.save_timers(db, site_id=1, mac="AA", now=NOW, timers=[ON730, OFF1])
    reading(0.2)
    page = " ".join(c.get("/setup").text.split())
    assert 'aria-label="on at"' in page and "07:30 weekdays" in page
    assert '<span class="more">+1<span class="sr"> more timer</span></span>' in page
    assert 'aria-label="off"' in page
    db.execute("UPDATE plugs SET timers_on = 0")  # the plug's Timers switch is off
    db.commit()
    page = " ".join(c.get("/setup").text.split())
    assert "07:30" not in page and "Not set up yet" in page


def test_a_write_device_has_a_real_switch_and_watch_only_dashes_it(live):
    c, db, _, _ = live
    page = c.get("/setup").text
    tok = notify.token(KEY, "switch", "Plug-1")
    assert 'class="switch"' in page and 'role="switch" aria-checked="true"' in page
    assert f'value="{tok}"' in page and 'action="/switch/Plug-1"' in page
    store.set_watch_only(db, site_id=1, on=True, now=NOW)
    assert 'class="switch watch-only"' in c.get("/setup").text


def test_a_switch_on_with_auto_off_shows_the_countdown(live):
    c, db, _, _ = live
    store.save_automations(db, site_id=1, mac="AA", now=NOW, automations=Automations(7200, ()))
    store.add_audit(db, site_id=1, at=NOW - timedelta(minutes=48), actor="code", action="write",
                    ref="plug:Plug-1", detail={"does": "switch_on", "why": "devices"})  # fmt: skip
    reading(30.0)
    assert "turns off in 1 h 12 min" in c.get("/setup").text


# one device's page


def page_of(c, url="/devices/Plug-1"):
    return " ".join(c.get(url).text.split())  # one space between tags and words


def test_the_device_page_reads_first_in_the_agreed_order(live):
    c, db, _, _ = live
    store.save_timers(db, site_id=1, mac="AA", now=NOW, timers=[ON6, OFF1])
    reading(6.0)
    page = page_of(c)
    assert "<title>Desk 2 · Wattsitter</title>" in page and ">6 W<" in page
    order = ["<h1", 'class="chart', ">Automations<", ">What Wattsitter learned<",
             ">What Wattsitter can do<", ">About<"]  # fmt: skip
    at = [page.index(x) for x in order]
    assert at == sorted(at)
    assert "card-form" not in page and 'href="/devices/Plug-1/edit"' in page  # Edit opens it


def test_the_power_chart_has_a_usual_line_time_marks_the_top_and_one_stats_line(live):
    c, _, _, _ = live
    for ago in range(1, 120):  # the last two hours at 60 W; the same hours a day back at 30 W
        reading(60.0, ago)
        reading(30.0, ago + 1440)
    page = page_of(c)
    assert 'class="usual"' in page and 'class="line"' in page and ">60 W<" in page  # the top
    assert 'style="left:0.0%">07:00<' in page and 'style="left:33.3%">15:00<' in page
    assert 'style="left:66.7%">23:00<' in page and "<span>now</span>" in page
    assert '<b class="num">0.12</b> kWh' in page  # 119 minutes at 60 W
    assert "100% above usual" in page and '<b class="num">0.05</b> kg CO2e' in page


def test_the_chart_leaves_out_what_it_cannot_know(live):
    c, _, _, _ = live
    cfg = web.app.dependency_overrides[web.settings]()
    web.app.dependency_overrides[web.settings] = lambda: replace(cfg, factor=None)
    reading(60.0, 30)
    reading(60.0, 5)  # two quarter hours, so a line
    page = page_of(c)
    assert 'class="line"' in page and "kg CO2e" not in page  # no carbon factor set
    assert 'class="usual"' not in page and "usual<" not in page  # no day before to compare


def test_with_no_readings_the_chart_says_so(live):
    c, _, _, _ = live
    page = page_of(c)
    assert 'class="chart' in page and "No readings in the last 24 hours." in page


def test_every_timer_shows_its_on_or_off_icon_time_and_days(live):
    c, db, _, _ = live
    store.save_timers(db, site_id=1, mac="AA", now=NOW, timers=[ON6, OFF1])
    store.save_card(db, site_id=1, mac="AA", now=NOW, card=Card("media", why={2: "night off"}))
    page = page_of(c)
    assert 'class="timeline"' in page and 'style="left:25.0%;width:75.0%"' in page
    assert 'aria-label="on at"' in page and '<b class="num">06:00</b> daily' in page
    assert 'aria-label="off at"' in page and '<b class="num">01:00</b> daily' in page
    assert "night off" in page and "set by you" in page
    assert 'aria-label="Today: on 00:00 to 01:00, on 06:00 to 24:00"' in page


def test_each_habit_shows_its_time_source_count_and_a_forget_button(live):
    c, db, _, _ = live
    tap = store.add_habit(
        db,
        site_id=1,
        mac="AA",
        now=NOW,
        habit=Habit("Charging, up to 45 W", "0101000", "19:00", "22:00", "tap"),
    )
    chat = store.add_habit(
        db,
        site_id=1,
        mac="AA",
        now=NOW,
        habit=Habit("On with the TV", "1111111", "18:00", "23:30", "chat"),
    )
    store.add_habit(db, site_id=1, mac="AA", now=NOW,
                    habit=Habit("Low at night", "0111110", "01:00", "06:00", "setup"))  # fmt: skip
    db.execute("UPDATE habits SET matched = 12 WHERE id = ?", (chat,))
    db.commit()
    page = page_of(c)
    assert "Charging, up to 45 W" in page and "19:00–22:00</span> Mo We" in page
    assert "18:00–23:30</span> daily" in page and "01:00–06:00</span> weekdays" in page
    assert ">Your tap<" in page and ">Assistant chat<" in page and ">You taught it<" in page
    assert page.count('aria-label="Assistant"') == 2  # the parrot on chat and teach chat
    assert '>12×</span><span class="sr">seen 12 times<' in page and ">seen 0 times<" in page
    assert f'action="/devices/Plug-1/habits/{tap}/forget"' in page
    assert 'href="/setup/Plug-1"' in page and "Teach it something new" in page


def test_with_no_habits_the_page_says_how_to_add_one(live):
    c, _, _, _ = live
    assert "Nothing learned yet." in page_of(c)


def test_the_device_page_says_where_habits_come_from_and_drops_old_hints(live):
    c, _, _, _ = live
    page = page_of(c)
    assert "It learns from the Planner, the Housemate and you." in page
    assert "only lower it" not in page and "It&#39;s OK" not in page and "It's OK" not in page


def test_forget_ends_a_habit_of_this_plug_with_the_form_token(live):
    c, db, _, _ = live
    hid = store.add_habit(
        db,
        site_id=1,
        mac="AA",
        now=NOW,
        habit=Habit("On with the TV", "1111111", "18:00", "23:30", "chat"),
    )
    url, tok = f"/devices/Plug-1/habits/{hid}/forget", notify.token(KEY, "habit", "Plug-1")
    assert c.post(url, data={"tok": "x"}).status_code == 403
    assert c.post(f"/devices/Plug-1/habits/{hid + 1}/forget", data={"tok": tok}).status_code == 404
    r = c.post(url, data={"tok": tok}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/devices/Plug-1?said=")
    assert store.habits(db, mac="AA") == []
    assert c.post(url, data={"tok": tok}).status_code == 404  # once only


def test_the_access_control_says_its_ceiling_in_plain_words(live):
    c, _, _, _ = live
    page = page_of(c)
    assert ">Nothing<" in page and ">Suggest<" in page and ">Switch<" in page
    assert "Ask me" not in page and " disabled" not in page
    assert "it can turn this plug off when you tap OK, and set timers 9 to 16" in page
    assert "The hub allows up to" not in page and "only lower it" not in page
    cfg = web.app.dependency_overrides[web.settings]()
    advice = {"Plug-1": Device("Desk 2", access="advice")}
    web.app.dependency_overrides[web.settings] = lambda: replace(cfg, devices=advice)
    page = page_of(c)
    assert 'value="write" disabled' in page  # the ceiling shows as the greyed choice
    assert "it asks you first and never switches this plug" in page


def test_a_device_that_must_stay_on_says_so_by_its_access(live):
    c, db, _, _ = live
    store.save_card(db, site_id=1, mac="AA", now=NOW, card=Card("fridge"))
    page = page_of(c)
    assert "it can set timers 9 to 16, but never turns this plug off." in page
    assert "can turn this plug off when you tap OK" not in page
    assert "Never switched off: it must stay on (from its type: fridge)." in page
    assert "Never switched off, and no unusual-use alerts." in page  # About says what it does
    store.save_card(db, site_id=1, mac="AA", now=NOW, card=Card("fridge", must_run=False))
    page = page_of(c)
    assert "Never switched off" not in page and "can turn this plug off when you tap OK" in page


def test_must_run_set_in_config_toml_is_locked_on_the_page(live):
    c, db, _, _ = live
    cfg = web.app.dependency_overrides[web.settings]()
    must = Device("Desk 2", access="write", must_run=True)
    web.app.dependency_overrides[web.settings] = lambda: replace(cfg, devices={"Plug-1": must})
    store.save_card(db, site_id=1, mac="AA", now=NOW, card=Card("lamp", must_run=False))
    page = page_of(c)
    assert "Never switched off: it must stay on (set in config.toml)." in page
    edit = " ".join(c.get("/devices/Plug-1/edit").text.split())
    assert 'name="must_run"' not in edit and "Yes, set in config.toml" in edit


def test_stays_on_says_who_set_it():
    assert devices.stays_on(Card("router")) == (
        "Never switched off: it must stay on (from its type: router)."
    )
    assert devices.stays_on(Card("light", must_run=True)) == (
        "Never switched off: it must stay on (you set this)."
    )
    assert devices.stays_on(Card("light")) is None


def test_about_keeps_long_text_whole(live):
    c, db, _, _ = live
    long = "PeoTV box. A laptop sometimes charges here too, " * 3
    store.save_card(db, site_id=1, mac="AA", now=NOW,
                    card=Card("media", room="living room", what=long.strip()))  # fmt: skip
    page = page_of(c)
    assert f'<span class="v">{long.strip()}</span>' in page  # whole: the page wraps it
    assert "no (from its type)" in page


def test_edit_shows_the_card_form_and_save_comes_back(live):
    c, db, _, _ = live
    store.save_card(db, site_id=1, mac="AA", now=NOW, card=Card("media", room="living room"))
    page = page_of(c, "/devices/Plug-1/edit")
    assert "Edit Desk 2" in page and 'action="/devices/Plug-1/card"' in page
    assert 'value="living room"' in page and 'name="kind" value="media" checked>' in page
    assert page.count('name="kind"') == len(house.KINDS)  # one tile per type, each with its icon
    assert 'class="kind kind-media"' in page and 'name="must_run" value="auto" checked>' in page
    assert ">By type</label>" in page and "From its type" not in page  # fits a 320 px phone
    assert "By type: a fridge or router stays on." in page
    assert '<a class="cancel" href="/devices/Plug-1">' in page and 'href="/setup/Plug-1"' in page
    assert "set in config.toml" in page  # the name and plug: shown, not edited
    assert c.get("/devices/Plug-77/edit").status_code == 404


def test_the_setup_chat_is_teach_it_something_new_and_goes_back_to_the_device(live):
    c, _, _, _ = live
    page = page_of(c, "/setup/Plug-1")
    assert "Teach it something new" in page and 'href="/devices/Plug-1"' in page
    assert 'aria-label="Assistant"' in page and "About the Desk 2." in page


def test_saving_the_card_from_the_page_changes_it(live):
    c, db, _, _ = live
    tok = notify.token(KEY, "card", "Plug-1")
    form = {"tok": tok, "kind": "computer", "room": "study", "what": "monitor", "notes": "",
            "must_run": "no"}  # fmt: skip
    r = c.post("/devices/Plug-1/card", data=form, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (
        303,
        toast_url("/devices/Plug-1", "Saved.", KEY),
    )  # signed: a link cannot add words
    saved = store.load_card(db, mac="AA")
    assert (saved.kind, saved.room, saved.what, saved.must_run) == (
        "computer", "study", "monitor", False)  # fmt: skip
    c.post("/devices/Plug-1/card", data={**form, "must_run": "auto"})
    assert store.load_card(db, mac="AA").must_run is None  # back to "from its kind"
    assert c.post("/devices/Plug-1/card", data={**form, "tok": "x"}).status_code == 403
    assert c.post("/devices/Plug-1/card", data={**form, "kind": "rocket"}).status_code == 422
    assert c.post("/devices/Plug-9/card", data={**form}).status_code == 404


def test_an_unknown_device_page_is_not_found(client):
    c, _, _ = client
    assert c.get("/devices/Plug-77").status_code == 404


def test_the_switch_from_a_device_page_comes_back_to_it(live):
    c, _, _, plug = live
    tok = notify.token(KEY, "switch", "Plug-1")
    r = c.post("/switch/Plug-1", data={"on": "off", "tok": tok, "back": "device"},
               follow_redirects=False)  # fmt: skip
    assert r.headers["location"].startswith("/devices/Plug-1?said=") and not plug.relay_on


def test_a_plug_with_no_card_offers_set_up_and_keeps_its_switch(client):
    c, db, _ = client
    page = " ".join(c.get("/setup").text.split())
    assert '<a class="btn btn-quiet setup-btn" href="/setup/Plug-1">' in page  # D4
    store.save_card(db, site_id=1, mac="AA", now=NOW, card=Card("media"))
    assert 'href="/setup/Plug-1"' not in c.get("/setup").text


def test_a_rows_watts_and_switch_sit_together_on_the_right(client):
    """On a 320 px phone the switch no longer wraps to a line of its own: the watts and the
    state stack in one column beside the name."""
    c, db, _ = client
    store.save_card(db, site_id=1, mac="AA", now=NOW, card=Card("media"))
    reading(6.4)
    page = " ".join(c.get("/setup").text.split())
    assert '<span class="end"><span class="num w">6 W</span>' in page

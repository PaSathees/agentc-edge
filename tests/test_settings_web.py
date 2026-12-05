"""The Settings page with real controls (UI v2 S6b): watch-only mode and its end date, quiet
hours, ntfy and which kinds reach the phone, a test push, the monthly goal, what config.toml
sets (with a lock), who is signed in, and the version."""

from dataclasses import replace
from datetime import date, time

import pytest
from fastapi.testclient import TestClient

from tests.test_app import KEY, NOW, client  # noqa: F401 (a fixture)
from wattsitter import app as web
from wattsitter import limits, notify, prefs, store
from wattsitter.config import Owner
from wattsitter.owner import Quiet
from wattsitter.web import login
from wattsitter.web.settings import up_words

TOK = notify.token(KEY, "settings")


def flat(text):
    return " ".join(text.split())


@pytest.fixture
def signed_in(client, monkeypatch):  # noqa: F811
    """The app with a password, signed in."""
    c, db, said = client
    monkeypatch.setattr(login, "LAST_WRONG", [0.0])
    web.app.dependency_overrides[login.login] = lambda: login.Login("pw")
    c.post("/login", data={"password": "pw", "next": "/"})
    return c, db, said


def section(page, name):
    start = page.index(f'<p class="grp">{name}</p>')
    end = page.find('<p class="grp">', start + 1)
    return page[start : end if end > 0 else len(page)]


def test_the_sections_come_in_the_boards_order(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/settings").text)
    names = ["Agents", "Notifications", "Goal and rates", "You"]
    assert sorted(names, key=lambda n: page.index(f'<p class="grp">{n}</p>')) == names


def test_what_config_sets_is_read_only_with_a_lock(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/settings").text)
    rates = section(page, "Goal and rates")
    for words in ("Electricity price", "Grid carbon", "AI spend limit"):
        row = rates[rates.index(words) :]
        row = row[: row.index("</div>")]
        assert 'aria-label="set in config.toml"' in row and "<input" not in row, words
    assert "LKR 51.28" in rates and "0.4242" in rates and "$3.00" in rates
    agents = section(page, "Agents")
    assert "Most Wattsitter may do" in agents and 'aria-label="set in config.toml"' in agents
    assert '<a class="row set link" href="/setup">' in agents  # S3: to the device pages
    assert "Items with a lock can't be changed here. Update config.toml on the hub." in page


def test_watch_only_mode_is_a_plain_switch(client):  # noqa: F811
    c, _, _ = client
    agents = section(flat(c.get("/settings").text), "Agents")
    assert '<span class="main">Watch-only mode<span class="caption">To turn it off' in agents
    assert "is off" not in agents and "A tap on Off" not in agents  # S1: no second line


# quiet hours


def test_quiet_hours_show_and_save(client):  # noqa: F811
    c, db, _ = client
    page = flat(c.get("/settings").text)
    assert "No notifications between</span>" in page  # S2
    assert 'name="start" value="23:30"' in page and 'name="end" value="07:00"' in page
    r = c.post("/settings/quiet", data={"tok": TOK, "start": "22:00", "end": "06:30"},
               follow_redirects=False)  # fmt: skip
    assert (r.status_code, r.headers["location"]) == (303, "/settings")
    assert prefs.quiet_hours(db, site_id=1) == Quiet(time(22, 0), time(6, 30))


@pytest.mark.parametrize(("tok", "start", "end", "code"),
                         [("bad", "22:00", "06:00", 403), (TOK, "22:00", "22:00", 422),
                          (TOK, "nope", "06:00", 422)])  # fmt: skip
def test_quiet_hours_need_the_token_and_2_times(client, tok, start, end, code):  # noqa: F811
    c, db, _ = client
    data = {"tok": tok, "start": start, "end": end}
    assert c.post("/settings/quiet", data=data).status_code == code
    assert prefs.quiet_hours(db, site_id=1) == Quiet.parse("23:30-07:00")


def test_quiet_hours_switch_off_for_notifications_at_any_time(client):  # noqa: F811
    c, db, _ = client
    r = c.post("/settings/quiet/on", data={"tok": TOK, "on": "off"}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/settings")
    hours = prefs.quiet_hours(db, site_id=1)
    assert not hours.on and not hours.holds(time(2, 0)) and str(hours) == "23:30-07:00"
    page = flat(c.get("/settings").text)
    assert "Off: notifications at any time." in page and 'name="start"' not in page
    assert c.post("/settings/quiet/on", data={"tok": "bad", "on": "on"}).status_code == 403
    assert c.post("/settings/quiet/on", data={"tok": TOK, "on": "maybe"}).status_code == 422
    c.post("/settings/quiet/on", data={"tok": TOK, "on": "on"})
    assert prefs.quiet_hours(db, site_id=1).holds(time(2, 0))  # the times were kept


# which kinds reach the phone


def test_each_push_kind_is_a_switch_named_by_its_agent(client):  # noqa: F811
    c, db, _ = client
    pushes = section(flat(c.get("/settings").text), "Notifications")
    rows = pushes.split('<div class="row set">')
    for label, who in (
        ("Housemate needs you", "Housemate"),
        ("Hub outages", "Hub"),
        ("Planner weekly plan", "Planner"),
        ("Housemate daily notes", "Housemate"),
    ):
        (row,) = [r for r in rows if f'aria-label="Push {label}"' in r]
        assert f'aria-label="{who}"' in row, label
    assert pushes.count('aria-checked="true"') == 4  # ntfy and 3 kinds: notes start off (S5)
    r = c.post("/settings/push", data={"tok": TOK, "kind": "note", "on": "on"},
               follow_redirects=False)  # fmt: skip
    assert r.status_code == 303 and prefs.pushes(db, site_id=1)["note"]
    pushes = section(flat(c.get("/settings").text), "Notifications")
    assert pushes.count('aria-checked="true"') == 5


def test_ntfy_off_keeps_notices_in_the_app_and_hides_the_kinds(client):  # noqa: F811
    c, db, _ = client
    r = c.post("/settings/ntfy", data={"tok": TOK, "on": "off"}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/settings")
    assert not prefs.ntfy(db, site_id=1) and not prefs.push_on(db, site_id=1, kind="ask")
    pushes = section(flat(c.get("/settings").text), "Notifications")
    assert "Off: notifications stay in the app only." in pushes
    assert "Push Hub outages" not in pushes and 'action="/settings/test"' not in pushes
    assert c.post("/settings/ntfy", data={"tok": "bad", "on": "on"}).status_code == 403
    assert c.post("/settings/ntfy", data={"tok": TOK, "on": "maybe"}).status_code == 422
    c.post("/settings/ntfy", data={"tok": TOK, "on": "on"})
    assert prefs.push_on(db, site_id=1, kind="ask")


def test_ntfy_off_also_stops_the_done_after_a_tap(client):  # noqa: F811
    c, _, _ = client
    cfg = replace(web.app.dependency_overrides[web.settings](), owner=Owner("http://h"))
    assert web.publisher(cfg, KEY) is not None
    c.post("/settings/ntfy", data={"tok": TOK, "on": "off"})
    assert web.publisher(cfg, KEY) is None  # what a tap's "Done" would be sent with


def test_the_phone_line_says_where_the_animal_shows(client):  # noqa: F811
    c, db, _ = client
    assert "Animal emoji in the title: iPhone allows no custom icon." in c.get("/settings").text
    prefs.set_phone(db, site_id=1, kind="android")
    assert "Each agent's animal is the icon." in c.get("/settings").text


@pytest.mark.parametrize(("tok", "kind", "on", "code"), [("bad", "note", "off", 403),
                                                         (TOK, "all", "off", 422),
                                                         (TOK, "note", "maybe", 422)])  # fmt: skip
def test_a_push_switch_needs_the_token_a_kind_and_on_or_off(client, tok, kind, on, code):  # noqa: F811
    c, _, _ = client
    data = {"tok": tok, "kind": kind, "on": on}
    assert c.post("/settings/push", data=data).status_code == code


# a test push


def test_send_a_test_pushes_the_hubs_ping(client):  # noqa: F811
    c, _, said = client
    r = c.post("/settings/test", data={"tok": TOK}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/settings?said=sent")
    (m,) = said
    assert m.title == "Wattsitter test" and m.agent == "hub"
    assert "Sent. Check your phone." in c.get(r.headers["location"]).text


def test_a_test_push_needs_the_token_and_says_when_it_cannot_go(client):  # noqa: F811
    c, _, said = client
    assert c.post("/settings/test", data={"tok": "bad"}).status_code == 403
    web.app.dependency_overrides[web.publisher] = lambda: None
    page = c.post("/settings/test", data={"tok": TOK}).text
    assert "Not sent: set WATTSITTER_HUB in .env first." in page and said == []

    def down(m):
        raise notify.NotSent("ntfy at x: refused")

    web.app.dependency_overrides[web.publisher] = lambda: down
    assert "Not sent: ntfy did not take it." in c.post("/settings/test", data={"tok": TOK}).text


# the monthly goal


def test_the_goal_is_set_in_the_app_and_used_everywhere(client):  # noqa: F811
    c, db, _ = client
    rates = section(flat(c.get("/settings").text), "Goal and rates")
    goal = rates[rates.index("Monthly goal") :]
    assert "<input" in goal[: goal.index("</form>")] and "Not set" in goal
    r = c.post("/settings/goal", data={"tok": TOK, "kg": "58"}, follow_redirects=False)
    assert r.status_code == 303 and prefs.goal_kg(db, site_id=1) == 58.0
    cfg = web.app.dependency_overrides[web.settings]()
    got = limits.limited(cfg, db, 1).goal
    assert got and got.month_kg == 58.0
    assert 'name="kg" value="58"' in flat(c.get("/settings").text)


def test_the_apps_goal_replaces_configs_and_keeps_its_at_risk(client):  # noqa: F811
    _, db, _ = client
    cfg = web.app.dependency_overrides[web.settings]()
    prefs.set_goal_kg(db, site_id=1, kg=58.0)
    got = limits.limited(replace(cfg, goal=limits.config.Goal(4.0, 0.8)), db, 1).goal
    assert got == limits.config.Goal(58.0, 0.8)
    assert limits.limited(replace(cfg, factor=None), db, 1).goal is None  # needs [carbon]


@pytest.mark.parametrize(("kg", "code"), [("0", 422), ("10001", 422), ("x", 422)])
def test_the_goal_must_be_a_sane_number(client, kg, code):  # noqa: F811
    c, db, _ = client
    assert c.post("/settings/goal", data={"tok": TOK, "kg": kg}).status_code == code
    assert c.post("/settings/goal", data={"tok": "bad", "kg": "5"}).status_code == 403
    assert prefs.goal_kg(db, site_id=1) is None


def test_no_goal_without_carbon(client):  # noqa: F811
    c, _, _ = client
    cfg = web.app.dependency_overrides[web.settings]()
    web.app.dependency_overrides[web.settings] = lambda: replace(cfg, factor=None)
    assert "Needs [carbon] in config.toml" in c.get("/settings").text
    assert c.post("/settings/goal", data={"tok": TOK, "kg": "5"}).status_code == 409


# watch-only mode and its end date


def test_an_end_date_needs_a_login_first(client):  # noqa: F811
    c, db, _ = client
    data = {"tok": notify.token(KEY, "shadow"), "until": "2026-11-07"}
    assert c.post("/shadow/until", data=data).status_code == 409
    assert prefs.shadow_until(db, site_id=1) is None


def test_with_a_login_the_end_date_shows_on_settings_and_home(signed_in):  # noqa: F811
    c, db, _ = signed_in
    data = {"tok": notify.token(KEY, "shadow"), "until": "2026-11-07"}
    r = c.post("/shadow/until", data=data, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/settings")
    assert prefs.shadow_until(db, site_id=1) == date(2026, 11, 7)
    assert 'name="until" value="2026-11-07"' in flat(c.get("/settings").text)
    assert "Wattsitter asks but never switches. Ends 7 Nov." in flat(c.get("/").text)
    c.post("/shadow/until", data={**data, "until": ""})  # cleared
    assert prefs.shadow_until(db, site_id=1) is None
    assert "Ends" not in flat(c.get("/").text)


@pytest.mark.parametrize(("until", "code"), [("2026-11-02", 422), ("2027-12-01", 422),
                                             ("soon", 422)])  # fmt: skip
def test_an_end_date_is_a_day_ahead_within_a_year(signed_in, until, code):  # noqa: F811
    c, db, _ = signed_in
    data = {"tok": notify.token(KEY, "shadow"), "until": until}
    assert c.post("/shadow/until", data=data).status_code == code
    assert c.post("/shadow/until", data={**data, "tok": "bad"}).status_code == 403
    assert prefs.shadow_until(db, site_id=1) is None


def test_turning_watch_only_off_clears_its_end_date(signed_in):  # noqa: F811
    c, db, _ = signed_in
    prefs.set_shadow_until(db, site_id=1, day=date(2026, 11, 7))
    c.post("/shadow", data={"on": "off", "tok": notify.token(KEY, "shadow")})
    assert not store.shadow(db, site_id=1) and prefs.shadow_until(db, site_id=1) is None
    assert 'name="until"' not in flat(c.get("/settings").text)  # only while it is on


# you: signed in, sign out, version


def test_signed_in_shows_until_when_and_signs_out_with_its_token(signed_in):  # noqa: F811
    c, _, _ = signed_in
    you = section(flat(c.get("/settings").text), "You")
    assert "until 2 Dec, on this browser" in you and 'action="/logout"' in you
    assert c.post("/logout", data={"tok": "bad"}).status_code == 403
    r = c.post("/logout", data={"tok": notify.token(KEY, "logout")}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/login")
    assert 'wattsitter_login=""' in r.headers["set-cookie"]
    assert c.get("/settings", follow_redirects=False).status_code == 303  # signed out


def test_with_no_login_the_page_says_it_is_open(client):  # noqa: F811
    c, _, _ = client
    you = section(flat(c.get("/settings").text), "You")
    assert "No login is set: anyone on your network can open these pages." in you
    assert 'action="/logout"' not in you


def test_through_tailscale_there_is_no_sign_out(client):  # noqa: F811
    _, _, _ = client
    web.app.dependency_overrides[login.login] = lambda: login.Login("", frozenset({"me@x.com"}))
    page = TestClient(web.app, client=("127.0.0.1", 50000)).get(
        "/settings", headers={"Tailscale-User-Login": "me@x.com"}).text  # fmt: skip
    you = section(flat(page), "You")
    assert "through Tailscale as me@x.com" in you and 'action="/logout"' not in you


def test_the_version_and_how_long_the_app_is_up(client):  # noqa: F811
    c, _, _ = client
    assert "Wattsitter 0.1.0" in section(flat(c.get("/settings").text), "You")


@pytest.mark.parametrize(("s", "words"), [(-5, "just started"), (59, "just started"),
                                          (3600 * 5, "up 5 hours"), (3600, "up 1 hour"),
                                          (86400 * 3 + 7200, "up 3 days"),
                                          (86400, "up 1 day")])  # fmt: skip
def test_up_words(s, words):
    assert up_words(s) == words


def test_said_shows_only_known_words(client):  # noqa: F811
    c, _, _ = client
    assert "Pay here" not in c.get("/settings?said=Pay%20here").text


def test_the_settings_page_is_the_gear_with_a_way_back(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/settings").text)
    assert 'class="gear" href="/settings" aria-label="Settings" aria-current="page"' in page
    assert "data-back" in page
    assert NOW  # the fixture's clock


def test_the_phone_type_is_chosen_on_settings_and_read_when_a_push_goes(client):  # noqa: F811
    """iPhone: the animal goes in the title as an emoji. Android: as the push's picture."""
    c, db, _ = client
    pushes = section(flat(c.get("/settings").text), "Notifications")
    assert 'aria-label="Your phone"' in pushes and ">iPhone<" in pushes and ">Android<" in pushes
    assert 'value="iphone" aria-pressed="true"' in pushes
    r = c.post("/settings/phone", data={"tok": TOK, "kind": "android"}, follow_redirects=False)
    assert r.status_code == 303 and prefs.phone(db, site_id=1) == "android"
    cfg = web.app.dependency_overrides[web.settings]()
    assert prefs.phone_of(cfg) == "android"  # what the jobs and the web read at send time
    assert c.post("/settings/phone", data={"tok": TOK, "kind": "nokia"}).status_code == 422
    assert c.post("/settings/phone", data={"tok": "bad", "kind": "iphone"}).status_code == 403


def test_a_missing_database_reads_as_an_iphone(client, tmp_path):  # noqa: F811, ARG001
    cfg = web.app.dependency_overrides[web.settings]()
    assert prefs.phone_of(replace(cfg, app_db=tmp_path / "empty.db")) == "iphone"  # no tables
    assert prefs.phone_of(replace(cfg, app_db=tmp_path / "no" / "x.db")) == "iphone"  # no folder
    assert prefs.phone_of(replace(cfg, site="elsewhere")) == "iphone"  # no such site


def test_settings_is_at_the_desktop_sidebars_foot_and_no_tab_is_lit(client):  # noqa: F811
    c, _, _ = client
    p = flat(c.get("/settings").text)
    side = p[p.index('<nav class="side"') : p.index("</nav>")]
    tabs = p[p.index('<nav class="tabbar"') :]
    assert '<a class="nav nav-foot" href="/settings" aria-current="page">' in side
    assert 'href="/settings"' not in tabs and 'aria-current="page"' not in tabs
    home = flat(c.get("/").text)
    assert '<a class="nav nav-foot" href="/settings">' in home

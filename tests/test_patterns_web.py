"""Patterns page and the desktop Home (Phase 7 S7): five charts from energy.db, each with a
text alternative, Home's new cards, and how often energy.db is read."""

import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from tests.test_app import NOW, client  # noqa: F401 (a fixture)
from wattsitter import app as web
from wattsitter import config, patterns, readings, store
from wattsitter.web import patterns as webpatterns

COLOMBO = ZoneInfo("Asia/Colombo")
MIDNIGHT = NOW.astimezone(COLOMBO).replace(hour=0, minute=0)  # 2 Nov 00:00, now is 07:00


def cfg_of():
    return web.app.dependency_overrides[web.settings]()


def fill(days=10, today_3am=60.0):
    """A reading a quarter hour for `days` days and today until now: Desk 2 (Plug-1) at
    20 W all day, the 3D printer (Plug-2) at 100 W from 18:00 to 22:00, else 0 W. Today
    Desk 2 runs `today_3am` W from 03:00 to 04:00."""
    rows, t = [], MIDNIGHT - timedelta(days=days)
    while t < NOW:
        local = t.astimezone(COLOMBO)
        desk = today_3am if t >= MIDNIGHT and local.hour == 3 else 20.0
        rows += [(t, "Plug-1", desk), (t, "Plug-2", 100.0 if 18 <= local.hour < 22 else 0.0)]
        t += timedelta(minutes=15)
    db = sqlite3.connect(cfg_of().energy_db)
    db.executemany("INSERT INTO readings VALUES (?, ?, ?, ?)",
                   [(at.astimezone(UTC).isoformat(), p, w, None) for at, p, w in rows])  # fmt: skip
    db.commit()


@pytest.fixture(autouse=True)
def fresh():
    patterns.CACHE.clear()


def flat(text):
    return " ".join(text.split())


# readings


def test_plug_quarters_gives_each_plugs_mean_per_quarter_hour(client):  # noqa: F811
    cfg = cfg_of()
    t0 = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    db = sqlite3.connect(cfg.energy_db)
    db.executemany("INSERT INTO readings VALUES (?, ?, ?, ?)", [
        (t0.isoformat(), "Plug-1", 10.0, None),
        ((t0 + timedelta(minutes=1)).isoformat(), "Plug-1", 30.0, None),
        ((t0 + timedelta(minutes=2)).isoformat(), "Plug-1", None, "timeout"),
        ((t0 + timedelta(minutes=16)).isoformat(), "Plug-2", 5.0, None)])  # fmt: skip
    db.commit()
    got = readings.plug_quarters(readings.connect(cfg.energy_db), start=t0,
                                 end=t0 + timedelta(hours=1))  # fmt: skip
    assert got == [("Plug-1", t0, 20.0), ("Plug-2", t0 + timedelta(minutes=15), 5.0)]


# the page


def test_the_patterns_page_draws_six_charts_with_text_alternatives(client):  # noqa: F811
    c, _, _ = client
    fill()
    page = flat(c.get("/patterns").text)
    for name in ("Today against a usual day", "When power is used", "Yesterday by device",
                 "Who uses the most", "Energy per day", "Standby floor"):  # fmt: skip
        assert f"<h2>{name}</h2>" in page
    charts = page[page.index('id="patterns"') :]
    assert charts.count('role="img"') == 6 and charts.count("<summary>Numbers</summary>") == 6
    assert 'aria-current="page"' in page  # the shell, Home tab


def test_today_above_the_band_is_marked_and_said(client):  # noqa: F811
    c, _, _ = client
    fill()
    page = flat(c.get("/patterns").text)
    assert "Above usual at 03:00." in page
    assert page.count('class="pt-out above"') == 1  # one marked hour


def test_the_share_floor_and_days_say_what_they_mean(client):  # noqa: F811
    c, _, _ = client
    fill()
    page = flat(c.get("/patterns").text)
    # Desk 2: 20 W x 24 h = 0.48 kWh a day; printer: 100 W x 4 h = 0.4 kWh a day
    assert "Desk 2 alone uses half the energy." in page  # 0.48 of 0.88 kWh a day
    assert '<b class="num">20 W</b>' in page  # the floor: Desk 2 at night
    lkr = config.rates(cfg_of()).lkr
    assert lkr is not None and f'LKR <b class="num">{round(14.4 * lkr):,}</b>' in page
    assert "Flags start after 7 full days." not in page  # 10 full days
    assert "No day stands out." in page


def test_the_page_with_no_readings_says_what_it_needs(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/patterns").text)
    assert "Needs 7 days of readings to know usual. 0 so far." in page
    assert "No energy counted yet." in page and "Flags start after 7 full days. 0 so far." in page
    assert "Needs a night of readings (02:00 to 05:00)." in page


def test_a_short_history_has_no_band_and_no_flags(client):  # noqa: F811
    c, _, _ = client
    fill(days=3)
    page = flat(c.get("/patterns").text)
    assert "Needs 7 days of readings to know usual. 3 so far." in page
    assert "Flags start after 7 full days. 3 so far." in page
    assert 'class="pt-out' not in page


def test_no_energy_db_still_shows_the_page(client, tmp_path):  # noqa: F811
    c, _, _ = client
    cfg = cfg_of()
    gone = config.Config(**{**cfg.__dict__, "energy_db": tmp_path / "none.db"})
    web.app.dependency_overrides[web.settings] = lambda: gone
    assert "No energy counted yet." in c.get("/patterns").text


def test_htmx_gets_only_the_charts(client):  # noqa: F811
    c, _, _ = client
    part = c.get("/patterns", headers={"HX-Request": "true"}).text
    assert "<h3>Today against a usual day</h3>" in part and '<nav class="side"' not in part


# speed on the hub


def test_the_past_is_read_once_a_day_and_today_each_time(client, monkeypatch):  # noqa: F811
    fill()
    cfg, said = cfg_of(), []
    real = readings.connect

    def traced(path):
        db = real(path)
        db.set_trace_callback(said.append)
        return db

    monkeypatch.setattr(readings, "connect", traced)
    patterns.load(cfg.energy_db, COLOMBO, NOW)
    assert len(said) == 2  # the past days, then today
    patterns.load(cfg.energy_db, COLOMBO, NOW + timedelta(minutes=5))
    assert len(said) == 3  # today only
    patterns.load(cfg.energy_db, COLOMBO, NOW + timedelta(days=1))
    assert len(said) == 5  # a new day: the past again


def test_the_past_and_today_add_up(client):  # noqa: F811
    fill(days=2)
    past, today = patterns.load(cfg_of().energy_db, COLOMBO, NOW)
    assert min(past.house) == MIDNIGHT - timedelta(days=2)
    assert max(past.house) < MIDNIGHT <= min(today.house)


# Home's new cards


def test_home_lists_devices_on_now_with_most_watts_first(client):  # noqa: F811
    c, db, _ = client
    store.plug_seen(db, site_id=1, mac="BB", name="Plug-2", ip="192.0.2.12", timers_on=True,
                    now=NOW)  # fmt: skip
    e = sqlite3.connect(cfg_of().energy_db)
    t = (NOW - timedelta(minutes=1)).isoformat()
    e.executemany("INSERT INTO readings VALUES (?, ?, ?, ?)",
                  [(t, "Plug-1", 18.0, None), (t, "Plug-2", 0.4, None)])  # fmt: skip
    e.commit()
    page = flat(c.get("/").text)
    assert "Devices on now" in page and '<b class="num">18 W</b>' in page
    assert "0 W</b>" not in page  # under 1 W is off
    assert 'aria-label="All 2 devices"' in page


def test_home_shows_ai_spend_against_the_limit(client):  # noqa: F811
    c, db, _ = client
    db.execute("INSERT INTO llm_calls (site_id, run_id, agent, model, prompt_version, prompt,"
               " output, tokens_in, tokens_out, usd, latency_ms, ts_utc) VALUES"
               " (1, 'r', 'housemate', 'm', 'v', 'p', 'o', 1, 1, 0.31, 5, ?)",
               (NOW.isoformat(),))  # fmt: skip
    db.commit()
    page = flat(c.get("/").text)
    limit = cfg_of().budget.month_usd
    assert f'<b class="num">$0.31</b> of ${limit:.2f}' in page


def test_home_links_patterns_and_loads_them_only_on_a_wide_screen(client):  # noqa: F811
    c, _, _ = client
    page = c.get("/").text
    assert 'href="/patterns"' in page
    assert '<div class="patterns-slot"></div>' in page and "/static/home.js" in page
    home_js = (Path(__file__).parent.parent / "src/wattsitter/web/static/home.js").read_text()
    assert '"/patterns"' in home_js and 'matchMedia("(min-width: 768px)")' in home_js


def test_webpatterns_hours_lists_at_most_4(client):  # noqa: F811
    assert webpatterns.hours([1, 2, 3, 4, 5, 6]) == "01:00, 02:00, 03:00, 04:00 and 2 more"
    assert webpatterns.hours([3]) == "03:00"


# the chart shapes, alone


def test_single_hours_get_their_own_band_and_both_sides_are_said():
    usual = (10.0, 15.0, 20.0)
    hours = [usual if h in (3, 5) else None for h in range(24)]
    b = patterns.Band(hours, [(3, "below"), (5, "above")], days=9)
    got = webpatterns.usual(b, {3: 5.0, 5: 40.0})
    assert len(got["band"]) == 2 and got["band"][0].startswith("M31 ")  # 35 - 4: 8 wide
    assert got["said"] == "Above usual at 05:00. Below usual at 03:00."
    assert [m[2] for m in got["marks"]] == ["below", "above"]


def past(values, quarters=96):
    """A digest of full days (or `quarters` a day) from 1 Nov with these kWh."""
    days = [date(2026, 11, 1 + n) for n in range(len(values))]
    return patterns.Digest(kwh={d: {"Plug-1": k} for d, k in zip(days, values, strict=True)},
                           quarters=dict.fromkeys(days, quarters))  # fmt: skip


def test_one_day_or_more_standing_out_is_said():
    one = webpatterns.days(past([4.0] * 9 + [8.0]), None, date(2026, 11, 20))
    assert one["said"] == "10 Nov stands out: 8.0 kWh, the mean is 4.4."
    assert one["flag_y"] is not None and sum(b["flag"] for b in one["bars"]) == 1
    two = webpatterns.days(past([4.0] * 18 + [12.0, 12.0]), {"Plug-1": 1.0}, date(2026, 11, 25))
    assert two["said"] == "2 days stand out: 19 Nov, 20 Nov."
    assert two["bars"][-1]["day"] == "today so far"


def test_a_usual_day_is_said_to_be_inside_the_range(client):  # noqa: F811
    c, _, _ = client
    fill(today_3am=20.0)
    page = flat(c.get("/patterns").text)
    assert "Today stays inside the usual range so far." in page and 'class="pt-out' not in page


def test_a_part_day_is_drawn_light_and_left_out_of_the_stats():
    digest = past([4.0] * 7 + [0.1])
    digest.quarters[date(2026, 11, 8)] = 20  # the logger stopped that day
    got = webpatterns.days(digest, None, date(2026, 11, 9))
    assert got["mean"] == "4.0" and got["spread"] == "0.00"
    assert got["bars"][-1]["day"] == "8 Nov (part day)" and got["bars"][-1]["today"]
    assert got["said"] == "No day stands out."


def test_tonights_low_waits_until_5(client):  # noqa: F811
    c, _, _ = client
    fill(today_3am=5.0)  # today's night has a low of 5 W
    row = '<th scope="row">2 Nov</th><td>5</td>'
    assert row in flat(c.get("/patterns").text)  # 07:00: the night is over
    patterns.CACHE.clear()
    web.app.dependency_overrides[web.clock] = lambda: NOW - timedelta(hours=3)  # 04:00
    assert row not in flat(c.get("/patterns").text)


def test_the_open_quarter_is_not_read_yet(client):  # noqa: F811
    fill()
    _, today = patterns.load(cfg_of().energy_db, COLOMBO, NOW + timedelta(minutes=10))
    assert max(today.house) == NOW - timedelta(minutes=15)  # 06:45, not 07:00 to 07:10


def test_the_page_says_when_no_5_plugs_use_half():
    slices = patterns.share({p: 1.0 for p in "ABCDEFGHIJKL"})
    assert webpatterns.share(slices, {})["said"] == (
        "No 5 plugs use half the energy: use is spread out."
    )


def test_the_page_and_its_part_vary_by_htmx(client):  # noqa: F811
    c, _, _ = client
    assert c.get("/patterns").headers["Vary"] == "HX-Request"


def test_the_heatmap_rows_fit_its_box():
    """The SVG's own 24:7 ratio made its row taller than the 140 px box, so the hour labels
    sat on the Sunday row. A minmax(0, 1fr) row makes the cells fit the box."""
    css = (Path(web.__file__).parent / "web" / "static" / "app.css").read_text()
    rule = re.search(r"\.pt-heat \{([^}]*)\}", css)
    assert rule and "grid-template-rows: minmax(0, 1fr)" in rule.group(1)

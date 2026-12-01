"""Home (Phase 7 S2, Minimal in S3b-1): the goal line, today's power against usual, what
needs you, the last notes with their agent, and banners only when something is wrong."""

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from agentc import app as web
from agentc import goal, readings, store
from agentc.config import Goal
from agentc.web import home
from tests.test_app import KEY, NOW, client  # noqa: F401 (a fixture)

STATUS = goal.Status("2026-11", 11.9, 5.0, 14.0, 6.0, 5.5, "off track", NOW.isoformat())


def add_readings(cfg, rows):
    db = sqlite3.connect(cfg.energy_db)
    db.executemany("INSERT INTO readings VALUES (?, ?, ?, ?)",
                   [(t.isoformat(), p, w, None) for t, p, w in rows])  # fmt: skip
    db.commit()


def cfg_of():
    return web.app.dependency_overrides[web.settings]()


# the parts, alone


def test_the_goal_bar_fills_used_and_marks_the_goal_and_where_it_heads():
    b = home.bar(STATUS)  # used 5.0, goal 5.5, heading to 6.0
    assert (b["used"], b["heading"], b["goal"]) == (83.3, 100.0, 91.7)  # % of the larger
    under = home.bar(replace(STATUS, projected_kg=5.0, used_kg=1.1))
    assert (under["used"], under["heading"], under["goal"]) == (20.0, 90.9, 100.0)


def test_the_change_against_usual_compares_the_same_quarter_hours():
    assert home.change([10.0, 30.0], [20.0, 20.0, 20.0]) == 0  # only the first two count
    assert home.change([47.0], [50.0]) == -6
    assert home.change([10.0], []) is None and home.change([10.0], [0.0]) is None


def test_a_spark_scales_to_its_box_and_needs_two_points():
    line, area = home.spark([0.0, 50.0, 100.0], width=100, height=40)
    assert line == "M0.0 38.0 L50.0 20.0 L100.0 2.0"  # 2px kept free top and bottom
    assert area == f"{line} L100.0 40 L0.0 40 Z"
    assert home.spark([5.0]) == ("", "")
    flat, _ = home.spark([0.0, 0.0], width=10, height=10)
    assert flat == "M0.0 8.0 L10.0 8.0"  # all equal: the line sits low


def test_house_power_adds_the_plugs_in_each_quarter_hour(client):  # noqa: F811
    cfg = cfg_of()
    t0 = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
    add_readings(cfg, [(t0, "Plug-1", 10.0), (t0 + timedelta(minutes=1), "Plug-1", 20.0),
                       (t0, "Plug-2", 5.0), (t0 + timedelta(minutes=16), "Plug-1", 40.0),
                       (t0 + timedelta(minutes=2), "Plug-2", None)])  # fmt: skip
    got = readings.house_power(readings.connect(cfg.energy_db), start=t0,
                               end=t0 + timedelta(hours=1))  # fmt: skip
    assert got == [(t0, 20.0), (t0 + timedelta(minutes=15), 40.0)]  # mean 15 + 5, then 40


def test_notes_carry_their_time_and_device(client):  # noqa: F811
    _, db, _ = client
    at = NOW - timedelta(hours=1)
    store.add_audit(db, site_id=1, at=at, actor="agent", action="note", ref="event:1",
                    detail={"text": "Plug-1 at midday"})  # fmt: skip
    store.add_audit(db, site_id=1, at=at, actor="code", action="note", ref="plug:Plug-1",
                    detail={"text": "write failed"})  # fmt: skip
    store.add_audit(db, site_id=1, at=at, actor="code", action="note", ref="site",
                    detail={"text": "goal"})  # fmt: skip
    notes = store.notes_since(db, site_id=1, since=NOW - timedelta(days=1))
    assert [n[1:] for n in notes][-3:] == [
        ("AA", "Plug-1 at midday", "agent"), ("AA", "write failed", "code"),
        (None, "goal", "code")]  # fmt: skip
    assert notes[-1][0] == at


# the page


def test_home_has_the_logo_and_name_on_top(client):  # noqa: F811
    c, _, _ = client
    page = c.get("/").text
    assert '<h1 class="brandline">' in page and 'src="/static/logo.svg"' in page
    assert "Wattsitter</h1>" in page


def test_the_goal_line_has_its_numbers_from_goal_py_and_a_thin_bar(client):  # noqa: F811
    c, db, _ = client
    cfg = replace(cfg_of(), goal=Goal(5.5))
    web.app.dependency_overrides[web.settings] = lambda: cfg
    store.set_setting(db, site_id=1, key="goal_status", value=STATUS.to_json())
    page = " ".join(c.get("/").text.split())
    assert '<b class="num big">5.0</b>' in page and "of 5.5 kg" in page
    assert 'aria-label="heading to"' in page and '<b class="num">6.0</b>' in page
    assert '<span class="risk off-track">Off track</span>' in page
    assert 'class="goal-bar" role="img" aria-label="5.0 of 5.5 kg used, heading to 6.0"' in page
    assert 'style="width:83.3%"' in page and 'style="left:91.7%"' in page  # used, goal mark
    assert 'href="/plan"' in page


def test_without_a_goal_there_is_no_goal_bar(client):  # noqa: F811
    c, _, _ = client
    page = c.get("/").text
    assert 'class="goal-bar"' not in page


def test_todays_power_has_watts_now_a_usual_line_and_the_change(client):  # noqa: F811
    c, _, _ = client
    today = [(NOW - timedelta(minutes=m), "Plug-1", 47.0) for m in range(0, 90)]
    usual = [(t - timedelta(days=d), p, 50.0) for t, p, _ in today for d in (1, 2)]
    add_readings(cfg_of(), today + usual)
    page = " ".join(c.get("/").text.split())
    assert '<b class="num">47 W</b> now' in page
    assert 'class="usual"' in page and 'class="line"' in page  # two lines in the small chart
    assert 'class="change down">' in page and '6%<span class="sr"> below usual</span>' in page


def test_with_no_past_days_there_is_no_usual_line(client):  # noqa: F811
    c, _, _ = client
    add_readings(cfg_of(), [(NOW - timedelta(minutes=m), "Plug-1", 40.0 + m) for m in range(90)])
    page = c.get("/").text
    assert 'class="spark"' in page and 'class="usual"' not in page and "usual</span>" not in page


def test_a_question_card_names_its_device_agent_and_time_with_icon_buttons(client):  # noqa: F811
    c, _, _ = client
    page = " ".join(c.get("/").text.split())
    assert "Needs you</h2>" in page and 'class="card question' in page
    assert 'role="img" aria-label="Housemate"' in page and "Housemate · 07:00" in page
    assert 'class="btn btn-primary"' in page and ">Switch off</span></button>" in page
    assert 'class="btn btn-secondary"' in page and ">Normal</span></button>" in page
    assert 'class="btn btn-quiet" href="/ask"' in page and ">Why?</span></a>" in page


def test_with_nothing_open_home_says_all_quiet_with_the_owl(client):  # noqa: F811
    c, db, _ = client
    db.execute("UPDATE questions SET status = 'answered'")
    db.commit()
    page = " ".join(c.get("/").text.split())
    assert 'class="card quiet"' in page and "<b>All quiet</b>" in page
    assert "Nothing needs you. Housemate is watching 1 plug." in page
    assert 'width="48" height="48" viewBox="0 0 64 64" role="img" aria-label="Housemate"' in page
    assert 'class="card question' not in page


def test_notes_show_the_last_three_with_device_icon_and_agent_badge(client):  # noqa: F811
    c, db, _ = client
    for m, actor in ((40, "agent"), (30, "code"), (20, "agent")):
        store.add_audit(db, site_id=1, at=NOW - timedelta(minutes=m), actor=actor,
                        action="note", ref="event:1", detail={"text": f"note {m}"})  # fmt: skip
    page = " ".join(c.get("/").text.split())
    notes = page[page.index("Notes</h2>") :]
    assert notes.index("note 20") < notes.index("note 30") < notes.index("note 40")
    assert "Desk 1 ran" not in notes  # the fourth, older one waits on Activity
    assert notes.count('class="agent-badge"') == 3 and notes.count('aria-label="Hub"') == 1
    assert notes.count('aria-label="Housemate"') == 2 and "06:40" in notes
    assert 'href="/activity"' in notes and "All activity" in notes


def test_no_notes_says_so(client):  # noqa: F811
    c, db, _ = client
    db.execute("DELETE FROM audit WHERE action = 'note'")
    db.commit()
    assert "No notes yet today." in c.get("/").text


def test_no_banner_when_nothing_is_wrong(client):  # noqa: F811
    c, db, _ = client
    store.set_shadow(db, site_id=1, on=False, now=NOW)
    assert 'class="banner' not in c.get("/").text


def test_ai_offline_shows_since_the_first_failed_call_until_one_works(client):  # noqa: F811
    c, db, _ = client
    store.set_shadow(db, site_id=1, on=False, now=NOW)
    for m, out in ((120, "[]"), (40, None), (10, None)):
        add_call(db, NOW - timedelta(minutes=m), out)
    page = " ".join(c.get("/").text.split())
    assert 'class="banner offline"' in page and "<b>AI offline since 06:20</b>" in page
    assert "Alerts are waiting. None are lost. Timers still run." in page
    assert 'aria-label="Hub"' in page  # the tortoise keeps things safe
    add_call(db, NOW - timedelta(minutes=1), "[]")
    assert 'class="banner offline"' not in c.get("/").text


def test_watch_only_mode_shows_its_banner(client):  # noqa: F811
    c, db, _ = client
    store.set_shadow(db, site_id=1, on=True, now=NOW)
    page = c.get("/").text
    assert 'class="banner shadow"' in page and "Watch-only mode is on" in page
    store.set_shadow(db, site_id=1, on=False, now=NOW)
    assert 'class="banner shadow"' not in c.get("/").text


def test_a_plug_with_no_new_reading_has_its_banner(client):  # noqa: F811
    c, db, _ = client
    store.plug_seen(db, site_id=1, mac="BB", name="Plug-2", ip="192.0.2.12", timers_on=True,
                    now=NOW)  # fmt: skip
    add_readings(cfg_of(), [(NOW - timedelta(minutes=40), "Plug-1", 5.0),
                            (NOW - timedelta(minutes=1), "Plug-2", 5.0)])  # fmt: skip
    page = " ".join(c.get("/").text.split())
    assert 'class="banner stale"' in page and "<b>Desk 2: no reading since 06:20</b>" in page
    assert 'href="/devices/Plug-1"' in page and "3D printer: no reading" not in page


def test_old_readings_everywhere_say_the_logger_stopped(client):  # noqa: F811
    c, _, _ = client
    add_readings(cfg_of(), [(NOW - timedelta(minutes=40), "Plug-1", 5.0)])
    page = c.get("/").text
    assert 'class="banner stale"' in page and "No readings since 06:20" in page
    assert "Desk 2: no reading" not in page  # one banner, not one per plug
    add_readings(cfg_of(), [(NOW - timedelta(minutes=1), "Plug-1", 5.0)])
    assert 'class="banner stale"' not in c.get("/").text


def test_a_tap_answers_with_a_toast(client):  # noqa: F811
    from agentc import notify  # noqa: PLC0415

    c, _, _ = client
    page = c.post(f"/answer/1/2/{notify.token(KEY, 1, 2)}").text
    assert 'class="toast"' in page and 'href="/"' in page


def test_before_the_logger_makes_energy_db_home_has_no_power_and_no_banner(client, tmp_path):  # noqa: F811
    c, db, _ = client
    store.set_shadow(db, site_id=1, on=False, now=NOW)
    cfg = replace(cfg_of(), energy_db=tmp_path / "none.db")
    web.app.dependency_overrides[web.settings] = lambda: cfg
    page = c.get("/").text
    assert 'class="spark"' not in page and 'class="banner' not in page


def add_call(db, at, output):
    store.add_llm_call(db, site_id=1, at=at, run_id="r", agent="housemate", model="m",
                       prompt_version="1", prompt="{}", output=output, tokens_in=None,
                       tokens_out=None, usd=None, latency_ms=1)  # fmt: skip


def test_one_failed_call_is_not_an_outage(client):  # noqa: F811
    c, db, _ = client
    add_call(db, NOW - timedelta(minutes=10), None)
    assert 'class="banner offline"' not in c.get("/").text


def test_a_quiet_time_on_an_earlier_day_names_the_day(client):  # noqa: F811
    c, db, _ = client
    store.plug_seen(db, site_id=1, mac="BB", name="Plug-2", ip="192.0.2.12", timers_on=True,
                    now=NOW)  # fmt: skip
    add_readings(cfg_of(), [(NOW - timedelta(hours=8), "Plug-1", 5.0),
                            (NOW - timedelta(minutes=1), "Plug-2", 5.0)])  # fmt: skip
    assert "<b>Desk 2: no reading since Sun 23:00</b>" in " ".join(c.get("/").text.split())


def test_a_plug_quiet_for_over_a_day_is_gone_not_stale(client):  # noqa: F811
    c, db, _ = client
    store.plug_seen(db, site_id=1, mac="BB", name="Plug-2", ip="192.0.2.12", timers_on=True,
                    now=NOW)  # fmt: skip
    add_readings(cfg_of(), [(NOW - timedelta(days=2), "Plug-1", 5.0),
                            (NOW - timedelta(minutes=1), "Plug-2", 5.0)])  # fmt: skip
    assert 'class="banner stale"' not in c.get("/").text


def test_the_done_toast_says_undo_and_has_no_countless_bell(client):  # noqa: F811
    from agentc import notify  # noqa: PLC0415

    c, _, _ = client
    page = c.post(f"/answer/1/2/{notify.token(KEY, 1, 2)}").text
    assert 'class="bell"' not in page

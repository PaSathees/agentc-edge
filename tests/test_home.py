"""Home (Phase 7 S2): the goal ring, today's power, question cards, notes and banners."""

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


def test_the_ring_fills_used_and_marks_the_goal_and_the_overshoot():
    r = home.ring(STATUS)
    assert r["scale"] == 6.0  # the larger of heading and goal fills the circle
    assert r["used"] == round(home.CIRCLE * 5.0 / 6.0, 1)
    assert r["over"] == round(home.CIRCLE * 0.5 / 6.0, 1)  # from the goal mark to 6.0
    assert r["over_at"] == round(home.CIRCLE * 5.5 / 6.0, 1)
    on_track = home.ring(replace(STATUS, projected_kg=5.2, state="on track"))
    assert on_track["scale"] == 5.5 and on_track["over"] == 0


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
    assert [(n[1], n[2]) for n in notes][-3:] == [
        ("AA", "Plug-1 at midday"), ("AA", "write failed"), (None, "goal")]  # fmt: skip
    assert notes[-1][0] == at


# the page


def test_home_shows_the_goal_ring_and_the_plans_open_fixes(client):  # noqa: F811
    c, db, _ = client
    cfg = replace(cfg_of(), goal=Goal(5.5))
    web.app.dependency_overrides[web.settings] = lambda: cfg
    store.set_setting(db, site_id=1, key="goal_status", value=STATUS.to_json())
    page = c.get("/").text
    assert 'class="card-forest goal-card' in page and 'class="chip chip-warn"' in page
    assert ">5.0<" in page and "of 5.5 kg" in page and "→ 6.0 kg" in page
    assert 'aria-label="November: 5.0 of 5.5 kgCO2e so far' in page  # the line, read aloud


def test_home_draws_todays_house_power_with_watts_now(client):  # noqa: F811
    c, _, _ = client
    cfg = cfg_of()
    add_readings(cfg, [(NOW - timedelta(minutes=m), "Plug-1", 40.0 + m) for m in range(0, 90)])
    page = c.get("/").text
    assert 'class="spark"' in page and "40 W now" in page and "05:30 → 07:00" in page
    assert 'aria-label="House power today, highest about' in page


def test_a_question_is_a_card_with_its_device_time_and_icon_buttons(client):  # noqa: F811
    c, _, _ = client
    page = " ".join(c.get("/").text.split())
    assert 'class="card question' in page and "07:00" in page  # NOW in Colombo
    assert 'class="btn btn-primary"' in page and ">Switch off</button>" in page
    assert 'class="btn btn-secondary"' in page and ">Normal</button>" in page


def test_with_nothing_open_home_says_all_quiet(client):  # noqa: F811
    c, db, _ = client
    db.execute("UPDATE questions SET status = 'answered'")
    db.commit()
    page = c.get("/").text
    assert 'class="state"' in page and "All quiet" in page and 'class="card question' not in page


def test_notes_show_as_rows_with_their_time(client):  # noqa: F811
    c, db, _ = client
    store.add_audit(db, site_id=1, at=NOW - timedelta(minutes=30), actor="agent", action="note",
                    ref="event:1", detail={"text": "Desk 2 at midday"})  # fmt: skip
    page = " ".join(c.get("/").text.split())
    assert 'class="row' in page and "Desk 2 at midday" in page and "06:30" in page


def test_old_readings_raise_the_stale_banner(client):  # noqa: F811
    c, _, _ = client
    add_readings(cfg_of(), [(NOW - timedelta(minutes=40), "Plug-1", 5.0)])
    page = c.get("/").text
    assert 'class="banner stale"' in page and "No readings since 06:20" in page
    add_readings(cfg_of(), [(NOW - timedelta(minutes=1), "Plug-1", 5.0)])
    assert 'class="banner stale"' not in c.get("/").text


def test_shadow_mode_shows_its_banner(client):  # noqa: F811
    c, db, _ = client
    store.set_shadow(db, site_id=1, on=True, now=NOW)
    assert 'class="banner shadow"' in c.get("/").text
    store.set_shadow(db, site_id=1, on=False, now=NOW)
    assert 'class="banner shadow"' not in c.get("/").text


def test_a_tap_answers_with_a_toast(client):  # noqa: F811
    from agentc import notify  # noqa: PLC0415

    c, _, _ = client
    page = c.post(f"/answer/1/2/{notify.token(KEY, 1, 2)}").text
    assert 'class="toast"' in page and 'href="/"' in page


def test_before_the_logger_makes_energy_db_home_has_no_power_and_no_banner(client, tmp_path):  # noqa: F811
    c, _, _ = client
    cfg = replace(cfg_of(), energy_db=tmp_path / "none.db")
    web.app.dependency_overrides[web.settings] = lambda: cfg
    page = c.get("/").text
    assert 'class="spark"' not in page and 'class="banner stale"' not in page

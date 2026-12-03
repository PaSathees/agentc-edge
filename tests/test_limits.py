"""Two layers of access: config.toml is the ceiling; the app can only lower it (Phase 7 S3)."""

import sqlite3
from dataclasses import replace

import pytest

from tests.test_actions_web import TAP, live  # noqa: F401 (a fixture)
from tests.test_app import KEY, NOW, client  # noqa: F401 (a fixture)
from wattsitter import app as web
from wattsitter import config, jobs, limits, notify, store
from wattsitter.config import Device


def raw_cfg():
    return web.app.dependency_overrides[web.settings]()


@pytest.mark.parametrize(
    ("ceiling", "limit", "got"),
    [
        ("write", "advice", "advice"),
        ("write", "none", "none"),
        ("advice", "write", "advice"),
        ("none", "write", "none"),
        ("write", None, "write"),
    ],  # fmt: skip
)
def test_the_app_limit_lowers_access_and_never_raises_it(client, ceiling, limit, got):  # noqa: F811
    _, db, _ = client
    cfg = replace(raw_cfg(), devices={"Plug-1": Device("Desk 2", access=ceiling)})
    store.set_access_limit(db, site_id=1, mac="AA", level=limit, now=NOW)
    assert config.device(limits.limited(cfg, db, 1), "Plug-1").access == got
    assert config.device(cfg, "Plug-1").access == ceiling  # config itself is not changed


def test_a_plug_not_in_config_can_be_limited_too(client):  # noqa: F811
    _, db, _ = client
    cfg = replace(raw_cfg(), devices={})
    store.set_access_limit(db, site_id=1, mac="AA", level="none", now=NOW)
    device = config.device(limits.limited(cfg, db, 1), "Plug-1")
    assert (device.name, device.access) == ("Plug-1", "none")


def test_setting_a_limit_is_audited_and_none_clears_it(client):  # noqa: F811
    _, db, _ = client
    store.set_access_limit(db, site_id=1, mac="AA", level="advice", now=NOW)
    assert store.access_limits(db, site_id=1) == {"AA": "advice"}
    store.set_access_limit(db, site_id=1, mac="AA", level=None, now=NOW)
    assert store.access_limits(db, site_id=1) == {}
    rows = db.execute("SELECT actor, detail FROM audit WHERE action = 'access_limit'").fetchall()
    assert [r[0] for r in rows] == ["owner", "owner"] and '"level": "config"' in rows[1][1]


def test_a_device_limited_in_the_app_is_not_switched_by_a_tap(live):  # noqa: F811
    c, db, _, plug = live
    store.set_access_limit(db, site_id=1, mac="AA", level="advice", now=NOW)
    c.post(TAP)
    assert plug.relay_on  # the tap is recorded, nothing is written


def test_each_jobs_run_reads_the_limits_afresh(client, monkeypatch):  # noqa: F811
    _, db, _ = client
    seen = []
    monkeypatch.setattr(jobs, "watch_pass", lambda app, energy, cfg, **_: seen.append(cfg) or [])
    store.set_access_limit(db, site_id=1, mac="AA", level="none", now=NOW)
    cfg = replace(raw_cfg(), devices={"Plug-1": Device("Desk 2", access="write")})
    jobs.run_due(db, sqlite3.connect(":memory:"), cfg, site_id=1, now=NOW)
    assert config.device(seen[0], "Plug-1").access == "none"


# the device page


def test_the_device_page_lets_the_owner_lower_access_up_to_the_config(live):  # noqa: F811
    c, db, _, _ = live
    page = " ".join(c.get("/devices/Plug-1").text.split())
    assert 'action="/devices/Plug-1/access"' in page and "The hub allows up to Switch." in page
    tok = notify.token(KEY, "access", "Plug-1")
    r = c.post("/devices/Plug-1/access", data={"tok": tok, "level": "advice"},
               follow_redirects=False)  # fmt: skip
    assert r.status_code == 303 and store.access_limits(db, site_id=1) == {"AA": "advice"}
    page = c.get("/devices/Plug-1").text
    assert "lowered here" in page and 'class="switch' not in page
    c.post("/devices/Plug-1/access", data={"tok": tok, "level": "write"})  # back to the ceiling
    assert store.access_limits(db, site_id=1) == {}


def test_the_app_cannot_raise_access_above_the_config(client):  # noqa: F811
    c, db, _ = client
    tok = notify.token(KEY, "access", "Plug-1")
    page = c.get("/devices/Plug-1").text  # Plug-1 is advice in the example config
    assert 'value="write" disabled' in page
    r = c.post("/devices/Plug-1/access", data={"tok": tok, "level": "write"})
    assert r.status_code == 422 and store.access_limits(db, site_id=1) == {}
    assert c.post("/devices/Plug-1/access", data={"tok": "x", "level": "none"}).status_code == 403
    bad = c.post("/devices/Plug-1/access", data={"tok": tok, "level": "max"})
    assert bad.status_code == 422

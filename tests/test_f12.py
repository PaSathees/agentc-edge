"""F12: your own taps on the Devices switch are outside the daily limit; a refusal shows a
warning icon, not a tick; the last tab is "Log", so all five labels fit a phone."""

from datetime import timedelta
from pathlib import Path

from tests.test_activity import flat
from tests.test_actuator import home, off  # noqa: F401 (the fixture)
from tests.test_app import NOW, client  # noqa: F401 (the fixture)
from wattsitter import actuator, store
from wattsitter.web import deps

TEMPLATES = Path(deps.__file__).parent / "templates"


def taps(app, n, why):
    for i in range(n):
        store.add_audit(app, site_id=1, at=NOW - timedelta(minutes=10 - i), actor="code",
                        action="write", ref="plug:Plug-6",
                        detail={"does": "switch_off", "why": why})  # fmt: skip


def test_your_own_taps_do_not_use_up_the_daily_limit(home):  # noqa: F811
    app, cfg, _ = home
    taps(app, actuator.WRITES_A_DAY, "devices")
    assert off(app, cfg) == "Done: Desk 2 is off."  # the plan, an answer or an undo still go


def test_your_own_tap_is_never_stopped_by_the_limit(home):  # noqa: F811
    app, cfg, _ = home
    taps(app, actuator.WRITES_A_DAY, "question:1")
    assert off(app, cfg).startswith("Not sent: Desk 2 was changed 4 times today")
    r = actuator.switch(app, cfg, site_id=1, plug="Plug-6", on=False, why="devices", now=NOW)
    assert r == "Done: Desk 2 is off."


def test_your_own_taps_stop_at_30_a_day_in_case_a_button_sticks(home):  # noqa: F811
    app, cfg, _ = home
    taps(app, actuator.OWNER_TAPS_A_DAY, "devices")
    r = actuator.switch(app, cfg, site_id=1, plug="Plug-6", on=False, why="devices", now=NOW)
    assert r == "Not sent: Desk 2 was changed 30 times today already."
    assert store.count_writes(app, site_id=1, plug="Plug-6", since=NOW - timedelta(hours=1)) == 30


def test_a_refusal_shows_a_warning_not_a_tick():
    assert deps.toast_icon("Not sent: Desk 2 was changed 4 times today already.") == "alert"
    assert deps.toast_icon("Not done: it was undone.") == "alert"
    assert deps.toast_icon("Could not switch Desk 2 off: the plug did not answer.") == "alert"
    assert deps.toast_icon("Done: Desk 2 is off.") == "check"
    assert deps.toast_icon("Done: Desk 2 is off.\nNot sent: TV was changed 4 times.") == "alert"
    for page in ("plan.html", "devices.html", "device.html", "done.html"):
        text = (TEMPLATES / page).read_text()
        assert 'class="toast" role="status">{{ icon(toast_icon(' in text, page


def test_the_last_tab_is_log_and_its_page_says_how_it_works(client):  # noqa: F811
    c, _, _ = client
    tabs = flat(c.get("/").text).split('class="tabbar"')[1].split("</nav>")[0]
    assert tabs.rstrip().endswith("Log</a>") and "How it works" not in tabs
    assert "<h1>How it works</h1>" in c.get("/activity").text

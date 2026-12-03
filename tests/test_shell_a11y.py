"""F3: the shell and the screen reader (Phase 6 UI fixes). The notes title says its period,
Settings has a gear beside the bell, back goes where you came from, and every link and
region has one plain name."""

import re
from dataclasses import replace
from datetime import timedelta

import pytest

from tests.test_app import NOW, client  # noqa: F401 (the fixture)
from tests.test_home import STATUS
from wattsitter import app as web
from wattsitter import store
from wattsitter.config import Goal


def flat(text: str) -> str:
    return " ".join(text.split())


def test_todays_notes_say_so(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/").text)
    assert "Today&#39;s notes" in page and "NotesActivity" not in page
    assert 'class="narrow-only">Notes' not in page  # one title at every width


def test_a_note_from_yesterday_says_yesterday(client):  # noqa: F811
    c, db, _ = client
    store.add_audit(db, site_id=1, at=NOW - timedelta(hours=10), actor="code", action="note",
                    ref="site", detail={"text": "Late one"})  # fmt: skip
    page = flat(c.get("/").text)  # NOW is 07:00 in Colombo; the note 21:00 the night before
    assert "Notes since yesterday" in page and "Yesterday 21:00" in page


def test_settings_has_a_gear_beside_the_bell(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/").text)
    assert '<a class="gear" href="/settings" aria-label="Settings"' in page
    assert 'class="gear" href="/settings" aria-label="Settings" aria-current="page"' in flat(
        c.get("/settings").text
    )


@pytest.mark.parametrize("path", ["/settings", "/notifications", "/patterns",
                                  "/devices/Plug-1"])  # fmt: skip
def test_back_links_go_where_you_came_from(client, path):  # noqa: F811
    c, _, _ = client
    page = flat(c.get(path).text)
    assert re.search(r'<a class="[^"]*back"[^>]* data-back>', page), path


def test_the_tab_bar_is_named_tabs(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/").text)
    assert '<nav class="tabbar" aria-label="Tabs">' in page
    assert page.count('aria-label="Main"') == 1


def test_no_arrow_is_read_and_links_are_named_in_full(client):  # noqa: F811
    c, _, _ = client
    for path in ("/", "/setup"):
        page = flat(c.get(path).text)
        assert re.search(r'(?<!<span aria-hidden="true">)›', page) is None, path
    page = flat(c.get("/").text)
    for name in ("All 1 devices", "AI details", "All activity"):
        assert f'aria-label="{name}"' in page, name


def test_the_goal_line_is_one_link_with_one_label(client):  # noqa: F811
    c, db, _ = client
    cfg = replace(web.app.dependency_overrides[web.settings](), goal=Goal(5.5))
    web.app.dependency_overrides[web.settings] = lambda: cfg
    store.set_setting(db, site_id=1, key="goal_status", value=STATUS.to_json())
    page = flat(c.get("/").text)
    assert (
        '<a class="card summary pane" href="/plan" aria-label="This month: 5.0 of 5.5 kg,'
        ' heading to 6.0, off track. About 0.50 kg over by 30 Nov at this pace. Open the plan."'
    ) in page


def test_device_groups_are_headings(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/setup").text)
    assert '<p class="grp">' not in page and '<h2 class="grp">' in page


def test_home_regions_have_names(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/").text)
    for name in ("Needs you", "Devices on now", "Today&#39;s notes", "AI this month"):
        assert re.search(rf'<section [^>]*aria-label="{name}"', page), name

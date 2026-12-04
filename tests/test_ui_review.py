"""UI review 2026-12-04: the fixes from the owner's walk through the app, section by section."""

import pytest

from tests.test_activity import flat
from tests.test_app import client  # noqa: F401 (the fixture)

# Nav (N1): the same five places on a phone and a desktop, each with the agent behind it

TABS = [("/", "Home", "housemate"), ("/plan", "Plan", "planner"), ("/ask/new", "Ask", "assistant"),
        ("/patterns", "Patterns", "hub"), ("/setup", "Devices", None)]  # fmt: skip


def bars(page):
    tabs = page.split('<nav class="tabbar"')[1].split("</nav>")[0]
    side = page.split('<nav class="side"')[1].split("</nav>")[0]
    return tabs, side


def test_five_places_in_order_each_with_its_agents_badge(client):  # noqa: F811
    c, _, _ = client
    tabs, side = bars(flat(c.get("/").text))
    for nav, cls in ((tabs, "tab"), (side, "nav")):
        links = nav.split(f'<a class="{cls}" href="')[1:]
        assert [x.split('"')[0] for x in links] == [href for href, _, _ in TABS]
        for link, (_, label, agent) in zip(links, TABS, strict=True):
            assert link.split("</a>")[0].endswith(label)
            assert ('class="badge"><svg class="agent"' in link) == (agent is not None), label
            if agent:  # decoration: the tab's word names the place
                assert f'aria-hidden="true" data-who="{agent}"' in link


def test_logs_sit_in_the_top_bar_and_at_the_sidebars_foot(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/").text)
    assert '<a class="logs" href="/activity" aria-label="Logs">' in page
    _, side = bars(page)
    assert side.split('class="nav nav-end"')[1].count("</a>") == 2  # Logs, then Settings
    assert 'href="/activity">' in side.split('class="nav nav-end"')[1] and "Logs</a>" in side
    logs = flat(c.get("/activity").text)
    assert '<a class="logs" href="/activity" aria-label="Logs" aria-current="page">' in logs
    tabs, _ = bars(logs)
    assert "aria-current" not in tabs  # Logs is no tab


@pytest.mark.parametrize(("path", "here"), [("/patterns", "/patterns"), ("/settings", None)])
def test_the_current_place_is_marked_once(client, path, here):  # noqa: F811
    c, _, _ = client
    tabs, _ = bars(flat(c.get(path).text))
    if here:
        assert f'href="{here}" aria-current="page"' in tabs
    else:
        assert "aria-current" not in tabs  # Settings is the gear, not a tab


def test_patterns_is_a_place_not_a_card_on_home(client):  # noqa: F811
    c, _, _ = client
    home = flat(c.get("/").text)
    assert home.split("<main>")[1].split("</main>")[0].count('href="/patterns"') == 0
    assert 'class="back"' not in flat(c.get("/patterns").text)

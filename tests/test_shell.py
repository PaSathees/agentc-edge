"""The shell (Phase 7 S3b-1): five tabs with a pill on the current one, the bell with its
count, the four agents as animals, and the simple Notifications list."""

import pytest

from tests.test_app import NOW, client  # noqa: F401 (a fixture)
from wattsitter.web.deps import pages

TABS = [
    ("/", "Home"),
    ("/plan", "Plan"),
    ("/ask/new", "Ask"),
    ("/patterns", "Patterns"),
    ("/setup", "Devices"),
]  # fmt: skip  (N1, 2026-12-04: Logs moved to the top bar)


@pytest.mark.parametrize(
    ("path", "here"),
    [("/", "/"), ("/setup", "/setup"), ("/devices/Plug-1", "/setup"), ("/patterns", "/patterns"),
     ("/plan", "/plan"), ("/ask", "/ask/new")],
)  # fmt: skip
def test_five_tabs_on_every_page_with_the_current_one_marked(client, path, here):  # noqa: F811
    c, _, _ = client
    page = " ".join(c.get(path).text.split())
    bar = page[page.index('<nav class="tabbar"') :]
    bar = bar[: bar.index("</nav>")]
    for href, label in TABS:  # each tab: its pill (the icon) and its word
        assert f'href="{href}"' in bar and '<span class="pill">' in bar and f"{label}</a>" in bar
    assert bar.count('class="tab"') == 5 and 'class="fab"' not in bar
    side = page[page.index('<nav class="side"') :]
    side = side[: side.index("</nav>")]
    assert side.count('class="nav"') == 5
    assert page.count('aria-current="page"') == 2  # one in the tab bar, one in the sidebar
    assert page.count(f'href="{here}" aria-current="page"') == 2


def test_the_bell_counts_the_unread_notices(client):  # noqa: F811
    c, _, _ = client
    page = " ".join(c.get("/plan").text.split())  # on every page, not only Home
    bell = 'class="bell" id="bell" href="/notifications" aria-label="Notifications, 2 unread"'
    assert bell in page
    assert '<span class="count num">2</span>' in page  # 1 question + 1 note
    c.get("/notifications")  # opening the list reads nothing (S6b)
    assert 'aria-label="Notifications, 2 unread"' in c.get("/").text


def test_with_nothing_unread_the_bell_has_no_count(client):  # noqa: F811
    c, db, _ = client
    db.execute("UPDATE notices SET read = at")
    db.commit()
    page = c.get("/").text
    assert 'aria-label="Notifications"' in page and 'class="count' not in page


def test_the_notifications_page_lists_what_waits_and_the_notes(client):  # noqa: F811
    c, _, _ = client
    page = " ".join(c.get("/notifications").text.split())
    assert "<title>Notifications · Wattsitter</title>" in page
    assert "Desk 2 is still on. Switch it off?" in page and "Desk 1 ran &lt;late&gt;." in page
    assert 'class="bell" id="bell" href="/notifications" aria-current="page"' in page
    assert 'aria-label="Notifications, 2 unread"' in page  # nothing is read by opening it
    assert 'class="tab" href="/" aria-current' not in page  # no tab is current here


AGENTS = [("housemate", "Housemate", "#0d3b2e"), ("planner", "Planner", "#c8f169"),
          ("assistant", "Assistant", "#ffffff"), ("hub", "Hub", "#e3e1d8")]  # fmt: skip


@pytest.mark.parametrize(("name", "label", "ground"), AGENTS)
def test_each_agent_is_its_animal_with_a_text_label(name, label, ground):
    macro = pages.env.get_template("_agent.html").module.agent  # type: ignore[attr-defined]
    for size in (15, 22, 32, 40, 48):
        svg = str(macro(name, size))
        assert svg.startswith(f'<svg class="agent" width="{size}" height="{size}"')
        assert f'role="img" aria-label="{label}"' in svg and f'fill="{ground}"' in svg


def test_the_four_animals_are_drawn_differently():
    macro = pages.env.get_template("_agent.html").module.agent  # type: ignore[attr-defined]
    drawings = {str(macro(n, 22)).split(">", 1)[1] for n, _, _ in AGENTS}
    assert len(drawings) == 4

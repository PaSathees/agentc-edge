"""The shell (Phase 7 S3b-1): five tabs with a pill on the current one, the bell with its
count, the four agents as animals, and the simple Activity and Notifications lists."""

from datetime import timedelta

import pytest

from agentc import store
from agentc.web.deps import pages
from tests.test_app import NOW, client  # noqa: F401 (a fixture)

TABS = [("/", "Home"), ("/setup", "Devices"), ("/activity", "Activity"), ("/plan", "Plan"),
        ("/ask", "Ask")]  # fmt: skip


@pytest.mark.parametrize(
    ("path", "here"),
    [("/", "/"), ("/setup", "/setup"), ("/devices/Plug-1", "/setup"), ("/activity", "/activity"),
     ("/plan", "/plan"), ("/ask", "/ask")],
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


def test_the_bell_counts_waiting_questions_and_unseen_notes(client):  # noqa: F811
    c, _, _ = client
    page = " ".join(c.get("/plan").text.split())  # on every page, not only Home
    assert 'class="bell" href="/notifications" aria-label="Notifications, 2 unread"' in page
    assert '<span class="count num">2</span>' in page  # 1 question + 1 note
    c.get("/notifications")  # seen: the note no longer counts; the question still waits
    page = c.get("/").text
    assert 'aria-label="Notifications, 1 unread"' in page


def test_with_nothing_unread_the_bell_has_no_count(client):  # noqa: F811
    c, db, _ = client
    db.execute("UPDATE questions SET status = 'answered'")
    db.commit()
    c.get("/notifications")
    page = c.get("/").text
    assert 'aria-label="Notifications"' in page and 'class="count' not in page


def test_the_notifications_page_lists_what_waits_and_the_notes(client):  # noqa: F811
    c, _, _ = client
    page = " ".join(c.get("/notifications").text.split())
    assert "<title>Notifications · Wattsitter</title>" in page
    assert "Desk 2 is still on. Switch it off?" in page and "Desk 1 ran &lt;late&gt;." in page
    assert 'class="bell" href="/notifications" aria-current="page"' in page
    assert 'aria-label="Notifications, 1 unread"' in page  # the note is seen now
    assert 'class="tab" href="/" aria-current' not in page  # no tab is current here


def test_activity_lists_every_note_of_the_day_with_its_agent(client):  # noqa: F811
    c, db, _ = client
    for m in (40, 30, 20, 10):
        store.add_audit(db, site_id=1, at=NOW - timedelta(minutes=m), actor="code",
                        action="note", ref="site", detail={"text": f"note {m}"})  # fmt: skip
    page = " ".join(c.get("/activity").text.split())
    assert "<h1>Activity</h1>" in page and "Desk 1 ran &lt;late&gt;." in page
    assert all(f"note {m}" in page for m in (40, 30, 20, 10))
    assert page.count('aria-label="Hub"') == 4 and page.count('aria-label="Housemate"') == 1


def test_activity_with_nothing_yet(client):  # noqa: F811
    c, db, _ = client
    db.execute("DELETE FROM audit WHERE action = 'note'")
    db.commit()
    assert "Nothing yet today." in c.get("/activity").text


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

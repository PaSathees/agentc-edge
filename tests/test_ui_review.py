"""UI review 2026-12-04: the fixes from the owner's walk through the app, section by section."""

from datetime import timedelta

import pytest

from tests import test_plan_web as plan_t
from tests.test_actions_web import live  # noqa: F401 (the fixture)
from tests.test_activity import flat
from tests.test_app import KEY, NOW, client  # noqa: F401 (the fixture)
from tests.test_plan_web import home  # noqa: F401 (the fixture)
from wattsitter import notify, store
from wattsitter.web import deps, story

WEB = deps.WEB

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
    page = flat(c.get("/").text)
    assert page.split("<main>")[1].split("</main>")[0].count('href="/patterns"') == 0
    assert 'class="back"' not in flat(c.get("/patterns").text)


# Home (H1 to H7)


def section(page, label):
    return page.split(f'aria-label="{label}"')[1].split("</section>")[0]


def test_the_goal_bar_carries_the_numbers_and_marks_the_part_over(home):  # noqa: F811
    c, db, _, _ = home
    plan_t.heading(db)  # 29.7 kg used of 60, heading to 63.6
    card = flat(c.get("/").text).split('class="card summary pane"')[1].split("</a>")[0]
    assert 'class="num big"' not in card and "/ 60.0" not in card  # numbers only on the bar
    assert "kg ·" not in card and "over by" not in card.split('">', 1)[1]  # only "Off track"
    assert '<span class="over" style="left:94.3%;width:5.7%">' in card
    assert '<b class="num used-at" style="--at:46.7%">29.7</b>' in card  # at the fill's end
    assert '<span class="caption goal-at" style="--at:47.6%"><svg' in card  # the goal icon
    assert "</svg>60.0</span>" in card
    assert '<b class="num over-at">63.6</b>' in card  # where it heads, at the end


def test_no_over_part_under_the_goal(home):  # noqa: F811
    c, db, _, _ = home
    plan_t.heading(db, goal=70.0)
    card = flat(c.get("/").text).split('class="card summary pane"')[1].split("</a>")[0]
    assert 'class="over"' not in card and "over-at" not in card


def test_actions_list_only_an_agents_switch_off_with_who_when_and_an_undo_icon(client):  # noqa: F811
    c, db, _ = client
    db.execute("UPDATE questions SET status = 'answered'")
    for m, why in ((50, "devices"), (40, "question:1"), (30, "ask:3")):
        store.add_audit(db, site_id=1, at=NOW - timedelta(minutes=m), actor="owner",
                        action="write", ref=f"plug:Plug-{m}",
                        detail={"does": "switch_off", "why": why})  # fmt: skip
    db.commit()
    page = flat(c.get("/").text)
    acts = section(page, "Actions")
    assert acts.count('class="btn btn-round btn-secondary" aria-label="Switch ') == 2  # not yours
    assert "Housemate switched it off 06:20" in acts and 'data-who="housemate"' in acts
    assert "Assistant switched it off 06:30" in acts and 'data-who="assistant"' in acts
    assert "Switch back on</button>" not in acts  # the icon only (UI review)
    assert page.index('aria-label="Housemate"') < page.index('aria-label="Actions"')


def test_no_actions_section_when_nothing_can_be_put_back(client):  # noqa: F811
    c, _, _ = client
    assert 'aria-label="Actions"' not in c.get("/").text


def test_an_agents_switch_off_saves_its_watts_while_off_at_most_eight_hours(client):  # noqa: F811
    from tests.test_home import add_readings, cfg_of  # noqa: PLC0415

    c, db, _ = client
    offs = (("question:1", 20, None), ("ask:2", 6, 5.5), ("devices", 4, None))  # h ago, back
    for why, ago, back in offs:
        at = NOW - timedelta(hours=ago)
        add_readings(cfg_of(), [(at - timedelta(minutes=m), "Plug-1", 100.0) for m in (1, 5)])
        store.add_audit(db, site_id=1, at=at, actor="owner", action="write", ref="plug:Plug-1",
                        detail={"does": "switch_off", "why": why})  # fmt: skip
        if back:  # switched back on half an hour later
            store.add_audit(db, site_id=1, at=NOW - timedelta(hours=back), actor="owner",
                            action="write", ref="plug:Plug-1",
                            detail={"does": "switch_on", "why": "undo:2"})  # fmt: skip
    d = story.did(db, cfg_of(), 1, NOW)
    kwh = {t["agent"]: t for t in d["who"]}
    assert set(kwh) == {"housemate", "assistant"}  # your own tap is yours
    assert d["saved"] == [("0.36", "kg CO2e"), ("0.85", "kWh"), ("44", "LKR")]  # 800 + 50 Wh
    assert (kwh["housemate"]["n"], kwh["housemate"]["what"]) == (1, "switch-off")
    off = story.off_wh(db, cfg_of(), 1, NOW - timedelta(days=1), NOW)
    assert off == [("question:1", 800.0), ("ask:2", 50.0), ("devices", 400.0)]


def test_a_switch_off_with_no_readings_saves_nothing(client):  # noqa: F811
    from tests.test_home import cfg_of  # noqa: PLC0415

    c, db, _ = client
    store.add_audit(
        db,
        site_id=1,
        at=NOW - timedelta(hours=1),
        actor="owner",
        action="write",
        ref="plug:Plug-1",
        detail={"does": "switch_off", "why": "question:1"},
    )
    assert story.off_wh(db, cfg_of(), 1, NOW - timedelta(days=1), NOW) == [("question:1", 0.0)]
    cfg_of().energy_db.unlink()
    assert story.off_wh(db, cfg_of(), 1, NOW - timedelta(days=1), NOW) == [("question:1", 0.0)]


# A tap shows a toast in place (UI review): the page redraws itself, nothing moves


def test_an_answer_on_home_comes_back_to_home_with_a_signed_toast(client):  # noqa: F811
    c, _, _ = client
    r = c.post(f"/answer/1/2/{notify.token(KEY, 1, 2)}", follow_redirects=False,
               headers={"HX-Request": "true", "HX-Current-URL": "http://hub/"})  # fmt: skip
    assert r.status_code == 303 and r.headers["location"].startswith("/?said=Saved")
    page = flat(c.get(r.headers["location"]).text)
    assert '<div class="toast float" role="status">' in page and "Saved: " in page
    forged = flat(c.get("/?said=Hacked&sig=x").text)
    assert 'class="toast' not in forged  # a link cannot put words on the page


def test_a_tap_from_the_phone_still_opens_the_done_page(client):  # noqa: F811
    c, _, _ = client
    r = c.post(f"/answer/1/2/{notify.token(KEY, 1, 2)}", follow_redirects=False)
    assert r.status_code == 200 and "Back to the inbox" in r.text


CAME = [("http://hub/", "/?said="), ("http://hub/plan", "/plan?said="), (None, "/plan?said=")]


@pytest.mark.parametrize(("came", "back"), CAME)
def test_a_plan_tap_goes_back_where_it_came_from(home, came, back):  # noqa: F811
    c, *_ = home
    headers = {"HX-Request": "true", "HX-Current-URL": came} if came else {}
    r = c.post("/plan/3/not_now", data={"tok": notify.token(KEY, "plan", 3, "not_now")},
               headers=headers, follow_redirects=False)  # fmt: skip
    assert r.status_code == 303 and r.headers["location"].startswith(back)


def test_home_and_plan_buttons_post_in_the_background_and_redraw_main(client):  # noqa: F811
    for page in ("inbox.html", "plan.html"):
        text = (WEB / "templates" / page).read_text()
        assert 'hx-target="main" hx-select="main" hx-swap="outerHTML show:none"' in text
        assert 'hx-select-oob="#bell" hx-push-url="false"' in text and 'hx-boost="true"' in text
    inbox = (WEB / "templates" / "inbox.html").read_text()
    assert 'action="{{ q.why }}" hx-boost' not in inbox  # Why? opens a chat: a real page


def test_all_quiet_says_what_the_housemate_does(client):  # noqa: F811
    c, db, _ = client
    db.execute("UPDATE questions SET status = 'answered'")
    db.commit()
    quiet = flat(c.get("/").text)
    assert ("Housemate is watching 1 plug. Nothing unusual. It will tell you if something "
            "comes up.") in quiet  # fmt: skip


def test_notes_are_one_line_with_a_chip_and_see_in_logs(client):  # noqa: F811
    c, db, _ = client
    store.add_audit(
        db,
        site_id=1,
        at=NOW - timedelta(minutes=10),
        actor="agent",
        action="ignore",
        ref="event:1",
        detail={"text": "Normal for a desk."},
    )
    store.add_audit(db, site_id=1, at=NOW - timedelta(minutes=5), actor="agent",
                    action="note", ref="event:1", detail={"text": "Desk on late."})  # fmt: skip
    notes = section(flat(c.get("/").text), "Today&#39;s notes")
    assert notes.index("Desk on late.") < notes.index("Normal for a desk.")
    for chip in ("Noted", "Ignored"):
        assert f'<span class="chip">{chip}</span>' in notes
    assert '<span class="main clamp1">' in notes and "clamp2" not in notes
    assert "See in Logs" in notes and "How it decided" not in notes
    assert "All activity" not in notes  # H7

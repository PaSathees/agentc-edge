"""F11: Home tells the story. The goal says the gap in a line; What Wattsitter did shows the
saving from the fixes you did (an estimate) and this month's AI checks; Next step is the open
fix that saves the most; Needs you comes first only when a question is due; the Activity tab
is now How it works, and last."""

from datetime import timedelta
from pathlib import Path

from tests.test_actions_web import live  # noqa: F401 (the fixture)
from tests.test_activity import call, flat
from tests.test_app import NOW, client  # noqa: F401 (the fixtures)
from tests.test_plan_web import ACTION, TALK, heading, home, plan, tap  # noqa: F401 (the fixtures)
from wattsitter import app as web
from wattsitter import goal, store
from wattsitter.web import story

CSS = (Path(web.__file__).parent / "web" / "static" / "app.css").read_text()


def status(kg: float) -> goal.Status:
    return goal.Status("2026-11", 70.0, 29.7, 150.0, kg, 60.0, "off track", NOW.isoformat())


def test_the_gap_line_says_over_or_under_by_the_months_last_day():
    assert story.gap_line(status(63.6)) == "About 3.60 kg over by 30 Nov at this pace."
    assert story.gap_line(status(57.5)) == "About 2.50 kg under the goal by 30 Nov at this pace."
    assert story.gap_line(status(60.04)) == "About 0.04 kg over by 30 Nov at this pace."
    assert story.gap_line(status(60.001)) == "About on the goal by 30 Nov at this pace."


def test_home_reads_the_gap_out_but_shows_it_on_the_bar(home):  # noqa: F811
    c, db, _, _ = home
    heading(db)
    p = flat(c.get("/").text)
    gap = "About 3.63 kg over by 30 Nov at this pace."
    assert gap in p.split('class="card summary pane"')[1].split(">")[0]  # the label only (H1)
    assert "Plan: " not in p  # the old count is gone: Next step says it


def test_what_wattsitter_saved_before_anything_is_done(home):  # noqa: F811
    c, db, _, _ = home
    call(db, NOW - timedelta(minutes=5), "event:1")  # an AI run is not a saving
    did = flat(c.get("/").text).split('aria-label="What Wattsitter did"')[1].split("</section>")[0]
    assert "Nothing yet. The Planner suggests fixes each Sunday" in did
    assert "AI check" not in did and "<a " not in did  # H3: statistics, no links


def test_what_wattsitter_saved_adds_up_the_fixes_from_every_plan(home):  # noqa: F811
    c, db, _, _ = home
    tap(c, 2, "done")  # 950 Wh a month
    store.decide_item(db, item_id=1, status="done", now=NOW)  # 80 Wh a month
    d = story.did(db, web.app.dependency_overrides[web.settings](), 1, NOW)
    assert d["saved"][1] == ("1.03", "kWh") and [u for _, u in d["saved"]] == [
        "kg CO2e",
        "kWh",
        "LKR",
    ]
    assert d["who"] == [{"agent": "planner", "n": 2, "what": "fixes", "from": "1 plan",
                         "share": d["saved"][0][0] + " kg"}]  # fmt: skip
    did = flat(c.get("/").text).split('aria-label="What Wattsitter did"')[1].split("</section>")[0]
    assert '<b class="num">1.03</b><span class="caption">kWh</span>' in did
    assert '<b class="num">2</b><span class="caption">fixes<br>1 plan<br>' in did
    assert 'aria-label="Planner"' in did  # the animal names the agent


def test_the_next_step_is_the_open_fix_that_saves_the_most(home):  # noqa: F811
    c, db, _, _ = home
    heading(db)
    p = flat(c.get("/").text)
    nxt = p.split('aria-label="Next step"')[1].split("</section>")[0]
    assert 'action="/plan/2/done"' in nxt and "Done it" in nxt  # the 950 Wh action
    assert 'action="/plan/2/not_now"' in nxt and "All 3 in Plan" in nxt
    assert "All 3 open fixes close 0.61 kg of the 3.63 kg gap." in nxt
    assert 'href="/plan/talk/all">Talk about the gap' in nxt


def test_one_fix_left_says_this_fix_and_opens_the_plan(home):  # noqa: F811
    c, db, _, _ = home
    heading(db)
    tap(c, 2, "done")
    tap(c, 3, "not_now")
    nxt = flat(c.get("/").text).split('aria-label="Next step"')[1].split("</section>")[0]
    assert 'action="/plan/1/' in nxt and "Open the plan" in nxt
    assert "This fix closes 0.03 kg of the 3.63 kg gap." in nxt


def test_no_gap_line_when_on_track_and_no_next_step_without_open_fixes(home):  # noqa: F811
    c, db, _, _ = home
    heading(db, goal=70.0)  # 63.6 kg against 70: under the goal
    assert "kg gap" not in c.get("/").text
    for item in (1, 2, 3):
        tap(c, item, "not_now")
    assert 'aria-label="Next step"' not in c.get("/").text


def test_no_next_step_before_the_first_plan(client):  # noqa: F811
    c, _, _ = client
    assert 'aria-label="Next step"' not in c.get("/").text


def test_the_story_comes_first_then_the_housemate(client):  # noqa: F811
    c, db, _ = client
    for status in ("open", "answered"):  # the same order, with or without a question
        db.execute("UPDATE questions SET status = ?", (status,))
        db.commit()
        p = c.get("/").text
        assert p.index('aria-label="What Wattsitter did"') < p.index('aria-label="Housemate"')
        assert p.index('aria-label="Housemate"') < p.index('aria-label="Needs you"')


def with_wh(item, wh):
    return (*item[:7], wh, item[8])


def test_a_fix_with_no_number_is_not_counted_as_saved(home):  # noqa: F811
    c, db, _, _ = home
    plan(db, with_wh(ACTION, None), week="2026-11-09")
    store.decide_item(db, item_id=4, status="done", now=NOW)
    assert story.did(db, web.app.dependency_overrides[web.settings](), 1, NOW)["who"] == []
    assert "Nothing yet." in c.get("/").text


def test_a_fix_you_can_do_comes_before_a_bigger_one_to_talk_over(home):  # noqa: F811
    c, db, _, _ = home
    plan(db, with_wh(TALK, 5000), with_wh(ACTION, 100), week="2026-11-09")
    nxt = flat(c.get("/").text).split('aria-label="Next step"')[1].split("</section>")[0]
    assert 'action="/plan/5/done"' in nxt and "Talk it over first" not in nxt


def test_only_fixes_to_talk_over_link_to_their_chat(home):  # noqa: F811
    c, db, _, _ = home
    plan(db, TALK, week="2026-11-09")
    nxt = flat(c.get("/").text).split('aria-label="Next step"')[1].split("</section>")[0]
    assert "Talk it over first: it would have got in the way on some days." in nxt
    assert 'href="/plan/talk/4" aria-label="Talk it over"' in nxt
    assert 'class="btn btn-primary"' not in nxt


def test_a_fix_that_costs_says_so_and_closes_none_of_the_gap(home):  # noqa: F811
    c, db, _, _ = home
    heading(db)
    plan(db, with_wh(ACTION, -200), week="2026-11-09")
    nxt = flat(c.get("/").text).split('aria-label="Next step"')[1].split("</section>")[0]
    assert '<span class="caption">+0.08 kg a month · +LKR' in nxt
    assert "This fix does not close any of the 3.63 kg gap." in nxt

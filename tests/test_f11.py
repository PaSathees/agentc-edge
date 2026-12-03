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


def test_home_says_the_gap_under_the_goal(home):  # noqa: F811
    c, db, _, _ = home
    heading(db)
    p = flat(c.get("/").text)
    gap = "About 3.63 kg over by 30 Nov at this pace."
    assert f'<span class="caption gap off-track">{gap}</span>' in p
    assert "Plan: " not in p  # the old count is gone: Next step says it


def test_what_wattsitter_did_before_any_fix_and_its_ai_checks(home):  # noqa: F811
    c, db, _, _ = home
    call(db, NOW - timedelta(minutes=5), "event:1")
    call(db, NOW - timedelta(minutes=4), "event:1")  # one run, two calls
    call(db, NOW - timedelta(minutes=3), "event:2")
    call(db, NOW - timedelta(days=40), "event:0")  # last month: not counted
    p = flat(c.get("/").text)
    did = p.split('aria-label="What Wattsitter did"')[1].split("</section>")[0]
    assert "No fixes done yet. The Planner suggests some each Sunday." in did
    assert "This month: 2 AI checks · asked you 0 times" in did
    assert 'href="/activity">How it works' in did


def test_what_wattsitter_did_adds_up_the_fixes_you_did(home):  # noqa: F811
    c, db, _, _ = home
    tap(c, 2, "done")  # 950 Wh a month
    store.decide_item(db, item_id=1, status="done", now=NOW)  # 80 Wh a month
    d = story.did(db, web.app.dependency_overrides[web.settings](), 1, NOW)
    assert d["fixes"] == 2 and d["runs"] == 0
    p = flat(c.get("/").text)
    did = p.split('aria-label="What Wattsitter did"')[1].split("</section>")[0]
    assert f'<b class="num big save">{d["big"]}</b> a month saved' in did
    assert f"{d['rest']} · about, from the 2 fixes you did" in did
    assert "1.03 kWh" in d["rest"] and "LKR" in d["rest"]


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


def test_needs_you_comes_first_only_when_a_question_is_due(client):  # noqa: F811
    c, db, _ = client
    p = c.get("/").text
    assert p.index('aria-label="Needs you"') < p.index('aria-label="What Wattsitter did"')
    db.execute("UPDATE questions SET status = 'answered'")
    db.commit()
    p = c.get("/").text
    assert p.index('aria-label="What Wattsitter did"') < p.index('aria-label="Needs you"')


def test_how_it_works_is_the_last_tab_and_fits_a_phone(client):  # noqa: F811
    c, _, _ = client
    p = flat(c.get("/").text)
    tabs = p.split('class="tabbar"')[1].split("</nav>")[0]
    assert tabs.rindex("How it works") > tabs.index("Ask")
    assert ".tab { font-size: 12px;" in CSS and ".card.story {" in CSS
    assert "<title>How it works" in c.get("/activity").text


def with_wh(item, wh):
    return (*item[:7], wh, item[8])


def test_a_fix_with_no_number_is_not_counted_as_saved(home):  # noqa: F811
    c, db, _, _ = home
    plan(db, with_wh(ACTION, None), week="2026-11-09")
    store.decide_item(db, item_id=4, status="done", now=NOW)
    assert story.did(db, web.app.dependency_overrides[web.settings](), 1, NOW)["fixes"] == 0
    assert "No fixes done yet." in c.get("/").text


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

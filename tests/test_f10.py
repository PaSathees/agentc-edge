"""F10: a Home note opens in full with How it decided; a run's prompt, input and output read
as labelled blocks; the goal is named on its line; Not now lasts 14 days and can be taken
back from Paused on the Plan page."""

import json
from datetime import timedelta
from pathlib import Path

from tests.test_actions_web import live  # noqa: F401 (the fixture)
from tests.test_activity import call, flat
from tests.test_app import KEY, NOW, client  # noqa: F401 (the fixtures)
from tests.test_plan_web import heading, home, page, tap  # noqa: F401 (the fixtures)
from wattsitter import app as web
from wattsitter import notify, planner, store
from wattsitter.web import promptview

CSS = (Path(web.__file__).parent / "web" / "static" / "app.css").read_text()


def test_a_note_opens_in_full_with_how_it_decided(client):  # noqa: F811
    c, db, _ = client
    at = NOW - timedelta(hours=1)
    store.add_audit(db, site_id=1, at=at, actor="agent", action="note", ref="event:7",
                    detail={"text": "Plug-1 ran at midday for a long while."})  # fmt: skip
    store.add_audit(db, site_id=1, at=at, actor="code", action="note", ref="site",
                    detail={"text": "The goal moved."})  # fmt: skip
    p = flat(c.get("/").text)
    assert p.count('<details class="note') >= 2 and "<summary>" in p
    mine = p.split("Plug-1 ran at midday")[1].split("</details>")[0]
    assert 'href="/activity/runs/event%3A7"' in mine and "How it decided" in mine
    hub = p.split("The goal moved.")[1].split("</details>")[0]
    assert "How it decided" not in hub  # the hub's own notes have no run
    assert ".note[open] .clamp2 { display: block; -webkit-line-clamp: unset;" in CSS


def test_a_runs_prompt_reads_as_labelled_blocks(client):  # noqa: F811
    c, db, _ = client
    prompt = {"model": "m", "system": "Line one.\n\nLine two.", "tools": [{"name": "decide"}, 3],
              "messages": [{"role": "user", "content": "Signal: on at 19:00."},
                           {"role": "assistant", "content": [
                               {"type": "thinking", "thinking": "unseenthought"},
                               {"type": "tool_use", "name": "usual_week", "input": {"n": 2}}]},
                           {"role": "user", "content": [{"type": "tool_result",
                                                         "content": '{"ok": true}'}]}]}  # fmt: skip
    out = json.dumps([{"type": "tool_use", "name": "decide", "input": {"action": "note"}}])
    call(db, NOW - timedelta(minutes=5), "event:9", prompt=prompt, output=out)
    p = c.get("/activity/runs/event:9").text
    assert '<span class="tb-who">System</span><pre class="code prose">Line one.\n\nLine two.' in p
    assert '<span class="tb-who">Tools (2)</span><pre class="code prose">decide, ?</pre>' in p
    assert '<span class="tb-who">Sent to the AI</span>' in p and "unseenthought" not in p
    assert '<span class="tb-who">Calls usual_week</span><pre class="code json">' in p
    assert '<span class="k">&#34;n&#34;</span>: <span class="n">2</span>' in p
    assert '<span class="tb-who">Tool result</span>' in p and '<span class="b">true</span>' in p
    assert '<span class="tb-who">Calls decide</span>' in p and "&#34;note&#34;</span>" in p
    assert '<span class="tb-who">Settings</span>' in p  # the rest of the request


def test_model_text_in_a_block_stays_text():
    """A guard: a prompt or reply can hold anything the model or a plug said."""
    bad = "<script>x()</script>"
    shown = [str(b["html"]) for b in promptview.content(
        [{"type": "text", "text": bad}, {"type": "tool_use", "name": bad, "input": {bad: bad}},
         {"type": "tool_result", "content": bad}], "AI")]  # fmt: skip
    assert all("<script>" not in s for s in shown) and "&lt;script&gt;" in shown[0]


def test_blocks_for_odd_values():
    assert promptview.prompt("[1]")[0]["json"] is True
    assert promptview.content({"a": 1}, "AI")[0]["json"] is True
    result = promptview.content([{"type": "tool_result", "content": "18 W"}], "")
    assert result[0] == {"who": "Tool result", "json": False, "html": "18 W"}
    odd = json.dumps({"messages": [{"role": [1], "content": "x"}]})
    assert promptview.new_input(odd)[0]["who"] == ""  # an odd role: no label, no error
    assert promptview.new_input(json.dumps({"messages": [{"role": "user", "content": []}]})
                                )[0]["html"] == "(nothing new)"  # fmt: skip
    assert str(promptview.colour('{"k": "<b>", "n": -1.5e3}')) == (
        '{<span class="k">&#34;k&#34;</span>: <span class="s">&#34;&lt;b&gt;&#34;</span>,'
        ' <span class="k">&#34;n&#34;</span>: <span class="n">-1.5e3</span>}')  # fmt: skip


def test_the_goal_is_named_on_its_line(home):  # noqa: F811
    c, db, _, _ = home
    heading(db)
    p = page(c)
    assert '<span class="caption goal-at">goal 60</span></span>' in p
    assert "goal-key" not in p and ".bars .goal-at {" in CSS


def test_not_now_lasts_14_days_and_can_be_allowed_again(home):  # noqa: F811
    c, db, _, _ = home
    assert planner.NOT_NOW == timedelta(days=14)
    tap(c, 3, "not_now")
    p = page(c)
    assert '<p class="grp">Paused</p>' in p and "Not now until 16 Nov" in p
    assert 'action="/plan/3/allow"' in p
    item = store.plan_item(db, site_id=1, item_id=3)
    day = NOW - timedelta(days=1)
    assert item is not None and item.change in store.refused(db, mac="AA", since=day)
    tok = notify.token(KEY, "plan", 3, "allow")
    r = c.post("/plan/3/allow", data={"tok": tok})
    assert "Allowed again: the next plan may suggest it." in r.text
    assert store.refused(db, mac="AA", since=day) == []
    assert '<p class="grp">Paused</p>' not in page(c)
    assert store.plan_item(db, site_id=1, item_id=3).status == "not_now"  # pyright: ignore[reportOptionalMemberAccess]
    assert "Nothing changed: this item is not paused." in c.post("/plan/3/allow",
                                                                data={"tok": tok}).text  # fmt: skip
    assert c.post("/plan/3/allow", data={"tok": "x"}).status_code == 403
    tok9 = notify.token(KEY, "plan", 99, "allow")
    assert c.post("/plan/99/allow", data={"tok": tok9}).status_code == 404


def test_an_old_not_now_is_not_paused_any_more(home):  # noqa: F811
    c, db, _, _ = home
    store.decide_item(db, item_id=3, status="not_now", now=NOW - timedelta(days=15))
    assert '<p class="grp">Paused</p>' not in page(c)

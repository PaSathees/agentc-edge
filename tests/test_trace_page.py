"""The run page with steps (UI v2 S6): bars, chips, the chosen step, skipped runs, Save as
test case, and the alerts that waited in an AI outage."""

import json
from datetime import timedelta

from tests.test_activity import call, failed, flat
from tests.test_app import KEY, NOW, client  # noqa: F401 (a fixture)
from wattsitter import store

S = store.StepRow


def housemate_run(db, run="event:1"):
    """A traced Housemate run: trigger, an AI step, two tool reads, a check, a question."""
    cid = call(
        db,
        NOW - timedelta(minutes=10),
        run,
        output=json.dumps(
            [{"type": "tool_use", "id": "t1", "name": "decide", "input": {"action": "ask"}}]
        ),
    )
    steps = [
        S(1, "trigger", "left_on", 0, 0, None, "ok", "Desk 2 left on, 18 W", ""),
        S(2, "model", "model", 10, 1100, cid, "ok", "Signal: Desk 2", "device {}"),
        S(3, "tool", "device", 1120, 40, None, "ok", '{"device": "Desk 2"}', "Desk 2: lamp"),
        S(4, "tool", "power", 1170, 120, None, "error", "{}", "Error: no readings"),
        S(5, "check", "night rule", 1300, 50, None, "ok", "", "reaches you at 07:00"),
        S(6, "send", "question", 1360, 200, None, "ok", "", "reaches you at Mon 07:00"),
    ]
    store.add_trace(db, site_id=1, run_id=run, agent="housemate", cause="left_on",
                    outcome="held by night rule", repeats="", at=NOW - timedelta(minutes=10),
                    ms=1600, steps=steps)  # fmt: skip
    return cid


def test_a_traced_run_shows_its_chips_stats_and_step_bars(client):  # noqa: F811
    c, db, _ = client
    housemate_run(db)
    page = flat(c.get("/activity/runs/event:1").text)
    assert '<span class="chip">trigger: left on</span>' in page
    assert '<span class="chip">held by night rule</span>' in page
    assert '<b class="num">1.6 s</b>' in page  # the run's own time, tools and all
    assert page.count('class="step-row') == 6 and "bar model" in page and "bar tool" in page
    assert "bar check" in page and "bar send" in page and "bar trigger" in page
    assert "device info" in page and "its power" in page  # the chat chip words
    assert ">left on<" in page  # the trigger in words
    assert 'style="left: 0.6%; width: 68.8%"' in page  # 10 ms in, 1,100 ms of 1,600
    assert 'class="step-row sub' in page  # tools sit under the AI step
    assert "alert or message" in page and 'class="key check"' in page  # the legend


def test_the_first_ai_step_is_chosen_with_its_call(client):  # noqa: F811
    c, db, _ = client
    housemate_run(db)
    page = flat(c.get("/activity/runs/event:1").text)
    assert 'aria-current="true"' in page.split("AI step 1")[0]
    assert (
        'Haiku · <span title="tokens in">1,000 ↑</span> · '
        '<span title="tokens out">100 ↓</span> · 1.2 s · $0.001'
    ) in page
    assert "Whole prompt" in page


def test_another_step_can_be_chosen(client):  # noqa: F811
    c, db, _ = client
    housemate_run(db)
    page = flat(c.get("/activity/runs/event:1?step=4").text)
    assert '<p class="grp">its power</p>' in page and "Error: no readings" in page
    assert "tool · 120 ms · error" in page
    assert flat(c.get("/activity/runs/event:1?step=99").text).count("AI step 1") >= 1


def test_a_step_shows_its_json_laid_out_and_coloured(client):  # noqa: F811
    """L6: every step, not only AI steps; plain words stay words."""
    c, db, _ = client
    housemate_run(db)
    page = flat(c.get("/activity/runs/event:1?step=3").text)
    assert '<pre class="code json">{ <span class="k">&#34;device&#34;</span>: ' in page
    assert '<span class="s">&#34;Desk 2&#34;</span>' in page
    assert '<pre class="code prose">Desk 2: lamp</pre>' in page


def test_every_step_has_its_card_and_the_chosen_one_is_marked(client):  # noqa: F811
    """A desktop scrolls through them all beside the steps (steps.js); a phone shows the
    chosen one. Each step link still opens ?step=N, so it works with no script too."""
    c, db, _ = client
    housemate_run(db)
    page = flat(c.get("/activity/runs/event:1?step=3").text)
    ids = [f'<div class="step-detail{" picked" if n == 3 else ""}" id="step-{n}">'
           for n in range(1, 7)]  # fmt: skip
    assert all(i in page for i in ids) and page.count('class="step-detail') == 6
    assert [page.index(i) for i in ids] == sorted(page.index(i) for i in ids)  # in order
    assert 'href="?step=5"' in page and '<script src="/static/steps.js' in page
    assert "Nothing kept for this step." not in page  # each of these steps kept something


def test_a_run_from_before_s6_shows_its_ai_steps_as_before(client):  # noqa: F811
    c, db, _ = client
    call(db, NOW - timedelta(minutes=5), "ask:1:0", agent="assistant")
    page = flat(c.get("/activity/runs/ask:1:0").text)
    assert "AI step 1" in page and "step-row" not in page


def skipped(db):
    housemate_run(db, "event:3")
    steps = [S(1, "trigger", "automation_drift", 0, 0, None, "ok", "", ""),
             S(2, "check", "seen before?", 0, 30, None, "ok", "", "grouped: timer 1"),
             S(3, "skip", "skipped", 30, 0, None, "blocked", "", "grouped: timer 1 was looked"
               " at in the last 7 days")]  # fmt: skip
    store.add_trace(db, site_id=1, run_id="event:4", agent="housemate", cause="automation_drift",
                    outcome="skipped", repeats="event:3", at=NOW - timedelta(minutes=2), ms=60,
                    steps=steps)  # fmt: skip


def test_a_skipped_run_is_listed_and_says_why_it_stopped(client):  # noqa: F811
    c, db, _ = client
    skipped(db)
    listing = flat(c.get("/activity").text)
    assert 'href="/activity/runs/event%3A4"' in listing and "no AI call · 60 ms" in listing
    # L5: code skipped it before the Housemate ran, so the row and page show the Hub
    row = listing.split('href="/activity/runs/event%3A4"')[1].split("</a>")[0]
    assert 'data-who="hub"' in row and 'data-who="housemate"' not in row
    assert "</svg>skipped</span>" in row
    page = flat(c.get("/activity/runs/event:4").text)
    assert "Hub · " in page
    assert "Why it stopped" in page and "looked at in the last 7 days" in page
    assert 'href="/activity/runs/event%3A3">Open the run it repeats' in page
    assert '<b class="num">0</b>' in page and "Save as test case" not in page


def test_a_run_with_only_a_trace_still_counts_on_activity(client):  # noqa: F811
    c, db, _ = client
    skipped(db)
    assert store.traces_since(db, site_id=1, since=NOW - timedelta(days=1))[0].run_id == "event:3"
    page = flat(c.get("/activity?show=asked").text)
    assert "event%3A4" not in page


def test_a_run_page_has_no_save_as_test_case(client):  # noqa: F811
    """F6: a saved run could not be replayed (it needs the hub's data at that moment), so the
    button that wrote saved_cases.json is gone."""
    c, db, _ = client
    housemate_run(db)
    assert "Save as test case" not in c.get("/activity/runs/event:1").text
    assert c.post("/activity/runs/event:1/save", data={"tok": "x"}).status_code in (404, 405)


def test_the_ai_outage_page_lists_each_alert_that_waited(client):  # noqa: F811
    c, db, _ = client
    first = failed(db, NOW - timedelta(hours=3), "event:1")
    failed(db, NOW - timedelta(hours=2), "event:1")
    store.add_trace(db, site_id=1, run_id="event:1", agent="housemate", cause="left_on",
                    outcome="waiting for the AI", repeats="", at=NOW - timedelta(hours=2), ms=900,
                    steps=[S(1, "trigger", "left_on", 0, 0, None, "ok", "", "")])  # fmt: skip
    call(db, NOW - timedelta(hours=1), "event:1")
    page = flat(c.get(f"/activity/outages/ai-{first}").text)
    assert "Alert waited" in page and page.count('href="/activity/runs/event%3A1"') >= 2


def test_a_trace_with_no_steps_still_shows_its_calls(client):  # noqa: F811
    c, db, _ = client
    call(db, NOW - timedelta(minutes=5), "event:5")
    store.add_trace(db, site_id=1, run_id="event:5", agent="housemate", cause="left_on",
                    outcome="", repeats="", at=NOW - timedelta(minutes=5), ms=10,
                    steps=[])  # fmt: skip
    page = flat(c.get("/activity/runs/event:5?step=3").text)
    assert "AI step 1" in page and "step-row" not in page


def test_the_run_that_started_an_outage_shows_it_waited(client):  # noqa: F811
    c, db, _ = client
    start = NOW - timedelta(hours=3)
    first = failed(db, start + timedelta(seconds=2), "event:1")
    failed(db, start + timedelta(hours=1), "event:2")
    store.add_trace(db, site_id=1, run_id="event:1", agent="housemate", cause="left_on",
                    outcome="waiting for the AI", repeats="", at=start, ms=3000,
                    steps=[S(1, "trigger", "left_on", 0, 0, None, "ok", "", "")])  # fmt: skip
    page = flat(c.get(f"/activity/outages/ai-{first}").text)
    assert "Alert waited" in page

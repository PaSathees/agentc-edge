"""The run page with steps (UI v2 S6): bars, chips, the chosen step, skipped runs, Save as
test case, and the alerts that waited in an AI outage."""

import json
from datetime import timedelta
from pathlib import Path

from tests.test_activity import call, failed, flat
from tests.test_app import KEY, NOW, client  # noqa: F401 (a fixture)
from wattsitter import evals, notify, store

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
    assert "Haiku · 1,000 in · 100 out · 1.2 s · $0.001" in page
    assert "Whole prompt" in page


def test_another_step_can_be_chosen(client):  # noqa: F811
    c, db, _ = client
    housemate_run(db)
    page = flat(c.get("/activity/runs/event:1?step=4").text)
    assert '<p class="grp">its power</p>' in page and "Error: no readings" in page
    assert "tool · 120 ms · error" in page
    assert flat(c.get("/activity/runs/event:1?step=99").text).count("AI step 1") >= 1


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
    assert ">skipped<" in listing
    page = flat(c.get("/activity/runs/event:4").text)
    assert "Why it stopped" in page and "looked at in the last 7 days" in page
    assert 'href="/activity/runs/event%3A3">Open the run it repeats' in page
    assert '<b class="num">0</b>' in page and "Save as test case" not in page


def test_a_run_with_only_a_trace_still_counts_on_activity(client):  # noqa: F811
    c, db, _ = client
    skipped(db)
    assert store.traces_since(db, site_id=1, since=NOW - timedelta(days=1))[0].run_id == "event:3"
    page = flat(c.get("/activity?show=asked").text)
    assert "event%3A4" not in page


def test_save_as_test_case_writes_the_recorded_shape(client):  # noqa: F811
    c, db, _ = client
    housemate_run(db)
    tok = notify.token(KEY, "case", "event:1")
    page = flat(c.get("/activity/runs/event:1").text)
    assert f'name="tok" value="{tok}"' in page and "Save as test case" in page
    r = c.post("/activity/runs/event:1/save", data={"tok": tok}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/activity/runs/event%3A1?saved=1")
    path = Path(db.execute("PRAGMA database_list").fetchone()[2]).parent / "saved_cases.json"
    case = json.loads(path.read_text())["RUN-event:1"]
    assert set(case) == {"key", "model", "samples", "agent", "run_id", "input", "expect"}
    assert case["samples"] == [[[{"type": "tool_use", "id": "t1", "name": "decide",
                                   "input": {"action": "ask"}}]]]  # fmt: skip
    assert (case["agent"], case["expect"], case["input"]) == ("housemate", "noted",
                                                               "Desk 2: left on")  # fmt: skip
    assert "Saved as test case RUN-event:1" in flat(c.get("/activity/runs/event:1?saved=1").text)


def test_save_needs_the_token_and_a_run_with_ai_calls(client):  # noqa: F811
    c, db, _ = client
    housemate_run(db)
    skipped(db)
    bad = c.post("/activity/runs/event:1/save", data={"tok": "x"}, follow_redirects=False)
    tok = notify.token(KEY, "case", "event:4")
    none = c.post("/activity/runs/event:4/save", data={"tok": tok}, follow_redirects=False)
    failed(db, NOW, "event:9")
    tok = notify.token(KEY, "case", "event:9")
    broken = c.post("/activity/runs/event:9/save", data={"tok": tok}, follow_redirects=False)
    assert (bad.status_code, none.status_code, broken.status_code) == (403, 404, 404)


def test_save_case_keeps_other_cases_and_reads_the_question(tmp_path, client):  # noqa: F811
    _, db, _ = client
    call(db, NOW, "ask:1:0", agent="assistant", output=json.dumps([{"type": "text", "text": "Hi"}]),
         prompt={"system": "s", "messages": [{"role": "user", "content": [
             {"type": "text", "text": "What is on?"}]}]})  # fmt: skip
    path = tmp_path / "saved_cases.json"
    path.write_text('{"EV-01": {"key": "k"}}')
    assert evals.save_case(db, site_id=1, run_id="ask:1:0", expect="answered", path=path
                           ) == "RUN-ask:1:0"  # fmt: skip
    saved = json.loads(path.read_text())
    assert set(saved) == {"EV-01", "RUN-ask:1:0"} and saved["RUN-ask:1:0"]["input"] == (
        "What is on?"
    )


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


def test_a_broken_saved_cases_file_is_not_a_crash(client):  # noqa: F811
    c, db, _ = client
    housemate_run(db)
    path = Path(db.execute("PRAGMA database_list").fetchone()[2]).parent / "saved_cases.json"
    path.write_text("{not json")
    tok = notify.token(KEY, "case", "event:1")
    r = c.post("/activity/runs/event:1/save", data={"tok": tok}, follow_redirects=False)
    assert r.status_code == 409 and path.read_text() == "{not json"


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

"""Each chat reply is a traced run (UI v2 S6): Ask, the plan review and the teach chat."""

from tests.test_actions_web import live  # noqa: F401 (the fixture)
from tests.test_app import KEY, client, events, speaks  # noqa: F401 (the fixtures)
from tests.test_chats import ask, use
from tests.test_plan_web import home  # noqa: F401 (the fixture)
from wattsitter import app as web
from wattsitter import notify, store


def only(db, run_id):
    (t,) = store.run_traces(db, site_id=1, run_id=run_id)
    return t


def test_the_assistant_records_trigger_model_tool_check_and_send(home):  # noqa: F811
    c, db, _, _ = home
    ask(c, [use("usual", 1, device="Desk 2")], [{"type": "text", "text": "Desk 2 is off."}])
    got = only(db, "ask:1:2")
    assert [s.kind for s in got.steps] == ["trigger", "model", "tool", "model", "check", "send"]
    assert (got.agent, got.cause, got.outcome) == ("assistant", "your question", "answered")
    assert got.steps[0].given == "What is on?" and got.steps[-1].output == "Desk 2 is off."


def test_the_review_and_teach_chats_record_their_runs(home):  # noqa: F811
    c, db, _, _ = home
    plan = notify.token(KEY, "review", "1")
    c.get("/plan/talk/1")
    c.post("/plan/talk/1/say", data={"text": "Why?", "tok": plan})
    web.app.dependency_overrides[web.stepper] = lambda: speaks(
        [use("usual", 1, device="Desk 2")], [{"type": "text", "text": "Nobody uses it then."}]
    )
    events(c.get(f"/plan/talk/1/reply?tok={plan}").text)
    want = ["trigger", "model", "tool", "model", "check", "send"]
    assert [s.kind for s in only(db, "review:1:2").steps] == want
    tok = notify.token(KEY, "setup", "Plug-1")
    c.post("/setup/Plug-1/say", data={"text": "A desk lamp", "tok": tok})
    web.app.dependency_overrides[web.stepper] = lambda: speaks(
        [use("device", 1, device="Desk 2")], [{"type": "text", "text": "Which room?"}]
    )
    events(c.get(f"/setup/Plug-1/reply?tok={tok}").text)
    got = only(db, "setup:2:2")
    assert [s.kind for s in got.steps] == ["trigger", "model", "tool", "model", "send"]
    assert got.agent == "setup"

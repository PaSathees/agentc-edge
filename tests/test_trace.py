"""Run traces (UI v2 S6, ADR-012): each agent run kept as steps, cheaply and safely."""

import logging
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from tests.test_chats import use
from tests.test_cli import EXAMPLE
from tests.test_jobs import NOW, app  # noqa: F401 (a fixture)
from tests.test_look_pass import Decides, drift, look, signal, small
from tests.test_planner_agent import Phone, Script, all_items, plan_pass, propose
from wattsitter import config, jobs, store, trace
from wattsitter.llm import Unreachable

AT = datetime(2026, 12, 2, 4, 0, tzinfo=UTC)


def kinds(db, run_id):
    (t,) = store.run_traces(db, site_id=1, run_id=run_id)
    return [s.kind for s in t.steps]


def only(db, run_id):
    (t,) = store.run_traces(db, site_id=1, run_id=run_id)
    return t


class Looks:
    """A stand-in model that reads the device first, then decides like Decides."""

    def __init__(self, action="ask"):
        self.decides, self.calls = Decides(action), 0

    def __call__(self, **kw):
        self.calls += 1
        if self.calls == 1:
            return [use("device", 1, device="Plug-6")], "tool_use", 800, 40
        return self.decides(**kw)


@pytest.fixture
def ticking(monkeypatch):
    """A clock that moves 10 ms each time it is read: every step takes some time."""
    now = [100.0]

    def perf():
        now[0] += 0.01
        return now[0]

    monkeypatch.setattr(trace, "perf", perf)


# the recorder


def test_a_run_keeps_its_trigger_and_steps_in_order(app):  # noqa: F811
    with trace.run(app, site_id=1, run_id="x:1", agent="housemate", cause="left on",
                   signal="Desk 2 on at 02:10", now=AT) as t:  # fmt: skip
        with trace.step("tool", "device", {"device": "Desk 2"}) as s:
            s.done("Desk 2: monitor")
        with trace.step("check", "check decision") as s:
            s.blocked("grounded: 18")
        trace.note("send", "question", output="reaches you at 07:00")
        t.outcome = "asked you"
    got = only(app, "x:1")
    assert (got.agent, got.cause, got.outcome, got.at) == ("housemate", "left on", "asked you", AT)
    assert [(s.kind, s.name, s.status) for s in got.steps] == [
        ("trigger", "left on", "ok"), ("tool", "device", "ok"),
        ("check", "check decision", "blocked"), ("send", "question", "ok")]  # fmt: skip
    assert got.steps[0].given == "Desk 2 on at 02:10"
    assert got.steps[1].given == '{"device": "Desk 2"}' and got.steps[1].output == "Desk 2: monitor"
    assert got.steps[2].output == "grounded: 18"


def test_a_tool_error_is_an_error_step(app):  # noqa: F811
    with trace.run(app, site_id=1, run_id="x:1", agent="housemate", cause="c", now=AT):
        with trace.step("tool", "power") as s:
            s.done("Error: no device", error=True)
    assert only(app, "x:1").steps[1].status == "error"


def test_with_no_run_open_nothing_is_kept(app):  # noqa: F811
    with trace.step("tool", "device") as s:
        s.done("fine")
    trace.note("skip", "skipped")
    trace.model(1, start=trace.perf(), ms=5, given="a", output="b", ok=True)
    assert trace.current() is None
    assert app.execute("SELECT COUNT(*) FROM traces").fetchone() == (0,)


def test_a_step_inside_a_step_is_not_kept(app):  # noqa: F811
    with trace.run(app, site_id=1, run_id="x:1", agent="planner", cause="c", now=AT):
        with trace.step("tool", "outer"), trace.step("tool", "inner"):
            pass
    assert [s.name for s in only(app, "x:1").steps] == ["c", "outer"]


@pytest.mark.parametrize(("err", "outcome"), [
    (Unreachable("down"), "waiting for the AI"), (ValueError("bug"), "failed")])  # fmt: skip
def test_a_run_stopped_by_an_error_keeps_its_steps(app, err, outcome):  # noqa: F811
    with pytest.raises(type(err)), trace.run(app, site_id=1, run_id="x:1", agent="housemate",
                                             cause="c", now=AT):  # fmt: skip
        with trace.step("tool", "device") as s:
            s.done("ok")
        raise err
    got = only(app, "x:1")
    assert got.outcome == outcome and [s.kind for s in got.steps] == ["trigger", "tool"]


def test_an_error_inside_a_step_marks_it_and_goes_on_up(app):  # noqa: F811
    with pytest.raises(KeyError), trace.run(app, site_id=1, run_id="x:1", agent="a", cause="c",
                                            now=AT), trace.step("tool", "device"):  # fmt: skip
        raise KeyError("Desk 9")
    step = only(app, "x:1").steps[1]
    assert (step.status, step.output) == ("error", "KeyError: 'Desk 9'")


def test_a_failing_step_write_never_breaks_the_run(app, tmp_path, monkeypatch, caplog):  # noqa: F811
    def broken(*_, **__):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(store, "add_trace", broken)
    signal(app)
    with caplog.at_level(logging.WARNING, logger="wattsitter.trace"):
        (out,) = look(app, small(tmp_path), Decides())
    assert out.question_id == 1 and out.decision is not None
    assert "steps of run event:1 not saved: OperationalError: disk I/O error" in caplog.text


def test_secrets_addresses_and_long_text_are_trimmed():
    said = trace.short("Bearer abc.def key=sk-ant-api03-XYZ123456 token: t0k3n password=hunter2"
                       " at 192.168.1.20 mac aa:bb:cc:dd:ee:ff")  # fmt: skip
    for secret in ("abc.def", "XYZ123456", "t0k3n", "hunter2", "192.168", "aa:bb"):
        assert secret not in said
    assert "[secret]" in said and "[ip]" in said and "[mac]" in said
    long = trace.short("x" * 1000)
    assert len(long) == trace.TEXT_MAX + 1 and long.endswith("…")
    assert trace.short({"device": "Desk 2"}) == '{"device": "Desk 2"}'
    assert trace.short(None) == ""


def test_content_blocks_read_as_text():
    blocks = [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "Hi"},
              {"type": "tool_use", "name": "usual", "input": {"day": "Monday"}},
              {"type": "tool_result", "content": "0 W"}, {"type": "image"}]  # fmt: skip
    assert trace.text_of(blocks) == ('Hi\nusual {"day": "Monday"}\n[tool result] 0 W\n'
                                     '{"type": "image"}')  # fmt: skip
    assert trace.text_of(blocks, only_text=True) == "Hi"
    assert trace.text_of("plain") == "plain" and trace.text_of({"a": 1}) == '{"a": 1}'


def test_the_steps_fit_inside_the_run_time(app, tmp_path, ticking):  # noqa: F811
    signal(app)
    look(app, small(tmp_path), Looks())
    got = only(app, "event:1")
    assert len(got.steps) >= 5 and got.ms > 0
    for s in got.steps:
        assert 0 <= s.at_ms and s.at_ms + s.ms <= got.ms
    assert sum(s.ms for s in got.steps) <= got.ms
    assert [s.at_ms for s in got.steps] == sorted(s.at_ms for s in got.steps)


# each agent records the step kinds it should


def test_the_housemate_records_trigger_model_tool_check_and_send(app, tmp_path):  # noqa: F811
    signal(app)
    look(app, small(tmp_path), Looks())
    got = only(app, "event:1")
    assert [s.kind for s in got.steps] == ["trigger", "check", "model", "tool", "model", "check",
                                           "check", "check", "send"]  # fmt: skip
    assert [s.name for s in got.steps][-4:] == ["check decision", "night rule", "daily limit",
                                                "question"]  # fmt: skip
    assert got.outcome == "held by night rule" and got.cause == "left_on"
    model = got.steps[2]
    assert model.call_id == 1 and model.given.startswith("Signal: Plug-6")
    assert got.steps[-1].output == "reaches you at Mon 07:00"


def test_a_note_records_no_question(app, tmp_path):  # noqa: F811
    signal(app)
    look(app, small(tmp_path), Decides("note"))
    got = only(app, "event:1")
    assert got.outcome == "noted" and got.steps[-1].name == "note"


def test_a_skipped_run_shows_the_step_that_stopped_it_and_the_run_it_repeats(app, tmp_path):  # noqa: F811
    db = small(tmp_path)
    for day in (-3, -2, -1):
        drift(app, day)
        look(app, db, Decides("ask"))
    drift(app, 0)
    look(app, db, Decides("ask"))
    got = only(app, "event:4")
    assert [s.kind for s in got.steps] == ["trigger", "check", "skip"]
    assert got.outcome == "skipped" and got.repeats == "event:3"
    assert got.steps[-1].output == "grouped: timer 1 was looked at in the last 7 days"
    assert only(app, "event:1").repeats == ""  # waiting: nothing to repeat


def test_a_run_stopped_by_an_outage_waits_with_its_failed_model_step(app, tmp_path):  # noqa: F811
    signal(app)
    look(app, small(tmp_path), Decides(error=Unreachable("down")))
    got = only(app, "event:1")
    assert got.outcome == "waiting for the AI"
    assert (got.steps[-1].kind, got.steps[-1].status) == ("model", "error")


def test_the_planner_records_trigger_tools_model_check_and_send():
    phone = Phone()
    _, tools = plan_pass(Script(propose(all_items())), sender=jobs.Sender(phone, "https://h", "k"))
    got = only(tools.app, "plan:2026-11-16")
    names = [(s.kind, s.name) for s in got.steps]
    assert names[0] == ("trigger", "Sunday 18:00")
    assert ("tool", "CP-SAT solver") in names and ("check", "fact check") in names
    assert names[-2:] == [("send", "save plan"), ("send", "phone message")]
    assert "model" in [k for k, _ in names] and got.outcome == "3 changes"
    solver = next(s for s in got.steps if s.name == "CP-SAT solver")
    assert "chose 3" in solver.output


def test_a_planner_run_with_the_ai_out_of_reach_waits():
    def broken(**_):
        raise Unreachable("down")

    _, tools = plan_pass(broken)
    assert only(tools.app, "plan:2026-11-16").outcome == "waiting for the AI"


# old data


def add(db, run_id, at, **kw):
    step = store.StepRow(1, "trigger", "c", 0, 0, None, "ok", "", "")
    return store.add_trace(db, site_id=1, run_id=run_id, agent="housemate", cause="c",
                           outcome=kw.get("outcome", ""), repeats="", at=at, ms=10,
                           steps=[step])  # fmt: skip


def test_old_steps_go_after_trace_days(app):  # noqa: F811
    add(app, "event:1", NOW - timedelta(days=31))
    add(app, "event:2", NOW - timedelta(days=29))
    jobs.prune_pass(app, config.load(EXAMPLE), site_id=1, now=NOW)
    assert [t.run_id for t in store.traces_since(app, site_id=1, since=NOW - timedelta(days=99))
            ] == ["event:2"]  # fmt: skip
    assert app.execute("SELECT COUNT(*) FROM steps").fetchone() == (1,)


def test_trace_days_comes_from_the_config(tmp_path):
    assert config.load(EXAMPLE).trace_days == 30
    toml = tmp_path / "config.toml"
    toml.write_text(EXAMPLE.read_text() + "\n[llm]\ntrace_days = 7\n")
    assert config.load(toml).trace_days == 7


def test_an_app_db_at_schema_18_gains_the_trace_tables(tmp_path):
    path = tmp_path / "app.db"
    db = store.connect(path)
    db.execute("DROP TABLE steps")
    db.execute("DROP TABLE traces")
    db.execute("PRAGMA user_version = 18")
    db.close()
    db = store.connect(path)
    assert db.execute("PRAGMA user_version").fetchone() == (store.SCHEMA_VERSION,)
    store.add_site(db, name="home", tz="Asia/Colombo")
    assert add(db, "event:1", NOW) == 1


def test_runs_from_before_s6_have_no_trace(app):  # noqa: F811
    assert store.run_traces(app, site_id=1, run_id="event:1") == []


def test_secrets_in_json_input_are_hidden():
    said = trace.short({"token": "abc123xyz", "password": "hunter2", "api_key": "k9", "day": "Mo"})
    for secret in ("abc123xyz", "hunter2", "k9"):
        assert secret not in said
    assert '"day": "Mo"' in said


def test_a_value_that_is_not_json_never_breaks_the_step(app):  # noqa: F811
    with trace.run(app, site_id=1, run_id="x:1", agent="a", cause="c", now=AT):
        with trace.step("tool", "t", given={"at": AT}) as s:
            s.done("fine")
    assert str(AT.year) in only(app, "x:1").steps[1].given


def test_a_step_that_cannot_be_kept_is_logged_and_the_run_goes_on(app, monkeypatch, caplog):  # noqa: F811
    def broken(_):
        raise RuntimeError("odd value")

    with trace.run(app, site_id=1, run_id="x:1", agent="a", cause="c", now=AT):
        monkeypatch.setattr(trace, "short", broken)
        with caplog.at_level(logging.WARNING, logger="wattsitter.trace"), trace.step("tool", "t"):
            done = True
        monkeypatch.undo()
    assert done and "a step of run x:1 not kept: RuntimeError: odd value" in caplog.text
    assert [s.kind for s in only(app, "x:1").steps] == ["trigger"]

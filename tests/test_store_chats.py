"""Chat messages keep what the agent checked and its run (UI v2 S5)."""

from datetime import UTC, datetime

import pytest

from wattsitter import store

NOW = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)


@pytest.fixture
def db(tmp_path):
    db = store.connect(tmp_path / "app.db")
    store.add_site(db, name="home", tz="Asia/Colombo")
    store.plug_seen(db, site_id=1, mac="AA", name="Plug-1", ip="192.0.2.1", timers_on=True, now=NOW)
    return db


def call(db, run_id, ms):
    store.add_llm_call(db, site_id=1, at=NOW, run_id=run_id, agent="assistant", model="m",
                       prompt_version="v", prompt="{}", output="{}", tokens_in=1, tokens_out=1,
                       usd=0.0, latency_ms=ms)  # fmt: skip


def test_a_message_keeps_its_steps_and_run(db):
    chat = store.open_assistant(db, site_id=1, now=NOW)
    store.add_turn(db, chat_id=chat, site_id=1, role="owner", text="What is on?", now=NOW)
    store.add_turn(db, chat_id=chat, site_id=1, role="agent", text="Desk 2.", now=NOW,
                   steps=("power", "usual"), run_id="ask:1:1")  # fmt: skip
    assert store.chat_log(db, chat_id=chat) == [
        store.ChatTurn("owner", "What is on?"),
        store.ChatTurn("agent", "Desk 2.", ("power", "usual"), "ask:1:1"),
    ]
    assert [role for _, role, _ in store.turns(db, chat_id=chat)] == ["owner", "agent"]


def test_run_seconds_add_up_each_runs_calls(db):
    call(db, "ask:1:1", 1200)
    call(db, "ask:1:1", 600)
    call(db, "event:4", 900)
    assert store.run_seconds(db, site_id=1, run_ids=["ask:1:1", "event:4", "ask:9:9"]) == {
        "ask:1:1": 1.8, "event:4": 0.9}  # fmt: skip
    assert store.run_seconds(db, site_id=1, run_ids=[]) == {}


def test_an_ask_chat_keeps_the_device_it_is_about(db):
    chat = store.open_assistant(db, site_id=1, now=NOW)
    store.set_focus(db, chat_id=chat, mac="AA")
    assert store.chat(db, chat_id=chat).plug_mac == "AA"  # pyright: ignore[reportOptionalMemberAccess]
    store.set_focus(db, chat_id=chat, mac=None)
    assert store.chat(db, chat_id=chat).plug_mac == ""  # pyright: ignore[reportOptionalMemberAccess]


def test_an_older_app_db_gets_empty_steps_and_runs(tmp_path):
    db = store.connect(tmp_path / "app.db")
    store.add_site(db, name="home", tz="Asia/Colombo")
    chat = store.open_assistant(db, site_id=1, now=NOW)
    store.add_turn(db, chat_id=chat, site_id=1, role="agent", text="Hi", now=NOW)
    db.execute("ALTER TABLE chat_turns DROP COLUMN steps")
    db.execute("ALTER TABLE chat_turns DROP COLUMN run_id")
    db.execute("PRAGMA user_version = 17")
    db.commit()
    db.close()
    db = store.connect(tmp_path / "app.db")
    assert db.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION == 21
    assert store.chat_log(db, chat_id=chat) == [store.ChatTurn("agent", "Hi")]

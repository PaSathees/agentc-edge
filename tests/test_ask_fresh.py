"""F2: the Ask tab opens a fresh chat with starters; past chats are a "Recent" list below
(Phase 6 UI fixes). Start again goes: the tab does that now. Back goes where you came from."""

from datetime import timedelta

from tests.test_actions_web import live  # noqa: F401 (the fixture)
from tests.test_app import KEY, NOW, client  # noqa: F401 (the fixtures)
from tests.test_plan_web import home  # noqa: F401 (the fixture)
from wattsitter import app as web
from wattsitter import notify, store
from wattsitter.web import assistant as ask
from wattsitter.web import chat

TOK = notify.token(KEY, "ask")


def asked(c, db, text):
    """The owner asks, and the answer is in (written here: no model)."""
    c.get("/ask")
    c.post("/ask/say", data={"text": text, "tok": TOK})
    chat = store.open_assistant(db, site_id=1, now=NOW)
    store.add_turn(db, chat_id=chat, site_id=1, role="agent", text="An answer.", now=NOW)
    return chat


def test_the_tab_opens_a_fresh_chat_and_keeps_the_old_one(home):  # noqa: F811
    c, db, _, _ = home
    assert 'class="tab" href="/ask/new"' in c.get("/plan").text  # on every page
    old = asked(c, db, "What is on now?")
    r = c.get("/ask/new", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/ask"
    assert store.chat(db, chat_id=old).status == "closed"  # pyright: ignore[reportOptionalMemberAccess]
    c.get("/ask")
    new = store.open_assistant(db, site_id=1, now=NOW)
    assert new != old and [r for _, r, _ in store.turns(db, chat_id=new)] == ["agent"]


def test_a_chat_with_nothing_asked_or_a_reply_running_is_kept(home):  # noqa: F811
    c, db, _, _ = home
    c.get("/ask")
    c.get("/ask/new")
    assert store.open_assistant(db, site_id=1, now=NOW) == 1  # only the greeting: kept
    c.post("/ask/say", data={"text": "Is the TV on?", "tok": TOK})
    c.get("/ask/new")  # just asked: its reply is about to start
    assert store.open_assistant(db, site_id=1, now=NOW) == 1
    later = NOW + ask.REPLY_DUE + timedelta(seconds=1)
    web.app.dependency_overrides[web.clock] = lambda: later
    chat.RUNS[1] = chat.Run()
    try:
        c.get("/ask/new")
        assert store.open_assistant(db, site_id=1, now=later) == 1  # its reply is running
    finally:
        del chat.RUNS[1]
    c.get("/ask/new")  # no reply came: the question goes under Recent
    assert store.chat(db, chat_id=1).status == "closed"  # pyright: ignore[reportOptionalMemberAccess]


def test_a_fresh_chat_has_starters_and_the_recent_chats(home):  # noqa: F811
    c, db, _, _ = home
    old = asked(c, db, "Which device used most yesterday?")
    page = c.get("/ask/new").text
    assert page.count('class="starter"') == 3 and "What is on now?" in page
    assert "Recent" in page and f'href="/ask/chats/{old}"' in page
    assert "Which device used most yesterday?" in page.split("Recent")[1]
    asked(c, db, "And today?")
    page = c.get("/ask").text
    assert 'class="starter"' not in page and "Recent" not in page  # a chat under way


def test_a_past_chat_reads_back_with_no_message_box(home):  # noqa: F811
    c, db, _, _ = home
    old = asked(c, db, "What is on now?")
    c.get("/ask/new")
    page = c.get(f"/ask/chats/{old}").text
    assert "What is on now?" in page and "An answer." in page
    assert 'hx-post="/ask/say"' not in page and "data-back" in page
    assert c.get(f"/ask/chats/{old + 1}", follow_redirects=False).headers["location"] == "/ask"
    assert c.get("/ask/chats/99").status_code == 404


def test_ask_has_no_start_again_and_back_goes_where_you_came_from(home):  # noqa: F811
    c, _, _, _ = home
    page = c.get("/ask").text
    assert "Start again" not in page and "data-back" in page
    assert c.post("/ask/restart", data={"tok": TOK}).status_code in (404, 405)
    assert "Start again" in c.get("/setup/Plug-1").text  # the setup chat keeps its own


def test_past_chats_skip_open_and_unasked_ones(home):  # noqa: F811
    c, db, _, _ = home
    first = asked(c, db, "One?")
    c.get("/ask/new")
    got = store.past_assistant(db, site_id=1)
    assert [(i, q) for i, _, q in got] == [(first, "One?")]

"""F9: fixes from the phone check after the F1 to F8 deploy. A gear for Settings, an x for
Not now, Continue on a past chat, the question (not the brief) as an Ask run's title, plain
words for one fix, and the layout rules that keep lines from breaking inside words."""

import json
from datetime import timedelta
from pathlib import Path

from tests.test_actions_web import live  # noqa: F401 (the fixture)
from tests.test_app import KEY, NOW, client  # noqa: F401 (the fixtures)
from tests.test_ask_fresh import TOK, asked
from tests.test_plan_web import heading, home, move, page, plan  # noqa: F401 (the fixtures)
from wattsitter import app as web
from wattsitter import store, talk
from wattsitter.web import activity, chat
from wattsitter.web import assistant as ask

CSS = (Path(web.__file__).parent / "web" / "static" / "app.css").read_text()
GEAR = 'd="M12.2 2h-.4'  # the start of the gear's outline
X = 'd="M6 6l12 12M18 6L6 18"'


def test_settings_is_a_gear_in_the_tab_bar_the_top_icons_and_the_devices_row(home):  # noqa: F811
    c, _, _, _ = home
    assert c.get("/setup").text.count(GEAR) == 3  # side tab bar, top gear, Settings row


def test_not_now_is_an_x(home):  # noqa: F811
    c, _, _, _ = home
    p = page(c)
    button = p.split('aria-label="Not now" title="Not now">')[1].split("</button>")[0]
    assert X in button and "circle" not in button  # not the clock any more


def test_one_fix_reads_with_the_fix(live):  # noqa: F811
    c, db, _, _ = live
    heading(db)
    plan(db, move())
    p = page(c)
    assert ">With the fix<" in p and "With all 1" not in p
    assert "With the fix it would be" in p
    assert "with the fix, goal 60" in p


def test_continue_a_past_chat_makes_it_the_open_one(home):  # noqa: F811
    c, db, _, _ = home
    old = asked(c, db, "What is on now?")
    c.get("/ask/new")
    page_ = c.get(f"/ask/chats/{old}").text
    assert f'action="/ask/chats/{old}/continue"' in page_ and "Continue this chat" in page_
    fresh = store.open_assistant(db, site_id=1, now=NOW)
    store.set_draft(db, chat_id=old, draft={"what": "switch off"})  # days old by now
    r = c.post(f"/ask/chats/{old}/continue", data={"tok": TOK}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/ask"
    assert store.open_assistant(db, site_id=1, now=NOW) == old
    assert store.chat(db, chat_id=fresh).status == "closed"  # pyright: ignore[reportOptionalMemberAccess]
    assert store.chat(db, chat_id=old).draft is None  # pyright: ignore[reportOptionalMemberAccess]
    p = c.get("/ask").text
    assert "What is on now?" in p and 'hx-post="/ask/say"' in p and 'class="starter"' not in p


def test_continue_waits_for_a_running_reply_and_checks_its_form(home):  # noqa: F811
    c, db, _, _ = home
    old = asked(c, db, "One?")
    c.get("/ask/new")
    c.get("/ask")
    c.post("/ask/say", data={"text": "Two?", "tok": TOK})  # its reply is about to start
    now = store.open_assistant(db, site_id=1, now=NOW)
    c.post(f"/ask/chats/{old}/continue", data={"tok": TOK})
    assert store.open_assistant(db, site_id=1, now=NOW) == now  # kept: nothing changed
    later = NOW + ask.REPLY_DUE + timedelta(seconds=1)
    web.app.dependency_overrides[web.clock] = lambda: later
    chat.RUNS[now] = chat.Run()
    try:
        c.post(f"/ask/chats/{old}/continue", data={"tok": TOK})
        assert store.open_assistant(db, site_id=1, now=later) == now  # its reply runs
    finally:
        del chat.RUNS[now]
    assert c.post(f"/ask/chats/{old}/continue", data={"tok": "x"}).status_code == 403
    assert c.post("/ask/chats/99/continue", data={"tok": TOK}).status_code == 404


def test_an_ask_runs_title_is_the_question_not_the_brief():
    first = f"<private>Now: Thu 03 Dec 2026 08:56\nGoal: ...</private>{talk.SAYS}Hi, what is on?"
    prompt = json.dumps({"messages": [{"role": "user", "content": first}]})
    assert activity._question(prompt) == "“Hi, what is on?”"  # pyright: ignore[reportPrivateUsage]
    later = {"messages": [{"role": "user", "content": first},
                          {"role": "assistant", "content": "Two."},
                          {"role": "user", "content": "And now?"}]}  # fmt: skip
    assert activity._question(json.dumps(later)) == "“And now?”"  # pyright: ignore[reportPrivateUsage]


def test_the_layout_rules_hold():
    assert ".sch { display: inline-flex" not in CSS  # the Next line wraps between words
    assert ".devlist .more { display: inline-block; white-space: nowrap;" in CSS
    assert "width: auto; height: auto; border-radius: 0; }" in CSS  # "usual" is not a swatch
    assert ".back { align-self: flex-start; display: inline-flex; align-items: center;" in CSS
    assert "footer.msgbar textarea::placeholder { white-space: nowrap;" in CSS
    phone = " ".join(b.split("\n}\n")[0] for b in CSS.split("@media (max-width: 560px) {")[1:])
    assert ".grid4 { grid-template-columns: repeat(2, minmax(0, 1fr)); }" in phone

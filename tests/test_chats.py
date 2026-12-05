"""One chat look for all three chats (UI v2 S5): who answered, what it checked, its run,
typing dots, Why? from Home, and the device an Ask chat is about."""

import json
import re

from tests.test_app import KEY, NOW, events, speaks
from wattsitter import app as web
from wattsitter import notify, store

TOK = notify.token(KEY, "ask")
PLAN = notify.token(KEY, "review", "1")


def use(name, n, **args):
    return {"type": "tool_use", "id": f"t{n}", "name": name, "input": args}


def said(text):
    return [{"type": "text", "text": text}]


def ask(c, *steps, text="What is on?"):
    """One Ask message and its streamed answer, from these model steps."""
    c.get("/ask")
    c.post("/ask/say", data={"text": text, "tok": TOK})
    web.app.dependency_overrides[web.stepper] = lambda: speaks(*steps)
    return events(c.get(f"/ask/reply?tok={TOK}").text)[-1][1]


def flat(html):
    return " ".join(html.split())


def test_an_answer_says_who_checked_what_and_keeps_it_after_a_reload(home):
    c, db, _, _ = home
    done = flat(ask(c, [use("power", 1, device="Desk 2", hours=6),
                        use("power", 2, device="Desk 2", hours=24)],
                    [use("usual", 3, device="Desk 2")], said("Desk 2 is on.")))  # fmt: skip
    assert 'aria-label="Assistant"' in done and "<b>Assistant</b>" in done
    assert "checked 3 things" in done
    assert "its power ×2" in done and "usual week" in done
    assert done.count('href="/activity/runs/ask:1:2"') == 3  # two tool chips and the steps chip
    assert re.search(r"steps · \d+\.\d s", done)
    assert store.chat_log(db, chat_id=1)[-1].steps == ("power", "power", "usual")
    page = flat(c.get("/ask").text)
    assert "checked 3 things" in page and "its power ×2" in page and "Desk 2 is on." in page


def test_one_thing_checked_and_none_checked(home):
    c, _, _, _ = home
    assert "checked 1 thing<" in flat(ask(c, [use("usual", 1, device="Desk 2")], said("Ok.")))
    plain = flat(ask(c, said("Hello."), text="Hi"))
    assert "<b>Assistant</b>" in plain and "checked" not in plain


def test_no_run_links_for_a_run_with_no_calls(home):
    c, db, _, _ = home
    c.get("/ask")
    store.add_turn(db, chat_id=1, site_id=1, role="owner", text="x", now=NOW)
    store.add_turn(db, chat_id=1, site_id=1, role="agent", text="y", now=NOW, steps=("usual",),
                   run_id="ask:1:9")  # fmt: skip
    page = flat(c.get("/ask").text)
    assert "usual week" in page and "/activity/runs/" not in page and "steps ·" not in page


def test_the_planner_joins_ask_only_for_the_plan(home):
    c, _, _, _ = home
    joined = flat(ask(c, [use("month", 1)], said("You are over the goal.")))
    assert "joined to check this week" in joined
    assert 'aria-label="Planner"' in joined and "the month" in joined
    plain = flat(ask(c, [use("usual", 2, device="Desk 2")], said("Normal."), text="And now?"))
    assert "Planner joined" not in plain


def test_each_chat_shows_its_own_agent(home):
    c, _, _, _ = home
    ask_page = flat(c.get("/ask").text)
    assert ask_page.count('aria-label="Assistant"') >= 2  # the header and the greeting
    plan_page = flat(c.get("/plan/talk/1").text)
    assert "<b>Planner</b>" in plan_page and "<b>Assistant</b>" not in plan_page
    teach = flat(c.get("/setup/Plug-1").text)
    assert "<b>Assistant</b>" in teach


def test_the_typing_dots_name_the_agent(home):
    c, _, _, _ = home
    c.get("/ask")
    r = flat(c.post("/ask/say", data={"text": "Hi", "tok": TOK}).text)
    assert 'aria-busy="true"' in r and "Assistant is typing" in r and 'class="dots"' in r
    assert "typing" not in r.split('class="bubble agent ')[1][:12]  # not the shared dot rule
    c.get("/plan/talk/1")
    r = flat(c.post("/plan/talk/1/say", data={"text": "Hi", "tok": PLAN}).text)
    assert "Planner is typing" in r


def test_the_plan_and_teach_chats_keep_their_steps_and_runs(home):
    c, db, _, _ = home
    c.get("/plan/talk/1")
    c.post("/plan/talk/1/say", data={"text": "Why?", "tok": PLAN})
    web.app.dependency_overrides[web.stepper] = lambda: speaks(
        [use("usual", 1, device="Desk 2")], said("Nobody uses it then.")
    )
    done = flat(events(c.get(f"/plan/talk/1/reply?tok={PLAN}").text)[-1][1])
    assert "<b>Planner</b>" in done and "checked 1 thing" in done and "Planner joined" not in done
    (plan_chat,) = [t for t in store.chat_log(db, chat_id=1) if t.role == "agent" and t.run_id]
    assert plan_chat.run_id == "review:1:2"
    tok = notify.token(KEY, "setup", "Plug-1")
    c.post("/setup/Plug-1/say", data={"text": "A desk lamp", "tok": tok})
    web.app.dependency_overrides[web.stepper] = lambda: speaks(
        [use("device", 1, device="Desk 2")], said("Which room?")
    )
    done = flat(events(c.get(f"/setup/Plug-1/reply?tok={tok}").text)[-1][1])
    assert "<b>Assistant</b>" in done and "checked 1 thing" in done and "device info" in done
    assert store.chat_log(db, chat_id=2)[-1].run_id == "setup:2:2"


def why(c, question=1, tok=TOK):
    return c.post(f"/ask/why/{question}", data={"tok": tok}, follow_redirects=False)


def test_why_shows_the_housemates_own_reason_once(home):
    c, db, _, _ = home
    page = c.get("/").text
    assert 'action="/ask/why/1"' in page and f'value="{TOK}"' in page
    r = why(c)
    assert (r.status_code, r.headers["location"]) == (303, "/ask")
    log = store.chat_log(db, chat_id=1)
    assert [t.role for t in log] == ["agent", "owner", "agent"]
    assert log[1].text == "Why did you ask about Desk 2?"
    assert "left on since" in log[2].text and log[2].run_id == "event:1"
    assert store.chat(db, chat_id=1).plug_mac == "AA"  # pyright: ignore[reportOptionalMemberAccess]
    page = flat(c.get("/ask").text)
    assert 'aria-label="Housemate"' in page and "<b>Housemate</b>" in page
    assert "About Desk 2" in page
    why(c)
    assert len(store.chat_log(db, chat_id=1)) == 3  # a second tap writes nothing


def test_why_links_the_housemates_run_when_it_has_one(home):
    c, db, _, _ = home
    store.add_llm_call(db, site_id=1, at=NOW, run_id="event:1", agent="housemate", model="m",
                       prompt_version="v", prompt="{}", output="{}", tokens_in=1,
                       tokens_out=1, usd=0.0, latency_ms=2500)  # fmt: skip
    why(c)
    assert 'href="/activity/runs/event:1"' in c.get("/ask").text


def test_why_needs_the_token_a_known_question_and_no_reply_due(home):
    c, db, _, _ = home
    assert why(c, tok="forged").status_code == 403
    assert why(c, question=99).status_code == 404
    c.get("/ask")
    c.post("/ask/say", data={"text": "Hi", "tok": TOK})
    assert why(c).status_code == 303
    assert [t.role for t in store.chat_log(db, chat_id=1)] == ["agent", "owner"]
    assert store.chat(db, chat_id=1).plug_mac == ""  # pyright: ignore[reportOptionalMemberAccess]


def test_an_ask_chat_about_one_device(home):
    c, db, _, _ = home
    assert 'href="/ask?plug=Plug-1"' in c.get("/devices/Plug-1").text
    page = flat(c.get("/ask?plug=Plug-1").text)
    assert "About Desk 2" in page and 'placeholder="Ask about Desk 2"' in page
    assert 'href="/ask?plug="' in page  # back to any device
    c.post("/ask/say", data={"text": "Is it on?", "tok": TOK})
    seen = []

    def send(*, tier, system, messages, tools, on_text=None):
        seen.append(json.dumps(messages))
        return said("Yes."), "end_turn", 10, 10

    web.app.dependency_overrides[web.stepper] = lambda: send
    c.get(f"/ask/reply?tok={TOK}")
    assert "The owner opened this chat about Desk 2" in seen[0]
    page = flat(c.get("/ask?plug=").text)
    assert "About Desk 2" not in page and 'placeholder="Ask about any device"' in page
    assert store.chat(db, chat_id=1).plug_mac == ""  # pyright: ignore[reportOptionalMemberAccess]
    assert c.get("/ask?plug=Plug-99").status_code == 404


def test_each_message_bar_has_its_hint_the_mic_and_its_own_class(home):
    c, _, _, _ = home
    for url, hint in [("/ask", "Ask about any device"), ("/plan/talk/1", "Ask about the plan"),
                      ("/setup/Plug-1", "Tell it about this device")]:  # fmt: skip
        page = c.get(url).text
        assert f'placeholder="{hint}"' in page and 'id="mic"' in page
        assert '<footer class="msgbar">' in page and 'class="wave"' in page
    css = c.get("/static/app.css").text
    assert "footer.msgbar {" in css and "footer.say" not in css


def test_an_answer_shows_its_bold_and_lists_and_the_owners_text_stays_as_typed(home):
    c, _, _, _ = home
    done = flat(ask(c, said("On now:\n- **Desk 2:** on"), text="List **all**"))
    assert "<p>On now:</p><ul><li><strong>Desk 2:</strong> on</li></ul>" in done
    page = flat(c.get("/ask").text)
    assert '<div class="bubble agent rich" data-say>' in page and "<strong>Desk 2:</strong>" in page
    assert "List **all**" in page  # the owner's own words: never turned into HTML


def test_the_header_links_the_chats_log_once_a_reply_came(home):
    c, _, _, _ = home
    fresh = flat(c.get("/ask").text)
    assert 'id="chat-log" href="/activity/chats/1" aria-label="This chat\'s log" hidden' in fresh
    ask(c, said("Desk 2 is on."))
    page = flat(c.get("/ask").text)
    assert 'id="chat-log" href="/activity/chats/1" aria-label="This chat\'s log">' in page


def test_the_chats_log_lists_each_answer_and_adds_them_up(home):
    c, _, _, _ = home
    ask(c, [use("usual", 1, device="Desk 2")], said("Desk 2 is on."), text="What is on?")
    ask(c, said("Yes."), text="Is that all?")
    page = flat(c.get("/activity/chats/1").text)
    assert "<h1>Chat log</h1>" in page and "What is on?" in page and "Is that all?" in page
    assert (
        'href="/activity/runs/ask%3A1%3A2"' in page and 'href="/activity/runs/ask%3A1%3A4"' in page
    )
    assert '<span class="caption">answers</span><b class="num">2</b>' in page
    assert '<span class="caption">AI calls</span><b class="num">3</b>' in page
    assert 'href="/ask" data-back' in page  # back to the chat


def test_a_chat_with_no_answer_yet_or_another_kind_or_none(home):
    c, db, _, _ = home
    c.get("/ask")
    assert "No answers in this chat yet." in flat(c.get("/activity/chats/1").text)
    assert c.get("/activity/chats/99").status_code == 404
    tok = notify.token(KEY, "setup", "Plug-1")
    c.post("/setup/Plug-1/say", data={"text": "A desk lamp", "tok": tok})
    web.app.dependency_overrides[web.stepper] = lambda: speaks(said("Which room?"))
    events(c.get(f"/setup/Plug-1/reply?tok={tok}").text)
    setup = flat(c.get("/setup/Plug-1").text)
    assert (
        'id="chat-log" href="/activity/chats/2"' in setup
        and "hidden" not in setup.split('id="chat-log"')[1].split(">")[0]
    )
    assert 'href="/setup/Plug-1" data-back' in flat(c.get("/activity/chats/2").text)


def test_a_past_chat_links_its_log_too(home):
    c, _, _, _ = home
    ask(c, said("Desk 2 is on."))
    c.get("/ask/new")
    page = flat(c.get("/ask/chats/1").text)
    assert 'id="chat-log" href="/activity/chats/1" aria-label="This chat\'s log">' in page
    assert 'href="/ask/chats/1" data-back' in flat(c.get("/activity/chats/1").text)


def test_another_sites_chat_has_no_log_here(home):
    c, db, _, _ = home
    store.add_site(db, name="other", tz="UTC")
    other = store.open_assistant(db, site_id=2, now=NOW)
    assert c.get(f"/activity/chats/{other}").status_code == 404


def test_a_plan_talks_log_goes_back_to_the_talk(home):
    c, _, _, _ = home
    c.get("/plan/talk/1")
    c.post("/plan/talk/1/say", data={"text": "Why?", "tok": PLAN})
    web.app.dependency_overrides[web.stepper] = lambda: speaks(said("Nobody uses it then."))
    events(c.get(f"/plan/talk/1/reply?tok={PLAN}").text)
    assert 'id="chat-log" href="/activity/chats/1"' in flat(c.get("/plan/talk/1").text)
    assert 'href="/plan/talk/1" data-back' in flat(c.get("/activity/chats/1").text)

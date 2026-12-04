"""The Plan tab: Do it, Done and Not now on each item, and putting a timer back (5b5)."""

from dataclasses import replace

import pytest

from tests.test_actions_web import live  # noqa: F401 (the fixture)
from tests.test_app import KEY, NOW, client  # noqa: F401 (the fixture)
from wattsitter import app as web
from wattsitter import config, notify, planner, planner_agent, store
from wattsitter import goal as goal_
from wattsitter.config import Goal
from wattsitter.devices.tasmota import TasmotaPlug
from wattsitter.web import plan as plan_web

MOVE = planner.Change("move_timer", slot=2, time="07:30", from_time="06:00")
PAIR = planner.Change("add_pair", off="23:00", on="07:00", days="every_day")


def plan(db, *items, week="2026-11-02"):
    return store.add_plan(db, site_id=1, week=week, summary="Two changes and one for you.",
                          items=list(items), now=NOW)  # fmt: skip


def move(ready=True):
    return ("AA", MOVE.to_json(), "Nobody uses it before 07:30.", "Saves about 0.08 kWh.",
            ready, "On at 06:00, every day", "On at 07:30, every day", 80,
            "Draws about 2 W from 06:00 to 07:30, every day. Not in use then on any of the"
            " last 14 days.")  # fmt: skip


ACTION = ("AA", planner_agent.action_json(planner_agent.ACTION), "It idles at 2 W.",
          "Saves about 0.95 kWh.", True, "", planner_agent.ACTION, 950,
          "Draws about 2 W while idle, about 19 hours a day.")  # fmt: skip
TALK = ("AA", PAIR.to_json(), "It is in use late on 2 days.", "Saves about 0.4 kWh.", False,
        "No timer", "Off at 23:00, on at 07:00, every day", 400,
        "Draws about 9 W from 23:00 to 07:00, every day. In use then on 2 of 14 days.")  # fmt: skip
RATE = 50 / 0.975  # the example tariff's last unit at 150 kWh a month, with the levy


@pytest.fixture
def home(live):  # noqa: F811 (the fixture)
    """Desk 2 with the owner's own timer 2 (on at 06:00), as on the plug and as stored; a
    plan with a ready move, an action and one to talk over."""
    c, db, said, plug = live
    plug.timers[2].update(Enable=1, Time="06:00", Days="1111111", Repeat=1, Action=1)
    store.save_timers(db, site_id=1, mac="AA", now=NOW,
                      timers=TasmotaPlug(plug.ip).timers().timers)  # fmt: skip
    plan(db, move(), ACTION, TALK)
    return c, db, said, plug


def heading(db, *, goal=60.0, kwh=150.0):
    """The month heading to `kwh` (63.6 kg at the example's factor), against a 60 kg goal."""
    cfg = web.app.dependency_overrides[web.settings]()
    web.app.dependency_overrides[web.settings] = lambda: replace(cfg, goal=Goal(goal))
    kept = goal_.Status("2026-11", 70.0, 29.7, kwh, kwh * 0.4242, goal, "off track",
                        NOW.isoformat())  # fmt: skip
    store.set_setting(db, site_id=1, key="goal_status", value=kept.to_json())


def tap(c, item, does, tok=None):
    return c.post(f"/plan/{item}/{does}", data={"tok": tok or notify.token(KEY, "plan", item,
                                                                           does)})  # fmt: skip


def page(c):
    return " ".join(c.get("/plan").text.split())


def test_the_header_names_the_planner_and_when_it_made_the_plan(home):
    c, _, _, _ = home
    p = page(c)
    assert "Planner · Monday 07:00" in p and 'aria-label="Planner"' in p
    assert 'href="/plan" aria-current="page"' in p
    said = '<details class="planner-said"><summary>'  # P1: the Planner's words, folded away
    assert said in p and "What the Planner said</summary><p>Two changes and one for you.</p>" in p
    assert "All 3 in Plan <span" in c.get("/").text  # F11: Home's Next step


def test_each_fix_shows_its_saving_and_the_watts_behind_it(home):
    c, _, _, _ = home
    p = page(c)
    assert '<p class="grp">3 to do</p>' in p
    assert "<b>Saves 0.40 kg</b>" in p and ">0.95 kWh · LKR 49<" in p  # 0.95 x 51.28 = 48.7
    assert "<b>Saves 0.03 kg</b>" in p and ">0.08 kWh · LKR 4<" in p and "−" not in p
    assert "Draws about 2 W while idle, about 19 hours a day." in p
    assert '<span class="to">On at <b class="num">07:30</b></span><span class="was">was 06:00<' in p
    assert "Off at 23:00, on at 07:00, every day" in p
    assert p.index("Saves 0.40 kg") < p.index("Saves 0.17 kg") < p.index("Saves 0.03 kg")


def test_each_fix_says_who_acts_why_and_how_much_of_the_gap_it_closes(home):
    c, db, _, _ = home
    p = page(c)
    assert 'class="fix-tag auto">' in p and ">Wattsitter sets it<" in p
    assert ">You do this<" in p and ">Talk first<" in p
    why = p.split('<details class="why"><summary>Why</summary>')[1].split("</details>")[0]
    assert "Draws about 2 W while idle" in why and "<p>It idles at 2 W.</p>" in why  # folded
    assert "of the gap" not in p  # no goal status: nothing to close
    heading(db)  # 63.6 kg heading to a 60 kg goal: a 3.6 kg gap
    p = page(c)
    assert "Closes 11% of the gap" in p  # 0.40 of 3.6
    assert "Closes 1% of the gap" in p  # 0.03 rounds up to 1%


def test_the_gap_share_words():
    status = goal_.Status("2026-11", 70.0, 29.7, 150.0, 63.6, 60.0, "off track", NOW.isoformat())
    assert plan_web.gap_share(4.0, status) == "Closes the whole gap"
    assert plan_web.gap_share(None, status) == "" and plan_web.gap_share(-1.0, status) == ""
    on_track = replace(status, projected_kg=50.0)
    assert plan_web.gap_share(1.0, on_track) == "" and plan_web.gap_share(1.0, None) == ""
    w = plan_web.worth(-1.0, config.Rates(None, 0.5))
    assert plan_web.saves_words(-1.0, w) == "Costs 0.50 kg"
    assert plan_web.saves_words(None, w) == "" and plan_web.saves_small(None, w) == ""


def test_only_the_buttons_each_fix_allows_all_round_with_icons(home):
    c, _, _, _ = home
    p = page(c)
    assert p.count("<span>Do it</span></button>") == 1
    assert p.count("<span>Done it</span></button>") == 1
    assert p.count("<span>Not now</span></button>") == 3 and p.count("<span>Talk</span></a>") == 2
    assert p.count("<span>Talk it over</span></a>") == 1  # the talk-first card's main button
    assert 'href="/plan/talk/3"' in p and "It would have got in the way on some days." in p
    assert 'href="/plan/talk/all"' in p and "<span>Talk about the plan</span>" in p


def test_the_month_card_adds_up_in_kwh_lkr_and_kg(home):
    c, db, _, _ = home
    heading(db)
    p = page(c)
    assert ">As is<" in p and ">With all 3<" in p and ">You save<" in p
    assert ">150.0 kWh<" in p and ">148.6 kWh<" in p and ">1.43 kWh<" in p
    assert ">LKR 7,692<" in p and ">LKR 7,619<" in p and ">LKR 73<" in p
    assert ">63.6 kg<" in p and ">63.0 kg<" in p and ">0.61 kg<" in p
    assert ">LKR 51/kWh · 0.42 kg CO2e/kWh<" in p and "bars start at" not in p
    assert 'aria-hidden="true"><span></span><span class="caption">50<' in p  # bars start at 50
    assert "goal 60" in p
    assert "heading to 63.6, 63.0 with all 3, goal 60. The scale starts at 50." in p


def test_the_top_is_homes_goal_bar_in_numbers(home):
    """P1: the same bar as Home, with its numbers on it; no sentence and no "by" date."""
    c, db, _, _ = home
    heading(db)
    p = page(c)
    assert '<section class="card summary goal-card">' in p and 'class="goal-bar"' in p
    assert "29.7 of 60.0 kg used, heading to 63.6" in p and ">Off track<" in p
    assert "is heading to" not in p and "When the plan was made" not in p


def test_no_fix_leaves_the_table_without_bars(home):
    """The goal bar already shows As is; bars come back to compare a plan's fixes."""
    c, db, _, _ = home
    heading(db)
    for i in store.plan_items(db, plan_id=1):
        store.decide_item(db, item_id=i.id, status="not_now", now=NOW)
    p = page(c)
    assert ">As is<" in p and 'class="bars"' not in p and "With all" not in p


def test_past_plans_list_the_older_ones_newest_first_and_each_opens(home):
    c, db, _, _ = home
    assert "Past plans" not in page(c)  # one plan: nothing past yet
    plan(db, week="2026-10-19")
    plan(db, move(), week="2026-10-26")
    p = page(c)
    assert p.index("Week of 26 Oct") < p.index("Week of 19 Oct")  # newest first
    assert "1 change · 0 done" in p and "No changes" in p and "Week of 02 Nov" not in p
    old = " ".join(c.get("/plan/past/3").text.split())
    assert "<h1>Week of 26 Oct</h1>" in old and "Two changes and one for you." in old
    assert ">Open<" in old and "Do it" not in old  # to read; buttons live on the newest
    assert c.get("/plan/past/99").status_code == 404


def test_a_past_item_says_what_came_of_it(home):
    c, db, _, _ = home
    first, second, _ = store.plan_items(db, plan_id=1)
    store.decide_item(db, item_id=first.id, status="done", now=NOW)
    store.decide_item(db, item_id=second.id, status="not_now", now=NOW)
    plan(db, week="2026-11-09")  # the third, still open, expires
    old = " ".join(c.get("/plan/past/1").text.split())
    assert f'class="st-done">Done {NOW:%d %b}<' in old and ">Not now<" in old
    assert ">Not answered<" in old and "3 changes · 1 done" in " ".join(c.get("/plan").text.split())
    assert '<b class="num">3</b><span class="caption">changes</span>' in old  # the numbers card
    assert '<b class="num">1</b><span class="caption">done</span>' in old
    assert '<b class="num">0.03 kg</b>' in old and "What the Planner said" in old


def test_the_month_card_caption_has_its_own_class(home):
    """.key is the 10 px legend square on run pages; the caption once took its width."""
    c, db, _, _ = home
    heading(db)
    p = page(c)
    assert 'class="caption month-key"' in p and 'class="caption key"' not in p


def test_the_table_sums_the_fixes_and_prices_every_kwh_the_same():
    rates = config.Rates(RATE, 0.4242)
    t = plan_web.month_table(150.0, [0.08, 0.95, 0.4], rates)
    assert t["save"].kwh == pytest.approx(1.43)
    assert t["with_all"].kwh == pytest.approx(150.0 - 1.43)
    for col in ("as_is", "with_all", "save"):
        assert t[col].lkr == pytest.approx(t[col].kwh * RATE)  # one rate for every kWh
        assert t[col].kg == pytest.approx(t[col].kwh * 0.4242)
    lkr = [t[col].lkr or 0.0 for col in ("as_is", "with_all", "save")]
    assert lkr[1] == pytest.approx(lkr[0] - lkr[2])
    bare = plan_web.month_table(10.0, [1.0], config.Rates(None, None))
    assert (bare["save"].lkr, bare["save"].kg) == (None, None)


def test_the_bars_start_at_a_round_number_under_the_smallest():
    assert plan_web.scale([63.6, 63.0, 60.0]) == (50.0, pytest.approx(50 + 13.6 / 0.9))
    assert plan_web.scale([5.2, 5.0, 5.5])[0] == 4.0  # half steps of 1 for small numbers
    assert plan_web.scale([0.3, 0.2, 0.0])[0] == 0.0
    low, top = plan_web.scale([0.0, 0.0, 0.0])
    assert top > low  # never a scale of no width


def test_no_month_card_without_this_months_status_and_no_cost_without_a_price(home):
    c, db, _, _ = home
    assert ">As is<" not in page(c)
    heading(db)
    cfg = web.app.dependency_overrides[web.settings]()
    web.app.dependency_overrides[web.settings] = lambda: replace(cfg, tariff=None)
    p = page(c)
    assert ">As is<" in p and ">Cost<" not in p and "No price set in config.toml" in p
    assert '<b>Saves 0.40 kg</b><span class="caption">0.95 kWh<' in p  # no price: no LKR
    web.app.dependency_overrides[web.settings] = lambda: replace(cfg, factor=None)
    assert ">As is<" not in page(c)  # a status kept from before [carbon] went: no kg to show


def test_with_all_counts_only_the_fixes_with_a_number(home):
    c, db, _, _ = home
    db.execute("UPDATE plan_items SET wh = NULL WHERE id = 3")
    db.commit()
    heading(db)
    p = page(c)
    assert ">With all 2<" in p and ">1.03 kWh<" in p


def test_a_change_that_costs_shows_its_signs():
    big, small = plan_web.saving_parts(-0.06, config.Rates(RATE, 0.4242))
    assert (big, small) == ("+0.03 kg", "+0.06 kWh · +LKR 3")
    assert plan_web.saving_parts(None, config.Rates(RATE, 0.4242)) == ("", "")


def test_an_older_plan_says_its_date(home):
    c, db, _, _ = home
    db.execute("UPDATE plans SET created = '2026-10-19T01:30:00+00:00'")
    db.commit()
    assert "Planner · 19 Oct 07:00" in page(c)


def test_done_fixes_move_to_earlier_with_kg_and_lkr(home):
    c, _, _, _ = home
    tap(c, 2, "done")
    p = page(c)
    assert '<p class="grp">2 to do</p>' in p and '<p class="grp" id="earlier">Earlier</p>' in p
    earlier = p[p.index('<p class="grp" id="earlier">Earlier</p>') :]
    assert "Done 02 Nov" in earlier and "−0.40 kg" in earlier and "LKR 49" in earlier


def test_do_it_moves_the_timer_and_it_can_be_put_back_once(home):
    c, db, _, plug = home
    r = tap(c, 1, "do")
    assert "Done: Desk 2&#39;s timer 2 now runs at 07:30 (was 06:00)." in r.text
    assert plug.timers[2]["Time"] == "07:30"
    assert store.plan_item(db, site_id=1, item_id=1).status == "done"  # pyright: ignore[reportOptionalMemberAccess]
    p = page(c)
    assert 'aria-label="Undo, until Tue 03 Nov 07:00"' in p and p.count('aria-label="Undo') == 1
    earlier = p[p.index('<p class="grp" id="earlier">Earlier</p>') :]
    assert earlier.count("<b>Desk 2</b>") == 1  # the done fix and its undo are one row
    ((wid, *_),) = store.timer_undoable(db, site_id=1, since=NOW)
    url, tok = f"/plan/undo/{wid}", notify.token(KEY, "plan_undo", wid)
    assert "timers are back as they were" in c.post(url, data={"tok": tok}).text
    assert store.plan_item(db, site_id=1, item_id=1).status == "open"  # pyright: ignore[reportOptionalMemberAccess]
    assert "<span>Do it</span>" in page(c)  # back on the list to do
    assert plug.timers[2]["Time"] == "06:00"
    assert c.post(url, data={"tok": tok}).status_code == 409
    assert c.post(url, data={"tok": "forged"}).status_code == 403
    assert "All 3 in Plan <span" in c.get("/").text


def test_done_and_not_now_close_an_item_and_a_second_tap_changes_nothing(home):
    c, db, _, _ = home
    assert "Marked done." in tap(c, 2, "done").text
    said = tap(c, 3, "not_now").text
    assert "Not now: it will not come back for 14 days. Paused lists it." in said
    assert "Nothing changed: this item is not now already." in tap(c, 3, "do").text
    assert [i.status for i in store.plan_items(db, plan_id=1)] == ["open", "done", "not_now"]
    assert page(c).count("</button>") == 3  # Do it and Not now on the open one; Allow again


@pytest.mark.parametrize(
    ("item", "does", "tok", "code"),
    [(1, "do", "forged", 403), (1, "maybe", None, 403), (9, "do", None, 404),
     (3, "do", None, 409), (2, "do", None, 409), (1, "done", None, 409)],
)  # fmt: skip
def test_each_tap_needs_its_token_a_real_item_and_a_button_it_allows(home, item, does, tok,
                                                                     code):  # fmt: skip
    c, _, _, _ = home
    assert tap(c, item, does, tok).status_code == code


def test_in_shadow_mode_do_it_is_recorded_and_the_item_stays_open(home):
    c, db, _, plug = home
    store.set_shadow(db, site_id=1, on=True, now=NOW)
    assert "Recorded: move Desk 2&#39;s timer 2 to 07:30." in tap(c, 1, "do").text
    assert plug.timers[2]["Time"] == "06:00"
    assert store.plan_item(db, site_id=1, item_id=1).status == "open"  # pyright: ignore[reportOptionalMemberAccess]


def test_a_failed_write_keeps_the_item_open_to_try_again(home):
    c, db, _, plug = home
    plug.offline = True
    web.app.dependency_overrides[web.connect] = lambda: lambda ip: TasmotaPlug(ip, timeout_s=0.3)
    assert "Could not move Desk 2" in tap(c, 1, "do").text
    assert store.plan_item(db, site_id=1, item_id=1).status == "open"  # pyright: ignore[reportOptionalMemberAccess]


def test_a_ready_pair_is_set_in_free_slots(home):
    c, db, _, plug = home
    plan(db, (*TALK[:4], True, *TALK[5:]), week="2026-11-09")  # the older items expire
    assert "now switches off at 23:00, on at 07:00, every day" in tap(c, 4, "do").text
    assert plug.timers[9]["Time"] == "07:00" and plug.timers[10]["Time"] == "23:00"
    said = "Off at 23:00, on at 07:00, every day</span><span>Done 02 Nov</span></span>"
    assert said in page(c)
    assert [i.status for i in store.plan_items(db, plan_id=1)] == ["expired"] * 3


def test_a_change_that_cannot_be_sent_or_a_plug_gone_from_config(home):
    c, db, _, _ = home
    gone = ("AA", planner.Change("remove_timer", slot=2).to_json(), "w", "s", True, "", "", 0,
            "")  # fmt: skip
    plan(db, gone, week="2026-11-09")
    r = tap(c, 4, "do")
    assert (r.status_code, r.json()["detail"]) == (409, "This change cannot be sent from here yet.")
    cfg = web.app.dependency_overrides[web.settings]()
    web.app.dependency_overrides[web.settings] = lambda: replace(cfg, plugs={})
    assert "Not sent: that plug is not in config.toml any more." in tap(c, 4, "do").text
    assert "<span>Do it</span>" not in page(c)  # a change Do it cannot send: no button


def test_a_message_on_the_page_must_come_from_the_hub(home):
    c, _, _, _ = home
    assert "Pay here" not in c.get("/plan?said=Pay%20here&sig=forged").text


def test_a_move_after_the_owner_changed_the_timer_by_hand_is_refused(home):
    c, db, _, plug = home
    plug.timers[2]["Time"] = "06:15"  # by hand, and the daily read stored it
    store.save_timers(db, site_id=1, mac="AA", now=NOW,
                      timers=TasmotaPlug(plug.ip).timers().timers)  # fmt: skip
    gone = ("AA", planner.Change("move_timer", slot=2, time="07:30", from_time="06:00").to_json(),
            "w", "s", True, "", "", 0, "")  # fmt: skip
    plan(db, gone, week="2026-11-09")
    assert "changed since the plan was made" in tap(c, 4, "do").text
    assert plug.timers[2]["Time"] == "06:15"


def test_an_undo_after_a_change_by_hand_puts_nothing_back(home):
    c, db, _, plug = home
    tap(c, 1, "do")
    plug.timers[2]["Time"] = "08:00"  # by hand, after Wattsitter moved it
    ((wid, *_),) = store.timer_undoable(db, site_id=1, since=NOW)
    r = c.post(f"/plan/undo/{wid}", data={"tok": notify.token(KEY, "plan_undo", wid)})
    assert "were changed on the plug since, so nothing was put back" in r.text
    assert plug.timers[2]["Time"] == "08:00"


def test_before_the_first_plan_and_for_an_empty_one(client):  # noqa: F811 (the fixture)
    c, db, _ = client
    p = page(c)
    assert "<b>No plan yet</b>" in p and "The first one comes on Sunday at 18:00" in p
    assert "Talk about the plan" not in p and ">As is<" not in p
    assert "in Plan <span" not in c.get("/").text
    plan(db)
    assert "Nothing to change this week." in page(c)


def test_a_timer_written_without_its_old_timers_cannot_be_put_back(home):
    c, db, _, _ = home
    store.add_audit(db, site_id=1, at=NOW, actor="code", action="write", ref="plug:Plug-1",
                    detail={"does": "move_timer", "slot": "2", "time": "07:30"})  # fmt: skip
    assert 'aria-label="Undo' not in page(c)

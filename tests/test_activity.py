"""The Activity page (Phase 7 S3b-4): what the agents did and what it cost, from the stored
model calls and events. Runs, outages, the summary and a page per run and per outage."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.test_app import NOW, client  # noqa: F401 (a fixture)
from wattsitter import app as web
from wattsitter import store
from wattsitter.watcher import Event
from wattsitter.web import activity

ZONE = ZoneInfo("Asia/Colombo")  # NOW is 07:00 on Mon 2 Nov there; midnight = 18:30 UTC
HAIKU, SONNET = "claude-haiku-5-5", "claude-sonnet-5-5"


def call(db, at, run, *, agent="housemate", model=HAIKU, tin: int | None = 1000,
         tout: int | None = 100, usd: float | None = 0.001, ms=1200,
         output: str | None = '[{"type": "text", "text": "fine"}]', prompt=None):  # fmt: skip
    prompt = prompt or {"system": "You are the housemate.",
                        "messages": [{"role": "user", "content": "Desk 2: left on"}]}  # fmt: skip
    return store.add_llm_call(db, site_id=1, at=at, run_id=run, agent=agent, model=model,
                              prompt_version="v1", prompt=json.dumps(prompt), output=output,
                              tokens_in=tin, tokens_out=tout, usd=usd, latency_ms=ms)  # fmt: skip


def failed(db, at, run, **kw):
    return call(db, at, run, output=None, tin=None, tout=None, usd=None, **kw)


def flat(text):
    return " ".join(text.split())


# The period: Today, Week and Month start at local midnight, not UTC midnight


@pytest.mark.parametrize(("period", "start"), [
    ("today", datetime(2026, 11, 1, 18, 30, tzinfo=UTC)),  # 00:00 Mon 2 Nov in Colombo
    ("week", datetime(2026, 11, 1, 18, 30, tzinfo=UTC)),  # from Monday: NOW is a Monday
    ("month", datetime(2026, 10, 31, 18, 30, tzinfo=UTC)),  # the 1st, like the AI limit
])  # fmt: skip
def test_each_period_starts_at_local_midnight(period, start):
    assert activity.start_of(period, NOW, ZONE) == start


def test_today_crosses_midnight_in_local_time_not_utc(client):  # noqa: F811
    c, db, _ = client
    call(db, datetime(2026, 11, 1, 18, 20, tzinfo=UTC), "late")  # 23:50 Sunday, local
    call(db, datetime(2026, 11, 1, 18, 40, tzinfo=UTC), "early")  # 00:10 Monday; UTC is Sunday
    today = activity.load(db, 1, activity.start_of("today", NOW, ZONE), NOW)
    assert [r.run_id for r in today.runs] == ["early"]
    month = activity.load(db, 1, activity.start_of("month", NOW, ZONE), NOW)
    assert [r.run_id for r in month.runs] == ["early", "late"]  # newest first
    page = flat(c.get("/activity?period=month").text)
    assert page.index(">Today</p>") < page.index(">Yesterday</p>")  # grouped by local day


# Runs: every call with the same run_id is one run


def test_a_run_with_several_calls_is_one_row_with_the_sums(client):  # noqa: F811
    _, db, _ = client
    for i, ms in enumerate((1100, 1300, 1800)):
        call(db, NOW - timedelta(minutes=10 - i), "event:1", tin=2000, tout=100 * (i + 1),
             usd=0.0004, ms=ms)  # fmt: skip
    (run,) = activity.load(db, 1, NOW - timedelta(hours=1), NOW).runs
    assert len(run.calls) == 3 and run.ms == 4200 and run.tokens_in == 6000
    assert run.tokens_out == 600 and run.usd == pytest.approx(0.0012)
    assert run.start == NOW - timedelta(minutes=10) and not run.failed


def test_null_tokens_and_usd_count_as_zero(client):  # noqa: F811
    c, db, _ = client
    call(db, NOW - timedelta(minutes=5), "event:1", tin=None, tout=None, usd=None)
    (run,) = activity.load(db, 1, NOW - timedelta(hours=1), NOW).runs
    assert run.tokens_in == 0 and run.tokens_out == 0 and run.usd == 0
    page = flat(c.get("/activity").text)
    assert "Haiku · no tokens · 1.2 s · $0" in page


def test_no_calls_yet_shows_an_empty_state(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/activity").text)
    assert "<h1>Logs</h1>" in page and "No runs yet." in page  # L1: no subtitle, no hint
    assert "what the AI checked" not in page and "Tap a run" not in page
    assert '<span class="caption">cost</span><b class="num">$0</b>' in page
    assert 'data-stat="runs"><span class="caption">runs</span><b class="num">0</b>' in page
    assert 'data-stat="errors"><span class="caption">errors</span><b class="num">0</b>' in page
    assert 'data-stat="time"><span class="caption">time p50</span><b class="num">none</b>' in page
    assert "By model" not in page and "By agent" not in page


# The numbers


@pytest.mark.parametrize(("values", "p50", "p95"), [
    ([], None, None),
    ([700], 700, 700),
    ([4, 1, 3, 2], 2, 4),  # nearest rank: the 2nd and the 4th of 4
    (list(range(1, 101)), 50, 95),
])  # fmt: skip
def test_p50_and_p95_by_nearest_rank(values, p50, p95):
    assert activity.percentile(values, 50) == p50 and activity.percentile(values, 95) == p95


@pytest.mark.parametrize(("usd", "text"), [
    (0, "$0"), (0.0004, "$0.0004"), (0.001, "$0.001"), (0.016, "$0.016"), (0.31, "$0.31"),
    (3, "$3.00"), (0.01, "$0.01"), (0.00001, "<$0.0001"),
])  # fmt: skip
def test_money_keeps_small_costs_readable(usd, text):
    assert activity.money(usd) == text


@pytest.mark.parametrize(
    ("n", "text"),
    [(0, "no tokens"), (850, "850 tok"), (5900, "5.9 k tok"), (1_420_000, "1.42 M tok")],
)
def test_tokens_read_short(n, text):
    assert activity.tokens(n) == text


@pytest.mark.parametrize(("ms", "text"), [(60, "60 ms"), (4200, "4.2 s"), (22000, "22 s"),
                                          (65000, "1 min 5 s")])  # fmt: skip
def test_time_reads_short(ms, text):
    assert activity.took(ms) == text


@pytest.mark.parametrize(("span", "text"), [(timedelta(minutes=12), "12 min"),
                                            (timedelta(hours=4, minutes=28), "4 h 28 min"),
                                            (timedelta(hours=2), "2 h"),
                                            (timedelta(0), "0 min")])  # fmt: skip
def test_lengths_read_short(span, text):
    assert activity.length(span) == text


@pytest.mark.parametrize(
    ("model", "label"),
    [(HAIKU, "Haiku"), (SONNET, "Sonnet"), ("claude-opus-5-5", "Opus"), ("mini-1", "mini-1")],
)
def test_model_names_read_short(model, label):
    assert activity.short_model(model) == label


def test_the_summary_card(client):  # noqa: F811
    c, db, _ = client
    call(db, NOW - timedelta(minutes=50), "event:1", tin=1850, tout=120, usd=0.0004, ms=1000)
    call(db, NOW - timedelta(minutes=49), "event:1", tin=2000, tout=200, usd=0.0006, ms=3000)
    call(db, NOW - timedelta(minutes=40), "plan:2026-W45", agent="planner", model=SONNET,
         tin=30000, tout=1000, usd=0.016, ms=22000)  # fmt: skip
    failed(db, NOW - timedelta(minutes=30), "ask:1:0", agent="assistant")
    call(db, NOW - timedelta(hours=20), "old", usd=0.2)  # 1 Nov: this month, not today
    page = flat(c.get("/activity").text)
    assert 'data-stat="cost"><span class="caption">cost</span><b class="num">$0.017</b>' in page
    assert ">AI spend in November<" in page and ">$0.22</b>" in page and "$3.00</span>" in page
    assert "of $3.00 this month" not in page  # L3: marks on the bar, no sentence
    assert 'style="width:7%"' in page  # 0.217 of 3.00
    assert '<span class="caption ctop">$0.017</span>' in page  # L3: the top hour, 06:00
    assert ">Mon 2 Nov<" in page  # L2: the dates in words
    assert 'data-stat="runs"><span class="caption">runs</span><b class="num">3</b>' in page
    assert 'data-stat="calls"><span class="caption">AI calls</span><b class="num">4</b>' in page
    assert "33.9 k ↑ · 1.3 k ↓" in page  # flat() reads the no-break spaces as spaces
    assert 'data-stat="time"><span class="caption">time p50</span><b class="num">4 s</b>' in page
    assert ">p95 22 s<" in page
    keys = ("runs", "cost", "calls", "tokens", "errors", "offline", "time")
    order = [page.index(f'data-stat="{k}"') for k in keys]
    assert order == sorted(order)  # L4: the order the owner reads them in
    assert 'data-stat="errors"><span class="caption">errors</span><b class="num">1</b>' in page
    assert 'data-stat="offline"><span class="caption">offline</span><b class="num">0 min' in page
    assert page.count('class="cbar"') == 24  # Today: one bar an hour


def test_the_cost_bars_are_one_a_day_for_week_and_month(client):  # noqa: F811
    c, db, _ = client
    call(db, NOW - timedelta(days=1), "y", usd=0.01)
    assert flat(c.get("/activity?period=week").text).count('class="cbar"') == 1  # Monday
    page = flat(c.get("/activity?period=month").text)
    assert page.count('class="cbar"') == 2  # 1 and 2 Nov so far
    assert 'class="cbar" style="height:100%" title="1 Nov: $0.01"' in page
    assert "1 Nov</span>" in page and "2 Nov</span>" in page


def test_cost_by_model_and_by_agent_with_its_animal(client):  # noqa: F811
    c, db, _ = client
    call(db, NOW - timedelta(minutes=50), "event:1", usd=0.002)
    call(db, NOW - timedelta(minutes=40), "plan:2026-W45", agent="planner", model=SONNET,
         usd=0.006, ms=20000)  # fmt: skip
    call(db, NOW - timedelta(minutes=30), "review:4:0", agent="review", model=SONNET, usd=0.002)
    call(db, NOW - timedelta(minutes=20), "ask:2:0", agent="assistant")
    call(db, NOW - timedelta(minutes=10), "setup:3:0", agent="setup")
    page = flat(c.get("/activity").text)
    models = page[page.index(">By model<") : page.index(">By agent<")]
    assert models.index("Sonnet") < models.index("Haiku")  # the bigger cost first
    assert ">2.2 k tok<" in models and ">3.3 k tok<" in models  # L4: cost and tokens only
    assert "calls" not in models and "Planner" not in models
    agents = page[page.index(">By agent<") : page.index('aria-label="Show"')]
    assert agents.index('aria-label="Planner"') < agents.index('aria-label="Housemate"')
    assert "2 runs · 10.6 s avg" in agents and "$0.008" in agents  # plan + review chat
    assert agents.count('aria-label="Assistant"') == 1  # ask + teach chat: the parrot


# The run list


def test_each_row_has_its_animal_title_line_and_chip(client):  # noqa: F811
    c, db, _ = client
    call(db, NOW - timedelta(minutes=50), "event:1", tin=5000, tout=900, ms=4200)  # Desk 2
    call(db, NOW - timedelta(minutes=40), "plan:2026-W45", agent="planner", model=SONNET,
         tin=30000, tout=1000, usd=0.016, ms=22000)  # fmt: skip
    ask = {"system": "s", "messages": [{"role": "user", "content": "Why is <Desk 2> on?"}]}
    call(db, NOW - timedelta(minutes=30), "ask:1:0", agent="assistant", prompt=ask)
    call(db, NOW - timedelta(minutes=20), "setup:1:0", agent="setup")
    call(db, NOW - timedelta(minutes=10), "review:1:0", agent="review", model=SONNET)
    failed(db, NOW - timedelta(minutes=5), "event:99")  # its event is gone
    page = flat(c.get("/activity").text)
    rows = page[page.index(">Today</p>") :]
    assert '<a class="row run" href="/activity/runs/event%3A1">' in rows
    assert "Desk 2 still on at 02:00" in rows  # the event's start, local time
    assert "Haiku · 5.9 k tok · 4.2 s · $0.001" in rows
    assert 'data-who="housemate"' in rows and "</svg>noted</span>" in rows  # L5: who decided
    assert "Weekly plan" in rows and "</svg>plan</span>" in rows
    assert "“Why is &lt;Desk 2&gt; on?”" in rows and "Teach chat" in rows and "Review chat" in rows
    assert rows.count("</svg>answered</span>") == 3
    assert "Housemate run" in rows and "</svg>failed</span>" in rows
    for animal, n in (("Housemate", 2), ("Planner", 2), ("Assistant", 2)):
        assert rows.count(f'aria-label="{animal}"') == n


def test_the_housemate_chip_says_what_came_of_it(client):  # noqa: F811
    c, db, _ = client
    for i, action in enumerate(("ask", "dropped", "weird")):
        e = Event("left_on", "AA", NOW - timedelta(hours=1), {"minutes": 40, "peak_w": 5.0})
        store.add_event(db, site_id=1, event=e, dedupe=f"x{i}")
        call(db, NOW - timedelta(minutes=30 - i), f"event:{i + 2}")
        store.add_audit(
            db, site_id=1, at=NOW, actor="agent", action=action, ref=f"event:{i + 2}", detail={}
        )
    call(db, NOW - timedelta(minutes=10), "event:9")  # no audit row yet
    page = flat(c.get("/activity").text)
    for chip in ("asked you", "no answer", "weird", "done"):
        assert f'<span class="chip{" warn" if chip == "asked you" else ""}"><svg' in page
        assert f"</svg>{chip}</span>" in page


def test_a_long_question_is_cut(client):  # noqa: F811
    c, db, _ = client
    blocks = [{"type": "text", "text": "x" * 90}]
    call(db, NOW, "ask:1:0", agent="assistant", prompt={"system": "s", "messages": [
        {"role": "user", "content": blocks}]})  # fmt: skip
    call(db, NOW, "ask:1:2", agent="assistant", prompt={"system": "s", "messages": [
        {"role": "user", "content": [{"type": "tool_result", "content": "r"}]}]})  # fmt: skip
    page = flat(c.get("/activity").text)
    assert f"“{'x' * 60}…”" in page and "Question" in page


@pytest.mark.parametrize(("show", "titles"), [
    ("all", {"Desk 2 still on at 02:00", "Weekly plan", "Teach chat"}),
    ("asked", {"Desk 2 still on at 02:00"}),
    ("errors", {"Teach chat"}),
    ("sonnet", {"Weekly plan"}),
    ("gpt", set()),
])  # fmt: skip
def test_filters_keep_only_their_runs(client, show, titles):  # noqa: F811
    c, db, _ = client
    call(db, NOW - timedelta(minutes=50), "event:1")
    store.add_audit(db, site_id=1, at=NOW, actor="agent", action="ask", ref="event:1", detail={})
    call(db, NOW - timedelta(minutes=40), "plan:2026-W45", agent="planner", model=SONNET)
    failed(db, NOW - timedelta(minutes=30), "setup:1:0", agent="setup")
    call(db, NOW - timedelta(minutes=29), "setup:1:0", agent="setup")  # retried: still listed
    page = flat(c.get(f"/activity?show={show}").text)
    shown = {t for t in ("Desk 2 still on at 02:00", "Weekly plan", "Teach chat") if t in page}
    assert shown == titles
    if show != "gpt":
        assert f'href="/activity?period=today&amp;show={show}" aria-current="true"' in page
    assert page.count('class="filter"') == 5  # All, Asked you, Errors, Haiku, Sonnet
    if not titles:
        assert "No runs match." in page


def test_the_list_shows_the_newest_100_runs(client):  # noqa: F811
    c, db, _ = client
    for i in range(102):
        call(db, NOW - timedelta(seconds=i), f"r{i}")
    page = flat(c.get("/activity").text)
    assert page.count('class="row run"') == 100 and "The newest 100 of 102 runs." in page


def test_period_links_keep_the_filter_and_mark_the_current_one(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/activity?period=month&show=errors").text)
    assert 'href="/activity?period=month&amp;show=errors" aria-current="true">This month' in page
    assert 'href="/activity?period=today&amp;show=errors">Today' in page
    assert c.get("/activity?period=year").status_code == 422


# Outages: the hub could not do its work


def test_two_failed_calls_in_a_row_are_an_ai_outage(client):  # noqa: F811
    c, db, _ = client
    t0 = NOW - timedelta(hours=5)
    failed(db, t0 - timedelta(hours=1), "a")  # one alone: a blip, not an outage
    call(db, t0 - timedelta(minutes=50), "b")
    for m in (0, 15, 30):
        failed(db, t0 + timedelta(minutes=m), f"c{m}")
    call(db, t0 + timedelta(hours=4, minutes=28), "d")
    (out,) = activity.load(db, 1, activity.start_of("today", NOW, ZONE), NOW).outages
    back = t0 + timedelta(hours=4, minutes=28)
    assert (out.kind, out.start, out.end, out.failed) == ("ai", t0, back, 3)
    page = flat(c.get("/activity").text)
    assert '<a class="row outage" href="/activity/outages/ai-' in page
    assert "AI offline 02:00 to 06:28" in page and "3 failed calls · 4 h 28 min" in page
    assert '<span class="chip out">outage</span>' in page
    assert 'data-stat="offline"><span class="caption">offline</span><b class="num">4 h 28' in page


def test_an_ai_outage_still_going_runs_to_now(client):  # noqa: F811
    c, db, _ = client
    failed(db, NOW - timedelta(minutes=20), "a")
    failed(db, NOW - timedelta(minutes=10), "b")
    (out,) = activity.load(db, 1, NOW - timedelta(hours=1), NOW).outages
    assert out.end is None
    assert "AI offline since 06:40" in flat(c.get("/activity").text)


def add_readings(cfg_energy, rows):
    con = sqlite3.connect(cfg_energy)
    con.executemany("INSERT INTO readings VALUES (?, ?, ?, ?)", rows)
    con.commit()


def energy_path(c):
    return web.app.dependency_overrides[web.settings]().energy_db


def test_lost_contact_and_logger_stopped_last_until_readings_come_back(client):  # noqa: F811
    c, db, _ = client
    lost, stop = NOW - timedelta(hours=4), NOW - timedelta(hours=2)
    store.add_event(db, site_id=1, event=Event("no_contact", None, lost, {"plugs": 4}), dedupe="n")
    store.add_event(db, site_id=1, event=Event("logger_stopped", None, stop, {"minutes": 20}),
                    dedupe="s")  # fmt: skip
    store.add_event(db, site_id=1, event=Event("offline", "AA", lost, {"plug": "Plug-1"}),
                    dedupe="o")  # one plug: stays on Devices  # fmt: skip
    back = (lost + timedelta(minutes=30)).isoformat()
    add_readings(energy_path(c), [
        ((lost + timedelta(minutes=10)).isoformat(), "Plug-1", None, "timeout"),  # failed read
        (back, "Plug-1", 5.0, None),
    ])  # fmt: skip
    outs = activity.load(db, 1, NOW - timedelta(hours=6), NOW, energy=energy_path(c)).outages
    assert [(o.kind, o.start, o.end) for o in outs] == [
        ("logger_stopped", stop, None),
        ("no_contact", lost, lost + timedelta(minutes=30)),
    ]
    page = flat(c.get("/activity").text)
    assert "Lost contact with the plugs 03:00 to 03:30" in page
    assert "Logger stopped since 05:00" in page
    assert "30 min" in page and page.count('class="row outage"') == 2
    assert 'data-stat="offline"><span class="caption">offline</span><b class="num">2 h 30' in page


def test_offline_time_joins_overlaps_and_clips_to_the_period():
    h = timedelta(hours=1)
    outs = [activity.Outage("ai", "ai-1", NOW - 5 * h, NOW - 3 * h),
            activity.Outage("no_contact", "event-1", NOW - 4 * h, NOW - 2 * h),
            activity.Outage("logger_stopped", "event-2", NOW - 9 * h, NOW - 7 * h)]  # fmt: skip
    assert activity.offline(outs, NOW - 6 * h, NOW) == 3 * h  # 5 h ago to 2 h ago
    assert activity.offline(outs, NOW - 8 * h, NOW) == 4 * h  # 1 h of the old one too
    still = [activity.Outage("ai", "ai-2", NOW - h, None)]
    assert activity.offline(still, NOW - 6 * h, NOW) == h


def test_without_energy_db_hub_outages_run_to_now(client, tmp_path):  # noqa: F811
    _, db, _ = client
    store.add_event(db, site_id=1, event=Event("no_contact", None, NOW, {"plugs": 4}), dedupe="n")
    (out,) = activity.load(db, 1, NOW - timedelta(hours=1), NOW, energy=tmp_path / "no.db").outages
    assert out.end is None


# The run page


def test_the_run_page_shows_each_call(client):  # noqa: F811
    c, db, _ = client
    out = [{"type": "text", "text": "Look at <the> week."},
           {"type": "tool_use", "name": "usual_week", "input": {"plug": "Plug-1"}}]  # fmt: skip
    prompt = {"system": "You are the housemate.", "messages": [
        {"role": "user", "content": "Desk 2: left on since 02:00"},
        {"role": "assistant", "content": [{"type": "text", "text": "hm"}]},
        {"role": "user", "content": [{"type": "tool_result", "content": "18 W"}]}]}  # fmt: skip
    call(db, NOW - timedelta(minutes=5), "event:1", tin=1850, tout=120, usd=0.0004, ms=1100,
         output=json.dumps(out), prompt=prompt)  # fmt: skip
    failed(db, NOW - timedelta(minutes=4), "event:1", ms=30000)
    page = flat(c.get("/activity/runs/event:1").text)
    assert "<title>Desk 2 still on at 02:00 · Wattsitter</title>" in page
    assert (
        '<a class="back" href="/activity" data-back>' in page and 'aria-label="Housemate"' in page
    )
    assert "Housemate · 06:55 · run event:1" in page
    assert '<span class="chip bad">failed</span>' in page
    assert '<span class="chip">claude-haiku-5-5</span>' in page
    assert '<span class="caption">AI calls</span><b class="num">2</b>' in page
    assert '<span class="caption">time</span><b class="num">31.1 s</b>' in page
    assert ">AI step 1</p>" in page and ">AI step 2</p>" in page
    assert (
        'Haiku · <span title="tokens in">1,850 ↑</span> · '
        '<span title="tokens out">120 ↓</span> · 1.1 s · $0.0004'
    ) in page
    assert "Look at &lt;the&gt; week.</pre>" in page  # F10: each part is its own block
    assert '<span class="tb-who">Calls usual_week</span>' in page
    assert '<span class="tb-who">Tool result</span><pre class="code prose">18 W</pre>' in page
    assert "<summary>Whole prompt</summary>" in page and "You are the housemate." in page
    assert "Failed after 30 s. No output." in page


def test_the_run_page_of_a_question_and_its_old_style_prompt(client):  # noqa: F811
    c, db, _ = client
    call(db, NOW, "ask:1:0", agent="assistant", prompt={"system": "s", "messages": []},
         output='[{"type": "thinking", "thinking": "hidden"}]')  # fmt: skip
    page = flat(c.get("/activity/runs/ask:1:0").text)
    assert "Question" in page and 'aria-label="Assistant"' in page
    assert "(nothing new)" in page and "(no text)" in page


def test_an_unknown_run_or_outage_is_not_found(client):  # noqa: F811
    c, _, _ = client
    assert c.get("/activity/runs/nope").status_code == 404
    assert c.get("/activity/outages/ai-1").status_code == 404
    assert c.get("/activity/outages/event-1").status_code == 404  # a left_on, not an outage
    assert c.get("/activity/outages/event-x").status_code == 404
    assert c.get("/activity/outages/x").status_code == 404


# The outage page


def test_the_ai_outage_page(client):  # noqa: F811
    c, db, _ = client
    t0 = NOW - timedelta(hours=5)
    for m in (0, 15):
        failed(db, t0 + timedelta(minutes=m), "event:1")
    call(db, t0 + timedelta(hours=4, minutes=28), "event:1")
    page = flat(c.get("/activity").text)
    href = page.split('<a class="row outage" href="', 1)[1].split('"', 1)[0]
    page = flat(c.get(href).text)
    assert "<h1>AI offline</h1>" in page and 'aria-label="Hub"' in page
    assert "Hub · 02:00 to 06:28 · 4 h 28 min" in page
    assert '<span class="chip out">outage</span>' in page
    assert page.count("AI call failed") == 2 and "Desk 2 still on at 02:00" in page
    assert '<a href="/activity/runs/event%3A1">' in page and "AI back" in page


def test_the_hub_outage_page(client):  # noqa: F811
    c, db, _ = client
    store.add_event(db, site_id=1, event=Event("no_contact", None, NOW - timedelta(hours=1),
                                               {"plugs": 4}), dedupe="n")  # fmt: skip
    page = flat(c.get("/activity/outages/event-2").text)
    assert "<h1>Lost contact with the plugs</h1>" in page and "since 06:00" in page
    assert "Lost contact with all 4 plugs at" in page and "Still going" in page
    store.add_event(db, site_id=1, event=Event("logger_stopped", None, NOW - timedelta(hours=2),
                                               {"minutes": 20}), dedupe="s")  # fmt: skip
    add_readings(energy_path(c), [((NOW - timedelta(minutes=90)).isoformat(), "Plug-1", 5.0, None)])
    page = flat(c.get("/activity/outages/event-3").text)
    assert "<h1>Logger stopped</h1>" in page and "Readings back" in page and "30 min" in page


# From the code review: odd but possible stored data


def test_the_outage_page_lists_only_its_own_failed_calls_within_one_second(client):  # noqa: F811
    c, db, _ = client
    t = NOW - timedelta(hours=1)
    call(db, t + timedelta(milliseconds=200), "setup:1:0", agent="setup")  # worked
    first = failed(db, t + timedelta(milliseconds=800), "setup:1:1", agent="setup")
    failed(db, t + timedelta(milliseconds=900), "setup:1:2", agent="setup")
    call(db, t + timedelta(milliseconds=950), "setup:1:3", agent="setup")
    second = failed(db, t + timedelta(milliseconds=960), "setup:1:4", agent="setup")
    failed(db, t + timedelta(milliseconds=970), "setup:1:5", agent="setup")
    keys = [o.key for o in activity.load(db, 1, NOW - timedelta(hours=2), NOW).outages]
    assert keys == [f"ai-{second}", f"ai-{first}"]  # one second, two outages, two keys
    page = flat(c.get(f"/activity/outages/ai-{first}").text)
    assert page.count("AI call failed") == 2 and "AI back" in page
    assert c.get(f"/activity/outages/ai-{second}").status_code == 200
    assert c.get("/activity/outages/ai-99999").status_code == 404


def test_a_call_with_no_time_counts_as_0_ms(client):  # noqa: F811
    c, db, _ = client
    cid = call(db, NOW - timedelta(minutes=5), "event:1")
    db.execute("UPDATE llm_calls SET latency_ms = NULL WHERE id = ?", (cid,))
    db.commit()
    assert "Haiku · 1.1 k tok · 0 ms · $0.001" in flat(c.get("/activity").text)


def test_odd_prompts_and_outputs_still_show(client):  # noqa: F811
    c, db, _ = client
    cid = call(db, NOW - timedelta(minutes=5), "ask:9:0", agent="assistant",
               output='{"not": "a list"}')  # fmt: skip
    db.execute("UPDATE llm_calls SET prompt = 'not json' WHERE id = ?", (cid,))
    odd = {"system": "s", "messages": ["a string", {"role": "user", "content": [
        {"type": "text"}, "plain", {"type": "image"}, {"type": "tool_use"},
        {"type": "tool_result", "content": [{"type": "text", "text": "r"}]}]}]}  # fmt: skip
    call(db, NOW - timedelta(minutes=4), "ask:9:0", agent="assistant", prompt=odd,
         output='[{"type": "image", "src": "x"}, "y"]')  # fmt: skip
    assert "Question" in c.get("/activity").text
    page = flat(c.get("/activity/runs/ask:9:0").text)
    assert page.count("(nothing new)") == 1 and "not json" in page
    assert '<span class="k">&#34;not&#34;</span>: <span class="s">&#34;a list&#34;</span>' in page
    assert '<span class="s">&#34;plain&#34;</span></pre>' in page  # odd parts show as JSON
    assert '<span class="tb-who">Calls ?</span>' in page and "&#34;r&#34;" in page
    assert '<span class="k">&#34;src&#34;</span>: <span class="s">&#34;x&#34;</span>' in page


def test_a_hub_outage_from_long_ago_still_counts_while_it_goes_on(client):  # noqa: F811
    c, db, _ = client
    old = Event("logger_stopped", None, NOW - timedelta(days=10), {"minutes": 20})
    store.add_event(db, site_id=1, event=old, dedupe="s")
    page = flat(c.get("/activity").text)
    assert "Logger stopped since" in page
    assert 'data-stat="offline"><span class="caption">offline</span><b class="num">7 h' in page


def test_by_agent_counts_a_run_that_began_before_the_period(client):  # noqa: F811
    c, db, _ = client
    call(db, datetime(2026, 11, 1, 18, 29, tzinfo=UTC), "ask:1:0", agent="assistant")  # 23:59
    call(db, datetime(2026, 11, 1, 18, 31, tzinfo=UTC), "ask:1:0", agent="assistant", usd=0.002)
    page = flat(c.get("/activity").text)
    agents = page[page.index(">By agent<") : page.index('aria-label="Show"')]
    assert "1 run · 1.2 s avg" in agents and "$0.002" in agents  # the same as the summary
    assert '<span class="caption">cost</span><b class="num">$0.002</b>' in page
    assert "No runs yet." in page


def test_a_run_that_failed_then_worked_says_so_and_a_slash_in_its_id_links(client):  # noqa: F811
    c, db, _ = client
    failed(db, NOW - timedelta(minutes=3), "eval/x:1", agent="setup")
    call(db, NOW - timedelta(minutes=2), "eval/x:1", agent="setup")
    page = flat(c.get("/activity?show=errors").text)
    assert "· $0.001 · 1 failed" in page and 'href="/activity/runs/eval/x%3A1"' in page
    assert c.get("/activity/runs/eval/x%3A1").status_code == 200
    assert ">Mon 2 Nov<" in c.get("/activity?period=week").text  # Monday: one day so far


def test_a_week_starts_on_monday_and_says_its_dates_in_words():
    thu = datetime(2026, 11, 5, 6, 0, tzinfo=UTC)  # 11:30 Thursday in Colombo
    assert activity.start_of("week", thu, ZONE) == datetime(2026, 11, 1, 18, 30, tzinfo=UTC)
    start = activity.start_of("week", thu, ZONE)
    assert activity.span_words(start, thu, ZONE) == "Mon 2 Nov to Thu 5 Nov"


def test_ignore_reads_ignored(client):  # noqa: F811
    c, db, _ = client
    call(db, NOW - timedelta(minutes=10), "event:5")
    store.add_audit(db, site_id=1, at=NOW, actor="agent", action="ignore", ref="event:5",
                    detail={})  # fmt: skip
    page = flat(c.get("/activity").text)
    assert "</svg>ignored</span>" in page and ">ignore<" not in page

"""The jobs and the owner's push settings (UI v2 S6b): which kinds reach the phone, quiet hours,
the animal and read link on each push, outages as notices, and the end of watch-only mode."""

from dataclasses import replace
from datetime import date, time, timedelta

import pytest

from tests.test_activity import failed
from tests.test_jobs import CFG, MONDAY, app  # noqa: F401 (app is a fixture)
from tests.test_send_pass import HUB, KEY, MORNING, asked, energy_at, noted, phone, send, sender  # noqa: F401
from wattsitter import jobs, notify, prefs, store
from wattsitter.house import Card
from wattsitter.owner import Quiet
from wattsitter.watcher import Event

NOON = MONDAY + timedelta(hours=12)


def phone_of(app, ref):  # noqa: F811
    return app.execute("SELECT phone FROM notices WHERE ref = ?", (ref,)).fetchone()[0]


# questions


def test_a_question_push_carries_the_owl_and_a_read_link(app, tmp_path, phone):  # noqa: F811
    qid = asked(app, "AA", due=NOON)
    (m,) = send(app, energy_at(tmp_path, {}), phone, now=NOON)
    (nid,) = store.notice_ids(app, site_id=1, refs=[f"question:{qid}"])
    assert m.agent == "housemate" and m.click == notify.read_url(HUB, KEY, [nid])
    assert phone_of(app, f"question:{qid}") == "sent"


def test_the_nights_push_reads_all_its_questions(app, tmp_path, phone):  # noqa: F811
    asked(app, "AA")
    asked(app, "BB", n=2)
    (m,) = send(app, energy_at(tmp_path, {"Plug-6": 5.0, "Plug-2": 12.0}), phone)
    ids = store.notice_ids(app, site_id=1, refs=["question:1", "question:2"])
    assert m.click == notify.read_url(HUB, KEY, ids) and m.agent == "housemate"


def test_needs_you_off_keeps_questions_in_the_app_and_never_sent_later(app, tmp_path, phone):  # noqa: F811
    qid = asked(app, "AA", due=NOON)
    prefs.set_push(app, site_id=1, kind="ask", on=False)
    energy = energy_at(tmp_path, {})
    assert send(app, energy, phone, now=NOON) == [] and phone.got == []
    assert phone_of(app, f"question:{qid}") == "app"
    assert store.questions(app, site_id=1)[0].status == "open"  # still answerable in the app
    prefs.set_push(app, site_id=1, kind="ask", on=True)
    assert send(app, energy, phone, now=NOON + timedelta(minutes=5)) == []


def test_owners_quiet_hours_hold_a_small_question_until_they_end(app, tmp_path, phone):  # noqa: F811
    prefs.set_quiet(app, site_id=1, hours=Quiet(time(22, 0), time(6, 30)))
    at = MONDAY + timedelta(hours=22, minutes=15)
    e = Event("left_on", "AA", at - timedelta(hours=1), {"minutes": 60, "peak_w": 5.0})
    store.add_event(app, site_id=1, event=e, dedupe="late")
    d = jobs.Decision("ask", "Still on?", (jobs.owner.Choice("Off", "switch_off_now"),))
    ask = jobs._ask  # pyright: ignore[reportPrivateUsage]
    _, why, qid = ask(app, energy_at(tmp_path, {"Plug-6": 5.0}), CFG, 1, (1, e, "Plug-6", "AA"),
                      jobs.config.device(CFG, "Plug-6"), d, at)  # fmt: skip
    assert why == "reaches you at Tue 06:30" and qid
    q = store.get_question(app, question_id=qid)
    assert q and jobs.owner.held_for_morning(q, tz=CFG.tz, hours=prefs.quiet_hours(app, site_id=1))


# the evening summary


def test_the_summary_carries_the_owl_and_marks_its_notes_sent(app, tmp_path, phone):  # noqa: F811
    prefs.set_push(app, site_id=1, kind="note", on=True)
    noted(app, "Desk 2 ran late.", MONDAY + timedelta(hours=10))
    m = jobs.summary_pass(app, sender(phone), site_id=1, now=MONDAY + timedelta(hours=21))
    (nid,) = store.notice_ids(app, site_id=1, refs=["audit:1"])
    assert m and m.agent == "housemate" and m.click == notify.read_url(HUB, KEY, [nid])
    assert phone_of(app, "audit:1") == "sent"


def test_notes_off_sends_no_summary_and_keeps_them_in_the_app(app, tmp_path, phone):  # noqa: F811
    noted(app, "Desk 2 ran late.", MONDAY + timedelta(hours=10))
    prefs.set_push(app, site_id=1, kind="note", on=False)
    assert jobs.summary_pass(app, sender(phone), site_id=1,
                             now=MONDAY + timedelta(hours=21)) is None  # fmt: skip
    assert phone.got == [] and phone_of(app, "audit:1") == "app"


def test_ntfy_off_keeps_every_kind_in_the_app(app, tmp_path, phone):  # noqa: F811
    prefs.set_ntfy(app, site_id=1, on=False)
    prefs.set_push(app, site_id=1, kind="note", on=True)
    qid = asked(app, "AA", due=NOON)
    assert send(app, energy_at(tmp_path, {}), phone, now=NOON) == []
    assert phone_of(app, f"question:{qid}") == "app"
    nid = notice(app)
    assert nid
    assert jobs.deliver(app, sender(phone), site_id=1, notice_id=nid, kind="alert",
                        message=notify.Message("T", "t"), now=NOON, tz=CFG.tz) is None  # fmt: skip
    noted(app, "Desk 2 ran late.", MONDAY + timedelta(hours=10))
    assert jobs.summary_pass(app, sender(phone), site_id=1,
                             now=MONDAY + timedelta(hours=21)) is None  # fmt: skip
    assert phone.got == []


def test_quiet_hours_off_send_a_night_question_at_once(app, tmp_path, phone):  # noqa: F811
    prefs.set_quiet_on(app, site_id=1, on=False)
    hours = prefs.quiet_hours(app, site_id=1)
    at = MONDAY + timedelta(hours=2)  # in the night hours, a small 5 W draw
    assert jobs.owner.send_at(at, 5.0, night_wake_w=50, hours=hours) == at


# deliver: one notice to the phone, as the owner set it


def notice(app, kind="alert", at=NOON):  # noqa: F811
    return store.add_notice(app, site_id=1, at=at, kind=kind, agent="hub", ref=f"x:{kind}",
                            title="T", text="t", link="/activity")  # fmt: skip


def test_deliver_sends_with_the_read_link_or_keeps_it_in_the_app(app, phone):  # noqa: F811
    nid = notice(app)
    assert nid
    hub = notify.Message("T", "t", agent="hub")
    m = jobs.deliver(app, sender(phone), site_id=1, notice_id=nid, kind="alert", message=hub,
                     now=NOON, tz=CFG.tz)  # fmt: skip
    assert m and phone.got == [m] and not m.quiet
    assert m.click == notify.read_url(HUB, KEY, [nid])
    assert phone_of(app, "x:alert") == "sent"
    prefs.set_push(app, site_id=1, kind="plan", on=False)
    nid = notice(app, "plan")
    assert nid
    assert jobs.deliver(app, sender(phone), site_id=1, notice_id=nid, kind="plan",
                        message=notify.Message("P", "p"), now=NOON, tz=CFG.tz) is None  # fmt: skip
    assert phone_of(app, "x:plan") == "app" and len(phone.got) == 1


def test_in_quiet_hours_a_push_goes_without_sound(app, phone):  # noqa: F811
    nid = notice(app)
    assert nid
    night = MONDAY + timedelta(hours=23, minutes=45)
    m = jobs.deliver(app, sender(phone), site_id=1, notice_id=nid, kind="alert",
                     message=notify.Message("T", "t"), now=night, tz=CFG.tz)  # fmt: skip
    assert m and m.quiet


def test_deliver_lets_a_refusal_through_and_keeps_it_waiting(app, phone):  # noqa: F811
    nid = notice(app)
    assert nid
    phone.down = True
    with pytest.raises(notify.NotSent):
        jobs.deliver(app, sender(phone), site_id=1, notice_id=nid, kind="alert",
                     message=notify.Message("T", "t"), now=NOON, tz=CFG.tz)  # fmt: skip
    assert phone_of(app, "x:alert") == ""


# outages


def test_an_ai_outage_is_one_notice_and_one_push_with_the_tortoise(app, phone):  # noqa: F811
    first = failed(app, NOON - timedelta(minutes=20), "event:1")
    failed(app, NOON - timedelta(minutes=10), "event:2")
    (m,) = jobs.outage_pass(app, sender(phone), site_id=1, now=NOON, tz=CFG.tz)
    assert (m.title, m.agent) == ("AI out of reach", "hub")
    assert m.text == "Since 11:40. Alerts wait, none are lost. Timers still run."
    (n,) = store.notices(app, site_id=1, now=NOON)
    assert (n.kind, n.link, n.phone) == ("alert", f"/activity/outages/ai-{first}", "sent")
    assert jobs.outage_pass(app, sender(phone), site_id=1, now=NOON, tz=CFG.tz) == []  # once


def test_one_failed_call_is_not_an_outage(app, phone):  # noqa: F811
    failed(app, NOON - timedelta(minutes=10), "event:1")
    assert jobs.outage_pass(app, sender(phone), site_id=1, now=NOON, tz=CFG.tz) == []


@pytest.mark.parametrize(("kind", "title"), [("no_contact", "Lost contact with the plugs"),
                                             ("logger_stopped", "The logger stopped")])  # fmt: skip
def test_a_hub_outage_is_a_notice_with_its_page(app, phone, kind, title):  # noqa: F811
    store.add_event(app, site_id=1, event=Event(kind, None, NOON - timedelta(minutes=30), {}),
                    dedupe="out")  # fmt: skip
    eid = app.execute("SELECT MAX(id) FROM events").fetchone()[0]
    (m,) = jobs.outage_pass(app, sender(phone), site_id=1, now=NOON, tz=CFG.tz)
    assert m.title == title and m.text.startswith("Since 11:30.")
    assert store.notices(app, site_id=1, now=NOON)[0].link == f"/activity/outages/event-{eid}"


def test_without_a_phone_outages_are_still_noticed_and_an_old_one_is_not_pushed(app, phone):  # noqa: F811
    store.add_event(app, site_id=1, event=Event("no_contact", None, NOON - timedelta(hours=3), {}),
                    dedupe="out")  # fmt: skip
    assert jobs.outage_pass(app, None, site_id=1, now=NOON, tz=CFG.tz) == []
    assert len(store.notices(app, site_id=1, now=NOON)) == 1
    assert jobs.outage_pass(app, sender(phone), site_id=1, now=NOON, tz=CFG.tz) == []
    assert phone.got == [] and store.notices(app, site_id=1, now=NOON)[0].phone == "app"


def test_a_refused_outage_push_is_logged_and_tried_on_the_next_pass(app, phone):  # noqa: F811
    store.add_event(app, site_id=1, event=Event("no_contact", None, NOON, {}), dedupe="out")
    phone.down = True
    assert jobs.outage_pass(app, sender(phone), site_id=1, now=NOON, tz=CFG.tz) == []
    phone.down = False
    assert len(jobs.outage_pass(app, sender(phone), site_id=1, now=NOON, tz=CFG.tz)) == 1


def test_the_watch_pass_runs_the_outage_pass(app, tmp_path, phone):  # noqa: F811
    store.add_event(app, site_id=1, event=Event("no_contact", None, NOON, {}), dedupe="out")
    sent = jobs.run_due(app, energy_at(tmp_path, {}), replace(CFG, plugs={}), site_id=1,
                        now=NOON, sender=sender(phone))[2]  # fmt: skip
    assert [m.title for m in sent] == ["Lost contact with the plugs"]


# watch-only mode ends on its date


def test_watch_only_ends_on_its_date_with_a_login(app, monkeypatch):  # noqa: F811
    monkeypatch.setenv("WATTSITTER_PASSWORD", "pw")
    store.set_shadow(app, site_id=1, on=True, now=MONDAY)
    prefs.set_shadow_until(app, site_id=1, day=date(2026, 11, 3))
    jobs.shadow_pass(app, site_id=1, now=MONDAY + timedelta(hours=23), tz=CFG.tz)
    assert store.shadow(app, site_id=1)  # not yet
    jobs.shadow_pass(app, site_id=1, now=MONDAY + timedelta(days=1), tz=CFG.tz)
    assert not store.shadow(app, site_id=1) and prefs.shadow_until(app, site_id=1) is None
    (n,) = store.notices(app, site_id=1, now=MONDAY + timedelta(days=1))
    assert n.text == "Watch-only mode ended. A tap on Off now switches a device."
    assert n.link == "/settings" and n.agent == "hub"


def test_watch_only_stays_on_without_a_login_and_says_so(app, monkeypatch):  # noqa: F811
    monkeypatch.delenv("WATTSITTER_PASSWORD", raising=False)
    monkeypatch.delenv("WATTSITTER_TAILSCALE_USER", raising=False)
    store.set_shadow(app, site_id=1, on=True, now=MONDAY)
    prefs.set_shadow_until(app, site_id=1, day=date(2026, 11, 2))
    jobs.shadow_pass(app, site_id=1, now=MONDAY, tz=CFG.tz)
    assert store.shadow(app, site_id=1) and prefs.shadow_until(app, site_id=1) is None
    (n,) = store.notices(app, site_id=1, now=MONDAY)
    assert n.text.startswith("Watch-only mode stays on: no login is set.")


def test_an_end_date_when_the_mode_is_already_off_is_just_cleared(app):  # noqa: F811
    store.set_shadow(app, site_id=1, on=False, now=MONDAY)
    prefs.set_shadow_until(app, site_id=1, day=date(2026, 11, 2))
    jobs.shadow_pass(app, site_id=1, now=MONDAY, tz=CFG.tz)
    assert prefs.shadow_until(app, site_id=1) is None
    assert store.notices(app, site_id=1, now=NOON) == []


def test_no_end_date_changes_nothing(app):  # noqa: F811
    store.set_shadow(app, site_id=1, on=True, now=MONDAY)
    jobs.shadow_pass(app, site_id=1, now=MONDAY + timedelta(days=9), tz=CFG.tz)
    assert store.shadow(app, site_id=1) and store.notices(app, site_id=1, now=NOON) == []


# kept for trace_days


def test_the_daily_prune_drops_old_notices(app):  # noqa: F811
    noted(app, "old", MONDAY - timedelta(days=40))
    jobs.prune_pass(app, CFG, site_id=1, now=MONDAY)
    assert app.execute("SELECT COUNT(*) FROM notices").fetchone()[0] == 0


# from the code review


def test_an_ai_outage_counts_from_the_second_failure_for_the_push(app, phone):  # noqa: F811
    failed(app, NOON - timedelta(hours=3), "event:1")  # calls come only with signals
    failed(app, NOON - timedelta(minutes=5), "event:2")
    (m,) = jobs.outage_pass(app, sender(phone), site_id=1, now=NOON, tz=CFG.tz)
    assert m.text.startswith("Since 09:00.")
    assert store.notices(app, site_id=1, now=NOON)[0].at == NOON - timedelta(minutes=5)


def test_an_ai_outage_older_than_a_day_is_not_noticed_again_after_a_prune(app, phone):  # noqa: F811
    failed(app, NOON - timedelta(days=40), "event:1")
    failed(app, NOON - timedelta(days=40, minutes=-5), "event:2")
    assert jobs.outage_pass(app, sender(phone), site_id=1, now=NOON, tz=CFG.tz) == []
    assert store.notices(app, site_id=1, now=NOON) == []


def test_with_needs_you_off_a_device_off_by_morning_still_closes(app, tmp_path, phone):  # noqa: F811
    asked(app, "AA")
    prefs.set_push(app, site_id=1, kind="ask", on=False)
    assert send(app, energy_at(tmp_path, {"Plug-6": 1.0}), phone) == []
    assert [q.status for q in store.questions(app, site_id=1)] == ["expired"]


def test_a_night_of_many_questions_links_to_the_list(app, tmp_path, phone):  # noqa: F811
    watts = {}
    for n in range(notify.READ_MAX + 1):
        mac = f"M{n}"
        store.plug_seen(app, site_id=1, mac=mac, name=f"P{n}", ip="192.0.2.9", timers_on=True,
                        now=MONDAY)  # fmt: skip
        asked(app, mac, n=n + 10)
        watts[f"P{n}"] = 5.0
    (m,) = send(app, energy_at(tmp_path, watts), phone)
    assert m.click == f"{HUB}/notifications"


# a new plug asks to be set up (UI review D4)


def test_a_new_plug_without_a_card_is_one_hub_notice_that_opens_its_setup(app, phone):  # noqa: F811
    store.plug_seen(app, site_id=1, mac="CC", name="Plug-12", ip="192.0.2.9", timers_on=True,
                    now=NOON - timedelta(minutes=10))  # fmt: skip
    jobs.setup_pass(app, site_id=1, now=NOON)
    jobs.setup_pass(app, site_id=1, now=NOON + timedelta(minutes=15))  # once
    (m,) = jobs.outage_pass(app, sender(phone), site_id=1, now=NOON, tz=CFG.tz)
    assert (m.title, m.agent) == ("New plug: Plug-12", "hub")
    assert m.text == "Tell Wattsitter what it powers, so it can watch it."
    (n,) = store.notices(app, site_id=1, now=NOON)
    assert (n.kind, n.link, n.phone) == ("alert", "/setup/Plug-12", "sent")


def test_an_old_plug_or_one_with_a_card_asks_nothing(app):  # noqa: F811
    store.plug_seen(app, site_id=1, mac="CC", name="Plug-12", ip="192.0.2.9", timers_on=True,
                    now=NOON - timedelta(minutes=10))  # fmt: skip
    store.save_card(app, site_id=1, mac="CC", card=Card("lamp"), now=NOON)
    jobs.setup_pass(app, site_id=1, now=NOON + jobs.NEW_PLUG)  # Plug-6, Plug-2: seen days ago
    assert store.notices(app, site_id=1, now=NOON) == []


def test_the_watch_pass_runs_the_setup_pass(app, tmp_path, phone):  # noqa: F811
    store.plug_seen(app, site_id=1, mac="CC", name="Plug-12", ip="192.0.2.9", timers_on=True,
                    now=NOON)  # fmt: skip
    sent = jobs.run_due(app, energy_at(tmp_path, {}), replace(CFG, plugs={}), site_id=1,
                        now=NOON, sender=sender(phone))[2]  # fmt: skip
    assert [m.title for m in sent] == ["New plug: Plug-12"]

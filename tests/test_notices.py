"""Notices (UI v2 S6b): one row for each thing Wattsitter tells the owner, read state shared by
the app and the phone, the owner's push settings and quiet hours, and the animal on a push."""

import json
import sqlite3
from datetime import UTC, date, datetime, time, timedelta

import pytest

from wattsitter import notify, owner, prefs, store
from wattsitter.config import Owner
from wattsitter.owner import Choice, Decision, Quiet
from wattsitter.watcher import Event

NOW = datetime(2026, 11, 2, 4, 30, tzinfo=UTC)  # 10:00 in Colombo
ASK = Decision("ask", "Desk 2 is still on. Switch it off?",
               (Choice("Off", "switch_off_now"), Choice("It's OK", "save_habit")))  # fmt: skip


@pytest.fixture
def db(tmp_path):
    """app.db with one plug (Desk 2 on Plug-1) and one signal about it."""
    app = store.connect(tmp_path / "app.db")
    store.add_site(app, name="home", tz="Asia/Colombo")
    store.plug_seen(app, site_id=1, mac="AA", name="Plug-1", ip="192.0.2.1", timers_on=True,
                    now=NOW)  # fmt: skip
    store.add_event(app, site_id=1, event=Event("left_on", "AA", NOW - timedelta(hours=1), {}),
                    dedupe="e1")  # fmt: skip
    return app


def ask(db, send_at=NOW, event_id=1) -> int:
    return store.add_question(db, site_id=1, event_id=event_id, mac="AA", decision=ASK,
                              send_at=send_at, now=NOW - timedelta(minutes=5)) or 0  # fmt: skip


def note(db, ref="event:1", actor="agent", at=NOW, text="Desk 2 ran late."):
    return store.add_audit(db, site_id=1, at=at, actor=actor, action="note", ref=ref,
                           detail={"text": text})  # fmt: skip


def rows(db):
    return store.notices(db, site_id=1, now=NOW + timedelta(days=1))


# each question and each note is a notice, written with it


def test_a_question_makes_one_unread_notice_for_the_housemate(db):
    qid = ask(db)
    (n,) = rows(db)
    assert (n.kind, n.agent, n.mac, n.ref, n.text) == ("ask", "housemate", "AA",
                                                       f"question:{qid}", ASK.text)  # fmt: skip
    assert (n.at, n.read, n.phone, n.link) == (NOW, None, "", "/activity/runs/event:1")
    assert store.unread_notices(db, site_id=1, now=NOW) == 1


def test_a_question_not_due_yet_is_not_counted_or_listed(db):
    ask(db, send_at=NOW + timedelta(hours=2))
    assert store.unread_notices(db, site_id=1, now=NOW) == 0
    assert store.notices(db, site_id=1, now=NOW) == []


def test_a_question_taken_by_another_run_makes_no_notice(db):
    ask(db)
    assert ask(db) == 0 and len(rows(db)) == 1  # 0: another run asked first


@pytest.mark.parametrize(
    ("ref", "actor", "agent", "mac", "link"),
    [("event:1", "agent", "housemate", "AA", "/activity/runs/event:1"),
     ("plug:Plug-1", "code", "hub", "AA", "/devices/Plug-1"),
     ("site", "code", "hub", None, "/plan"),
     ("settings", "code", "hub", None, "/settings")],
)  # fmt: skip
def test_a_note_makes_a_notice_with_its_agent_device_and_link(db, ref, actor, agent, mac, link):
    aid = note(db, ref=ref, actor=actor)
    (n,) = rows(db)
    assert (n.kind, n.agent, n.mac, n.link, n.ref) == ("note", agent, mac, link, f"audit:{aid}")
    assert (n.title, n.text, n.at) == ("", "Desk 2 ran late.", NOW)


def test_other_audit_rows_make_no_notice(db):
    store.add_audit(db, site_id=1, at=NOW, actor="code", action="write", ref="plug:Plug-1",
                    detail={"on": "off"})  # fmt: skip
    assert rows(db) == []


def test_a_notice_is_kept_once_per_ref(db):
    first = store.add_notice(db, site_id=1, at=NOW, kind="plan", agent="planner",
                             ref="plan:2026-11-02", title="This week's plan: 3 changes",
                             text="A quiet week.", link="/plan")  # fmt: skip
    again = store.add_notice(db, site_id=1, at=NOW, kind="plan", agent="planner",
                             ref="plan:2026-11-02", text="Again")  # fmt: skip
    assert first and again is None and [n.text for n in rows(db)] == ["A quiet week."]


def test_the_list_is_newest_first_and_can_keep_one_kind(db):
    ask(db, send_at=NOW - timedelta(hours=1))
    note(db)
    assert [n.kind for n in rows(db)] == ["note", "ask"]
    assert [n.kind for n in store.notices(db, site_id=1, now=NOW, kind="ask")] == ["ask"]


# read: by the owner, or because the question no longer needs an answer


def test_answering_a_question_reads_its_notice(db):
    qid = ask(db)
    assert store.answer_question(db, question_id=qid, answer=1, now=NOW)
    assert rows(db)[0].read == NOW and store.unread_notices(db, site_id=1, now=NOW) == 0


def test_an_expired_or_closed_question_is_read(db):
    store.add_event(db, site_id=1, event=Event("left_on", "AA", NOW, {}), dedupe="e2")
    ask(db, send_at=NOW - timedelta(hours=13))
    ask(db, event_id=2)
    store.expire_questions(db, site_id=1, before=NOW - timedelta(hours=12))
    store.close_question(db, question_id=2)
    assert store.unread_notices(db, site_id=1, now=NOW) == 0


def test_remind_later_moves_the_notice_and_makes_it_unread_again(db):
    qid = ask(db)
    store.read_notices(db, site_id=1, now=NOW)
    store.ask_again(db, question_id=qid, at=NOW + timedelta(hours=2))
    assert store.unread_notices(db, site_id=1, now=NOW) == 0  # not due yet
    later = NOW + timedelta(hours=2)
    assert store.unread_notices(db, site_id=1, now=later) == 1
    assert store.notices(db, site_id=1, now=later)[0].at == later


def test_mark_read_takes_some_or_all_due_notices(db):
    ask(db)
    note(db)
    ids = [n.id for n in rows(db)]
    assert store.read_notices(db, site_id=1, now=NOW, ids=ids[:1]) == 1
    assert store.unread_notices(db, site_id=1, now=NOW) == 1
    assert store.read_notices(db, site_id=1, now=NOW) == 1  # the rest
    assert store.read_notices(db, site_id=1, now=NOW) == 0  # read stays as it was
    assert store.read_notices(db, site_id=2, now=NOW, ids=ids) == 0  # another site: nothing
    assert store.read_notices(db, site_id=1, now=NOW, ids=[]) == 0


def test_phone_state_and_notices_waiting_for_it(db):
    ask(db)
    note(db)
    ask_n, note_n = sorted(rows(db), key=lambda n: n.kind)
    assert [n.ref for n in store.pending_notices(db, site_id=1, kinds=("note",))] == [note_n.ref]
    store.set_phone(db, ids=[note_n.id], phone="sent")
    assert store.pending_notices(db, site_id=1, kinds=("note",)) == []
    assert store.notice_ids(db, site_id=1, refs=[ask_n.ref, "question:99"]) == [ask_n.id]


def test_old_notices_go(db):
    note(db, at=NOW - timedelta(days=31))
    note(db)
    assert store.prune_notices(db, site_id=1, before=NOW - timedelta(days=30)) == 1
    assert len(rows(db)) == 1


# an older app.db


def test_schema_19_opens_as_20_with_open_questions_and_the_days_notes_copied_in(tmp_path):
    path = tmp_path / "app.db"
    db = store.connect(path)
    store.add_site(db, name="home", tz="Asia/Colombo")
    store.plug_seen(db, site_id=1, mac="AA", name="Plug-1", ip="192.0.2.1", timers_on=True,
                    now=NOW)  # fmt: skip
    for n in range(3):
        store.add_event(db, site_id=1, event=Event("left_on", "AA", NOW, {}), dedupe=f"e{n}")
    now = datetime.now(UTC)
    seen = now - timedelta(hours=3)
    ask(db, send_at=now, event_id=1)
    ask(db, send_at=now, event_id=2)
    store.close_question(db, question_id=2)
    note(db, at=now - timedelta(hours=5), text="seen")
    note(db, at=now - timedelta(hours=1), text="new")
    note(db, at=now - timedelta(days=2), text="old")
    store.set_setting(db, site_id=1, key="notifications_seen", value=seen.isoformat())
    db.execute("DROP TABLE notices")
    db.execute("PRAGMA user_version = 19")
    db.commit()
    db.close()
    db = store.connect(path)
    assert db.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION
    found = {n.text: n for n in store.notices(db, site_id=1, now=now)}
    assert set(found) == {ASK.text, "seen", "new"}  # an answered question and old notes stay out
    assert found["seen"].read == seen and found["new"].read is None
    assert store.unread_notices(db, site_id=1, now=now) == 2
    db.close()
    assert store.connect(path).execute("SELECT COUNT(*) FROM notices").fetchone()[0] == 3


def test_a_copy_that_failed_is_tried_again_on_the_next_open(tmp_path):
    path = tmp_path / "app.db"
    db = store.connect(path)
    store.add_site(db, name="home", tz="Asia/Colombo")
    store.plug_seen(db, site_id=1, mac="AA", name="Plug-1", ip="192.0.2.1", timers_on=True,
                    now=NOW)  # fmt: skip
    store.add_event(db, site_id=1, event=Event("left_on", "AA", NOW, {}), dedupe="e")
    ask(db, send_at=datetime.now(UTC))
    db.execute("DELETE FROM notices")
    db.execute("PRAGMA user_version = 19")  # as if the copy stopped half way
    db.commit()
    db.close()
    assert store.connect(path).execute("SELECT COUNT(*) FROM notices").fetchone()[0] == 1


def test_a_new_app_db_starts_with_no_notices(tmp_path):
    db = store.connect(tmp_path / "app.db")
    assert db.execute("SELECT COUNT(*) FROM notices").fetchone()[0] == 0


# quiet hours: the night rule's window, set by the owner


@pytest.mark.parametrize(
    ("hours", "at", "inside"),
    [(owner.NIGHT, time(23, 29), False), (owner.NIGHT, time(23, 30), True),
     (owner.NIGHT, time(6, 59), True), (owner.NIGHT, time(7, 0), False),
     (Quiet(time(13, 0), time(15, 0)), time(14, 0), True),
     (Quiet(time(13, 0), time(15, 0)), time(15, 0), False),
     (Quiet(time(13, 0), time(15, 0)), time(12, 0), False)],
)  # fmt: skip
def test_quiet_hours_hold_from_start_to_end(hours, at, inside):
    assert hours.holds(at) is inside


def test_a_small_night_question_waits_for_the_end_of_the_owners_quiet_hours():
    hours = Quiet(time(22, 0), time(6, 30))
    late = datetime(2026, 11, 2, 22, 15)
    assert owner.send_at(late, 5.0, night_wake_w=20, hours=hours) == datetime(2026, 11, 3, 6, 30)
    assert owner.send_at(late, 50.0, night_wake_w=20, hours=hours) == late  # worth waking for
    early = datetime(2026, 11, 3, 5, 0)
    assert owner.send_at(early, 5.0, night_wake_w=20, hours=hours) == datetime(2026, 11, 3, 6, 30)
    assert owner.send_at(late, 5.0, night_wake_w=20) == late  # 22:15 is not night by default


def test_held_for_morning_knows_the_owners_end():
    q = owner.Question(1, 1, "AA", ASK, "open", datetime(2026, 11, 3, 1, 0, tzinfo=UTC))  # 06:30
    hours = Quiet(time(22, 0), time(6, 30))
    assert owner.held_for_morning(q, tz="Asia/Colombo", hours=hours)
    assert not owner.held_for_morning(q, tz="Asia/Colombo")


def test_quiet_hours_read_and_written_as_words():
    assert Quiet.parse("22:00-06:30") == Quiet(time(22, 0), time(6, 30))
    assert str(Quiet(time(22, 0), time(6, 30))) == "22:00-06:30"
    for bad in ("", "22:00", "25:00-06:00", "06:00-06:00", "6-7"):
        with pytest.raises(ValueError, match="quiet hours"):
            Quiet.parse(bad)


# the owner's settings kept in app.db


def test_settings_have_defaults_that_change_nothing(db):
    assert prefs.quiet_hours(db, site_id=1) == owner.NIGHT
    assert prefs.ntfy(db, site_id=1)
    assert prefs.pushes(db, site_id=1) == {
        "ask": True,
        "alert": True,
        "plan": True,
        "note": False,
    }  # notes stay in the app until on
    assert prefs.shadow_until(db, site_id=1) is None
    assert prefs.goal_kg(db, site_id=1) is None


def test_settings_are_saved_and_read_back(db):
    prefs.set_quiet(db, site_id=1, hours=Quiet(time(22, 0), time(6, 0)))
    prefs.set_push(db, site_id=1, kind="note", on=True)
    prefs.set_shadow_until(db, site_id=1, day=date(2026, 12, 7))
    prefs.set_goal_kg(db, site_id=1, kg=58.0)
    assert prefs.quiet_hours(db, site_id=1) == Quiet(time(22, 0), time(6, 0))
    assert prefs.pushes(db, site_id=1)["note"] is True
    assert prefs.shadow_until(db, site_id=1) == date(2026, 12, 7)
    assert prefs.goal_kg(db, site_id=1) == 58.0
    prefs.set_shadow_until(db, site_id=1, day=None)
    assert prefs.shadow_until(db, site_id=1) is None


def test_a_plan_has_its_own_switch_and_a_bad_kind_is_refused(db):
    prefs.set_push(db, site_id=1, kind="alert", on=False)
    assert prefs.push_on(db, site_id=1, kind="plan")
    assert not prefs.push_on(db, site_id=1, kind="alert")
    with pytest.raises(ValueError, match="push kind"):
        prefs.set_push(db, site_id=1, kind="all", on=True)


def test_a_broken_stored_value_falls_back_to_the_default(db):
    for key in ("quiet", "shadow_until", "goal_kg"):
        store.set_setting(db, site_id=1, key=key, value="junk")
    assert prefs.quiet_hours(db, site_id=1) == owner.NIGHT
    assert prefs.shadow_until(db, site_id=1) is None and prefs.goal_kg(db, site_id=1) is None


# the push: its animal and a read link


HUB, KEY = "https://hub.example", "s3cret"


def test_the_read_link_is_signed_for_its_notices():
    url = notify.read_url(HUB, KEY, [3, 4])
    assert url == f"{HUB}/n/3,4/{notify.token(KEY, 'read', '3,4')}"


def test_each_message_names_its_agent():
    q = owner.Question(1, 1, "AA", ASK, "open", NOW)
    assert notify.single(q, "Desk 2", hub=HUB, secret=KEY).agent == "housemate"
    assert notify.night([(q, "Desk 2", 5.0)], day=date(2026, 11, 2), hub=HUB,
                        secret=KEY).agent == "housemate"  # fmt: skip
    assert notify.summary(["a"]).agent == "housemate"
    assert notify.ping(hub=HUB, secret=KEY, at="10:00").agent == "hub"


def test_a_messages_read_link_is_its_click_and_the_nights_open_button():
    q = owner.Question(1, 1, "AA", ASK, "open", NOW)
    link = notify.read_url(HUB, KEY, [7])
    assert notify.single(q, "Desk 2", hub=HUB, secret=KEY, click=link).click == link
    m = notify.night([(q, "Desk 2", 5.0)], day=date(2026, 11, 2), hub=HUB, secret=KEY, click=link)
    assert m.click == link and m.buttons[-1] == notify.Button("Open", link, post=False)
    plain = notify.night([(q, "Desk 2", 5.0)], day=date(2026, 11, 2), hub=HUB, secret=KEY)
    assert plain.buttons[-1] == notify.Button("Open", f"{HUB}/notifications", post=False)


def test_the_icon_is_the_agents_png_on_the_hub_only_when_it_is_there(tmp_path, monkeypatch):
    hub = Owner("http://100.64.0.1")
    assert notify.icon_url(hub, "planner") == "http://100.64.0.1:8765/static/agents/planner.png"
    assert notify.icon_url(hub, "") is None
    monkeypatch.setattr(notify, "ICONS", tmp_path)
    assert notify.icon_url(hub, "planner") is None


@pytest.mark.parametrize("agent", ["housemate", "planner", "assistant", "hub"])
def test_every_animal_is_a_192_px_png(agent):
    data = (notify.ICONS / f"{agent}.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = int.from_bytes(data[16:20]), int.from_bytes(data[20:24])
    assert (width, height) == (192, 192)


def test_ntfy_sends_the_icon_and_the_click_and_goes_without_a_missing_icon(monkeypatch, tmp_path):
    sent = []

    class Done:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return b"{}"

    def urlopen(req, timeout):  # noqa: ARG001
        sent.append(json.loads(req.data))
        return Done()

    monkeypatch.setattr(notify.urllib.request, "urlopen", urlopen)
    publish = notify.ntfy(Owner("http://100.64.0.1", "t"), KEY, phone=lambda: "android")
    publish(notify.Message("Plan", "3 fixes", agent="planner", click="http://100.64.0.1/n/1/x"))
    assert sent[0]["icon"] == "http://100.64.0.1:8765/static/agents/planner.png"
    assert sent[0]["click"] == "http://100.64.0.1/n/1/x"
    monkeypatch.setattr(notify, "ICONS", tmp_path)  # the PNG cannot be served
    publish(notify.Message("Plan", "3 fixes", agent="planner"))
    assert "icon" not in sent[1] and "click" not in sent[1]


def test_on_an_iphone_the_animal_is_an_emoji_and_on_android_the_picture(monkeypatch):
    """ntfy's iPhone app ignores "icon", so an iPhone gets the animal as an emoji at the
    start of the title. Android shows the picture, so it gets no emoji: never both."""
    sent = []

    class Done:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return b"{}"

    def urlopen(req, timeout):  # noqa: ARG001
        sent.append(json.loads(req.data))
        return Done()

    monkeypatch.setattr(notify.urllib.request, "urlopen", urlopen)
    owner = Owner("http://100.64.0.1", "t")
    phone = ["iphone"]
    publish = notify.ntfy(owner, KEY, phone=lambda: phone[0])
    for agent, emoji in (("housemate", "🦉"), ("planner", "🐿️"), ("assistant", "🦜"),
                         ("hub", "🐢")):  # fmt: skip
        publish(notify.Message("Desk 2", "Off?", agent=agent))
        assert sent[-1]["title"] == f"{emoji} Desk 2" and "icon" not in sent[-1]
    publish(notify.Message("Desk 2", "Off?"))  # no agent: no emoji
    assert sent[-1]["title"] == "Desk 2"
    phone[0] = "android"
    publish(notify.Message("Desk 2", "Off?", agent="housemate"))
    assert sent[-1]["title"] == "Desk 2" and sent[-1]["icon"].endswith("/housemate.png")


def test_the_phone_type_is_kept_and_starts_as_iphone(db):
    assert prefs.phone(db, site_id=1) == "iphone"
    prefs.set_phone(db, site_id=1, kind="android")
    assert prefs.phone(db, site_id=1) == "android"
    store.set_setting(db, site_id=1, key="phone", value="nokia")  # an old or broken value
    assert prefs.phone(db, site_id=1) == "iphone"


def test_store_keeps_dates_in_utc(db):
    ask(db)
    (at,) = db.execute("SELECT at FROM notices").fetchone()
    assert at == NOW.isoformat() and isinstance(db, sqlite3.Connection)

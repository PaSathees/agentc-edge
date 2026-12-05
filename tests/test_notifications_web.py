"""The Notifications page (UI v2 S6b): Today and Earlier, the unread dot, the animal on each
row, answer buttons in the list, filters, Mark all read, and the read link a phone push opens."""

import re
from dataclasses import replace
from datetime import timedelta

import pytest

from tests.test_app import KEY, NOW, client  # noqa: F401 (a fixture)
from wattsitter import app as web
from wattsitter import notify, prefs, store
from wattsitter.config import Owner
from wattsitter.watcher import Event


def flat(text):
    return " ".join(text.split())


def rows(page):
    """Each notice row of the page, as text."""
    return re.findall(r'<div class="notice[^"]*".*?</div><!--/notice-->', page)


def plan_and_outage(db):
    store.add_notice(db, site_id=1, at=NOW - timedelta(days=2), kind="plan", agent="planner",
                     ref="plan:2026-11-02", title="This week's plan: 3 changes",
                     text="Could save 5.7 kWh.", link="/plan")  # fmt: skip
    store.add_notice(db, site_id=1, at=NOW - timedelta(minutes=30), kind="alert", agent="hub",
                     ref="outage:ai-7", title="AI out of reach", text="Since 06:30.",
                     link="/activity/outages/ai-7")  # fmt: skip


def with_phone():
    cfg = web.app.dependency_overrides[web.settings]()
    web.app.dependency_overrides[web.settings] = lambda: replace(cfg, owner=Owner("http://h"))


def test_today_and_earlier_newest_first_with_the_new_count(client):  # noqa: F811
    c, db, _ = client
    plan_and_outage(db)
    page = flat(c.get("/notifications").text)
    assert "<title>Notifications · Wattsitter</title>" in page
    assert '<p class="grp">Today · 3 new</p>' in page and '<p class="grp">Earlier</p>' in page
    found = rows(page)
    marks = [("AI out of reach" in r, "Desk 2" in r, "Desk 1 ran" in r, "plan" in r) for r in found]
    assert marks == [(False, True, False, False), (True, False, False, False),
                     (False, True, True, False), (False, False, False, True)]  # fmt: skip
    assert "Sat 07:00" in found[3]  # an earlier day says which day


def test_each_row_has_its_dot_animal_link_and_where_it_went(client):  # noqa: F811
    c, db, _ = client
    with_phone()
    prefs.set_push(db, site_id=1, kind="note", on=True)  # notes stay in the app until on
    plan_and_outage(db)
    store.set_phone(db, ids=store.notice_ids(db, site_id=1, refs=["outage:ai-7"]), phone="sent")
    plan_id = store.notice_ids(db, site_id=1, refs=["plan:2026-11-02"])
    store.read_notices(db, site_id=1, now=NOW, ids=plan_id)
    question, outage, note, plan = rows(flat(c.get("/notifications").text))
    assert 'class="dot" aria-label="Unread"' in outage and 'aria-label="Hub"' in outage
    assert "sent to phone" in outage and "Since 06:30." in outage
    nid = store.notice_ids(db, site_id=1, refs=["outage:ai-7"])[0]
    assert f'href="/n/{nid}/{notify.token(KEY, "read", str(nid))}"' in outage
    assert 'aria-label="Housemate"' in question and "Desk 2 is still on. Switch it off?" in question
    assert 'class="agent-badge"' in question  # the device icon, the animal as its badge
    assert "phone at 21:00" in note  # a note waits for the evening summary
    assert 'aria-label="Planner"' in plan and 'class="dot"' not in plan and "in app only" in plan
    assert "Desk 1 ran &lt;late&gt;." in note  # escaped


def test_an_open_question_has_its_choices_as_buttons_in_the_list(client):  # noqa: F811
    c, _, _ = client
    question, _ = rows(flat(c.get("/notifications").text))
    assert f'action="/answer/1/1/{notify.token(KEY, 1, 1)}"' in question
    assert ">Switch off</span></button>" in question and ">Normal</span></button>" in question


def test_an_answered_question_says_what_was_picked(client):  # noqa: F811
    c, _, _ = client
    c.post(f"/answer/1/2/{notify.token(KEY, 1, 2)}")
    question = next(r for r in rows(flat(c.get("/notifications").text)) if "Desk 2 is" in r)
    assert "You picked Normal." in question and "<button" not in question
    assert 'class="dot"' not in question  # an answer reads it


ALL = ["Desk 2 is", "AI out of", "Desk 1 ran", "This week"]


@pytest.mark.parametrize(("show", "has"), [("ask", ["Desk 2 is"]), ("alert", ["AI out of"]),
                                           ("plan", ["This week"]), ("all", ALL)])  # fmt: skip
def test_each_filter_keeps_only_its_kind(client, show, has):  # noqa: F811
    c, db, _ = client
    plan_and_outage(db)
    page = flat(c.get(f"/notifications?show={show}").text)
    assert [next(h for h in ALL if h in r) for r in rows(page)] == has
    assert f'href="/notifications?show={show}" aria-current="true"' in page


def test_an_unknown_filter_is_all_and_an_empty_one_says_so(client):  # noqa: F811
    c, _, _ = client
    assert len(rows(flat(c.get("/notifications?show=junk").text))) == 2
    assert "Nothing here yet." in c.get("/notifications?show=plan").text


def test_opening_the_list_reads_nothing_and_the_bell_matches_the_dots(client):  # noqa: F811
    c, db, _ = client
    plan_and_outage(db)
    page = flat(c.get("/notifications").text)
    assert page.count('class="dot" aria-label="Unread"') == 4
    assert 'aria-label="Notifications, 4 unread"' in page
    assert 'aria-label="Notifications, 4 unread"' in c.get("/").text


def test_mark_all_read_needs_its_token(client):  # noqa: F811
    c, db, _ = client
    assert c.post("/notifications/read", data={"tok": "bad"}).status_code == 403
    r = c.post("/notifications/read", data={"tok": notify.token(KEY, "notices")},
               follow_redirects=False)  # fmt: skip
    assert (r.status_code, r.headers["location"]) == (303, "/notifications")
    assert store.unread_notices(db, site_id=1, now=NOW) == 0
    page = flat(c.get("/notifications").text)
    assert 'class="dot"' not in page and 'aria-label="Notifications"' in page
    assert "Mark all read" not in page  # nothing left to read


def test_the_read_link_marks_read_and_opens_the_item(client):  # noqa: F811
    c, db, _ = client
    plan_and_outage(db)
    (nid,) = store.notice_ids(db, site_id=1, refs=["outage:ai-7"])
    r = c.get(f"/n/{nid}/{notify.token(KEY, 'read', str(nid))}", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/activity/outages/ai-7")
    assert store.unread_notices(db, site_id=1, now=NOW) == 3


def test_a_question_or_several_open_the_list(client):  # noqa: F811
    c, db, _ = client
    ids = ",".join(str(n.id) for n in store.notices(db, site_id=1, now=NOW))
    r = c.get(f"/n/{ids}/{notify.token(KEY, 'read', ids)}", follow_redirects=False)
    assert r.headers["location"] == "/notifications"
    assert store.unread_notices(db, site_id=1, now=NOW) == 0
    (q,) = store.notice_ids(db, site_id=1, refs=["question:1"])
    r = c.get(f"/n/{q}/{notify.token(KEY, 'read', str(q))}", follow_redirects=False)
    assert r.headers["location"] == "/notifications"


@pytest.mark.parametrize("path", ["/n/1/bad", "/n/1,x/{tok}", "/n/99/{tok}"])
def test_a_wrong_or_unknown_read_link_is_refused(client, path):  # noqa: F811
    c, db, _ = client
    ids = path.split("/")[2]
    path = path.format(tok=notify.token(KEY, "read", ids))
    assert c.get(path, follow_redirects=False).status_code in (403, 404)
    assert store.unread_notices(db, site_id=1, now=NOW) == 2


def test_the_read_link_needs_no_login(client, monkeypatch):  # noqa: F811
    c, db, _ = client
    monkeypatch.setenv("WATTSITTER_PASSWORD", "pw")
    (q,) = store.notice_ids(db, site_id=1, refs=["question:1"])
    r = c.get(f"/n/{q}/{notify.token(KEY, 'read', str(q))}", follow_redirects=False)
    assert r.status_code == 303 and store.unread_notices(db, site_id=1, now=NOW) == 1
    assert c.get("/notifications", follow_redirects=False).status_code == 303  # to the login


def test_a_whole_home_notice_shows_its_animal_alone_and_a_plug_note_its_device(client):  # noqa: F811
    c, db, _ = client
    store.add_audit(db, site_id=1, at=NOW, actor="code", action="note", ref="site",
                    detail={"text": "Heading over your goal."})  # fmt: skip
    store.add_audit(db, site_id=1, at=NOW, actor="code", action="note", ref="plug:Plug-1",
                    detail={"text": "Desk 2 did not answer."})  # fmt: skip
    found = rows(flat(c.get("/notifications").text))
    home = next(r for r in found if "Heading over" in r)
    plug = next(r for r in found if "did not answer" in r)
    assert "<b>Home</b>" in home and 'aria-label="Hub"' in home
    assert 'class="agent-badge"' not in home
    assert "<b>Desk 2</b>" in plug and 'class="agent-badge"' in plug


def test_notes_off_says_in_app_only(client):  # noqa: F811
    c, db, _ = client
    with_phone()
    prefs.set_push(db, site_id=1, kind="note", on=False)
    note = next(r for r in rows(flat(c.get("/notifications").text)) if "Desk 1 ran" in r)
    assert "in app only" in note


def test_an_outage_event_has_no_notice_until_the_jobs_see_it(client):  # noqa: F811
    c, db, _ = client
    store.add_event(db, site_id=1, event=Event("no_contact", None, NOW, {}), dedupe="x")
    assert len(rows(flat(c.get("/notifications").text))) == 2


def test_without_a_phone_set_notes_say_in_app_only(client):  # noqa: F811
    c, _, _ = client  # the example config has no [owner]
    note = next(r for r in rows(flat(c.get("/notifications").text)) if "Desk 1 ran" in r)
    assert "in app only" in note


# NO1 to NO4: Manage beside the title, animals on the chips, where it went as icons by the
# time, and why a question closed before it went


def test_the_title_has_manage_and_no_explainer(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/notifications").text)
    head = page[page.index("<h1>Notifications</h1>") :].split("</div>")[0]
    assert 'class="manage" href="/settings">' in head and "Manage</a>" in head
    assert "Every phone push also shows here" not in page


def test_each_filter_chip_but_all_shows_its_agent(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/notifications").text)
    chips = page[page.index('<nav class="filters"') :].split("</nav>")[0]
    for show, who in (("ask", "housemate"), ("alert", "hub"), ("plan", "planner")):
        chip = chips.split(f'href="/notifications?show={show}"')[1].split("</a>")[0]
        assert f'data-who="{who}"' in chip, show
    assert "data-who" not in chips.split('href="/notifications?show=all"')[1].split("</a>")[0]


def test_where_it_went_is_icons_beside_the_time(client):  # noqa: F811
    c, db, _ = client
    with_phone()
    plan_and_outage(db)
    store.set_phone(db, ids=store.notice_ids(db, site_id=1, refs=["outage:ai-7"]), phone="sent")
    outage = next(r for r in rows(flat(c.get("/notifications").text)) if "AI out of reach" in r)
    title = outage.split('<span class="ttl-row">')[1].split('<span class="caption">Since')[0]
    assert '<span class="caption when">06:30<span class="via" role="img"' in title  # time right
    assert title.count("sent to phone and app") == 2  # its label and tooltip only, no words
    assert title.count("<svg") == 2  # phone and app, no words


def test_a_question_closed_before_it_went_says_why(client):  # noqa: F811
    c, db, _ = client
    store.close_question(db, question_id=1)
    page = flat(c.get("/notifications").text)
    (question,) = [r for r in rows(page) if "Desk 2 is" in r]
    assert "Closed: too old to ask." in question and "in app only" not in question
    store.add_audit(db, site_id=1, at=NOW, actor="code", action="off_by_morning",
                    ref="question:1", detail={"watts": "1"})  # fmt: skip
    (question,) = [r for r in rows(flat(c.get("/notifications").text)) if "Desk 2 is" in r]
    assert "Closed: off by morning, nothing to ask." in question

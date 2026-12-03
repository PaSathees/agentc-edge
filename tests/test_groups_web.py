"""Edit groups and Settings, in the web app (Phase 7 S3b-2). Every change needs the form
token; drag and the up and down buttons save the same way."""

import pytest

from tests.test_app import KEY, NOW, client  # noqa: F401 (a fixture)
from wattsitter import notify, store
from wattsitter.house import Card

TOK = notify.token(KEY, "groups")


@pytest.fixture
def two(client):  # noqa: F811 (the fixture)
    """Plug-1 (AA) in the living room and Plug-2 (BB) with no room, as groups."""
    c, db, said = client
    store.plug_seen(db, site_id=1, mac="BB", name="Plug-2", ip="192.0.2.12", timers_on=True,
                    now=NOW)  # fmt: skip
    store.save_card(db, site_id=1, mac="AA", now=NOW, card=Card("media", room="living room"))
    c.get("/setup")  # the first open makes the groups
    return c, db


def shape(db):
    return [(g.name, g.macs) for g in store.groups(db, site_id=1)]


def gid(db, name):
    return next(g.id for g in store.groups(db, site_id=1) if g.name == name)


def test_edit_groups_lists_each_group_with_its_devices_and_move_buttons(two):
    c, db = two
    page = " ".join(c.get("/groups").text.split())
    assert "<title>Edit groups · Wattsitter</title>" in page and 'aria-current="page"' in page
    assert page.index("Living room") < page.index("Other")
    assert 'draggable="true"' in page and 'data-plug="Plug-1"' in page
    assert f'data-group="{gid(db, "Other")}"' in page and f'value="{TOK}"' in page
    assert 'aria-label="Move Desk 2 down"' in page  # a device goes by its own name
    assert 'aria-label="Move group Other up"' in page
    assert 'href="/setup"' in page and "Done" in page
    assert 'src="/static/groups.js' in page


def test_the_buttons_move_a_device_or_a_group_and_come_back(two):
    c, db = two
    r = c.post("/groups/step", data={"tok": TOK, "what": "plug", "ref": "Plug-2", "dir": "up"},
               follow_redirects=False)  # fmt: skip
    assert (r.status_code, r.headers["location"]) == (303, "/groups#plug-Plug-2")
    assert shape(db) == [("Living room", ["AA", "BB"]), ("Other", [])]
    other = gid(db, "Other")
    r = c.post("/groups/step", data={"tok": TOK, "what": "group", "ref": str(other), "dir": "up"},
               follow_redirects=False)  # fmt: skip
    assert r.headers["location"] == f"/groups#group-{other}"
    assert [n for n, _ in shape(db)] == ["Other", "Living room"]


def test_a_drop_puts_a_device_in_a_group_before_another_or_last(two):
    c, db = two
    room = gid(db, "Living room")
    c.post("/groups/drop", data={"tok": TOK, "what": "plug", "ref": "Plug-2", "to": str(room),
                                 "before": "Plug-1"})  # fmt: skip
    assert shape(db) == [("Living room", ["BB", "AA"]), ("Other", [])]
    c.post("/groups/drop", data={"tok": TOK, "what": "plug", "ref": "Plug-2",
                                 "to": str(gid(db, "Other")), "before": ""})  # fmt: skip
    assert shape(db) == [("Living room", ["AA"]), ("Other", ["BB"])]
    c.post("/groups/drop", data={"tok": TOK, "what": "group", "ref": str(gid(db, "Other")),
                                 "before": str(room)})  # fmt: skip
    assert [n for n, _ in shape(db)] == ["Other", "Living room"]
    c.post("/groups/drop", data={"tok": TOK, "what": "group", "ref": str(gid(db, "Other")),
                                 "before": ""})  # fmt: skip
    assert [n for n, _ in shape(db)] == ["Living room", "Other"]


def test_new_rename_and_remove_an_empty_group(two):
    c, db = two
    r = c.post("/groups/new", data={"tok": TOK, "name": "Garage"}, follow_redirects=False)
    assert r.status_code == 303 and shape(db)[-1] == ("Garage", [])
    g = gid(db, "Garage")
    c.post(f"/groups/{g}/name", data={"tok": TOK, "name": "Shed"})
    assert shape(db)[-1] == ("Shed", [])
    page = " ".join(c.get("/groups").text.split())
    assert page.count('class="remove"') == 1  # only the empty group offers it
    c.post(f"/groups/{g}/remove", data={"tok": TOK})
    assert [n for n, _ in shape(db)] == ["Living room", "Other"]
    r = c.post(f"/groups/{gid(db, 'Other')}/remove", data={"tok": TOK})
    assert r.status_code == 409 and len(shape(db)) == 2  # not empty: kept


@pytest.mark.parametrize(("path", "data", "code"), [
    ("/groups/new", {"tok": "forged", "name": "X"}, 403),
    ("/groups/new", {"tok": TOK, "name": "other"}, 422),  # taken
    ("/groups/new", {"tok": TOK, "name": " "}, 422),
    ("/groups/999/name", {"tok": TOK, "name": "X"}, 404),
    ("/groups/1/name", {"tok": "forged", "name": "X"}, 403),
    ("/groups/1/name", {"tok": TOK, "name": "Other"}, 422),
    ("/groups/1/remove", {"tok": "forged"}, 403),
    ("/groups/step", {"tok": "forged", "what": "plug", "ref": "Plug-1", "dir": "up"}, 403),
    ("/groups/step", {"tok": TOK, "what": "plug", "ref": "Plug-1", "dir": "sideways"}, 422),
    ("/groups/step", {"tok": TOK, "what": "lamp", "ref": "Plug-1", "dir": "up"}, 422),
    ("/groups/step", {"tok": TOK, "what": "plug", "ref": "Plug-9", "dir": "up"}, 404),
    ("/groups/step", {"tok": TOK, "what": "group", "ref": "x", "dir": "up"}, 404),
    ("/groups/step", {"tok": TOK, "what": "group", "ref": "999", "dir": "up"}, 404),
    ("/groups/drop", {"tok": "forged", "what": "plug", "ref": "Plug-1", "to": "1"}, 403),
    ("/groups/drop", {"tok": TOK, "what": "plug", "ref": "Plug-1", "to": "999"}, 404),
    ("/groups/drop", {"tok": TOK, "what": "plug", "ref": "Plug-1", "to": "1",
                      "before": "Plug-9"}, 404),  # fmt: skip
    ("/groups/drop", {"tok": TOK, "what": "group", "ref": "1", "before": "x"}, 404),
    ("/groups/drop", {"tok": TOK, "what": "lamp", "ref": "1"}, 422),
])  # fmt: skip
def test_every_group_change_needs_its_token_and_known_things(two, path, data, code):
    c, _ = two
    assert c.post(path, data=data).status_code == code


def test_settings_shows_what_config_sets_with_a_lock(client):  # noqa: F811
    c, _, _ = client
    page = " ".join(c.get("/settings").text.split())
    assert "<title>Settings · Wattsitter</title>" in page and 'href="/setup"' in page
    assert "Watch-only mode" in page and "AI spend limit" in page and "$3.00" in page
    assert "config.toml" in page and page.count('class="lock"') >= 2

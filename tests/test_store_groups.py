"""Groups on the Devices page (Phase 7 S3b-2): the owner makes and names them, moves devices
and whole groups, and each device is in one group only. The first open makes them from the
rooms on the cards."""

from datetime import UTC, datetime

import pytest

from wattsitter import store
from wattsitter.store import plugs

NOW = datetime(2026, 11, 2, 1, 30, tzinfo=UTC)


@pytest.fixture
def db(tmp_path):
    db = store.connect(tmp_path / "app.db")
    store.add_site(db, name="home", tz="Asia/Colombo")
    for n, mac in enumerate(("AA", "BB", "CC", "DD"), start=1):
        store.plug_seen(db, site_id=1, mac=mac, name=f"Plug-{n}", ip=f"192.0.2.{n}",
                        timers_on=True, now=NOW)  # fmt: skip
    return db


def shape(db):
    """The groups as [(name, [macs])], in their order."""
    return [(g.name, g.macs) for g in store.groups(db, site_id=1)]


def ids(db):
    return {g.name: g.id for g in store.groups(db, site_id=1)}


ROOMS = {"AA": "living room", "BB": "", "CC": "desk 1", "DD": "living room"}


def test_the_first_place_makes_groups_from_the_rooms_with_other_last(db):
    store.place(db, site_id=1, rooms=ROOMS)
    assert shape(db) == [("Desk 1", ["CC"]), ("Living room", ["AA", "DD"]), ("Other", ["BB"])]


def test_place_again_keeps_the_owners_order_and_puts_a_new_plug_in_its_rooms_group(db):
    store.place(db, site_id=1, rooms={"AA": "living room", "CC": "desk 1"})
    store.move_group(db, site_id=1, group_id=ids(db)["Living room"], before=ids(db)["Desk 1"])
    store.place(db, site_id=1, rooms={**ROOMS, "DD": "Living Room"})  # any case matches
    assert shape(db) == [("Living room", ["AA", "DD"]), ("Desk 1", ["CC"]), ("Other", ["BB"])]


def test_with_no_rooms_at_all_every_device_goes_to_other(db):
    store.place(db, site_id=1, rooms={"AA": "", "BB": ""})
    assert shape(db) == [("Other", ["AA", "BB"])]
    store.place(db, site_id=1, rooms={"AA": ""})  # BB gone from config.toml: it leaves
    assert shape(db) == [("Other", ["AA"])]
    assert store.remove_group(db, site_id=1, group_id=store.add_group(db, site_id=1, name="X"))


def test_rooms_that_differ_only_in_case_make_one_group_and_long_ones_are_cut(db):
    store.place(db, site_id=1, rooms={"AA": "kitchen", "BB": "Kitchen", "CC": "x" * 50})
    assert shape(db) == [("Kitchen", ["AA", "BB"]), ("X" + "x" * 39, ["CC"])]


def test_a_failed_place_leaves_nothing_half_done(db, monkeypatch):
    def boom(*_):
        raise RuntimeError("disk full")

    monkeypatch.setattr(plugs, "_insert_group", boom)
    with pytest.raises(RuntimeError):
        store.place(db, site_id=1, rooms={"AA": "kitchen"})
    assert shape(db) == [] and not db.in_transaction


def test_a_device_moves_into_another_group_and_is_in_one_group_only(db):
    store.place(db, site_id=1, rooms=ROOMS)
    g = ids(db)
    store.move_plug(db, site_id=1, mac="DD", group_id=g["Desk 1"], before="CC")
    assert shape(db) == [("Desk 1", ["DD", "CC"]), ("Living room", ["AA"]), ("Other", ["BB"])]
    store.move_plug(db, site_id=1, mac="DD", group_id=g["Desk 1"], before="DD")  # on itself
    assert shape(db)[0] == ("Desk 1", ["DD", "CC"])
    store.move_plug(db, site_id=1, mac="DD", group_id=g["Desk 1"], before=None)  # to the end
    assert shape(db)[0] == ("Desk 1", ["CC", "DD"])
    n = db.execute("SELECT COUNT(*) FROM group_plugs WHERE plug_mac = 'DD'").fetchone()[0]
    assert n == 1


def test_a_whole_group_moves_before_another_or_to_the_end(db):
    store.place(db, site_id=1, rooms=ROOMS)
    g = ids(db)
    store.move_group(db, site_id=1, group_id=g["Other"], before=g["Desk 1"])
    assert [n for n, _ in shape(db)] == ["Other", "Desk 1", "Living room"]
    store.move_group(db, site_id=1, group_id=g["Other"], before=None)
    assert [n for n, _ in shape(db)] == ["Desk 1", "Living room", "Other"]


def test_up_and_down_cross_into_the_next_group_at_the_ends(db):
    store.place(db, site_id=1, rooms=ROOMS)  # Desk 1 [CC], Living room [AA, DD], Other [BB]
    store.step_plug(db, site_id=1, mac="AA", up=True)  # top of its group: end of the one above
    assert shape(db)[:2] == [("Desk 1", ["CC", "AA"]), ("Living room", ["DD"])]
    store.step_plug(db, site_id=1, mac="CC", up=False)  # within its group
    assert shape(db)[0] == ("Desk 1", ["AA", "CC"])
    store.step_plug(db, site_id=1, mac="CC", up=False)  # bottom: top of the one below
    assert shape(db)[:2] == [("Desk 1", ["AA"]), ("Living room", ["CC", "DD"])]
    store.step_plug(db, site_id=1, mac="BB", up=False)  # the very bottom: stays
    store.step_plug(db, site_id=1, mac="AA", up=True)  # the very top: stays
    assert shape(db) == [("Desk 1", ["AA"]), ("Living room", ["CC", "DD"]), ("Other", ["BB"])]


def test_down_at_the_bottom_goes_into_an_empty_group_below(db):
    store.place(db, site_id=1, rooms=ROOMS)
    store.add_group(db, site_id=1, name="Garage")  # empty, at the end
    store.step_plug(db, site_id=1, mac="BB", up=False)
    assert shape(db)[-2:] == [("Other", []), ("Garage", ["BB"])]


def test_a_group_steps_up_and_down_and_stops_at_the_ends(db):
    store.place(db, site_id=1, rooms=ROOMS)
    g = ids(db)
    store.step_group(db, site_id=1, group_id=g["Other"], up=True)
    assert [n for n, _ in shape(db)] == ["Desk 1", "Other", "Living room"]
    store.step_group(db, site_id=1, group_id=g["Desk 1"], up=True)
    store.step_group(db, site_id=1, group_id=g["Living room"], up=False)
    assert [n for n, _ in shape(db)] == ["Desk 1", "Other", "Living room"]
    store.step_group(db, site_id=1, group_id=g["Desk 1"], up=False)
    assert [n for n, _ in shape(db)] == ["Other", "Desk 1", "Living room"]


def test_groups_are_named_once_each_and_never_blank(db):
    store.place(db, site_id=1, rooms=ROOMS)
    g = store.add_group(db, site_id=1, name="  Garage ")
    assert shape(db)[-1] == ("Garage", [])
    store.rename_group(db, site_id=1, group_id=g, name="Shed")
    assert shape(db)[-1] == ("Shed", [])
    for bad in ("", "   ", "desk 1", "x" * 41):
        with pytest.raises(ValueError):
            store.add_group(db, site_id=1, name=bad)
    with pytest.raises(ValueError):
        store.rename_group(db, site_id=1, group_id=g, name="Other")
    store.rename_group(db, site_id=1, group_id=g, name="shed")  # its own name, new case: fine
    assert shape(db)[-1] == ("shed", [])


def test_only_an_empty_group_can_be_removed(db):
    store.place(db, site_id=1, rooms=ROOMS)
    g = store.add_group(db, site_id=1, name="Garage")
    assert not store.remove_group(db, site_id=1, group_id=ids(db)["Desk 1"])
    assert store.remove_group(db, site_id=1, group_id=g)
    assert [n for n, _ in shape(db)] == ["Desk 1", "Living room", "Other"]


def test_a_group_from_another_site_is_not_found(db):
    store.place(db, site_id=1, rooms=ROOMS)
    other = store.add_site(db, name="other", tz="UTC")
    g = ids(db)["Desk 1"]
    with pytest.raises(KeyError):
        store.rename_group(db, site_id=other, group_id=g, name="Mine")
    with pytest.raises(KeyError):
        store.move_plug(db, site_id=other, mac="AA", group_id=g, before=None)
    with pytest.raises(KeyError):
        store.move_plug(db, site_id=1, mac="AA", group_id=999, before=None)
    with pytest.raises(KeyError):
        store.step_plug(db, site_id=1, mac="ZZ", up=True)
    with pytest.raises(KeyError):
        store.step_group(db, site_id=1, group_id=999, up=True)
    with pytest.raises(KeyError):
        store.move_group(db, site_id=other, group_id=g, before=None)
    assert not store.remove_group(db, site_id=other, group_id=g)


def test_an_older_app_db_gets_the_groups_tables(tmp_path):
    db = store.connect(tmp_path / "app.db")
    db.execute("DROP TABLE group_plugs")
    db.execute("DROP TABLE groups")
    db.execute("PRAGMA user_version = 14")
    db.close()
    db = store.connect(tmp_path / "app.db")
    assert db.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION
    assert db.execute("SELECT COUNT(*) FROM groups").fetchone()[0] == 0


def test_the_last_switch_is_the_newest_switch_write_to_that_plug(db):
    assert store.last_switch(db, site_id=1, plug="Plug-1") is None
    for at, does, plug in ((NOW.replace(hour=0), "switch_on", "Plug-1"),
                           (NOW.replace(hour=1), "set_timer", "Plug-1"),
                           (NOW.replace(minute=0), "switch_off", "Plug-2")):  # fmt: skip
        store.add_audit(db, site_id=1, at=at, actor="code", action="write", ref=f"plug:{plug}",
                        detail={"does": does, "why": "devices"})  # fmt: skip
    assert store.last_switch(db, site_id=1, plug="Plug-1") == (NOW.replace(hour=0), True)
    assert store.last_switch(db, site_id=1, plug="Plug-2") == (NOW.replace(minute=0), False)


def test_moves_of_unknown_things_fail_and_moves_in_place_change_nothing(db):
    store.place(db, site_id=1, rooms=ROOMS)  # Desk 1 [CC], Living room [AA, DD], Other [BB]
    g = ids(db)
    with pytest.raises(KeyError):
        store.move_plug(db, site_id=1, mac="ZZ", group_id=g["Desk 1"], before=None)
    with pytest.raises(KeyError):
        store.move_plug(db, site_id=1, mac="AA", group_id=g["Desk 1"], before="BB")  # not there
    store.move_group(db, site_id=1, group_id=g["Other"], before=g["Other"])
    store.step_plug(db, site_id=1, mac="DD", up=True)  # within its group
    assert shape(db) == [("Desk 1", ["CC"]), ("Living room", ["DD", "AA"]), ("Other", ["BB"])]

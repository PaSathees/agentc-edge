"""Sites, plugs, their timers, usual week, cards, habits, settings and groups."""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from wattsitter.calc import ProfileHour
from wattsitter.devices.base import Automations, PlugRule, Timer
from wattsitter.house import SOURCES, Card, Habit
from wattsitter.store._sql import _utc
from wattsitter.store.events import add_audit


def add_site(db: sqlite3.Connection, *, name: str, tz: str) -> int:
    """Return the site's id. Add the site the first time we see its name."""
    with db:
        row = db.execute("SELECT id FROM sites WHERE name = ?", (name,)).fetchone()
        if row is None:
            sql = "INSERT INTO sites (name, tz) VALUES (?, ?) RETURNING id"
            row = db.execute(sql, (name, tz)).fetchone()
    return row[0]


def site_id(db: sqlite3.Connection, *, name: str) -> int | None:
    """The site's id, or None if it is not there yet (or app.db is not made yet)."""
    try:
        row = db.execute("SELECT id FROM sites WHERE name = ?", (name,)).fetchone()
    except sqlite3.OperationalError:  # no tables yet: the jobs make them on their first start
        return None
    return row[0] if row else None


def site_tz(db: sqlite3.Connection, *, site_id: int) -> str:
    """The site's time zone, as saved with the site: "Asia/Colombo"."""
    return db.execute("SELECT tz FROM sites WHERE id = ?", (site_id,)).fetchone()[0]


def plug_mac(db: sqlite3.Connection, *, name: str) -> str | None:
    """The MAC of the plug with this name, or None if we never reached it."""
    sql = "SELECT mac FROM plugs WHERE name = ? ORDER BY last_seen DESC LIMIT 1"
    row = db.execute(sql, (name,)).fetchone()
    return row[0] if row else None


def timers_on(db: sqlite3.Connection, *, mac: str) -> bool:
    """Is the plug's Timers switch on? If it is off, no timer on the plug fires.
    Not read yet counts as on: the import reads it on every pass."""
    row = db.execute("SELECT timers_on FROM plugs WHERE mac = ?", (mac,)).fetchone()
    return not row or row[0] is None or bool(row[0])


def plug_macs(db: sqlite3.Connection, *, site_id: int) -> dict[str, str]:
    """Every plug the app has reached: name -> MAC."""
    sql = "SELECT name, mac FROM plugs WHERE site_id = ? ORDER BY name"
    return dict(db.execute(sql, (site_id,)).fetchall())


def plug_of(db: sqlite3.Connection, *, site_id: int, mac: str) -> str | None:
    """The name of the plug with this MAC, or None if the app never reached it."""
    sql = "SELECT name FROM plugs WHERE site_id = ? AND mac = ? ORDER BY name LIMIT 1"
    row = db.execute(sql, (site_id, mac)).fetchone()
    return row[0] if row else None


def new_plugs(db: sqlite3.Connection, *, site_id: int, since: datetime) -> dict[str, str]:
    """Plugs first seen at or after `since`: name -> MAC. Times are compared as times, as
    a plug's first_seen keeps the offset it was written with."""
    sql = "SELECT name, mac, first_seen FROM plugs WHERE site_id = ? ORDER BY name"
    return {name: mac for name, mac, at in db.execute(sql, (site_id,))
            if at and datetime.fromisoformat(at) >= since}  # fmt: skip


def plug_seen(
    db: sqlite3.Connection, *, site_id: int, mac: str, name: str, ip: str,
    timers_on: bool, now: datetime,
) -> None:  # fmt: skip
    """Record a plug that answered: insert it, or update it and clear any error."""
    with db:
        db.execute(
            """INSERT INTO plugs (mac, site_id, name, ip, first_seen, last_seen, timers_on)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (mac) DO UPDATE SET name = excluded.name, ip = excluded.ip,
                 last_seen = excluded.last_seen, timers_on = excluded.timers_on,
                 reachable = 1, last_error = NULL""",
            (mac, site_id, name, ip, now.isoformat(), now.isoformat(), timers_on),
        )


def plug_failed(db: sqlite3.Connection, *, name: str, error: str) -> None:
    """Mark a known plug unreachable. A plug never seen has no MAC yet, so no row."""
    with db:
        db.execute("UPDATE plugs SET reachable = 0, last_error = ? WHERE name = ?", (error, name))


TIMER_FIELDS = "slot, enable, mode, time, window, days, repeat, output, action"


def save_timers(
    db: sqlite3.Connection, *, site_id: int, mac: str, timers: list[Timer], now: datetime
) -> None:
    """Replace a plug's stored timers with what was just read from it."""
    rows = [(site_id, mac, now.isoformat(), *_timer_values(t)) for t in timers]
    with db:  # one transaction: all 16 or none
        db.execute("DELETE FROM timers WHERE plug_mac = ?", (mac,))
        db.executemany(
            f"INSERT INTO timers (site_id, plug_mac, read_at, {TIMER_FIELDS})"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )


def load_timers(db: sqlite3.Connection, *, mac: str) -> list[Timer]:
    sql = f"SELECT {TIMER_FIELDS} FROM timers WHERE plug_mac = ? ORDER BY slot"
    return [
        Timer(slot, bool(en), mode, time, window, days, bool(rep), output, action)
        for slot, en, mode, time, window, days, rep, output, action in db.execute(sql, (mac,))
    ]


def _timer_values(t: Timer) -> tuple[int | str, ...]:
    return (t.slot, int(t.enable), t.mode, t.time, t.window, t.days, int(t.repeat),
            t.output, t.action)  # fmt: skip


PROFILE_FIELDS = "hour, median_w, on_share, days_used"


def save_profile(
    db: sqlite3.Connection, *, site_id: int, mac: str, profile: list[ProfileHour]
) -> None:
    """Replace a plug's stored profile with a freshly built one."""
    rows = [(site_id, mac, p.hour, p.median_w, p.on_share, p.days_used) for p in profile]
    with db:  # one transaction: the old profile or the new one, never a mix
        db.execute("DELETE FROM profiles WHERE plug_mac = ?", (mac,))
        db.executemany(
            f"INSERT INTO profiles (site_id, plug_mac, {PROFILE_FIELDS}) VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )


def load_profile(db: sqlite3.Connection, *, mac: str) -> list[ProfileHour]:
    sql = f"SELECT {PROFILE_FIELDS} FROM profiles WHERE plug_mac = ? ORDER BY hour"
    return [ProfileHour(*row) for row in db.execute(sql, (mac,))]


def save_learned(
    db: sqlite3.Connection, *, site_id: int, mac: str, values: dict[str, tuple[float, str]],
    at: datetime,
) -> None:  # fmt: skip
    """Replace a plug's learned policy values (name -> value, why). Empty: none learned."""
    when = _utc(at)
    rows = [(site_id, mac, name, v, why, when) for name, (v, why) in values.items()]
    with db:
        db.execute("DELETE FROM thresholds WHERE plug_mac = ?", (mac,))
        db.executemany("INSERT INTO thresholds VALUES (?, ?, ?, ?, ?, ?)", rows)


def learned(db: sqlite3.Connection, *, mac: str) -> dict[str, tuple[float, str]]:
    """A plug's learned policy values: name -> (value, why)."""
    sql = "SELECT name, value, why FROM thresholds WHERE plug_mac = ? ORDER BY name"
    return {name: (value, why) for name, value, why in db.execute(sql, (mac,))}


def save_card(db: sqlite3.Connection, *, site_id: int, mac: str, card: Card, now: datetime) -> None:
    """Save the card for the device on a plug, replacing the one before."""
    must = None if card.must_run is None else int(card.must_run)
    with db:
        db.execute(
            "INSERT OR REPLACE INTO cards (plug_mac, site_id, kind, room, what, notes, must_run,"
            " why, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mac, site_id, card.kind, card.room, card.what, card.notes, must,
             json.dumps({str(k): v for k, v in card.why.items()}),
             _utc(now)),
        )  # fmt: skip


def load_card(db: sqlite3.Connection, *, mac: str) -> Card:
    """The plug's card; an empty one if the owner has said nothing yet."""
    sql = "SELECT kind, room, what, notes, must_run, why FROM cards WHERE plug_mac = ?"
    if (row := db.execute(sql, (mac,)).fetchone()) is None:
        return Card()
    kind, room, what, notes, must, why = row
    return Card(kind, room, what, notes, None if must is None else bool(must),
                {int(k): v for k, v in json.loads(why).items()})  # fmt: skip


def save_automations(
    db: sqlite3.Connection, *, site_id: int, mac: str, automations: Automations, now: datetime
) -> None:
    """Replace what was last read of the plug's own automations."""
    rules = json.dumps([[r.n, r.on, r.text] for r in automations.rules])
    with db:
        db.execute(
            "INSERT OR REPLACE INTO automations (plug_mac, site_id, auto_off_s, rules, read_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (mac, site_id, automations.auto_off_s, rules, _utc(now)),
        )


def load_automations(db: sqlite3.Connection, *, mac: str) -> Automations:
    """The plug's own automations as last read; none if never read."""
    sql = "SELECT auto_off_s, rules FROM automations WHERE plug_mac = ?"
    if (row := db.execute(sql, (mac,)).fetchone()) is None:
        return Automations(None, ())
    return Automations(row[0], tuple(PlugRule(n, on, text) for n, on, text in json.loads(row[1])))


def add_habit(
    db: sqlite3.Connection, *, site_id: int, mac: str, habit: Habit, now: datetime
) -> int:
    """Save a habit for a plug; return its id."""
    if habit.source not in SOURCES:
        raise ValueError(f"habit source must be one of {', '.join(SOURCES)}, not {habit.source!r}")
    with db:
        cur = db.execute(
            "INSERT INTO habits (site_id, plug_mac, text, days, start, end_hm, source, created)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (site_id, mac, habit.text, habit.days, habit.start, habit.end, habit.source,
             _utc(now)),
        )  # fmt: skip
    return cur.lastrowid or 0


def habits(db: sqlite3.Connection, *, mac: str) -> list[tuple[int, Habit]]:
    """A plug's active habits as (id, habit), oldest first."""
    sql = """SELECT id, text, days, start, end_hm, source, matched FROM habits
             WHERE plug_mac = ? AND ended IS NULL ORDER BY id"""
    return [(hid, Habit(*row)) for hid, *row in db.execute(sql, (mac,))]


def end_habit(db: sqlite3.Connection, *, habit_id: int, now: datetime) -> None:
    """The owner says a habit is no longer true. The row stays, for the audit trail."""
    with db:
        db.execute("UPDATE habits SET ended = ? WHERE id = ?",
                   (_utc(now), habit_id))  # fmt: skip


def setting(db: sqlite3.Connection, *, site_id: int, key: str) -> str | None:
    row = db.execute("SELECT value FROM settings WHERE site_id = ? AND key = ?",
                     (site_id, key)).fetchone()  # fmt: skip
    return row[0] if row else None


def access_limits(db: sqlite3.Connection, *, site_id: int) -> dict[str, str]:
    """The owner's access limits set in the app, as {mac: level}. See limits.py."""
    sql = "SELECT key, value FROM settings WHERE site_id = ? AND key LIKE 'access:%'"
    return {key.removeprefix("access:"): value for key, value in db.execute(sql, (site_id,))}


def set_access_limit(
    db: sqlite3.Connection, *, site_id: int, mac: str, level: str | None, now: datetime
) -> None:
    """Lower a device's access in the app; None goes back to what config.toml says. Audited."""
    with db:
        if level is None:
            db.execute("DELETE FROM settings WHERE site_id = ? AND key = ?",
                       (site_id, f"access:{mac}"))  # fmt: skip
        else:
            db.execute("INSERT INTO settings (site_id, key, value) VALUES (?, ?, ?)"
                       " ON CONFLICT (site_id, key) DO UPDATE SET value = excluded.value",
                       (site_id, f"access:{mac}", level))  # fmt: skip
    add_audit(db, site_id=site_id, at=now, actor="owner", action="access_limit",
              ref=f"plug_mac:{mac}", detail={"level": level or "config"})  # fmt: skip


def set_setting(db: sqlite3.Connection, *, site_id: int, key: str, value: str) -> None:
    with db:
        db.execute("INSERT INTO settings (site_id, key, value) VALUES (?, ?, ?)"
                   " ON CONFLICT (site_id, key) DO UPDATE SET value = excluded.value",
                   (site_id, key, value))  # fmt: skip


OTHER = "Other"  # the group for devices with no room on their card


NAME_MAX = 40


@dataclass(frozen=True)
class Group:
    id: int
    name: str
    macs: list[str]  # its plugs, in the owner's order


def groups(db: sqlite3.Connection, *, site_id: int) -> list[Group]:
    """The site's groups in order, each with its plugs in order."""
    rows = db.execute("SELECT id, name FROM groups WHERE site_id = ? ORDER BY pos, id",
                      (site_id,)).fetchall()  # fmt: skip
    out = [Group(gid, name, []) for gid, name in rows]
    by_id = {g.id: g for g in out}
    sql = """SELECT p.group_id, p.plug_mac FROM group_plugs p JOIN groups g ON g.id = p.group_id
             WHERE g.site_id = ? ORDER BY p.pos, p.plug_mac"""
    for gid, mac in db.execute(sql, (site_id,)):
        by_id[gid].macs.append(mac)
    return out


def place(db: sqlite3.Connection, *, site_id: int, rooms: dict[str, str]) -> None:
    """Put each plug that is in no group yet into the group named like its card's room (any
    case), else into "Other". The first time, this makes the groups: rooms A to Z, then
    Other. Later, a missing group is added at the end. `rooms` is {mac: room}, in order, and
    is every plug shown: a plug left out (gone from config.toml) leaves its group, so a group
    never looks empty while it holds a hidden plug. One write transaction, so two first
    opens at once cannot both make the groups."""
    db.execute("BEGIN IMMEDIATE")
    try:
        have = groups(db, site_id=site_id)
        gone = [mac for g in have for mac in g.macs if mac not in rooms]
        db.executemany("DELETE FROM group_plugs WHERE plug_mac = ?", [(m,) for m in gone])
        placed = {mac for g in have for mac in g.macs}
        new = [mac for mac in rooms if mac not in placed]
        names = {mac: _title(" ".join(rooms[mac].split())[:NAME_MAX]) or OTHER for mac in new}
        ids = {g.name.casefold(): g.id for g in have}
        if not have:  # the first open: every room in order (one per name, any case), Other last
            firsts = {n.casefold(): n for n in reversed(names.values()) if n != OTHER}
            for key in sorted(firsts):
                ids[key] = _insert_group(db, site_id, firsts[key])
        for mac in new:
            key = names[mac].casefold()
            if key not in ids:
                ids[key] = _insert_group(db, site_id, names[mac])
            db.execute("INSERT INTO group_plugs (plug_mac, group_id, pos) VALUES (?, ?,"
                       " (SELECT COALESCE(MAX(pos), -1) + 1 FROM group_plugs WHERE group_id = ?))",
                       (mac, ids[key], ids[key]))  # fmt: skip
        db.commit()
    except BaseException:
        db.rollback()
        raise


def add_group(db: sqlite3.Connection, *, site_id: int, name: str) -> int:
    """A new empty group at the end. ValueError if the name is blank, too long or taken."""
    name = _name_ok(db, site_id, name, skip=None)
    with db:
        return _insert_group(db, site_id, name)


def rename_group(db: sqlite3.Connection, *, site_id: int, group_id: int, name: str) -> None:
    """KeyError if the group is not this site's; ValueError as for add_group."""
    _group(db, site_id, group_id)
    name = _name_ok(db, site_id, name, skip=group_id)
    with db:
        db.execute("UPDATE groups SET name = ? WHERE id = ?", (name, group_id))


def remove_group(db: sqlite3.Connection, *, site_id: int, group_id: int) -> bool:
    """Remove a group with no devices. False if it has some, or is not this site's."""
    with db:
        cur = db.execute("DELETE FROM groups WHERE id = ? AND site_id = ? AND NOT EXISTS"
                         " (SELECT 1 FROM group_plugs WHERE group_id = groups.id)",
                         (group_id, site_id))  # fmt: skip
    return cur.rowcount == 1


def move_plug(db: sqlite3.Connection, *, site_id: int, mac: str, group_id: int,
              before: str | None) -> None:  # fmt: skip
    """Put a plug into a group, just before another plug there, or last with None. It leaves
    the group it was in. KeyError for a group, plug or `before` that is not there."""
    _group(db, site_id, group_id)
    if mac not in plug_macs(db, site_id=site_id).values():
        raise KeyError(mac)
    sql = "SELECT plug_mac FROM group_plugs WHERE group_id = ? ORDER BY pos, plug_mac"
    order = [m for (m,) in db.execute(sql, (group_id,)) if m != mac]
    if before is not None and before not in order:
        if before == mac:
            return  # dropped on itself
        raise KeyError(before)
    order.insert(len(order) if before is None else order.index(before), mac)
    with db:
        db.execute("DELETE FROM group_plugs WHERE plug_mac = ?", (mac,))
        db.executemany("INSERT INTO group_plugs (plug_mac, group_id, pos) VALUES (?, ?, ?)"
                       " ON CONFLICT (plug_mac) DO UPDATE SET pos = excluded.pos",
                       [(m, group_id, i) for i, m in enumerate(order)])  # fmt: skip


def move_group(db: sqlite3.Connection, *, site_id: int, group_id: int, before: int | None) -> None:
    """Put a whole group just before another one, or last with None. KeyError if either
    is not this site's."""
    order = [g.id for g in groups(db, site_id=site_id)]
    if group_id not in order or (before is not None and before not in order):
        raise KeyError(group_id)
    if before == group_id:
        return
    order.remove(group_id)
    order.insert(len(order) if before is None else order.index(before), group_id)
    with db:
        db.executemany("UPDATE groups SET pos = ? WHERE id = ?",
                       [(i, gid) for i, gid in enumerate(order)])  # fmt: skip


def step_plug(db: sqlite3.Connection, *, site_id: int, mac: str, up: bool) -> None:
    """Move a plug one place up or down: the up and down buttons, for keyboards and any
    phone. At the top or bottom of its group it goes into the group above or below. KeyError
    if the plug is in no group."""
    gs = groups(db, site_id=site_id)
    gi = next((i for i, g in enumerate(gs) if mac in g.macs), None)
    if gi is None:
        raise KeyError(mac)
    macs = gs[gi].macs
    at = macs.index(mac)
    if up and at > 0:
        move_plug(db, site_id=site_id, mac=mac, group_id=gs[gi].id, before=macs[at - 1])
    elif up and gi > 0:
        move_plug(db, site_id=site_id, mac=mac, group_id=gs[gi - 1].id, before=None)
    elif not up and at < len(macs) - 1:
        after = macs[at + 2] if at + 2 < len(macs) else None
        move_plug(db, site_id=site_id, mac=mac, group_id=gs[gi].id, before=after)
    elif not up and gi < len(gs) - 1:
        below = gs[gi + 1]
        move_plug(db, site_id=site_id, mac=mac, group_id=below.id,
                  before=below.macs[0] if below.macs else None)  # fmt: skip


def step_group(db: sqlite3.Connection, *, site_id: int, group_id: int, up: bool) -> None:
    """Move a group one place up or down; it stays put at the ends. KeyError if not found."""
    order = [g.id for g in groups(db, site_id=site_id)]
    if group_id not in order:
        raise KeyError(group_id)
    at = order.index(group_id)
    if up and at > 0:
        move_group(db, site_id=site_id, group_id=group_id, before=order[at - 1])
    elif not up and at < len(order) - 1:
        after = order[at + 2] if at + 2 < len(order) else None
        move_group(db, site_id=site_id, group_id=group_id, before=after)


def last_switch(db: sqlite3.Connection, *, site_id: int, plug: str) -> tuple[datetime, bool] | None:
    """When Wattsitter last switched this plug, and to on (True) or off. None if never."""
    sql = """SELECT ts_utc, json_extract(detail, '$.does') FROM audit
             WHERE site_id = ? AND action = 'write' AND ref = ?
             AND json_extract(detail, '$.does') IN ('switch_on', 'switch_off')
             ORDER BY ts_utc DESC LIMIT 1"""
    row = db.execute(sql, (site_id, f"plug:{plug}")).fetchone()
    return (datetime.fromisoformat(row[0]), row[1] == "switch_on") if row else None


def _insert_group(db: sqlite3.Connection, site_id: int, name: str) -> int:
    cur = db.execute("INSERT INTO groups (site_id, name, pos) VALUES (?, ?,"
                     " (SELECT COALESCE(MAX(pos), -1) + 1 FROM groups WHERE site_id = ?))",
                     (site_id, name, site_id))  # fmt: skip
    return cur.lastrowid or 0


def _group(db: sqlite3.Connection, site_id: int, group_id: int) -> None:
    row = db.execute("SELECT 1 FROM groups WHERE id = ? AND site_id = ?", (group_id, site_id))
    if row.fetchone() is None:
        raise KeyError(group_id)


def _name_ok(db: sqlite3.Connection, site_id: int, name: str, *, skip: int | None) -> str:
    name = " ".join(name.split())
    if not 0 < len(name) <= NAME_MAX:
        raise ValueError(f"A group name is 1 to {NAME_MAX} letters")
    for gid, other in db.execute("SELECT id, name FROM groups WHERE site_id = ?", (site_id,)):
        if gid != skip and other.casefold() == name.casefold():
            raise ValueError(f"There is a group called {other} already")
    return name


def _title(room: str) -> str:
    """A room as a group name: its first letter in capitals, "living room" to "Living room"."""
    return room[:1].upper() + room[1:]

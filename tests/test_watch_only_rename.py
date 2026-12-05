"""Schema 22: "shadow mode" is called watch-only mode in the code too. An older app.db keeps
its state: the owner's choice, its end date and the audit trail take the new names once."""

import json
from datetime import UTC, date, datetime
from pathlib import Path

from wattsitter import prefs, store

NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


def _old_app_db(path: Path) -> None:
    db = store.connect(path)
    store.add_site(db, name="home", tz="Asia/Colombo")
    with db:
        db.execute("INSERT INTO settings VALUES (1, 'shadow', 'off'), (1, 'shadow_until', ?)",
                   ("2026-12-24",))  # fmt: skip
        for action, detail in (("shadow", '{"shadow": "off"}'), ("shadow_action", "{}")):
            db.execute(
                "INSERT INTO audit (site_id, ts_utc, actor, action, ref, detail)"
                " VALUES (1, ?, 'owner', ?, 'site', ?)",
                (NOW.isoformat(), action, detail),
            )
    db.execute("PRAGMA user_version = 21")
    db.commit()
    db.close()


def test_an_older_app_db_keeps_watch_only_off_and_its_end_date(tmp_path):
    _old_app_db(tmp_path / "app.db")
    for _ in range(2):  # a second start changes nothing more
        db = store.connect(tmp_path / "app.db")
        assert store.watch_only(db, site_id=1) is False  # the owner had turned it off
        assert prefs.watch_only_until(db, site_id=1) == date(2026, 12, 24)
        rows = db.execute("SELECT action, detail FROM audit ORDER BY id").fetchall()
        assert [(a, json.loads(d)) for a, d in rows] == [
            ("watch_only", {"watch_only": "off"}),
            ("watch_only_action", {}),
        ]
        old = db.execute("SELECT count(*) FROM settings WHERE key LIKE 'shadow%'").fetchone()
        assert old == (0,)
        db.close()


def test_a_choice_made_before_the_upgrade_ran_wins_and_the_upgrade_still_runs(tmp_path):
    """The web app opens app.db without upgrading it. A tap there can write the new key
    before the jobs upgrade the file: the newer choice stays, and the jobs still start."""
    _old_app_db(tmp_path / "app.db")
    db = store.open_app(tmp_path / "app.db")
    with db:
        db.execute("INSERT INTO settings VALUES (1, 'watch_only', 'on')")
    db.close()
    db = store.connect(tmp_path / "app.db")
    assert store.watch_only(db, site_id=1) is True
    assert db.execute("SELECT count(*) FROM settings WHERE key LIKE 'shadow%'").fetchone() == (0,)
    assert db.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION

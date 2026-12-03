"""One name, Wattsitter (S8 part B, ADR-013): what changes, and what must stay the same."""

import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from wattsitter import config, notify, store
from wattsitter.config import Owner
from wattsitter.house import Card
from wattsitter.web import login

ROOT = Path(__file__).resolve().parents[1]
OLD = "agent" + "c"  # spelled in two parts, so this file passes its own search
OLD_NAME = "Agent" + "C"
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def test_the_topic_keeps_its_12_characters_under_the_new_name():
    """The phone subscribes to the new topic once (ADR-013); the part made from the secret
    is the same as before, so nothing else about it changes."""
    assert notify.topic(Owner("http://hub"), "s3cret") == "wattsitter-7af5ab62070b"


def test_button_tokens_are_unchanged_so_old_pushes_still_work():
    assert notify.token("s3cret", 1, 2) == "949a6fb62483d9a6d09b"
    assert notify.token("s3cret", "login", "1900000000", "abc") == "8ceae7ddb4d012426601"


def test_the_login_cookie_has_the_new_name():
    assert login.COOKIE == "wattsitter_login"


SETTINGS = {"HUB": "http://hub", "TOPIC": "t", "NTFY_URL": "http://n:1",
            "PASSWORD": "pw", "TAILSCALE_USER": "me@example.com"}  # fmt: skip


def test_settings_come_from_the_new_names_only(monkeypatch):
    for k, v in SETTINGS.items():
        monkeypatch.setenv(f"{OLD.upper()}_{k}", v)
    assert config.owner() is None and config.logins() == ("", frozenset())
    for k, v in SETTINGS.items():
        monkeypatch.setenv(f"WATTSITTER_{k}", v)
    assert config.owner() == Owner("http://hub", "t", "http://n:1")
    assert config.logins() == ("pw", frozenset({"me@example.com"}))


def test_the_secret_and_data_folder_come_from_the_new_names(monkeypatch, tmp_path):
    (tmp_path / "config.toml").write_text((ROOT / "config.example.toml").read_text())
    monkeypatch.setenv(f"{OLD.upper()}_DATA", str(tmp_path / "old"))
    monkeypatch.setenv(f"{OLD.upper()}_SECRET", "old")
    monkeypatch.setenv("WATTSITTER_DATA", str(tmp_path / "new"))
    cfg = config.load(tmp_path / "config.toml")
    assert cfg.app_db.parent == tmp_path / "new"
    monkeypatch.setenv("WATTSITTER_SECRET", "new")
    assert config.secret(cfg) == "new"


def test_an_old_name_in_the_env_stops_the_app_with_a_clear_message(monkeypatch):
    """A plain `git pull` on the hub before its .env is rewritten would start with no data
    folder, login or phone, and say nothing. So it stops, and says what to do."""
    config.refuse_old_names()  # nothing old: goes on
    monkeypatch.setenv(f"{OLD.upper()}_HUB", "http://hub")
    monkeypatch.setenv(f"{OLD.upper()}_DATA_DIR", "/data")
    with pytest.raises(SystemExit, match=f"{OLD.upper()}_DATA_DIR, {OLD.upper()}_HUB in .env"):
        config.refuse_old_names()


def test_every_entry_point_checks_for_old_names():
    assert "config.refuse_old_names()" in (ROOT / "src/wattsitter/cli.py").read_text()
    assert "config.refuse_old_names()" in (ROOT / "src/wattsitter/app.py").read_text()


def _old_app_db(path: Path, why: dict[int, str]) -> None:
    db = store.connect(path)
    store.add_site(db, name="home", tz="Asia/Colombo")
    store.plug_seen(db, site_id=1, mac="AA", name="Plug-6", ip="192.0.2.1", timers_on=True, now=NOW)
    store.save_card(db, site_id=1, mac="AA", card=Card(why=why), now=NOW)
    db.execute("PRAGMA user_version = 20")
    db.commit()
    db.close()


def test_the_apps_own_timer_notes_take_the_new_name_once(tmp_path):
    ours = f"set by {OLD_NAME} after your tap: off at 01:30, on at 07:00"
    moved = f"moved to 07:30 by {OLD_NAME} after your tap (was 07:00)"
    mine = f"my own note about {OLD_NAME}"
    _old_app_db(tmp_path / "app.db", {10: ours, 11: moved, 3: mine})
    for _ in range(2):  # a second start changes nothing more
        db = store.connect(tmp_path / "app.db")
        why = store.load_card(db, mac="AA").why
        assert why[10] == "set by Wattsitter after your tap: off at 01:30, on at 07:00"
        assert why[11] == "moved to 07:30 by Wattsitter after your tap (was 07:00)"
        assert why[3] == mine  # the owner's own words stay
        assert db.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION
        db.close()


def test_a_card_with_no_notes_is_left_alone(tmp_path):
    _old_app_db(tmp_path / "app.db", {})
    db = store.connect(tmp_path / "app.db")
    row = db.execute("SELECT why FROM cards WHERE plug_mac = 'AA'").fetchone()
    assert json.loads(row[0]) == {}


# The old name may stay only where it is history: the research system, past releases, the
# migration that rewrites old notes, and the ADR that records the rename.
HISTORY = ("CHANGELOG.md", "docs/", "README.md", "plan.md")
KEPT = re.compile(r"after your tap|ADR-013")  # old notes (schema 21) and the old-name guard


def test_no_old_name_is_left_in_code_images_ci_or_scripts():
    ls = ["git", "ls-files", "--cached", "--others", "--exclude-standard"]
    files = subprocess.run(ls, cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    found = []
    for name in files:
        path = ROOT / name
        if name.startswith(HISTORY) or not path.is_file() or path.suffix in (".gz", ".png"):
            continue
        if OLD in name.lower():
            found.append(name)
        for n, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
            if OLD in line.lower() and not KEPT.search(line):
                found.append(f"{name}:{n}: {line.strip()[:80]}")
    assert not found, "\n".join(found)


@pytest.mark.parametrize("doc", ["README.md", "docs/setup.md"])
def test_the_how_to_docs_use_the_new_name(doc):
    text = (ROOT / doc).read_text()
    assert "wattsitter" in text.lower()
    lines = [x for x in text.splitlines() if OLD in x.lower() and "research" not in x.lower()]
    assert not lines, lines

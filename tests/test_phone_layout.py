"""Phone layout and small fixes. Run details are chips, not words
joined by dots; the watch-only end date starts at tomorrow; a Devices row says its timer is
the next one and what "+1" means."""

from datetime import timedelta

from tests.test_activity import call
from tests.test_app import NOW
from tests.test_devices_web import OFF1, ON730, reading
from wattsitter import store


def flat(text: str) -> str:
    return " ".join(text.split())


def test_a_run_row_shows_its_details_as_chips(client):
    c, db, _ = client
    call(db, NOW - timedelta(minutes=50), "event:1", tin=5000, tout=900, ms=4200)
    rows = flat(c.get("/activity").text).split(">Today</p>")[1]
    bits = rows[rows.index('<span class="bits" aria-hidden="true">') :]
    bits = bits[: bits.index("</span></span>") + len("</span>")]
    for chip in ("Haiku", "5.9 k tok", "4.2 s", "$0.001"):
        assert f"{chip}</span>" in bits, chip
    assert " · " not in bits
    assert '<span class="sr">Haiku · 5.9 k tok · 4.2 s · $0.001</span>' in rows  # read once


def test_the_end_date_starts_at_tomorrow(signed_in):
    c, _, _ = signed_in
    page = flat(c.get("/settings").text)
    assert 'id="until" type="date" name="until" value="2026-11-03"' in page  # NOW: 2 Nov
    assert "Not set yet: it stays on until you Save a day." in page


def test_a_row_says_next_and_more(client):
    c, db, _ = client
    store.save_timers(db, site_id=1, mac="AA", now=NOW, timers=[ON730, OFF1])
    reading(0.2)
    page = flat(c.get("/setup").text)
    assert "Next: " in page
    assert '<span class="more">+1<span class="sr"> more timer</span></span>' in page  # fits 320 px

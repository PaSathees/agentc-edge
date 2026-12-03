"""F5: Patterns answers "which device used most yesterday", the energy per day has a grid,
value labels and today marked, "today vs usual" is plainer, and the explainers sit behind
an i button (Phase 6 UI fixes, T2)."""

from datetime import date

from tests.test_app import client  # noqa: F401 (the fixture)
from tests.test_patterns_web import fill, flat, fresh, past  # noqa: F401 (fresh: autouse)
from wattsitter.web import patterns as webpatterns


def card(page: str, title: str) -> str:
    start = page.index(f">{title}</h2>")
    return page[start : page.index("</article>", start)]


def test_yesterday_by_device_names_the_biggest_first(client):  # noqa: F811
    c, _, _ = client
    fill()  # Desk 2 (Plug-1) 0.48 kWh a day, Plug-2 (not seen by the app: its plug name) 0.40
    got = card(flat(c.get("/patterns").text), "Yesterday by device")
    assert "Desk 2 used the most yesterday (1 Nov): 0.48 kWh." in got
    assert got.index("Desk 2") < got.index("Plug-2") and "0.40" in got
    assert 'role="img" aria-label="Energy by device yesterday, 1 Nov.' in got


def test_yesterday_with_no_readings_says_so():
    got = webpatterns.yesterday(past([4.0] * 3), date(2026, 11, 20), {})
    assert got == {"bars": [], "said": "No readings for yesterday, 19 Nov.", "day": "19 Nov"}


def test_energy_per_day_has_a_grid_and_labels_today(client):  # noqa: F811
    c, _, _ = client
    fill()
    got = card(flat(c.get("/patterns").text), "Energy per day")
    assert got.count('class="pt-grid"') == got.count('class="pt-tick"') >= 2
    assert '<span class="pt-val today"' in got and ">today<" in got
    assert '<span class="pt-val"' in got  # the biggest day has its number too


def test_today_vs_usual_is_plainer(client):  # noqa: F811
    c, _, _ = client
    fill()
    got = card(flat(c.get("/patterns").text), "Today against a usual day")
    assert "a usual day</span>" in got and "most days fall here</span>" in got
    assert "percentile" not in got.split('<details class="pt-info">')[0]


def test_explainers_sit_behind_an_i_button(client):  # noqa: F811
    c, _, _ = client
    fill()
    page = flat(c.get("/patterns").text)
    assert page.count('<details class="pt-info">') >= 3
    assert page.count('<summary aria-label="About this chart">') >= 3
    info = page[page.index('<details class="pt-info">') :]
    assert "The shaded area" in info[: info.index("</details>")]


def test_a_part_day_yesterday_says_so():
    digest = past([4.0] * 3, quarters=20)  # the logger missed most of each day
    got = webpatterns.yesterday(digest, date(2026, 11, 4), {})
    assert got["said"] == (
        "Plug-1 used the most yesterday (3 Nov): 4.0 kWh. Part day: some readings are missing."
    )

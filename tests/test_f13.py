"""F13: one layout everywhere. A row's text never gets squeezed by its buttons; a chart's
i button sits beside its title; every Back link looks the same; the Log tab has a log icon."""

import re
from pathlib import Path

from tests.test_activity import flat
from tests.test_app import client  # noqa: F401 (the fixture)
from tests.test_patterns_web import fill
from wattsitter.web import deps, icons

WEB = Path(deps.__file__).parent
CSS = (WEB / "static" / "app.css").read_text()


def test_the_log_tab_has_a_log_icon_not_a_pulse(client):  # noqa: F811
    c, _, _ = client
    page = flat(c.get("/").text)
    tabs = page.split('class="tabbar"')[1].split("</nav>")[0]
    side = page.split('class="side"')[1].split("</nav>")[0]
    for nav in (tabs, side):
        assert icons.PATHS["log"] in nav and icons.PATHS["activity"] not in nav


def test_a_rows_text_keeps_a_minimum_width_and_its_buttons_wrap_below():
    rule = CSS.split("/* F13 rows")[1].split("}")[0]
    for row in (".row", ".done-row", ".trow", ".hrow", ".notice", ".change-row"):
        assert f"{row} > .main" in rule, row
    assert "flex: 1 1 var(--text-min)" in rule
    assert re.search(r"--text-min:\s*\d+px", CSS)
    wrap = CSS.split("/* F13 wrap")[1].split("}")[0]
    assert "flex-wrap: wrap" in wrap and ".done-row" in wrap and ".rows .row" in wrap


def test_each_chart_head_keeps_its_i_button_beside_the_title(client):  # noqa: F811
    c, _, _ = client
    fill()
    page = flat(c.get("/patterns").text)
    assert page.count('<div class="pt-head"><div class="pt-title">') == 6
    assert page.count('</span></div><details class="pt-info">') == 3  # i comes after the title


def test_every_back_link_looks_the_same():
    for page in sorted((WEB / "templates").glob("*.html")):
        for link in re.findall(r"<a [^>]*>[^<]*(?:<span[^>]*>‹</span>)?\s*Back</a>",
                               page.read_text()):  # fmt: skip
            assert link.startswith('<a class="back" '), (page.name, link)
            assert '<span aria-hidden="true">‹</span> Back</a>' in link, (page.name, link)
    rules = [r for r in re.findall(r"([^{}]*\.back\b[^{]*)\{", CSS) if ".back" in r]
    assert len(rules) == 1, rules  # one rule styles every Back link

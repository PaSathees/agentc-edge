"""One layout everywhere. A row's text never gets squeezed by its buttons; a chart's
i button sits beside its title; every Back link looks the same; the Log tab has a log icon."""

import re
from pathlib import Path

from tests import test_plan_web as plan_t
from tests.test_activity import flat
from tests.test_patterns_web import fill
from wattsitter.web import deps, icons

WEB = Path(deps.__file__).parent
CSS = (WEB / "static" / "app.css").read_text()
COMPONENTS = (WEB / "static" / "components.css").read_text()


def test_logs_have_a_log_icon_not_a_pulse(client):
    c, _, _ = client
    page = flat(c.get("/").text)
    top = page.split('<a class="top-ic logs"')[1].split("</a>")[0]
    side = page.split('class="nav nav-end"')[1].split("</a>")[0]
    for link in (top, side):
        assert icons.PATHS["log"] in link and icons.PATHS["activity"] not in link


def test_a_rows_text_keeps_a_minimum_width_and_its_buttons_wrap_below():
    rule = CSS.split("/* F13 rows")[1].split("}")[0]
    for row in (".row", ".done-row", ".trow", ".hrow", ".notice", ".change-row"):
        assert f"{row} > .main" in rule, row
    assert "flex: 1 1 var(--text-min)" in rule
    assert re.search(r"--text-min:\s*\d+px", CSS)
    wrap = CSS.split("/* F13 wrap")[1].split("}")[0]
    assert "flex-wrap: wrap" in wrap and ".done-row" in wrap and ".rows .row" in wrap


def test_each_chart_head_keeps_its_i_button_beside_the_title(client):
    c, _, _ = client
    fill()
    page = flat(c.get("/patterns").text)
    assert page.count('<div class="pt-head"><h3>') == 6
    assert page.count('</h3><span class="pt-tools">') == 6  # the i and the table, after it
    assert page.count('<details class="pt-info pt-nums">') == 6


def test_every_back_link_looks_the_same():
    for page in sorted((WEB / "templates").glob("*.html")):
        for link in re.findall(r"<a [^>]*>[^<]*(?:<span[^>]*>‹</span>)?\s*Back</a>",
                               page.read_text()):  # fmt: skip
            assert link.startswith('<a class="back" '), (page.name, link)
            assert '<span aria-hidden="true">‹</span> Back</a>' in link, (page.name, link)
    rules = [r for r in re.findall(r"([^{}]*\.back\b[^{]*)\{", CSS) if ".back" in r]
    assert len(rules) == 1, rules  # one rule styles every Back link


def test_a_done_timer_move_says_what_and_when_on_their_own_lines(home):
    c, *_ = home
    plan_t.tap(c, 1, "do")
    p = flat(plan_t.page(c))
    row = p[p.index('<p class="grp" id="earlier">Earlier</p>') :].split("</section>")[0]
    caption = row.split('<span class="caption lines">', 1)[1].split("</span></span>")[0]
    assert "→" not in caption and "·" not in caption
    assert '<span class="said">On at 07:30, was 06:00</span>' in caption
    assert caption.endswith("<span>Done 02 Nov")  # no undo line: the button goes when it ends
    assert 'aria-label="Undo, until Tue 03 Nov 07:00"' in row  # a screen reader still hears it


def test_needs_you_centres_its_button_on_a_phone():
    phone = CSS.split("/* F13 centre")[1].split("\n}\n")[0]
    assert "@media (max-width: 560px)" in phone and ".needs-you .rows .row" in phone
    assert "flex-basis: 100%" in phone and "justify-content: center" in phone


def test_the_home_name_never_breaks_inside_the_word():
    """A 320 px iPhone (Display Zoom) has 88 px beside the logo and the top icons: there the
    name and logo shrink so "Wattsitter" fits on one line, and it never breaks mid-word."""
    rule = CSS.split(".brandline {")[1].split("}")[0]
    assert "white-space: nowrap" in rule and "overflow-wrap: normal" in rule
    narrow = CSS.split("@media (max-width: 359px)")[1].split("\n}")[0]
    assert re.search(r"\.brandline \{[^}]*font-size: 20px", narrow)
    assert re.search(r"\.brandline img \{[^}]*width: 28px; height: 28px", narrow)


def test_phone_rows_keep_their_right_side_in_one_piece():
    """At 320 px: a device row keeps one line for the name (watts over the switch), a
    setting's value keeps its lock, and a choice's label never breaks."""
    assert re.search(r"\.devlist \.row \{[^}]*flex-wrap: nowrap", CSS)
    assert re.search(r"\.devlist \.row > \.end \{[^}]*flex-direction: column", CSS)
    assert re.search(r"\.row > \.end \{[^}]*display: flex", CSS)
    pick = CSS.split(".seg.pick label {")[1].split("}")[0]
    assert "white-space: nowrap" in pick and "padding: 0 8px" in pick


def test_no_text_box_is_under_16_px_so_an_iphone_never_zooms_in():
    """iPhone Safari zooms the page into any box with text under 16 px, and the page jumps."""
    for box in (".in {", ".settings .input {", ".field {", ".pt-date {", ".login input {",
                "footer.msgbar textarea {"):  # fmt: skip
        rule = (CSS + COMPONENTS).split(box)[1].split("}")[0]
        size = re.search(r"font: \d+ (\d+)px", rule)
        assert size and int(size[1]) >= 16, box


def test_a_chat_holds_still_while_typing_on_a_phone():
    """The chat is pinned to the part of the screen the keyboard leaves, and the tab bar
    hides while the message box is in use, so nothing jumps."""
    page = CSS.split("body.chat-page {")[1].split("}")[0]
    assert "position: fixed" in page and "top: var(--seen-top, 0)" in page
    assert re.search(r"body\.chat-page\.typing \.tabbar \{[^}]*display: none", CSS)

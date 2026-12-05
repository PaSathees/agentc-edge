"""A model's reply reads as text, not marks: bold, lists and paragraphs become HTML, and
everything else stays escaped, so a reply can never add a link or a script."""

from wattsitter.web.fmt import rich


def test_bold_and_a_list_as_the_model_writes_them():
    text = ("Here are the timers:\n- **MacBook charger:** on at 07:30, Monday to Friday\n"
            "- **Desk 1:** on at 07:30")  # fmt: skip
    assert str(rich(text)) == (
        "<p>Here are the timers:</p><ul>"
        "<li><strong>MacBook charger:</strong> on at 07:30, Monday to Friday</li>"
        "<li><strong>Desk 1:</strong> on at 07:30</li></ul>"
    )


def test_numbered_steps_and_star_bullets():
    assert str(rich("1. Open Plan\n2. Tap Do it\n* done")) == (
        "<ol><li>Open Plan</li><li>Tap Do it</li></ol><ul><li>done</li></ul>"
    )


def test_lines_keep_their_breaks_and_a_blank_line_starts_a_paragraph():
    assert str(rich("One\ntwo\n\nThree")) == "<p>One<br>two</p><p>Three</p>"


def test_a_heading_is_a_bold_line():
    assert str(rich("## Today\nAll quiet.")) == "<p><strong>Today</strong></p><p>All quiet.</p>"


def test_html_and_links_stay_text():
    out = str(rich('**<b>x</b>** <script>alert(1)</script> [a](http://e.x) <a href="y">'))
    assert "<script>" not in out and "<a " not in out and "<b>" not in out
    assert "<strong>&lt;b&gt;x&lt;/b&gt;</strong>" in out and "&lt;script&gt;" in out


def test_a_lone_star_stays():
    assert str(rich("2 * 3 = 6 and **open")) == "<p>2 * 3 = 6 and **open</p>"


def test_text_after_a_list_ends_the_list():
    assert str(rich("- one\nThat is all.")) == "<ul><li>one</li></ul><p>That is all.</p>"

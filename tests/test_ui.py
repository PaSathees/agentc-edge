"""UI v2 foundation (Phase 7 S1): design tokens become CSS, and every page shares one shell."""

import json
import re
from pathlib import Path

from wattsitter.web import tokens

WEB = Path(tokens.__file__).parent
# Classes made in templates from data: kind-{look}, st-{status}, the month's state
MADE = re.compile(r"kind-\w+|st-\w+|at-risk|off-track")

SMALL = {
    "color": {
        "themes": [{"id": "light"}, {"id": "dark"}],
        "tokens": [
            {"name": "ground", "value": {"light": "#ffffff", "dark": "#111111"}},
            {"name": "lime", "value": "#c8f169"},
            {"name": "trace", "value": "{lime}"},
        ],
    },
    "type": {"families": {"sans": '"Inter", system-ui'}},
    "spacing": {"tokens": [{"name": "space-1", "value": "4px"}]},
    "shadow": {"tokens": [{"name": "pop", "value": {"light": "0 1px red", "dark": "0 2px red"}}]},
}


def test_tokens_become_css_with_light_first_and_dark_twice():
    css = tokens.css(SMALL)
    light, media, toggle = css.split(":root", 3)[1:]
    assert "--ground: #ffffff;" in light and "--lime: #c8f169;" in light
    assert "--trace: var(--lime);" in light  # an alias follows its token in every theme
    assert '--font-sans: "Inter", system-ui;' in light and "--space-1: 4px;" in light
    assert "--pop: 0 1px red;" in light and "color-scheme: light;" in light
    for dark in (media, toggle):
        assert "--ground: #111111;" in dark and "--pop: 0 2px red;" in dark
        assert "--lime" not in dark and "color-scheme: dark;" in dark
    assert media.startswith(':not([data-theme="light"])') and "prefers-color-scheme: dark" in css
    assert toggle.startswith('[data-theme="dark"]')


def test_the_served_tokens_css_is_made_from_the_design_tokens():
    """Change design/tokens.json, then run `uv run python -m wattsitter.web.tokens`."""
    made = tokens.css(json.loads(tokens.SOURCE.read_text()))
    assert tokens.OUT.read_text() == made


def test_main_writes_the_file(tmp_path):
    src, out = tmp_path / "t.json", tmp_path / "t.css"
    src.write_text(json.dumps(SMALL))
    tokens.main(src, out)
    assert out.read_text() == tokens.css(SMALL)


def test_every_page_loads_the_tokens_the_components_and_the_icon(client):
    c, _, _ = client
    page = c.get("/").text
    for f in ("tokens.css", "components.css", "app.css", "favicon.svg", "logo.svg"):
        assert f"/static/{f}" in page, f
        assert c.get(f"/static/{f}").status_code == 200, f
    assert "<title>Home · Wattsitter</title>" in page


def test_the_sign_in_page_has_no_tabs(client):
    c, _, _ = client
    page = c.get("/login").text
    assert 'class="tabbar"' not in page and 'class="side"' not in page
    assert "Wattsitter" in page


def test_css_links_carry_a_stamp_that_changes_with_the_files(client, tmp_path):
    from wattsitter.web import deps

    c, _, _ = client
    assert f"/static/app.css?v={deps.asset_stamp(deps.WEB / 'static')}" in c.get("/").text
    (tmp_path / "a.css").write_text("a {}")
    before = deps.asset_stamp(tmp_path)
    (tmp_path / "a.css").write_text("a { color: red }")
    assert deps.asset_stamp(tmp_path) != before and len(before) == 10


def test_the_chat_script_carries_the_stamp_and_scripts_change_it(client, tmp_path):
    from wattsitter.web import deps

    c, _, _ = client
    stamp = deps.asset_stamp(deps.WEB / "static")
    assert f"/static/chat.js?v={stamp}" in c.get("/ask").text
    (tmp_path / "a.js").write_text("a()")
    before = deps.asset_stamp(tmp_path)
    (tmp_path / "a.js").write_text("b()")
    assert deps.asset_stamp(tmp_path) != before


def test_every_css_class_is_used():
    """A rule for a class no page uses is dead weight: delete the rule with the markup."""
    used = "".join(
        f.read_text() for f in WEB.parent.rglob("*") if f.suffix in {".html", ".js", ".py"}
    )
    for sheet in ("app.css", "components.css"):
        rules = re.sub(
            r"/\*.*?\*/|\{[^{}]*\}", "", (WEB / "static" / sheet).read_text(), flags=re.S
        )
        for name in set(re.findall(r"\.([a-zA-Z][\w-]*)", rules)):
            word = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")
            assert MADE.fullmatch(name) or word.search(used), f"{sheet}: .{name} is not used"

"""Fonts from the hub itself (S8 part A): no page asks another server for anything."""

import base64
import hashlib
import json
import re

from tests.test_app import client  # noqa: F401 (a fixture)
from wattsitter.web import deps, tokens

STATIC = deps.WEB / "static"
FONTS = STATIC / "fonts"
DESIGN = json.loads(tokens.SOURCE.read_text())
# Any address with a host. The SVG namespace is a name, never fetched.
OUTSIDE = re.compile(r"(?:https?:)?//(?!www\.w3\.org/)[a-z0-9.-]+\.[a-z]{2,}", re.I)


def test_a_font_in_the_tokens_becomes_a_font_face():
    small = {
        "color": {"themes": [{"id": "light"}], "tokens": []},
        "type": {"fonts": [{"family": "Inter", "file": "inter.woff2", "weight": "400 700"}]},
    }
    css = tokens.css(small)
    face = css[css.index("@font-face") : css.index(":root")]
    assert 'font-family: "Inter";' in face and "font-weight: 400 700;" in face
    assert 'src: url("fonts/inter.woff2") format("woff2");' in face
    assert "font-display: swap;" in face and "font-style: normal;" in face


def test_every_family_has_its_font_and_the_hub_serves_it(client):  # noqa: F811
    c, _, _ = client
    css = (STATIC / "tokens.css").read_text()
    files = {f["family"]: f["file"] for f in DESIGN["type"]["fonts"]}
    for stack in DESIGN["type"]["families"].values():
        first = stack.split(",")[0].strip().strip('"')
        assert first in files, first
        assert f'font-family: "{first}";' in css, first
    for name in files.values():
        r = c.get(f"/static/fonts/{name}")
        assert (r.status_code, r.headers["content-type"]) == (200, "font/woff2"), name
        assert r.content[:4] == b"wOF2", name


def test_each_font_matches_its_recorded_hash_and_has_its_licence():
    recorded = (STATIC / "README.md").read_text()
    names = sorted(p.name for p in FONTS.glob("*.woff2"))
    assert names == sorted(f["file"] for f in DESIGN["type"]["fonts"])
    for name in names:
        got = base64.b64encode(hashlib.sha256((FONTS / name).read_bytes()).digest()).decode()
        assert f"`{got}`" in recorded, name
        licence = FONTS / name.replace(".woff2", ".OFL.txt")
        assert "SIL Open Font License, Version 1.1" in licence.read_text(), name


def test_no_template_style_or_script_names_another_server():
    files = [*(deps.WEB / "templates").glob("*.html"), *STATIC.glob("*.css")]
    files += [p for p in STATIC.glob("*.js") if p.name not in ("htmx.min.js", "sse.js")]
    files += [*STATIC.glob("*.svg")]
    for f in files:
        found = OUTSIDE.findall(f.read_text())
        assert not found, f"{f.name}: {found}"


def test_no_page_names_another_server(client):  # noqa: F811
    c, _, _ = client
    for path in ("/", "/login", "/setup", "/activity", "/plan", "/ask", "/settings"):
        page = c.get(path).text
        assert not OUTSIDE.findall(page), path
        assert "googleapis" not in page and "gstatic" not in page, path


def test_pages_preload_the_body_font(client):  # noqa: F811
    c, _, _ = client
    for path in ("/", "/login"):
        page = c.get(path).text
        assert ('<link rel="preload" href="/static/fonts/inter.woff2" as="font"'
                ' type="font/woff2" crossorigin>') in page, path  # fmt: skip

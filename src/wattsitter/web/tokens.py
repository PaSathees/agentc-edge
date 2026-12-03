"""Design tokens (design/tokens.json, from the Wattsitter design system) as CSS variables.

The page reads static/tokens.css; this module writes it. Light values go on :root; the
dark ones go twice: under the phone's dark setting, and under data-theme="dark" so a
switch in the app can win either way. Each font in `type.fonts` gets an @font-face for its
file in static/fonts, so the pages never ask another server for a font. A test fails
when the file is out of date: run `uv run python -m wattsitter.web.tokens` after changing
design/tokens.json.
"""

import json
import sys
from pathlib import Path
from typing import Any

SOURCE = Path(__file__).resolve().parents[3] / "design" / "tokens.json"
OUT = Path(__file__).parent / "static" / "tokens.css"
HEAD = "/* Made from design/tokens.json by wattsitter.web.tokens. Do not edit by hand. */\n"
THEMED = ("color", "shadow")  # families whose values can differ by theme


def css(tokens: dict[str, Any]) -> str:
    """The CSS for a tokens object in the design system's shape."""
    themes = [t["id"] for t in tokens["color"]["themes"]]
    first, rest = themes[0], themes[1:]
    base = [f"color-scheme: {first};"]
    base += [_line(t, _value(t["value"], first)) for t in _themed(tokens)]
    base += [f"--font-{k}: {v};" for k, v in tokens.get("type", {}).get("families", {}).items()]
    for family, body in tokens.items():
        if family not in (*THEMED, "type") and isinstance(body, dict) and "tokens" in body:
            base += [_line(t, t["value"]) for t in body["tokens"]]
    out = [HEAD, *map(_face, tokens.get("type", {}).get("fonts", [])), _block(":root", base)]
    for theme in rest:
        lines = [f"color-scheme: {theme};"]
        lines += [_line(t, t["value"][theme]) for t in _themed(tokens)
                  if isinstance(t["value"], dict) and theme in t["value"]]  # fmt: skip
        if theme == "dark":
            inner = _block(':root:not([data-theme="light"])', lines, indent="  ")
            out.append(f"@media (prefers-color-scheme: dark) {{\n{inner}}}\n")
        out.append(_block(f':root[data-theme="{theme}"]', lines))
    return "".join(out)


def main(source: Path = SOURCE, out: Path = OUT) -> None:
    """Write the CSS file from the tokens file."""
    out.write_text(css(json.loads(source.read_text())))


def _face(font: dict[str, str]) -> str:
    """One font file, shown with the fallback font until it loads (swap)."""
    return _block("@font-face", [
        f'font-family: "{font['family']}";', "font-style: normal;",
        f"font-weight: {font['weight']};", "font-display: swap;",
        f'src: url("fonts/{font['file']}") format("woff2");'])  # fmt: skip


def _themed(tokens: dict[str, Any]) -> list[dict[str, Any]]:
    return [t for family in THEMED for t in tokens.get(family, {}).get("tokens", [])]


def _value(value: str | dict[str, str], theme: str) -> str:
    return value if isinstance(value, str) else value[theme]


def _line(token: dict[str, Any], value: str) -> str:
    if value.startswith("{") and value.endswith("}"):
        value = f"var(--{value[1:-1]})"  # an alias follows its token in every theme
    return f"--{token['name']}: {value};"


def _block(selector: str, lines: list[str], indent: str = "") -> str:
    body = "".join(f"{indent}  {line}\n" for line in lines)
    return f"{indent}{selector} {{\n{body}{indent}}}\n"


if __name__ == "__main__":  # pragma: no cover (run by hand after a token change)
    main(*map(Path, sys.argv[1:3]))

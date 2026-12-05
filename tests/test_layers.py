"""The package's layers stay the right way up (docs/develop.md, "Layers").

Pages (web/) sit on top and nothing below imports them; only app.py wires them in. No
module imports another that imports it back, at load time or later.
"""

import ast
from pathlib import Path

import wattsitter

ROOT = Path(wattsitter.__file__).parent


def imports() -> dict[str, set[str]]:
    """Each module's name, and the wattsitter modules it imports anywhere in its code."""
    names = {
        ".".join(f.relative_to(ROOT.parent).with_suffix("").parts).removesuffix(".__init__"): f
        for f in ROOT.rglob("*.py")
    }
    out: dict[str, set[str]] = {}
    for name, f in names.items():
        got: set[str] = set()
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("wattsitter"):
                mod = node.module or ""
                got |= {
                    f"{mod}.{a.name}" if f"{mod}.{a.name}" in names else mod for a in node.names
                }
            elif isinstance(node, ast.Import):
                got |= {a.name for a in node.names if a.name.startswith("wattsitter")}
        out[name] = got - {name, "wattsitter"}
    return out


def test_nothing_below_the_pages_imports_them():
    for name, got in imports().items():
        if not name.startswith(("wattsitter.web", "wattsitter.app")):
            assert not {g for g in got if g.startswith("wattsitter.web")}, name


def test_no_import_loops():
    graph = imports()

    def reaches(start: str, goal: str, seen: set[str]) -> bool:
        for nxt in graph.get(start, set()) - seen:
            seen.add(nxt)
            if nxt == goal or reaches(nxt, goal, seen):
                return True
        return False

    loops = [name for name in graph if reaches(name, name, set())]
    assert not loops, loops

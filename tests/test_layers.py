"""The package's layers stay the right way up (docs/develop.md, "Layers").

Four layers, top first: the ways in (app, cli), the pages (web/), the AI work (jobs, evals,
agents/), then plain code. A module imports only its own layer or lower. No module imports
another that imports it back, at load time or later.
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


def layer(name: str) -> int:
    """1 is the top. Plain code (maths, rules, data, the plugs, the model's door) is 4."""
    short = name.removeprefix("wattsitter.")
    if short in ("app", "cli"):
        return 1
    if short.startswith("web"):
        return 2
    return 3 if short in ("jobs", "evals") or short.startswith("agents") else 4


def test_no_module_imports_a_layer_above_it():
    up = [f"{m} -> {d}" for m, got in imports().items() for d in got if layer(d) < layer(m)]
    assert not up, up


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


# energy.db: the logger writes it, readings.py reads it. evals.py builds a small one in memory.
SQL_HOMES = ("store/", "readings.py", "logger.py", "evals.py")


def test_sql_runs_only_in_the_store_and_the_readings():
    found = [
        str(f.relative_to(ROOT))
        for f in ROOT.rglob("*.py")
        if ".execute(" in f.read_text() and not str(f.relative_to(ROOT)).startswith(SQL_HOMES)
    ]
    assert not found, found

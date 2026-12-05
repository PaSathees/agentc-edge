"""docs/trace.md stays true: a row for every requirement, and only tests that exist."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
STATUS = {"built", "partly", "hub", "later", "dropped"}


def rows() -> dict[str, tuple[str, list[str]]]:
    """Each row's ID, its status and the tests it names."""
    out = {}
    for line in (ROOT / "docs/trace.md").read_text().splitlines():
        cells = [c.strip() for c in line.split("|")[1:-1]]
        if cells and re.fullmatch(r"N?FR-\d\d", cells[0]):
            out[cells[0]] = (cells[1], re.findall(r"test_\w+\.py::test_\w+", cells[2]))
    return out


def asked() -> dict[str, str]:
    """Each FR and NFR in requirements.md, with M (must) or S (should) where it says."""
    text = (ROOT / "docs/requirements.md").read_text()
    return {m[1]: m[2] or "" for m in re.finditer(r"^- (N?FR-\d\d)(?: \[([MS])\])?", text, re.M)}


def test_every_requirement_has_one_row_with_a_known_status():
    got = rows()
    assert sorted(got) == sorted(asked())
    assert {status for status, _ in got.values()} <= STATUS


def test_every_test_named_exists():
    names = {
        f"{f.name}::{node.name}"
        for f in (ROOT / "tests").glob("test_*.py")
        for node in ast.parse(f.read_text()).body
        if isinstance(node, ast.FunctionDef)
    }
    named = {t for _, tests in rows().values() for t in tests}
    assert named <= names, sorted(named - names)


def test_every_built_must_have_names_a_test():
    musts = [i for i, level in asked().items() if level == "M"]
    bare = [i for i in musts if rows()[i][0] == "built" and not rows()[i][1]]
    assert not bare, bare

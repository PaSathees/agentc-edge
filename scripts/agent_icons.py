"""Make the four agents' animals as 192 px PNGs for phone pushes (ntfy's "icon"), from the
SVGs in web/templates/_agent.html, so the push and the app show the same animal.

Run again after the animals change: uv run python scripts/agent_icons.py
Needs rsvg-convert (brew install librsvg).
"""

import re
import subprocess
import tempfile
from pathlib import Path

WEB = Path(__file__).parent.parent / "src" / "wattsitter" / "web"
SIZE = 192
SVG = "http://www.w3.org/2000/svg"


def main() -> None:
    macro = (WEB / "templates" / "_agent.html").read_text()
    parts = re.split(r"\{%-\s*(?:if|elif) name == \"(\w+)\"\s*-%\}|\{%-\s*else\s*-%\}", macro)
    names = ["housemate", "planner", "assistant", "hub"]
    shapes = [p.strip() for p in parts[2::2]]  # after each condition: that animal's shapes
    shapes[-1] = shapes[-1].split("{%- endif")[0].strip()
    with tempfile.TemporaryDirectory() as tmp:
        for name, body in zip(names, shapes, strict=True):
            svg = Path(tmp) / f"{name}.svg"
            svg.write_text(f'<svg xmlns="{SVG}" viewBox="0 0 64 64">{body}</svg>')
            out = WEB / "static" / "agents" / f"{name}.png"
            subprocess.run(["rsvg-convert", "-w", str(SIZE), "-h", str(SIZE), "-o", str(out),
                            str(svg)], check=True)  # fmt: skip
            print(out)


if __name__ == "__main__":
    main()

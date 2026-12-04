"""A saved AI call laid out to read (F10): each part of the prompt, input and output is a
block with a label (System, Tools, Sent to the AI, AI, Calls a tool, Tool result). Words keep
their own line breaks; JSON is indented, with keys, strings and numbers in their own colour.
"""

import json
import re
from typing import Any

from markupsafe import Markup, escape

ROLE = {"user": "Sent to the AI", "assistant": "AI"}
TOKEN = re.compile(
    r'("(?:\\.|[^"\\])*")(\s*:)?'  # a string, and a ":" if it is a key
    r"|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
)
Block = dict[str, Any]  # who: the label; json: True for code; html: the text, made safe


def load(text: str) -> Any:  # noqa: ANN401 (stored JSON)
    """Stored JSON; the text itself if it is not JSON."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def words(who: str, text: str) -> Block:
    return {"who": who, "json": False, "html": escape(text)}


def code(who: str, value: Any) -> Block:  # noqa: ANN401 (any JSON)
    text = json.dumps(value, indent=2, ensure_ascii=False)
    return {"who": who, "json": True, "html": colour(text)}


def shown(text: str) -> list[Block]:
    """A step's stored text as one block (L6): laid out and coloured when it is JSON."""
    data = load(text)
    return [words("", data) if isinstance(data, str) else code("", data)]


def colour(text: str) -> Markup:
    """JSON with each key, string, true/false/null and number in a span to colour."""
    out, at = [], 0
    for m in TOKEN.finditer(text):
        out.append(escape(text[at : m.start()]))
        if m.group(1):
            kind, said = ("k" if m.group(2) else "s"), m.group(1)
        else:
            kind, said = ("b" if m.group(3) else "n"), m.group(0)
        out.append(Markup('<span class="{}">{}</span>').format(kind, said))
        out.append(escape(m.group(2) or ""))
        at = m.end()
    out.append(escape(text[at:]))
    return Markup("").join(out)


def content(value: Any, who: str) -> list[Block]:  # noqa: ANN401 (stored JSON)
    """A message's content as blocks; thinking is left out."""
    if isinstance(value, str):
        return [words(who, value)]
    if not isinstance(value, list):
        return [code(who, value)]
    out: list[Block] = []
    for b in value:
        kind = b.get("type") if isinstance(b, dict) else None
        if kind == "text":
            out.append(words(who, str(b.get("text", ""))))
        elif kind == "tool_use":
            out.append(code(f"Calls {b.get('name', '?')}", b.get("input", {})))
        elif kind == "tool_result":
            said = b.get("content", "")
            data = load(said) if isinstance(said, str) else said
            shown = words if isinstance(data, str) else code
            out.append(shown("Tool result", data))
        elif kind != "thinking":
            out.append(code(who, b))
    return out


def messages(prompt: str) -> list[Any]:
    """The conversation in a saved prompt; empty if it has none."""
    data = load(prompt)
    found = data.get("messages") if isinstance(data, dict) else None
    return found if isinstance(found, list) else []


def new_input(prompt: str) -> list[Block]:
    """What is new in this call: the last message of the conversation."""
    last = (messages(prompt) or [None])[-1]
    if not isinstance(last, dict):
        return [words("", "(nothing new)")]
    who = ROLE.get(str(last.get("role", "")), "")
    return content(last.get("content", ""), who) or [words("", "(nothing new)")]


def output(saved: str | None) -> list[Block] | None:
    """The reply's words and tool calls; None when the call failed."""
    if saved is None:
        return None
    return content(load(saved), "AI") or [words("", "(no text)")]


def prompt(saved: str) -> list[Block]:
    """The whole prompt: the system words, the tools by name, each message, the rest."""
    data = load(saved)
    if not isinstance(data, dict):
        return [words("", data) if isinstance(data, str) else code("", data)]
    out = content(data.get("system", ""), "System") if data.get("system") else []
    tools = data.get("tools")
    if isinstance(tools, list) and tools:
        names = [str(t.get("name", "?")) if isinstance(t, dict) else "?" for t in tools]
        out.append(words(f"Tools ({len(tools)})", ", ".join(names)))
    for m in messages(saved):
        if isinstance(m, dict):
            role = str(m.get("role", ""))
            out += content(m.get("content", ""), ROLE.get(role, role))
        else:
            out.append(code("", m))
    rest = {k: v for k, v in data.items() if k not in ("system", "tools", "messages")}
    return [*out, code("Settings", rest)] if rest else out

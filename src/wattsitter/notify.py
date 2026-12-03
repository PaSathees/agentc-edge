"""Messages to the owner's phone through ntfy, a push service on the hub.

FR-31: questions reach the phone. A message has at most 3 buttons. A button makes the phone
POST to the hub (on the home network, or over Tailscale) with a token signed by the
secret, so only a real button (or the inbox) can answer. Code builds every message.

Each message shows its agent's animal: on Android as ntfy's "icon" (a PNG the phone fetches
from the hub), on an iPhone as an emoji at the start of the title (ntfy's iPhone app ignores
"icon"). Never both, so Android shows no emoji. A tap opens a signed read link ("click"),
so the app knows it was read (S6b).
"""

import hashlib
import hmac
import json
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol

from wattsitter.config import Owner
from wattsitter.owner import Question

MAX_BUTTONS = 3  # ntfy's limit
NIGHT = {"switch_off_now": "Switch all off", "save_habit": "All normal"}  # one tap for the night
READ_MAX = 20  # a read link names at most this many notices; more open the list
ICONS = Path(__file__).parent / "web" / "static" / "agents"  # {agent}.png, served at /static
EMOJI = {"housemate": "🦉", "planner": "🐿️", "assistant": "🦜", "hub": "🐢"}  # the animals


class NotSent(Exception):
    """ntfy did not take the message. It stays unsent and goes on the next pass."""


@dataclass(frozen=True)
class Button:
    label: str
    url: str
    post: bool = True  # True: the phone POSTs the url (a tap); False: it opens it (a link)


@dataclass(frozen=True)
class Message:
    title: str
    text: str
    buttons: tuple[Button, ...] = ()
    quiet: bool = False  # no sound: a summary, not a question
    agent: str = ""  # housemate, planner or hub: its animal is the push's icon
    click: str = ""  # opened by a tap on the push: a read link (read_url)


class Publish(Protocol):
    def __call__(self, m: Message, /) -> None: ...


def token(secret: str, *parts: object) -> str:
    """A short signature for a button: only the hub, which knows the secret, can make one."""
    text = "/".join(str(p) for p in parts)
    return hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest()[:20]


def valid(secret: str, given: str, *parts: object) -> bool:
    return hmac.compare_digest(token(secret, *parts), given)


def answer_url(hub: str, secret: str, question_id: int, choice: int) -> str:
    return f"{hub}/answer/{question_id}/{choice}/{token(secret, question_id, choice)}"


def undo_url(hub: str, secret: str, write_id: int) -> str:
    """Switch a plug back on after a switch off (audit row write_id)."""
    return f"{hub}/undo/{write_id}/{token(secret, 'undo', write_id)}"


def night_url(hub: str, secret: str, night: date, does: str) -> str:
    return f"{hub}/night/{night}/{does}/{token(secret, night, does)}"


def read_url(hub: str, secret: str, ids: Sequence[int]) -> str:
    """Opening it marks these notices read, then shows the item (GET: a link, not a tap).
    Over READ_MAX: just the list."""
    if len(ids) > READ_MAX:
        return f"{hub}/notifications"
    joined = ",".join(str(i) for i in ids)
    return f"{hub}/n/{joined}/{token(secret, 'read', joined)}"


def icon_url(owner: Owner, agent: str) -> str | None:
    """The agent's animal as the phone reaches it on the hub; None if there is no such PNG,
    so the push goes without one."""
    if not agent or not (ICONS / f"{agent}.png").is_file():
        return None
    return f"{owner.inbox_url}/static/agents/{agent}.png"


def single(q: Question, device: str, *, hub: str, secret: str, click: str = "") -> Message:
    """One question, with its own choices as buttons."""
    buttons = tuple(Button(c.label, answer_url(hub, secret, q.id, n))
                    for n, c in enumerate(q.decision.choices, 1))  # fmt: skip
    return Message(device, q.decision.text, buttons[:MAX_BUTTONS], agent="housemate",
                   click=click)  # fmt: skip


def night(
    items: Sequence[tuple[Question, str, float | None]], *, day: date, hub: str, secret: str,
    click: str = "",
) -> Message:  # fmt: skip
    """The night's questions in one message (FM-07): one line a device, one tap for all.

    items: (question, device, watts now). "Switch all off" and "All normal" act on every
    question that offers them; the inbox has each question on its own.
    """
    lines = [f"{device}: about {w:.0f} W now" if w is not None else f"{device}: no reading now"
             for _, device, w in items]  # fmt: skip
    offered = {c.does for q, _, _ in items for c in q.decision.choices}
    buttons = [Button(label, night_url(hub, secret, day, does))
               for does, label in NIGHT.items() if does in offered]  # fmt: skip
    buttons.append(Button("Open", click or f"{hub}/notifications", post=False))
    n = len(items)
    return Message(f"{n} devices stayed on last night", "\n".join(lines), tuple(buttons),
                   agent="housemate", click=click)  # fmt: skip


def ping(*, hub: str, secret: str, at: str) -> Message:
    """A test message for setting up the phone: a link, and a tap the hub answers."""
    return Message("Wattsitter test", f"Sent {at}. Tap the button: the hub should answer.",
                   (Button("Tap test", f"{hub}/ping/{token(secret, 'ping')}"),
                    Button("Open inbox", f"{hub}/", post=False)), agent="hub")  # fmt: skip


def summary(notes: Sequence[str], click: str = "") -> Message:
    """The day's notes in one quiet message."""
    n = len(notes)
    return Message(f"Today: {n} note{'s' if n > 1 else ''}", "\n".join(f"- {x}" for x in notes),
                   quiet=True, agent="housemate", click=click)  # fmt: skip


def topic(owner: Owner, secret: str) -> str:
    """The ntfy topic: WATTSITTER_TOPIC if set, else made from the secret. ntfy lets anyone who
    knows a topic read it, so the default one is hard to guess."""
    return owner.topic or f"wattsitter-{token(secret, 'topic')[:12]}"


def ntfy(owner: Owner, secret: str, *, timeout_s: float = 10.0,
         phone: Callable[[], str] = lambda: "iphone") -> Publish:  # fmt: skip
    """Publish to the owner's ntfy server as JSON (ntfy's publish-as-JSON form). phone says,
    at each push, "iphone" (the animal as an emoji in the title) or "android" (as the icon)."""
    name = topic(owner, secret)

    def publish(m: Message) -> None:
        actions = [
            {"action": "http", "label": b.label, "url": b.url, "method": "POST", "clear": True}
            if b.post
            else {"action": "view", "label": b.label, "url": b.url}
            for b in m.buttons
        ]
        android = phone() == "android"
        title = m.title if android or m.agent not in EMOJI else f"{EMOJI[m.agent]} {m.title}"
        body = {"topic": name, "title": title, "message": m.text,
                "priority": 2 if m.quiet else 3, "actions": actions}  # fmt: skip
        if android and (icon := icon_url(owner, m.agent)):
            body["icon"] = icon
        if m.click:
            body["click"] = m.click
        req = urllib.request.Request(owner.ntfy_url, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})  # fmt: skip
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                resp.read()
        except OSError as err:
            raise NotSent(f"ntfy at {owner.ntfy_url}: {err!r}") from err

    return publish

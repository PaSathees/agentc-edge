"""F7: the housemate's notes are short, so Home stays easy to read (Phase 6 UI fixes, T2).
The prompt asks for under 20 words; code blocks a note over NOTE_WORDS, and the model gets
one more try. Home shows at most 2 lines of a note; Activity has it in full."""

from tests.test_agent import CARD, DESK, FACTS
from tests.test_app import client  # noqa: F401 (the fixture)
from wattsitter import agent
from wattsitter.agent import Decision, check_decision

LONG = (
    "Desk 2 has been drawing about 5 W since 01:51 and it is usually off at this hour so it"
    " may have been left on by mistake after a late session at the desk tonight."
)


def test_a_long_note_is_blocked_with_its_count():
    assert len(LONG.split()) > agent.NOTE_WORDS
    why = check_decision(Decision("note", LONG, ()), device=DESK, card=CARD, facts=FACTS)
    assert why == f"format: {len(LONG.split())} words; a note is at most {agent.NOTE_WORDS}"


def test_a_short_note_passes():
    d = Decision("note", "Desk 2 drew about 5 W since 01:51.", ())
    assert check_decision(d, device=DESK, card=CARD, facts=FACTS) is None


def test_the_prompt_asks_for_a_short_note():
    assert "A note: one sentence, under 20 words." in agent.SYSTEM
    assert agent.VERSION == "housemate-v7"


def test_home_cuts_a_note_to_two_lines(client):  # noqa: F811
    c, _, _ = client
    assert '<span class="main clamp2">' in c.get("/").text  # F10: a tap opens it all

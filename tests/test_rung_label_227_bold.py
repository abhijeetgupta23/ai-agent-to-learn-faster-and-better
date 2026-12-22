"""#227: a bold help-step label leaves no stray asterisks (found while opening the PR)."""
import json

from src.agent.middleware import parse_turn


def _turn(text: str):
    return parse_turn(json.dumps({"feedback": "", "action": "ask", "rung": 1, "text": text}))


def test_bold_label_goes_with_its_asterisks():
    assert _turn("**Rung 1** — Look at the failing test names.").text == "Look at the failing test names."


def test_bold_text_without_a_label_keeps_its_asterisks():
    assert _turn("Look at **the first** failing test.").text == "Look at **the first** failing test."

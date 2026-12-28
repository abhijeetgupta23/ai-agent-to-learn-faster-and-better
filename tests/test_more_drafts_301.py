"""Fewer lessons without a game (#301): more drafts at once, and a lost bracket is put right in code."""

import json
from pathlib import Path

import pytest

from src import llm
from src.schemas import Play
from src.tools import play_review

GAMES = sorted((Path(__file__).resolve().parents[1] / "evals" / "golden" / "scenes").glob("*.json"))


@pytest.mark.parametrize("path", GAMES, ids=lambda p: p.stem)
@pytest.mark.parametrize("spare", [False, True])
def test_one_bracket_wrong_gives_the_same_game_or_none(path, spare):
    good = json.loads(path.read_text())
    text, whole = json.dumps(good), Play.model_validate(good)
    places = [i for i, c in enumerate(text) if c in "]}"]
    mended = 0
    for i in places:
        broken = text[:i] + text[i] * 2 + text[i + 1:] if spare else text[:i] + text[i + 1:]
        try:
            assert Play.model_validate_json(llm._mended(broken)) == whole
        except ValueError:
            continue
        mended += 1
    assert mended > len(places) / 2


@pytest.mark.parametrize("text", ['{"a": 1}', '{"a": [1, 2]', "no json here", "", '{"a": "it ends in the mid', "[" * 300])
def test_good_json_is_left_alone_and_hopeless_text_ends(text):
    out = llm._mended(text)
    assert out == text or json.loads(out) == {"a": [1, 2]}


def test_a_mended_answer_costs_no_second_call(monkeypatch):
    text, calls = json.dumps(json.loads(GAMES[0].read_text())), []
    at = text.index("]")
    monkeypatch.setattr(llm, "_traced", lambda label, *a, **kw: calls.append(label) or (text[:at] + text[at + 1:], "", {}))
    monkeypatch.setattr(llm.cost, "record", lambda *a: None)
    assert isinstance(llm.complete_json("s", "u", Play, label="generate:play"), Play)
    assert calls == ["generate:play"]


def test_each_part_of_a_lessons_game_gets_three_drafts_at_once():
    assert play_review.WRITERS == 3  # of each of the two parts (#321), so six in all

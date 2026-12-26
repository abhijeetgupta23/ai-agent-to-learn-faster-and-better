"""The automatic player (#246) leans on names in the page. If one is renamed, this says so before a live run does."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLAYER = (ROOT / "scripts" / "play_games.mjs").read_text()
PAGE = (ROOT / "docs" / "visual" / "index.html").read_text()
GAME = (ROOT / "docs" / "visual" / "play.js").read_text()


@pytest.mark.parametrize("name", ["function dispatch(event, p)", "function startSession()", "const DOMAINS =", 'id="domain"', 'id="status"',
                                  'id="feed"', 'id="home"', 'id="start"', 'id="main"', '"lf_learner_id"', '"note-line "'])
def test_the_page_still_has_what_the_player_uses(name):
    assert name in PAGE
    assert re.search(r"[\w-]+", name.split('"')[1] if '"' in name else name.split()[1])[0] in PLAYER


@pytest.mark.parametrize("name", ["play-do", "play-next", "play-stage", "Try again", "Next", "Finish", "Play again"])
def test_the_game_still_has_the_buttons_the_player_presses(name):
    assert name in GAME and name in PLAYER


def test_a_run_by_hand_cannot_start_many_paid_lessons_or_run_what_is_typed():
    text = (ROOT / ".github" / "workflows" / "play-games.yml").read_text()
    assert "workflow_dispatch" in text and "schedule" not in text and "push" not in text
    assert text.count("${{ inputs.topics }}") == 1 and "TOPICS: ${{ inputs.topics }}" in text
    assert '-gt 4' in text

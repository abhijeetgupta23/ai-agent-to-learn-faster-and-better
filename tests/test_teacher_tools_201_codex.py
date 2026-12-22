"""Gates for Codex findings on PR 205 (#201)."""
import pytest

from src.agent.tools import Refused, TurnTools


def test_a_second_check_question_in_one_turn_is_refused():
    # Parallel tool calls both ran before check_pending was saved, so the second
    # question replaced the first the model had already been told was saved.
    sess = {"state": {"lesson_check": {"criteria": ["names the trade-off"]}}}
    tools = TurnTools(sess, "lesson")
    tools._ask_check_question("What does the cache trade away?")
    with pytest.raises(Refused):
        tools._ask_check_question("Why is the cache faster?")
    assert tools.question == "What does the cache trade away?"
    assert tools.effects.count("ask_check_question") == 1


def test_a_retried_attempt_may_ask_again():
    sess = {"state": {"lesson_check": {"criteria": ["names the trade-off"]}}}
    tools = TurnTools(sess, "lesson")
    tools._ask_check_question("What does the cache trade away?")
    tools.reset()
    tools._ask_check_question("Why is the cache faster?")
    assert tools.question == "Why is the cache faster?"

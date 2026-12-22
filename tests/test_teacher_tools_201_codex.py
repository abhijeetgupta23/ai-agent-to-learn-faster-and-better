"""Gates for Codex findings on PR 205 (#201)."""
# ruff: noqa: F811  (tests take imported fixtures as arguments)
import pytest

from src.agent.tools import Refused, TurnTools

from test_course_tutor_186 import MS1, client, hdr, ok, tutor
from test_teacher_tools_201 import (  # noqa: F401  (`_env`, `jev`, `model` are fixtures)
    _bad_request, _env, jev, model, session, turn,
)

LEAK = turn("help", 2, "return ORDERS[x]")


def offers(sid):
    """The saved offers, as the page reads them back on a reload."""
    return ok(client().get(f"/agent/sessions/{sid}", headers=hdr()))["tutor_offers"].get(MS1, [])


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


# ---- Submit stays open after a reload when the tutor could not offer review ----

def test_a_fallback_turn_keeps_review_open_after_a_reload(model, jev):
    sid = session("PASS = 1")
    jev.leak = [0.9, 0.9]
    model.replies = [LEAK, LEAK]
    assert ok(tutor(sid, "stuck"))["fallback"] is True
    assert "offer_review" in offers(sid)


def test_a_failed_tutor_call_keeps_review_open_after_a_reload(model):
    sid = session("PASS = 1")
    model.no_tools_error = _bad_request("invalid temperature")
    assert tutor(sid, "run").status_code == 502
    assert "offer_review" in offers(sid)

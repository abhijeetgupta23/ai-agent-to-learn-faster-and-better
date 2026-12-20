"""Story #140: TeacherTurn shape check + gate middleware. Offline, fake models only."""

import json

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from src.harness import cost


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))


def _turn(action="ask", rung=1, text="What did you try?", feedback="Good start."):
    return json.dumps({"feedback": feedback, "action": action, "rung": rung, "text": text})


class _Fake(GenericFakeChatModel):
    seen: list = []

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        self.seen.append(" ".join(str(m.content) for m in messages))
        return super()._generate(messages, *a, **kw)


def _fake(*contents):
    return _Fake(messages=iter([AIMessage(content=c) for c in contents]), seen=[])


def _state(runs=1, rung_allowed=0):
    from src.agent.teacher_state import TeacherState

    s = TeacherState(piece_id="p1")
    for _ in range(runs):
        s.record_run()
    s.rung_allowed = rung_allowed
    return s


def _run(state, model):
    from src.agent.teacher import run_teacher_turn

    return run_teacher_turn(state, "I'm stuck", model=model)


def test_valid_json_produces_a_teacher_turn_the_learner_receives():
    from src.schemas import TeacherAction, TeacherTurn

    out = _run(_state(), _fake(_turn()))
    assert isinstance(out, TeacherTurn)
    assert out.action == TeacherAction.ask and out.rung == 1


def test_bad_json_is_retried_and_learner_never_sees_it():
    model = _fake("not json at all {", _turn(text="Try again."))
    out = _run(_state(), model)
    assert out.text == "Try again."
    assert len(model.seen) == 2


def test_field_over_word_cap_is_retried():
    from src.schemas import FEEDBACK_MAX_WORDS, TEXT_MAX_WORDS

    long_text = " ".join(["word"] * (TEXT_MAX_WORDS + 1))
    model = _fake(_turn(text=long_text), _turn(text="Short."))
    assert _run(_state(), model).text == "Short."
    assert len(model.seen) == 2
    assert FEEDBACK_MAX_WORDS == 40 and TEXT_MAX_WORDS == 120


def test_schema_rejects_over_cap_feedback_and_bad_rung():
    from src.schemas import TeacherTurn

    with pytest.raises(ValidationError):
        TeacherTurn(feedback=" ".join(["w"] * 41), action="ask", rung=1, text="x")
    with pytest.raises(ValidationError):
        TeacherTurn(feedback="ok", action="ask", rung=6, text="x")
    with pytest.raises(ValidationError):
        TeacherTurn(feedback="ok", action="ask", rung=0, text="x")


def test_help_rung_4_when_learner_at_rung_2_is_rejected_and_reasked_with_reason():
    state = _state(runs=1, rung_allowed=2)
    model = _fake(_turn("help", 4, "Here is a lot."), _turn("help", 2, "A small hint."))
    out = _run(state, model)
    assert out.rung == 2
    assert len(model.seen) == 2
    assert "rung" in model.seen[1].lower()
    assert state.gate_log and state.gate_log[0].gate == "rung"


def test_three_rejected_tries_give_safe_turn_and_log_failures():
    from src.agent.middleware import SAFE_TURN

    state = _state(runs=1, rung_allowed=1)
    bad = _turn("help", 5, "Answer.")
    model = _fake(bad, bad, bad, bad)
    out = _run(state, model)
    assert out == SAFE_TURN
    assert out.action.value == "ask" and out.rung == 1
    assert len(model.seen) == 3
    assert len(state.gate_log) == 3
    assert [g.attempt for g in state.gate_log] == [1, 2, 3]


def test_help_before_first_run_is_rejected():
    from src.agent.gate import check_turn
    from src.schemas import TeacherTurn

    turn = TeacherTurn(feedback="ok", action="help", rung=1, text="hint")
    assert check_turn(turn, _state(runs=0, rung_allowed=1))
    assert check_turn(turn, _state(runs=1, rung_allowed=1)) == []


def test_help_before_first_run_is_reasked_through_the_agent():
    state = _state(runs=0, rung_allowed=1)
    model = _fake(_turn("help", 1, "hint"), _turn("ask", 1, "Run it first."))
    out = _run(state, model)
    assert out.action.value == "ask"
    assert state.gate_log[0].gate == "try_first"


def test_before_after_flag_starts_false_and_flips_on_card_turn():
    from src.agent.teacher_state import TeacherState

    state = TeacherState(piece_id="p1")
    assert state.before_after_shown is False
    _run(state, _fake(_turn("ask")))
    assert state.before_after_shown is False
    card = json.loads(_turn("card", 1, "Before and after."))
    card["diagram"] = {  # #154: a card must carry a sketch
        "nodes": [{"id": "a", "label": "before"}, {"id": "b", "label": "after"}],
        "edges": [{"src": "a", "dst": "b", "verb": "becomes"}],
        "caption": "Before and after.",
    }
    _run(state, _fake(json.dumps(card)))
    assert state.before_after_shown is True


def test_state_stuck_needs_a_run_caps_at_5_and_new_piece_resets():
    from src.agent.teacher_state import TeacherState

    s = TeacherState(piece_id="a")
    s.press_stuck()
    assert s.rung_allowed == 0
    s.record_run()
    assert [s.press_stuck() for _ in range(6)] == [1, 2, 3, 4, 5, 5]
    s.before_after_shown = True
    s.new_piece("b")
    assert (s.piece_id, s.runs, s.rung_allowed, s.before_after_shown) == ("b", 0, 0, False)


def test_any_tool_call_outside_the_allowed_set_fails_the_gate():
    from src.agent.gate import check_turn
    from src.schemas import TeacherTurn

    turn = TeacherTurn(feedback="ok", action="ask", rung=1, text="x")
    assert check_turn(turn, _state(), tool_calls=[{"name": "write_file", "args": {}}])
    assert check_turn(turn, _state(), tool_calls=[]) == []


def test_server_teacher_flag_defaults_to_v1(monkeypatch):
    monkeypatch.delenv("ADAPTIVE_LEARNING_TEACHER", raising=False)
    from src.server import app

    assert getattr(app, "TEACHER_VERSION", "v1") == "v1"


def test_context_and_conversation_reach_the_model_on_later_turns():
    """Codex on PR 147: the lesson and earlier replies must reach the model."""
    from src.agent.teacher import run_teacher_turn

    state = _state()
    m1 = _fake(_turn(text="What does the test expect?"))
    run_teacher_turn(state, "I ran it, 2 tests fail", model=m1, context="Piece: parse the CSV header")
    assert "parse the CSV header" in m1.seen[0]

    m2 = _fake(_turn(text="Which line reads the header?"))
    run_teacher_turn(state, "It expects a list of names", model=m2)
    assert "parse the CSV header" in m2.seen[0]
    assert "What does the test expect?" in m2.seen[0]
    assert "I ran it, 2 tests fail" in m2.seen[0]


def test_history_is_trimmed_and_reset_on_new_piece():
    from src.agent.teacher_state import MAX_HISTORY

    state = _state()
    for i in range(MAX_HISTORY + 5):
        state.remember("learner", f"m{i}")
    assert len(state.history) == MAX_HISTORY
    state.new_piece("next")
    assert state.history == []


def test_safe_turn_fits_a_small_word_cap():
    """Codex on PR 147: a small TEXT_MAX_WORDS must not break importing the middleware."""
    from src.agent.middleware import safe_turn

    t = safe_turn(5)
    assert len(t.text.split()) <= 5
    assert t.action.value == "ask" and t.rung == 1


def test_demo_page_restores_answer_controls_after_a_teacher_turn():
    # Codex on PR 147: after a v2 reply the learner must be able to answer again.
    from pathlib import Path

    page = Path(__file__).resolve().parents[1] / "docs" / "visual" / "index.html"
    html = page.read_text()
    start = html.index('if (event === "teacher_turn")')
    handler = html[start : html.index("return;", start)]
    assert "addRespond(" in handler


def test_answers_open_help_and_update_the_learner_profile_on_v2():
    # Codex on PR 147: v2 answers must reach the gate's facts and the learner profile.
    from src.agent.teacher_state import TeacherState
    from src.schemas import LearnerModel, Modality, WorkflowStep
    from src.server.app import _record_v2_answer

    tstate = TeacherState(piece_id="p1")
    step = WorkflowStep(step_number=1, concept_id="c1", modality=Modality.READING,
                        objective="o", pedagogy_principle="elaboration")
    state = {"learner": LearnerModel(user_id="u", domain_id="d"), "current_step": step}

    events = list(_record_v2_answer(state, tstate, False, "lost"))
    assert tstate.runs == 1 and tstate.rung_allowed == 1  # stuck after an attempt opens rung 1
    assert any("learner" in e for e in events)
    assert len(state["learner"].session_history) == 1
    assert state["learner"].session_history[0].correct is False

    list(_record_v2_answer(state, tstate, True, ""))
    assert tstate.runs == 2 and tstate.rung_allowed == 1  # "got it" does not raise the rung
    assert len(state["learner"].session_history) == 2

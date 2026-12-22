"""Story #227: the learner never reads help-step labels like "Rung 1". Offline, fake models only."""

import json
import re

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from src.harness import cost


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))


def _json(text="What did you try?", feedback="", action="ask", rung=1):
    return json.dumps({"feedback": feedback, "action": action, "rung": rung, "text": text})


def _parse(**kw):
    from src.agent.middleware import parse_turn

    return parse_turn(_json(**kw))


class _Fake(GenericFakeChatModel):
    seen: list = []

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        self.seen.append([(m.type, str(m.content)) for m in messages])
        return super()._generate(messages, *a, **kw)


def _fake(*contents):
    return _Fake(messages=iter([AIMessage(content=c) for c in contents]), seen=[])


def _state():
    from src.agent.teacher_state import TeacherState

    s = TeacherState(piece_id="p1")
    s.record_run()
    s.rung_allowed = 1
    return s


def _run(state, model):
    from src.agent.teacher import run_teacher_turn

    return run_teacher_turn(state, "I'm stuck", model=model)


# -- the label is removed and the leftovers tidied --


@pytest.mark.parametrize(
    "raw, shown",
    [
        ("Rung 1 — Look at the names", "Look at the names"),
        ("polish, not a bug. Rung 1.", "polish, not a bug."),
    ],
)
def test_the_two_replies_seen_on_the_live_site_lose_the_label(raw, shown):
    assert _parse(text=raw).text == shown


def test_label_is_removed_from_feedback_as_well_as_text():
    turn = _parse(feedback="polish, not a bug. Rung 1.", text="Rung 2: Look at the names")
    assert turn.feedback == "polish, not a bug."
    assert turn.text == "Look at the names"


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5])
def test_every_rung_number_1_to_5_is_removed(n):
    assert _parse(text=f"Rung {n} — Look at the names").text == "Look at the names"


@pytest.mark.parametrize("label", ["rung 3", "RUNG 3", "rUnG 3"])
def test_label_is_removed_in_any_case(label):
    assert _parse(text=f"{label}: Look at the names").text == "Look at the names"


@pytest.mark.parametrize("sep", [" —", " –", " -", ":", ".", "—", ""])
def test_the_separator_after_the_label_goes_with_it(sep):
    assert _parse(text=f"Rung 2{sep} Look at the names").text == "Look at the names"


@pytest.mark.parametrize(
    "raw",
    [
        "(Rung 2) Look at the names",
        "[Rung 2] Look at the names",
        "(rung 2): Look at the names",
        "[Rung 2] — Look at the names",
    ],
)
def test_bracketed_label_is_removed_with_its_brackets(raw):
    assert _parse(text=raw).text == "Look at the names"


def test_bracketed_label_mid_reply_leaves_no_stray_space():
    assert _parse(text="Good start (Rung 2). Now run it.").text == "Good start. Now run it."


def test_label_between_two_sentences_leaves_one_space():
    assert _parse(text="Good start. Rung 2: Now run it.").text == "Good start. Now run it."


def test_every_label_in_one_reply_is_removed():
    turn = _parse(text="Rung 1 — Look at the names. Rung 2 — Run it again.")
    assert turn.text == "Look at the names. Run it again."


def test_line_breaks_in_the_rest_of_the_reply_survive():
    assert _parse(text="Rung 2: Check the loop.\nThen run it.").text == "Check the loop.\nThen run it."


def test_feedback_that_is_only_a_label_becomes_empty_without_an_error():
    turn = _parse(feedback="Rung 1.", text="Look at the names")
    assert turn.feedback == ""
    assert turn.text == "Look at the names"


# -- a reply that is nothing but a label --


@pytest.mark.parametrize("raw", ["Rung 1", "Rung 1.", "Rung 1 —", "(Rung 2).", "  [rung 5]:  "])
def test_text_left_empty_raises_value_error(raw):
    with pytest.raises(ValueError):
        _parse(text=raw, feedback="Good start.")


def test_gate_asks_the_model_again_when_text_is_only_a_label():
    model = _fake(_json(text="Rung 1 —"), _json(text="Look at the names"))
    out = _run(_state(), model)
    assert out.text == "Look at the names"
    assert len(model.seen) == 2


# -- what is left alone --


@pytest.mark.parametrize(
    "raw",
    [
        "Each rung of the ladder adds one step.",
        "Which Rung do you mean?",
        "A ladder with 3 rungs.",
    ],
)
def test_the_word_rung_with_no_number_is_left_alone(raw):
    turn = _parse(text=raw, feedback=raw)
    assert turn.text == raw
    assert turn.feedback == raw


@pytest.mark.parametrize("raw", ["Set rung 0 first.", "Rung 6 is past the end.", "Print rung 10 too."])
def test_numbers_outside_1_to_5_are_left_alone(raw):
    assert _parse(text=raw).text == raw


def test_reply_without_a_label_is_not_reworded():
    raw = "Try this - then run:\n\n    total += 1\n\nWhat changed (if anything)?"
    assert _parse(text=raw).text == raw


# -- the prompt, and the whole turn the learner reads --


def test_system_prompt_says_the_rung_is_never_named_in_feedback_or_text():
    model = _fake(_json())
    _run(_state(), model)
    system = " ".join(content for kind, content in model.seen[0] if kind == "system")
    sentences = re.split(r"(?<=\.)\s+", system.lower())
    assert any(
        "rung" in s and "feedback" in s and "text" in s and re.search(r"\bnever\b|\bnot\b|n't\b", s)
        for s in sentences
    ), "no sentence in the system prompt forbids naming the rung in feedback and text"


def test_a_teacher_turn_and_its_saved_history_carry_no_label():
    state = _state()
    reply = _json(text="Rung 1 — Look at the names", feedback="polish, not a bug. Rung 1.", action="help")
    out = _run(state, _fake(reply))
    assert out.text == "Look at the names"
    assert out.feedback == "polish, not a bug."
    assert out.rung == 1  # code still knows the rung; only the words lose it
    assert state.hints == ["Look at the names"]
    assert not any(re.search(r"rung [1-5]", text, re.I) for _, text in state.history)

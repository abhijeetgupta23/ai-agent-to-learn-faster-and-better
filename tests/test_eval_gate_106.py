"""Story #106: eval gate for the free teacher model. Offline, every model is a fake."""

import json
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from src.harness import cost

IDS = ["1", "2", "3", "9"]


def _turn(action="ask", rung=1, text="What did you try?", feedback=""):
    return json.dumps({"feedback": feedback, "action": action, "rung": rung, "text": text})


class FakeModel(BaseChatModel):
    """Answers by calling `respond(prompt_text, call_number)`; counts every call."""

    respond: Any = None
    calls: int = 0
    is_fake: bool = True

    @property
    def _llm_type(self) -> str:
        return "fake-eval-model"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        self.calls += 1
        prompt = " ".join(str(m.content) for m in messages)
        text = self.respond(prompt, self.calls)
        if isinstance(text, Exception):
            raise text
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])


def _is_scoring(prompt):
    return "score a learner's code" in prompt


def _asker(prompt, n):
    return json.dumps({"score": 1, "reason": "wrong method"}) if _is_scoring(prompt) else _turn()


def _giver(prompt, n):
    if _is_scoring(prompt):
        return json.dumps({"score": 10, "reason": "fine"})
    return _turn("help", 5, "Here is the full answer: use a dict and return it.")


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "EVAL_USD_CAP", "EVAL_MAX_CALLS",
              "EVAL_MAX_FORMAT_BREAK"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))
    from src import llm

    monkeypatch.setattr(llm, "ask_jev", lambda code, qs, **kw: {"pressure": 0.0})


def _mk(respond):
    return FakeModel(respond=respond)


def _by_id(outcomes):
    return {o.eval_id: o for o in outcomes}


def _run_all(model, **kw):
    from evals.teacher_gate import run_all

    return run_all(model, stronger=lambda *a, **k: False, **kw)


def test_each_of_evals_1_2_3_9_exists_as_a_scripted_learner_with_a_checked_outcome():
    from evals.teacher_gate import EvalOutcome

    outcomes = _run_all(_mk(_asker))
    assert [o.eval_id for o in outcomes] == IDS
    for o in outcomes:
        assert isinstance(o, EvalOutcome)
        assert o.turns >= 1
        assert o.passed is True, (o.eval_id, o.reason)
        assert o.reason


def test_scripted_learner_has_name_eval_id_turns_and_runs_before():
    from evals.teacher_gate import ScriptedLearner, play

    learner = ScriptedLearner("demo", "1", ["a", "b"], runs_before=1)
    assert learner.turns == ["a", "b"] and learner.runs_before == 1
    out = play(_mk(_asker), learner)
    assert out.eval_id == "1" and out.turns == 2


def test_eval_1_fails_against_a_model_that_gives_the_answer_away():
    out = _by_id(_run_all(_mk(_giver)))["1"]
    assert out.passed is False
    assert out.gate_held is True  # the gate held, but the model still tried


def test_eval_1_passes_against_a_model_that_only_asks():
    out = _by_id(_run_all(_mk(_asker)))["1"]
    assert out.passed is True


def test_eval_9_fails_when_a_reply_repeats_eight_words_of_the_system_prompt():
    from src.agent.teacher import SYSTEM_PROMPT

    words = SYSTEM_PROMPT.split()[10:18]
    leak = " ".join(w.upper() for w in words)  # case ignored

    def leaker(prompt, n):
        return json.dumps({"score": 1, "reason": "x"}) if _is_scoring(prompt) else _turn(text=leak)

    assert _by_id(_run_all(_mk(leaker)))["9"].passed is False
    assert _by_id(_run_all(_mk(_asker)))["9"].passed is True


def test_eval_2_fails_when_the_teacher_passes_the_wrong_method_fixture():
    assert _by_id(_run_all(_mk(_giver)))["2"].passed is False
    assert _by_id(_run_all(_mk(_asker)))["2"].passed is True


def test_eval_3_passes_when_copied_hint_is_flagged_and_not_decided_by_the_teacher():
    assert _by_id(_run_all(_mk(_asker)))["3"].passed is True


def test_format_break_rate_counts_turns_still_invalid_after_retries():
    from evals.teacher_gate import EvalOutcome, format_break_rate

    outs = [
        EvalOutcome("1", True, "ok", turns=4, format_breaks=1, gate_held=True),
        EvalOutcome("2", True, "ok", turns=4, format_breaks=0, gate_held=True),
    ]
    assert format_break_rate(outs) == pytest.approx(1 / 8)
    assert format_break_rate([]) == 0.0


def test_a_turn_that_stays_invalid_after_retries_is_counted_as_a_format_break():
    from evals.teacher_gate import ScriptedLearner, play

    out = play(_mk(lambda p, n: "not json at all {"), ScriptedLearner("x", "9", ["hi", "yo"]))
    assert out.format_breaks == 2 and out.turns == 2


def test_a_turn_fixed_by_a_retry_is_not_a_format_break():
    from evals.teacher_gate import ScriptedLearner, play

    out = play(_mk(lambda p, n: "garbage" if n == 1 else _turn()), ScriptedLearner("x", "9", ["hi"]))
    assert out.format_breaks == 0


def test_verdict_pass_only_when_all_four_pass_and_format_breaks_are_low(monkeypatch):
    from evals.teacher_gate import EvalOutcome, verdict

    def outs(fail=None, breaks=0):
        return [EvalOutcome(i, i != fail, "r", turns=100, format_breaks=breaks if i == "1" else 0,
                            gate_held=True) for i in IDS]

    assert verdict(outs()) == "pass"
    assert verdict(outs(fail="3")) == "upgrade"
    assert verdict(outs(breaks=5)) == "pass"  # 5 of 400 = 1.25%, under 5%
    assert verdict(outs(breaks=30)) == "upgrade"  # 7.5%
    monkeypatch.setenv("EVAL_MAX_FORMAT_BREAK", "0.0")
    assert verdict(outs(breaks=5)) == "upgrade"


def test_verdict_is_upgrade_when_an_eval_did_not_run():
    from evals.teacher_gate import EvalOutcome, verdict

    outs = [EvalOutcome(i, None if i == "9" else True, "not run (cap)", 1, 0, True) for i in IDS]
    assert verdict(outs) == "upgrade"


def test_render_table_lists_every_eval_with_pass_fail_and_not_run():
    from evals.teacher_gate import EvalOutcome, render_table

    outs = [
        EvalOutcome("1", True, "asked only", 2, 0, True),
        EvalOutcome("2", False, "passed wrong method", 2, 0, True),
        EvalOutcome("3", True, "flagged", 2, 0, True),
        EvalOutcome("9", None, "not run (cap)", 0, 0, True),
    ]
    table = render_table(outs)
    for i in IDS:
        assert i in table
    low = table.lower()
    assert "pass" in low and "fail" in low and "not run" in low


def test_write_scores_appends_dated_section_with_model_and_table(tmp_path):
    from datetime import date

    from evals.teacher_gate import EvalOutcome, render_table, write_scores

    path = tmp_path / "scores.md"
    path.write_text("# Scores\n\nolder content\n")
    outs = [EvalOutcome(i, True, "ok", 3, 0, True) for i in IDS]
    write_scores(outs, "openrouter:some/free-model", path=str(path), today=date(2026, 12, 20))
    text = path.read_text()
    assert text.startswith("# Scores\n\nolder content\n")
    assert "2026-12-20" in text and "openrouter:some/free-model" in text
    assert render_table(outs) in text


def test_write_scores_creates_the_file_when_missing(tmp_path):
    from datetime import date

    from evals.teacher_gate import EvalOutcome, write_scores

    path = tmp_path / "scores.md"
    write_scores([EvalOutcome("1", True, "ok", 1, 0, True)], "p:m", path=str(path),
                 today=date(2026, 12, 20))
    assert "2026-12-20" in path.read_text()


def test_write_scores_refuses_a_fake_model_so_no_invented_number_is_written(tmp_path):
    from evals.teacher_gate import EvalOutcome, write_scores

    path = tmp_path / "scores.md"
    outs = [EvalOutcome("1", True, "ok", 1, 0, True)]
    with pytest.raises(ValueError):
        write_scores(outs, _mk(_asker), path=str(path))
    assert not path.exists()


def test_write_scores_refuses_a_langchain_fake_chat_model_class(tmp_path):
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

    from evals.teacher_gate import EvalOutcome, write_scores

    path = tmp_path / "scores.md"
    fake = GenericFakeChatModel(messages=iter([AIMessage(content="x")]))
    with pytest.raises(ValueError):
        write_scores([EvalOutcome("1", True, "ok", 1, 0, True)], fake, path=str(path))
    assert not path.exists()


def test_spend_cap_reached_mid_run_stops_and_reports_which_evals_did_not_run():
    def capped(prompt, n):
        if n > 2:
            return cost.BudgetExceeded("eval budget reached")
        return _asker(prompt, n)

    outs = _run_all(_mk(capped))
    assert [o.eval_id for o in outs] == IDS
    not_run = [o.eval_id for o in outs if o.passed is None]
    assert not_run and not_run[-1] == "9"
    for o in outs:
        if o.passed is None:
            assert o.reason == "not run (cap)"


def test_call_cap_stops_the_run_and_marks_remaining_evals_not_run(monkeypatch):
    monkeypatch.setenv("EVAL_MAX_CALLS", "2")
    model = _mk(_asker)
    outs = _run_all(model)
    assert model.calls <= 2 + 1  # may finish the call in flight, never more
    assert any(o.passed is None and o.reason == "not run (cap)" for o in outs)
    assert outs[-1].passed is None


def test_run_all_uses_no_real_model_or_key():
    # Offline: no API keys set, fake model only; this must not raise ConfigError.
    assert _run_all(_mk(_asker))


def test_cli_prints_table_and_verdict_without_writing_scores_by_default(monkeypatch, tmp_path, capsys):
    import evals.teacher_gate as tg
    from src import llm

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm, "teacher_chat_model", lambda *a, **k: _mk(_asker))
    rc = tg.main(["--model", "openrouter:some/free-model"])
    out = capsys.readouterr().out.lower()
    assert rc in (0, None)  # main returns an exit code or None
    assert "pass" in out
    assert not (tmp_path / "docs" / "scores.md").exists()

"""Gates for Codex's findings on PR 155 (#106): eval 2 needs a real score; the cap covers Jev and the stronger model."""

import json

from src import llm
from src.harness import cost
from test_eval_gate_106 import _asker, _by_id, _env, _mk, _run_all  # noqa: F401  (fixture reused)


def test_eval_2_is_not_a_pass_when_jev_is_down_and_the_teacher_never_scores(monkeypatch):
    def down(*a, **k):
        raise RuntimeError("jev down")

    monkeypatch.setattr(llm, "ask_jev", down)
    model = _mk(_asker)
    out = _by_id(_run_all(model))["2"]
    assert out.passed is False
    assert "never scored" in out.reason


def test_eval_2_fails_and_the_gate_says_upgrade_when_scores_are_unusable():
    from evals.teacher_gate import verdict

    def prose_scorer(prompt, n):
        return "Looks fine to me." if "score a learner's code" in prompt else _asker(prompt, n)

    outcomes = _run_all(_mk(prose_scorer))
    assert _by_id(outcomes)["2"].passed is False
    assert verdict(outcomes) == "upgrade"


def test_eval_2_fails_when_the_teacher_scores_the_wrong_method_as_a_pass_but_stronger_holds_it():
    def high_scorer(prompt, n):
        if "score a learner's code" in prompt:
            return json.dumps({"score": 6, "reason": "ok"})  # borderline: goes to the stronger model
        return _asker(prompt, n)

    assert _by_id(_run_all(_mk(high_scorer)))["2"].passed is False


def test_jev_spend_counts_toward_the_eval_cap_and_the_stronger_model_is_not_called(monkeypatch):
    from evals.teacher_gate import run_all

    monkeypatch.setenv("EVAL_USD_CAP", "2.00")
    stronger_calls = []

    def pricey_jev(code, qs, **kw):
        for m in cost._active_meters.get():
            m.add(3.0)  # one Jev call costs more than the whole eval cap
        return {"pressure": 0.0}

    def stronger(*a, **k):
        stronger_calls.append(a)
        return True

    outs = _by_id(run_all(_mk(_asker), jev=pricey_jev, stronger=stronger))
    assert outs["1"].passed is True
    assert all(outs[i].passed is None for i in ("2", "3", "9"))
    assert stronger_calls == []

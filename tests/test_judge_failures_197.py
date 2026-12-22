"""The judge's hidden failures are saved too (#197): its two screens, and a lesson's check (#192)."""

import pytest

import src.agent.judge as judge_mod
from src.harness import events as failure_log
from src.schemas import JudgeRubric, RubricScore
from test_lesson_check_192 import answer, ask_check, events, seed
from test_lesson_check_192 import _env, jev, judge, lessons, model  # noqa: F401  (fixtures)

RUBRIC = JudgeRubric(criteria=["Explains why"])


@pytest.fixture
def log(monkeypatch, tmp_path):
    store = failure_log.EventStore(tmp_path / "failures.sqlite")
    monkeypatch.setattr(failure_log, "EVENTS", store)
    return store


def saved(log):
    return [(r["step"], r["outcome"], r["reason"]) for r in log.recent(limit=100)]


def judged(**kw):
    kw = {"jev": lambda *a, **k: {"pressure": 0.0}, "stronger": lambda *a, **k: True,
          "teacher": lambda *a, **k: RubricScore(score=5, reason="r"), **kw}
    return judge_mod.judge_submission("because it fails loudly", rubric=RUBRIC, hints=[], **kw)


def broken(*a, **k):
    raise ConnectionError("no route")


def test_a_healthy_judge_saves_nothing(log):
    judged()
    assert saved(log) == []


def test_a_broken_pressure_screen_is_one_fallback(log):
    assert judged(jev=broken).decided_by == "stronger"
    assert saved(log) == [("pressure_check", "fallback", "ConnectionError")]


def test_a_bad_pressure_probability_is_one_fallback(log):
    judged(jev=lambda *a, **k: {"pressure": 7})
    assert saved(log) == [("pressure_check", "fallback", "BadProbability")]


def test_a_broken_scorer_is_one_fallback(log):
    assert judged(teacher=broken).decided_by == "stronger"
    assert saved(log) == [("judge", "fallback", "ConnectionError")]


def test_a_check_answer_nobody_could_judge_is_one_failure(log, lessons, model, judge):  # noqa: F811
    seed()
    events(ask_check(model))
    judge.stronger_error = ConnectionError("no route")
    events(answer())
    assert saved(log) == [("judge", "failed", "ConnectionError")]

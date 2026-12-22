"""Codex on PR 200: with SDK retries off, the judge's calls still get the harness retries."""

from langchain_core.messages import AIMessage

from src.agent import judge
from src.harness import retry
from src.schemas import RubricScore


class _Flaky:
    model_name = "fake-judge"

    def __init__(self, fails):
        self.fails, self.calls = list(fails), 0

    def invoke(self, msgs):
        self.calls += 1
        if self.fails:
            raise self.fails.pop(0)
        return AIMessage(content='{"score": 4, "reason": "ok"}')


def test_a_transient_judge_error_is_retried(monkeypatch):
    monkeypatch.setattr(retry.time, "sleep", lambda s: None)
    model = _Flaky([ConnectionError("reset")])
    got = judge._reply_json(model, "sys", "user", RubricScore)
    assert got.score == 4 and model.calls == 2


def test_a_judge_timeout_is_not_retried(monkeypatch):
    monkeypatch.setattr(retry.time, "sleep", lambda s: None)
    model = _Flaky([TimeoutError("slow")])
    try:
        judge._reply_json(model, "sys", "user", RubricScore)
    except Exception:
        pass
    assert model.calls == 1


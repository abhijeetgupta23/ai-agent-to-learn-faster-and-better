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



def test_a_rate_limited_free_model_goes_to_the_backup_without_retrying(monkeypatch):
    """Uptime run on 22 Dec: the free model answered 429 twice. Waiting through retries
    only to be rate limited again is the slow path; the backup answers at once."""
    from src.agent import teacher

    built, tries = [], {"primary": 0, "backup": 0}

    def build(provider=None, model=None):
        built.append(provider or "primary")
        return provider or "primary"

    class Rate(Exception):
        pass

    monkeypatch.setattr(teacher, "teacher_chat_model", build)
    monkeypatch.setattr(retry, "is_transient", lambda e: isinstance(e, Rate))

    class _Agent:
        def __init__(self, m):
            self.m = m

        def invoke(self, _):
            if self.m == "primary":
                tries["primary"] += 1
                raise Rate("429")
            tries["backup"] += 1
            raise RuntimeError("stop here")

    monkeypatch.setattr(teacher, "build_teacher", lambda state, m: _Agent(m))
    try:
        teacher.run_teacher_turn(teacher.TeacherState(piece_id="p", user_id="u"), "I'm stuck")
    except Exception:
        pass
    assert tries == {"primary": 1, "backup": 1}

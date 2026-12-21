"""Gate test for the Codex finding on PR 170 (#169).

The backup must name its Anthropic model: ADAPTIVE_LEARNING_TEACHER_MODEL may hold an
OpenRouter id (e.g. z-ai/glm-5.3:free), which teacher_chat_model() prefers over the
provider default.
"""

from src import llm
from src.agent import teacher


def test_backup_is_built_with_an_explicit_anthropic_model(monkeypatch):
    monkeypatch.setenv("ADAPTIVE_LEARNING_TEACHER_MODEL", "z-ai/glm-5.3:free")
    built = []

    def build(provider=None, model=None):
        built.append((provider, model))
        return object()  # never invoked: build_teacher below fails every attempt

    monkeypatch.setattr(teacher, "teacher_chat_model", build)
    monkeypatch.setattr(teacher, "call_with_retries", lambda fn, *, label, **kw: fn())

    def fake_attempt_build(state, m):  # every model is rate-limited
        raise teacher.ExternalCallError("llm:teacher", 3, transient=True, cause=RuntimeError("429"))

    monkeypatch.setattr(teacher, "build_teacher", fake_attempt_build)
    try:
        teacher.run_teacher_turn(teacher.TeacherState(piece_id="p", user_id="u"), "I'm stuck")
    except Exception:
        pass
    assert ("anthropic", llm.TEACHER_DEFAULT_MODELS["anthropic"]) in built
    assert all(m != "z-ai/glm-5.3:free" for p, m in built if p == "anthropic")

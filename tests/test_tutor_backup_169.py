"""Story #169: a rate-limited teacher model falls back to the backup, or the learner gets a plain
message and the answer buttons back. Offline: every model is fake, no key, no waiting."""

import json
import re
from pathlib import Path

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

import src.agent.teacher as teacher_mod
import src.server.app as app_mod
from src import llm
from src.agent.teacher import run_teacher_turn
from src.agent.teacher_state import TeacherState
from src.harness import ExternalCallError, cost
from src.harness import retry as retry_mod
from src.server.session_store import MemorySessionStore

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "docs" / "visual" / "index.html").read_text(encoding="utf-8")
BUSY = "The tutor is busy right now. Try again in a minute."


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))
    monkeypatch.setattr(app_mod, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(llm, "ask_jev", lambda text, qs: {"injection": 0.0, "off_topic": 0.0})


def _json(text="What did you try?", **extra):
    return json.dumps({"feedback": "", "action": "ask", "rung": 1, "text": text, **extra})


class _Good(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def _good(*texts):
    return _Good(messages=iter([AIMessage(content=t) for t in texts]))


def _http_error(cls, status):
    req = httpx.Request("POST", "https://example.invalid/v1")
    resp = httpx.Response(status, request=req)
    return cls("boom", response=resp, body=None)


class _Failing(GenericFakeChatModel):
    exc: object = None
    calls: list = []

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        self.calls.append(1)
        raise self.exc


def _failing(exc):
    return _Failing(messages=iter([]), exc=exc, calls=[])


def _rate_limit():
    return _http_error(openai.RateLimitError, 429)


@pytest.fixture
def seams(monkeypatch):
    """Patch the model builder and the retry wrapper (no sleeping); record both."""
    log = {"built": [], "labels": []}
    models = {}

    def build(provider=None, model=None):
        log["built"].append(provider)
        return models[provider]

    real = retry_mod.call_with_retries

    def wrapped(fn, *, label, **kw):
        log["labels"].append(label)
        return real(fn, label=label, sleep=lambda s: None)

    monkeypatch.setattr(teacher_mod, "teacher_chat_model", build)
    monkeypatch.setattr(teacher_mod, "call_with_retries", wrapped)
    log["models"] = models
    return log


def _state():
    s = TeacherState(piece_id="p1")
    s.record_run()
    return s


def test_default_model_runs_inside_call_with_retries(seams):
    seams["models"][None] = _good(_json("Primary."))
    out = run_teacher_turn(_state(), "I'm stuck")
    assert out.text == "Primary."
    assert seams["built"] == [None]
    assert seams["labels"] == ["llm:teacher"]


def test_backup_constant_is_anthropic():
    assert teacher_mod.TEACHER_BACKUP_PROVIDER == "anthropic"


def test_transient_failure_runs_once_on_the_backup_model(seams):
    primary = _failing(_rate_limit())
    seams["models"][None] = primary
    seams["models"]["anthropic"] = _good(_json("From backup."))
    out = run_teacher_turn(_state(), "I'm stuck")
    assert out.text == "From backup."
    assert len(primary.calls) == 3  # first try plus two retries
    assert seams["built"] == [None, "anthropic"]
    assert seams["labels"] == ["llm:teacher", "llm:teacher:backup"]


def test_if_the_backup_fails_too_the_error_reaches_the_caller(seams):
    seams["models"][None] = _failing(_rate_limit())
    backup = _failing(_http_error(openai.InternalServerError, 503))
    seams["models"]["anthropic"] = backup
    with pytest.raises(ExternalCallError) as e:
        run_teacher_turn(_state(), "I'm stuck")
    assert e.value.transient is True
    assert len(backup.calls) == 3  # backup is tried once (with its own retries), not looped


def test_non_transient_failure_skips_the_backup(seams):
    seams["models"][None] = _failing(_http_error(openai.AuthenticationError, 401))
    seams["models"]["anthropic"] = _good(_json("Should not run."))
    with pytest.raises(ExternalCallError) as e:
        run_teacher_turn(_state(), "I'm stuck")
    assert e.value.transient is False
    assert seams["built"] == [None]
    assert seams["labels"] == ["llm:teacher"]


def test_a_model_passed_in_is_used_as_given_with_no_backup(seams):
    seams["models"]["anthropic"] = _good(_json("Should not run."))
    mine = _failing(_rate_limit())
    with pytest.raises(ExternalCallError):
        run_teacher_turn(_state(), "I'm stuck", model=mine)
    assert "anthropic" not in seams["built"]
    assert None not in seams["built"]


def test_a_passed_model_that_works_is_used(seams):
    out = run_teacher_turn(_state(), "I'm stuck", model=_good(_json("Mine.")))
    assert out.text == "Mine."
    assert seams["built"] == []


def test_state_is_updated_once_for_the_turn_that_succeeded(seams):
    seams["models"][None] = _failing(_rate_limit())
    seams["models"]["anthropic"] = _good(_json("Hint.", note="likes pictures"))
    st = _state()
    run_teacher_turn(st, "I'm stuck")
    assert [r for r, _ in st.history] == ["learner", "teacher"]


def test_state_is_untouched_when_both_models_fail(seams):
    seams["models"][None] = _failing(_rate_limit())
    seams["models"]["anthropic"] = _failing(_rate_limit())
    st = _state()
    with pytest.raises(ExternalCallError):
        run_teacher_turn(st, "I'm stuck")
    assert st.history == [] and st.hints == []


# ---- server ----

def _client(monkeypatch):
    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    store["s1"] = {"mode": "agent", "user_id": "u", "domain_id": "d", "state": {}, "cost_usd": 0.0}
    return TestClient(app_mod.app, raise_server_exceptions=False)


def _error_payload(text):
    m = re.search(r"event: error\ndata: (.*)", text)
    assert m, text
    return json.loads(m.group(1))


def test_tutor_busy_constant():
    assert app_mod.TUTOR_BUSY == BUSY


def test_respond_stream_error_event_has_the_plain_message(monkeypatch):
    def down(*a, **k):
        raise ExternalCallError("llm:teacher:backup", 3, True, RuntimeError("429"))

    monkeypatch.setattr(app_mod, "run_teacher_turn", down)
    r = _client(monkeypatch).post("/agent/sessions/s1/respond_stream", json={"correct": False})
    p = _error_payload(r.text)
    assert p["message"] == BUSY
    assert p["error"] == "external_call_failed" and p["transient"] is True  # existing keys kept
    assert "turn_done" not in r.text


def test_start_stream_error_event_has_the_plain_message(monkeypatch):
    def down(*a, **k):
        raise ExternalCallError("llm:extract", 3, True, RuntimeError("429"))

    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    monkeypatch.setattr(app_mod, "extract_learning_graph", down)
    c = TestClient(app_mod.app, raise_server_exceptions=False)
    r = c.post("/agent/sessions/start_stream",
               json={"user_id": "u", "domain_id": "d", "source_text": "some text", "domain_title": "T"})
    assert _error_payload(r.text)["message"] == BUSY


# ---- page ----

def test_page_has_restore_respond_that_readds_controls_to_the_last_lesson():
    m = re.search(r"function restoreRespond\s*\(\s*\)\s*\{", PAGE)
    assert m, "restoreRespond() is missing"
    body = PAGE[m.end(): m.end() + 900]
    assert ".lesson" in body and "#feed" in body
    assert ".respond" in body and "addRespond" in body


def test_page_error_handler_restores_the_buttons_and_shows_the_message():
    start = PAGE.index('if (event === "error")')
    block = PAGE[start: start + 600]
    assert "restoreRespond()" in block
    assert "p.message" in block

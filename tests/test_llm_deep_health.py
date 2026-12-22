"""
Story #126: the uptime job asks every production model "hi" through a guarded
deep-health route. Offline: the model call is faked, no API key, no network.

Assumed public contract (adjust these three constants if the route is named
differently; the behaviour under test is what matters):
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import src.graph.extractor as extractor_mod
import src.llm as llm
from src.harness import cost

ROUTE = "/ops/llm-check"
TOKEN_ENV = "OPS_CHECK_TOKEN"
TOKEN_HEADER = "X-Ops-Token"

TOKEN = "tok-for-tests-123"
SECRET_KEY = "sk-ant-SUPERSECRETKEY"
RAW_PROVIDER_TEXT = "raw provider says: invalid x-api-key sk-ant-SUPERSECRETKEY"

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Fresh app (fresh rate-limit state), token set, models pinned, spend ledger in tmp."""
    monkeypatch.setenv(TOKEN_ENV, TOKEN)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET_KEY)
    monkeypatch.setattr(llm, "DEFAULT_MODEL", "model-tutor")
    monkeypatch.setattr(llm, "JUDGE_MODEL", "model-judge")
    monkeypatch.setattr(llm, "CHART_MODEL", "model-chart")
    monkeypatch.setattr(extractor_mod, "EXTRACT_MODEL", "deepseek-chat")
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily.json"))
    import src.server.app as app_mod

    app_mod = importlib.reload(app_mod)
    calls: list[dict] = []

    def fake_generate(*, model, max_tokens, system, user):
        calls.append({"model": model, "max_tokens": max_tokens})
        return "hi", "", {"input_tokens": 10, "output_tokens": 1}

    monkeypatch.setattr(llm, "_generate", fake_generate)
    # Jev and the teacher are checked too (#196, tests/test_failure_log_196.py); healthy here.
    monkeypatch.setattr(llm, "ping_jev", lambda: None, raising=False)
    monkeypatch.setattr(llm, "ping_teacher", lambda: "hi", raising=False)
    return SimpleNamespace(app=app_mod.app, calls=calls, monkeypatch=monkeypatch)


def _get(env, token=TOKEN, **kw):
    headers = {TOKEN_HEADER: token} if token is not None else {}
    return TestClient(env.app, raise_server_exceptions=False).get(ROUTE, headers=headers, **kw)


def _fail_models(env, failing: set[str], exc=None, reply=None):
    def fake_generate(*, model, max_tokens, system, user):
        env.calls.append({"model": model, "max_tokens": max_tokens})
        if model in failing:
            if reply is not None:
                return reply, "", {"input_tokens": 1, "output_tokens": 0}
            raise exc or RuntimeError(RAW_PROVIDER_TEXT)
        return "hi", "", {"input_tokens": 10, "output_tokens": 1}

    env.monkeypatch.setattr(llm, "_generate", fake_generate)


def test_all_models_answer_returns_200(env):
    r = _get(env)
    assert r.status_code == 200
    assert {c["model"] for c in env.calls} == {"model-tutor", "model-judge", "model-chart", "deepseek-chat"}


def test_any_failing_model_gives_non_200_listing_it_and_an_error_class(env):
    _fail_models(env, {"model-judge"})
    r = _get(env)
    assert r.status_code != 200
    body = r.text
    assert "model-judge" in body
    assert "model-tutor" not in body  # healthy models are not listed as failing
    assert re.search(r"auth|credit|not_found|outage|error|unknown", body, re.I)


def test_model_list_comes_from_settings_and_is_deduplicated(env):
    env.monkeypatch.setattr(llm, "JUDGE_MODEL", "model-tutor")
    env.monkeypatch.setattr(llm, "CHART_MODEL", "model-tutor")
    env.monkeypatch.setattr(llm, "DEFAULT_MODEL", "model-new-from-fly-toml")
    env.monkeypatch.setattr(llm, "JUDGE_MODEL", "model-new-from-fly-toml")
    env.monkeypatch.setattr(llm, "CHART_MODEL", "model-new-from-fly-toml")
    assert _get(env).status_code == 200
    models = [c["model"] for c in env.calls]
    assert sorted(models) == ["deepseek-chat", "model-new-from-fly-toml"]


def test_calls_are_cost_recorded_and_capped_to_a_token_or_two(env):
    assert _get(env).status_code == 200
    assert cost.DAILY.today_usd() > 0
    assert env.calls and all(c["max_tokens"] <= 16 for c in env.calls)


def test_thinking_is_off_for_the_check(env):
    seen = {}

    class FakeStream:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            return iter(())

        def get_final_message(self):
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text="hi")],
                usage=SimpleNamespace(input_tokens=5, output_tokens=1),
            )

    class FakeClient:
        class messages:
            @staticmethod
            def stream(**kw):
                seen.update(kw)
                return FakeStream()

    # Undo the _generate fake so the real Anthropic path runs against the fake client.
    from src.llm import _generate_anthropic

    env.monkeypatch.setattr(llm, "_generate", lambda **kw: (
        _generate_anthropic(**kw) if not kw["model"].startswith("deepseek") else ("hi", "", {})
    ))
    env.monkeypatch.setattr(llm, "get_client", lambda: FakeClient)
    # Production default is thinking on; the check must disable it regardless.
    env.monkeypatch.setattr(llm, "_THINKING", {"type": "adaptive", "display": "summarized"})
    assert _get(env).status_code == 200
    assert seen["thinking"] == {"type": "disabled"}
    assert seen["max_tokens"] <= 16


@pytest.mark.parametrize("token", [None, "wrong-token"])
def test_missing_or_wrong_token_is_refused_and_no_model_called(env, token):
    r = _get(env, token=token)
    assert r.status_code in (401, 404)
    assert env.calls == []


def test_route_not_configured_fails_closed(env):
    env.monkeypatch.delenv(TOKEN_ENV, raising=False)
    for supplied in (None, "", "anything"):
        r = _get(env, token=supplied)
        assert r.status_code in (401, 403, 404, 503)
        assert r.status_code != 200
    assert env.calls == []


def test_too_frequent_calls_are_refused_without_calling_a_model(env):
    assert _get(env).status_code == 200
    n = len(env.calls)
    r = _get(env)
    assert r.status_code == 429
    assert len(env.calls) == n


def test_route_is_not_under_the_open_health_prefix():
    from src.server.guards import _OPEN_PREFIXES, _is_open_path

    assert not _is_open_path(ROUTE)
    assert not ROUTE.startswith(tuple(_OPEN_PREFIXES))


def test_empty_reply_counts_as_failure(env):
    _fail_models(env, {"model-chart"}, reply="")
    r = _get(env)
    assert r.status_code != 200
    assert "model-chart" in r.text


def test_response_never_leaks_key_token_or_raw_provider_text(env):
    _fail_models(env, {"model-tutor"})
    r = _get(env)
    assert r.status_code != 200
    for leaked in (SECRET_KEY, TOKEN, "invalid x-api-key", "raw provider says"):
        assert leaked not in r.text


def test_job_log_never_leaks_key_token_or_raw_provider_text(env, caplog, capfd):
    _fail_models(env, {"model-tutor"})
    with caplog.at_level("DEBUG"):
        _get(env)
    out = capfd.readouterr()
    everything = caplog.text + out.out + out.err
    for leaked in (SECRET_KEY, TOKEN, "invalid x-api-key", "raw provider says"):
        assert leaked not in everything


def test_no_substitute_model_is_used(env):
    _fail_models(env, {"model-tutor"})
    _get(env)
    assert {c["model"] for c in env.calls} <= {"model-tutor", "model-judge", "model-chart", "deepseek-chat"}


# --- the scheduled job ------------------------------------------------------

def test_uptime_job_calls_the_route_with_a_secret_token_and_retries_once():
    text = (ROOT / ".github" / "workflows" / "uptime.yml").read_text()
    assert ROUTE in text or "llm-check" in text
    assert "secrets." in text  # token comes from a repo secret, never inline
    assert re.search(r"sleep\s+(60|[5-9]\d)\b", text) or "retry" in text.lower()

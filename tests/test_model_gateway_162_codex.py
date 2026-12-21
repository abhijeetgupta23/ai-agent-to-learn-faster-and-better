"""Gates for Codex round 1 on PR 164 (#162).

1. The gateway's model call runs off the event loop (one Uvicorn worker: a slow model must not
   stall /health).
2. Model spend from a Run's box belongs to the learner's session: it is capped by what the
   session has left and added to the session's cost.
No network, no API key.
"""

from __future__ import annotations

import asyncio
import itertools

import pytest
from fastapi.testclient import TestClient

import src.course as course_mod
import src.llm as llm
import src.server.app as app_mod
import src.server.guards as guards
from src.server import run_tokens

URL = "/gateway/v1/chat/completions"
MODEL = llm.TEACHER_DEFAULT_MODEL
_ip = itertools.count(1)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(guards, "DEMO_TOKEN", "", raising=False)
    monkeypatch.delenv("GATEWAY_MODELS", raising=False)


def _fake_model(monkeypatch, seen):
    def fake(messages, *, model, max_tokens, label):
        try:
            asyncio.get_running_loop()
            seen.append("event-loop")
        except RuntimeError:
            seen.append("worker-thread")
        return "hi"

    monkeypatch.setattr(llm, "complete_messages", fake)


def _chat(client, token):
    return client.post(URL, json={"model": MODEL, "messages": [{"role": "user", "content": "x"}]},
                       headers={"Authorization": f"Bearer {token}"})


def test_model_call_runs_in_a_worker_thread_not_on_the_event_loop(monkeypatch):
    seen: list[str] = []
    _fake_model(monkeypatch, seen)
    token = run_tokens.issue("gate-thread", 60)
    try:
        r = _chat(TestClient(app_mod.app), token)
    finally:
        run_tokens.finish("gate-thread")
    assert r.status_code == 200
    assert seen == ["worker-thread"]


def test_a_runs_tokens_belong_to_the_session_and_stop_at_its_remaining_budget(monkeypatch):
    client = TestClient(app_mod.app)
    with run_tokens.owned_by("sess-gate", usd_left=0.01) as owner:
        token = run_tokens.issue("gate-owner", 60)
    try:
        t = run_tokens.verify(token)
        assert t is not None and t.usd_cap == pytest.approx(0.01)
        t.usd = 0.01  # the session's last cent is spent
        r = _chat(client, token)
        assert r.status_code == 402
        assert owner.usd == pytest.approx(0.01)
    finally:
        run_tokens.finish("gate-owner")


def test_a_session_with_no_budget_left_gets_no_model_call(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "complete_messages", lambda *a, **k: calls.append(1) or "hi")
    with run_tokens.owned_by("sess-broke", usd_left=-0.5):
        token = run_tokens.issue("gate-broke", 60)
    try:
        r = _chat(TestClient(app_mod.app), token)
    finally:
        run_tokens.finish("gate-broke")
    assert r.status_code == 402 and calls == []


def test_run_spend_is_added_to_the_session_cost(monkeypatch):
    monkeypatch.setattr(app_mod, "RUN_ROUTE_ENABLED", True, raising=False)
    app_mod.SESSIONS["s164"] = {"mode": "agent", "user_id": "u", "domain_id": "d",
                                "state": {}, "cost_usd": 0.10}
    seen_caps = []

    def fake_run(files, submission_file, content, *, runs=3, timeout=60, **kw):
        token = run_tokens.issue("gate-action", 60)
        t = run_tokens.verify(token)
        seen_caps.append(t.usd_cap)
        t.usd = 0.03  # what the box spent through the gateway
        run_tokens.finish("gate-action")
        return 1 * runs, 1 * runs, []

    monkeypatch.setattr(course_mod, "run_tests", fake_run)
    try:
        r = TestClient(app_mod.app).post(
            "/agent/sessions/s164/action",
            json={"action": "run", "course_id": "support_bot", "milestone_id": "refund_tool",
                  "code": "x = 1"},
            headers={"x-forwarded-for": f"10.64.0.{next(_ip)}"},
        )
        assert r.status_code == 200, r.text
        assert seen_caps == [pytest.approx(guards.PER_SESSION_USD_CAP - 0.10)]
        assert app_mod.SESSIONS["s164"]["cost_usd"] == pytest.approx(0.13)
    finally:
        app_mod.SESSIONS.pop("s164", None)


# ---- Codex round 2 ------------------------------------------------------------------------

import threading  # noqa: E402

import src.harness.cost as cost  # noqa: E402


def _slow_paid_model(monkeypatch, release: threading.Event, started: threading.Event, usd=0.06):
    calls = []

    def fake(messages, *, model, max_tokens, label):
        calls.append(1)
        started.set()
        release.wait(5)
        for m in cost._active_meters.get():  # noqa: SLF001  (what cost.record would add to)
            m.add(usd)
        return "hi"

    monkeypatch.setattr(llm, "complete_messages", fake)
    return calls


def test_parallel_calls_on_one_run_cannot_spend_past_the_cap(monkeypatch):
    release, started = threading.Event(), threading.Event()
    calls = _slow_paid_model(monkeypatch, release, started)
    token = run_tokens.issue("gate-burst", 60)
    client = TestClient(app_mod.app)
    results = []
    first = threading.Thread(target=lambda: results.append(_chat(client, token).status_code))
    first.start()
    assert started.wait(5)
    second = _chat(client, token)  # while the first call is still running
    release.set()
    first.join(5)
    run_tokens.finish("gate-burst")
    assert second.status_code == 429
    assert second.json()["error"]["type"] == "run_busy"
    assert results == [200] and len(calls) == 1


def test_settle_waits_for_a_call_that_outlives_the_run(monkeypatch):
    release, started = threading.Event(), threading.Event()
    _slow_paid_model(monkeypatch, release, started, usd=0.04)
    client = TestClient(app_mod.app)
    with run_tokens.owned_by("sess-late", usd_left=1.0) as owner:
        token = run_tokens.issue("gate-late", 60)
    t = threading.Thread(target=lambda: _chat(client, token))
    t.start()
    assert started.wait(5)
    run_tokens.finish("gate-late")  # the box is gone; its call is still running
    threading.Timer(0.3, release.set).start()
    total = owner.settle(timeout_s=5)
    t.join(5)
    assert total == pytest.approx(0.04)


# ---- Codex round 3 ------------------------------------------------------------------------

import types  # noqa: E402


def test_no_call_slot_once_the_run_finished_or_expired_after_verify():
    token = run_tokens.issue("gate-slow-body", 60)
    t = run_tokens.verify(token)
    run_tokens.finish("gate-slow-body")  # the Run ended while the request body was arriving
    assert run_tokens.begin_call(t) is False
    token2 = run_tokens.issue("gate-expired", 60)
    t2 = run_tokens.verify(token2)
    t2.expires = 0.0
    assert run_tokens.begin_call(t2) is False
    run_tokens.finish("gate-expired")


def test_a_finished_run_gets_401_not_a_model_call_at_the_slot(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "complete_messages", lambda *a, **k: calls.append(1) or "hi")
    token = run_tokens.issue("gate-race", 60)
    real_begin = run_tokens.begin_call

    def finish_first(ticket):
        run_tokens.finish("gate-race")  # the Run ends between verify and the slot
        return real_begin(ticket)

    monkeypatch.setattr(run_tokens, "begin_call", finish_first)
    r = _chat(TestClient(app_mod.app), token)
    assert r.status_code == 401 and calls == []


def test_namespaced_deepseek_model_goes_to_openrouter(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-not-a-key")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(llm, "get_deepseek_client",
                        lambda: (_ for _ in ()).throw(AssertionError("direct DeepSeek used")))
    seen = []

    def create(**kw):
        seen.append(kw["model"])
        msg = types.SimpleNamespace(content="ok")
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)],
                                     usage=types.SimpleNamespace(prompt_tokens=1, completion_tokens=1))

    fake = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
    monkeypatch.setattr(llm, "_openrouter_client", fake)
    text, _ = llm._generate_messages(model="deepseek/deepseek-r1", max_tokens=5,  # noqa: SLF001
                                     messages=[{"role": "user", "content": "x"}])
    assert text == "ok" and seen == ["deepseek/deepseek-r1"]


def test_a_failed_run_still_saves_what_its_box_spent(monkeypatch):
    from src.checks import RunUnavailable

    monkeypatch.setattr(app_mod, "RUN_ROUTE_ENABLED", True, raising=False)
    app_mod.SESSIONS["s164b"] = {"mode": "agent", "user_id": "u", "domain_id": "d",
                                 "state": {}, "cost_usd": 0.10}

    def fake_run(files, submission_file, content, *, runs=3, timeout=60, **kw):
        token = run_tokens.issue("gate-fail", 60)
        run_tokens.verify(token).usd = 0.02
        run_tokens.finish("gate-fail")
        raise RunUnavailable("Run unavailable: box died")

    monkeypatch.setattr(course_mod, "run_tests", fake_run)
    try:
        TestClient(app_mod.app, raise_server_exceptions=False).post(
            "/agent/sessions/s164b/action",
            json={"action": "run", "course_id": "support_bot", "milestone_id": "refund_tool",
                  "code": "x = 1"},
            headers={"x-forwarded-for": f"10.64.1.{next(_ip)}"},
        )
        assert app_mod.STORE.get("s164b")["cost_usd"] == pytest.approx(0.12)
    finally:
        app_mod.SESSIONS.pop("s164b", None)

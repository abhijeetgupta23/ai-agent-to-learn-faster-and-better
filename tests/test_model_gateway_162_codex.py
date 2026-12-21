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

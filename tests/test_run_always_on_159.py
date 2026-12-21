"""Issue #159: the run route has no on/off switch; Run always runs.

No LLM or network. The sandbox runner is mocked or made unavailable; the real local runner is
spied on to prove code is never run on the web machine when the sandbox is down.
"""

import itertools
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.checks as checks_mod
import src.course as course_mod
import src.server.app as app_mod
import src.server.guards as guards
from src.schemas import TestFailure

ROOT = Path(__file__).resolve().parent.parent
URL = "/agent/sessions/{}/action"
_ip = itertools.count(1)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    # Deliberately NO switch is set here: the route must be on by itself.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("RUN_ROUTE_ENABLED", raising=False)
    monkeypatch.setattr(guards, "DEMO_TOKEN", "", raising=False)
    app_mod.SESSIONS["s159"] = {"mode": "agent", "user_id": "u", "domain_id": "d",
                                "state": {}, "cost_usd": 0.0}
    yield
    app_mod.SESSIONS.pop("s159", None)


@pytest.fixture
def calls(monkeypatch):
    log = []

    def fake(files, submission_file, content, *, runs=3, timeout=60):
        log.append(content)
        return 3 * runs, 4 * runs, [TestFailure(test="test_b", message="boom")]

    monkeypatch.setattr(course_mod, "run_tests", fake)
    return log


def post(sid="s159", client=None, **over):
    body = {"action": "run", "course_id": "support_bot", "milestone_id": "refund_tool",
            "code": "x = 1", **over}
    c = client or TestClient(app_mod.app)
    return c.post(URL.format(sid), json=body, headers={"x-forwarded-for": f"10.5.0.{next(_ip)}"})


def test_no_run_route_switch_exists_in_app():
    assert not hasattr(app_mod, "RUN_ROUTE_ENABLED")
    assert "RUN_ROUTE_ENABLED" not in (ROOT / "src/server/app.py").read_text()


def test_run_on_known_session_reaches_runner_with_nothing_switched_on(calls):
    r = post()
    assert r.status_code == 200
    assert calls == ["x = 1"]
    assert r.json()["tests_total"] == 4


def test_env_var_cannot_turn_the_route_off(monkeypatch, calls):
    monkeypatch.setenv("RUN_ROUTE_ENABLED", "0")
    monkeypatch.setenv("RUN_ROUTE_ENABLED", "false")
    assert post().status_code == 200 and len(calls) == 1


def test_unknown_session_is_404_and_runs_nothing(calls):
    r = post(sid="nope159")
    assert r.status_code == 404 and calls == []


def test_sandbox_down_says_run_unavailable_and_never_runs_locally(monkeypatch):
    monkeypatch.setenv("ADAPTIVE_LEARNING_RUNNER", "modal")
    monkeypatch.delenv("MODAL_TOKEN_ID", raising=False)
    monkeypatch.delenv("MODAL_TOKEN_SECRET", raising=False)

    def down(self, *a, **k):
        raise checks_mod.RunUnavailable("Run unavailable: could not start the sandbox")

    local = []
    monkeypatch.setattr(checks_mod.ModalRunner, "run", down)
    monkeypatch.setattr(checks_mod.LocalRunner, "run",
                        lambda self, *a, **k: local.append(1), raising=False)
    r = post(client=TestClient(app_mod.app, raise_server_exceptions=False))
    assert r.status_code != 200
    assert "Run unavailable" in r.text
    assert local == []


def test_rate_limit_still_429_after_60_runs(calls):
    ip = {"x-forwarded-for": "10.77.7.7"}
    c = TestClient(app_mod.app)
    body = {"action": "run", "course_id": "support_bot", "milestone_id": "refund_tool", "code": "x"}
    codes = [c.post(URL.format("s159"), json=body, headers=ip).status_code for _ in range(61)]
    assert codes[:60] == [200] * 60 and codes[60] == 429
    assert len(calls) == 60


def test_double_tap_same_action_id_replays_and_counts_nothing(calls):
    first = post(action_id="tap-159")
    second = post(action_id="tap-159")
    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert len(calls) == 1
    assert first.json()["run_count"] == 1


def test_sandbox_escape_workflow_comment_no_longer_mentions_the_switch():
    text = (ROOT / ".github/workflows/sandbox-escape.yml").read_text()
    assert "RUN_ROUTE_ENABLED" not in text


def test_docs_record_the_switch_removal():
    parked = (ROOT / "docs/PARKED.md").read_text()
    p13 = parked.split("## P-13")[1].split("\n## ")[0]
    assert "done" in p13.lower()
    dd = (ROOT / "docs/DESIGN_DECISIONS.md").read_text()
    newer = dd.split("## D-034")[1].lower()  # an entry added after D-034
    assert "removed" in newer and "switch" in newer and "run_route_enabled" in newer

"""Issue #129: POST /agent/sessions/{id}/action with action "run".

Assumed public interface (from the issue's Interface section):
  - src.server.app.RUN_ROUTE_ENABLED (default False; 403 when off, nothing runs)
  - body {action, course_id, milestone_id, code}; code max 50,000 chars
  - 404 unknown session/course/milestone (names it); 422 bad action / oversize code;
    429 over 60 runs/hour/IP or 2 runs in progress; none of these call the runner
  - success: {result, tests_passed, tests_total, run_count}
No LLM or network is used. The runner (src.course.run_tests) is mocked except in
one test that runs the real course.
"""

import itertools
import threading

import pytest
from fastapi.testclient import TestClient

import src.course as course_mod
import src.server.app as app_mod
import src.server.guards as guards
from src.schemas import TestFailure

COURSE = "support_bot"
MS = "refund_tool"
URL = "/agent/sessions/{}/action"
_ip = itertools.count(1)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(app_mod, "RUN_ROUTE_ENABLED", True, raising=False)
    monkeypatch.setattr(guards, "DEMO_TOKEN", "", raising=False)
    app_mod.SESSIONS["s129"] = {"mode": "agent", "user_id": "u", "domain_id": "d",
                                "state": {}, "cost_usd": 0.0}
    yield
    app_mod.SESSIONS.pop("s129", None)


@pytest.fixture
def calls(monkeypatch):
    """Mock the runner: 4 tests x runs; test_b fails every run. Records every call."""
    log = []

    def fake(files, submission_file, content, *, runs=3, timeout=60):
        log.append({"content": content, "runs": runs})
        return 3 * runs, 4 * runs, [TestFailure(test="test_b", message="boom")]

    monkeypatch.setattr(course_mod, "run_tests", fake)
    return log


def post(body=None, sid="s129", ip=None, headers=None, **over):
    body = {"action": "run", "course_id": COURSE, "milestone_id": MS, "code": "x = 1",
            **(body or {}), **over}
    h = {"x-forwarded-for": ip or f"10.1.0.{next(_ip)}", **(headers or {})}
    return TestClient(app_mod.app).post(URL.format(sid), json=body, headers=h)


def test_route_is_off_by_default_and_runs_nothing(monkeypatch, calls):
    monkeypatch.undo()  # drop the fixture's switch-on
    assert app_mod.RUN_ROUTE_ENABLED is False
    app_mod.SESSIONS["s129"] = {"mode": "agent", "state": {}}
    assert post().status_code == 403
    assert calls == []


def test_unknown_action_is_rejected_and_nothing_runs(calls):
    r = post(action="stuck")
    assert r.status_code == 422
    assert calls == []


def test_missing_action_is_rejected(calls):
    r = TestClient(app_mod.app).post(
        URL.format("s129"), json={"course_id": COURSE, "milestone_id": MS, "code": "x"})
    assert r.status_code == 422 and calls == []


def test_run_returns_counts_from_check_submission_run_three_times(calls):
    r = post()
    assert r.status_code == 200
    body = r.json()
    assert calls == [{"content": "x = 1", "runs": 3}]
    assert body["tests_total"] == 4  # distinct tests, not 12 test-runs
    assert body["tests_passed"] == 3  # tests that passed all runs
    assert body["result"]["passed"] == 9 and body["result"]["total"] == 12
    assert body["result"]["failures"][0]["test"] == "test_b"
    assert body["run_count"] == 1


def test_run_with_real_runner_passes_reference_solution():
    from pathlib import Path
    ref = Path("courses/support_bot/milestones/02_refund/reference/support_agent.py").read_text()
    r = post(code=ref)
    assert r.status_code == 200
    body = r.json()
    assert body["tests_passed"] == body["tests_total"] > 0
    assert body["result"]["failures"] == []


def test_session_keeps_run_count_per_milestone(calls):
    assert post().json()["run_count"] == 1
    assert post().json()["run_count"] == 2
    assert post().json()["run_count"] == 3
    assert post(milestone_id="order_status_tool").json()["run_count"] == 1


def test_session_keeps_last_result_and_submission(calls):
    post()
    assert "test_b" in repr(app_mod.SESSIONS["s129"])  # last TestResult stored on the session
    assert "x = 1" in repr(app_mod.SESSIONS["s129"])   # and the submission


def test_unknown_session_is_404_naming_it(calls):
    r = post(sid="nope999")
    assert r.status_code == 404 and "nope999" in r.text and calls == []


def test_demo_token_is_required(monkeypatch, calls):
    monkeypatch.setattr(guards, "DEMO_TOKEN", "sekret")
    assert post().status_code == 401
    assert post(headers={"x-demo-token": "sekret"}).status_code == 200
    assert len(calls) == 1


def test_rate_limit_61st_run_from_one_ip_is_429(calls):
    ip = "10.9.9.9"
    codes = [post(ip=ip).status_code for _ in range(61)]
    assert codes[:60] == [200] * 60 and codes[60] == 429
    assert len(calls) == 60
    assert post(ip="10.9.9.10").status_code == 200  # other IPs unaffected


def test_third_concurrent_run_is_429(monkeypatch):
    started, release = threading.Semaphore(0), threading.Event()
    ran = []

    def slow(files, submission_file, content, *, runs=3, timeout=60):
        ran.append(content)
        started.release()
        release.wait(10)
        return 4 * runs, 4 * runs, []

    monkeypatch.setattr(course_mod, "run_tests", slow)
    # One session per request: since #139 runs on the same session queue one at a time, so the
    # shared 2-slot limit is only reached by runs on different sessions.
    for sid in ("s129a", "s129b", "s129c"):
        app_mod.SESSIONS[sid] = dict(app_mod.SESSIONS["s129"])
    out = []
    ts = [threading.Thread(target=lambda sid=sid: out.append(post(sid=sid).status_code)) for sid in ("s129a", "s129b")]
    for t in ts:
        t.start()
    assert started.acquire(timeout=10) and started.acquire(timeout=10)
    try:
        assert post(sid="s129c").status_code == 429
        assert len(ran) == 2
    finally:
        release.set()
        for t in ts:
            t.join(10)
    assert out == [200, 200]
    assert post().status_code == 200  # slot freed afterwards


def test_unknown_milestone_is_404_naming_it(calls):
    r = post(milestone_id="no_such_milestone")
    assert r.status_code == 404 and "no_such_milestone" in r.text and calls == []


def test_unknown_course_is_404_naming_it(calls):
    r = post(course_id="no_such_course")
    assert r.status_code == 404 and "no_such_course" in r.text and calls == []


def test_course_id_cannot_escape_the_courses_folder(calls):
    r = post(course_id="../tests")
    assert r.status_code == 404 and calls == []


def test_hanging_code_gives_timeout_failure_and_server_stays_up(monkeypatch):
    monkeypatch.setattr(course_mod, "run_tests", lambda *a, **k: (
        0, 0, [TestFailure(test="(timeout)", message="timeout after 60s (run 1)")]))
    r = post(code="while True: pass")
    assert r.status_code == 200
    body = r.json()
    assert body["tests_passed"] == 0 and body["tests_total"] is None
    assert body["result"]["failures"][0]["test"] == "(timeout)"
    assert TestClient(app_mod.app).get("/health").status_code == 200


def test_oversize_code_refused_before_running(calls):
    assert post(code="a" * 50_001).status_code == 422
    assert calls == []


def test_code_at_the_cap_is_accepted(calls):
    assert post(code="a" * 50_000).status_code == 200

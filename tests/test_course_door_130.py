"""Issue #130: a door for the support-bot course (public view, session route, work screen).

Assumed public interface (from the issue's Interface section):
  - Milestone.starter_code: str = ""; every support_bot milestone has non-empty starter code
  - LoadedCourse.public_view() allow-list; GET /courses; GET /courses/{id}
  - POST /courses/{id}/sessions {"user_id"} -> {"session_id"}; budget, then 429, then 404
  - GET /agent/sessions/{id} on a course session -> {"kind": "course", ...}; respond_stream -> 409
  - docs/visual/index.html: .course-door, #work, #code, #run, #tests, #tutor-text
No LLM or network is used; the test runner is mocked.
"""

import itertools
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.course as course_mod
import src.server.app as app_mod
import src.server.guards as guards
from src.schemas import Milestone, TestFailure
from src.server.session_store import MemorySessionStore

from test_visual_accessibility import HTML

ROOT = Path(__file__).resolve().parent.parent
COURSE = "support_bot"
_ip = itertools.count(1)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(guards, "DEMO_TOKEN", "", raising=False)
    monkeypatch.setattr(app_mod, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(app_mod, "STORE", MemorySessionStore(), raising=False)

    def fake(files, submission_file, content, *, runs=3, timeout=60):
        return 3 * runs, 4 * runs, [TestFailure(test="test_b", message="boom")]

    monkeypatch.setattr(course_mod, "run_tests", fake)


def client():
    return TestClient(app_mod.app, raise_server_exceptions=False)


def hdr():
    return {"x-forwarded-for": f"10.3.0.{next(_ip)}"}


def make_session(user="learner-1"):
    r = client().post(f"/courses/{COURSE}/sessions", json={"user_id": user}, headers=hdr())
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


# ---- course.json / schema ----

def test_each_milestone_has_starter_code_without_the_solution():
    data = json.loads((ROOT / "courses" / COURSE / "course.json").read_text())
    assert len(data["milestones"]) >= 2
    for m in data["milestones"]:
        code = m.get("starter_code", "")
        assert code.strip(), m["id"]
        assert "NotImplementedError" in code or "paste" in code.lower()
        ref = ROOT / "courses" / COURSE / m["reference_solution"] / m["submission_file"]
        if ref.exists():
            assert code.strip() != ref.read_text().strip()


def test_starter_code_defaults_to_empty_for_old_course_files():
    assert Milestone.model_fields["starter_code"].default == ""


# ---- public view ----

def test_public_view_has_only_the_allowed_fields_in_order():
    view = app_mod._course(COURSE).public_view()
    assert set(view) == {"id", "title", "milestones"}
    orders = [m["order"] for m in view["milestones"]]
    assert orders == sorted(orders) and len(orders) >= 2
    for m in view["milestones"]:
        assert set(m) == {"id", "order", "title", "brief", "submission_file",
                          "starter_code", "test_names", "scene"}
        assert set(m["brief"]) == {"why", "done_looks_like", "you_start_with"}
        assert m["starter_code"].strip()
    assert view["milestones"][0]["test_names"] == [
        "test_tool_spec_has_a_description",
        "test_lookup_returns_status_for_known_order",
        "test_unknown_order_gives_a_clear_error",
    ]


def test_course_route_never_leaks_solutions_or_test_bodies():
    r = client().get(f"/courses/{COURSE}")
    assert r.status_code == 200
    body = r.text
    assert r.json()["id"] == COURSE
    for secret in ("reference_solution", "method_questions", "judge_rubric", "assert ",
                   "wrong_answer", "milestones/01_order_status"):
        assert secret not in body
    solution = (ROOT / "courses" / COURSE / "milestones" / "01_order_status" / "reference"
                / "support_agent.py").read_text()
    body_lines = {ln.strip() for ln in solution.splitlines() if len(ln.strip()) > 25}
    assert not any(ln in body for ln in body_lines if "ORDERS" not in ln and '"' not in ln)


@pytest.mark.parametrize("bad", ["nope", "%2e%2e", "support_bot%2f..", "docs"])
def test_unknown_course_is_404(bad):
    assert client().get(f"/courses/{bad}").status_code == 404
    r = client().post(f"/courses/{bad}/sessions", json={"user_id": "u"}, headers=hdr())
    assert r.status_code == 404


def test_course_list_has_the_code_courses():
    r = client().get("/courses")
    assert r.status_code == 200
    assert {"id": COURSE, "title": app_mod._course(COURSE).title} in r.json()["courses"]
    assert all(set(c) == {"id", "title"} for c in r.json()["courses"])


# ---- sessions ----

def test_course_session_is_saved_and_run_route_accepts_it():
    sid = make_session("learner-9")
    saved = app_mod.STORE.get(sid)
    assert saved["mode"] == "agent" and saved["kind"] == "course"
    assert saved["user_id"] == "learner-9" and saved["course_id"] == COURSE
    assert saved["cost_usd"] == 0.0
    ms = app_mod._course(COURSE).milestones[0].id
    r = client().post(f"/agent/sessions/{sid}/action", headers=hdr(),
                      json={"action": "run", "course_id": COURSE, "milestone_id": ms,
                            "code": "x = 1"})
    assert r.status_code == 200
    assert r.json()["tests_total"] == 4


def test_reading_a_fresh_course_session_does_not_crash():
    sid = make_session()
    r = client().get(f"/agent/sessions/{sid}")
    assert r.status_code == 200
    assert r.json()["kind"] == "course" and r.json()["course_id"] == COURSE
    assert r.json()["last_result"] is None


def test_respond_stream_on_a_course_session_is_409():
    sid = make_session()
    r = client().post(f"/agent/sessions/{sid}/respond_stream", json={"message": "hi"})
    assert r.status_code == 409


def test_session_start_checks_budget_first(monkeypatch):
    monkeypatch.setattr(app_mod, "daily_budget_exhausted", lambda: True)
    monkeypatch.setattr(app_mod.rate_limiter, "check", lambda ip: False)
    r = client().post(f"/courses/{COURSE}/sessions", json={"user_id": "u"}, headers=hdr())
    assert r.status_code == guards.budget_exhausted_response().status_code


def test_session_start_is_rate_limited_per_ip(monkeypatch):
    monkeypatch.setattr(app_mod.rate_limiter, "check", lambda ip: False)
    r = client().post(f"/courses/{COURSE}/sessions", json={"user_id": "u"}, headers=hdr())
    assert r.status_code == 429


@pytest.mark.parametrize("body", [{}, {"user_id": ""}, {"user_id": "x" * 5000}])
def test_session_start_rejects_bad_user_id(body):
    r = client().post(f"/courses/{COURSE}/sessions", json=body, headers=hdr())
    assert r.status_code == 422


# ---- the page ----

def _script():
    return "\n".join(re.findall(r"<script[^>]*>(.*?)</script>", HTML, flags=re.S))


def test_home_page_has_course_doors_from_the_course_list():
    assert "course-door" in HTML
    assert "/courses" in _script()
    assert "visitorId()" in _script()


def test_work_screen_has_editor_run_tests_and_teacher_panel():
    for i in ("work", "code", "run", "tests", "tutor-text"):
        assert re.search(rf'id="{i}"', HTML), i
    assert re.search(r'<textarea[^>]*id="code"', HTML)
    assert re.search(r'<button[^>]*id="run"', HTML)
    assert "line" in HTML.lower() and "gutter" in HTML.lower()


def test_run_posts_the_run_action_and_disables_while_running():
    js = _script()
    assert '"run"' in js or "'run'" in js
    for key in ("course_id", "milestone_id", "code", "action_id"):
        assert key in js
    assert "disabled" in js and "running" in js.lower()
    assert "tests_passed" in js and "tests_total" in js
    assert "Ran out of time" in js
    assert "Next milestone" in js


def test_teacher_text_and_test_list_use_text_content_only():
    js = _script()
    for el in ("tutor-text", "tests"):
        assert not re.search(rf'getElementById\(["\']{el}["\']\)\.innerHTML', js)
    assert "#tutor-text" in js or "tutor-text" in js
    assert "textContent" in js

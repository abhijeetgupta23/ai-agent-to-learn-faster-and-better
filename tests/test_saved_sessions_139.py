"""Issue #139: sessions are saved server-side and survive a restart.

Assumed public interface (from the issue's Interface section):
  - src.server.session_store: SessionStore, SqliteSessionStore(path), MemorySessionStore(),
    StoreUnavailable. A store is used like a mapping: store[sid] = session dict,
    store.get(sid) -> dict | None.
  - app_mod.STORE replaces app_mod.SESSIONS; app_mod.now() returns an aware datetime.
  - GET /agent/sessions/{id} -> {piece, rung, hints, runs, last_result, paused}
  - optional "action_id" on the action body; a repeat is ignored and returns the same answer.
  - StoreUnavailable -> 503, evidence log unchanged.
No LLM or network is used; the test runner is mocked.
"""

import itertools
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import src.course as course_mod
import src.server.app as app_mod
import src.server.guards as guards
from src.agent.teacher_state import TeacherState
from src.schemas import TestFailure

COURSE = "support_bot"
MS = "refund_tool"
_ip = itertools.count(1)
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setattr(app_mod, "RUN_ROUTE_ENABLED", True, raising=False)
    monkeypatch.setattr(guards, "DEMO_TOKEN", "", raising=False)
    monkeypatch.setattr(app_mod, "now", lambda: T0, raising=False)

    def fake(files, submission_file, content, *, runs=3, timeout=60):
        return 3 * runs, 4 * runs, [TestFailure(test="test_b", message="boom")]

    monkeypatch.setattr(course_mod, "run_tests", fake)


def _session(piece="p1", **over):
    ts = TeacherState(piece_id=piece, user_id="", rung_allowed=2, runs=2, hints=["h1", "h2", "h3"])
    s = {"mode": "agent", "user_id": "u", "domain_id": "d", "state": {}, "cost_usd": 0.0,
         "teacher_state": ts}
    s.update(over)
    return s


def _use(monkeypatch, store, **sessions):
    from src.server.session_store import SessionStore  # noqa: F401  (name must exist)

    monkeypatch.setattr(app_mod, "STORE", store, raising=False)
    for sid, s in sessions.items():
        store[sid] = s
    return TestClient(app_mod.app, raise_server_exceptions=False)


def run(c, sid, **extra):
    body = {"action": "run", "course_id": COURSE, "milestone_id": MS, "code": "x = 1", **extra}
    return c.post(f"/agent/sessions/{sid}/action", json=body,
                  headers={"x-forwarded-for": f"10.9.0.{next(_ip)}"})


def get(c, sid):
    return c.get(f"/agent/sessions/{sid}")


def test_saved_session_survives_restart_with_identical_state(monkeypatch, tmp_path):
    from src.server.session_store import SqliteSessionStore

    db = tmp_path / "s.sqlite"
    c = _use(monkeypatch, SqliteSessionStore(db), s1=_session())
    assert run(c, "s1").status_code == 200
    before = get(c, "s1").json()
    assert before["piece"] == "p1" and before["rung"] == 2 and before["hints"] == 3
    assert before["runs"] >= 3 and before["last_result"] is not None

    c2 = _use(monkeypatch, SqliteSessionStore(db))  # simulated restart: new store, same file
    after = get(c2, "s1")
    assert after.status_code == 200
    for k in ("piece", "rung", "hints", "runs", "last_result"):
        assert after.json()[k] == before[k], k


def test_two_courses_keep_separate_state(monkeypatch):
    from src.server.session_store import MemorySessionStore

    c = _use(monkeypatch, MemorySessionStore(),
             a=_session(piece="course-a-piece"), b=_session(piece="course-b-piece"))
    b_before = get(c, "b").json()
    assert run(c, "a").status_code == 200
    assert get(c, "b").json() == b_before
    assert get(c, "a").json()["runs"] == b_before["runs"] + 1


def test_same_action_id_twice_changes_state_once_and_returns_same_answer(monkeypatch):
    from src.server.session_store import MemorySessionStore

    c = _use(monkeypatch, MemorySessionStore(), s1=_session())
    first = run(c, "s1", action_id="act-1")
    runs_after_first = get(c, "s1").json()["runs"]
    second = run(c, "s1", action_id="act-1")
    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert get(c, "s1").json()["runs"] == runs_after_first
    run(c, "s1", action_id="act-2")  # a new id does count
    assert get(c, "s1").json()["runs"] == runs_after_first + 1


def test_session_reads_paused_after_30_idle_minutes_and_next_action_resumes(monkeypatch):
    from src.server.session_store import MemorySessionStore

    clock = {"t": T0}
    c = _use(monkeypatch, MemorySessionStore(), s1=_session())
    monkeypatch.setattr(app_mod, "now", lambda: clock["t"], raising=False)
    assert run(c, "s1", action_id="a1").status_code == 200
    assert get(c, "s1").json()["paused"] is False
    clock["t"] = T0 + timedelta(minutes=31)
    assert get(c, "s1").json()["paused"] is True
    assert run(c, "s1", action_id="a2").status_code == 200
    assert get(c, "s1").json()["paused"] is False


def test_unknown_session_id_is_404_and_nothing_is_created(monkeypatch):
    from src.server.session_store import MemorySessionStore

    store = MemorySessionStore()
    c = _use(monkeypatch, store, s1=_session())
    assert get(c, "nope").status_code == 404
    assert run(c, "nope", action_id="x").status_code == 404
    assert store.get("nope") is None


def test_database_down_is_503_with_no_partial_write(monkeypatch, tmp_path):
    from src.server.session_store import MemorySessionStore, StoreUnavailable

    store = MemorySessionStore()
    c = _use(monkeypatch, store, s1=_session())
    before = get(c, "s1").json()
    ev_dir = tmp_path / "store"
    files_before = sorted(p.name for p in ev_dir.rglob("*")) if ev_dir.exists() else []

    def down(*a, **k):
        raise StoreUnavailable("db down")

    for name in ("get", "__getitem__", "__setitem__", "save", "load"):
        if hasattr(store, name):
            monkeypatch.setattr(store, name, down)
    r = run(c, "s1", action_id="z")
    assert r.status_code == 503
    assert r.json().get("detail")
    files_after = sorted(p.name for p in ev_dir.rglob("*")) if ev_dir.exists() else []
    assert files_after == files_before
    assert before["runs"] == 2

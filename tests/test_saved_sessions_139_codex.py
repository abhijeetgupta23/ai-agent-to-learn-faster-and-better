"""Gates for Codex's findings on PR 158 (#139)."""

import threading
from pathlib import Path

from fastapi.testclient import TestClient

import src.course as course_mod
import src.server.app as app_mod
from src.server.session_store import MemorySessionStore, StoreUnavailable
from test_saved_sessions_139 import _env, _session, _use, get, run  # noqa: F401  (fixture reused)


def test_two_overlapping_taps_with_one_action_id_run_once(monkeypatch):
    # Round 1, P1: overlapping requests on one session each ran their side effect.
    started, release, ran = threading.Event(), threading.Event(), []

    def slow(files, submission_file, content, *, runs=3, timeout=60):
        ran.append(content)
        started.set()
        release.wait(10)
        return 4 * runs, 4 * runs, []

    monkeypatch.setattr(course_mod, "run_tests", slow)
    c = _use(monkeypatch, MemorySessionStore(), s1=_session())
    out = []
    t = threading.Thread(target=lambda: out.append(run(c, "s1", action_id="tap-1").json()))
    t.start()
    assert started.wait(10)
    t2 = threading.Thread(target=lambda: out.append(run(c, "s1", action_id="tap-1").json()))
    t2.start()
    release.set()
    t.join(10)
    t2.join(10)
    assert len(ran) == 1
    assert len(out) == 2 and out[0] == out[1]
    assert get(c, "s1").json()["runs"] == 3


def test_start_checks_saving_before_any_model_call(monkeypatch):
    # Round 1, P2: start_stream found saving was down only after graph extraction.
    store = MemorySessionStore()

    def down():
        raise StoreUnavailable("disk gone")

    monkeypatch.setattr(store, "ping", down)
    monkeypatch.setattr(app_mod, "STORE", store)
    called = []
    monkeypatch.setattr(app_mod, "extract_learning_graph", lambda *a, **k: called.append(1))
    c = TestClient(app_mod.app, raise_server_exceptions=False)
    r = c.post("/agent/sessions/start_stream",
               json={"user_id": "u", "domain_id": "d", "source_text": "some text", "domain_title": "T"})
    assert r.status_code == 503 and "Saving is down" in r.text
    assert called == []


def test_a_stream_that_never_starts_does_not_hold_the_session(monkeypatch):
    # A lock taken before the stream starts would stay held if the client left first.
    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    store["s1"] = _session()
    resp = app_mod.agent_respond_stream("s1", app_mod.RespondRequest(correct=True))
    del resp  # never iterated
    lock = app_mod._lock_for("s1")
    assert lock.acquire(timeout=2), "the route kept the session lock for a stream that never ran"
    lock.release()


def test_reopen_returns_the_last_turn_and_the_page_restores_it(monkeypatch):
    # Round 1, P1: a refresh started a new lesson; the page never read the saved one.
    store = MemorySessionStore()
    s = _session(last_events=["event: teacher_turn\ndata: {}\n\n"])
    c = _use(monkeypatch, store, s1=s)
    body = get(c, "s1").json()
    assert body["last_events"] == ["event: teacher_turn\ndata: {}\n\n"]
    page = (Path(__file__).resolve().parents[1] / "docs" / "visual" / "index.html").read_text()
    assert "lf.session" in page and "localStorage" in page
    assert "/agent/sessions/" in page and "last_events" in page


def test_a_failed_reply_still_saves_the_recorded_answer(monkeypatch):
    # Round 2, P2: a teacher error after the answer was recorded left the saved session behind
    # the evidence log (runs and rung lost, evidence rows kept).
    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    monkeypatch.setattr(app_mod, "TEACHER_VERSION", "v2")

    def boom(*a, **k):
        raise RuntimeError("model down")

    monkeypatch.setattr(app_mod, "run_teacher_turn", boom)
    store["s1"] = _session()  # runs=2, rung 2
    c = TestClient(app_mod.app, raise_server_exceptions=False)
    r = c.post("/agent/sessions/s1/respond_stream", json={"correct": False, "action_id": "t1"})
    assert "event: error" in r.text and "turn_done" not in r.text
    saved = get(c, "s1").json()
    assert saved["runs"] == 3 and saved["rung"] == 3
    # The failed tap is not claimed: trying again runs again.
    r2 = c.post("/agent/sessions/s1/respond_stream", json={"correct": False, "action_id": "t1"})
    assert "event: error" in r2.text and get(c, "s1").json()["runs"] == 4


def test_a_late_restore_cannot_replace_a_new_lesson():
    # Round 3, P2: a restore GET that came back after "start" replayed the old lesson.
    page = (Path(__file__).resolve().parents[1] / "docs" / "visual" / "index.html").read_text()
    restore = page[page.index("async function restoreSession()"):]
    restore = restore[:restore.index("\n}\n")]
    start = page[page.index("function startSession() {"):][:400]
    reset = page[page.index("function resetToSetup() {"):][:200]
    assert "restoreGen++" in start and "restoreGen++" in reset
    after_fetch = restore[restore.index("await fetch("):]
    assert after_fetch.index("gen !== restoreGen") < after_fetch.index("currentSessionId = id")


def test_a_short_reply_keeps_the_lesson_card_for_reopening():
    # Round 4, P2: a help turn or a blocked note replaced the saved lesson card.
    s = _session()
    lesson = ["event: teacher_turn\ndata: {\"text\": \"lesson\"}\n\n", "event: turn_done\ndata: {}\n\n"]
    app_mod._keep_turn(s, lesson)
    app_mod._keep_turn(s, ["event: teacher_turn\ndata: {\"text\": \"hint\"}\n\n", "event: turn_done\ndata: {}\n\n"])
    assert s["last_events"][:2] == lesson and "hint" in s["last_events"][2]
    for i in range(20):
        app_mod._keep_turn(s, [f"event: teacher_turn\ndata: {{\"text\": \"t{i}\"}}\n\n"])
    assert s["last_events"][:2] == lesson  # the first card of the piece stays
    assert len(s["replay_turns"]) == app_mod.KEEP_TURNS and "t19" in s["last_events"][-1]
    s["teacher_state"].piece_id = "p2"  # a new piece starts afresh
    app_mod._keep_turn(s, ["event: teacher_turn\ndata: {\"text\": \"next piece\"}\n\n"])
    assert len(s["last_events"]) == 1 and "next piece" in s["last_events"][0]
    page = (Path(__file__).resolve().parents[1] / "docs" / "visual" / "index.html").read_text()
    restore = page[page.index("async function restoreSession()"):]
    assert 'querySelectorAll("#feed .respond")' in restore  # only the latest card keeps its controls


def test_leaving_mid_stream_still_saves_the_recorded_answer(monkeypatch):
    # Round 5, P2: a refresh after the answer was recorded but before turn_done lost the runs/rung.
    import asyncio
    import gc

    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    monkeypatch.setattr(app_mod, "TEACHER_VERSION", "v2")
    monkeypatch.setattr(app_mod, "run_teacher_turn", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("never reached")))
    store["s1"] = _session()  # runs=2, rung 2
    resp = app_mod.agent_respond_stream("s1", app_mod.RespondRequest(correct=False, action_id="t1"))

    async def first_event_then_leave(it):
        await it.__anext__()
        await it.aclose()

    asyncio.run(first_event_then_leave(resp.body_iterator))
    del resp
    gc.collect()
    ts = store.get("s1")["teacher_state"]
    assert ts.runs == 3 and ts.rung_allowed == 3
    lock = app_mod._lock_for("s1")
    assert lock.acquire(timeout=2)
    lock.release()


def test_replayed_earlier_turns_are_not_answerable_again():
    # Round 5, P2: a replayed, already-answered quiz came back live and could count twice.
    page = (Path(__file__).resolve().parents[1] / "docs" / "visual" / "index.html").read_text()
    restore = page[page.index("async function restoreSession()"):]
    restore = restore[:restore.index("\n}\n")]
    replay = restore.index("for (const ev of saved.last_events)")
    assert restore.index(".inert = true", replay) > replay
    assert "slice(0, -1)" in restore  # the latest item keeps its controls

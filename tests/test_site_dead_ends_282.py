"""The lesson never leaves the learner stuck: the server half (a lesson can be answered as soon as it
is on the page, and is not written twice) and the page half (stopped card, way home, recordings).
Offline: every model call is faked."""

import json
import re
import threading
import time
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.server.app as app_mod
from src.agent import autonomous
from src.memory.store import MemoryStore
from src.schemas import ConceptNode, LearningGraph
from src.server.session_store import MemorySessionStore
from test_judge_gate_189_page import node, play

REPLAYS = Path(__file__).resolve().parents[1] / "docs" / "visual" / "replays"
READING = {"type": "reading", "title": "Tokens", "body": "A token is a piece of text.", "key_takeaways": ["a"]}
STEP = {"step_number": 1, "concept_id": "c1", "modality": "reading", "pedagogy_principle": "x", "rationale": "y"}


# ---- the agent's turn ends with the lesson ----

def _client(replies):
    class _Stream:
        def __init__(self, reply):
            self.reply = reply

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            return iter([])

        def get_final_message(self):
            return self.reply

    class _Client:
        class messages:  # noqa: N801
            @staticmethod
            def stream(**kw):
                return _Stream(replies.pop(0))

    return _Client


def _reply(*blocks, stop="tool_use"):
    return types.SimpleNamespace(content=list(blocks), stop_reason=stop,
                                 usage=types.SimpleNamespace(input_tokens=1, output_tokens=1))


def _tool(name, id="t1"):
    return types.SimpleNamespace(type="tool_use", id=id, name=name, input={})


def _text(text):
    return types.SimpleNamespace(type="text", text=text)


def test_a_taught_lesson_ends_the_turn(monkeypatch):
    # The model used to be asked once more, and wrote the whole lesson out again as raw text.
    replies = [_reply(_tool("teach")), _reply(_text("# Tokens, again"), stop="end_turn")]
    monkeypatch.setattr(autonomous, "get_client", lambda: _client(replies))
    monkeypatch.setattr(autonomous, "_execute_tool", lambda *a, **k: "taught")
    state, seen = {"messages": []}, []
    autonomous.run_agent_turn(state, "go", lambda t, p: seen.append(t))
    assert len(replies) == 1, "the model was called again after the lesson"
    assert "agent_text" not in seen
    assert state["messages"][-1]["role"] == "user", "the tool result is kept for the next turn"


def test_a_failed_teach_lets_the_model_try_again(monkeypatch):
    replies = [_reply(_tool("teach")), _reply(_tool("teach", "t2")), _reply(_text("x"), stop="end_turn")]
    monkeypatch.setattr(autonomous, "get_client", lambda: _client(replies))
    tries = []

    def execute(*a, **k):
        tries.append(1)
        if len(tries) == 1:
            raise ValueError("bad step")
        return "taught"

    monkeypatch.setattr(autonomous, "_execute_tool", execute)
    autonomous.run_agent_turn({"messages": []}, "go", lambda *a: None)
    assert len(tries) == 2 and len(replies) == 1


# ---- the lesson can be answered while its game is still being written ----

@pytest.fixture
def kickoff(monkeypatch, tmp_path):
    graph = LearningGraph(domain_id="d", domain_title="D", source_hash="h", edges=[],
                          nodes=[ConceptNode(concept_id="c1", name="C1", description="x", difficulty=1)])
    monkeypatch.setattr(app_mod, "extract_learning_graph", lambda *a, **k: graph)
    monkeypatch.setattr(app_mod, "STORE", MemorySessionStore())
    monkeypatch.setattr(app_mod, "store", MemoryStore(str(tmp_path)))
    monkeypatch.setattr(app_mod.rate_limiter, "check", lambda ip: True)

    def start(agent):
        monkeypatch.setattr(app_mod, "run_agent_turn", agent)
        r = TestClient(app_mod.app).post("/agent/sessions/start_stream", json={
            "user_id": "u", "domain_id": "d", "source_text": "text", "domain_title": "D"})
        start.text = r.text
        names = re.findall(r"^event: (\w+)", r.text, re.M)
        return names, re.search(r'"session_id":\s*"(\w+)"', r.text).group(1)

    return start


def _lesson_then_game(state, message, emit):
    emit("artifact", {"step": STEP, "artifact": READING})
    emit("play", {"step_number": 1, "play": {}})


def test_the_session_is_ready_with_the_lesson_not_after_its_game(kickoff):
    names, sid = kickoff(_lesson_then_game)
    assert names.index("session_ready") == names.index("artifact") + 1
    assert names.index("play") > names.index("session_ready")
    assert names.count("session_ready") == 1
    assert any("event: play" in e for e in app_mod.STORE[sid]["last_events"]), "a reopened page has the game"


def test_a_turn_without_a_lesson_still_ends_ready(kickoff):
    names, _ = kickoff(lambda state, message, emit: emit("agent_text", {"text": "hi"}))
    assert names.count("session_ready") == 1


def test_a_reopened_page_can_redraw_the_map_and_shows_one_lesson(kickoff):
    _, sid = kickoff(_lesson_then_game)
    events = app_mod.STORE[sid]["last_events"]
    for name in ("graph", "learner", "artifact"):
        assert sum(e.startswith(f"event: {name}\n") for e in events) == 1, name


def test_a_quiet_server_says_it_is_still_there_and_the_pings_are_not_saved(kickoff, monkeypatch):
    monkeypatch.setattr(app_mod, "PING_SECONDS", 0.02)

    def slow(state, message, emit):
        time.sleep(0.2)
        _lesson_then_game(state, message, emit)

    _, sid = kickoff(slow)
    assert app_mod.PING in kickoff.text
    assert not any(e == app_mod.PING for e in app_mod.STORE[sid]["last_events"])


def test_an_answer_sent_while_the_game_is_written_is_not_overwritten(monkeypatch):
    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    sess = {"state": {"steps_taught": 1}, "cost_usd": 0.0}
    app_mod._save_first_turn("s1", sess, ["event: artifact\ndata: {}\n\n"], 0.10)
    ahead = {**store["s1"], "answered": True, "cost_usd": 0.15, "last_events": ["the answer's turn"]}
    store["s1"] = ahead
    app_mod._save_first_turn("s1", sess, ["event: artifact\ndata: {}\n\n", "event: play\ndata: {}\n\n"], 0.12)
    saved = store["s1"]
    assert saved["last_events"] == ["the answer's turn"]
    assert saved["cost_usd"] == pytest.approx(0.17), "0.15 plus the 0.02 the game cost"


def test_a_page_that_stops_listening_still_gets_the_game_saved_and_its_cost_counted(monkeypatch):
    # Codex, PR 284: an answer sent early closes the first stream while paid work is still running.
    monkeypatch.setattr(app_mod, "STORE", MemorySessionStore())
    go_on, saves = threading.Event(), []
    keep = app_mod._save_first_turn
    monkeypatch.setattr(app_mod, "_save_first_turn", lambda *a: (keep(*a), saves.append(a[3])))

    def agent(state, message, emit):
        emit("artifact", {"step": STEP, "artifact": READING})
        go_on.wait(5)
        meter.total_usd += 0.25
        emit("play", {"step_number": 1, "play": {}})

    monkeypatch.setattr(app_mod, "run_agent_turn", agent)
    kept, meter = [], app_mod.cost.CostMeter()
    sess = {"state": {"steps_taught": 1}, "cost_usd": 0.0}
    stream = app_mod._agent_events({}, "go", meter, kept,
                                   lambda: app_mod._save_first_turn("s1", sess, kept, meter.total_usd))
    assert "artifact" in next(stream)
    stream.close()
    go_on.set()
    for _ in range(100):
        if saves:
            break
        time.sleep(0.02)
    saved = app_mod.STORE["s1"]
    assert saved["cost_usd"] == pytest.approx(0.25)
    assert any("event: play" in e for e in saved["last_events"])


def test_a_format_tap_during_the_first_turn_is_kept(monkeypatch):
    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    sess = {"state": {"steps_taught": 1}, "cost_usd": 0.0, "format_choice": "picture_text"}
    app_mod._save_first_turn("s1", sess, [], 0.1)
    store["s1"] = {**store["s1"], "format_choice": "text"}
    app_mod._save_first_turn("s1", sess, [], 0.1)
    assert store["s1"]["format_choice"] == "text"


# ---- the page ----

def _feed(got):
    return re.sub(r"\s+", " ", got)


@node
@pytest.mark.parametrize("stream,says", [
    ({"status": 429, "body": {"message": "Too many sessions."}}, "Too many sessions."),
    ({"events": [["graph", {"nodes": []}]], "breaks": True}, "The connection dropped"),
    ({"events": [["error", {"message": "The tutor is busy."}]]}, "The tutor is busy."),
], ids=["refused", "dropped", "server error"])
def test_a_lesson_that_stops_offers_another_go_and_a_way_home(stream, says):
    got = play("""startSession(); await page.tick(); await page.tick();
        return { feed: page.byId("feed").textContent, start: page.byId("start").disabled };""", stream=stream)
    feed = _feed(got["feed"])
    assert says in feed and "Try again" in feed and "Back to home" in feed
    assert got["start"] is False


@node
def test_a_line_that_goes_silent_is_given_up():
    # A restart left the stream open with nothing on it, and the page waited for good.
    got = play("""const real = setTimeout; setTimeout = (f, ms) => real(f, ms === 60000 ? 30 : ms);
        startSession(); await new Promise(r => real(r, 120));
        return page.byId("feed").textContent;""", stream={"events": [["graph", {"nodes": []}]], "hangs": True})
    assert "The connection dropped" in got and "Try again" in got


@node
def test_a_drop_after_the_lesson_keeps_the_lesson():
    stream = {"events": [["artifact", {"step": STEP, "artifact": READING}],
                         ["session_ready", {"session_id": "sid9"}]], "breaks": True}
    got = play("""startSession(); await page.tick(); await page.tick();
        return page.byId("feed").textContent;""", stream=stream)
    assert "A token is a piece of text." in got and "Your lesson stopped" not in got


@node
def test_the_logo_goes_home_and_keeps_the_open_lesson():
    stream = {"events": [["artifact", {"step": STEP, "artifact": READING}],
                         ["session_ready", {"session_id": "sid9"}]]}
    got = play("""startSession(); await page.tick(); await page.tick();
        goHome();
        return { home: page.shown("home"), split: page.shown("split"), resume: page.shown("resume"),
                 label: page.byId("resume").textContent, saved: page.storage()["lf.session"] };""", stream=stream)
    assert got == {"home": True, "split": False, "resume": True, "label": "Back to your lesson", "saved": "sid9"}


@node
def test_the_model_repeating_its_lesson_as_text_is_not_shown():
    stream = {"events": [["artifact", {"step": STEP, "artifact": READING}],
                         ["agent_text", {"text": "## Raw copy"}]]}
    got = play('startSession(); await page.tick(); await page.tick(); return page.byId("feed").textContent;',
               stream=stream)
    assert "Raw copy" not in got


@node
def test_a_replay_is_a_recording_and_leaves_the_visitors_lesson_alone():
    replay = [["graph", {"nodes": [{"id": "c1", "name": "C1", "prerequisites": []}]}],
              ["artifact", {"step": STEP, "artifact": READING}]]
    got = play("""localStorage.setItem("lf.session", "mine"); runFeatured(0); await new Promise(r => setTimeout(r, 1600));
        return { feed: page.byId("feed").textContent, saved: page.storage(), posts: page.calls.filter(c => c.method === "POST" && /sessions/.test(c.url)).length,
                 warmup: !!page.byId("warmup"), asks: !!page.document.querySelector("#feed .respond") };""",
               replay=replay)
    assert "A token is a piece of text." in got["feed"] and "Start my own lesson" in got["feed"]
    assert got["posts"] == 0, "a recording starts no session"
    assert got["saved"]["lf.session"] == "mine"
    assert not got["warmup"] and not got["asks"]


@pytest.mark.parametrize("i", [0, 1, 2])
def test_each_replay_holds_what_the_page_needs(i):
    events = json.loads((REPLAYS / f"{i}.json").read_text())
    names = [e[0] for e in events]
    assert names[:4] == ["graph", "learner", "gap", "workflow"]
    target = events[2][1]["gap"]["target_concept_id"]
    assert target in {n["id"] for n in events[0][1]["nodes"]}
    assert names[4:5] in ([], ["artifact"])


@node
def test_a_recording_without_a_lesson_still_ends_with_a_way_on():
    got = play("""runFeatured(2); await new Promise(r => setTimeout(r, 200));
        return { feed: page.byId("feed").textContent, journey: !!page.byId("journey") };""",
               replay=[["graph", {"nodes": []}]])
    assert "Start my own lesson" in got["feed"] and "Back to home" in got["feed"] and not got["journey"]

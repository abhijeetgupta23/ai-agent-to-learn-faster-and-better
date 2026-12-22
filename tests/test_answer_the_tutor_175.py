"""Story #175: learners can answer the tutor's question, and the teacher replies to it.

Offline: the teacher, Jev screen, lesson tool and kickoff agent are all faked.
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.server.app as app_mod
from src import llm
from src.schemas import (
    ConceptNode, LearnerModel, LearningGraph, Modality, TeacherAction, TeacherTurn, Workflow, WorkflowStep,
)
from src.memory.store import MemoryStore
from src.server.session_store import MemorySessionStore

HTML = (Path(__file__).resolve().parents[1] / "docs" / "visual" / "index.html").read_text(encoding="utf-8")


def _step(n, cid):
    return WorkflowStep(step_number=n, concept_id=cid, modality=Modality.SOCRATIC,
                        objective=f"learn {cid}", pedagogy_principle="interleaving")


PLAN = Workflow(target_concept_id="c2", modality=Modality.SOCRATIC,
                steps=[_step(1, "c1"), _step(2, "c2")], rationale="r")

SOCRATIC = {
    "type": "socratic", "title": "Why caches go stale",
    "opening": "Let's think about copies of data.",
    "dialogue": [{"role": "agent", "text": "What happens if the source changes?"},
                 {"role": "learner_prompt", "text": "SCRIPTED-LEARNER-LINE"},
                 {"role": "agent", "text": "And then who notices?"}],
    "target_insight": "A copy is only as fresh as its last refresh.",
}
READING = {"type": "reading", "title": "Intro to caching", "body": "BODY-TEXT-NOT-IN-CONTEXT",
           "key_takeaways": ["Caches trade freshness for speed", "Invalidate on write"]}
INTERACTIVE = {"type": "interactive", "title": "Cache quiz", "intro": "Try these.",
               "questions": [{"question": "What is a TTL?", "options": ["a", "b"],
                              "correct_answer": "a", "explanation": "x"},
                             {"question": "Name one eviction policy.", "options": None,
                              "correct_answer": "LRU", "explanation": "y"}]}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(app_mod, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(llm, "ask_jev", lambda text, qs: {"injection": 0.0, "off_topic": 0.0})
    monkeypatch.setattr(app_mod, "update_learner_model", lambda learner, turn, store: learner)


def _session(taught=1, lesson_context=None):
    state = {"learner": LearnerModel(user_id="u", domain_id="d"), "last_workflow": PLAN,
             "steps_taught": taught, "current_step": PLAN.steps[taught - 1]}
    if lesson_context is not None:
        state["lesson_context"] = lesson_context
    return {"mode": "agent", "user_id": "u", "domain_id": "d", "cost_usd": 0.0, "state": state}


def _client(monkeypatch, session):
    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    store["s1"] = session
    return TestClient(app_mod.app, raise_server_exceptions=False), store


def _fake_teach(calls, artifact=None):
    def fake(name, args, state, emit):
        calls.append(args)
        step = next(s for s in PLAN.steps if s.concept_id == args["concept_id"])
        state["steps_taught"], state["current_step"] = step.step_number, step
        emit("artifact", {"step": step.model_dump(mode="json"), "artifact": artifact or SOCRATIC})
        return {"status": "delivered_to_learner"}
    return fake


def _teacher(contexts):
    def fake(ts, message, context="", **kw):
        contexts.append(context)
        return TeacherTurn(feedback="ok", action=TeacherAction.ask, rung=1, text="Good, now why?")
    return fake


# ---- criterion 1 ----
@pytest.mark.parametrize("correct", [True, False])
def test_a_typed_answer_always_gets_a_teacher_turn_and_never_advances(monkeypatch, correct):
    taught, ctx = [], []
    monkeypatch.setattr(app_mod, "_execute_tool", _fake_teach(taught))
    monkeypatch.setattr(app_mod, "run_teacher_turn", _teacher(ctx))
    c, store = _client(monkeypatch, _session())
    r = c.post("/agent/sessions/s1/respond_stream",
               json={"correct": correct, "notes": "the cache would serve old data", "typed": True})
    assert taught == []
    assert len(ctx) == 1
    assert "event: teacher_turn" in r.text and "event: artifact" not in r.text
    assert store["s1"]["state"]["steps_taught"] == 1


def test_a_whitespace_only_note_counts_as_empty_and_advances(monkeypatch):
    taught, ctx = [], []
    monkeypatch.setattr(app_mod, "_execute_tool", _fake_teach(taught))
    monkeypatch.setattr(app_mod, "run_teacher_turn", _teacher(ctx))
    c, _ = _client(monkeypatch, _session())
    c.post("/agent/sessions/s1/respond_stream", json={"correct": True, "notes": "   "})
    assert [a["concept_id"] for a in taught] == ["c2"] and ctx == []


# ---- criterion 2 ----
def test_got_it_with_an_empty_note_advances_to_the_next_step(monkeypatch):
    taught, ctx = [], []
    monkeypatch.setattr(app_mod, "_execute_tool", _fake_teach(taught))
    monkeypatch.setattr(app_mod, "run_teacher_turn", _teacher(ctx))
    c, store = _client(monkeypatch, _session())
    r = c.post("/agent/sessions/s1/respond_stream", json={"correct": True, "notes": ""})
    assert [a["concept_id"] for a in taught] == ["c2"]
    assert "event: artifact" in r.text and ctx == []
    assert store["s1"]["state"]["steps_taught"] == 2


# ---- criterion 3 ----
def _advance_and_read_context(monkeypatch, artifact):
    monkeypatch.setattr(app_mod, "_execute_tool", _fake_teach([], artifact))
    c, store = _client(monkeypatch, _session())
    c.post("/agent/sessions/s1/respond_stream", json={"correct": True})
    return store["s1"]["state"]["lesson_context"]


def test_advance_saves_socratic_lesson_context(monkeypatch):
    lc = _advance_and_read_context(monkeypatch, SOCRATIC)
    assert isinstance(lc, str) and len(lc) <= 1500
    for part in ("Why caches go stale", "Let's think about copies of data.",
                 "What happens if the source changes?", "And then who notices?",
                 "A copy is only as fresh as its last refresh."):
        assert part in lc
    assert "SCRIPTED-LEARNER-LINE" not in lc


def test_advance_saves_reading_lesson_context_with_takeaways(monkeypatch):
    lc = _advance_and_read_context(monkeypatch, READING)
    assert "Intro to caching" in lc
    assert "Caches trade freshness for speed" in lc and "Invalidate on write" in lc
    assert "BODY-TEXT-NOT-IN-CONTEXT" not in lc


def test_advance_saves_interactive_lesson_context_with_intro_and_questions(monkeypatch):
    lc = _advance_and_read_context(monkeypatch, INTERACTIVE)
    for part in ("Cache quiz", "Try these.", "What is a TTL?", "Name one eviction policy."):
        assert part in lc


def test_lesson_context_is_capped_at_1500_characters(monkeypatch):
    big = {**SOCRATIC, "opening": "o" * 3000,
           "dialogue": [{"role": "agent", "text": "q" * 3000}], "target_insight": "t" * 3000}
    lc = _advance_and_read_context(monkeypatch, big)
    assert 0 < len(lc) <= app_mod.LESSON_CONTEXT_MAX == 1500


def test_kickoff_saves_lesson_context_in_the_session(monkeypatch, tmp_path):
    graph = LearningGraph(domain_id="d", domain_title="D", source_hash="h", edges=[],
                          nodes=[ConceptNode(concept_id="c1", name="C1", description="x", difficulty=1)])
    monkeypatch.setattr(app_mod, "extract_learning_graph", lambda *a, **k: graph)

    def fake_agent(state, message, emit):
        emit("artifact", {"step": PLAN.steps[0].model_dump(mode="json"), "artifact": SOCRATIC})

    monkeypatch.setattr(app_mod, "run_agent_turn", fake_agent)
    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    monkeypatch.setattr(app_mod, "store", MemoryStore(str(tmp_path)))
    c = TestClient(app_mod.app, raise_server_exceptions=False)
    r = c.post("/agent/sessions/start_stream",
               json={"user_id": "u", "domain_id": "d", "source_text": "text", "domain_title": "D"})
    assert "event: session_ready" in r.text
    sid = re.search(r'"session_id":\s*"(\w+)"', r.text).group(1)
    lc = store[sid]["state"]["lesson_context"]
    assert "Why caches go stale" in lc and "What happens if the source changes?" in lc


# ---- criterion 4 ----
def test_teacher_context_is_current_step_then_lesson_context(monkeypatch):
    ctx = []
    monkeypatch.setattr(app_mod, "run_teacher_turn", _teacher(ctx))
    s = _session(lesson_context="LESSON-CTX-MARKER")
    c, _ = _client(monkeypatch, s)
    c.post("/agent/sessions/s1/respond_stream", json={"correct": False, "notes": "my answer", "typed": True})
    assert ctx == [str(s["state"]["current_step"]) + "\n" + "LESSON-CTX-MARKER"]


def test_teacher_context_is_unchanged_when_there_is_no_lesson_context(monkeypatch):
    ctx = []
    monkeypatch.setattr(app_mod, "run_teacher_turn", _teacher(ctx))
    s = _session()
    c, _ = _client(monkeypatch, s)
    c.post("/agent/sessions/s1/respond_stream", json={"correct": False, "notes": "my answer", "typed": True})
    assert ctx == [str(s["state"]["current_step"])]


# ---- criteria 5 and 6 (page) ----
def _socratic_branch():
    m = re.search(r'a\.type === "socratic"\)\s*\{', HTML)
    assert m, "socratic branch not found"
    depth, i = 1, m.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(HTML[i], 0)
        i += 1
    return HTML[m.end():i]


def test_socratic_card_shows_opening_and_first_agent_turn_only():
    body = _socratic_branch()
    assert "a.opening" in body
    assert "learner_prompt" not in body
    assert '"You"' not in body and ">You<" not in body
    assert "a.dialogue" in body and re.search(r'role\s*===?\s*"agent"', body)
    assert not re.search(r"a\.dialogue\s*\|\|\s*\[\]\)\s*\.map", body), "must not render every turn"


def test_answer_box_placeholder_invites_an_answer_or_note():
    assert 'placeholder="Type your answer or a note (optional)"' in HTML
    assert "optional: a note to the tutor" not in HTML


def test_typed_text_is_still_sent_as_notes():
    assert 'onclick="respondWith(this, true)"' in HTML
    assert 'onclick="respondWith(this, false)"' in HTML
    assert "submitResponse(correct, notes, true)" in HTML

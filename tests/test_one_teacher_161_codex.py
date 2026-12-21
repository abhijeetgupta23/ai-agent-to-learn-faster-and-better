"""Gate tests for Codex findings on PR 163 (#161).

Finding 1 (P1): with the tool-less gated teacher on every reply, "I've got it" could no
longer move the learner to the next lesson. Code now teaches the next planned step.
"""

import pytest
from fastapi.testclient import TestClient

import src.server.app as app_mod
from src import llm
from src.agent.teacher_state import TeacherState
from src.schemas import LearnerModel, Modality, TeacherAction, TeacherTurn, Workflow, WorkflowStep
from src.server.session_store import MemorySessionStore, SqliteSessionStore


def _step(n, cid):
    return WorkflowStep(step_number=n, concept_id=cid, modality=Modality.READING,
                        objective=f"learn {cid}", pedagogy_principle="interleaving")


PLAN = Workflow(target_concept_id="c2", modality=Modality.READING,
                steps=[_step(1, "c1"), _step(2, "c2")], rationale="r")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(app_mod, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(llm, "ask_jev", lambda text, qs: {"injection": 0.0, "off_topic": 0.0})
    monkeypatch.setattr(app_mod, "update_learner_model", lambda learner, turn, store: learner)


def _session(taught=1):
    return {"mode": "agent", "user_id": "u", "domain_id": "d", "cost_usd": 0.0,
            "state": {"learner": LearnerModel(user_id="u", domain_id="d"), "last_workflow": PLAN, "steps_taught": taught,
                      "current_step": PLAN.steps[taught - 1]}}


def _fake_teach(calls):
    def fake(name, args, state, emit):
        assert name == "teach"
        calls.append(args)
        step = next(s for s in PLAN.steps if s.concept_id == args["concept_id"])
        state["steps_taught"], state["current_step"] = step.step_number, step
        emit("artifact", {"step": step.model_dump(mode="json"), "artifact": {"title": "t"}})
        return {"status": "delivered_to_learner"}
    return fake


def _turns(seen):
    return lambda ts, *a, **k: seen.append(ts) or TeacherTurn(
        feedback="ok", action=TeacherAction.ask, rung=1, text="What did you try?")


def test_got_it_teaches_the_next_planned_step_instead_of_a_teacher_turn(monkeypatch):
    calls, seen = [], []
    monkeypatch.setattr(app_mod, "_execute_tool", _fake_teach(calls))
    monkeypatch.setattr(app_mod, "run_teacher_turn", _turns(seen))
    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    store["s1"] = _session()
    c = TestClient(app_mod.app, raise_server_exceptions=False)
    r = c.post("/agent/sessions/s1/respond_stream", json={"correct": True, "action_id": "a1"})
    assert [a["concept_id"] for a in calls] == ["c2"]
    assert "event: artifact" in r.text and "event: turn_done" in r.text
    assert seen == []
    sess = store["s1"]
    assert sess["state"]["steps_taught"] == 2 and sess["teacher_state"] is None


def test_the_next_reply_starts_the_gate_on_the_new_piece(monkeypatch, tmp_path):
    calls, seen = [], []
    monkeypatch.setattr(app_mod, "_execute_tool", _fake_teach(calls))
    monkeypatch.setattr(app_mod, "run_teacher_turn", _turns(seen))
    db = tmp_path / "s.sqlite"
    monkeypatch.setattr(app_mod, "STORE", SqliteSessionStore(db))
    app_mod.STORE["s1"] = _session()
    c = TestClient(app_mod.app, raise_server_exceptions=False)
    c.post("/agent/sessions/s1/respond_stream", json={"correct": True, "action_id": "a1"})
    monkeypatch.setattr(app_mod, "STORE", SqliteSessionStore(db))  # restart
    c.post("/agent/sessions/s1/respond_stream", json={"correct": False, "action_id": "a2"})
    assert len(seen) == 1 and isinstance(seen[0], TeacherState)
    assert seen[0].concept_ids == ["c2"]


def test_wrong_answer_does_not_advance(monkeypatch):
    calls, seen = [], []
    monkeypatch.setattr(app_mod, "_execute_tool", _fake_teach(calls))
    monkeypatch.setattr(app_mod, "run_teacher_turn", _turns(seen))
    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    store["s1"] = _session()
    c = TestClient(app_mod.app, raise_server_exceptions=False)
    r = c.post("/agent/sessions/s1/respond_stream", json={"correct": False, "action_id": "a1"})
    assert calls == [] and len(seen) == 1 and "event: teacher_turn" in r.text


def test_got_it_on_the_last_step_gets_a_teacher_turn(monkeypatch):
    calls, seen = [], []
    monkeypatch.setattr(app_mod, "_execute_tool", _fake_teach(calls))
    monkeypatch.setattr(app_mod, "run_teacher_turn", _turns(seen))
    store = MemorySessionStore()
    monkeypatch.setattr(app_mod, "STORE", store)
    store["s1"] = _session(taught=2)
    c = TestClient(app_mod.app, raise_server_exceptions=False)
    r = c.post("/agent/sessions/s1/respond_stream", json={"correct": True, "action_id": "a1"})
    assert calls == [] and len(seen) == 1 and "event: teacher_turn" in r.text

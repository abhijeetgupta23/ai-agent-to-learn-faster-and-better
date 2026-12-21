"""Story #154: the learner picks the format (picture + text, picture, text, listen). Offline."""

import json

import pytest
from pydantic import ValidationError


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path / "store"))
    return tmp_path


def _diagram(**over):
    d = {
        "nodes": [{"id": "a", "label": "Request"}, {"id": "b", "label": "Handler"}],
        "edges": [{"src": "a", "dst": "b", "verb": "calls"}],
        "caption": "A request reaches the handler.",
    }
    d.update(over)
    return d


def _turn_dict(action="card", **extra):
    t = {"feedback": "", "action": action, "rung": 1, "text": "Short card text."}
    t.update(extra)
    return t


def _turn(action="card", **extra):
    from src.schemas import TeacherTurn

    return TeacherTurn.model_validate(_turn_dict(action, **extra))


def _state():
    from src.agent.teacher_state import TeacherState

    return TeacherState(piece_id="p1")


# ---- schema ----------------------------------------------------------------

def test_format_choice_values_and_new_learner_defaults_to_picture_and_text():
    from src.schemas import FormatChoice, LearnerProfile

    assert {f.value for f in FormatChoice} == {"picture_text", "picture", "text", "listen"}
    assert LearnerProfile().format_choice == FormatChoice.picture_text


def test_saved_profile_without_format_choice_loads_as_picture_text(_env):
    from src.memory.evidence import EvidenceStore
    from src.schemas import FormatChoice

    st = EvidenceStore(str(_env / "s1"))
    st._path("profiles", "u1", "json").write_text(json.dumps({"stack": ["python"], "tools": []}))
    p = st.load_profile("u1")
    assert p is not None and p.stack == ["python"]
    assert p.format_choice == FormatChoice.picture_text


def test_unknown_stored_format_loads_as_picture_text_and_keeps_the_rest(_env):
    from src.memory.evidence import EvidenceStore
    from src.schemas import FormatChoice

    st = EvidenceStore(str(_env / "s2"))
    st._path("profiles", "u1", "json").write_text(
        json.dumps({"stack": ["go"], "tools": ["git"], "format_choice": "hologram"}))
    p = st.load_profile("u1")
    assert p is not None
    assert p.format_choice == FormatChoice.picture_text
    assert p.stack == ["go"] and p.tools == ["git"]


def test_format_choice_survives_save_and_reload(_env):
    from src.memory.evidence import EvidenceStore
    from src.schemas import FormatChoice, LearnerProfile

    st = EvidenceStore(str(_env / "s3"))
    st.save_profile("u1", LearnerProfile(format_choice=FormatChoice.listen))
    assert EvidenceStore(str(_env / "s3")).load_profile("u1").format_choice == FormatChoice.listen


# ---- diagram ---------------------------------------------------------------

def test_valid_diagram_is_accepted_on_a_teacher_turn():
    t = _turn(diagram=_diagram())
    assert t.diagram is not None and len(t.diagram.nodes) == 2
    assert _turn(action="ask").diagram is None


@pytest.mark.parametrize("bad", [
    _diagram(nodes=[{"id": "a", "label": "Only one"}], edges=[]),
    _diagram(nodes=[{"id": str(i), "label": f"n{i}"} for i in range(7)], edges=[]),
    _diagram(nodes=[{"id": "a", "label": "one two three four five six seven"},
                    {"id": "b", "label": "ok"}]),
    _diagram(edges=[{"src": "a", "dst": "b", "verb": "calls it very often"}]),
    _diagram(edges=[{"src": "a", "dst": "zzz", "verb": "calls"}]),
    _diagram(edges=[{"src": "zzz", "dst": "b", "verb": "calls"}]),
    _diagram(caption=" ".join(["word"] * 16)),
])
def test_invalid_diagram_raises_validation_error(bad):
    from src.schemas import Diagram

    with pytest.raises(ValidationError):
        Diagram.model_validate(bad)


def test_diagram_boundary_sizes_are_accepted():
    from src.schemas import Diagram

    nodes = [{"id": str(i), "label": "one two three four five six"} for i in range(6)]
    Diagram.model_validate({"nodes": nodes, "edges": [{"src": "0", "dst": "5", "verb": "a b c"}],
                            "caption": " ".join(["w"] * 15)})


# ---- the teacher never sets format_choice ----------------------------------

def test_teacher_turn_with_format_choice_key_is_refused():
    from src.schemas import TeacherTurn

    with pytest.raises(ValidationError):
        TeacherTurn.model_validate(_turn_dict("ask", format_choice="text"))


def test_gate_refuses_a_card_without_a_diagram():
    from src.agent.gate import check_turn

    assert check_turn(_turn("card"), _state(), [])
    assert check_turn(_turn("card", diagram=_diagram()), _state(), []) == []


def test_gate_does_not_demand_a_diagram_on_other_actions():
    from src.agent.gate import check_turn

    assert check_turn(_turn("ask"), _state(), []) == []


@pytest.mark.parametrize("name", ["set_format", "save_format_choice", "update_profile", "write_Profile"])
def test_gate_refuses_tool_calls_touching_format_or_profile(name):
    from src.agent.gate import check_turn

    reasons = check_turn(_turn("card", diagram=_diagram()), _state(), [{"name": name, "args": {}}])
    assert reasons and any(name in r for r in reasons)


# ---- endpoint --------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient

    from src.server import app as app_mod

    app_mod.SESSIONS["s154"] = {"mode": "agent", "user_id": "alice", "state": {"messages": []}}
    yield TestClient(app_mod.app, raise_server_exceptions=False)
    app_mod.SESSIONS.pop("s154", None)


def test_tap_saves_format_and_a_new_session_reads_it_back(client, _env):
    from src.memory.evidence import EvidenceStore
    from src.schemas import FormatChoice

    r = client.post("/agent/sessions/s154/format", json={"format_choice": "listen"})
    assert r.status_code == 200 and r.json() == {"format_choice": "listen"}
    assert EvidenceStore().load_profile("alice").format_choice == FormatChoice.listen
    r = client.post("/agent/sessions/s154/format", json={"format_choice": "text"})
    assert EvidenceStore().load_profile("alice").format_choice == FormatChoice.text


def test_tap_keeps_the_rest_of_the_profile(client):
    from src.memory.evidence import EvidenceStore
    from src.schemas import LearnerProfile

    EvidenceStore().save_profile("alice", LearnerProfile(stack=["python"], minutes_per_day=30))
    client.post("/agent/sessions/s154/format", json={"format_choice": "picture"})
    p = EvidenceStore().load_profile("alice")
    assert p.stack == ["python"] and p.minutes_per_day == 30 and p.format_choice.value == "picture"


def test_unknown_session_is_404(client):
    r = client.post("/agent/sessions/nope/format", json={"format_choice": "text"})
    assert r.status_code == 404


def test_bad_value_is_422_and_nothing_is_saved(client):
    from src.memory.evidence import EvidenceStore

    r = client.post("/agent/sessions/s154/format", json={"format_choice": "hologram"})
    assert r.status_code == 422
    assert EvidenceStore().load_profile("alice") is None


def test_user_id_in_the_body_is_ignored(client):
    from src.memory.evidence import EvidenceStore

    r = client.post("/agent/sessions/s154/format", json={"format_choice": "text", "user_id": "mallory"})
    assert r.status_code == 200
    assert EvidenceStore().load_profile("mallory") is None
    assert EvidenceStore().load_profile("alice").format_choice.value == "text"

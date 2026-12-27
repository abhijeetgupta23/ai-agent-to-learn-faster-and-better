"""A context graph for each learner (#304). Offline: the model is faked."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.server.app as app_mod
from src import course_graph
from src.agent import why
from src.memory import learner_graph as lg
from src.schemas import ConceptNode, LearnerWhy, LearningGraph, TeacherAction, TeacherTurn
from src.server import learner
from src.server.guards import RateLimiter
from test_answer_the_tutor_175 import _client, _env, _session  # noqa: F401  (_env is autouse)

VISUAL = Path(__file__).resolve().parents[1] / "docs" / "visual"
KETTLE = [("tea/kettle/1", "A kettle that whistles louder has boiled the water for longer")]


@pytest.fixture(autouse=True)
def _own_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path))
    monkeypatch.setattr(learner, "answer_limiter", RateLimiter(max_per_hour=1000))


def thinks(monkeypatch, **fields):
    asked = []

    def fake(system, user, schema, **k):
        asked.append(user)
        return LearnerWhy(**fields)
    monkeypatch.setattr(why.llm, "complete_json", fake)
    return asked


def miss(user="u", idea="tea/boil", name="Boiling"):
    return lg.did(user, idea, name, "missed", "Couldn't explain it yet.", needs={"tea/heat": "Heat"})


# ---- the graph ----
def test_an_idea_keeps_what_happened_and_what_came_before_it_went_right():
    miss()
    lg.did("u", "tea/boil", "Boiling", "helped", "Explained it.", after="a hint from the tutor")
    node, met = lg.graph("u")
    assert (node.state, node.cleared, [d["how"] for d in node.did]) == ("helped", "a hint from the tutor", ["helped", "missed"])
    assert node.check_at is not None and (met.idea, met.state) == ("tea/heat", "met")


def test_what_came_before_is_kept_only_after_a_miss():
    lg.did("u", "tea/boil", "Boiling", "alone", "Explained it.", after="trying again")
    assert lg.graph("u")[0].cleared == ""


def test_the_same_mistake_in_two_misses_is_seen_and_in_one_is_a_guess():
    lg.why("u", miss(), "You took loud for hot.", mistake="m1")
    assert lg.graph("u")[0].reasons[0].proof == "guess"
    lg.why("u", miss(idea="tea/steam", name="Steam"), "You trusted the noise.", mistake="m1")
    assert {r.proof for n in lg.graph("u") for r in n.reasons} == {"seen"}


def test_two_different_guesses_never_add_up_to_seen():
    lg.why("u", miss(), "You took loud for hot.")
    lg.why("u", miss(), "You skipped a step.")
    assert {r.proof for r in lg.graph("u")[0].reasons} == {"guess"}


def test_a_no_takes_a_reason_away_for_good_and_a_yes_makes_it_certain():
    first = lg.why("u", miss(), "You took loud for hot.", mistake="m1")
    assert lg.answer("u", first.id, False)
    lg.why("u", miss(), "You took loud for hot, again.", mistake="m1")
    assert lg.graph("u")[0].reasons == [] and "loud" not in lg.told("u")
    other = lg.why("u", miss(), "You skipped a step.")
    lg.answer("u", other.id, True)
    lg.why("u", miss(), "You skipped a step.")  # the same reason again, tied to no listed mistake
    assert [r.proof for r in lg.graph("u")[0].reasons] == ["told"]


def test_a_no_to_a_mistake_counts_for_every_idea_it_showed_up_in():
    first = lg.why("u", miss(), "You took loud for hot.", mistake="m1")
    lg.why("u", miss(idea="tea/steam", name="Steam"), "You trusted the noise.", mistake="m1")
    lg.answer("u", first.id, False)
    assert [r for n in lg.graph("u") for r in n.reasons] == [] and "noise" not in lg.told("u")


@pytest.mark.parametrize("quiet", [2, 3, 4])  # the window ends before, between or after the reason and its answer
def test_a_no_holds_after_the_window_has_moved_on(monkeypatch, quiet):
    monkeypatch.setattr(lg, "MAX_FACTS", 4)
    first = lg.why("u", miss(), "You took loud for hot.", mistake="m1")
    lg.answer("u", first.id, False)
    for _ in range(quiet):
        last = miss()
    lg.why("u", last, "You took loud for hot, again.", mistake="m1")
    assert lg.graph("u")[0].reasons == [] and len(lg.facts("u")) <= 6


def test_learners_never_share_a_graph_and_the_recorded_demo_has_none():
    line = lg.why("ann+x", miss("ann+x"), "You took loud for hot.")
    assert lg.graph("ann_x") == [] and not lg.answer("ann_x", line.id, True)
    assert miss("demo-prereq") is None and lg.graph("demo-prereq") == []


def test_a_broken_line_is_skipped(tmp_path):
    miss()
    path = next((tmp_path / "learner_graph").iterdir())
    path.write_text('{"half": \n' + path.read_text())
    assert [n.name for n in lg.graph("u")] == ["Boiling", "Heat"]


def test_a_prompt_gets_this_idea_first_then_what_it_needs():
    lg.did("u", "tea/heat", "Heat", "alone", "Explained it.")
    miss()
    lg.did("u", "x/y", "Newest", "alone", "Explained it.")
    said = lg.told("u", ["tea/boil"])
    assert said.index("Boiling") < said.index("Heat") < said.index("Newest")
    assert lg.told("nobody") == ""


# ---- the reason ----
def test_told_needs_the_learners_own_words(monkeypatch):
    thinks(monkeypatch, why="You took loud for hot.", quote="the noise means it is hot")
    assert why.find("u", miss(), "x", "I think the noise means it is hot.").told
    assert not why.find("u", miss(), "x", "I have no idea at all.").told
    thinks(monkeypatch, why="You took loud for hot.", quote="it is")
    assert not why.find("u", miss(), "x", "it is").told  # two words show nothing


def test_the_private_map_leaves_only_an_id(monkeypatch, tmp_path):
    asked = thinks(monkeypatch, mistake=1, why="You trusted the noise.")
    assert why.find("u", miss(), "x", "", KETTLE).mistake == "tea/kettle/1" and KETTLE[0][1] in asked[0]
    thinks(monkeypatch, mistake=1, why="You think a kettle that whistles louder has boiled the water.")
    assert why.find("u", miss(), "x", "", KETTLE) is None
    assert "whistles" not in next((tmp_path / "learner_graph").iterdir()).read_text()


def test_no_reason_and_a_failing_model_are_both_fine(monkeypatch):
    thinks(monkeypatch, why="")
    assert why.find("u", miss(), "x") is None
    monkeypatch.setattr(why.llm, "complete_json", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert why.find("u", miss(), "x") is None and lg.graph("u")[0].state == "missed"


def test_a_mistake_keeps_its_id_when_the_map_is_uploaded_again():
    one, two = course_graph.mistake_id("tea", "kettle", "loud"), course_graph.mistake_id("tea", "kettle", "hot")
    assert one == course_graph.mistake_id("tea", "kettle", "loud") != two and "loud" not in one


# ---- in a lesson ----
def answered(monkeypatch, passed, user="u"):
    from src.schemas import JudgeVerdict
    told = []

    def teacher(state, message, **k):
        told.append(state.learned)
        return TeacherTurn(feedback="", action=TeacherAction.ask, rung=1, text="What is missing?")
    monkeypatch.setattr(app_mod, "run_teacher_turn", teacher)
    monkeypatch.setattr(app_mod.judge, "judge_submission",
                        lambda *a, **k: JudgeVerdict.model_construct(passed=passed, decided_by="scorer", steps=[]))
    session = _session()
    session["user_id"] = user
    idea = session["state"]["current_step"].concept_id
    session["state"]["graph"] = LearningGraph(domain_id="tea", domain_title="Tea", source_hash="h", edges=[], nodes=[
        ConceptNode(concept_id=idea, name="Boiling", description="Heat it", difficulty=1)])
    session["state"].update(lesson_check={"criteria": ["it boils"], "kind": "reading"}, check_pending=True, check_question="When does it boil?")
    monkeypatch.setattr(app_mod, "_next_planned_step", lambda s: None)
    c, _ = _client(monkeypatch, session)
    r = c.post("/agent/sessions/s1/respond_stream", json={"correct": True, "typed": True, "notes": "when the noise is loud enough"})
    assert r.status_code == 200 and "event: turn_done" in r.text, r.text
    return told


def test_a_missed_check_reaches_the_graph_and_the_tutor_in_the_same_turn(monkeypatch):
    thinks(monkeypatch, why="You took loud for hot.", quote="when the noise is loud enough")
    told = answered(monkeypatch, passed=False)
    node = lg.graph("u")[0]
    assert node.state == "missed" and node.reasons[0].proof == "told"
    assert "You took loud for hot." in told[0]


def test_a_passed_check_is_kept_without_a_model(monkeypatch):
    monkeypatch.setattr(why.llm, "complete_json", lambda *a, **k: pytest.fail("a pass needs no reason"))
    answered(monkeypatch, passed=True)
    assert lg.graph("u")[0].state == "alone"  # help they could have asked for is not help they got


# ---- the routes ----
def test_the_learner_sees_and_corrects_the_graph():
    line = lg.why("u", miss(), "You took loud for hot.", mistake="private-id")
    c = TestClient(app_mod.app)
    r = c.get("/learner/graph", params={"user_id": "u"})
    assert r.json()["ideas"][0]["reasons"][0]["text"] == "You took loud for hot." and "private-id" not in r.text
    r = c.post("/learner/graph/answer", json={"user_id": "u", "reason_id": line.id, "right": False})
    assert r.status_code == 200 and r.json()["ideas"][0]["reasons"] == []
    assert c.post("/learner/graph/answer", json={"user_id": "v", "reason_id": line.id, "right": True}).status_code == 404


# ---- the page ----
@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_page_puts_an_idea_under_what_it_builds_on_even_with_a_loop():
    ideas = [{"idea": "c", "needs": {"b": "B"}}, {"idea": "b", "needs": {"a": "A"}}, {"idea": "a", "needs": {}},
             {"idea": "x", "needs": {"y": "Y"}}, {"idea": "y", "needs": {"x": "X"}}]
    code = f"const Y=require({json.dumps(str(VISUAL / 'you.js'))});console.log(JSON.stringify(Y.rows({json.dumps(ideas)}).map(r=>r.map(i=>i.idea))))"
    out = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)
    where = {i: n for n, row in enumerate(out) for i in row}
    assert where["a"] < where["b"] < where["c"] and {"x", "y"} <= set(where)


def test_the_page_lets_a_learner_take_back_a_certain_reason():
    line = next(x for x in (VISUAL / "you.js").read_text(encoding="utf-8").splitlines() if "No, that's not why" in x)
    assert line.index("No, that's not why") < line.index("told") < line.index("Yes, that's it")


def test_the_page_never_puts_the_graphs_words_in_as_html():
    assert "innerHTML" not in (VISUAL / "you.js").read_text(encoding="utf-8")

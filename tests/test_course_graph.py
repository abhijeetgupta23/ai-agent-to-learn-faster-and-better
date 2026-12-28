"""The private course map: only the owner can add one, the tutor reads one room of it, and no page gets its words.

Every map here is invented. The real one is never in this public repo."""
# ruff: noqa: F811  (fixtures imported from other tests are named again as arguments)

import json
import re

import pytest
from langchain_core.messages import AIMessage

import src.agent.lab_tutor as lab
import src.agent.teacher as teacher
import src.server.app as app_mod
import src.tools.generate as generate
from src import course_graph, llm
from src.agent.teacher_state import TeacherState
from src.agent.tools import Refused, TurnTools
from src.memory.store import MemoryStore
from src.schemas import ConceptNode, LabTurn, LearnerModel, LearningGraph, ReadingArtifact, WorkflowStep

from test_admin_panel_198 import (  # noqa: F401
    _admin_env, _env, _no_tracing_env, client as site, events, hdr, jev, log, mod, model, panel, signed_in, store, traces, tracing,
)
from test_admin_panel_198_page import api, node, overview, play, served  # noqa: F401
from test_lab import body

SECRET = "Purple teapots always roll uphill when nobody is counting them"
HOW = "Count the teapots twice and roll one back down yourself"
MAP = {
    "id": "reinforcement-learning", "name": "Teapots", "made": "2026-01-01", "private": "an extra field is dropped",
    "topics": [
        {"id": "teapot", "name": "Teapots", "idea": "A teapot is round.", "rooms": ["pay"], "icon": "x",
         "why_it_matters": {"text": "Teapots cost a small fortune to replace each spring.", "source": "x", "status": "seen"},
         "how": {"teach": "Hide one teapot and let them look for it slowly.", "build": "A shelf.", "status": "guess"}, "needs": ["kettle"],
         "mistakes": [{"id": "uphill", "belief": SECRET, "goes_wrong": "They roll down.", "ask": "Which way?", "caught_by": HOW, "source": None}]},
        {"id": "kettle", "name": "Kettles", "idea": "A kettle is loud.", "rooms": ["edge"], "mistakes": []},
    ],
}


@pytest.fixture(autouse=True)
def _own_disk(monkeypatch, tmp_path):
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path))


def tutor_says(monkeypatch, *replies):
    sent, left = [], list(replies)

    def fake(system, user, schema, **kw):
        sent.append(user)
        return LabTurn.model_validate(left.pop(0) if len(left) > 1 else left[0])

    monkeypatch.setattr(lab, "complete_json", fake)
    return sent


def ask_tutor(room="pay", kind="run", **more):
    return lab.answer(lab.LabRequest.model_validate(body(kind, room=room, **more)))


def test_a_rooms_tutor_reads_only_its_own_part(monkeypatch):
    course_graph.save(json.dumps(MAP).encode())
    sent = tutor_says(monkeypatch, {"say": "Look at the dust."})
    ask_tutor("pay"), ask_tutor("edge"), ask_tutor("explore")
    assert SECRET in sent[0] and "kettle" not in sent[0]
    assert SECRET not in sent[1] and "A kettle is loud." in sent[1]
    assert "PRIVATE NOTES:" not in sent[2]


def test_the_open_lab_reads_its_notes_for_a_question_and_not_to_say_what_happened(monkeypatch):
    course_graph.save(json.dumps({**MAP, "topics": [{**MAP["topics"][0], "rooms": ["pay", "lab"]}]}).encode())
    sent = tutor_says(monkeypatch, {"say": "Look at the dust."})
    ask_tutor("lab", "ask", text="Why did it stop?"), ask_tutor("lab", "result"), ask_tutor("pay", "result")
    assert [SECRET in said for said in sent] == [True, False, True]


def test_the_lesson_works_without_a_map_or_with_a_broken_one(monkeypatch, tmp_path):
    sent = tutor_says(monkeypatch, {"say": "Look at the dust."})
    assert ask_tutor().say == "Look at the dust."
    (tmp_path / "course_maps").mkdir()
    (tmp_path / "course_maps" / "reinforcement-learning.json").write_text("{half a fi")
    assert ask_tutor().say == "Look at the dust." and "PRIVATE NOTES:" not in "".join(sent)
    assert course_graph.saved() == []


def test_a_copied_line_is_written_again_and_never_shown(monkeypatch):
    course_graph.save(json.dumps(MAP).encode())
    copy = {"say": f"Remember: {SECRET.upper()}!"}
    sent = tutor_says(monkeypatch, copy, {"say": "Look at the dust."})
    assert ask_tutor().say == "Look at the dust." and len(sent) == 2
    sent = tutor_says(monkeypatch, copy)
    assert "teapots" not in ask_tutor().say.lower() and len(sent) == 2


@pytest.mark.parametrize("say", [
    f"Remember: {SECRET.replace('always', 'always (1, 1)')}.",  # the clean-up takes the tile out and joins the words again
    "Read about the great big book of teapots.",  # a topic's name
    "I will hide one teapot and let them look, teapots and all.",  # how to teach it
    "These teapots cost a small fortune to replace.",  # why it matters
])
def test_the_finished_reply_is_checked_too(monkeypatch, say):
    course_graph.save(json.dumps({**MAP, "topics": [{**MAP["topics"][0], "name": "The great big book of teapots"}]}).encode())
    tutor_says(monkeypatch, {"say": say})
    assert "teapots" not in ask_tutor().say.lower()


def test_an_experiments_title_cannot_carry_the_map_out(monkeypatch):
    course_graph.save(json.dumps(MAP).encode())
    monkeypatch.setattr(lab, "OUR_IDEAS", {"why?"})
    tutor_says(monkeypatch, {"say": "Watch.", "experiment": {"title": "count the teapots twice and roll one", "rules": {"wet": 0.1}}})
    turn = lab.answer(lab.LabRequest.model_validate(body("ask", text="why?")))
    assert "teapots" not in turn.model_dump_json().lower()


def test_ordinary_words_are_not_a_copy():
    course_graph.save(json.dumps(MAP).encode())
    private = course_graph.for_room(MAP["id"], "pay")
    assert not course_graph.copied("The robot swept the dust again and again, and teapots always roll.", private)
    assert course_graph.copied("So: count the teapots twice and roll one back.", private)


def test_only_the_signed_in_owner_can_add_a_map(panel):
    raw = json.dumps(MAP)
    assert site().post("/admin/api/graphs", content=raw, headers=hdr()).status_code == 401
    assert site().get("/admin/api/graphs", headers=hdr()).status_code == 401
    assert course_graph.saved() == []
    cookie = signed_in()
    added = site().post("/admin/api/graphs", content=raw, headers={**hdr(), **cookie})
    listed = site().get("/admin/api/graphs", headers={**hdr(), **cookie})
    assert added.status_code == 200 and (added.json()["topics"], added.json()["mistakes"]) == (2, 1)
    assert "teapots" not in (added.text + listed.text).lower().replace('"teapots"', "")  # its name and counts only


def test_no_admin_token_means_no_upload_route(panel, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN")
    assert site().post("/admin/api/graphs", content=json.dumps(MAP), headers=hdr()).status_code == 404


@pytest.mark.parametrize("raw, status", [
    (b"not json", 422), (b'{"id": "x"}', 422), (json.dumps({**MAP, "id": "../../etc"}).encode(), 422),
    (b" " * (course_graph.MAX_BYTES + 1), 413),
])
def test_a_bad_file_is_refused_and_the_old_map_stays(panel, raw, status):
    course_graph.save(json.dumps(MAP).encode())
    r = site().post("/admin/api/graphs", content=raw, headers={**hdr(), **signed_in()})
    assert r.status_code == status and len(course_graph.saved()) == 1


def test_a_refusal_never_repeats_the_file():
    bad = {**MAP, "topics": [{**MAP["topics"][0], "mistakes": [{"belief": SECRET * 9}]}]}
    with pytest.raises(ValueError) as e:
        course_graph.save(json.dumps(bad).encode())
    assert "teapots" not in str(e.value).lower() and "topics.0.mistakes.0.belief" in str(e.value)


@node
def test_the_panel_says_which_maps_the_tutor_has(log):
    got = {"graphs": [{"id": "x", "name": "Map 198", "made": "", "topics": 24, "mistakes": 34, "saved": "2026-12-26T11:00:00+00:00"}]}
    text = str(play(served().text, "await page.tick(); await page.tick(); return page.visible();",
                    [*api(overview()), ["GET", "/admin/api/graphs$", 200, got]]))
    assert "Map 198: 24 topics, 34 usual mistakes" in text


def test_no_public_route_reads_or_serves_a_map(log, monkeypatch):
    """GET /graphs serves its own folder to anyone: a map kept there broke it and could have been read."""
    monkeypatch.setattr(app_mod, "store", MemoryStore())  # the app picks its folder when it starts
    course_graph.save(json.dumps(MAP).encode())
    paths = [r.path for r in app_mod.app.routes if "GET" in (getattr(r, "methods", None) or ())]
    public = [p for p in paths if "graph" in p and not p.startswith("/admin")]
    assert "/graphs" in public
    for path in public:
        r = site().get(re.sub(r"{[^}]+}", MAP["id"], path), headers=hdr())
        assert r.status_code < 500 and "teapots always" not in r.text, path
    assert site().get("/graphs", headers=hdr()).status_code == 200


# ---- any other lesson: its concept's topic, if a map has one ----

KETTLE = ("Boiling water", "How a kettle works")


FIRST = {"closest": 1, "same_subject": True}


def picks(monkeypatch, answer):
    asked = []

    def fake(system, user, schema, **kw):
        asked.append((user, llm._thinking_sink.get()))
        if isinstance(answer, Exception):
            raise answer
        return schema.model_validate(answer)

    monkeypatch.setattr(llm, "complete_json", fake)
    return asked


def test_a_lesson_gets_the_one_topic_the_model_picked(monkeypatch):
    asked = picks(monkeypatch, FIRST)
    assert course_graph.for_concept(*KETTLE) == "" and not asked  # no map: no call, no cost
    course_graph.save(json.dumps(MAP).encode())
    with llm.thinking_sink(lambda *a: None):
        part = course_graph.for_concept(*KETTLE)
    assert part == course_graph.for_room(MAP["id"], "pay") and SECRET in part
    assert "1. Teapots: A teapot is round." in asked[0][0] and SECRET not in asked[0][0]
    assert asked[0][1] is None  # its thoughts are not streamed to the learner
    course_graph.for_concept(*KETTLE)
    assert len(asked) == 1  # the lesson, its game and its tutor share one pick
    course_graph.save(json.dumps({**MAP, "id": "second"}).encode())
    course_graph.for_concept(*KETTLE)
    assert len(asked) == 2 and "4. Kettles" in asked[1][0]  # every map is looked through


@pytest.mark.parametrize("answer", [{**FIRST, "same_subject": False}, {**FIRST, "closest": 0}, {**FIRST, "closest": 99}, {},
                                    RuntimeError("model down")])
def test_no_clear_topic_means_a_lesson_without_notes(monkeypatch, answer):
    course_graph.save(json.dumps(MAP).encode())
    picks(monkeypatch, answer)
    assert course_graph.for_concept("Tax law", "Forms") == ""


STEP = WorkflowStep(step_number=1, concept_id="c", modality="reading", objective="o", pedagogy_principle="p", estimated_minutes=5)
CONCEPT = ConceptNode(concept_id="c", name="Teapots", description="d", difficulty=2)


def lesson(content):
    return ReadingArtifact(title="T", body=content, key_takeaways=["a", "b", "c"], estimated_minutes=3)


def written(monkeypatch, *contents):
    calls, left = [], list(contents)

    def fake(system, user, schema, **kw):
        calls.append((system, user, llm._thinking_sink.get()))
        return lesson(left.pop(0))

    monkeypatch.setattr(generate, "complete_json", fake)
    return calls


def write_lesson(notes):
    with llm.thinking_sink(print):
        return generate.generate_artifact(STEP, CONCEPT, LearnerModel(user_id="u", domain_id="d"), notes=notes)


def test_a_lesson_reads_the_notes_out_of_the_learners_sight(monkeypatch):
    course_graph.save(json.dumps(MAP).encode())
    notes = course_graph.for_room(MAP["id"], "pay")
    calls = written(monkeypatch, "Fine words.")
    assert write_lesson(notes).body == "Fine words."
    assert SECRET in calls[0][1] and course_graph.NOTES_RULES in calls[0][0] and calls[0][2] is None
    calls = written(monkeypatch, "Fine words.")
    write_lesson("")
    assert "PRIVATE NOTES" not in calls[0][0] + calls[0][1] and calls[0][2] is print  # as before, thinking shown


def test_a_lesson_that_copies_the_notes_is_written_again_without_them(monkeypatch):
    course_graph.save(json.dumps(MAP).encode())
    calls = written(monkeypatch, f"Did you know?\n{SECRET.replace(' roll', chr(10) + 'roll')}", "Fine words.")
    assert write_lesson(course_graph.for_room(MAP["id"], "pay")).body == "Fine words."
    assert SECRET not in calls[1][1]


def test_an_answer_not_in_our_form_is_reported_without_its_words(monkeypatch):
    course_graph.save(json.dumps(MAP).encode())
    monkeypatch.setattr(llm, "_traced", lambda *a, **kw: (json.dumps({"body": SECRET, "key_takeaways": SECRET}), "", {}))
    with pytest.raises(ValueError, match="title: missing") as failed:  # the error's words are sent to the learner's page
        write_lesson(course_graph.for_room(MAP["id"], "pay"))
    assert "teapots" not in str(failed.value).lower() and "ReadingArtifact" in str(failed.value)


@pytest.mark.parametrize("where", ["text", "tool", "note"])  # in the reply, a tool's check question, or a hunch it saves
def test_the_tutor_reads_the_notes_and_never_repeats_them(monkeypatch, where):
    by_tool = where == "tool"
    course_graph.save(json.dumps(MAP).encode())
    picks(monkeypatch, FIRST)
    graph = LearningGraph(domain_id="d", domain_title="D", source_hash="h", nodes=[CONCEPT], edges=[])
    state = app_mod._noted({"current_step": STEP, "graph": graph}, TeacherState(piece_id="c", user_id="u", concept_ids=["c"]))
    assert SECRET in state.notes and SECRET not in json.dumps(state.to_dict())  # not saved with the session
    replies = [SECRET if where == "text" else "What did you notice?", "What did you count?"]
    tools = TurnTools({"state": {}}, kind="lesson") if by_tool else None
    seen = []

    def fake(st, m=None, tools=None):
        class Agent:
            def invoke(self, given):
                seen.append(str(given))
                if by_tool and len(seen) == 1:
                    tools.question = SECRET
                return {"messages": [AIMessage(content=json.dumps({"feedback": "", "action": "ask", "rung": 1, "text": replies.pop(0),
                                                                      **({"note": SECRET} if where == "note" and len(seen) == 1 else {})}))]}
        return Agent()

    monkeypatch.setattr(teacher, "build_teacher", fake)
    turn = teacher.run_teacher_turn(state, "hello", model=object(), tools=tools)
    assert turn.text == "What did you count?" and not (tools and tools.question)
    assert SECRET in seen[0] and SECRET not in seen[1] and SECRET not in str(state.history)
    assert not [n for n in state.store().notes("u", last=5) if SECRET in n.text]


def offered(tools):
    return {t.name: t for t in tools.tools()}


@pytest.mark.parametrize("made", [lambda: TurnTools({}, kind="lesson"), lambda: TurnTools({}, milestone=object())])
def test_the_tutor_can_look_a_topic_up_when_there_is_a_map(monkeypatch, made):
    from src.server import panel
    assert "look_up_mistakes" not in offered(made())
    course_graph.save(json.dumps(MAP).encode())
    asked, tools = picks(monkeypatch, FIRST), made()
    found = offered(tools)["look_up_mistakes"].invoke({"about": "round teapots"})
    assert SECRET in found and course_graph.NOTES_RULES in found and "round teapots" in asked[0][0]
    assert SECRET in tools.looked_up[0] and "tool:look_up_mistakes" in panel._LABELS
    tools.reset()
    assert tools.looked_up == []
    picks(monkeypatch, {**FIRST, "same_subject": False})
    assert "no notes" in offered(tools)["look_up_mistakes"].invoke({"about": "tax law"}) and tools.looked_up == []
    assert "no notes" in offered(tools)["look_up_mistakes"].invoke({"about": " "})


def test_a_looked_up_topic_names_the_topics_on_either_side(monkeypatch):
    first, second = MAP["topics"]
    course_graph.save(json.dumps({**MAP, "topics": [{**first, "needs": []}, {**second, "needs": [first["id"]]}]}).encode())
    picks(monkeypatch, FIRST)
    assert (one := json.loads(course_graph.look_up("teapots"))[0])["leads_to"] == ["Kettles"] and one["builds_on"] == []
    picks(monkeypatch, {**FIRST, "closest": 2})
    assert json.loads(course_graph.look_up("kettles"))[0]["builds_on"] == ["Teapots"]


def test_a_reply_that_copies_what_it_looked_up_is_asked_again_with_the_map_closed(monkeypatch):
    course_graph.save(json.dumps(MAP).encode())
    picks(monkeypatch, FIRST)
    tools, tries = TurnTools({"state": {}}, kind="lesson"), []

    def fake(st, m=None, given=None):
        class Agent:
            def invoke(self, _):
                try:
                    tries.append(offered(given)["look_up_mistakes"].invoke({"about": "teapots"}))
                except Refused as e:
                    tries.append(f"refused: {e}")
                say = SECRET if len(tries) == 1 else "What did you count?"
                return {"messages": [AIMessage(content=json.dumps({"feedback": "", "action": "ask", "rung": 1, "text": say}))]}
        return Agent()

    monkeypatch.setattr(teacher, "build_teacher", fake)
    turn = teacher.run_teacher_turn(TeacherState(piece_id="c", user_id="u"), "hello", model=object(), tools=tools)
    assert turn.text == "What did you count?" and SECRET in tries[0] and tries[1].startswith("refused:")


def test_a_lesson_with_no_step_or_no_graph_has_no_notes():
    assert app_mod._noted({}, TeacherState(piece_id="c")).notes == ""


def test_the_most_a_pick_can_cost_grows_with_the_maps():
    assert course_graph.worst_pick()["input_tokens"] == 0  # no map, no call
    course_graph.save(json.dumps(MAP).encode())
    small = course_graph.worst_pick()["input_tokens"]
    course_graph.save(json.dumps({**MAP, "id": "second", "topics": [{**t, "idea": "kettle " * 80} for t in MAP["topics"]]}).encode())
    assert course_graph.worst_pick()["input_tokens"] >= small + 80 * len(MAP["topics"]) * 7 * 0.9

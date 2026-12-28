"""A checked first scene is used again for the next new learner, and a slow review no longer holds one back (#325)."""

import inspect
import json
import queue
import threading
import time
from types import SimpleNamespace

import pytest

from src import course_graph
from src.agent import autonomous, lesson_game
from src.harness import cost
from src.harness.retry import ExternalCallError
from src.schemas import KeptScene, PlayPlan, PlayProblem
from src.tools import generate, kept_scenes, play_review
from src.tools import play as play_tool
from src.tools.diagnose import first_idea
from test_judge_gate_189_page import node
from test_play_242 import ARGS, LEARNER, STEP
from test_play_first_321 import FIRST, GRAPH, PLAN, THEN, order, page, world  # noqa: F401  (world is a fixture)

CONCEPT = GRAPH.nodes[0]
THE_PLAN = PlayPlan.model_validate(PLAN)


@pytest.fixture(autouse=True)
def _own_disk(monkeypatch, tmp_path):
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path))


@pytest.fixture
def lessons(world, monkeypatch):  # noqa: F811
    """`teach` for one learner after another. Part 1 comes out as `outcome` says: clean, or with something found."""
    world.clean, world.written = True, []

    def write(step, concept, *a, plan, part):
        world.written.append(part)
        if part == 1 and world.clean and a[-1].when_clean:
            a[-1].when_clean(world.first)
        return world.first if part == 1 else world.then
    monkeypatch.setattr(lesson_game, "make_play", write)

    def lesson(**state):
        world.events, world.written, world.asked[:] = [], [], []
        world.state = {"learner": LEARNER, "graph": GRAPH, **state}
        autonomous._run_tool("teach", ARGS, world.state, lambda t, p: world.events.append((t, p)))
        return dict((order([e])[0], e[1]) for e in world.events)
    world.lesson = lesson
    return world


def test_the_next_new_learner_plays_the_same_first_scene_and_new_ones_after_it(lessons):
    first = lessons.lesson()
    assert "kept" not in first[("play", 1)] and sorted(lessons.written) == [1, 2]
    again = lessons.lesson()
    assert again[("play", 1)]["play"] == first[("play", 1)]["play"] and again[("play", 1)]["kept"] is True
    assert lessons.written == [2] and not lessons.asked  # no new plan either: the later scenes follow the kept one
    assert "kept" not in again[("play", 2)]
    assert PLAN["usual_mistake"] in lessons.explained[-1][1]  # and the explanation is about the scene they saw
    assert lessons.state["game"]["tried_first"] and len(lessons.state["game"]["scenes"]) == 1 + len(THEN.beats)


def test_a_kept_scene_does_not_wait_for_the_material_or_the_map(lessons, monkeypatch):
    lessons.lesson()
    go = threading.Event()
    monkeypatch.setattr(lesson_game, "ground_context", lambda *a, **k: go.wait(5) and None)
    shown = threading.Event()
    state = {"learner": LEARNER, "graph": GRAPH}
    game = lesson_game.LessonGame(CONCEPT, LEARNER, GRAPH, None, state)
    game.claim(1, lambda t, p: shown.set() if p["part"] == 1 else None)
    assert shown.wait(3), "the kept scene waited"
    go.set()
    game.finish(5)


@pytest.mark.parametrize("state", [
    {"learner": LEARNER.model_copy(update={"struggling_concepts": [CONCEPT.concept_id]})},
    {"learner": LEARNER.model_copy(update={"mastered_concepts": ["another"]})},  # it would be in the material the scene is written from
    {"game": {"step": 0, "title": "t", "role": "r", "picks": [], "scenes": []}},
], ids=["met the idea before", "mastered something else", "just played a game"])
def test_someone_we_know_something_about_gets_their_own_scene(lessons, state):
    lessons.lesson()
    got = lessons.lesson(**state)
    assert 1 in lessons.written and "kept" not in got[("play", 1)]


def test_a_scene_written_for_someone_we_know_is_not_kept(lessons):
    lessons.lesson(learner=LEARNER.model_copy(update={"mastered_concepts": ["another"]}))
    lessons.lesson()
    assert 1 in lessons.written


def test_a_scene_with_something_found_is_shown_and_not_kept(lessons):
    lessons.clean = False
    assert ("play", 1) in lessons.lesson()
    lessons.lesson()
    assert 1 in lessons.written


@pytest.mark.parametrize("change", ["material", "level", "rules", "map"])
def test_other_material_level_rules_or_map_start_over(monkeypatch, change):
    kept_scenes.keep("h", CONCEPT, 1, THE_PLAN, FIRST, False)
    assert kept_scenes.find("h", CONCEPT, 1).play.beats == FIRST.beats
    if change == "rules":
        monkeypatch.setattr(play_tool, "FIRST_TRY", play_tool.FIRST_TRY + "One more rule.")
    if change == "map":
        monkeypatch.setattr(course_graph, "version", lambda: [["kettles.json", 1]])
    assert kept_scenes.find("other" if change == "material" else "h", CONCEPT, 2 if change == "level" else 1) is None


@pytest.mark.parametrize("broken", ["{", json.dumps({"plan": 1}), ""])
def test_a_broken_kept_file_never_costs_the_game(lessons, broken):
    lessons.lesson()
    [path] = (kept_scenes._path("h", CONCEPT, 1).parent).glob("*.json")
    path.write_text(broken)
    assert ("play", 1) in lessons.lesson() and 1 in lessons.written


def test_a_full_disk_never_costs_the_game(lessons, monkeypatch):
    def full(*a, **k):
        raise OSError("no space left")
    monkeypatch.setattr(kept_scenes.Path, "write_text", full)
    assert ("play", 1) in lessons.lesson()


def test_a_kept_file_says_nothing_about_a_learner():
    assert set(KeptScene.model_fields) == {"plan", "play", "from_map"}
    assert not {"learner", "user", "state"} & set(inspect.signature(kept_scenes.keep).parameters)


# ---- the first scene doesn't wait for the lesson ----
OTHER = GRAPH.nodes[1].concept_id


def turn(lessons, monkeypatch, *calls, state=None):
    """A whole first turn. `calls` are the tutor's own steps; the last one ends the turn when it doesn't teach."""
    from test_site_dead_ends_282 import _client, _reply, _text
    tools = [SimpleNamespace(type="tool_use", id=f"t{i}", name=name, input=args) for i, (name, args) in enumerate(calls)]
    replies, asked = [*(_reply(t) for t in tools), _reply(_text("Done."), stop="end_turn")], []
    client = _client(replies)

    def stream(**kw):
        asked.append((str(kw["messages"][0]["content"]), order(lessons.events)))
        return plain(**kw)
    plain, client.messages.stream = client.messages.stream, staticmethod(stream)
    monkeypatch.setattr(autonomous, "get_client", lambda: client)
    lessons.events, lessons.written = [], []
    lessons.state = {"learner": LEARNER, "graph": GRAPH, "messages": [], **(state or {})}
    autonomous.run_agent_turn(lessons.state, "Begin.", lambda t, p: lessons.events.append((t, p)))
    return asked


def seen(events, *kinds):
    return [e for e in order(events) if (e[0] if isinstance(e, tuple) else e) in kinds]


def test_a_new_learner_plays_before_the_tutor_has_decided_anything_else(lessons, monkeypatch):
    lessons.lesson()  # the learner before them
    never = lambda *a: pytest.fail("a model was asked what to teach someone nothing is known about")  # noqa: E731
    monkeypatch.setattr(autonomous, "diagnose_learner", never)
    shown = threading.Event()
    real = lesson_game.LessonGame._tell
    monkeypatch.setattr(lesson_game.LessonGame, "_tell", lambda *a: (real(*a), shown.set()))
    lessons.waits["why"] = 0.5
    asked = turn(lessons, monkeypatch, ("teach", ARGS))
    assert shown.is_set() and seen(lessons.events, "play", "artifact")[0] == ("play", 1) and len(seen(lessons.events, "play", "artifact")) == 3
    assert "RESULT OF `diagnose`" in asked[0][0] and CONCEPT.concept_id in asked[0][0]
    assert lessons.state["steps_taught"] == 1 and {p["step_number"] for t, p in lessons.events if t == "play"} == {1}


def test_the_lesson_keeps_to_the_idea_they_are_playing(lessons, monkeypatch):
    turn(lessons, monkeypatch, ("teach", {**ARGS, "concept_id": OTHER}), ("teach", ARGS))
    [no, yes] = [p for t, p in lessons.events if t == "tool_result" and p["tool"] == "teach"]
    assert not no["ok"] and "already playing" in no["error"] and yes["ok"]
    assert seen(lessons.events, "play") == [("play", 1), ("play", 2)] and sorted(lessons.written) == [1, 2]


def test_asked_again_what_to_teach_the_answer_stays_the_same(lessons, monkeypatch):
    turn(lessons, monkeypatch, ("diagnose", {}), ("teach", ARGS))
    assert sorted(lessons.written) == [1, 2], "a second game was started"
    assert len(seen(lessons.events, "gap")) == 1


def test_someone_who_played_always_gets_their_explanation(lessons, monkeypatch):
    turn(lessons, monkeypatch)  # the tutor stops without teaching
    assert "artifact" in order(lessons.events) and ("play", 2) in order(lessons.events)
    assert lessons.state["current_step"].concept_id == CONCEPT.concept_id


def test_a_lesson_tried_again_keeps_the_game_they_are_playing(lessons, monkeypatch):
    """Live, 28 Dec: the explanation failed once, and a second first scene took the place of the one on the page."""
    real, tries = autonomous.generate_artifact, []

    def once(*a, **kw):
        tries.append(1)
        if len(tries) == 1:
            time.sleep(0.3)  # they are playing by now
            raise RuntimeError("cut off")
        return real(*a, **kw)
    monkeypatch.setattr(autonomous, "generate_artifact", once)
    turn(lessons, monkeypatch, ("teach", ARGS), ("teach", ARGS))
    assert len(tries) == 2 and sorted(lessons.written) == [1, 2]
    assert seen(lessons.events, "play", "no_play") == [("play", 1), ("play", 2)] and "artifact" in order(lessons.events)


@pytest.mark.parametrize("cause, calls", [(ValueError("LLM output truncated at max_tokens"), 2), (ConnectionError("down"), 1)])
def test_an_explanation_cut_off_in_the_middle_is_written_once_more(monkeypatch, cause, calls):
    asked = []

    def fail(*a, **kw):
        asked.append(1)
        raise ExternalCallError("llm:generate:reading", 1, False, cause)
    monkeypatch.setattr(generate, "complete_json", fail)
    with pytest.raises(ExternalCallError):
        generate.generate_artifact(STEP, CONCEPT, LEARNER)
    assert len(asked) == calls


def test_someone_we_know_is_still_diagnosed_by_the_tutor(lessons, monkeypatch):
    known = LEARNER.model_copy(update={"mastered_concepts": ["another"]})
    asked = turn(lessons, monkeypatch, ("teach", {**ARGS, "concept_id": OTHER}), state={"learner": known})
    assert "RESULT OF" not in asked[0][0] and "gap" not in order(lessons.events)
    assert lessons.state["current_step"].concept_id == OTHER


def test_the_first_idea_is_the_easiest_that_needs_nothing_before_it():
    def node(i, difficulty, *needs):
        return CONCEPT.model_copy(update={"concept_id": i, "difficulty": difficulty, "prerequisites": list(needs)})
    graph = GRAPH.model_copy(update={"nodes": [node("a", 1, "b"), node("b", 3), node("c", 2, "not in this map"), node("d", 2)]})
    assert first_idea(LEARNER, graph).target_concept_id == "c"
    assert first_idea(LEARNER, GRAPH.model_copy(update={"nodes": [node("a", 1, "b"), node("b", 1, "a")]})) is None


def test_a_kept_scene_whose_plan_gave_no_later_scenes_is_dropped(lessons):
    lessons.lesson()
    lessons.then = None
    assert ("no_play", 2) in lessons.lesson()
    lessons.lesson()
    assert 1 in lessons.written


@node
def test_the_page_stays_with_the_game_while_the_tutor_works_on():
    assert page("""
    window.Play = { mount: () => ({ stop() {}, quiet() {}, lessonReady() {}, whyReady() {} }) };
    const busy = () => document.getElementById("thinking").classList.contains("show");
    dispatch("tool_call", { tool: "plan_lessons", args: {} });
    const before = busy();
    dispatch("play", first);
    dispatch("tool_call", { tool: "teach", args: {} });
    return { before, playing: busy(), status: document.getElementById("status").textContent };
    """) == {"before": True, "playing": False, "status": "Your turn"}


# ---- the review of a first scene ----
def reviewed(monkeypatch, review, part=1):
    monkeypatch.setattr(play_tool, "write_play", lambda *a: FIRST if part == 1 else THEN)
    monkeypatch.setattr(play_review, "review_play", review)
    fixed = []
    monkeypatch.setattr(play_review, "fix_play", lambda about, play, problems: fixed.append(1) or play)
    running, why = play_review.Running(), []
    play = play_review.make_play(STEP, CONCEPT, LEARNER, None, (), None, why, running, plan=THE_PLAN, part=part)
    return play, running, why, fixed


def small(*a):
    return [PlayProblem(beat=1, problem="The bar has no name.", fix="Name it.", misleads=False)]


def false(*a):
    return [PlayProblem(beat=1, problem="The bar is too low.", fix="Raise it.", misleads=True)]


def test_a_slow_review_does_not_hold_the_first_scene_and_is_still_to_be_paid(monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(play_review, "FIRST_REVIEW_SECONDS", 0.1)
    play, running, why, _ = reviewed(monkeypatch, lambda *a: go.wait(5) and [])
    assert play == FIRST and "before its review ended" in why[-1] and not running.clean
    assert (play_review.JUDGE_MODEL, play_review.WORST_REVIEW) in running.open()
    assert cost.usd_for(play_review.WORST_REVIEW, play_review.JUDGE_MODEL) > 0
    go.set()


def test_a_scene_whose_late_review_finds_nothing_is_kept_after_all(monkeypatch):
    go, kept = threading.Event(), queue.Queue()
    monkeypatch.setattr(play_review, "FIRST_REVIEW_SECONDS", 0.1)
    real = play_review.Running.__init__
    monkeypatch.setattr(play_review.Running, "__init__", lambda self: (real(self), setattr(self, "when_clean", kept.put))[0])
    play, *_ = reviewed(monkeypatch, lambda *a: go.wait(5) and [])
    assert kept.empty()
    go.set()
    assert kept.get(timeout=5) == play


def test_the_later_scenes_still_wait_for_their_review(monkeypatch):
    monkeypatch.setattr(play_review, "FIRST_REVIEW_SECONDS", 0.05)
    play, running, why, _ = reviewed(monkeypatch, lambda *a: time.sleep(0.3) or [], part=2)
    assert play == THEN and running.clean and not why


@pytest.mark.parametrize("review, part, fixes, clean", [(small, 1, 0, False), (small, 2, 1, False), (false, 1, 1, False), (lambda *a: [], 1, 0, True)])
def test_only_a_false_picture_is_put_right_in_a_first_scene(monkeypatch, review, part, fixes, clean):
    play, running, _, fixed = reviewed(monkeypatch, review, part)
    assert play is not None and len(fixed) == fixes and running.clean is clean


def test_a_review_that_fails_shows_the_scene_and_does_not_keep_it(monkeypatch):
    def down(*a):
        raise RuntimeError("no model")
    play, running, why, _ = reviewed(monkeypatch, down)
    assert play == FIRST and not running.clean and "not reviewed" in why[-1]

"""A checked first scene is used again for the next new learner, and a slow review no longer holds one back (#325)."""

import inspect
import json
import threading
import time

import pytest

from src import course_graph
from src.agent import autonomous, lesson_game
from src.harness import cost
from src.schemas import KeptScene, PlayPlan, PlayProblem
from src.tools import kept_scenes, play_review
from src.tools import play as play_tool
from test_play_242 import ARGS, LEARNER
from test_play_first_321 import FIRST, GRAPH, PLAN, THEN, order, world  # noqa: F401  (world is a fixture)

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
        a[-1].clean = world.clean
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


# ---- the review of a first scene ----
def reviewed(monkeypatch, review, part=1):
    from test_play_242 import STEP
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

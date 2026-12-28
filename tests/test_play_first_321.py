"""Play first, then a short explanation, then play again (#321). Code holds the order, not the prompt."""

import json
import threading
import time

import pytest

from src.agent import autonomous, lesson_game
from src.harness import cost
from src.schemas import FirstTry, GapEstimate, NextRound, Play, PlayPlan, ReadingArtifact, SessionTurn
from src.tools import generate, play_memory, play_review
from src.tools import play as play_tool
from test_judge_gate_189_page import node
from test_judge_gate_189_page import play as on_page
from test_play_242 import ARGS, CONCEPT, LEARNER, ML, STEP
from test_play_242 import GRAPH as ONE
from test_play_review_262 import PLAN as SAME_TWICE

PLAN = {**SAME_TWICE, "beats": [SAME_TWICE["beats"][0], {**SAME_TWICE["beats"][1], "question": "And with half the step?"}]}
GRAPH = ONE.model_copy(update={"nodes": [CONCEPT, CONCEPT.model_copy(update={"concept_id": "c2", "name": "Another idea"})]})
FIRST = FirstTry.model_validate({**ML, "beats": ML["beats"][:1]})
THEN = NextRound.model_validate({**ML, "title": "You try it elsewhere", "beats": ML["beats"][1:3]})
SHORT = ReadingArtifact(title="Why it came out that way", body="Because of the idea.", key_takeaways=[])


@pytest.fixture
def world(monkeypatch):
    """A lesson with scripted parts: how long each takes, and what came out."""
    class World:
        plan, first, then, waits, calls, asked, explained = PlayPlan.model_validate(PLAN), FIRST, THEN, {1: 0, 2: 0, "why": 0}, [], [], []
    w = World()
    w.waits, w.calls, w.asked, w.explained = dict(w.waits), [], [], []

    def write(step, concept, *a, plan, part):
        w.calls.append((concept.concept_id, part, plan))
        with a[-1].step(play_tool.PLAY_MODEL, play_tool.WORST_USAGE):
            a[3].wait(w.waits[part])
        return w.first if part == 1 else w.then

    def explain(step, concept, learner, **kw):
        w.explained.append((step, kw["played"]))
        time.sleep(w.waits["why"])
        return SHORT
    monkeypatch.setattr(lesson_game, "make_play", write)
    monkeypatch.setattr(lesson_game.play_review, "make_plan", lambda about, *a: w.asked.append(about) or w.plan)
    monkeypatch.setattr(autonomous, "generate_artifact", explain)
    monkeypatch.setattr("src.tools.charts.chart_data_url", lambda *a, **k: None)
    w.state = {"learner": LEARNER, "graph": GRAPH}
    w.events = []
    w.run = lambda name="teach", args=ARGS: autonomous._run_tool(name, args, w.state, lambda t, p: w.events.append((t, p)))
    yield w
    autonomous._drop_early()


def order(events):
    return [(t, p.get("part")) if "play" in t else t for t, p in events]


def test_the_page_is_told_to_keep_the_explanation_back_when_it_is_ready_first(world):
    world.waits[1] = 0.3
    world.run()
    assert order(world.events) == ["artifact", ("play", 1), ("play", 2)]
    assert world.events[0][1]["play_first"] is True


def test_the_new_scenes_never_come_before_the_first_one(world):
    world.waits[1] = 0.3
    world.run()
    parts = [p["part"] for t, p in world.events if t == "play"]
    assert parts == [1, 2]


def test_without_a_first_scene_the_explanation_is_not_kept_back(world):
    world.first, world.waits["why"] = None, 0.3
    world.run()
    assert order(world.events)[0] == ("no_play", 1)
    assert dict(world.events)["artifact"]["play_first"] is False


def test_both_parts_are_one_game_for_the_tutor_and_the_picks_fit_it(world):
    world.run()
    [_, again] = [p for t, p in world.events if t == "play"]
    game = world.state["game"]
    assert again["first_scene"] == 1 and len(game["scenes"]) == 1 + len(THEN.beats)
    play_memory.take_picks(game, 1, [(0, 0), (1, 0)])
    assert game["scenes"][1]["situation"] == THEN.beats[0].situation and len(game["picks"]) == 2


def test_a_pick_made_before_the_next_scenes_come_is_kept():
    game = play_memory.added(None, FIRST, 1)
    play_memory.take_picks(game, 1, [(0, 0)])
    assert play_memory.added(game, THEN, 1)["picks"] == [[0, 0]]
    assert play_memory.added(game, THEN, 2)["picks"] == []  # another lesson's game


def test_the_explanation_is_about_the_scene_they_play(world):
    world.run()
    [(_, played)] = world.explained
    assert PLAN["usual_mistake"] in played and PLAN["beats"][0]["question"] in played
    assert PLAN["beats"][1]["question"] not in played  # that one is still to come


def test_a_failed_plan_costs_neither_the_game_nor_the_explanation(world):
    world.plan = None
    world.run()
    assert world.explained[0][1] == "" and order(world.events).count(("play", 1)) == 1


# ---- which kind of lesson comes between the two parts ----
@pytest.mark.parametrize("known, kind", [
    ({}, "reading"),
    ({"struggling_concepts": [ARGS["concept_id"]]}, "socratic"),
    ({"session_history": [SessionTurn(concept_id=ARGS["concept_id"], modality="reading", correct=False)]}, "socratic"),
])
def test_an_idea_met_for_the_first_time_is_explained_whatever_the_model_asked_for(world, known, kind):
    world.state["learner"] = LEARNER.model_copy(update=known)
    world.run(args={**ARGS, "modality": "socratic"})
    assert world.explained[0][0].modality.value == kind


# ---- the early start ----
def gap(monkeypatch, concept_id, world=None):
    if world:  # someone we know something about: their lesson decides what is shown
        world.state["learner"] = LEARNER.model_copy(update={"mastered_concepts": ["another"]})
    monkeypatch.setattr(autonomous, "diagnose_learner", lambda *a: GapEstimate(
        target_concept_id=concept_id, suggested_difficulty=2, confidence=0.9, rationale="r"))


def test_the_game_starts_when_the_idea_is_known_and_waits_for_its_lesson(world, monkeypatch):
    gap(monkeypatch, ARGS["concept_id"], world)
    world.run("diagnose", {})
    until = time.monotonic() + 5
    while len(world.calls) < 2 and time.monotonic() < until:
        time.sleep(0.01)
    time.sleep(0.05)
    assert len(world.calls) == 2 and order(world.events) == ["gap"]  # made, and nothing shown yet
    world.run()
    assert len(world.calls) == 2, "the lesson made its game a second time"
    assert set(order(world.events)) == {"gap", "artifact", ("play", 1), ("play", 2)}


def test_a_game_for_another_idea_is_never_shown_and_is_paid_for(world, monkeypatch):
    other = next(n.concept_id for n in GRAPH.nodes if n.concept_id != ARGS["concept_id"])
    gap(monkeypatch, other, world)
    world.waits[1] = world.waits[2] = 0.4
    with cost.meter() as meter:
        world.run("diagnose", {})
        while len(world.calls) < 2:
            time.sleep(0.01)
        world.waits[1] = world.waits[2] = 0
        world.run()
        assert meter.total_usd >= 2 * cost.usd_for(play_tool.WORST_USAGE, play_tool.PLAY_MODEL)
    assert {c for c, *_ in world.calls} == {other, ARGS["concept_id"]}
    assert order(world.events).count(("play", 1)) == 1


def test_a_topic_still_being_looked_up_is_paid_for_too(world, monkeypatch):
    go, asked = threading.Event(), threading.Event()
    monkeypatch.setattr(lesson_game.course_graph, "for_concept", lambda *a: asked.set() or go.wait(5) and "")
    most = {"input_tokens": 90_000, "output_tokens": 4000}
    monkeypatch.setattr(lesson_game.course_graph, "worst_pick", lambda: most)
    gap(monkeypatch, ARGS["concept_id"], world)
    with cost.meter() as meter:
        world.run("diagnose", {})
        assert asked.wait(5)
        autonomous._drop_early()
        assert meter.total_usd == pytest.approx(cost.usd_for(most, lesson_game.course_graph.PICK_MODEL))
    go.set()


def test_no_look_up_starts_once_the_game_was_given_up(world, monkeypatch):
    """Given up while the source is still being found, before anything paid has begun."""
    go, finding, asked = threading.Event(), threading.Event(), []
    monkeypatch.setattr(lesson_game, "ground_context", lambda *a, **k: finding.set() or go.wait(5) and None)
    monkeypatch.setattr(lesson_game.course_graph, "for_concept", lambda *a: asked.append(a) or "")
    gap(monkeypatch, ARGS["concept_id"], world)
    world.run("diagnose", {})
    game = autonomous._early.get()
    assert finding.wait(5)
    autonomous._drop_early()
    go.set()
    assert game._planned.wait(5) and not asked and not world.asked and not world.calls


def test_a_turn_that_never_teaches_gives_its_game_up(world, monkeypatch):
    gap(monkeypatch, ARGS["concept_id"], world)

    def turn(state, message, emit):
        autonomous._run_tool("diagnose", {}, state, emit)
        raise RuntimeError("the model is down")
    monkeypatch.setattr(autonomous, "_turn", turn)
    with pytest.raises(RuntimeError):
        autonomous.run_agent_turn(world.state, "hi", lambda t, p: world.events.append((t, p)))
    time.sleep(0.4)
    assert order(world.events) == ["gap"] and autonomous._early.get() is None


def test_what_is_saved_holds_no_running_game(world, monkeypatch):
    from src.server.session_store import dumps
    gap(monkeypatch, ARGS["concept_id"], world)
    world.run("diagnose", {})
    dumps({"state": world.state})


# ---- what the writers are asked for ----
@pytest.mark.parametrize("part, form, plain", [(1, FirstTry, "PlainFirstTry"), (2, NextRound, "PlainNextRound")])
def test_each_part_has_its_own_form_and_words(monkeypatch, part, form, plain):
    asked = []

    def fake(system, user, schema, **kw):
        asked.append((user, schema))
        raise ValueError("refused")
    monkeypatch.setattr(play_tool, "complete_json", fake)
    play_tool.write_play(STEP, CONCEPT, LEARNER, part=part)
    assert asked[0][1] is form and asked[1][1].__name__ == plain
    assert all(play_tool.PARTS[part][0] in user for user, _ in asked)


def test_one_scene_is_a_first_try_and_not_a_whole_game():
    one = {**ML, "beats": ML["beats"][:1]}
    FirstTry.model_validate(one)
    with pytest.raises(ValueError):
        Play.model_validate(one)
    with pytest.raises(ValueError):
        FirstTry.model_validate(ML)


def test_the_explanation_is_short_and_reads_what_was_played(monkeypatch):
    asked = []
    monkeypatch.setattr(generate, "complete_json", lambda system, user, *a, **kw: asked.append((system, user)) or SHORT)
    generate.generate_artifact(STEP, CONCEPT, LEARNER, played="THE-SCENE")
    generate.generate_artifact(STEP, CONCEPT, LEARNER)
    assert "80 to 120\nwords" in asked[0][0] and "THE-SCENE" in asked[0][1] and "JUST PLAYED" not in asked[1][1]


def test_the_plan_says_which_scene_comes_before_the_explanation():
    assert "Scene 1 is played BEFORE anything is explained" in play_review.PLAN_SYSTEM


@pytest.mark.parametrize("first, said", [(FIRST, True), (THEN, False)])
def test_the_next_games_planner_knows_which_scene_was_meant_to_be_got_wrong(first, said):
    game = play_memory.added(None, first, 1)
    play_memory.take_picks(game, 1, [(0, 0)])
    assert ("Scene 1 (played before the explanation" in play_memory.told(game)) is said
    assert "is meant to be got wrong" in play_review.PLAN_SYSTEM


def test_nothing_asks_for_scenes_that_follow_from_each_other_any_more():
    from evals import play_eval
    asked = play_tool.PLAY_SYSTEM + play_review.REVIEW_SYSTEM + play_review.PLAN_SYSTEM + play_eval.JUDGE_SYSTEM
    assert "one story" not in asked and "doesn't follow from" not in asked and "right choice\n  before it" not in asked


# ---- the page ----
def page(script):
    data = {"first": FIRST.model_dump(mode="json"), "then": THEN.model_dump(mode="json"),
            "lesson": {"step": {**STEP.model_dump(mode="json"), "step_number": 1}, "artifact": SHORT.model_dump(mode="json"), "play_first": True}}
    return on_page(f"""
    await page.open();
    const T = {json.dumps(data)}, feed = document.getElementById("feed");
    document.getElementById("home").style.display = "none"; feed.hidden = false; turnOver = false;
    const first = {{ step_number: 1, part: 1, first_scene: 0, play: T.first }}, then = {{ step_number: 1, part: 2, first_scene: 1, play: T.then }};
    const wait = async done => {{ for (let i = 0; i < 1500 && !done(); i++) await page.tick(); return done(); }};
    const lesson = () => feed.querySelectorAll(".lesson").some(e => e.dataset.step === "1" || e.dataset.step === 1);
    {script}
    """, storage={"lf_owner": json.dumps({"who": 1, "name": ""})})


@node
def test_the_page_shows_the_explanation_only_when_the_first_scene_wont_come():
    got = page("""
    dispatch("artifact", T.lesson);
    const held = lesson();
    dispatch("no_play", { step_number: 1, part: 1, why: [] });
    return { held, shown: lesson() };
    """)
    assert got == {"held": False, "shown": True}


@node
def test_a_turn_that_ends_never_leaves_the_explanation_locked_away():
    assert page("""
    dispatch("artifact", T.lesson);
    dispatch("turn_done", {});
    return { shown: lesson() };
    """) == {"shown": True}


@node
def test_an_explanation_already_earned_is_not_locked_again_after_a_reload():
    assert page("""
    currentSessionId = "s1"; localStorage.setItem("lf_played_s1_1", "1");
    dispatch("artifact", T.lesson);
    return { shown: lesson() };
    """) == {"shown": True}


@node
def test_asking_why_too_early_opens_the_explanation_when_it_comes_and_frees_the_button():
    assert page("""
    let freed = 0;
    const game = gameOf(1); game.games[1] = { box: document.createElement("section"), stage: { stop() {}, whyReady: () => freed++ } };
    const had = askedWhy(game), before = lesson();
    dispatch("artifact", T.lesson);
    return { had, before, shown: lesson(), freed };
    """) == {"had": False, "before": False, "shown": True, "freed": 1}


@node
def test_the_new_scenes_still_come_when_only_the_first_one_failed():
    assert page("""
    window.Play = { mount: () => ({ stop() {}, quiet() {}, lessonReady() {} }) };
    dispatch("no_play", { step_number: 1, part: 1, why: [] });
    dispatch("play", { ...then, first_scene: 0 });
    const early = Boolean(playing.games[2]);
    dispatch("artifact", { ...T.lesson, play_first: false });
    return { early, lesson: lesson(), then: Boolean(playing.games[2]), waiting: Boolean(playing.later) };
    """) == {"early": False, "lesson": True, "then": True, "waiting": False}

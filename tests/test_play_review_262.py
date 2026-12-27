"""A game is planned first, and a second model reviews its pictures (#262)."""

import json
import threading
import time
from pathlib import Path

import pytest

from src import llm
from src.harness.retry import ExternalCallError
from src.schemas import ConceptNode, LearnerModel, Modality, PlainPlay, Play, PlayPlan, PlayReview, WorkflowStep
from src.tools import play as play_tool
from src.tools import play_review

SCENES = Path(__file__).resolve().parents[1] / "evals" / "golden" / "scenes"
GAME = json.loads((SCENES / "training.json").read_text(encoding="utf-8"))
STEP = WorkflowStep(step_number=1, concept_id="c", modality=Modality.READING, objective="Choose a step size",
                    pedagogy_principle="worked_example")
CONCEPT = ConceptNode(concept_id="c", name="Learning rate", description="How big each change is.", difficulty=2)
LEARNER = LearnerModel(user_id="u", domain_id="d")
PLAN = {"idea": "When the step is too big, the model jumps past the best spot, because it can't land in the gap.",
        "real_thing": "The model's error graph", "usual_mistake": "Keeping the first step size",
        "beats": [{"question": "How big a step?", "stage": "drawn", "after_right": "The dot settles low", "after_wrong": "The dot jumps up"}] * 2}
FALSE = {"beat": 1, "problem": "Three blocks are shown for 15 letters.", "fix": "Show 15 small blocks.", "misleads": True}


@pytest.fixture
def make(monkeypatch):
    """Runs make_play with a scripted answer, or error, for each step. Returns the game, the steps and the reasons."""
    def go(stop=None, running=None, writers=1, **answers):
        monkeypatch.setattr(play_review, "WRITERS", writers)
        steps, why = [], []
        script = {"plan:play": PLAN, "generate:play": GAME, "review:play": {"problems": []},
                  "generate:play_fixed": {**GAME, "title": "You fixed it"}, **{k.replace("__", ":"): v for k, v in answers.items()}}

        def fake(system, user, schema, *, label, **kw):
            steps.append({"label": label, "system": system, "user": user, "schema": schema, **kw})
            answer = script[label]
            if callable(answer):
                answer = answer()
            if isinstance(answer, Exception):
                raise answer
            if schema is PlayReview:
                answer = {"seen": [], **answer}
            return schema.model_validate(answer)
        monkeypatch.setattr(play_review, "complete_json", fake)
        monkeypatch.setattr(play_tool, "complete_json", fake)
        return play_review.make_play(STEP, CONCEPT, LEARNER, "SOURCE-TEXT", (), stop, why, running), steps, why
    return go


def labels(steps):
    return [s["label"] for s in steps]


def test_a_game_is_planned_written_then_reviewed_by_another_model(make):
    game, steps, why = make()
    assert game.title == GAME["title"] and why == []
    assert labels(steps) == ["plan:play", "generate:play", "review:play"]
    assert [s["schema"] for s in steps] == [PlayPlan, Play, PlayReview]
    assert PLAN["idea"] in steps[1]["user"]  # the writer works from the plan
    assert steps[2]["model"] == llm.JUDGE_MODEL != steps[1]["model"]
    assert all("SOURCE-TEXT" in s["user"] for s in steps)


def test_the_reviewer_reads_every_picture_with_the_words_beside_it():
    game = Play.model_validate(GAME)
    text = play_review.shown(game)
    for i, beat in enumerate(game.beats, 1):
        assert f"SCENE {i}" in text and beat.situation in text
        for o in beat.options:
            assert o.happens in text and play_review.picture(beat, o.after) in text
    drawn = game.beats[0].stage
    assert drawn.kind == "drawn" and drawn.idea not in text  # the writer's own plan would tell the reviewer what to see


def test_what_the_reviewer_finds_goes_back_to_the_writer_once(make):
    game, steps, why = make(review__play={"problems": [FALSE]})
    assert game.title == "You fixed it"
    assert labels(steps) == ["plan:play", "generate:play", "review:play", "generate:play_fixed"]
    assert FALSE["problem"] in steps[-1]["user"] and FALSE["fix"] in steps[-1]["user"] and GAME["title"] in steps[-1]["user"]
    assert why == [f"fixed after a review: scene 1 (misleads): {FALSE['problem']}"]


@pytest.mark.parametrize("misleads, kept", [(True, False), (False, True)])
def test_only_a_false_picture_that_cannot_be_fixed_costs_the_game(make, misleads, kept):
    game, _, why = make(review__play={"problems": [{**FALSE, "misleads": misleads}]}, generate__play_fixed=ValueError("refused"))
    assert (game is not None) is kept
    assert "not fixed" in why[0] and FALSE["problem"] in why[0]


@pytest.mark.parametrize("step", ["plan__play", "review__play"])
def test_a_plan_or_review_that_fails_never_costs_the_game(make, step):
    game, _, why = make(**{step: RuntimeError("secret detail")})
    assert game.title == GAME["title"]
    assert "secret" not in " ".join(why)


def test_a_reviewer_cut_off_mid_thought_says_so(make):
    """Eighth live run: the log said only ExternalCallError, so nobody could tell why there was no review."""
    cut = ExternalCallError("llm:review:play", 1, False, ValueError("LLM output truncated at max_tokens=8000"))
    _, steps, why = make(review__play=cut)
    assert why == ["not reviewed: LLM output truncated at max_tokens=8000"]
    assert steps[-1]["effort"] == "low" and steps[-1]["max_tokens"] >= 8000


@pytest.mark.parametrize("stage", ["gate", "bridge"])
def test_a_repeated_fall_or_crash_is_caught_in_the_plan(stage):
    beats = [{**PLAN["beats"][0], "stage": stage}] * 2
    with pytest.raises(ValueError, match="planned twice"):
        PlayPlan.model_validate({**PLAN, "beats": beats})


def test_one_refused_writer_does_not_cost_the_lesson_its_game(make):
    """Ninth live run: psychology and persuasion got no game, each after two refused tries in a row."""
    turns = iter([ValueError("refused"), GAME])
    lock = threading.Lock()

    def answer():
        with lock:
            return next(turns)
    game, steps, why = make(writers=2, generate__play=answer, generate__play_simple=ValueError("refused again"))
    assert game.title == GAME["title"] and why == []
    assert labels(steps).count("generate:play") == 2


def test_the_other_writer_starts_nothing_new_once_a_game_is_good(make):
    first, may_fail = threading.Event(), threading.Event()
    lock, turns = threading.Lock(), iter(["slow", "quick"])

    def answer():
        with lock:
            turn = next(turns)
        if turn == "quick":
            return GAME
        first.set()
        may_fail.wait(5)
        return ValueError("refused late")
    game, steps, _ = make(writers=2, generate__play=answer)
    may_fail.set()
    time.sleep(0.2)
    assert game is not None and first.is_set()
    assert "generate:play_simple" not in labels(steps)


def test_no_writer_succeeding_keeps_every_reason(make):
    game, _, why = make(writers=2, generate__play=ValueError("look the same"), generate__play_simple=ValueError("too long"))
    assert game is None
    assert sorted(why) == ["refused: look the same"] * 2 + ["refused: too long"] * 2


def test_the_reviewer_writes_down_what_it_sees_before_it_judges():
    """Ninth live run: "7 single letters" was one long bar, and the reviewer let it through."""
    assert list(PlayReview.model_fields) == ["seen", "problems"]  # a model fills them in this order
    with pytest.raises(ValueError):
        PlayReview.model_validate({"problems": []})


def test_a_problem_in_a_scene_that_does_not_exist_is_ignored(make):
    _, steps, _ = make(review__play={"problems": [{**FALSE, "beat": 3}]})
    assert "generate:play_fixed" not in labels(steps)


@pytest.mark.parametrize("ends_in, last", [("plan__play", "plan:play"), ("generate__play", "generate:play"), ("review__play", "review:play")])
def test_no_new_step_starts_once_the_lesson_stopped_waiting(make, ends_in, last):
    stop = threading.Event()
    answer = {"plan__play": PLAN, "generate__play": GAME, "review__play": {"problems": [FALSE]}}[ends_in]

    def then_stop():
        stop.set()
        return answer
    _, steps, _ = make(stop=stop, **{ends_in: then_stop})
    assert labels(steps)[-1] == last


def test_a_lesson_that_already_failed_pays_for_no_plan(make):
    """Codex, PR 263: the plan was still bought when the lesson had failed before the game began."""
    stop = threading.Event()
    stop.set()
    game, steps, _ = make(stop=stop)
    assert game is None and steps == []


def test_every_paid_step_is_open_while_it_runs_and_closed_after(make):
    """The reviewer costs far more than the writer, so a late game must not always pay for a review."""
    running, seen = play_review.Running(), {}

    def at(step, answer):
        return lambda: (seen.setdefault(step, running.open()), answer)[1]
    make(running=running, plan__play=at("plan", PLAN), generate__play=at("write", GAME),
         review__play=at("review", {"problems": [FALSE]}), generate__play_fixed=at("fix", ValueError("refused")))
    writer = [(play_tool.PLAY_MODEL, play_tool.WORST_USAGE)]
    assert seen == {"plan": writer, "write": writer, "review": [(llm.JUDGE_MODEL, play_review.WORST_REVIEW)], "fix": writer}
    assert running.open() == []  # also after a step that failed


def test_the_fix_has_to_change_a_wrong_picture_and_not_only_its_words(monkeypatch):
    """Eleventh live run, #266: "100 tokens" beside 10 cards became "each block stands for several tokens"."""
    sent = {}
    monkeypatch.setattr(play_review, "complete_json", lambda system, user, *a, **k: sent.update(user=user))
    play_review.fix_play("ABOUT", Play.model_validate(GAME) if isinstance(GAME, dict) else GAME,
                         [play_review.PlayProblem(beat=1, problem="10 cards, not 100", fix="draw them", misleads=True)])
    assert "change the picture" in sent["user"] and "10 cards, not 100" in sent["user"]


@pytest.mark.parametrize("misleads", [True, False])
def test_the_game_to_show_meanwhile_is_the_written_one_unless_it_was_called_false(make, misleads):
    running, seen = play_review.Running(), {}

    def at(step, answer):
        return lambda: (seen.setdefault(step, running.ready), answer)[1]
    make(running=running, generate__play=at("write", GAME), generate__play_fixed=at("fix", GAME),
         review__play=at("review", {"problems": [{**FALSE, "misleads": misleads}]}))
    assert seen["write"] is None and seen["review"].title == GAME["title"]
    assert (seen["fix"] is None) == misleads


# ---- #278: games on different topics must not look alike ----
def planned(*stages):
    return {**PLAN, "beats": [{**PLAN["beats"][0], "stage": s} for s in stages]}


def test_a_plan_may_not_use_both_a_bridge_and_a_gate():
    """Fifteenth live run: psychology and a maths proof both got a bridge and then a gate."""
    with pytest.raises(ValueError, match="both planned"):
        PlayPlan.model_validate(planned("bridge", "gate", "links"))
    for one in (("bridge", "levels"), ("gate", "drawn")):
        assert PlayPlan.model_validate(planned(*one))


def gate_game(*names):
    game = json.loads((SCENES / "coding_tool.json").read_text(encoding="utf-8"))
    for item, name in zip(game["beats"][0]["stage"]["items"], names, strict=True):
        item["name"] = name
    return game


@pytest.mark.parametrize("name", ["Candidate 1", "option B", "Answer 2", "Choice a"])
def test_a_name_on_a_picture_says_what_the_thing_is(name):
    with pytest.raises(ValueError, match="says nothing"):
        Play.model_validate(gate_game(name, "$40"))
    assert PlainPlay.model_validate(gate_game(name, "$40")), "the last try is still better than no game"


def test_names_that_say_something_pass():
    assert Play.model_validate(gate_game("2(m + n)", "10 cents"))


def test_an_empty_name_is_found_on_a_drawing_too():
    game = json.loads(json.dumps(GAME))
    next(p for p in game["beats"][0]["stage"]["parts"] if p.get("label"))["label"] = "Option A"
    with pytest.raises(ValueError, match="'Option A' on a picture says nothing"):
        Play.model_validate(game)


def test_both_prompts_keep_the_gate_for_real_checks_and_objects_do_not_act():
    for prompt in (play_review.PLAN_SYSTEM, play_tool.PLAY_SYSTEM):
        assert "permission that really exists" in " ".join(prompt.split())
    assert "Only people act." in play_tool.PLAY_SYSTEM


def test_the_planner_and_both_tries_are_told_how_to_show_a_small_difference():
    """Seventeenth live run: 5 and 10 cents were drawn as they are, looked the same, and the lesson got no game."""
    assert "Show the difference itself, large" in play_review.PLAN_SYSTEM
    assert "draw what is too much or missing" in play_tool.PLAY_SYSTEM and '"Too much"' in play_tool.NO_DRAWING


def test_a_game_says_where_its_time_went(make, monkeypatch):
    """Live, 27 Dec: two lessons in five had no game, "not ready", and nothing said which step was slow (#301)."""
    now = [100.0]
    monkeypatch.setattr(play_review.time, "monotonic", lambda: now[0])
    running, seen = play_review.Running(), []

    def after(seconds, answer):
        def go():
            seen.append(running.took())
            now[0] += seconds
            return answer
        return go
    make(running=running, plan__play=after(12, PLAN), generate__play=after(30, GAME),
         review__play=after(8, {"problems": []}))
    assert seen[1] == ["plan 0-12", "draft 12-"]
    assert running.took() == ["plan 0-12", "draft 12-42", "review 42-50"]


@pytest.mark.parametrize("second_is_false, title", [(False, "The second draft"), (True, None)])
def test_a_false_first_draft_makes_way_for_another_finished_one(make, second_is_false, title):
    """Live, 27 Dec: the first draft was false, its fix was refused, and three finished drafts were thrown away (#301)."""
    lock, turns = threading.Lock(), iter([GAME, {**GAME, "title": "The second draft"}])
    reviews = iter([{"problems": [FALSE]}, {"problems": [FALSE] if second_is_false else []}])

    def draft():
        with lock:
            game = next(turns)
        time.sleep(0.2 if game is not GAME else 0)  # it is done after the first
        return game
    game, steps, why = make(writers=2, generate__play=draft, review__play=lambda: next(reviews), generate__play_fixed=ValueError("refused"))
    assert (game and game.title) == title
    assert labels(steps).count("review:play") == 2 and FALSE["problem"] in why[0]
    assert ("another draft" in why[0]) is not second_is_false


def test_a_quick_fix_does_not_wait_for_another_draft(make):
    lock, turns, hold = threading.Lock(), iter(["quick", "slow"]), threading.Event()

    def draft():
        with lock:
            turn = next(turns)
        if turn == "slow":
            hold.wait(5)
        return GAME
    game, steps, _ = make(writers=2, generate__play=draft, review__play={"problems": [FALSE]})
    before = labels(steps).count("review:play")
    hold.set()
    time.sleep(0.2)
    assert game.title == "You fixed it" and before == 1
    assert labels(steps).count("review:play") == 1  # no review is bought once there is a game

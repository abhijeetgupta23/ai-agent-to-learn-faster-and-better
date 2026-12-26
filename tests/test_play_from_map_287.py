"""A game's plan starts from the course map's usual mistake, and the map's words stay on the server. The map here is invented."""

import json

import pytest

from src import course_graph
from src.schemas import Play
from src.tools import play_review
from tests.test_play_242 import GRAPH, ML, teach  # noqa: F401  (teach is a fixture)
from tests.test_play_review_262 import FALSE, GAME, PLAN, labels, make  # noqa: F401

SECRET = "People think that seven purple kettles always boil together."
NOTES = json.dumps([{"name": "Kettles", "idea": "Each kettle has its own switch.", "mistakes": [
    {"belief": SECRET, "goes_wrong": "Six stay cold.", "ask": "Which one is warm?", "caught_by": "Touch each kettle in turn.", "status": "guess"}]}])


def run(monkeypatch, make, notes, **answers):  # noqa: F811
    real = play_review.make_play
    monkeypatch.setattr(play_review, "make_play", lambda *a: real(*a, notes=notes))
    return make(**answers)


def test_only_the_planner_reads_the_map(monkeypatch, make):  # noqa: F811
    game, steps, _ = run(monkeypatch, make, NOTES, review__play={"problems": [FALSE]})
    assert game and labels(steps) == ["plan:play", "generate:play", "review:play", "generate:play_fixed"]
    assert [SECRET in s["user"] for s in steps] == [True, False, False, False]


def test_a_topic_without_a_map_is_planned_as_before(monkeypatch, make):  # noqa: F811
    _, steps, _ = run(monkeypatch, make, "")
    assert "PRIVATE NOTES:" not in steps[0]["user"]


def test_a_plan_that_repeats_the_map_is_made_again_without_it(monkeypatch, make):  # noqa: F811
    plans = iter([{**PLAN, "usual_mistake": SECRET}, PLAN])
    game, steps, _ = run(monkeypatch, make, NOTES, plan__play=lambda: next(plans))
    assert game and labels(steps)[:3] == ["plan:play", "plan:play", "generate:play"]
    assert SECRET not in steps[1]["user"] and SECRET not in steps[2]["user"]


def test_the_planner_is_told_a_guess_is_not_a_fact():
    assert '"guess" means nobody has checked it' in play_review.PLAN_SYSTEM and "Never quote or mention the notes" in play_review.PLAN_SYSTEM


@pytest.fixture
def mapped(monkeypatch):
    asked = []
    monkeypatch.setattr(course_graph, "for_concept", lambda name, description="": asked.append(name) or NOTES)
    return asked


def test_the_lesson_looks_its_own_topic_up_and_says_a_map_was_there(teach, mapped):  # noqa: F811
    events = dict(teach(lesson_wait=0.2))
    assert mapped == [GRAPH.nodes[0].name] and events["play"]["from_map"] is True


def copying(where):
    game = json.loads(json.dumps(GAME))
    if where == "ending":
        game["ending"] = SECRET
    else:
        game["beats"][0]["options"][0]["happens"] = SECRET
    return Play.model_validate(game)


@pytest.mark.parametrize("where", ["ending", "a consequence"])
def test_a_game_that_repeats_the_map_never_reaches_the_page(teach, mapped, where):  # noqa: F811
    events = teach(lesson_wait=0.2, write=lambda *a, **kw: copying(where))
    assert "play" not in dict(events) and "too close to the private notes" in str(dict(events)["no_play"])
    assert "purple" not in json.dumps(events, default=str)


def test_a_reason_that_repeats_the_map_is_left_out(teach, mapped):  # noqa: F811
    def write(*a, **kw):
        a[-2].extend([f"refused: {SECRET}", "refused: too long"])
        return Play.model_validate(ML)
    assert dict(teach(lesson_wait=0.2, write=write))["play"]["refused"] == ["refused: too long"]



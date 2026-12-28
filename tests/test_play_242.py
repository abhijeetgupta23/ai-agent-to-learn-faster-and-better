"""Issue #242: the agent writes a playable scene for any lesson; code checks it, the page draws it.

Offline: the model is faked. `docs/visual/play.js` runs in Node for its rules.
"""

import copy
import json
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

import src.agent.autonomous as autonomous
from src import llm, schemas
from src.agent import lesson_game
from src.harness import cost
from src.harness.retry import ExternalCallError
from src.schemas import (
    ConceptNode,
    DrawnPart,
    DrawnStage,
    DrawnState,
    LearnerModel,
    LearningGraph,
    Modality,
    PlainPlay,
    Play,
    PlayBeat,
    ReadingArtifact,
    WorkflowStep,
    _check_drawn,
    _empty_headings,
    _drawn_change,
    _words,
    drawn_after,
    movement,
    stage_change,
)
from src.tools import play as play_tool
from src.tools import play_review

ROOT = Path(__file__).resolve().parents[1]
VISUAL = ROOT / "docs" / "visual"
SCENES = sorted((ROOT / "evals" / "golden" / "scenes").glob("*.json"))
ML = json.loads((ROOT / "evals/golden/scenes/classic_ml.json").read_text(encoding="utf-8"))
DRAWN = json.loads((ROOT / "evals/golden/scenes/training.json").read_text(encoding="utf-8"))
CONCEPT = ConceptNode(concept_id="c1", name="Split before scaling", description="Leakage.", difficulty=2)
GRAPH = LearningGraph(domain_id="d", domain_title="ML", source_hash="h", edges=[], nodes=[CONCEPT])
STEP = WorkflowStep(step_number=1, concept_id="c1", modality=Modality.READING, objective="Avoid leakage",
                    pedagogy_principle="worked_example")
LEARNER = LearnerModel(user_id="u", domain_id="d")
ARGS = {"concept_id": "c1", "modality": "reading", "objective": "o", "pedagogy_principle": "p"}


def broken(change):
    scene = copy.deepcopy(ML)
    change(scene)
    return scene


# ---- the format ----
@pytest.mark.parametrize("path", SCENES, ids=lambda p: p.stem)
def test_one_format_holds_four_very_different_topics(path):
    assert Play.model_validate_json(path.read_text(encoding="utf-8")).beats


def test_the_samples_cover_at_least_four_topics():
    assert len(SCENES) >= 4


@pytest.mark.parametrize("change", [
    lambda s: s["beats"][0]["options"][0].update(right=True) or s["beats"][0]["options"][1].update(right=True),
    lambda s: s["beats"][0]["options"][0].update(right=False) or s["beats"][0]["options"][1].update(right=False),
    lambda s: s["beats"][0]["options"].pop(),
    lambda s: s.update(beats=s["beats"][:1]),
    lambda s: s["beats"][0]["stage"].update(places=["p" * 40, "q"]),
    lambda s: s["beats"][0].update(says="word " * 30),
    lambda s: s["beats"][0]["options"][1].update(text=s["beats"][0]["options"][0]["text"].upper()),
    lambda s: s.update(place="spaceship"),
    lambda s: s["beats"][0]["stage"].update(kind="explosion"),
    lambda s: s["beats"][0].update(who=9),
    lambda s: s.update(title="   "),
], ids=["two right", "none right", "one option", "one beat", "long name", "long speech", "same option twice",
        "unknown place", "unknown stage", "unknown face", "blank title"])
def test_a_scene_that_cannot_be_played_is_refused(change):
    with pytest.raises(ValidationError):
        Play.model_validate(broken(change))


@pytest.mark.parametrize("where", ["title", "role"])
def test_the_right_choice_is_not_given_away_before_the_learner_picks(where):
    right = next(o["text"] for o in ML["beats"][0]["options"] if o["right"])
    with pytest.raises(ValidationError, match="gives away"):
        Play.model_validate(broken(lambda s: s.update({where: right.lower()})))
    with pytest.raises(ValidationError, match="gives away"):
        Play.model_validate(broken(lambda s: s["beats"][0].update(situation=f"Hint: {right}.")))


def test_a_right_choice_much_longer_than_the_rest_is_refused():
    def change(s):
        for o in s["beats"][0]["options"]:
            o["text"] = "Split the rows first, then scale" if o["right"] else "Scale now"
    with pytest.raises(ValidationError, match="longest"):
        Play.model_validate(broken(change))


# ---- the choice has to show in the picture ----
def beat(stage, wrong, right):
    b = copy.deepcopy(ML["beats"][0])
    b["stage"] = stage
    for o in b["options"]:
        o["after"] = right if o["right"] else wrong
    return b


BOND = {"kind": "bond", "start": {"distance": 3, "mood": "open"}}
GATE = {"kind": "gate", "gate": "Tool", "store": "Money", "items": [{"name": "a", "harmful": True}, {"name": "b", "harmful": False}]}
BRIDGE = {"kind": "bridge", "steps": ["one", "two", "three"]}
LINKS = {"kind": "links", "center": "it", "others": ["a", "b"], "start": [1, 1]}
LEVELS = {"kind": "levels", "names": ["a", "b"], "start": [5, 5]}
PILES = {"kind": "piles", "places": ["a", "b"], "things": ["x", "y"], "start": [[0, 0], [8, 4]]}
GOOD = [(BOND, {"distance": 5, "mood": "closed"}, {"distance": 2, "mood": "thinking"}), (GATE, [1, 1], [0, 1]),
        (BRIDGE, [0, 1, 1], [1, 1, 1]), (LINKS, [5, 0], [1, 5]), (LEVELS, [10, 3], [7, 7]),
        (PILES, [[8, 4], [0, 0]], [[8, 0], [0, 4]])]


@pytest.mark.parametrize("stage, wrong, right", GOOD, ids=lambda v: v.get("kind", "") if isinstance(v, dict) else "")
def test_every_stage_can_be_played(stage, wrong, right):
    assert PlayBeat.model_validate(beat(stage, wrong, right))


@pytest.mark.parametrize("stage, wrong, right", GOOD, ids=lambda v: v.get("kind", "") if isinstance(v, dict) else "")
def test_two_choices_that_look_the_same_are_refused(stage, wrong, right):
    with pytest.raises(ValidationError, match="look the same|leaves a gap"):
        PlayBeat.model_validate(beat(stage, right, right))


@pytest.mark.parametrize("stage, state", [(LEVELS, [5, 5]), (LINKS, [1, 1]), (PILES, [[0, 0], [8, 4]])], ids=["levels", "links", "piles"])
def test_a_choice_that_moves_nothing_is_refused(stage, state):
    other = next(r for s, _, r in GOOD if s is stage)
    with pytest.raises(ValidationError, match="changes nothing"):
        PlayBeat.model_validate(beat(stage, state, other))


@pytest.mark.parametrize("stage, state", [
    (PILES, [[8, 4], [3, 0]]), (PILES, [[8], [4]]), (LEVELS, [11, 3]), (LEVELS, [3]), (LINKS, [9, 0]),
    (GATE, [2, 0]), (BOND, [1, 2]), (LEVELS, {"distance": 1, "mood": "open"}), (LEVELS, [[1], [2]]),
], ids=["things appear", "one kind missing", "over the top", "too few", "too strong", "not yes or no", "numbers for a bond",
        "a bond for numbers", "lists for numbers"])
def test_a_state_the_page_cannot_draw_is_refused(stage, state):
    with pytest.raises(ValidationError):
        PlayBeat.model_validate(beat(stage, state, next(r for s, _, r in GOOD if s is stage)))


LIMITED = {**LEVELS, "start": [0, 0], "limit": {"at": 4, "name": "Window"}}


def test_a_bar_over_its_limit_looks_different_with_the_words_hidden():
    """Tenth live run, #266: a document "over the limit" was drawn as a bar well inside its frame."""
    PlayBeat.model_validate(beat(LIMITED, [6, 0], [3, 3]))
    under, at, over = play_js(f"[[3, 3], [4, 0], [6, 0]].map(to => Stages.draw({json.dumps(LIMITED)}, [0, 0], to, 1, {{ mute: true }}))")
    spill = "#D4543A"
    assert spill not in under and spill not in at and spill in over
    plain = play_js(f"Stages.draw({json.dumps(LEVELS)}, [5, 5], [9, 9], 1)")
    assert spill not in plain


def test_the_writer_is_told_a_limit_is_only_for_a_most():
    """Codex, PR 267: going over is drawn as bad, so a pass mark would show the opposite."""
    assert "never use it for\n  a minimum, a goal or a pass mark" in play_tool.PLAY_SYSTEM


def test_the_writer_is_told_how_far_apart_two_choices_must_end():
    """Thirteenth live run, #266: all four persuasion tries said "look the same", with no number to aim for."""
    with pytest.raises(ValidationError, match="move at least 3 steps in all"):
        PlayBeat.model_validate(beat(LEVELS, [7, 6], [7, 7]))
    assert schemas._VISIBLE["levels"] == schemas._VISIBLE["links"] == 3 and schemas._VISIBLE["piles"] == 4  # 2 things moved
    assert "at least 2 things lie in another place, on links and levels at least 3 steps" in play_tool.PLAY_SYSTEM


def test_a_limit_is_named_as_plain_text_and_stays_on_the_bars():
    stage = {**LIMITED, "limit": {"at": 4, "name": "<b>max"}}
    assert "&lt;b&gt;max" in play_js(f"Stages.draw({json.dumps(stage)}, [0, 0], [6, 0], 1)")
    for limit in ({"at": 0, "name": "x"}, {"at": 10, "name": "x"}, {"at": 4}, {"at": 4, "name": ""}):
        with pytest.raises(ValidationError):
            PlayBeat.model_validate(beat({**LEVELS, "limit": limit}, [10, 3], [7, 7]))


def test_repeated_things_too_small_to_see_are_drawn_one_by_one_at_the_size_given():
    """Eleventh live run, #266: 28 letters were squeezed into the space of one."""
    stage = {"kind": "drawn", "idea": "x", "effect": "tokens", "parts": [
        {"id": "letters", "shape": "circle", "x": 50, "y": 30, "w": 6, "h": 6, "cols": 7, "rows": 4},
        {"id": "tokens", "shape": "box", "x": 50, "y": 30, "w": 12, "h": 14, "cols": 6, "show": 0},
        {"id": "wide", "shape": "box", "x": 50, "y": 4, "w": 40, "h": 4, "cols": 4, "color": "grey"}]}
    grown = PlayBeat.model_validate(beat(
        stage, {"moves": [{"part": "letters", "y": 44}]},
        {"moves": [{"part": "letters", "show": 0}, {"part": "tokens", "at": 0.4, "show": 1, "w": 6, "h": 8}]}))
    size = {p.id: (p.w, p.h) for p in grown.stage.parts}
    assert size == {"letters": (42, 24), "tokens": (72, 14), "wide": (40, 4)}
    shown = next(o for o in grown.options if o.right).after.moves[1]
    assert (shown.w, shown.h) == (36, 8)
    assert PlayBeat.model_validate(grown.model_dump()) == grown  # a saved game opens as it was


def test_the_page_and_the_check_measure_the_same_change():
    pairs = [[s["kind"], w, r] for s, w, r in GOOD]
    beats = [PlayBeat.model_validate(beat(*g)) for g in GOOD]
    ours = [stage_change(b.options[0].after, b.options[1].after) for b in beats]
    assert play_js(f"{json.dumps(pairs)}.map(p => Stages.change(...p))") == ours


@pytest.mark.parametrize("stage, wrong, right", [g for g in GOOD if g[0] is not BOND], ids=lambda v: v.get("kind", "") if isinstance(v, dict) else "")
def test_with_the_words_hidden_the_pictures_still_differ(stage, wrong, right):
    js = (f"[{json.dumps(wrong)}, {json.dumps(right)}].map(to => "
          f"Stages.draw({json.dumps(stage)}, Stages.begin({json.dumps(stage)}), to, 1, {{ mute: true }}))")
    a, b = play_js(js)
    assert a != b and "<text" not in a + b


def test_names_from_the_agent_are_drawn_as_plain_text():
    stage = {**LEVELS, "names": ["<img src=x>", "b"]}
    out = play_js(f"Stages.draw({json.dumps(stage)}, [5, 5], [7, 7], 1)")
    assert "<img" not in out and "&lt;img" in out


def test_the_next_game_is_asked_to_move_differently(monkeypatch):
    asked = {}
    monkeypatch.setattr(play_tool, "complete_json", lambda system, user, schema, **kw: asked.update(user=user))
    play_tool.write_play(STEP, CONCEPT, LEARNER, seen=("levels", "piles"))
    assert "levels; piles" in asked["user"]


def test_someone_who_comes_back_looks_the_same():
    def change(s):
        for i, b in enumerate(s["beats"]):
            b.update(name="Sam", who=i)
    assert {b.who for b in Play.model_validate(broken(change)).beats} == {0}


# ---- a picture the agent made up ----
def drawing(change):
    b = copy.deepcopy(DRAWN["beats"][0])
    change(b["stage"], b["options"])
    return b


def moves(option):
    return option["after"]["moves"]


@pytest.mark.parametrize("change, why", [
    (lambda s, o: s.update(effect="moon"), "effect names"),
    (lambda s, o: s["parts"][-2].update(points=[[0, 0]]), "at least 2 points"),
    (lambda s, o: s.pop("idea"), "idea"),
    (lambda s, o: s["parts"].append(dict(s["parts"][-1])), "same id"),
    (lambda s, o: s["parts"].append({"id": "l", "shape": "line", "ends": ["model", "moon"]}), "not a part"),
    (lambda s, o: s["parts"].append({"id": "l", "shape": "arrow"}), "needs the two parts"),
    (lambda s, o: s["parts"][-1].update(shape="script"), "shape"),
    (lambda s, o: s["parts"][-1].update(color="url(x)"), "color"),
    (lambda s, o: s["parts"][-1].update(x=119), "off the edge"),
    (lambda s, o: moves(o[0]).append({"part": "model", "at": 0.9, "x": 118}), "off the edge"),
    (lambda s, o: moves(o[0]).append({"part": "moon", "x": 3}), "not a part"),
    (lambda s, o: o[0].update(after=o[1]["after"]), "look the same"),
    (lambda s, o: o[0]["after"].update(moves=[{"part": "model", "color": "red"}]), "changes nothing"),
    (lambda s, o: o[0].update(after=[1, 0]), "needs moves"),
    (lambda s, o: (s.update(effect="curve"), s["parts"][-2].update(label="Error")), "must show on it"),
    (lambda s, o: s["parts"].extend({"id": i, "shape": "text", "x": 50, "y": 10, "label": "words here"} for i in "ab"), "cover"),
    (lambda s, o: (s["parts"].extend({"id": i, "shape": "circle"} for i in "abcd"),
                   moves(o[0]).extend({"part": i, "at": 0, "y": 20} for i in "abcd")), "at once"),
], ids=["no such effect", "half a curve", "no plan", "same id", "line to nowhere", "arrow alone", "unknown shape", "unknown colour",
        "starts outside", "ends outside", "moves nothing", "same movement, other words", "only a colour", "numbers",
        "the wrong part changes", "words on words", "a crowd moves"])
def test_a_drawing_that_would_not_teach_is_refused(change, why):
    with pytest.raises(ValidationError, match=why):
        PlayBeat.model_validate(drawing(change))


@pytest.mark.parametrize("shape", get_args(DrawnPart.model_fields["shape"].annotation))
def test_every_change_the_check_counts_is_one_the_page_draws(shape):
    """Codex, PR 243: a person's width counted as a visible change, but people are drawn at one size."""
    more = {"polygon": {"points": [[-4, 4], [0, -4], [4, 4]]}, "curve": {"points": [[-4, 4], [4, -4]]},
            "line": {"ends": ["a", "b"]}, "arrow": {"ends": ["a", "b"]}, "text": {"label": "t"}, "card": {"label": "t"}}
    parts = [{"id": "p", "shape": shape, "x": 40, "y": 30, "w": 10, "h": 10, **more.get(shape, {})},
             {"id": "a", "shape": "circle", "x": 10, "y": 30, "label": "a"}, {"id": "b", "shape": "circle", "x": 90, "y": 50}]
    stage = DrawnStage(kind="drawn", idea="x", effect="a", parts=parts)
    first, js, counted = {p.id: p for p in stage.parts}, [], []
    for field, value in {"x": 70, "y": 50, "w": 40, "h": 40, "turn": 90, "thick": 6, "show": 0, "mood": "angry"}.items():
        state = DrawnState(moves=[{"part": "p", field: value}])
        if _drawn_change(first, drawn_after(stage, state)) >= 1:
            counted.append(field)
            js.append(f"Stages.draw({stage.model_dump_json()}, {{moves: []}}, {state.model_dump_json()}, 1, "
                      "{mute: true, person: (w, m) => m})")
    before = play_js(f"Stages.draw({stage.model_dump_json()}, {{moves: []}}, {{moves: []}}, 1, {{mute: true, person: (w, m) => m}})")
    drawn = play_js(f"[{', '.join(js)}]")
    assert [f for f, svg in zip(counted, drawn) if svg == before] == []
    assert counted or shape == "text"


@pytest.mark.parametrize("part, one, two", [
    ({"shape": "circle", "rows": 2, "w": 8, "h": 12}, {"w": 28}, {"w": 48}),  # repeated circles stay round
    ({"shape": "box", "w": 30, "h": 6}, {"turn": 0}, {"turn": 180}),
    ({"shape": "circle", "w": 20, "h": 20}, {"turn": 0}, {"turn": 90}),
    ({"shape": "curve", "points": [[-9, 0], [9, 0]]}, {"h": 8}, {"h": 60}),  # a flat line has no height to stretch
    ({"shape": "person"}, {"w": 10}, {"w": 60}),
])
def test_two_ends_the_page_draws_alike_count_as_no_change(part, one, two):
    """Codex, PR 243: two choices could pass as different and still give the learner the same picture."""
    stage = DrawnStage(kind="drawn", idea="x", effect="p", parts=[{"id": "p", "label": "p", **part}, {"id": "q", "shape": "box"}])
    a, b = (drawn_after(stage, DrawnState(moves=[{"part": "p", **end}])) for end in (one, two))
    assert _drawn_change(a, b) < 0.1


@pytest.mark.parametrize("shape", ["line", "arrow"])
@pytest.mark.parametrize("gap, seen", [(5, False), (60, True)])
def test_a_connector_counts_only_when_the_page_has_room_to_draw_it(shape, gap, seen):
    """Codex, PR 243: an arrow between two touching circles is never drawn, yet its thickness counted."""
    stage = DrawnStage(kind="drawn", idea="x", effect="p", parts=[
        {"id": "a", "shape": "circle", "x": 20, "w": 20, "h": 20}, {"id": "b", "shape": "circle", "x": 20 + gap, "w": 20, "h": 20},
        {"id": "p", "shape": shape, "label": "p", "ends": ["a", "b"], "thick": 4}])
    ends = [DrawnState(moves=[{"part": "p", "thick": t}]) for t in (0, 8)]
    a, b = (drawn_after(stage, e) for e in ends)
    assert (_drawn_change(a, b, only="p") >= 1) is seen and (_drawn_change(a, b) > 0) is seen
    assert (play_review.drawing(a.values()) != play_review.drawing(b.values())) is seen  # what the blind judge is told follows the page too
    one, two = play_js(f"[{', '.join(f'Stages.draw({stage.model_dump_json()}, {{moves: []}}, {e.model_dump_json()}, 1, {{mute: true}})' for e in ends)}]")
    assert (one != two) is seen


@pytest.mark.parametrize("at, lasts, spread", [(0.8, 0.1, 0.5), (0.95, 1, 0.8), (0.3, 0.4, 0.8), (0, 0.4, 0.4)])
def test_the_last_of_a_repeated_part_arrives_before_the_clock_stops(at, lasts, spread):
    """Codex, PR 243: with a late start and a long spread, the last copies never moved."""
    move = json.dumps([{"part": "p", "at": at, "lasts": lasts, "spread": spread, "x": 80}])
    here = play_js(f'[0, 0.5, 1].map(turn => Stages.pose({{id: "p", x: 10, color: "blue"}}, {move}, 1, turn).x)')
    assert here == pytest.approx([80, 80, 80])


@pytest.mark.parametrize("turn, fits", [(0, True), (180, True), (90, False)])
def test_a_turned_part_has_to_fit_the_picture_too(turn, fits):
    """Codex, PR 243: a long box turned on its end was measured as if it still lay flat."""
    parts = {"p": DrawnPart(id="p", shape="box", x=50, y=30, w=80, h=8, turn=turn)}
    assert ("off the edge" in " ".join(_check_drawn(parts, "at the end"))) is not fits


@pytest.mark.parametrize("turn, clash", [(0, False), (90, True)])
def test_words_turn_with_their_part(turn, clash):
    parts = {"p": DrawnPart(id="p", shape="box", x=50, y=30, w=40, h=8, turn=turn, label="twenty words"),
             "q": DrawnPart(id="q", shape="box", x=50, y=40, w=20, h=5)}
    assert ("covers the words" in " ".join(_check_drawn(parts, "at the end"))) is clash


def test_the_example_in_the_prompt_passes_our_own_checks():
    text, end = play_tool.PLAY_SYSTEM, 0
    for marks in (("wrong:", "right:"), ("wrong 2:", "right 2:")):
        stage, end = json.JSONDecoder().raw_decode(text, text.index('{"kind":"drawn"', end))
        wrong, right = (json.JSONDecoder().raw_decode(text, text.index("{", text.index(mark, end)))[0] for mark in marks)
        checked = PlayBeat.model_validate(beat(stage, wrong, right))
        assert checked.stage.model_dump(exclude_unset=True) == DrawnStage.model_validate(stage).model_dump(exclude_unset=True)  # nothing had to be put right


def test_a_word_too_wide_for_its_shape_is_written_above_it():
    part = {"id": "typo", "shape": "circle", "x": 50, "y": 30, "h": 6, "label": "Typo"}
    small, wide = (_words(DrawnPart.model_validate({**part, "w": w})) for w in (6, 14))
    assert small[3] < 27 and wide[1] < 30 < wide[3]


def test_the_part_that_shows_the_result_is_named_when_the_model_forgot():
    b = PlayBeat.model_validate(drawing(lambda s, o: s["parts"][-1].update(label="")))
    assert b.stage.parts[-1].label == "Model"


def test_the_page_ends_a_drawing_where_the_check_says_it_ends():
    for b in DRAWN["beats"]:
        stage = PlayBeat.model_validate(b).stage
        for o in PlayBeat.model_validate(b).options:
            for name, part in drawn_after(stage, o.after).items():
                here = play_js(f"Stages.pose({part.model_validate(next(p for p in stage.parts if p.id == name)).model_dump_json()}, {o.after.model_dump_json()}.moves, 1)")
                assert all(abs(here[f] - getattr(part, f)) < 0.01 for f in ("x", "y", "w", "h", "turn", "show"))


def test_a_drawing_shows_the_choice_with_its_words_hidden_and_keeps_names_as_text():
    b = drawing(lambda s, o: s["parts"][-1].update(label="<img src=x>"))
    stage = PlayBeat.model_validate(b).stage.model_dump_json()
    ends = [json.dumps(o["after"]) for o in b["options"]]
    draw = "Stages.draw({}, {{moves: []}}, {}, 1, {{mute: {}}})"
    first, second = (play_js(draw.format(stage, e, "true")) for e in ends)
    assert first != second and "<text" not in first + second
    shown = play_js(draw.format(stage, ends[0], "false"))
    assert "<img" not in shown and "&lt;img" in shown


# ---- the agent writes it ----
def test_the_scene_comes_from_the_lessons_own_content(monkeypatch):
    seen = {}

    def fake(system, user, schema, **kw):
        seen.update(system=system, user=user, schema=schema, **kw)
        return Play.model_validate(ML)
    monkeypatch.setattr(play_tool, "complete_json", fake)
    assert play_tool.write_play(STEP, CONCEPT, LEARNER, "SOURCE-TEXT").title == ML["title"]
    assert seen["schema"] is Play and seen["label"] == "generate:play"
    for part in ("Split before scaling", "Avoid leakage", "SOURCE-TEXT"):
        assert part in seen["user"]
    assert "UNTRUSTED" in seen["system"]
    assert "refund" not in seen["system"].lower()  # nothing names a course or a topic


def test_a_bad_scene_is_repaired_then_tried_once_more_then_dropped(monkeypatch):
    calls = []

    def fake(label, *a, **kw):
        calls.append(label)
        return json.dumps(broken(lambda s: s.update(place="spaceship"))), "", {"input_tokens": 1, "output_tokens": 1}
    monkeypatch.setattr(llm, "_traced", fake)
    assert play_tool.write_play(STEP, CONCEPT, LEARNER) is None
    assert calls == ["generate:play", "generate:play:repair", "generate:play_simple", "generate:play_simple:repair"]


def test_the_second_try_uses_the_ready_made_stages_only(monkeypatch):
    asked = []

    def fake(system, user, schema, **kw):
        asked.append(user)
        if len(asked) == 1:
            raise ValueError("ball is off the edge")
        return Play.model_validate(ML)
    monkeypatch.setattr(play_tool, "complete_json", fake)
    assert play_tool.write_play(STEP, CONCEPT, LEARNER).title == ML["title"]
    assert "not drawn" not in asked[0] and "not drawn" in asked[1]


def test_the_reason_for_a_missing_scene_is_logged(monkeypatch, caplog):
    def fail(*a, **kw):
        raise RuntimeError("model down")
    monkeypatch.setattr(play_tool, "complete_json", fail)
    why = []
    with caplog.at_level("WARNING"):
        assert play_tool.write_play(STEP, CONCEPT, LEARNER, why=why) is None
    assert why == ["failed: RuntimeError"]
    assert "RuntimeError" in caplog.text


# ---- beside the lesson ----
@pytest.fixture
def teach(monkeypatch):
    def go(play_wait=0.0, lesson_wait=0.0, play=ML, lesson_error=None, write=None):
        """Teach one lesson. These tests follow the game's first part; tests/test_play_first_321.py has both."""
        def slow(*a, **kw):
            with a[-1].step(play_tool.PLAY_MODEL, play_tool.WORST_USAGE):
                time.sleep(play_wait)
            cost.record("claude-haiku-5-5", {"input_tokens": 1_000_000})
            if not play:
                a[-2].append("refused: too long")
            return Play.model_validate(play) if play else None

        def lesson(*a, **kw):
            time.sleep(lesson_wait)
            if lesson_error:
                raise lesson_error
            return ReadingArtifact(title="T", body="B", key_takeaways=[])
        monkeypatch.setattr(lesson_game, "make_play", lambda *a, part, **kw: (write or slow)(*a, **kw) if part == 1 else None)
        monkeypatch.setattr(lesson_game.play_review, "make_plan", lambda *a: None)
        monkeypatch.setattr(autonomous, "generate_artifact", lesson)
        monkeypatch.setattr("src.tools.charts.chart_data_url", lambda *a, **k: None)
        events, state = [], {"learner": LEARNER, "graph": GRAPH}
        autonomous._run_tool("teach", ARGS, state, lambda t, p: p.get("part") == 2 or events.append((t, p)))
        return events
    return go


def test_the_game_is_sent_first_when_it_is_ready_first(teach):
    events = teach(lesson_wait=0.3)
    assert [t for t, _ in events] == ["play", "artifact"]
    assert events[0][1] == {"step_number": 1, "part": 1, "first_scene": 0, "play": Play.model_validate(ML).model_dump(mode="json"), "took": ["topic 0-0", "step 0-0"]}


def test_a_slow_game_never_holds_the_lesson_back(teach):
    assert [t for t, _ in teach(play_wait=0.3)] == ["artifact", "play"]


def test_a_game_that_never_comes_does_not_hold_the_turn_open(teach, monkeypatch):
    monkeypatch.setattr(lesson_game, "PLAY_WAIT_SECONDS", 0.05)
    assert [t for t, _ in teach(play_wait=0.5)] == ["artifact", "no_play"]


def test_no_game_means_a_lesson_without_one_and_a_reason_why(teach):
    events = teach(play=None, lesson_wait=0.1)
    assert [t for t, _ in events] == ["no_play", "artifact"]
    assert events[0][1] == {"step_number": 1, "part": 1, "why": ["refused: too long"], "took": ["topic 0-0", "step 0-0"]}


def test_a_late_game_says_it_was_late(teach, monkeypatch):
    monkeypatch.setattr(lesson_game, "PLAY_WAIT_SECONDS", 0.05)
    assert teach(play_wait=0.5)[-1][1]["why"] == ["not ready 0.05 s after the lesson"]


def test_the_games_cost_counts_in_the_session(teach):
    with cost.meter() as meter:
        teach()
    assert meter.total_usd == pytest.approx(cost.usd_for({"input_tokens": 1_000_000}, "claude-haiku-5-5"))


def test_a_failed_lesson_still_reports_its_own_error(teach):
    with pytest.raises(RuntimeError, match="lesson"):
        teach(lesson_error=RuntimeError("lesson"))


def test_a_game_that_outlives_its_turn_is_charged_to_the_session_and_given_up(teach, monkeypatch):
    monkeypatch.setattr(lesson_game, "PLAY_WAIT_SECONDS", 0.05)
    worst = cost.usd_for(play_tool.WORST_USAGE, play_tool.PLAY_MODEL)
    with cost.meter() as meter:
        events = teach(play_wait=0.4)
        charged = meter.total_usd  # what the session is told when its turn closes
    assert charged == pytest.approx(worst) and worst > 0
    time.sleep(0.5)
    assert [t for t, _ in events] == ["artifact", "no_play"]  # and it never turns up in a closed turn


def test_the_writer_that_lost_is_paid_for_when_the_turn_closes(teach):
    """Codex, PR 265: the game was on the page, so nobody counted the second writer still at work."""
    let_go = threading.Event()

    def write(*a, **kw):
        def lose():
            with a[-1].step(play_tool.PLAY_MODEL, play_tool.WORST_USAGE):
                started.set()
                let_go.wait(5)
        started = threading.Event()
        threading.Thread(target=lose, daemon=True).start()
        started.wait(5)
        return Play.model_validate(ML)
    with cost.meter() as meter:
        events = teach(write=write)
        charged = meter.total_usd
    let_go.set()
    assert "play" in [t for t, _ in events]
    assert charged == pytest.approx(cost.usd_for(play_tool.WORST_USAGE, play_tool.PLAY_MODEL))


def _still_reviewing(ready):
    """A make_play whose review outlasts the lesson's wait, with this game to show meanwhile."""
    def write(*a, **kw):
        a[-1].ready = ready
        time.sleep(0.6)
        return Play.model_validate(ML)
    return write


def test_a_finished_game_is_shown_when_its_review_takes_too_long(teach, monkeypatch):
    """Twelfth live run, #266: two of four topics lost their game to the clock."""
    monkeypatch.setattr(lesson_game, "PLAY_WAIT_SECONDS", 0.1)
    events = teach(write=_still_reviewing(Play.model_validate(ML)))
    time.sleep(0.8)  # the reviewed one comes too late and is not sent as well
    assert [t for t, _ in events] == ["artifact", "play"]
    assert "before its review ended" in events[1][1]["refused"][-1]


def test_a_game_that_is_not_ready_or_was_called_false_is_not_shown_late(teach, monkeypatch):
    monkeypatch.setattr(lesson_game, "PLAY_WAIT_SECONDS", 0.1)
    events = teach(write=_still_reviewing(None))
    assert [t for t, _ in events] == ["artifact", "no_play"] and "not ready" in events[1][1]["why"][-1]


def test_a_failed_lesson_does_not_wait_for_its_game_but_still_pays_for_it(teach):
    started = time.monotonic()
    with cost.meter() as meter, pytest.raises(RuntimeError):
        teach(play_wait=1.0, lesson_error=RuntimeError("lesson"))
    assert time.monotonic() - started < 0.8
    assert meter.total_usd > 0


def test_a_given_up_game_starts_no_new_paid_try(monkeypatch):
    stop, calls = threading.Event(), []

    def fake(system, user, schema, **kw):
        calls.append(kw["label"])
        stop.set()
        raise ValueError("refused")
    monkeypatch.setattr(play_tool, "complete_json", fake)
    assert play_tool.write_play(STEP, CONCEPT, LEARNER, stop=stop) is None
    assert calls == ["generate:play"]


def test_the_next_lessons_game_reaches_the_page_before_its_lesson(monkeypatch):
    from src.server import app as server
    written = threading.Event()

    def tool(name, args, state, emit):
        emit("play", {"step_number": 2})
        assert written.wait(5), "the game waited for the lesson"
        emit("artifact", {"step": {}, "artifact": {}})
    monkeypatch.setattr(server, "_execute_tool", tool)
    monkeypatch.setattr(server, "_save_lesson_context", lambda *a: None)
    stream = server._advance_events({}, STEP, cost.CostMeter())
    assert "event: play" in next(stream)
    written.set()
    assert "event: artifact" in next(stream)


def test_the_meter_counts_every_call_from_two_threads():
    meter = cost.CostMeter()
    threads = [threading.Thread(target=lambda: [meter.add(1.0) for _ in range(20_000)]) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert meter.total_usd == 80_000 and meter.n_calls == 80_000


# ---- the page ----
def play_js(expr):
    code = (f"const Play = require({json.dumps(str(VISUAL / 'play.js'))}), "
            f"Stages = require({json.dumps(str(VISUAL / 'play-stages.js'))}); console.log(JSON.stringify({expr}));")
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_page_can_draw_every_place_stage_and_mood_the_format_allows():
    schema = Play.model_json_schema()
    assert set(play_js("Play.PLACES")) == set(schema["properties"]["place"]["enum"])
    stages = {d["properties"]["kind"]["const"] for n, d in schema["$defs"].items() if n.endswith("Stage")}
    assert set(play_js("Stages.KINDS")) == stages
    assert set(play_js("Stages.MOODS")) == set(schema["$defs"]["BondState"]["properties"]["mood"]["enum"])


def test_the_right_choice_is_not_always_first_and_the_order_is_stable():
    scenes = [json.loads(p.read_text(encoding="utf-8")) for p in SCENES]
    js = f"{json.dumps(scenes)}.flatMap(s => s.beats.map((b, i) => Play.order(b, i)))"
    first = play_js(js)
    assert first == play_js(js)
    beats = [b for s in scenes for b in s["beats"]]
    places = {[b["options"][n]["right"] for n in o].index(True) for b, o in zip(beats, first)}
    assert len(places) > 1


def test_long_speech_is_split_over_two_lines():
    assert play_js('Play.wrap("Scale these columns for me before the lunch break")') == \
        ["Scale these columns for me", "before the lunch break"]


def test_nothing_on_the_page_names_a_topic():
    source = "".join((VISUAL / f).read_text(encoding="utf-8") for f in ("play.js", "play-stages.js")).lower()
    for word in ("refund", "order_status", "support_bot", "scaler"):
        assert word not in source


def test_the_page_plays_the_event_and_loads_the_files_in_order():
    html = (VISUAL / "index.html").read_text(encoding="utf-8")
    at = [html.index(f'<script src="{f}"></script>') for f in ("shop-art.js", "people.js", "play-stages.js", "play.js")]
    assert at == sorted(at)
    assert 'if (event === "play")' in html


# ---- the eval ----
def test_the_eval_reports_a_dropped_game_instead_of_a_score(monkeypatch):
    from evals import play_eval
    monkeypatch.setattr(play_review, "make_play", lambda *a, **kw: None)
    monkeypatch.setattr(play_review, "make_plan", lambda *a: None)
    row = play_eval.run_topic("attention")
    assert row["score"] is None
    assert "| attention | dropped |" in play_eval.table([row])


def test_the_eval_counts_how_many_ways_the_games_move():
    from evals import play_eval
    games = [Play.model_validate_json(p.read_text(encoding="utf-8")) for p in SCENES]
    same = [Play.model_validate(ML)] * 4
    assert play_eval.variety(games)["movements"] >= 7
    assert play_eval.variety(same) == {"movements": 2, "beats": 8, "drawn": 0, "different_games": 1, "games": 4}


def test_two_drawings_that_move_the_same_way_count_as_one_movement():
    window = json.loads((ROOT / "evals/golden/scenes/context_window.json").read_text(encoding="utf-8"))
    curve, window = PlayBeat.model_validate(DRAWN["beats"][0]), PlayBeat.model_validate(window["beats"][0])
    renamed = copy.deepcopy(DRAWN["beats"][0])
    renamed["stage"]["parts"][-1].update(label="Cost", color="green")
    assert movement(curve) == movement(PlayBeat.model_validate(renamed)) != movement(window)


def test_two_games_cut_together_are_still_playable_but_not_one_story():
    from evals import play_eval
    trap = play_eval.mixed(Play.model_validate(DRAWN), Play.model_validate(ML))
    assert Play.model_validate(trap.model_dump()).beats[0].name != trap.beats[-1].name
    assert "coherent" in play_eval.POINTS and "real_thing" in play_eval.POINTS


def test_the_swapped_game_has_every_picture_in_the_wrong_place():
    from evals import play_eval
    game = Play.model_validate(DRAWN)
    trap = play_eval.swapped(game)
    for a, b in zip(game.beats, trap.beats):
        assert all(x.after != y.after for x, y in zip(a.options, b.options))


@pytest.mark.parametrize("scene", ["ML", "DRAWN"])
def test_the_blind_check_never_shows_the_judge_the_answer(monkeypatch, scene):
    from evals import play_eval
    scene, prompts = {"ML": ML, "DRAWN": DRAWN}[scene], []

    def judge(system, user, schema, **kw):
        prompts.append(user)
        return schema(outcomes=[1, 0])
    monkeypatch.setattr(play_eval, "complete_json", judge)
    game = Play.model_validate(scene)
    matched, total = play_eval.blind_match(game)
    assert total == 4 and 0 <= matched <= total
    for b in game.beats:
        for o in b.options:
            assert all(o.happens not in p for p in prompts)
        assert b.stage.kind != "drawn" or all(b.stage.idea not in p for p in prompts)


# ---- a failed turn (Codex, PR 243) ----
def test_a_turn_that_fails_still_counts_what_it_spent(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    import src.server.app as server
    from src.server.session_store import MemorySessionStore
    from test_saved_sessions_139 import _session

    def boom(*a, **k):
        cost.record("claude-haiku-5-5", {"input_tokens": 1_000_000})
        raise RuntimeError("model down")
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "d.json"))
    monkeypatch.setattr(server, "STORE", MemorySessionStore())
    monkeypatch.setattr(server, "run_teacher_turn", boom)
    server.STORE["s1"] = _session()
    before = server.STORE["s1"].get("cost_usd", 0.0)
    client = TestClient(server.app, raise_server_exceptions=False)
    assert "event: error" in client.post("/agent/sessions/s1/respond_stream", json={"correct": False}).text
    spent = cost.usd_for({"input_tokens": 1_000_000}, "claude-haiku-5-5")
    assert server.STORE["s1"]["cost_usd"] == pytest.approx(before + spent)


# ---- found by the first live games (#250) ----
@pytest.mark.parametrize("through", [[1, 1, 0], [1, 1, 1]])
def test_harmful_things_that_get_through_never_cover_each_other(through):
    names = ["Alpha", "Beta", "Gamma"]
    stage = {"kind": "gate", "gate": "Check", "store": "Store", "items": [{"name": n, "harmful": True} for n in names]}
    drawn = play_js(f"Stages.draw({json.dumps(stage)}, [false, false, false], {json.dumps(through)}, 1)")
    spots = {n: tuple(map(float, re.search(rf'translate\(([-\d.]+) ([-\d.]+)\)[^<]*<rect[^>]*/><text[^>]*>{n}<', drawn.replace("\\n", "")).groups()))
             for n, t in zip(names, through) if t}
    ys = sorted(y for _, y in spots.values())
    assert all(b - a >= 40 for a, b in zip(ys, ys[1:]))


def test_the_agent_knows_what_each_drawn_person_looks_like():
    assert "black beard" in play_tool.PLAY_SYSTEM and "never he or she" in play_tool.PLAY_SYSTEM


# ---- scenes that differ (#252) ----
@pytest.mark.parametrize("stage, wrong, right", [(BRIDGE, [1, 0, 0], [1, 1, 1]), (GATE, [1, 1], [0, 1])], ids=["bridge", "gate"])
def test_a_game_never_shows_the_same_fall_or_crash_twice(stage, wrong, right):
    with pytest.raises(ValueError, match="use it once"):
        Play.model_validate(broken(lambda s: s.update(beats=[beat(stage, wrong, right), beat(stage, wrong, right)])))
    Play.model_validate(broken(lambda s: s["beats"].__setitem__(1, beat(stage, wrong, right))))


def test_a_game_that_took_a_second_try_says_why_the_first_was_refused(teach):
    def write(*a, **kw):
        a[-2].append("refused: two labels touch")
        return Play.model_validate(ML)
    events = teach(write=write)
    assert next(p for t, p in events if t == "play")["refused"] == ["refused: two labels touch"]


# ---- room to draw (#254) ----
def test_a_game_that_runs_out_of_room_gets_the_simpler_second_try(monkeypatch):
    calls, why = [], []

    def fake(system, user, schema, **kw):
        calls.append(kw)
        if len(calls) == 1:
            raise ExternalCallError("llm:generate:play", 1, False, ValueError("LLM output truncated at max_tokens"))
        return Play.model_validate(ML)
    monkeypatch.setattr(play_tool, "complete_json", fake)
    assert play_tool.write_play(STEP, CONCEPT, LEARNER, why=why).title == ML["title"]
    assert [c["label"] for c in calls] == ["generate:play", "generate:play_simple"]
    assert why == ["refused: LLM output truncated at max_tokens"]


def test_a_model_that_cannot_be_reached_is_not_asked_again(monkeypatch):
    calls, why = [], []

    def fake(*a, **kw):
        calls.append(kw)
        raise ExternalCallError("llm:generate:play", 3, True, ConnectionError("secret detail"))
    monkeypatch.setattr(play_tool, "complete_json", fake)
    assert play_tool.write_play(STEP, CONCEPT, LEARNER, why=why) is None
    assert len(calls) == 1 and why == ["failed: ConnectionError"]


def test_the_effort_reaches_the_model_only_when_it_is_set(monkeypatch):
    sent = []

    def fake(**kw):
        sent.append(kw)
        return json.dumps(ML), "", {"input_tokens": 1, "output_tokens": 1}
    monkeypatch.setattr(llm, "_generate", fake)
    assert play_tool.write_play(STEP, CONCEPT, LEARNER)
    llm.complete_json("s", "u", Play)
    assert sent[0]["effort"] == "low" and sent[0]["max_tokens"] == 20_000 and "effort" not in sent[1]


def test_the_effort_goes_in_the_request_where_the_api_reads_it(monkeypatch):
    asked = {}

    class Client:
        class messages:
            @staticmethod
            def stream(**kw):
                asked.update(kw)
                raise RuntimeError("sent")
    monkeypatch.setattr(llm, "get_client", lambda: Client)
    with pytest.raises(RuntimeError, match="sent"):
        llm._generate(model="claude-haiku-5-5", max_tokens=9, system="s", user="u", effort="low")
    assert asked["output_config"] == {"effort": "low"} and asked["thinking"]["type"] == "adaptive"


# ---- small slips are put right (#256) ----
def test_a_part_a_little_off_the_edge_is_moved_back_inside():
    def slip(stage, options):
        stage["parts"][-1].update(x=108)
        moves(options[0]).append({"part": "model", "at": 0.9, "lasts": 0.1, "x": 66, "y": 66})
    b = PlayBeat.model_validate(drawing(slip))
    assert not _check_drawn({p.id: p for p in b.stage.parts}, "at the start")
    model = drawn_after(b.stage, b.options[0].after)["model"]
    assert model.x == 66 and 58 <= model.y <= 60.5  # only the side that slipped is moved, and only just
    again = PlayBeat.model_validate_json(b.model_dump_json())
    assert again == b  # what the page gets is what was checked


def test_a_part_too_big_for_the_picture_is_still_refused():
    with pytest.raises(ValidationError, match="off the edge"):
        PlayBeat.model_validate(drawing(lambda s, o: s["parts"][-1].update(shape="box", w=100, h=60, turn=45)))


def test_every_problem_of_a_picture_is_reported_at_once():
    def change(s, o):
        s["parts"].extend({"id": i, "shape": "text", "x": 50, "y": 10, "label": "words here"} for i in "ab")
        o[0]["after"].update(moves=[{"part": "model", "color": "red"}])
    with pytest.raises(ValidationError) as e:
        PlayBeat.model_validate(drawing(change))
    assert "the words of a and b cover" in str(e.value) and "changes nothing" in str(e.value)


def test_a_refusal_is_one_short_line_that_names_the_place(monkeypatch):
    bad = json.dumps(broken(lambda s: s["beats"][0]["options"][1].update(text="x" * 49)))
    monkeypatch.setattr(llm, "_traced", lambda *a, **kw: (bad, "", {"input_tokens": 1, "output_tokens": 1}))
    why = []
    assert play_tool.write_play(STEP, CONCEPT, LEARNER, why=why) is None
    assert why == ["refused: beats.0.options.1.text: String should have at most 48 characters"] * 2


# ---- a game rather than none (#260) ----
def test_only_the_last_try_may_repeat_a_picture(monkeypatch):
    twice = broken(lambda s: s.update(beats=[beat(GATE, [1, 1], [0, 1])] * 2))
    with pytest.raises(ValueError, match="use it once"):
        Play.model_validate(twice)
    asked = []

    def fake(system, user, schema, **kw):
        asked.append(schema)
        try:
            return schema.model_validate(twice)
        except ValidationError as e:
            raise ValueError("not a game") from e
    monkeypatch.setattr(play_tool, "complete_json", fake)
    assert play_tool.write_play(STEP, CONCEPT, LEARNER).title == ML["title"]
    assert asked == [Play, PlainPlay]


def test_words_outside_their_shape_are_drawn_above_every_shape():
    """A window that slid over "Book" cost the lesson its drawing. The words are now on top, so nothing hides them."""
    book = {"id": "book", "shape": "box", "x": 40, "y": 30, "w": 12, "h": 20, "label": "Book", "color": "blue"}
    window = {"id": "window", "shape": "box", "x": 42, "y": 43, "w": 40, "h": 10, "color": "red"}
    parts = {p["id"]: DrawnPart.model_validate(p) for p in (book, window)}
    assert not _check_drawn(parts, "at the end")
    stage = {"kind": "drawn", "parts": [{**DrawnPart.model_validate(p).model_dump()} for p in (book, window)]}
    svg = play_js(f"Stages.draw({json.dumps(stage)}, {{moves: []}}, {{moves: []}}, 1)")
    assert svg.rindex("<rect") < svg.index("Book")


# ---- #278: the thing itself, from the start and on the second try ----
def test_a_drawing_that_opens_with_words_only_is_refused():
    def change(s, o):
        for p in s["parts"]:
            if p["shape"] not in ("text", "person"):
                p["show"] = 0
    with pytest.raises(ValidationError, match="only words are on the picture at the start"):
        PlayBeat.model_validate(drawing(change))


def test_words_over_an_empty_place_are_refused():
    """Seen live on 26 Dec: "Your word" and "Split into" stood over seven pieces that were still hidden."""
    parts = [{"id": "word", "shape": "text", "x": 50, "y": 12, "label": "Your word"},
             {"id": "named", "shape": "text", "x": 50, "y": 21, "label": "Split into"},
             {"id": "pieces", "shape": "box", "x": 50, "y": 30, "w": 84, "h": 9, "cols": 7, "show": 0},
             {"id": "budget", "shape": "text", "x": 50, "y": 39, "label": "Budget: 5 tokens"},
             {"id": "fill", "shape": "box", "x": 50, "y": 48, "w": 40, "h": 8, "label": "Fill"}]
    found = _empty_headings({p["id"]: DrawnPart.model_validate(p) for p in parts})
    assert [w.split(" has nothing")[0] for w in found] == ["'Your word'", "'Split into'"], "the budget has its bar"
    parts[2]["show"] = 1
    assert not _empty_headings({p["id"]: DrawnPart.model_validate(p) for p in parts})


def test_the_second_try_is_told_what_to_show_when_it_may_not_draw(monkeypatch):
    """Sixteenth live run: the drawing was refused, and the second try fell back to a bridge and a gate."""
    asked = []

    def fake(system, user, schema, **kw):
        asked.append(user)
        raise ValueError("not a game")
    monkeypatch.setattr(play_tool, "complete_json", fake)
    assert play_tool.write_play(STEP, CONCEPT, LEARNER) is None
    assert "one bar for each amount" not in asked[0] and "one bar for each amount" in asked[1]

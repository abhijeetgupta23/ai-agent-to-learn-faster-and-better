"""Issue #242: the agent writes a playable scene for any lesson; code checks it, the page draws it.

Offline: the model is faked. `docs/visual/play.js` runs in Node for its rules.
"""

import copy
import json
import subprocess
import threading
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

import src.agent.autonomous as autonomous
from src import llm
from src.harness import cost
from src.schemas import ConceptNode, LearnerModel, LearningGraph, Modality, Play, ReadingArtifact, WorkflowStep
from src.tools import play as play_tool

ROOT = Path(__file__).resolve().parents[1]
VISUAL = ROOT / "docs" / "visual"
SCENES = sorted((ROOT / "evals" / "golden" / "scenes").glob("*.json"))
ML = json.loads((ROOT / "evals/golden/scenes/classic_ml.json").read_text(encoding="utf-8"))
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
    lambda s: s["beats"][0].update(board="b" * 60),
    lambda s: s["beats"][0].update(says="word " * 30),
    lambda s: s["beats"][0]["options"][1].update(text=s["beats"][0]["options"][0]["text"].upper()),
    lambda s: s.update(place="spaceship"),
    lambda s: s["beats"][0]["options"][0].update(move="explode"),
    lambda s: s["beats"][0].update(who=9),
    lambda s: s.update(title="   "),
], ids=["two right", "none right", "one option", "one beat", "long board", "long speech", "same option twice",
        "unknown place", "unknown move", "unknown face", "blank title"])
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


def test_someone_who_comes_back_looks_the_same():
    def change(s):
        for i, b in enumerate(s["beats"]):
            b.update(name="Sam", who=i)
    assert {b.who for b in Play.model_validate(broken(change)).beats} == {0}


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


def test_a_bad_scene_is_retried_once_then_dropped(monkeypatch):
    calls = []

    def fake(label, *a, **kw):
        calls.append(label)
        return json.dumps(broken(lambda s: s.update(place="spaceship"))), "", {"input_tokens": 1, "output_tokens": 1}
    monkeypatch.setattr(llm, "_traced", fake)
    assert play_tool.write_play(STEP, CONCEPT, LEARNER) is None
    assert calls == ["generate:play", "generate:play:repair"]


def test_the_reason_for_a_missing_scene_is_logged(monkeypatch, caplog):
    def fail(*a, **kw):
        raise RuntimeError("model down")
    monkeypatch.setattr(play_tool, "complete_json", fail)
    with caplog.at_level("WARNING"):
        assert play_tool.write_play(STEP, CONCEPT, LEARNER) is None
    assert "RuntimeError" in caplog.text


# ---- beside the lesson ----
@pytest.fixture
def teach(monkeypatch):
    def go(play_wait=0.0, lesson_wait=0.0, play=ML, lesson_error=None):
        def write(*a, **kw):
            time.sleep(play_wait)
            cost.record("claude-haiku-5-5", {"input_tokens": 1_000_000})
            return Play.model_validate(play) if play else None

        def lesson(*a, **kw):
            time.sleep(lesson_wait)
            if lesson_error:
                raise lesson_error
            return ReadingArtifact(title="T", body="B", key_takeaways=[])
        monkeypatch.setattr(autonomous, "write_play", write)
        monkeypatch.setattr(autonomous, "generate_artifact", lesson)
        monkeypatch.setattr("src.tools.charts.chart_data_url", lambda *a, **k: None)
        events, state = [], {"learner": LEARNER, "graph": GRAPH}
        autonomous._run_tool("teach", ARGS, state, lambda t, p: events.append((t, p)))
        return events
    return go


def test_the_game_is_sent_first_when_it_is_ready_first(teach):
    events = teach(lesson_wait=0.3)
    assert [t for t, _ in events] == ["play", "artifact"]
    assert events[0][1] == {"step_number": 1, "play": Play.model_validate(ML).model_dump(mode="json")}


def test_a_slow_game_never_holds_the_lesson_back(teach):
    assert [t for t, _ in teach(play_wait=0.3)] == ["artifact", "play"]


def test_a_game_that_never_comes_does_not_hold_the_turn_open(teach, monkeypatch):
    monkeypatch.setattr(autonomous, "PLAY_WAIT_SECONDS", 0.05)
    assert [t for t, _ in teach(play_wait=0.5)] == ["artifact"]


def test_no_game_means_a_lesson_without_one(teach):
    assert [t for t, _ in teach(play=None)] == ["artifact"]


def test_the_games_cost_counts_in_the_session(teach):
    with cost.meter() as meter:
        teach()
    assert meter.total_usd == pytest.approx(cost.usd_for({"input_tokens": 1_000_000}, "claude-haiku-5-5"))


def test_a_failed_lesson_still_reports_its_own_error(teach):
    with pytest.raises(RuntimeError, match="lesson"):
        teach(lesson_error=RuntimeError("lesson"))


def test_the_meter_counts_every_call_from_two_threads():
    meter = cost.CostMeter()
    threads = [threading.Thread(target=lambda: [meter.add(1.0) for _ in range(20_000)]) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert meter.total_usd == 80_000 and meter.n_calls == 80_000


# ---- the page ----
def play_js(expr):
    code = f"const Play = require({json.dumps(str(VISUAL / 'play.js'))}); console.log(JSON.stringify({expr}));"
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_page_can_draw_every_place_and_move_the_format_allows():
    schema = Play.model_json_schema()
    assert set(play_js("Play.PLACES")) == set(schema["properties"]["place"]["enum"])
    assert set(play_js("Play.MOVES")) == set(schema["$defs"]["PlayOption"]["properties"]["move"]["enum"])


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
    source = (VISUAL / "play.js").read_text(encoding="utf-8").lower()
    for word in ("refund", "order_status", "support_bot", "scaler"):
        assert word not in source


def test_the_page_plays_the_event_and_loads_the_files_in_order():
    html = (VISUAL / "index.html").read_text(encoding="utf-8")
    at = [html.index(f'<script src="{f}"></script>') for f in ("shop-art.js", "people.js", "play.js")]
    assert at == sorted(at)
    assert 'if (event === "play")' in html


# ---- the eval ----
def test_the_eval_reports_a_dropped_game_instead_of_a_score(monkeypatch):
    from evals import play_eval
    monkeypatch.setattr(play_tool, "write_play", lambda *a: None)
    row = play_eval.run_topic("attention")
    assert row["score"] is None
    assert "| attention | dropped |" in play_eval.table([row])

"""The tutor and the next game know what the last game was and what was picked in it (#298). Offline."""

import json
import threading
from pathlib import Path

import pytest

from src.schemas import LearnerModel, Play
from src.agent import autonomous
from src.server.session_store import loads
from src.tools import play_memory
from test_answer_the_tutor_175 import _client, _env, _session, _teacher  # noqa: F401  (_env is autouse)
from test_game_sound_248 import LOAD, VISUAL
from test_judge_gate_189_page import node, play
from test_play_242 import ARGS, GRAPH, LEARNER
from test_play_review_262 import make  # noqa: F401
from test_site_dead_ends_282 import READING, STEP, kickoff  # noqa: F401

import src.server.app as app_mod

GAME = Play.model_validate_json((VISUAL.parents[1] / "evals/golden/scenes/training.json").read_text(encoding="utf-8"))
FIRST = GAME.beats[0]
RIGHT = next(i for i, o in enumerate(FIRST.options) if o.right)
WRONG = next(i for i, o in enumerate(FIRST.options) if not o.right)


def saved(*picks):
    game = play_memory.kept(GAME, 1)
    play_memory.take_picks(game, 1, list(picks))
    return game


# ---- what is said about a game ----
def test_the_first_pick_is_kept_when_it_was_wrong_and_put_right_later():
    said = play_memory.told(saved((0, WRONG), (0, RIGHT)))
    assert f"First pick (wrong): {FIRST.options[WRONG].text}" in said and FIRST.options[WRONG].happens in said
    assert f"Got it right later with: {FIRST.options[RIGHT].text}" in said
    assert "Scene 2: not reached." in said


def test_a_wrong_pick_with_no_right_one_after_it_does_not_tell_the_tutor_which_was_right():
    said = play_memory.told(saved((0, WRONG)))
    assert "Has not found the right choice yet." in said and FIRST.options[RIGHT].text not in said


def test_an_untouched_game_is_not_played_and_no_game_says_nothing():
    said = play_memory.told(saved())
    assert "has not played it" in said and FIRST.says not in said
    assert play_memory.told(None) == ""


def test_picks_for_another_game_or_for_nothing_are_dropped():
    game = saved((0, WRONG))
    play_memory.take_picks(game, 2, [(0, RIGHT)])
    play_memory.take_picks(game, 1, [(2, 2)] if len(GAME.beats) < 3 else [])
    assert game["picks"] == [[0, WRONG]]
    play_memory.take_picks(None, 1, [(0, 0)])


def test_a_reopened_page_starts_over_and_the_first_try_is_not_lost():
    game = saved((0, WRONG))
    play_memory.take_picks(game, 1, [(0, WRONG)])  # the same page, asked again
    play_memory.take_picks(game, 1, [(0, RIGHT)])  # reopened: it knows only the new pick
    assert game["picks"] == [[0, WRONG], [0, RIGHT]]
    assert "First pick (wrong)" in play_memory.told(game)


def test_a_game_that_comes_after_the_lesson_is_saved_before_it_can_be_played(kickoff, monkeypatch):  # noqa: F811
    lesson_saved, done, at_play, real = threading.Event(), threading.Event(), [], app_mod._agent_events

    def agent(state, message, emit):
        emit("artifact", {"step": STEP, "artifact": READING})
        lesson_saved.wait(5)
        state["game"] = play_memory.kept(GAME, 1)
        emit("play", {"step_number": 1, "play": {}})
        done.wait(5)  # the turn is still busy, with a chart for example

    def watched(*a):
        for event in real(*a):
            yield event
            if event.startswith("event: artifact"):
                lesson_saved.set()
            if event.startswith("event: play"):  # back here once the page has been given the game
                at_play.extend(loads(text)["state"]["game"] for _, text in app_mod.STORE._rows.values())
                done.set()
    monkeypatch.setattr(app_mod, "_agent_events", watched)
    kickoff(agent)
    assert at_play == [play_memory.kept(GAME, 1)]


# ---- with the learner's answer ----
def answer(monkeypatch, game, sent):
    told = []
    monkeypatch.setattr(app_mod, "run_teacher_turn", _teacher(told))
    session = _session()
    session["state"]["game"] = game
    c, store = _client(monkeypatch, session)
    body = {"correct": False, "notes": "I don't get it", "typed": True, **({"game": sent} if sent else {})}
    return c.post("/agent/sessions/s1/respond_stream", json=body), told, store


def test_the_tutor_is_told_and_the_session_keeps_it(monkeypatch):
    r, told, store = answer(monkeypatch, play_memory.kept(GAME, 1), {"step": 1, "picks": [[0, WRONG], [0, RIGHT]]})
    assert r.status_code == 200 and FIRST.options[WRONG].text in told[0]
    assert store["s1"]["state"]["game"]["picks"] == [[0, WRONG], [0, RIGHT]]


@pytest.mark.parametrize("game", [None, play_memory.kept(GAME, 7)], ids=["no game", "another game"])
def test_picks_that_fit_no_game_never_stop_an_answer(monkeypatch, game):
    r, told, _ = answer(monkeypatch, game, {"step": 1, "picks": [[0, 0]]})
    assert "event: teacher_turn" in r.text and "First pick" not in told[0]


@pytest.mark.parametrize("picks", [[[0, 9]], [[-1, 0]], [[0, 0]] * 31, [["x", 0]]])
def test_picks_that_no_page_would_send_are_refused(monkeypatch, picks):
    assert answer(monkeypatch, None, {"step": 1, "picks": picks})[0].status_code == 422


# ---- the next game ----
def test_a_new_lesson_plans_from_the_last_game_and_forgets_it(monkeypatch):
    asked, during = [], []

    def write(*a, last, **_):
        asked.append(last)
        during.append(state["game"])
        return GAME
    monkeypatch.setattr(autonomous, "make_play", write)
    monkeypatch.setattr(autonomous, "generate_artifact", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no lesson")))
    state = {"learner": LEARNER, "graph": GRAPH, "game": saved((0, WRONG)), "steps_taught": 1}
    with pytest.raises(RuntimeError):
        autonomous._run_tool("teach", ARGS, state, lambda t, p: None)
    assert "First pick (wrong)" in asked[0] and during == [None]
    assert isinstance(LEARNER, LearnerModel)


def test_the_game_shown_is_the_one_kept(monkeypatch):
    monkeypatch.setattr(autonomous, "make_play", lambda *a, **_: GAME)
    state, sent = {}, []
    step = type("S", (), {"step_number": 3})()
    finish = autonomous._start_play(step, None, None, None, state, lambda t, p: sent.append(t))
    finish(5)
    assert sent == ["play"] and state["game"] == play_memory.kept(GAME, 3)
    assert json.loads(json.dumps(state["game"])) == state["game"]  # it can be saved


def test_only_the_planner_reads_about_the_last_game(monkeypatch, make):  # noqa: F811
    from src.tools import play_review
    real = play_review.make_play
    monkeypatch.setattr(play_review, "make_play", lambda *a: real(*a, last="THEY-PICKED-THE-LONG-ONE"))
    _, steps, _ = make()
    assert [s["label"] for s in steps if "THEY-PICKED-THE-LONG-ONE" in s["user"]] == ["plan:play"]


# ---- the page ----
@node
def test_every_pick_goes_along_with_the_next_answer():
    game = json.dumps(GAME.model_dump(mode="json"))
    got = play(f"""
    await page.open();
    {LOAD}
    dispatch("play", {{ step_number: 1, play: {game} }});
    const none = gamePicks();
    const wait = async done => {{ for (let i = 0; i < 1500 && !done(); i++) await page.tick(); }};
    const box = playing.box; box.isConnected = true;
    const options = () => [...box.querySelectorAll(".play-choices")[0].children];
    await wait(() => options().length);
    const text = options()[0].textContent;
    options()[0].click();
    return {{ none, text, sent: gamePicks() }};
    """, storage={"lf_owner": json.dumps({"who": 1, "name": ""})})
    assert got["none"] == {}
    [[scene, choice]] = got["sent"]["game"]["picks"]
    assert got["sent"]["game"]["step"] == 1 and scene == 0
    assert FIRST.options[choice].text == got["text"]  # the page shuffles the choices: it sends the game's own number


def test_the_page_sends_them_with_the_answer():
    html = Path(VISUAL / "index.html").read_text(encoding="utf-8")
    assert "typed: Boolean(typed && notes), ...gamePicks() }" in html


def test_the_input_check_knows_a_lesson_has_a_game():
    """The live tutor called "I picked wrong in the game. What did I miss?" off topic: the check had never heard of it."""
    from src.agent import guard_in

    asked = {}
    guard_in.screen_message("What did I miss in the game?", "Tokens", jev=lambda text, qs: asked.update({q.id: q for q in qs}) or {q.id: 0.0 for q in qs})
    assert "short game" in asked["off_topic"].question and "its game" in asked["off_topic"].no_means

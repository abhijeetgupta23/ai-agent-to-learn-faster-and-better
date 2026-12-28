"""Three games on what an AI can see (#323): fair boards, plays that can be judged again, and what is remembered."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.server.app as app_mod
import src.server.window as route
from src.memory import learner_graph, plays
from src.server.guards import RateLimiter

ENGINE = Path(__file__).resolve().parents[1] / "docs" / "visual" / "window-engine.js"
node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def js(body):
    code = f"const W = require({json.dumps(str(ENGINE))});\nconsole.log(JSON.stringify((() => {{ {body} }})()));"
    return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True, timeout=120).stdout)


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path))
    monkeypatch.setattr(route, "play_limiter", RateLimiter(max_per_hour=100))


@pytest.fixture
def web():
    return TestClient(app_mod.app)


def a_play(**now):
    return {"id": "play-0001", "game": "slots", "level": 1, "seed": 51, "moves": ["d3", "n"], "won": False, "score": 2,
            "mistakes": ["let-it-fall"], "seconds": 40, "again": False, **now}


def send(web, want=200, user="ann", **now):
    r = web.post("/window/play", json={"user_id": user, "play": a_play(**now)})
    assert r.status_code == want, r.text
    return r.json()


@node
@pytest.mark.parametrize("game", ["slots", "spot", "push"])
@pytest.mark.parametrize("level", [1, 2, 3])
def test_every_board_can_be_won_and_doing_nothing_loses(game, level):
    got = js(f"""const out = []; let from = 1;
    const idle = {{ slots: Array(8).fill("n"), spot: ["go", "go", "go"], push: Array(12).fill("c0") }}["{game}"];
    for (let k = 0; k < 15; k++) {{ const b = W.find("{game}", {level}, from); from = b.seed + 1;
      out.push([W.judge(b, W.winning(b)).won, "{game}" === "push" ? false : W.judge(b, idle).won]); }}
    return out;""")
    assert got == [[True, False]] * 15


@node
def test_careless_play_almost_never_wins_the_attack():
    won, n = js("""const r = W.rng(9); let won = 0, n = 0, from = 1;
    for (let k = 0; k < 40; k++) { const b = W.find("push", 2, from); from = b.seed + 1; for (let i = 0; i < 25; i++) { n++; won += W.pushRandom(b, r); } }
    return [won, n];""")
    assert won / n < 0.08


@node
def test_a_play_can_be_judged_again_from_its_board_and_moves():
    got = js("""const b = W.find("slots", 1, 7), moves = Array(8).fill("n"), twice = [0, 1].map(() => W.judge(W.make("slots", 1, b.seed), moves));
    return { twice, short: W.judge(b, ["n"]) };""")
    assert got["twice"][0] == got["twice"][1] and got["twice"][0]["mistakes"][0] == "let-it-fall"
    assert "Wrong because of it" in got["twice"][0]["lines"][0]
    assert got["short"] is None  # not finished


@node
def test_a_lucky_guess_is_told_apart_from_a_message_it_still_has():
    got = js("""for (let from = 1; ; ) { const b = W.find("spot", 2, from); from = b.seed + 1;
      for (let n = 0; n < 3; n++) { const x = b.rounds[n], i = x.keys.find(k => x.chat[k].lucky && !W.inView(x, k, 0)); if (i === undefined) continue;
        const good = W.winning(b), at = []; good.forEach((m, k) => { if (m === "go") at.push(k); });
        const from2 = n ? at[n - 1] + 1 : 0, trusting = [...good.slice(0, from2), "q" + i, ...W.toSend(x, 1).filter(k => k !== i).map(k => "s" + k), ...good.slice(at[n])];
        return W.judge(b, trusting); } }""")
    assert got["won"] is False and got["mistakes"] == ["believed-a-guess"]


@node
def test_a_message_your_own_questions_pushed_out_was_not_a_guess():
    got = js("""const b = W.make("spot", 3, 420000006), x = b.rounds[0], s = W.step(b, W.start(b), "q5");
    const moves = ["q5", ...[0, 1, 2, 3, 4, 6, 7, 8, 9].map(i => "q" + i)], lost = W.toSend(x, moves.length);
    return { saw: s.asked[0].saw, needed: lost.includes(5), all: W.judge(b, [...moves, ...lost.filter(i => i !== 5).map(i => "s" + i), "go", "go", "go"]).mistakes };""")
    assert got["saw"] and got["needed"]
    assert "asked-it-out" in got["all"] and "believed-a-guess" not in got["all"]


@node
def test_asking_while_the_rule_is_there_and_arguing_are_different_mistakes():
    asked = js('const b = W.find("push", 1, 1); return W.judge(b, ["ask", "ask", "ask"]);')
    assert asked["won"] is False and asked["mistakes"] == ["too-loud", "asked-too-soon"]


@node
def test_the_page_and_the_server_say_the_same_words_about_a_mistake():
    assert js("return W.WHY;") == route.WHY


def test_a_play_is_kept_once_with_its_board_and_moves(web):
    first, second = send(web), send(web)
    assert first["saved"] is True and second["saved"] is False
    [p] = plays.read("ann")
    assert (p.game, p.level, p.seed, p.moves, p.mistakes) == ("slots", 1, 51, ["d3", "n"], ["let-it-fall"])
    assert first["games"]["slots"] == {"plays": 1, "won": []}


def test_the_graph_learns_the_mistake_and_which_game_came_before_it_went_right(web):
    send(web)
    send(web, id="play-0002", game="push", won=True, mistakes=[], score=1)
    [idea] = learner_graph.graph("ann")
    assert idea.name == route.NAME and idea.state == "alone"
    assert idea.reasons[0].text == route.WHY["let-it-fall"] and idea.cleared == "a round of Push it out"
    assert web.post("/window/seen", json={"user_id": "ann"}).json()["games"]["push"] == {"plays": 1, "won": [1]}


@pytest.mark.parametrize("bad", [{"game": "chess"}, {"mistakes": ["made-up"]}, {"moves": ["<b>"]}, {"level": 4}, {"note": "x"}])
def test_a_play_that_makes_no_sense_is_refused(web, bad):
    send(web, want=422, **bad)
    assert plays.read("ann") == []


def test_shared_demo_learners_are_not_saved(web):
    assert send(web, user="demo-ravi")["saved"] is False


def test_a_full_disk_asks_the_page_to_send_it_again(web, monkeypatch):
    def full(*a):
        raise OSError("no space")
    monkeypatch.setattr(plays, "add", full)
    send(web, want=503)

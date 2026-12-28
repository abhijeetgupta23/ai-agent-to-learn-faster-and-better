"""A lesson's game can be heard (#248): the browser's own voice, one short line at a time, off until asked for."""

import json
from pathlib import Path

import pytest

from src.schemas import Play
from test_judge_gate_189_page import node, play

ROOT = Path(__file__).resolve().parents[1]
VISUAL = ROOT / "docs" / "visual"
GAME = Play.model_validate_json((ROOT / "evals/golden/scenes/training.json").read_text()).model_dump(mode="json")
LOAD = "\n".join((VISUAL / f).read_text() for f in ("shop-art.js", "people.js", "play-stages.js", "play.js"))
VOICE = """
const heard = [], late = [];
let voices = VOICES;
window.speechSynthesis = { getVoices: () => voices, cancel: () => heard.push("(stop)"), speak: u => heard.push(u.text),
  addEventListener: (t, f) => late.push(f), removeEventListener: () => { late.length = 0; } };
globalThis.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
const box = document.createElement("section"); page.byId("feed").append(box); box.isConnected = true;
const game = window.Play.mount(box, GAME, OPTIONS);
const wait = async done => { for (let i = 0; i < 1500 && !done(); i++) await page.tick(); };
const buttons = cls => [...box.querySelectorAll(cls)];
const choices = () => buttons(".play-choices")[0].children;
const sound = () => buttons(".play-sound")[0];
"""


def heard(scenario, options=None, storage=None, voices="[1]"):
    voice = VOICE.replace("VOICES", voices).replace("GAME", json.dumps(GAME)).replace("OPTIONS", json.dumps(options or {}))
    owner = {"lf_owner": json.dumps({"who": 1, "name": ""})}
    return play(f"await page.open();\n{LOAD}\n{voice}\n{scenario}", storage={**owner, **(storage or {})})


@node
def test_sound_is_off_until_asked_for_and_the_choice_is_kept():
    got = heard("""
    await wait(() => choices().length);
    const before = [...heard], label = sound().textContent;
    sound().click();
    return { before, label, now: sound().textContent, heard, kept: page.storage().lf_game_sound };
    """)
    assert got["before"] == [] and got["label"] == "Turn sound on"
    first = GAME["beats"][0]
    assert got["heard"][-1] == f"{first['says']} {first['situation']}"  # it starts with the line on the page now
    assert got["now"] == "Turn sound off" and got["kept"] == "on"


@node
def test_the_reason_is_heard_while_the_picture_moves_and_read_after():
    got = heard("""
    await wait(() => choices().length);
    choices()[0].click();
    const during = { heard: heard[heard.length - 1], read: buttons(".play-say")[0].textContent };
    await wait(() => buttons(".play-next").length);
    return { during, after: buttons(".play-say")[0].textContent };
    """, storage={"lf_game_sound": "on"})
    reasons = [o["happens"] for o in GAME["beats"][0]["options"]]
    assert got["during"]["heard"] in reasons and got["during"]["read"] not in reasons
    assert got["after"] == got["during"]["heard"]  # nothing is only spoken


@node
@pytest.mark.parametrize("stop", ["sound().click()", "game.stop()"])
def test_the_voice_stops_at_once(stop):
    got = heard(f"""
    await wait(() => choices().length);
    {stop};
    return heard;
    """, storage={"lf_game_sound": "on"})
    assert got[-1] == "(stop)"


@node
def test_listen_turns_it_on_unless_the_learner_turned_it_off():
    ready = 'await wait(() => choices().length); return heard.length > 0;'
    assert heard(ready, options={"sound": True}) is True
    assert heard(ready, options={"sound": True}, storage={"lf_game_sound": "off"}) is False


@node
def test_a_browser_without_a_voice_shows_no_button_until_one_loads():
    got = heard("""
    const none = sound().hidden; voices = [1]; late.forEach(f => f());
    return [none, sound().hidden];
    """, voices="[]")
    assert got == [True, False]


@node
def test_a_late_game_waits_for_the_lesson_being_read_until_it_is_played():
    got = heard("""
    window.speechSynthesis.speaking = true; // the lesson is being read aloud
    await wait(() => choices().length);
    const waited = [...heard];
    choices()[0].click();
    return { waited, played: heard };
    """, options={"sound": True})
    assert got["waited"] == []
    assert got["played"][0] == "(stop)" and got["played"][1] in [o["happens"] for o in GAME["beats"][0]["options"]]


@node
def test_going_to_the_lesson_gives_it_the_voice_until_the_learner_plays_again():
    got = heard("""
    await wait(() => choices().length);
    const read = () => { game.quiet(); heard.length = 0; heard.push("the lesson"); window.speechSynthesis.speaking = true; };
    const right = GAME_BEATS[0].options.find(o => o.right).text, second = GAME_BEATS[1].situation;
    [...choices()].find(b => b.textContent === right).click();
    await wait(() => buttons(".play-next").length);
    buttons(".play-next")[0].click(); // the next visitor is on the way
    read();
    await wait(() => choices().length);
    const reading = [...heard], shown = buttons(".play-say")[0].textContent.includes(second);
    choices()[0].click();
    return { reading, shown, back: heard.length };
    """.replace("GAME_BEATS", json.dumps(GAME["beats"])), storage={"lf_game_sound": "on"})
    assert got["reading"] == ["the lesson"] and got["shown"]
    assert got["back"] > 1


@node
@pytest.mark.parametrize("act", ["game.stop()", "sound().click()"])
def test_a_silent_game_going_away_or_muted_leaves_the_lesson_talking(act):
    assert heard("window.speechSynthesis.speaking = true; await wait(() => choices().length); ACT; return heard;".replace("ACT", act), options={"sound": True}) == []


@node
@pytest.mark.parametrize("mid_game", [True, False])
def test_a_lesson_that_arrives_mid_game_waits_and_the_button_always_reads_it(mid_game):
    got = play("""
    await page.open();
    const heard = []; let open, quiet = 0;
    window.speechSynthesis = { getVoices: () => [1], cancel() {}, speak: u => heard.push(u.text) };
    globalThis.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
    spokenText = () => "the lesson"; currentFormat = "listen";
    const box = document.createElement("section"); box.isConnected = true; box.dataset.step = 1;
    playing = { step: 1, games: [{ box, stage: { stop() {}, quiet: () => quiet++, lessonReady: f => { open = f; } } }], busy: BUSY };
    renderLesson({ type: "reading", title: "T", body: "B", key_takeaways: [] }, { step_number: 1 });
    const arrived = [...heard];
    open();
    const asked = quiet;
    chooseFormat("listen", document.createElement("div"));
    return { arrived, heard: heard.slice(arrived.length, arrived.length + 1), asked, pill: quiet };
    """.replace("BUSY", json.dumps(mid_game)))
    assert got["arrived"] == ([] if mid_game else ["the lesson"])
    assert got["heard"] == ["the lesson"]
    assert got["asked"] == 2 - mid_game and got["pill"] == got["asked"] + 1  # however reading starts, the game gives way


def test_no_style_rule_has_a_space_that_switches_it_off():
    page = (VISUAL / "index.html").read_text()
    assert ": not(" not in page and "(: " not in page  # a browser drops the whole rule
    assert ".play .play-lesson:hover:not(:disabled){ background: transparent }" in page

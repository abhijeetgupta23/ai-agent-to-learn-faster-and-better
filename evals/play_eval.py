"""Does the agent write a good game for any topic (#242)? Four very different lessons, scored 0 to 2.

    python -m evals.play_eval [--model claude-haiku-5-5]

Code measures time, cost, whether the format held, and how many different ways the games move (variety).
Variety means a different kind of consequence moves differently, not that every game looks new.
A stronger model scores what code can't: is the right choice right, are the consequences true, is it this
lesson's idea. It also takes a blind test of impact: shown only the choices and the end pictures, in
another order and without the words that explain them, can it tell which choice caused which picture?
It also scores coherence: are the scenes one story about one idea, or could they come from two games?
The same test runs on a hand-written game with its end pictures swapped: a test that passes that is broken.
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field

import src.tools.play as play_tool
from src.harness import cost
from src.llm import JUDGE_MODEL, complete_json
from src.schemas import ConceptNode, DrawnState, LearnerModel, Modality, Play, PlayBeat, WorkflowStep, drawn_after, joined, movement

SCENES = Path(__file__).parent / "golden" / "scenes"
LESSONS = {
    "coding tool": ("Validating tool inputs", "An agent's tool must check its own inputs, because the model passes on whatever the user typed.",
                    "Write a tool that refuses bad input with a clear error"),
    "classic ML": ("Split before scaling", "Fitting a scaler on all rows leaks test information into training, so the test score looks better than real use.",
                   "Fit preprocessing on training rows only"),
    "attention": ("How attention works", "Each token scores every other token by query-key match, then takes a weighted mix of their values.",
                  "Explain how a word gets its meaning from other words"),
    "hard feedback": ("Giving hard feedback", "Describe the specific behaviour and its effect instead of judging the person, then look for the cause together.",
                      "Tell a colleague their work was late without making them defensive"),
}
JUDGE_SYSTEM = """\
You check a short learning game before learners see it. Score each point 0 (no), 1 (partly) or 2 (yes).
- right_is_right: in every beat the option marked right really is the best choice for this lesson.
- true: every consequence is true, or plausible as a story, and none teaches something false.
- on_lesson: the choices turn on this lesson's idea, not on something beside it.
- kept_back: a learner could not pick the right option just from wording, length or tone; the wrong
  ones are what a sensible beginner would do.
- shows_idea: the movement on the stage is the lesson's idea happening, not a decoration beside it.
- real_thing: it shows the real thing the lesson is about, made simpler (its data, code, screen, graph or
  conversation), not a stand-in from another world such as a ball on a hill or a shop.
- coherent: the beats are one story about one idea. Each starts from what the one before it changed, and
  the same thing keeps its name, look and place. 0 if a beat could be swapped for one from another lesson.
- clear: someone who has not read the lesson understands who they are and what they decide.
Be strict. Put the most serious problem in `worst`, in one sentence, or "none".
"""


class PlayScore(BaseModel):
    right_is_right: int = Field(ge=0, le=2)
    true: int = Field(ge=0, le=2)
    on_lesson: int = Field(ge=0, le=2)
    kept_back: int = Field(ge=0, le=2)
    shows_idea: int = Field(ge=0, le=2)
    real_thing: int = Field(ge=0, le=2)
    coherent: int = Field(ge=0, le=2)
    clear: int = Field(ge=0, le=2)
    worst: str


POINTS = [name for name in PlayScore.model_fields if name != "worst"]


class BlindGuess(BaseModel):
    outcomes: list[int]  # for each choice in order, the number of the end picture it caused


def picture(beat: PlayBeat, state) -> str:
    """What the learner sees at that moment, as data, without the agent's own plan, ids or colours' meaning."""
    if not isinstance(state, DrawnState):
        return json.dumps(state if isinstance(state, list) else state.model_dump())
    return drawing(drawn_after(beat.stage, state).values())


def drawing(parts) -> str:
    """Every part the page would draw, and nothing it would leave out."""
    by_id, seen = {p.id: p for p in parts}, []
    for p in by_id.values():
        if p.show < 0.2:
            continue
        if p.ends is None:
            text = f"{p.color} {p.shape} {p.label!r} at {p.x:g},{p.y:g} size {p.w:g}x{p.h:g} turned {p.turn:g}"
            text += f" through {', '.join(f'{p.x + x:g},{p.y + y:g}' for x, y in p.points)}" if p.points else ""
            text += f" repeated in {p.rows} rows of {p.cols}" if p.rows * p.cols > 1 else ""
        elif (line := joined(p, by_id)) is not None:
            (x0, y0), (x1, y1) = line
            text = f"{p.color} {p.shape} from {x0:.0f},{y0:.0f} to {x1:.0f},{y1:.0f} thickness {p.thick:g}"
        else:
            continue
        seen.append(text + (f" {p.show:.0%} solid" if p.show < 1 else "") + (f" looks {p.mood}" if p.shape == "person" else ""))
    return "; ".join(seen)


def swapped(play: Play) -> Play:
    """The same game with the wrong picture after each choice. Nobody should be able to match it."""
    trap = play.model_copy(deep=True)
    for beat in trap.beats:
        ends = [o.after for o in beat.options]
        for o, end in zip(beat.options, ends[1:] + ends[:1]):
            o.after = end
    return trap


def mixed(play: Play, other: Play) -> Play:
    """The first beat of one game followed by the last beat of another: it can't be one story."""
    return play.model_copy(update={"beats": [play.beats[0], other.beats[-1]]}, deep=True)


def blind_match(play: Play) -> tuple[int, int]:
    """(choices matched to their end picture, choices) with the explanations and right answers hidden."""
    matched = total = 0
    for i, beat in enumerate(play.beats):
        n = len(beat.options)
        shown = [(j + 1 + i) % n for j in range(n)]  # another order in each beat
        pictures = [picture(beat, beat.options[j].after) for j in shown]
        stage = (f"drawn, 100 wide and 60 high, 0,0 at the top left: {drawing(beat.stage.parts)}"
                 if beat.stage.kind == "drawn" else beat.stage.model_dump_json())
        guess = complete_json(
            "Match each choice in a small learning game to the end picture it caused. Pictures are given as data.",
            f"Situation: {beat.situation}\nStage: {stage}\n"
            + "\n".join(f"Choice {j}: {o.text}" for j, o in enumerate(beat.options)) + "\n"
            + "\n".join(f"Picture {j}: {p}" for j, p in enumerate(pictures)),
            BlindGuess, label="judge:play_blind", model=JUDGE_MODEL, max_tokens=3000).outcomes
        total += n
        matched += sum(0 <= g < n and shown[g] == j for j, g in enumerate(guess[:n]))
    return matched, total


def variety(plays: list[Play]) -> dict:
    """How many kinds of movement a set of games uses, how many games differ, and how many beats the agent drew."""
    kinds = [tuple(movement(b) for b in p.beats) for p in plays]
    beats = [k for game in kinds for k in game]
    return {"movements": len(set(beats)), "beats": len(beats), "drawn": sum(k.startswith("drawn") for k in beats),
            "different_games": len(set(kinds)), "games": len(kinds)}


def run_topic(topic: str) -> dict:
    name, about, objective = LESSONS[topic]
    concept = ConceptNode(concept_id="c", name=name, description=about, difficulty=2)
    step = WorkflowStep(step_number=1, concept_id="c", modality=Modality.READING, objective=objective,
                        pedagogy_principle="worked_example")
    started = time.perf_counter()
    with cost.meter() as meter:
        play = play_tool.write_play(step, concept, LearnerModel(user_id="eval", domain_id="eval"))
    row = {"topic": topic, "seconds": time.perf_counter() - started, "usd": meter.total_usd,
           "calls": meter.n_calls, "play": play, "score": None, "blind": None}
    if play is not None:
        row["score"] = judge(topic, play)
        row["blind"] = blind_match(play)
    return row


def judge(topic: str, play: Play) -> PlayScore:
    return judge_game(*LESSONS[topic], play)


def judge_game(name: str, about: str, objective: str, play: Play) -> PlayScore:
    return complete_json(JUDGE_SYSTEM, f"Lesson: {name}. {about}\nGoal: {objective}\n\nGame:\n{play.model_dump_json(indent=1)}",
                         PlayScore, label="judge:play", model=JUDGE_MODEL, max_tokens=4000)


def table(rows: list[dict]) -> str:
    out = ["| Topic | Game | Moves by | Blind match | Tries | Seconds | Cost | " + " | ".join(POINTS) + " | Worst problem |",
           "|---" * (8 + len(POINTS)) + "|"]
    for r in rows:
        s = r["score"]
        marks = [str(getattr(s, p)) if s else "-" for p in POINTS]
        out.append(f"| {r['topic']} | {'yes' if r['play'] else 'dropped'} | "
                   f"{'; '.join(movement(b) for b in r['play'].beats) if r['play'] else '-'} | "
                   f"{'{} of {}'.format(*r['blind']) if r['blind'] else '-'} | {r['calls']} | {r['seconds']:.1f} | "
                   f"${r['usd']:.4f} | " + " | ".join(marks) + f" | {s.worst if s else '-'} |")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=play_tool.PLAY_MODEL)
    play_tool.PLAY_MODEL = parser.parse_args().model
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(run_topic, LESSONS))
    print(f"## {date.today().isoformat()} games for any lesson: {play_tool.PLAY_MODEL}\n\n{table(rows)}\n")
    v = variety([r["play"] for r in rows if r["play"]])
    print(f"Variety: {v['movements']} different movements in {v['beats']} beats ({v['drawn']} drawn by the agent), "
          f"{v['different_games']} of {v['games']} games move differently\n")
    sample = Play.model_validate_json((SCENES / "training.json").read_text(encoding="utf-8"))
    other = Play.model_validate_json((SCENES / "feedback.json").read_text(encoding="utf-8"))
    whole, cut = (judge_game("Learning rate", "How big each change to a model's settings is.", "Choose a step size", p).coherent
                  for p in (sample, mixed(sample, other)))
    (good, total), (fooled, _) = blind_match(sample), blind_match(swapped(sample))
    print(f"Is the blind test any good? Hand-written game: {good} of {total} matched. "
          f"Same game, pictures swapped: {fooled} of {total} (should be near 0)")
    print(f"Is the coherence score any good? One story: {whole} of 2. Two games cut together: {cut} of 2 (should be 0)\n")
    for r in rows:
        if r["play"]:
            print(f"### {r['topic']}\n{r['play'].model_dump_json(indent=1)}\n")
    return 0 if all(r["play"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())

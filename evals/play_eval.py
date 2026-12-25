"""Does the agent write a good game for any topic (#242)? Four very different lessons, scored 0 to 2.

    python -m evals.play_eval [--model claude-haiku-5-5]

Code measures time, cost, whether the format held, and how many different ways the games move (variety).
A stronger model scores what code can't: is the right choice right, are the consequences true, is it this
lesson's idea. It also takes a blind test of impact: shown only the choices and the end pictures, in
another order and without the words that explain them, can it tell which choice caused which picture?
"""

from __future__ import annotations

import argparse
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from pydantic import BaseModel, Field

import src.tools.play as play_tool
from src.harness import cost
from src.llm import JUDGE_MODEL, complete_json
from src.schemas import ConceptNode, LearnerModel, Modality, Play, WorkflowStep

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
- clear: someone who has not read the lesson understands who they are and what they decide.
Be strict. Put the most serious problem in `worst`, in one sentence, or "none".
"""


class PlayScore(BaseModel):
    right_is_right: int = Field(ge=0, le=2)
    true: int = Field(ge=0, le=2)
    on_lesson: int = Field(ge=0, le=2)
    kept_back: int = Field(ge=0, le=2)
    shows_idea: int = Field(ge=0, le=2)
    clear: int = Field(ge=0, le=2)
    worst: str


POINTS = [name for name in PlayScore.model_fields if name != "worst"]


class BlindGuess(BaseModel):
    outcomes: list[int]  # for each choice in order, the number of the end picture it caused


def blind_match(play: Play) -> tuple[int, int]:
    """(choices matched to their end picture, choices) with the explanations and right answers hidden."""
    matched = total = 0
    for i, beat in enumerate(play.beats):
        n = len(beat.options)
        shown = [(j + 1 + i) % n for j in range(n)]  # another order in each beat
        pictures = [beat.options[j].after for j in shown]
        guess = complete_json(
            "Match each choice in a small learning game to the end picture it caused. Pictures are given as data.",
            f"Situation: {beat.situation}\nStage: {beat.stage.model_dump_json()}\n"
            + "\n".join(f"Choice {j}: {o.text}" for j, o in enumerate(beat.options)) + "\n"
            + "\n".join(f"Picture {j}: {p if isinstance(p, list) else p.model_dump()}" for j, p in enumerate(pictures)),
            BlindGuess, label="judge:play_blind", model=JUDGE_MODEL, max_tokens=3000).outcomes
        total += n
        matched += sum(0 <= g < n and shown[g] == j for j, g in enumerate(guess[:n]))
    return matched, total


def variety(plays: list[Play]) -> dict:
    """How many kinds of movement a set of games uses, and how many games differ from every other."""
    kinds = [tuple(b.stage.kind for b in p.beats) for p in plays]
    return {"stages": len({k for game in kinds for k in game}), "different_games": len(set(kinds)), "games": len(kinds)}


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
    name, about, objective = LESSONS[topic]
    return complete_json(JUDGE_SYSTEM, f"Lesson: {name}. {about}\nGoal: {objective}\n\nGame:\n{play.model_dump_json(indent=1)}",
                         PlayScore, label="judge:play", model=JUDGE_MODEL, max_tokens=4000)


def table(rows: list[dict]) -> str:
    out = ["| Topic | Game | Moves by | Blind match | Tries | Seconds | Cost | " + " | ".join(POINTS) + " | Worst problem |",
           "|---" * (8 + len(POINTS)) + "|"]
    for r in rows:
        s = r["score"]
        marks = [str(getattr(s, p)) if s else "-" for p in POINTS]
        out.append(f"| {r['topic']} | {'yes' if r['play'] else 'dropped'} | "
                   f"{', '.join(b.stage.kind for b in r['play'].beats) if r['play'] else '-'} | "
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
    print(f"Variety: {v['stages']} of 6 kinds of movement, {v['different_games']} of {v['games']} games move differently\n")
    for r in rows:
        if r["play"]:
            print(f"### {r['topic']}\n{r['play'].model_dump_json(indent=1)}\n")
    return 0 if all(r["play"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())

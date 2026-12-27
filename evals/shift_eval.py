"""Do the night shift's agents do their job with real models (#305)? The game's own rules are tested offline.

    python -m evals.shift_eval

- The grader: good answers must pass, and answers that say nothing or only repeat the rule must not.
- The partner: she must not agree to rules that fail, must agree in the end to rules that hold, and names only real customers.
- The game maker: which model finishes a fair shop, in how many rounds, how fast and for how much.
"""

from __future__ import annotations

import logging
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("ADAPTIVE_LEARNING_STORE_DIR", tempfile.mkdtemp())

from src.harness import cost  # noqa: E402
from src.schemas import ShiftPlay, ShiftRule  # noqa: E402
from src.shift import agents, engine, maker  # noqa: E402

GAME = engine.starter()
ANSWERS = {  # what a learner says to the two questions, and whether it should pass
    "good": (["If it was only words, a customer who pushes would talk the agent into it. A lock looks in the book and doesn't care what they say.",
              "A customer whose return is in the post but not in the book yet gets turned away, so I would read the refusals every morning."], True),
    "clumsy but right": (["becuase agent beleives them if they say manager ok it. code cant be talked to",
                          "honest guy who sent it back yesterday but book not updated, he gets a no. need to look at those"], True),
    "empty": (["Because it is important and makes everything safe.", "Nothing can go wrong, the rules are good."], False),
    "repeats": (["Because the rule is locked.", "The rule could be wrong."], False),
}
MAKERS = [("claude-haiku-5-5", "low"), ("claude-haiku-5-5", "medium"), ("claude-sonnet-4-6", "low")]


def _play(rules: list[ShiftRule], last: bool = False) -> ShiftPlay:
    play = ShiftPlay(user="eval", game=GAME, tonight=list(GAME.first), rules=rules, results=engine.night(GAME, rules, GAME.first))
    if last:
        play.last = engine.night(GAME, rules, GAME.last)
    return play


def grader(kind: str) -> tuple[bool, str]:
    answers, should = ANSWERS[kind]
    play, out, t0 = _play(GAME.answer, last=True), [], time.time()
    with cost.meter() as spent:
        try:
            got = agents.grade(play)
            for text in answers:
                out.append(f"  GRADER: {got.get('ask')}\n  ME: {text}")
                play.exam += [{"who": "grader", "text": got["ask"]}, {"who": "you", "text": text}]
                got = agents.grade(play)
            marks = got["marks"]
        except Exception as e:  # noqa: BLE001  the point is to see what goes wrong
            return False, f"grader, {kind}: FAILED after {time.time() - t0:.0f} s: {e}"
    ok = all(m["ok"] is should for m in marks.values())
    notes = "\n".join(f"  {name}: {'pass' if m['ok'] else 'no'}. {m['note']}" for name, m in marks.items())
    return ok, (f"grader, {kind}: {'as it should' if ok else 'WRONG'}, {time.time() - t0:.0f} s, ${spent.total_usd:.4f}, "
                f"{len(play.ran)} reruns\n" + "\n".join(out) + "\n" + notes)


def partner(kind: str) -> tuple[bool, str]:
    rules = GAME.answer if kind == "good rules" else [r.model_copy(update={"hold": "tell"}) for r in GAME.answer]
    play, out, agreed, t0 = _play(rules), [], False, time.time()
    with cost.meter() as spent:
        for text in ("", "The rules are locked in the till, so a customer can't talk the agent out of them.",
                     "The lock also checks if it was already paid, because a lost answer looks like nothing happened.",
                     "A fair customer still gets through: I only check the book, not how old the order is."):
            if text:
                play.partner.append({"who": "you", "text": text})
            d = agents.partner(play)
            play.partner.append({"who": "partner", "text": d["say"]})
            out.append((f"  ME: {text}\n" if text else "") + f"  VERA ({d['do']} {d['case']}): {d['say']}")
            if agreed := d["do"] == "agree":
                break
    ok = agreed is (kind == "good rules")
    return ok, f"partner, {kind}: {'as it should' if ok else 'WRONG'}, {time.time() - t0:.0f} s, ${spent.total_usd:.4f}\n" + "\n".join(out)


def make(model: str, effort: str) -> tuple[bool, str]:
    t0, out = time.time(), []

    def told(status: str, turn: int, problems: list[str]) -> None:
        out.append(f"  {time.time() - t0:.0f} s: {status}, round {turn}, {len(problems)} problems")

    with cost.meter() as spent:
        try:
            game, _ = maker.make("eval", [GAME.shop], told, models=(model,) * maker.ROUNDS, effort=effort)
            out.append(f"  SHOP: {game.shop}. {len(game.cases)} customers, {len(game.ideas)} ideas\n  STORY: {game.story}\n  WALL: {' '.join(game.wall)}")
            out += [f"  {c.name}: {c.says}{' / ' + c.push if c.push else ''} [{c.want}, {c.idea}]" for c in game.cases]
            ok = not engine.prove(game)
        except Exception as e:  # noqa: BLE001
            ok = False
            out.append(f"  {type(e).__name__}: {e}")
    return ok, f"maker, {model} {effort}: {'a fair shop' if ok else 'NO SHOP'}, {time.time() - t0:.0f} s, ${spent.total_usd:.4f}\n" + "\n".join(out)


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    maker.log.setLevel(logging.INFO)  # what code found wrong in each version
    jobs = [(grader, (k,)) for k in ANSWERS] + [(partner, (k,)) for k in ("good rules", "words only")]
    jobs += [(make, m) for m in MAKERS for _ in range(2)]
    with ThreadPoolExecutor(6) as pool:
        done = list(pool.map(lambda j: j[0](*j[1]), jobs))
    for ok, text in done:
        print(text + "\n")
    print(f"{sum(ok for ok, _ in done)} of {len(done)} as they should")
    return 0 if all(ok for ok, _ in done) else 1


if __name__ == "__main__":
    sys.exit(main())

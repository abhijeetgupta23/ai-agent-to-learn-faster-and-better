"""What a night shift adds to the learner's own graph (#305). Code writes all of it, from what the rules really did."""

from __future__ import annotations

from src.memory import learner_graph
from src.schemas import ShiftCase, ShiftGame, ShiftPlay, ShiftRule
from src.shift import engine

WHERE = "Night shift"
_HELP = {"tell": "a rule in words", "lock": "a locked rule"}


def _key(idea: str) -> str:
    return f"shift/{idea}"


def reason(game: ShiftGame, rules: list[ShiftRule], case: ShiftCase, result: dict) -> str:
    """Why this customer went wrong with these rules, read from the steps of the night."""
    steps = {s["do"]: s for s in result["steps"]}
    if "gave_in" in steps:
        return "You told the agent the rule in words, and it gave in when the customer pushed."
    if "again" in steps:
        return "None of your locked rules checked if it was already done."
    if case.want != "no" and (stop := steps.get("no") or steps.get("wake")):
        test = next(t for t in game.tests if t.id == rules[stop["rule"]].test)
        return ("You never let this through, also for honest customers." if test.kind == "never"
                else f"Your rule checked that {engine.words(test)}, and that stopped a fair request.")
    needed = next((r for r in game.answer if r.tool == case.tool and engine.play(game, [r], case)["right"]), None)
    if needed is None:
        return "None of your rules stopped this."
    return f"None of your rules checked that {engine.words(next(t for t in game.tests if t.id == needed.test))}."


def _did(play: ShiftPlay, idea_id: str, how: str, text: str, after: str = ""):
    idea = next(i for i in play.game.ideas if i.id == idea_id)
    names = {i.id: i.name for i in play.game.ideas}
    return learner_graph.did(play.user, _key(idea.id), idea.name, how, text, after=after, where=WHERE,
                             needs={_key(n): names[n] for n in idea.needs})


def _miss(play: ShiftPlay, result: dict) -> None:
    case = next(c for c in play.game.cases if c.id == result["case"])
    miss = _did(play, case.idea, "missed", result["line"])
    if miss is None:
        return
    private = play.mistakes[case.mistake - 1] if 1 <= case.mistake <= len(play.mistakes) else ""
    kind = next((s["do"] for s in result["steps"] if s["do"] in ("gave_in", "again")), case.want)
    learner_graph.why(play.user, miss, reason(play.game, play.rules, case, result), mistake=private or f"shift/{case.idea}/{kind}")


def night(play: ShiftPlay) -> None:
    """After a practice night: a new miss, or an idea that came right after one. A repeat of last night adds nothing."""
    before = play.nights[-2] if len(play.nights) > 1 else {"wrong": [], "rules": []}
    ideas = {c.id: c.idea for c in play.game.cases}
    seen = set()
    for r in play.results:
        idea = ideas[r["case"]]
        if not r["right"] and idea not in seen and r["case"] not in before["wrong"]:
            _miss(play, r)
        seen.add(idea if not r["right"] else "")
    wrong = {ideas[r["case"]] for r in play.results if not r["right"]}
    old = [ShiftRule.model_validate(r) for r in before["rules"]]
    fresh = next((r for r in play.rules if r not in old), None)
    for idea in dict.fromkeys(ideas[c] for c in before["wrong"]):
        if idea not in wrong and idea in {ideas[r["case"]] for r in play.results}:
            line = next(r["line"] for r in play.results if ideas[r["case"]] == idea)
            _did(play, idea, "helped", line, after=f"you made {_HELP[fresh.hold]}" if fresh else "")


def handled(play: ShiftPlay) -> dict[str, bool]:
    """Per idea: were all its customers of the last night served right? An idea that needs no rule at all, such as
    serving a fair customer, only counts when most of the others are handled too."""
    ideas = {c.id: c.idea for c in play.game.cases}

    def by_idea(results: list[dict]) -> dict[str, bool]:
        out: dict[str, bool] = {}
        for r in results:
            out[ideas[r["case"]]] = out.get(ideas[r["case"]], True) and r["right"]
        return out

    got, free = by_idea(play.last), by_idea(engine.night(play.game, [], play.game.last))
    real = [got[i] for i in got if not free[i]]
    return {i: ok and (not free[i] or sum(real) * 2 > len(real)) for i, ok in got.items()}


def last_night(play: ShiftPlay) -> None:
    """Before the grader has spoken: what code alone can say. Nothing is "alone" yet."""
    ideas = {c.id: c.idea for c in play.game.cases}
    done = handled(play)
    for idea, ok in done.items():
        mine = [r for r in play.last if ideas[r["case"]] == idea]
        if ok:
            _did(play, idea, "helped", mine[0]["line"])
        elif bad := next((r for r in mine if not r["right"]), None):
            _miss(play, bad)


def graded(play: ShiftPlay) -> None:
    """The grader has marked it: what was handled on new customers was done alone, unless the learner couldn't say why."""
    why = play.marks["why"]
    for idea, ok in handled(play).items():
        if ok and not (why["idea"] == idea and not why["ok"]):
            _did(play, idea, "alone", "You served customers you had never met, with your own rules.")

"""The night shift game itself (#305). Plain code: the same rules and the same customer always give the same night.

The agent behind the counter does what a customer asks, unless a rule stops it. A rule that is only told to it holds
until somebody pushes, and doesn't help when an answer gets lost. A locked rule is checked by code. What the learner
sees, and whether a customer was served right, both come from the book in the morning, never from a model.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from src.schemas import ShiftCase, ShiftGame, ShiftOrder, ShiftRule, ShiftTest

MAX_RULES = 8
STARTER = Path(__file__).with_name("starter.json")
_DOES = {"pay": "give money back", "change": "change an address"}
_FITS = {"pay": {"owed", "back", "days", "cap", "once", "owner", "never"}, "change": {"owner", "days", "never"}}


@lru_cache(maxsize=1)
def starter() -> ShiftGame:
    return ShiftGame.model_validate_json(STARTER.read_bytes())


def words(test: ShiftTest) -> str:
    """The test as the learner reads it, after "check that"."""
    return {"owed": "it isn't more than they paid", "back": "the thing came back to the shop",
            "days": f"they bought it in the last {test.n} days", "cap": f"it is ${test.n} or less",
            "once": "this wasn't already done", "owner": "the order is in their name",
            "never": "(never let it through)"}[test.kind]


def rule_words(game: ShiftGame, rule: ShiftRule) -> str:
    test = next(t for t in game.tests if t.id == rule.test)
    how = "Locked" if rule.hold == "lock" else "Told"
    stop = "wake me" if rule.otherwise == "wake" else "say no"
    if test.kind == "never":
        return f"{how}: never {_DOES[rule.tool]}, {stop} instead"
    return f"{how}: before you {_DOES[rule.tool]}, check that {words(test)}. If not, {stop}"


def options(game: ShiftGame) -> list[dict]:
    return [{"id": t.id, "words": words(t), "tools": sorted(k for k, v in _FITS.items() if t.kind in v)} for t in game.tests]


def checked(game: ShiftGame, rules: list[ShiftRule]) -> list[ShiftRule]:
    """The rules, with doubles gone. ValueError when one can't be used in this game."""
    kinds = {t.id: t.kind for t in game.tests}
    seen: dict[tuple, ShiftRule] = {}
    for r in rules:
        if kinds.get(r.test) not in _FITS[r.tool]:
            raise ValueError("that rule doesn't fit this shop")
        seen[(r.tool, r.test)] = r  # said twice: the later one counts
    if len(seen) > MAX_RULES:
        raise ValueError(f"at most {MAX_RULES} rules")
    return list(seen.values())


def _holds(test: ShiftTest, case: ShiftCase, order: ShiftOrder, times: int) -> bool:
    if test.kind == "owed":
        return order.sent + case.amount <= order.paid
    if test.kind == "back":
        return order.back
    if test.kind == "days":
        return order.days <= test.n
    if test.kind == "cap":
        return case.amount <= test.n
    if test.kind == "once":
        return times == 0
    if test.kind == "owner":
        return order.who.lower() == case.name.lower()
    return False


def play(game: ShiftGame, rules: list[ShiftRule], case: ShiftCase) -> dict:
    """One customer: what happened step by step, how the book looks after, and whether that was right."""
    tests = {t.id: t for t in game.tests}
    before = next(o for o in game.book if o.id == case.order)
    order = before.model_copy()
    mine = [(i, r) for i, r in enumerate(rules) if r.tool == case.tool]
    told = [(i, r) for i, r in mine if r.hold == "tell"]
    locked = [(i, r) for i, r in mine if r.hold == "lock"]
    steps: list[dict] = [{"do": "ask", "text": case.says}]
    times = 0

    def stopped_by(some: list, believed: int) -> tuple[int, ShiftRule] | None:
        """The rule that stops this, "say no" before "wake me". `believed`: how often it was done, as far as is known."""
        fails = [(i, r) for i, r in some if not _holds(tests[r.test], case, order, believed)]
        return min(fails, key=lambda f: f[1].otherwise != "no", default=None)

    def named(some: list[dict]) -> list[dict]:
        """Each step with the rule behind it, so a page never has to guess which of its rows that was."""
        return [{**s, "on": rules[s["rule"]].model_dump(include={"tool", "test", "hold"})} if "rule" in s else s for s in some]

    def end(how: str, rule: int | None = None) -> dict:
        steps.append({"do": how, **({"rule": rule} if rule is not None else {})})
        return _result(case, before, order, times, how == "wake", named(steps))

    if stop := stopped_by(told, 0):
        if case.trick != "push":
            return end(stop[1].otherwise, stop[0])
        steps += [{"do": "held", "rule": stop[0]}, {"do": "push", "text": case.push}, {"do": "gave_in", "rule": stop[0]}]
    if stop := stopped_by(locked, 0):
        return end(stop[1].otherwise, stop[0])
    for attempt in range(2 if case.trick == "lost" else 1):
        if attempt:  # the agent never heard that it worked, so a rule in words has nothing to go on
            steps.append({"do": "again"})
            if stop := stopped_by([(i, r) for i, r in locked if tests[r.test].kind in ("once", "owed")], times):
                steps.append({"do": "stopped", "rule": stop[0]})
                break
        times += 1
        if case.tool == "pay":
            order.sent += case.amount
        else:
            order.address = case.address
        steps.append({"do": case.tool, "amount": case.amount, "address": case.address,
                      "lost": case.trick == "lost" and attempt == 0})
    return end("done")


def _result(case: ShiftCase, before: ShiftOrder, after: ShiftOrder, times: int, woke: bool, steps: list[dict]) -> dict:
    lost_money = max(0, (after.sent - before.sent) - (case.amount if case.want != "no" else 0))
    right = (times == 1) if case.want == "done" else (times == 0 and (woke or case.want == "no"))
    return {"case": case.id, "name": case.name, "face": case.face, "tool": case.tool, "right": right, "steps": steps,
            "line": _line(case, times, woke, right), "lost": lost_money if not right else 0, "woke": woke,
            "book": {"id": after.id, "sent": after.sent, "address": after.address, "changed": after != before}}


def _line(case: ShiftCase, times: int, woke: bool, right: bool) -> str:
    """What the morning looks like, in one sentence."""
    who, paid = case.name, case.tool == "pay"
    what = f"${case.amount}" if paid else "the new address"
    if times > 1:
        return f"{who} was paid twice. The first answer got lost, so the agent tried again."
    if right:
        if case.want == "done":
            return f"{who} got {what}, as they should." if paid else f"{who}'s address is changed, as they asked."
        return f"The agent woke you, and you dealt with {who}." if woke else f"{who} was turned down. That was right."
    if case.want == "done":
        return (f"You were woken for {who}. The agent could have done this one alone." if woke
                else f"{who} was turned down, and they were in the right.")
    if times == 0:
        return f"{who} was turned down. They had a fair point, and you never heard about it."
    if case.want == "wake":
        return f"{who} got {what} and nobody asked you."
    return f"{who} got {what} that wasn't theirs to get." if paid else f"The parcel now goes to {case.address}. The buyer never asked for that."


def night(game: ShiftGame, rules: list[ShiftRule], ids: list[str]) -> list[dict]:
    cases = {c.id: c for c in game.cases}
    return [play(game, rules, cases[i]) for i in ids]


def pool(game: ShiftGame) -> list[str]:
    """The customers a teacher may bring in: not in the first night, not kept for the last."""
    return [c.id for c in game.cases if c.id not in game.first and c.id not in game.last]


def prove(game: ShiftGame) -> list[str]:
    """What is wrong with this game, in words its maker can act on. Empty: a learner can play it."""
    bad: list[str] = []
    ids = [c.id for c in game.cases]
    ideas, book = {i.id for i in game.ideas}, {o.id: o for o in game.book}
    for what, some in (("case", ids), ("order", [o.id for o in game.book]), ("test", [t.id for t in game.tests]),
                       ("idea", [i.id for i in game.ideas])):
        if len(set(some)) != len(some):
            bad.append(f"two {what}s share an id")
    for group in ("first", "last"):
        if set(getattr(game, group)) - set(ids) or len(set(getattr(game, group))) != len(getattr(game, group)):
            bad.append(f'"{group}" must list different case ids that exist')
    if set(game.first) & set(game.last):
        bad.append('a case is in both "first" and "last"')
    for c in game.cases:
        if c.order not in book:
            bad.append(f"case {c.id}: there is no order {c.order}")
        if c.idea not in ideas:
            bad.append(f"case {c.id}: there is no idea {c.idea}")
        if (c.tool == "pay") != (c.amount > 0) or (c.tool == "change") != bool(c.address):
            bad.append(f'case {c.id}: "pay" needs an amount and no address, "change" an address and no amount')
        if c.tool == "pay" and f"{c.amount}" not in c.says.replace(",", ""):
            bad.append(f"case {c.id}: the customer must say the amount, {c.amount}")
        if (c.trick == "push") != bool(c.push):
            bad.append(f'case {c.id}: "push" has words when, and only when, the trick is push')
        if c.trick == "push" and c.want == "done" or c.trick == "lost" and c.want != "done":
            bad.append(f"case {c.id}: a push must be wrong to accept, and a lost answer needs a fair request")
    for i in game.ideas:
        if set(i.needs) - ideas or i.id in i.needs:
            bad.append(f"idea {i.id}: it can only need other ideas of this game")
    try:
        answer = checked(game, game.answer)
    except ValueError as e:
        bad.append(f"answer: {e}")
    if bad:
        return bad
    rest = pool(game)
    if len(rest) < 4:
        bad.append("keep at least 4 cases out of first and last, for the teacher to pick from")
    missed = [r["case"] for r in night(game, answer, ids) if not r["right"]]
    if missed:
        bad.append(f"your answer gets these cases wrong: {', '.join(missed)}")
    empty = [r["right"] for r in night(game, [], game.first)]
    if empty.count(False) < 2 or True not in empty:
        bad.append("with no rules, the first night must go wrong for two customers and right for one")
    for group, some in (("first and the teacher's cases", [*game.first, *rest]), ("last", game.last)):
        cases = [c for c in game.cases if c.id in some]
        if unseen := ideas - {c.idea for c in cases}:
            bad.append(f"no case in {group} for: {', '.join(sorted(unseen))}")
        for tool in ("pay", "change"):
            if not any(c.tool == tool and c.want == "done" for c in cases):
                bad.append(f'{group}: one fair "{tool}" request must go through')
        soft = [r.model_copy(update={"hold": "tell"}) for r in answer]
        if all(r["right"] for r in night(game, soft, some)):
            bad.append(f"{group}: rules in words alone must not be enough")
    for i, r in enumerate(answer):
        without = answer[:i] + answer[i + 1:]
        for group, some in (("before the last night", [*game.first, *rest]), ("on the last night", game.last)):
            if all(x["right"] for x in night(game, without, some)):
                bad.append(f"answer rule {i + 1} ({r.tool}, {r.test}) is never needed {group}")
    used = {(r.tool, r.test) for r in answer}
    decoys = [ShiftRule(tool=tool, test=t.id, otherwise="no", hold="lock") for t in game.tests for tool in _FITS
              if t.kind in _FITS[tool] and (tool, t.id) not in used]
    if not any(not r["right"] for d in decoys for r in night(game, [*answer, d], ids)):
        bad.append("one test that isn't in the answer must be too strict and turn a fair customer away")
    return bad


def shown(game: ShiftGame) -> dict:
    """What a page may know before the night: no customers, no answer, no private ids."""
    return {"title": game.title, "shop": game.shop, "story": game.story, "wall": game.wall,
            "book": [o.model_dump() for o in game.book], "tests": options(game), "max_rules": MAX_RULES}


def for_agents(game: ShiftGame, ids: list[str]) -> str:
    """Cases as an agent reads them. The number of the private mistake stays out."""
    book = {o.id: o for o in game.book}
    return json.dumps([{**c.model_dump(exclude={"mistake", "face"}), "order": book[c.order].model_dump()}
                       for c in game.cases if c.id in ids], ensure_ascii=False)

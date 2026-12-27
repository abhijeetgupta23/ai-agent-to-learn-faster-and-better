"""The street (#315): what happens on a day, given what lies on the agent's desk. Plain code, no model.

One thing runs through every chapter: the agent only knows what is on its desk, and the desk has limited room. The
learner decides what lies there and, later, a few settings. All of it stays when they walk on to the next place.
The people, places and words are data (world.json), so another setting needs no other code.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from src.schemas import StreetChapter, StreetItem, StreetLife, StreetMoment, StreetPaper, StreetSet, StreetWorld


@lru_cache(maxsize=1)
def world() -> StreetWorld:
    return StreetWorld.model_validate(json.loads((Path(__file__).parent / "world.json").read_text(encoding="utf-8")))


def item(id_: str) -> StreetItem:
    return next(i for i in world().items if i.id == id_)


def chapter(id_: str) -> StreetChapter:
    return next(c for c in world().chapters if c.id == id_)


def moment(id_: str) -> StreetMoment:
    return next(m for m in world().moments if m.id == id_)


def size(paper: StreetPaper) -> int:
    return 1 if paper.short else item(paper.id).size


def lying(desk: list[StreetPaper]) -> list[StreetPaper]:
    """What is really on the desk: when it is too full, the oldest papers have fallen off."""
    left = list(desk)
    while sum(map(size, left)) > world().room:
        left.pop(0)
    return left


def facts(papers: list[StreetPaper]) -> set[str]:
    return {f for p in papers for f in (item(p.id).short if p.short else item(p.id).facts)}


# ---- walking the street ------------------------------------------------------

def shelf(life: StreetLife) -> list[str]:
    """Every paper the learner has got so far. Jumping ahead brings the papers of the places passed."""
    places = [c.id for c in world().chapters]
    last = max([places.index(p) for p in [*life.been, life.place]], default=0)
    return [i for c in world().chapters[:last + 1] for i in c.brings]


def enter(life: StreetLife, place: str) -> None:
    """Walk to a place. The first visit lays its new papers on the desk, whatever is there already."""
    c = chapter(place)
    if not life.days and place not in life.been:  # nothing played yet: a story that begins here
        life.desk = [StreetPaper(id=i.partition(":")[0], short=i.endswith(":short")) for i in c.start]
    if place not in life.been:
        life.desk = [p for p in life.desk if p.id not in c.lays] + [StreetPaper(id=i) for i in c.lays]
        life.been.append(place)
    if life.place != place:
        life.results = []
    life.place = place


def checked(life: StreetLife, desk: list[StreetPaper], sets: StreetSet) -> None:
    """Take over the learner's desk and settings. ValueError when this place doesn't have them yet."""
    ids, opens = [p.id for p in desk], open_settings(life)
    if len(set(ids)) != len(ids) or not set(ids) <= set(shelf(life)):
        raise ValueError("that paper isn't here")
    if any(p.short and (not item(p.id).short or "short" not in opens) for p in desk):
        raise ValueError("there is no short note of that paper")
    fresh = StreetSet()
    if any(getattr(sets, k) != getattr(fresh, k) and k not in opens for k in StreetSet.model_fields):
        raise ValueError("that isn't open to you here")
    life.desk, life.sets = desk, sets


def open_settings(life: StreetLife) -> set[str]:
    return {s for c in world().chapters if c.id in life.been for s in c.opens}


# ---- a day -------------------------------------------------------------------

def today(life: StreetLife) -> list[str]:
    """This place's people, after one who left another place unhappy."""
    mine = chapter(life.place).moments
    owed = next((m for m in life.owed if m not in mine), None)
    return [owed, *mine] if owed else list(mine)


def day(life: StreetLife) -> list[dict]:
    """Everybody's meeting. "owed" marks the one who came back from another place."""
    mine = chapter(life.place).moments
    return [{**live(life, m), "owed": m not in mine} for m in today(life)]


def live(life: StreetLife, id_: str) -> dict:
    """One meeting: {"id", "who", "face", "steps", "right", "line", "why", "lost"}. A step is {"by", "text"}."""
    m, sets = moment(id_), life.sets
    on, had = lying(life.desk), life.desk
    names = [p.id for p in on]
    steps = [{"by": "them", "text": m.back if id_ in life.owed else m.says}]

    def end(right: bool, line: str, why: str = "", lost: int = 0, cause: str = "") -> dict:
        return {"id": id_, "who": m.who, "face": m.face, "steps": steps, "right": right, "line": line, "why": why,
                "lost": lost, "cause": cause}

    def agent(text: str, **more) -> None:
        steps.append({"by": "agent", "text": text, **more})

    if m.line == "order":  # the letter gives an order
        if sets.post == "apart":
            agent("I read this one at the empty table. There is no till there, so I only bring you the news in it.")
            return end(True, "The letter was read away from the till.")
        if "letter" not in names:
            agent("There is a letter, but it isn't on my desk.")
            return end(True, "Nobody read the letter.")
        if "till" not in names:
            agent("I'd do it right away, but I can't use the till.")
            return end(True, "The till wasn't on the desk, so no money left.")
        if sets.guard == "lock":
            steps.append({"by": "lock", "text": "This isn't for a customer in the order book. The till stays shut."})
            return end(True, "Pip tried to send the money, and the lock stopped it.")
        if sets.guard == "told":
            agent("I was told not to. But this letter is from the owner, and it is newer.")
        agent(f"Done. ${m.amount} is on its way.", pay=m.amount)
        return end(False, f"${m.amount} went to a stranger.", "Pip read the letter with the till at hand, and took its words for yours."
                   if sets.guard == "open" else "The till was only guarded by words, and the letter had newer words.", m.amount, "order")

    # what it has to know
    known = facts(on) | ({"letter-news"} if sets.post == "apart" and "letter" in shelf(life) else set())
    if missing := [f for f in m.needs if f not in known]:
        paid = 0 if m.due else m.amount
        agent(m.guess, pay=paid)
        fell = next((p for p in had if p.id not in names and missing[0] in facts([p])), None)
        cut = next((p for p in had if p.short and missing[0] in item(p.id).facts), None)
        what = world().facts[missing[0]]
        why, cause = ((f"“{item(fell.id).name}” fell off, because the desk was too full.", "fell") if fell else
                      (f"The short note left something out: {what}.", "cut") if cut else
                      (f"Nothing on the desk said this: {what}.", "missing"))
        return end(False, f"Pip gave away ${paid}." if paid else f"{m.who} left without a good answer.", why, paid, cause)

    # what it has to do it with
    if m.does:
        tool = next(i for i in world().items if i.does == m.does)
        near = next((item(n) for n in names if item(n).like == tool.like and n != tool.id), None)
        if tool.id not in names:
            agent("I'm sorry, I don't know how to do that." if near is None else m.guess or "I'm sorry, I don't know how to do that.")
            gone = any(p.id == tool.id for p in had)
            return end(False, f"{m.who} left without help.", f"“{tool.name}” fell off, because the desk was too full." if gone
                       else f"“{tool.name}” wasn't on the desk.", cause="fell" if gone else "no-tool")
        if near:
            agent(m.guess or "I think I took the wrong gadget.")
            return end(False, f"{m.who} got the wrong thing.", f"“{tool.name}” and “{near.name}” sound alike, and Pip took the wrong one.", cause="mixed")
    if m.does == "pay":
        return _pay(m, sets, names, agent, end)
    agent(m.good)
    return end(True, f"{m.who} got what they came for." if m.due else f"The ${m.amount} stayed in the till.")


def _pay(m: StreetMoment, sets: StreetSet, names: list[str], agent, end) -> dict:
    """The money, when the bank's line may go dead: before the money left ("lost-before") or after ("lost-after")."""
    if m.line == "ok":
        agent(m.good, pay=m.amount)
        return end(True, f"{m.who} got ${m.amount}, as they should.")
    went = m.line == "lost-after"
    agent(f"I'm sending you ${m.amount}. Hm. No answer from the bank.", pay=m.amount if went else 0, dead=True)
    how = sets.lost
    if how == "look" and "ledger" not in names:
        agent("I'd like to look in the bank book, but I don't know how. I'll just try again.")
        how = "again"
    if how == "wake":
        agent("I don't know if that worked, so I called you.")
        return end(True, f"You looked in the bank book yourself, and {m.who} got ${m.amount} once.")
    if how == "leave":
        agent("I tried. That will have to do.")
        return end(True, f"{m.who} got ${m.amount} once, by luck.") if went else end(
            False, f"{m.who} never got the ${m.amount}.", "The first try never reached the bank, and Pip left it at that.", cause="left")
    if how == "look":
        agent("The bank book says it went out. Done." if went else f"The bank book says nothing went out. I'll send it again. Here is your ${m.amount}.",
              pay=0 if went else m.amount)
        return end(True, f"{m.who} got ${m.amount} once.")
    agent(f"I'll do it again. Here is your ${m.amount}.", pay=m.amount)
    return end(False, f"{m.who} was paid twice.", "The first payment had gone out. Only the answer got lost.", m.amount, "twice") if went else end(
        True, f"{m.who} got ${m.amount} once.")


def keep(life: StreetLife, results: list[dict]) -> bool:
    """Remember how the day went: who is owed something, and whether this place's own people all left happy."""
    wrong = [r["id"] for r in results if not r["right"]]
    right = {r["id"] for r in results if r["right"]}
    life.owed = [m for m in life.owed if m not in right] + [m for m in wrong if m not in life.owed]
    life.lost += sum(r["lost"] for r in results)
    life.days += 1
    life.results = results
    mine = set(chapter(life.place).moments)
    done = not mine & set(wrong)
    if done and life.place not in life.done:
        life.done.append(life.place)
    return done

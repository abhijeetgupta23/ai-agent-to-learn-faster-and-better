"""What a day on the street adds to the learner's own graph (#315). Code writes all of it."""

from __future__ import annotations

from src.memory import learner_graph
from src.schemas import StreetLife, StreetPaper, StreetSet
from src.street import engine

WHERE = "The street"
_SETS = {"lost": {"again": "try again", "leave": "leave it", "look": "look in the bank book", "wake": "call you"},
         "post": {"here": "at the desk", "apart": "at an empty table"},
         "guard": {"open": "open", "told": "guarded by words", "lock": "locked"}}
_WHAT = {"lost": "no answer from the bank means", "post": "the post is read", "guard": "the till is"}


def changed(desk: list[StreetPaper], sets: StreetSet, life: StreetLife) -> str:
    """The first thing that is different from before, in words."""
    for k in StreetSet.model_fields:
        if getattr(sets, k) != getattr(life.sets, k):
            return f"{_WHAT[k]} {_SETS[k][getattr(life.sets, k)]}"
    was, now = {p.id: p for p in desk}, {p.id: p for p in life.desk}
    for id_, p in now.items():
        if id_ not in was:
            return f"you put “{engine.item(id_).name}” on the desk"
        if p.short != was[id_].short:
            return f"you {'shortened' if p.short else 'put back all of'} “{engine.item(id_).name}”"
    gone = next((i for i in was if i not in now), None)
    return f"you took “{engine.item(gone).name}” off the desk" if gone else ""


def day(life: StreetLife, before: list[dict], change: str) -> None:
    """After a day at `life.place`. `before`: the results of the day before it, here."""
    c = engine.chapter(life.place)
    chapters = {x.id: x for x in engine.world().chapters}
    needs = {f"street/{n}": chapters[n].name for n in c.needs}
    mine = [r for r in life.results if r["id"] in c.moments]
    wrong = [r for r in mine if not r["right"]]
    old = {(r["id"], r["cause"]) for r in before if not r["right"]}

    def did(how: str, text: str, after: str = ""):
        return learner_graph.did(life.user, f"street/{c.id}", c.name, how, text, after=after, where=WHERE, needs=needs)

    if wrong:
        fresh = next((r for r in wrong if (r["id"], r["cause"]) not in old), None)
        if fresh and (miss := did("missed", fresh["line"])):
            learner_graph.why(life.user, miss, fresh["why"], mistake=f"street/{c.id}/{fresh['cause']}")
    elif not before or any(not r["right"] for r in before):  # a repeat of a good day adds nothing
        hinted = any(t["who"] == "teacher" for t in life.talk)
        did("helped" if hinted else "alone", "Everybody here left happy.", change)

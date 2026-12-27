"""Routes of the street (#315). One learner has one street, and it stays: the key is the learner, not a visit."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.agent.guard_in import screen_note
from src.harness import ExternalCallError, cost
from src.harness.cost import BudgetExceeded
from src.schemas import StreetLife, StreetPaper, StreetSet
from src.server.guards import RateLimiter, budget_exhausted_response, client_ip, daily_budget_exhausted, rate_limited_response
from src.server.session_store import SessionStore
from src.street import engine, record, teacher

walk_limiter = RateLimiter(max_per_hour=400)  # plain code
talk_limiter = RateLimiter(max_per_hour=90)  # one short model call, two when the learner writes
TEXT_MAX = 500


class Walk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=200)
    place: str = Field(default="", max_length=20)  # "" for where they were
    fresh: bool = False  # start the street again


class Day(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=200)
    place: str = Field(min_length=1, max_length=20)  # the place the page shows: another tab may have walked on
    desk: list[StreetPaper] = Field(max_length=20)
    sets: StreetSet = Field(default_factory=StreetSet)


class Talk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=200)
    text: str = Field(default="", max_length=TEXT_MAX)


def view(life: StreetLife) -> dict:
    """The street as the page may see it: nobody who is still to come, and no idea before its place is done."""
    w, opens = engine.world(), engine.open_settings(life)

    def paper(id_: str) -> dict:
        i = engine.item(id_)
        return {"id": i.id, "name": i.name, "kind": i.kind, "size": i.size, "facts": [w.facts[f] for f in i.facts],
                "short": [w.facts[f] for f in i.short] if "short" in opens else []}

    here = engine.chapter(life.place)
    return {"title": w.title, "story": w.story, "agent": w.agent, "room": w.room, "place": life.place, "chapter_story": here.story,
            "places": [{"id": c.id, "place": c.place, "title": c.title, "done": c.id in life.done, "been": c.id in life.been,
                        **({"line": c.line, "next": c.next} if c.id in life.done else {})} for c in w.chapters],
            "shelf": [paper(i) for i in engine.shelf(life)], "desk": [p.model_dump() for p in life.desk],
            "opens": sorted(opens), "sets": life.sets.model_dump(), "results": life.results, "days": life.days, "lost": life.lost,
            "back": [engine.moment(m).who for m in life.owed if m not in here.moments][:1], "talk": life.talk}


def make_router(record_failure: Callable[[BaseException], None], store: Callable[[], SessionStore],
                lock: Callable[[str], AbstractContextManager]) -> APIRouter:
    router = APIRouter()

    def key(user: str) -> str:
        return f"street:{user}"

    def load(user: str) -> StreetLife | None:
        row = store().get(key(user))
        return row["life"] if row and row.get("mode") == "street" else None

    def save(life: StreetLife) -> None:
        store().put(key(life.user), {"mode": "street", "life": life, "updated_at": datetime.now(timezone.utc).isoformat()})

    def known(user: str) -> StreetLife:
        if (life := load(user)) is None:
            raise HTTPException(status_code=404, detail="Your street isn't on the server any more. Start it again.")
        return life

    @router.post("/street/walk")
    def walk(req: Walk, request: Request):
        if not walk_limiter.check(client_ip(request)):
            return rate_limited_response()
        places = [c.id for c in engine.world().chapters]
        if req.place and req.place not in places:
            raise HTTPException(status_code=404, detail="There is no such place on the street.")
        with lock(key(req.user_id)):
            life = None if req.fresh else load(req.user_id)
            if life is None:
                life = StreetLife(user=req.user_id, place=req.place or places[0])
            goes = req.place or life.place
            if goes != life.place:
                life.talk = []
            engine.enter(life, goes)
            save(life)
        return view(life)

    @router.post("/street/day")
    def day(req: Day, request: Request):
        if not walk_limiter.check(client_ip(request)):
            return rate_limited_response()
        with lock(key(req.user_id)):
            life = known(req.user_id)
            if life.place != req.place:
                raise HTTPException(status_code=409, detail="You walked on in another tab. Load the page again.")
            desk, sets, before = life.desk, life.sets, life.results
            try:
                engine.checked(life, req.desk, req.sets)
            except ValueError as e:
                raise HTTPException(status_code=422, detail=str(e)) from None
            life.change = record.changed(desk, sets, life) if before else ""
            engine.keep(life, engine.day(life))
            record.day(life, before, life.change)
            save(life)
        return view(life)

    @router.post("/street/teacher")
    def talk(req: Talk, request: Request):
        if daily_budget_exhausted():
            return budget_exhausted_response()
        if not talk_limiter.check(client_ip(request)):
            return rate_limited_response()
        meter, text = cost.CostMeter(), req.text.strip()
        with lock(key(req.user_id)):
            life = known(req.user_id)
            if not life.results:
                raise HTTPException(status_code=409, detail="Open the shop first.")
            if text and sum(t["who"] == "you" for t in life.talk) >= teacher.TURNS:
                return {"say": "Let's see it in the shop. Change something and open again.", "by": "code", "cost_usd": 0}
            try:
                with cost.use_meter(meter):
                    if text:
                        verdict = screen_note(text, teacher.JOB)
                        if not verdict.allowed:
                            return JSONResponse(status_code=400, content={"message": verdict.reply})
                        life.talk.append({"who": "you", "text": verdict.text, "day": life.days})
                    got = teacher.speak(life)
            except BudgetExceeded:
                return budget_exhausted_response()
            except (ExternalCallError, ValueError) as e:
                record_failure(e)
                return JSONResponse(status_code=502, content={"message": "No answer this time. Your street is safe. Try again in a minute."})
            life.talk.append({"who": "teacher", "text": got["say"], "day": life.days})
            save(life)
        return {**got, "cost_usd": round(meter.total_usd, 5)}

    return router

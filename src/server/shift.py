"""The night shift's routes (#305). The night itself is plain code and answers at once; a teacher, a partner and a
grader are asked for on their own routes, so a slow or missing model never holds up the game.

The play is kept on the server. The page gets the shop, the book and what happened, never who comes next, which rules
would be right, or anything from a private map.
"""

from __future__ import annotations

import contextvars
import logging
import threading
import uuid
from contextlib import AbstractContextManager
from datetime import datetime, timezone
from typing import Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.agent.guard_in import screen_note
from src.harness import ExternalCallError, cost, events
from src.harness.cost import BudgetExceeded
from src.schemas import ShiftGame, ShiftPlay, ShiftRule
from src.server.guards import (
    PER_SESSION_USD_CAP,
    RateLimiter,
    budget_exhausted_response,
    client_ip,
    daily_budget_exhausted,
    rate_limited_response,
)
from src.server.session_store import SessionStore
from src.shift import agents, engine, maker, record

log = logging.getLogger(__name__)
play_limiter = RateLimiter(max_per_hour=300)  # plain code
talk_limiter = RateLimiter(max_per_hour=90)  # one to five short model calls each
make_limiter = RateLimiter(max_per_hour=4)  # a whole game
_making = threading.Semaphore(2)
BUSY = "No answer this time. Your rules are safe. Try again in a minute."
GONE = "This shift is not on the server any more. Start a new one."
TEXT_MAX = 700


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=200)
    made: str = Field(default="", max_length=40)  # a game the maker finished


class Open(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=40)
    rules: list[ShiftRule] = Field(max_length=20)
    last: bool = False


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=40)
    text: str = Field(default="", max_length=TEXT_MAX)
    rules: list[ShiftRule] | None = Field(default=None, max_length=20)  # as they stand on the page, for the partner


def view(play: ShiftPlay) -> dict:
    """The whole play as a page may see it."""
    names = {c.id: {"name": c.name, "face": c.face} for c in play.game.cases}
    return {"game": engine.shown(play.game), "rules": [r.model_dump() for r in play.rules], "night": len(play.nights),
            "tonight": len(play.tonight), "back": [names[i] for i in play.tonight if any(i in n["ids"] for n in play.nights)],
            "results": play.results, "partner": play.partner, "agreed": play.agreed, "last": play.last,
            "exam": play.exam, "marks": _marks(play)}


def _marks(play: ShiftPlay) -> dict | None:
    if not play.last:
        return None
    done, names = record.handled(play), {i.id: i for i in play.game.ideas}
    return {"ideas": [{"name": names[i].name, "line": names[i].line, "ok": ok} for i, ok in done.items()],
            **{k: play.marks.get(k) for k in ("why", "breaks")}, "ran": play.ran if play.marks else []}


def make_router(record_failure: Callable[[BaseException], None], store: Callable[[], SessionStore],
                lock: Callable[[str], AbstractContextManager]) -> APIRouter:
    router = APIRouter()

    def saved(session_id: str) -> tuple[ShiftPlay, float]:
        row = store().get(session_id)
        if row is None or row.get("mode") != "shift":
            raise HTTPException(status_code=404, detail=GONE)
        return row["play"], row.get("cost_usd", 0.0)

    def save(session_id: str, play: ShiftPlay, spent: float) -> None:
        store().put(session_id, {"mode": "shift", "play": play, "cost_usd": spent,
                                 "updated_at": datetime.now(timezone.utc).isoformat()})

    def still_on(play: ShiftPlay) -> None:
        """After the last night the rules are what the grader marks, so nothing changes them, not even from another tab."""
        if play.last:
            raise HTTPException(status_code=409, detail="The last night is over. Those customers aren't new any more.")

    def talk(req: Turn, request: Request, fn: Callable[[ShiftPlay, str], dict], *, needs_text: bool = False):
        """One turn with an agent: limits, the check of the learner's words, the agent, and the saved play."""
        if daily_budget_exhausted():
            return budget_exhausted_response()
        if not talk_limiter.check(client_ip(request)):
            return rate_limited_response()
        if needs_text and not req.text.strip():
            raise HTTPException(status_code=422, detail="Write something first.")
        meter = cost.CostMeter()
        with lock(req.session_id):
            play, spent = saved(req.session_id)
            if spent >= PER_SESSION_USD_CAP:
                return budget_exhausted_response()
            try:
                with cost.use_meter(meter):
                    text = req.text.strip()
                    if text:
                        verdict = screen_note(text, agents.JOB)
                        if not verdict.allowed:
                            return JSONResponse(status_code=400, content={"message": verdict.reply})
                        text = verdict.text
                    out = fn(play, text)
            except BudgetExceeded:
                return budget_exhausted_response()
            except (ExternalCallError, ValueError) as e:
                if isinstance(getattr(e, "cause", None), BudgetExceeded):
                    return budget_exhausted_response()
                record_failure(e)
                return JSONResponse(status_code=502, content={"message": BUSY})
            finally:
                if meter.total_usd:  # what a failed turn cost counts too, and its half-done play isn't kept
                    save(req.session_id, saved(req.session_id)[0], spent + meter.total_usd)
            save(req.session_id, play, spent + meter.total_usd)
        return {**out, "cost_usd": round(meter.total_usd, 5)}

    @router.post("/shift/start")
    def start(req: Start, request: Request):
        if not play_limiter.check(client_ip(request)):
            return rate_limited_response()
        game, mistakes = engine.starter(), []
        if req.made:
            job = store().get(req.made)
            if job is None or job.get("mode") != "shift_made" or job["user"] != req.user_id or not job.get("game"):
                raise HTTPException(status_code=404, detail="That shop isn't ready.")
            game, mistakes = job["game"], job["mistakes"]
        play = ShiftPlay(user=req.user_id, game=game, mistakes=mistakes, tonight=game.first)
        sid = uuid.uuid4().hex
        save(sid, play, 0.0)
        return {"session_id": sid, **view(play)}

    @router.get("/shift/play/{session_id}")
    def again(session_id: str):
        return {"session_id": session_id, **view(saved(session_id)[0])}

    @router.post("/shift/open")
    def open_shop(req: Open, request: Request):
        if not play_limiter.check(client_ip(request)):
            return rate_limited_response()
        with lock(req.session_id):
            play, spent = saved(req.session_id)
            still_on(play)
            try:
                play.rules = engine.checked(play.game, req.rules)
            except ValueError as e:
                raise HTTPException(status_code=422, detail=str(e)) from None
            if req.last:
                play.last = engine.night(play.game, play.rules, play.game.last)
                record.last_night(play)
            else:
                ids = list(play.tonight)
                play.results = engine.night(play.game, play.rules, ids)
                play.nights.append({"ids": ids, "rules": [r.model_dump() for r in play.rules],
                                    "wrong": [r["case"] for r in play.results if not r["right"]]})
                play.agreed = False  # she agreed to other rules, or to fewer nights
                record.night(play)
            save(req.session_id, play, spent)
        return {"results": play.last if req.last else play.results, **{k: v for k, v in view(play).items() if k not in ("game", "results")}}

    @router.post("/shift/teacher")
    def teacher(req: Turn, request: Request):
        def turn(play: ShiftPlay, _: str) -> dict:
            still_on(play)
            if not play.nights:
                raise HTTPException(status_code=409, detail="Open the shop first.")
            got = agents.coach(play)
            play.tonight = [*play.nights[-1]["wrong"], *got["bring"]][:6] or play.tonight
            play.coached = len(play.nights)
            return {"say": got["say"], "rule": got["rule"], "by": got["by"], "tonight": len(play.tonight), "new": len(got["bring"])}
        return talk(req.model_copy(update={"text": ""}), request, turn)

    @router.post("/shift/read")
    def read(req: Turn, request: Request):
        return talk(req, request, agents.read, needs_text=True)

    @router.post("/shift/partner")
    def partner(req: Turn, request: Request):
        def turn(play: ShiftPlay, text: str) -> dict:
            still_on(play)
            if not play.nights:
                raise HTTPException(status_code=409, detail="She wants to see a night first.")
            if req.rules is not None:
                try:
                    play.rules = engine.checked(play.game, req.rules)
                except ValueError as e:
                    raise HTTPException(status_code=422, detail=str(e)) from None
            if text:
                play.partner.append({"who": "you", "text": text})
            got = agents.partner(play)
            play.partner.append({"who": "partner", "text": got["say"]})
            play.agreed = got["do"] == "agree"
            if got["do"] == "demand":
                play.tonight = list(dict.fromkeys([got["case"], *play.tonight]))[:6]
            return {"do": got["do"], "say": got["say"], "agreed": play.agreed, "tonight": len(play.tonight)}
        return talk(req, request, turn)

    @router.post("/shift/grade")
    def grade(req: Turn, request: Request):
        def turn(play: ShiftPlay, text: str) -> dict:
            if not play.last:
                raise HTTPException(status_code=409, detail="The last night comes first.")
            if play.marks:
                return {"marks": _marks(play)}
            waiting = bool(play.exam) and play.exam[-1]["who"] == "grader"
            if waiting and not text:
                return {"ask": play.exam[-1]["text"]}
            if waiting:
                play.exam.append({"who": "you", "text": text})
            got = agents.grade(play)
            if "ask" in got:
                play.exam.append({"who": "grader", "text": got["ask"]})
                return got
            play.marks = got["marks"]
            record.graded(play)
            return {"marks": _marks(play)}
        return talk(req, request, turn)

    @router.post("/shift/make")
    def make(req: Turn, request: Request):
        """Ask the game maker for a new shop. It works on after this answers; /shift/made/<id> says how far it is."""
        if daily_budget_exhausted():
            return budget_exhausted_response()
        play, _ = saved(req.session_id)
        if not make_limiter.check(client_ip(request)):
            return rate_limited_response()
        if not _making.acquire(blocking=False):
            return JSONResponse(status_code=503, content={"message": "The game maker is busy with other shops. Try again in a few minutes."})
        job = uuid.uuid4().hex

        def put(status: str, turn: int = 0, problems: list[str] = (), game: ShiftGame | None = None, mistakes: list[str] = ()) -> None:
            store().put(job, {"mode": "shift_made", "user": play.user, "status": status, "round": turn, "problems": len(problems), "found": list(problems),
                              "game": game, "mistakes": list(mistakes), "updated_at": datetime.now(timezone.utc).isoformat()})

        def budget() -> None:
            if daily_budget_exhausted():
                raise BudgetExceeded("daily budget reached while a game was made")

        def work() -> None:
            try:
                game, mistakes = maker.make(play.user, [engine.starter().shop, play.game.shop], put, budget)
                put("ready", game=game, mistakes=mistakes)
            except Exception as e:  # noqa: BLE001  the page shows it, the panel gets the reason
                events.failure("shift_maker", "failed", e)
                log.warning("no new shop was made", exc_info=True)
                put("failed", problems=getattr(e, "found", []))
            finally:
                _making.release()

        put("writing", 1)
        ctx = contextvars.copy_context()
        threading.Thread(target=lambda: ctx.run(work), daemon=True).start()
        return {"id": job}

    @router.get("/shift/made/{job_id}")
    def made(job_id: str):
        job = store().get(job_id)
        if job is None or job.get("mode") != "shift_made":
            raise HTTPException(status_code=404, detail=GONE)
        game = job.get("game")
        return {"status": job["status"], "round": job["round"], "problems": job["problems"], "found": job.get("found", []),
                "shop": game.shop if game else ""}

    return router

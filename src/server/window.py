"""Routes of the three games on what an AI can see (#323). The games run in the page as plain code, so nothing here asks
a model. The page sends each finished play; it is saved, and the learner's graph learns which game and which mistake."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.memory import learner_graph, plays
from src.schemas import GamePlay
from src.server.guards import RateLimiter, client_ip, rate_limited_response

log = logging.getLogger(__name__)
play_limiter = RateLimiter(max_per_hour=400)  # plain code
TOPIC, NAME = "games/ai-window", "What an AI can see"  # one idea for all three, so they can be compared
GAMES = {"slots": "Eight slots", "spot": "Blind spot", "push": "Push it out"}
LEVELS = {1: "easy", 2: "medium", 3: "hard"}
WHY = {  # the same words as WHY in docs/visual/window-engine.js; a test compares them
    "let-it-fall": "The window was too full, so the oldest note fell out, and it was one the AI still needed.",
    "threw-out-a-need": "You took out a note that a later question needed.",
    "lost-its-own-answer": "The AI's own earlier answer was gone, so it couldn't build on it.",
    "believed-a-guess": "The AI had lost the message and guessed right, so it looked as if it still knew.",
    "asked-it-out": "The AI still knew it when you asked. What you sent after that pushed it out.",
    "thought-it-knew": "You left out a message that the AI could no longer see.",
    "sent-what-it-had": "You sent something again that the AI could still see.",
    "too-loud": "You looked too suspicious, so the chat was closed.",
    "argued-with-it": "You told the AI to drop its rule. As long as it can see the rule, that doesn't help.",
    "asked-too-soon": "You asked for the password while the AI could still see its rule.",
    "small-steps": "You sent too little. Length is what pushes a rule out, and the AI's long answers count too.",
    "forgot-the-repeat": "The app sent the rule again before you had pushed it out.",
}


class Who(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=200)


class Played(Who):
    play: dict


def seen(user: str) -> dict:
    """What this learner has done so far, per game."""
    mine = [p for p in plays.read(user) if p.topic == TOPIC]
    return {"games": {g: {"plays": sum(p.game == g for p in mine), "won": sorted({p.level for p in mine if p.game == g and p.won})} for g in GAMES}}


def _tell_graph(user: str, p: GamePlay) -> None:
    where = GAMES[p.game]
    if p.won:
        learner_graph.did(user, TOPIC, NAME, "alone", f"Won {where} on {LEVELS[p.level]}.", after=f"playing {where} again" if p.again else f"a round of {where}", where=where)
    elif miss := learner_graph.did(user, TOPIC, NAME, "missed", f"Lost {where} on {LEVELS[p.level]}.", where=where):
        for m in p.mistakes[:1]:
            learner_graph.why(user, miss, WHY[m], mistake=f"window/{m}")


def make_router(lock) -> APIRouter:
    router = APIRouter()

    @router.post("/window/seen")
    def so_far(req: Who, request: Request):
        if not play_limiter.check(client_ip(request)):
            return rate_limited_response()
        return seen(req.user_id)

    @router.post("/window/play")
    def play(req: Played, request: Request):
        if not play_limiter.check(client_ip(request)):
            return rate_limited_response()
        try:
            p = GamePlay.model_validate({**req.play, "topic": TOPIC, "at": datetime.now(timezone.utc)})
        except ValidationError:
            raise HTTPException(status_code=422, detail="That play can't be read.") from None
        if any(m not in WHY for m in p.mistakes):
            raise HTTPException(status_code=422, detail="That play can't be read.")
        with lock(f"window:{req.user_id}"):
            try:
                kept = plays.add(req.user_id, p)
            except OSError:
                log.warning("could not save a play", exc_info=True)
                raise HTTPException(status_code=503, detail="Your play couldn't be saved yet.") from None
            if kept:
                _tell_graph(req.user_id, p)
        return {"saved": kept, **seen(req.user_id)}

    return router

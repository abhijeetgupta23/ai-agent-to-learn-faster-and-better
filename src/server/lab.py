"""POST /lab/tutor: one tutor turn in "Train a robot".

The robots learn in the learner's browser (docs/visual/lab-engine.js), so the page sends what happened as
numbers. The tutor may answer with an experiment: a changed floor or changed rules, which the page then
really runs and sends back as a "result". Nothing is saved here: the page keeps the learner's place.
"""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from src.agent import lab_tutor
from src.harness import ExternalCallError, cost
from src.harness.cost import BudgetExceeded
from src.server.guards import (
    RateLimiter,
    budget_exhausted_response,
    client_ip,
    daily_budget_exhausted,
    rate_limited_response,
)

lab_limiter = RateLimiter(max_per_hour=120)  # own instance: a lesson has many short turns


def make_router(record_failure: Callable[[BaseException], None], busy: str) -> APIRouter:
    router = APIRouter()

    @router.post("/lab/tutor")
    def lab_turn(req: lab_tutor.LabRequest, request: Request):
        if req.room == "alone":
            raise HTTPException(status_code=409, detail="No help in this room: it is yours alone.")
        if req.kind == "ask" and not req.text.strip():
            raise HTTPException(status_code=422, detail="type a question first")
        if daily_budget_exhausted():
            return budget_exhausted_response()
        if not lab_limiter.check(client_ip(request)):
            return rate_limited_response()
        meter = cost.CostMeter()
        try:
            with cost.use_meter(meter):
                turn = lab_tutor.answer(req)
        except BudgetExceeded:
            return budget_exhausted_response()
        except (ExternalCallError, ValueError) as e:  # ValueError: not our form, even after a repair
            if isinstance(getattr(e, "cause", None), BudgetExceeded):
                return budget_exhausted_response()
            record_failure(e)
            return JSONResponse(status_code=502, content={"message": busy})
        return turn.model_dump(mode="json")

    return router

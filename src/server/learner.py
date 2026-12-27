"""The learner's own graph (#304): GET /learner/graph shows it, POST /learner/graph/answer takes "yes" or "no" to a reason.

Like the check-ins, it is opened by the id this visitor's browser made up. No model is called here.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from src.memory import learner_graph
from src.server.guards import RateLimiter, client_ip, rate_limited_response

answer_limiter = RateLimiter(max_per_hour=120)


class ReasonAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=200)
    reason_id: str = Field(min_length=1, max_length=40)
    right: bool


def view(user: str) -> dict:
    return {"ideas": [n.model_dump(mode="json") for n in learner_graph.graph(user)]}


def make_router() -> APIRouter:
    router = APIRouter()

    @router.get("/learner/graph")
    def show(user_id: str = Query(min_length=1, max_length=200)):
        return view(user_id)

    @router.post("/learner/graph/answer")
    def answer(req: ReasonAnswer, request: Request):
        if not answer_limiter.check(client_ip(request)):
            return rate_limited_response()
        if not learner_graph.answer(req.user_id, req.reason_id, req.right):
            raise HTTPException(status_code=404, detail="That line is not in your graph.")
        return view(req.user_id)

    return router

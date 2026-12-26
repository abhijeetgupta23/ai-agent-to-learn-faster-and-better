"""POST /desk/open: the learner's note goes to the AI at the cake shop, which serves a group of customers (#290).

Nothing is saved here. The page keeps the learner's notes on their own device.
"""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.agent import order_desk
from src.harness import ExternalCallError, cost
from src.harness.cost import BudgetExceeded
from src.server.guards import (
    RateLimiter,
    budget_exhausted_response,
    client_ip,
    daily_budget_exhausted,
    rate_limited_response,
)

desk_limiter = RateLimiter(max_per_hour=60)  # one opening is 1 to 18 short model calls
BUSY = "The AI didn't answer. Your note is still here. Open the shop again in a minute."


def _still_in_budget() -> None:
    if daily_budget_exhausted():
        raise BudgetExceeded("daily budget reached while the shop was open")


def make_router(record_failure: Callable[[BaseException], None]) -> APIRouter:
    router = APIRouter()

    @router.post("/desk/open")
    def open_shop(req: order_desk.DeskRequest, request: Request):
        if daily_budget_exhausted():
            return budget_exhausted_response()
        if not desk_limiter.check(client_ip(request)):
            return rate_limited_response()
        meter = cost.CostMeter()
        try:
            with cost.use_meter(meter):
                served = order_desk.open_shop(req, before_call=_still_in_budget)
        except order_desk.NoteRefused as e:
            return JSONResponse(status_code=400, content={"message": str(e)})
        except BudgetExceeded:
            return budget_exhausted_response()
        except (ExternalCallError, ValueError) as e:  # ValueError: not our form, even after a repair
            if isinstance(getattr(e, "cause", None), BudgetExceeded):
                return budget_exhausted_response()
            record_failure(e)
            return JSONResponse(status_code=502, content={"message": BUSY})
        return {**served, "cost_usd": round(meter.total_usd, 5)}

    return router

"""POST /gateway/v1/chat/completions: how a Run box calls a model without a key (#162).

The box holds only a Run token (src/server/run_tokens.py). This route checks it (fails
closed: a missing, wrong, expired or finished token is a 401 and nothing is called), then
forwards the chat to the model with the server's own key. Per Run it stops at a dollar
cap (402) and a call cap (429, which also bounds free models that cost 0). The spend
also counts toward the session and daily totals through the normal cost meter.

Placeholders, unmeasured: GATEWAY_RUN_USD_CAP 0.05, GATEWAY_RUN_MAX_CALLS 20.
"""

from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from src import llm
from src.harness import cost, events
from src.harness.timing import timed
from src.server import run_tokens
from src.server.guards import GATEWAY_PATH, budget_exhausted_response, daily_budget_exhausted

GATEWAY_RUN_USD_CAP = float(os.environ.get("GATEWAY_RUN_USD_CAP", "0.05"))
GATEWAY_RUN_MAX_CALLS = int(os.environ.get("GATEWAY_RUN_MAX_CALLS", "20"))
MAX_OUT_TOKENS = 2000
MAX_MESSAGES = 50

def allowed_models() -> list[str]:
    raw = os.environ.get("GATEWAY_MODELS", "")
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models or [llm.TEACHER_DEFAULT_MODEL]


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"type": code, "message": message}})


def _bearer(request: Request) -> str:
    h = request.headers.get("authorization", "")
    return h[7:].strip() if h.lower().startswith("bearer ") else ""


def make_router() -> APIRouter:
    router = APIRouter()

    @router.post(GATEWAY_PATH, include_in_schema=False)
    async def chat_completions(request: Request):
        ticket = run_tokens.verify(_bearer(request))
        if ticket is None:
            return _err(401, "unauthorized", "Missing, wrong or finished Run token.")
        try:
            body = await request.json()
        except Exception:
            body = None
        if not isinstance(body, dict):
            return _err(400, "bad_request", "Body must be a JSON object.")
        model = body.get("model")
        if not isinstance(model, str) or not any(
            hmac.compare_digest(model, m) for m in allowed_models()
        ):
            return _err(400, "model_not_allowed", "That model is not available here.")
        msgs = body.get("messages")
        if (
            not isinstance(msgs, list)
            or not msgs
            or len(msgs) > MAX_MESSAGES
            or not all(
                isinstance(m, dict)
                and m.get("role") in ("system", "user", "assistant")
                and isinstance(m.get("content"), str)
                for m in msgs
            )
        ):
            return _err(400, "bad_request", "messages must be a list of {role, content} strings.")
        mt = body.get("max_tokens", 1000)
        if not isinstance(mt, int) or isinstance(mt, bool) or mt < 1:
            return _err(400, "bad_request", "max_tokens must be a positive integer.")
        mt = min(mt, MAX_OUT_TOKENS)

        if daily_budget_exhausted():
            return budget_exhausted_response()
        # One call at a time per Run: the cap is checked against settled spend, so a
        # parallel burst can't start several paid calls on the same remaining budget.
        if not run_tokens.begin_call(ticket):
            if ticket.finished or not run_tokens.verify(_bearer(request)):
                return _err(401, "unauthorized", "Missing, wrong or finished Run token.")
            return _err(429, "run_busy", "One model call at a time per Run.")
        cap = GATEWAY_RUN_USD_CAP if ticket.usd_cap is None else min(GATEWAY_RUN_USD_CAP, ticket.usd_cap)
        if ticket.usd >= cap:
            run_tokens.end_call(ticket, 0.0)
            return _err(402, "run_usd_cap", "This Run reached its model spend cap.")
        if ticket.calls >= GATEWAY_RUN_MAX_CALLS:
            run_tokens.end_call(ticket, 0.0)
            return _err(429, "run_call_cap", "This Run reached its model call limit.")
        ticket.calls += 1

        meter = cost.CostMeter()
        chat = [{"role": m["role"], "content": m["content"]} for m in msgs]

        def _call() -> str:
            # Runs in a worker thread: the provider SDK and its retry sleeps block, and
            # this server has one event loop (one Uvicorn worker), so /health must not wait.
            with cost.use_meter(meter), timed("gateway", model):
                return llm.complete_messages(chat, model=model, max_tokens=mt, label="gateway")

        try:
            text = await run_in_threadpool(_call)
        except Exception as e:
            events.failure("request", "failed", e)
            return _err(502, "model_error", "The model call failed.")
        finally:
            run_tokens.end_call(ticket, meter.total_usd)
        return {
            "object": "chat.completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"cost_usd": round(meter.total_usd, 6)},
        }

    return router

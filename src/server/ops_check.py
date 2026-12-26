"""
GET /ops/llm-check: the 6-hourly uptime job's "is the model alive" check (#126).

Says "hi" to every model ID production is configured to use, plus the teacher's main
model, and asks Jev one question, all with the server's own keys; answers 200 only if
each one replied. It exists to catch an expired key,
spent credit, a retired model ID or a provider outage while the pages still load.

Gates (src/server/guards.py): its own OPS_CHECK_TOKEN in the X-Ops-Token header
(unset ⇒ 404, nothing called), then a global call limit (429). Every call goes through
src/llm.py (ping, ping_jev, ping_teacher), so it counts toward the daily spend. It still runs when the day's learner
cap is spent: each run costs well under a cent, and the limit bounds it.

A failure answers 503 with only model IDs and an error class per model: never the
key, the token or the provider's text.
"""

from __future__ import annotations

import functools

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src import llm
from src.graph import extractor
from src.harness.timing import timed
from src.server.guards import (
    OPS_CHECK_PATH,
    OPS_TOKEN_HEADER,
    OpsCheckLimiter,
    daily_budget_exhausted,
    ops_token_ok,
)


def production_model_ids() -> list[str]:
    """Every distinct model ID the app calls, read from the live settings (env-driven)."""
    ids = [llm.DEFAULT_MODEL, llm.JUDGE_MODEL, extractor.EXTRACT_MODEL]
    if llm.CHARTS_ENABLED:
        ids.append(llm.CHART_MODEL)
    return list(dict.fromkeys(ids))


def make_router() -> APIRouter:
    """A router with its own limiter, so each app instance starts with a fresh count."""
    router = APIRouter()
    limiter = OpsCheckLimiter()

    @router.get(OPS_CHECK_PATH, include_in_schema=False)
    def llm_check(request: Request):
        ok = ops_token_ok(request.headers.get(OPS_TOKEN_HEADER))
        if ok is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        if not ok:
            return JSONResponse(status_code=401, content={"error": "unauthorized"})
        if not limiter.check():
            return JSONResponse(status_code=429, content={"error": "too_many_checks"})

        checks = [(m, functools.partial(llm.ping, m)) for m in production_model_ids()]
        checks.append(("jev", lambda: llm.ping_jev() or "ok"))  # raises when down; no reply text
        checks.append((llm.teacher_model_id(), llm.ping_teacher))
        models = list(dict.fromkeys(name for name, _ in checks))
        failing: dict[str, str] = {}
        for name, check in checks:
            try:
                with timed("model_check", name):
                    reply = check()
            except Exception as exc:  # any failure is a finding; only its class leaves
                failing[name] = llm.ping_error_class(exc)
                continue
            if not reply:
                failing[name] = "empty_reply"

        cap = daily_budget_exhausted()
        if failing:
            return JSONResponse(
                status_code=503,
                content={"ok": False, "failing": failing, "checked": len(checks), "daily_cap_reached": cap},
            )
        return {"ok": True, "models": models, "daily_cap_reached": cap}

    return router

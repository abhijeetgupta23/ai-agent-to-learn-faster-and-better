"""LangChain middleware that keeps model calls under the existing spend caps (#138)."""

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage

from src.harness import cost


def _usage_dict(msg: AIMessage) -> dict:
    """Map LangChain usage_metadata onto the keys cost.usd_for reads."""
    meta = getattr(msg, "usage_metadata", None) or {}
    details = meta.get("input_token_details") or {}
    cache_read = details.get("cache_read", 0) or 0
    cache_write = details.get("cache_creation", 0) or 0
    # LangChain's input_tokens already includes cached tokens; cost.usd_for
    # expects the uncached part only, so subtract them (Codex, PR 146).
    uncached = max(0, (meta.get("input_tokens", 0) or 0) - cache_read - cache_write)
    return {
        "input_tokens": uncached,
        "output_tokens": meta.get("output_tokens", 0),
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
    }


class CostMeterMiddleware(AgentMiddleware):
    """Refuse a model call once the daily cap is reached; record tokens and dollars after it."""

    def __init__(self, cap_usd: float | None = None, model_name: str | None = None) -> None:
        super().__init__()
        self._cap_usd = cap_usd
        self._model_name = model_name

    def _cap(self) -> float:
        if self._cap_usd is not None:
            return self._cap_usd
        from src.server import guards  # late: read the live cap

        return guards.DAILY_USD_CAP

    def _name(self, request) -> str:
        if self._model_name:
            return self._model_name
        m = getattr(request, "model", None)
        return getattr(m, "model_name", None) or getattr(m, "model", None) or "unknown"

    def _record(self, request, response) -> None:
        msgs = response.result if hasattr(response, "result") else [response]
        for msg in msgs:
            if isinstance(msg, AIMessage):
                cost.record(self._name(request), _usage_dict(msg))
                return

    def wrap_model_call(self, request, handler):
        cost.check_daily_cap(self._cap())
        response = handler(request)
        self._record(request, response)
        return response

    async def awrap_model_call(self, request, handler):
        cost.check_daily_cap(self._cap())
        response = await handler(request)
        self._record(request, response)
        return response

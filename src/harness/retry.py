"""
Bounded retries for external calls (Anthropic API; any future HTTP fetch).

Why this exists: the agent's only external dependency at runtime is the
Anthropic API, and API calls fail in two distinct ways that deserve distinct
handling:

  - *Transient* failures (connect timeouts, connection resets, 429 rate limits,
    5xx server errors) usually succeed on a retry. We retry these — at most
    twice, with linear backoff (1s, then 2s). Anything more aggressive risks
    amplifying an outage; anything less leaves easy wins on the table.
  - A request that *ran out of time* is transient too but is not retried (#195):
    the caller gets the error at once, so a backup model can answer.
  - *Permanent* failures (401 bad key, 400 malformed request, schema
    validation bugs) will fail identically on every retry. Retrying these
    only adds latency and cost, so we don't.

Either way, callers never see a raw SDK exception. Exhausted or permanent
failures are wrapped in `ExternalCallError`, which carries enough structure
(label, attempts, transient flag, cause) for the agent loop to end the
session gracefully and for the server to return a meaningful status code.
"""

from __future__ import annotations

import re
import time
from typing import Callable, TypeVar

import anthropic
import httpx

R = TypeVar("R")

# Linear backoff per the failure-handling policy: first retry after 1s,
# second after 2s. Length of this tuple == max retries.
BACKOFF_SECONDS: tuple[float, ...] = (1.0, 2.0)


class ExternalCallError(Exception):
    """
    A failed external call, after retries were exhausted or judged pointless.

    Structured so the loop and server can act on it without string-parsing:
    `transient=True` means "the world was flaky" (retried, still failing);
    `transient=False` means "this request can never succeed as-is".
    """

    def __init__(self, label: str, attempts: int, transient: bool, cause: Exception):
        self.label = label
        self.attempts = attempts
        self.transient = transient
        self.cause = cause
        kind = "transient (retries exhausted)" if transient else "permanent (not retried)"
        if transient and is_timeout(cause):
            kind = "timed out (not retried)"
        super().__init__(
            f"External call '{label}' failed after {attempts} attempt(s) — "
            f"{kind}: {type(cause).__name__}: {cause}"
        )

    def to_payload(self) -> dict:
        """Shape for SSE error events / JSON responses."""
        return {
            "error": "external_call_failed",
            "label": self.label,
            "attempts": self.attempts,
            "transient": self.transient,
            "cause": f"{type(self.cause).__name__}: {self.cause}",
        }


# What the host says when it drops an answer it had already started (#274). A timeout is left out: see `is_timeout`.
_DROPPED = {"overloaded_error", "api_error", "rate_limit_error"}


def _dropped_midway(exc: anthropic.APIStatusError) -> bool:
    """The answer started with HTTP 200 and the error came inside it, so the status says nothing."""
    error = exc.body.get("error") if isinstance(exc.body, dict) else None
    return exc.status_code < 400 and isinstance(error, dict) and error.get("type") in _DROPPED


def is_transient(exc: Exception) -> bool:
    """
    Classify an exception as worth retrying.

    Transient: network-level failures, timeouts, 429 rate limits, 5xx server
    errors. Permanent: everything else — notably 4xx client errors (bad key,
    bad request) and local bugs (ValueError, ValidationError), which would
    fail identically on retry.
    """
    # Anthropic SDK: connection errors (including timeouts) have no status.
    if isinstance(exc, anthropic.APIConnectionError):
        return True
    # Status-bearing SDK errors: retry rate limits and server-side failures.
    if isinstance(exc, anthropic.APIStatusError):
        return exc.status_code == 429 or exc.status_code >= 500 or _dropped_midway(exc)
    # Raw httpx (future URL fetches go through this same wrapper).
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code == 429 or code >= 500
    # Stdlib networking.
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    # OpenAI-compatible SDK (DeepSeek experiments) — optional dependency, so
    # classify only when it's importable.
    try:
        import openai
    except ImportError:
        return False
    if isinstance(exc, openai.APIConnectionError):
        return True
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code == 429 or exc.status_code >= 500
    return False


def is_timeout(exc: BaseException) -> bool:
    """True when a request ran out of time. A connect timeout is not counted."""
    if isinstance(exc, (httpx.ReadTimeout, anthropic.APITimeoutError, TimeoutError)):
        return True
    try:
        import openai
    except ImportError:
        return False
    return isinstance(exc, openai.APITimeoutError)


_HOST_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._/()-]{0,39}")


def _metadata(exc: BaseException) -> dict:
    """What OpenRouter adds when the company hosting the model refused: `provider_name`, `raw`."""
    body = getattr(exc, "body", None)
    found = body.get("metadata") if isinstance(body, dict) else None
    return found if isinstance(found, dict) else {}


def refusal(exc: BaseException) -> dict:
    """`{"http_status", "refused_by"}` of the HTTP answer under `exc`, or {} when there was none (#215).

    `refused_by` is the model's host when OpenRouter names one, else the address we called.
    Neither value can hold a message, so both may go to a trace.
    """
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        # Read by shape: each SDK may bring its own HTTP package, so its response has its own class.
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        address = getattr(getattr(getattr(response, "request", None), "url", None), "host", None)
        if isinstance(status, int) and isinstance(address, str):
            name = _metadata(exc).get("provider_name")
            named = isinstance(name, str) and _HOST_NAME.fullmatch(name)
            return {"http_status": status, "refused_by": name if named else address}
        exc = getattr(exc, "cause", None) or exc.__cause__
    return {}


_ACCOUNTS = {"api.anthropic.com": "Claude", "openrouter.ai": "OpenRouter", "api.deepseek.com": "DeepSeek"}


def out_of_credit(exc: BaseException) -> str:
    """The account whose credit is spent ("Claude", "OpenRouter" or "DeepSeek"), or "" for any other error (#288).

    Anthropic answers a spent balance with a 400, the others with a 402.
    """
    response = getattr(exc, "response", None)
    host = getattr(getattr(getattr(response, "request", None), "url", None), "host", None)
    status = getattr(response, "status_code", None)
    spent = status == 402 or (status == 400 and "credit balance is too low" in str(exc).lower())
    return _ACCOUNTS.get(host, "") if spent else ""


def host_message(exc: BaseException) -> str:
    """The host's own words about a refusal, or "". Never for a trace: it can hold any text."""
    raw = _metadata(exc).get("raw")
    return raw if isinstance(raw, str) else ""


def call_with_retries(
    fn: Callable[[], R],
    *,
    label: str,
    backoff: tuple[float, ...] = BACKOFF_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> R:
    """
    Call `fn`, retrying transient failures per the backoff schedule.

    `label` names the call for the structured error (e.g. "llm:plan").
    `sleep` is injectable so tests don't actually wait.

    Raises ExternalCallError — never a raw SDK/network exception.
    """
    attempts = 0
    while True:
        attempts += 1
        try:
            return fn()
        except ExternalCallError:
            raise  # already wrapped by a nested call; don't double-wrap
        except Exception as exc:
            if is_timeout(exc):  # waiting again on a slow model holds the turn; the caller moves on
                raise ExternalCallError(label, attempts, transient=True, cause=exc) from exc
            if not is_transient(exc):
                raise ExternalCallError(label, attempts, transient=False, cause=exc) from exc
            retry_index = attempts - 1  # 0 after first failure
            if retry_index >= len(backoff):
                raise ExternalCallError(label, attempts, transient=True, cause=exc) from exc
            sleep(backoff[retry_index])

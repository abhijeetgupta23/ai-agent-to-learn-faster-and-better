"""
Thin wrapper around the Anthropic SDK.

Centralizes:
  - model selection (so swapping models is one edit)
  - adaptive thinking with summarized display, so the model's reasoning is
    visible — this is what turns each decision from a verdict into something
    you can audit (see src/trace.py)
  - JSON-mode helper for tool-output parsing into Pydantic models
  - recording every call into the active Tracer when one is set
"""

from __future__ import annotations

import contextvars
import json
import os
import re
import time
from contextlib import contextmanager
from typing import Callable, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

from src.harness import cost, tracing
from src.harness.retry import call_with_retries
from src.trace import LLMCall, get_active_tracer

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = os.environ.get("ADAPTIVE_LEARNING_MODEL", "claude-sonnet-4-6")

# Eval judges stay pinned to a strong Claude model regardless of which model
# the system under test runs on — otherwise a provider experiment (e.g.
# ADAPTIVE_LEARNING_MODEL=deepseek-reasoner) would also swap the graders and
# make scores incomparable across runs.
JUDGE_MODEL = os.environ.get("ADAPTIVE_LEARNING_JUDGE_MODEL", "claude-sonnet-4-6")

# Adaptive thinking with summarized display: the model decides how much to
# think, and we get a readable summary of that reasoning back. This is the
# single switch that makes the agent's "why" observable. Set
# ADAPTIVE_LEARNING_THINKING=off to disable (faster/cheaper, opaque).
THINKING_ENABLED = os.environ.get("ADAPTIVE_LEARNING_THINKING", "on").lower() != "off"
_THINKING = {"type": "adaptive", "display": "summarized"} if THINKING_ENABLED else {"type": "disabled"}


# When set, streaming deltas are forwarded here as they arrive, so a caller
# (e.g. the SSE endpoint) can surface live progress instead of waiting for the
# call to complete. The callback receives (kind, delta) where kind is
# "thinking" (summarized reasoning prose) or "text" (the model writing its
# answer — useful as a progress signal while JSON output is generated).
# Contextvar so concurrent requests don't see each other's stream.
_thinking_sink: contextvars.ContextVar[Callable[[str, str], None] | None] = contextvars.ContextVar(
    "thinking_sink", default=None
)


# Set only inside ping(): thinking off, and a reply cut at the token cap is fine.
_ping_mode: contextvars.ContextVar[bool] = contextvars.ContextVar("ping_mode", default=False)


@contextmanager
def thinking_sink(callback: Callable[[str, str], None] | None):
    """Forward (kind, delta) streaming deltas from LLM calls in this context to `callback`; None forwards nothing."""
    token = _thinking_sink.set(callback)
    try:
        yield
    finally:
        _thinking_sink.reset(token)


_client: anthropic.Anthropic | None = None


class ConfigError(Exception):
    """Missing key or unknown setting for the teacher's chat model."""


TEACHER_DEFAULT_PROVIDER = "openrouter"
TEACHER_DEFAULT_MODEL = "z-ai/glm-5.3:free"
# Default model per provider, used when ADAPTIVE_LEARNING_TEACHER_MODEL is unset.
TEACHER_DEFAULT_MODELS = {"openrouter": TEACHER_DEFAULT_MODEL, "anthropic": DEFAULT_MODEL}
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# Seconds one request to a teacher or judge model may wait. A placeholder until an eval sets it (PARKED P-18).
TEACHER_TIMEOUT_SECONDS = 20


def teacher_chat_model(provider: str | None = None, model: str | None = None):
    """Build the teacher's LangChain chat model from args or env (#138).

    Langchain packages are imported here so other importers of this module
    don't pay for them. A missing key raises ConfigError before any call.
    SDK retries are off: call_with_retries is the only retry layer (#195).
    """
    provider = (
        provider or os.environ.get("ADAPTIVE_LEARNING_TEACHER_PROVIDER") or TEACHER_DEFAULT_PROVIDER
    ).lower()
    model = (
        model
        or os.environ.get("ADAPTIVE_LEARNING_TEACHER_MODEL")
        or TEACHER_DEFAULT_MODELS.get(provider, TEACHER_DEFAULT_MODEL)
    )
    if provider == "openrouter":
        key = os.environ.get("OPENROUTER_API_KEY")
        if not key:
            raise ConfigError("OPENROUTER_API_KEY is not set")
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=model, base_url=OPENROUTER_BASE_URL, api_key=key,
                          timeout=TEACHER_TIMEOUT_SECONDS, max_retries=0)
    if provider == "anthropic":
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise ConfigError("ANTHROPIC_API_KEY is not set")
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=model, api_key=key,
                             timeout=TEACHER_TIMEOUT_SECONDS, max_retries=0)
    raise ConfigError(f"Unknown teacher provider {provider!r}; use 'openrouter' or 'anthropic'")


def get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def _generate(*, model: str, max_tokens: int, system: str, user: str, effort: str | None = None) -> tuple[str, str, dict]:
    """
    One LLM round-trip, streamed; provider chosen by model name. Streaming
    (vs create) avoids HTTP timeouts on long generations and lets us forward
    thinking deltas to the active sink the moment they arrive.

    Returns (text, summarized_thinking, usage_dict) — provider-normalized.
    """
    if model.startswith("deepseek"):
        return _generate_deepseek(model=model, max_tokens=max_tokens, system=system, user=user)
    return _generate_anthropic(model=model, max_tokens=max_tokens, system=system, user=user, effort=effort)


def _generate_anthropic(*, model: str, max_tokens: int, system: str, user: str, effort: str | None = None) -> tuple[str, str, dict]:
    sink = _thinking_sink.get()
    # Cache the system block: it's constant across every call with this label
    # (e.g. all six diagnose calls share one system prompt), so from the second
    # call inside the 5-min window onward the prefix is a cache read at 0.10x.
    # Below the model's min cacheable length the breakpoint is simply ignored.
    system_blocks = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    with get_client().messages.stream(
        model=model,
        max_tokens=max_tokens,
        thinking={"type": "disabled"} if _ping_mode.get() else _THINKING,
        **({"output_config": {"effort": effort}} if effort else {}),
        system=system_blocks,
        messages=[{"role": "user", "content": user}],
    ) as stream:
        for event in stream:
            if sink is None or event.type != "content_block_delta":
                continue
            if event.delta.type == "thinking_delta" and event.delta.thinking:
                sink("thinking", event.delta.thinking)
            elif event.delta.type == "text_delta" and event.delta.text:
                sink("text", event.delta.text)
        response = stream.get_final_message()
    if response.stop_reason == "max_tokens" and not _ping_mode.get():
        cost.record(model, _usage_dict(response))  # paid for, though nobody gets an answer: the budgets must see it
        raise ValueError(
            f"LLM output truncated at max_tokens={max_tokens} (model={model}). "
            "Note adaptive-thinking tokens count toward the cap — raise "
            "max_tokens for this call."
        )
    text, thinking = _split_blocks(response)
    return text, thinking, _usage_dict(response)


# --- DeepSeek experiment (OpenAI-compatible API) -----------------------------
# Opt in by setting ADAPTIVE_LEARNING_MODEL=deepseek-chat or deepseek-reasoner
# plus DEEPSEEK_API_KEY. deepseek-reasoner streams its chain of thought as
# `reasoning_content` deltas, which map straight onto the thinking sink.

DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")

_deepseek_client = None


def get_deepseek_client():
    global _deepseek_client
    if _deepseek_client is None:
        from openai import OpenAI  # lazy: optional dependency, experiments only

        _deepseek_client = OpenAI(
            api_key=os.environ["DEEPSEEK_API_KEY"], base_url=DEEPSEEK_BASE_URL
        )
    return _deepseek_client


def _generate_deepseek(*, model: str, max_tokens: int, system: str, user: str) -> tuple[str, str, dict]:
    sink = _thinking_sink.get()
    # DeepSeek caps output tokens per model (chat: 8K, reasoner: 64K); requests
    # above the cap are rejected outright, so clamp rather than fail.
    max_tokens = min(max_tokens, 8192 if model == "deepseek-chat" else 65536)
    stream = get_deepseek_client().chat.completions.create(
        model=model,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        stream=True,
        stream_options={"include_usage": True},
    )
    text_parts: list[str] = []
    thinking_parts: list[str] = []
    usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}
    finish_reason = None
    for chunk in stream:
        if chunk.choices:
            if chunk.choices[0].finish_reason:
                finish_reason = chunk.choices[0].finish_reason
            delta = chunk.choices[0].delta
            reasoning = getattr(delta, "reasoning_content", None)
            if reasoning:
                thinking_parts.append(reasoning)
                if sink is not None:
                    sink("thinking", reasoning)
            if delta.content:
                text_parts.append(delta.content)
                if sink is not None:
                    sink("text", delta.content)
        if chunk.usage:
            details = getattr(chunk.usage, "prompt_tokens_details", None)
            usage = {
                "input_tokens": chunk.usage.prompt_tokens,
                "output_tokens": chunk.usage.completion_tokens,
                "cache_read_input_tokens": getattr(details, "cached_tokens", 0) or 0,
            }
    if finish_reason == "length" and not _ping_mode.get():
        raise ValueError(
            f"LLM output truncated at max_tokens={max_tokens} (model={model}). "
            "Raise max_tokens for this call."
        )
    return "".join(text_parts), "".join(thinking_parts), usage


def _extract_json(text: str) -> str:
    """Pull JSON from a response that may have markdown fences or stray prose."""
    fence = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", text, re.DOTALL)
    if fence:
        return fence.group(1)
    obj = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
    if obj:
        return obj.group(1)
    return text


def _mended(text: str) -> str:
    """The same JSON with a lost or spare bracket put right, or `text` as it was when that can't be done.

    A small model writing deeply nested JSON sometimes drops one "]" or "}", and does it again when asked to
    repair it. The parser says where it got lost, so only the few edits that could explain that place are tried.
    The caller still checks the result against its schema.
    """
    tries, seen = [(text, 0)], {text}
    while tries and len(seen) < 200:
        now, edits = tries.pop(0)
        try:
            json.loads(now)
            return now
        except json.JSONDecodeError as e:
            at = e.pos
        if edits == 3:
            continue
        # Lost right after a comma, or at a ":" inside a list: the bracket belongs before that comma.
        # (Python versions name this place differently, so it is worked out here.)
        after_comma = now[:at].rstrip().endswith(",")
        comma = now.rfind(",", 0, at) if after_comma or now[at:at + 1] == ":" else -1
        cuts = [now[:p] + b + now[p:] for p in ([comma] if comma >= 0 else [at]) for b in "]}"]
        if now[at:at + 1] and now[at] in "]}":
            cuts.append(now[:at] + now[at + 1:])
        for c in cuts:
            if c not in seen:
                seen.add(c)
                tries.append((c, edits + 1))
    return text


def _split_blocks(response) -> tuple[str, str]:
    """Return (text, summarized_thinking) from a response's content blocks."""
    text = "".join(b.text for b in response.content if b.type == "text")
    thinking = "".join(
        getattr(b, "thinking", "") for b in response.content if b.type == "thinking"
    )
    return text, thinking


def _usage_dict(response) -> dict:
    u = response.usage
    return {
        "input_tokens": getattr(u, "input_tokens", 0),
        "output_tokens": getattr(u, "output_tokens", 0),
        "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
        "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0,
    }


def _traced(label: str, system: str, user: str, *, model: str, max_tokens: int, effort: str | None = None) -> tuple[str, str, dict]:
    """`_generate` with retries, inside a span; inside an agent loop LangSmith gets the text too."""
    with tracing.span(label, agent=tracing.in_agent(), model=model) as span:
        span.content(prompt=tracing.transcript([("system", system), ("user", user)]))
        text, thinking, usage = call_with_retries(
            lambda: _generate(model=model, max_tokens=max_tokens, system=system, user=user, **({"effort": effort} if effort else {})),
            label=f"llm:{label}",
        )
        span.content(reply=text)
        span.usage(model, usage)
        span.set(outcome="ok")
        return text, thinking, usage


def complete_json(
    system: str,
    user: str,
    schema: type[T],
    *,
    label: str = "llm_call",
    model: str = DEFAULT_MODEL,
    max_tokens: int = 8000,
    effort: str | None = None,
) -> T:
    """
    Ask Claude for JSON conforming to a Pydantic schema.

    One repair round: if the output fails schema validation (e.g. an unescaped
    quote inside a JSON string — it happens), the model is shown its own
    output plus the validation error and asked to emit the corrected JSON.
    Fails fast only after that.

    `label` identifies which decision this call drives (e.g. "diagnose",
    "plan") and shows up in the trace. `effort` ("low" to "max") sets how much a Claude model thinks;
    None leaves the model's own default.
    """
    schema_json = json.dumps(schema.model_json_schema(), indent=2)
    system_full = (
        f"{system}\n\n"
        f"Respond with valid JSON only, conforming to this schema:\n{schema_json}\n\n"
        "Do not include any prose, markdown fences, or commentary outside the JSON."
    )

    attempt_user = user
    error: Exception | None = None
    for attempt in ("", ":repair"):
        t0 = time.perf_counter()
        # Retries transient API failures (timeout/429/5xx) twice with linear
        # backoff; wraps permanent ones in ExternalCallError. See src/harness/retry.py.
        text, thinking, usage = _traced(
            f"{label}{attempt}", system_full, attempt_user, model=model, max_tokens=max_tokens, **({"effort": effort} if effort else {}))
        elapsed_ms = (time.perf_counter() - t0) * 1000
        cost.record(model, usage)  # feeds per-session + daily budget caps

        parsed: T | None = None
        error = None
        try:
            parsed = schema.model_validate_json(_mended(_extract_json(text)))
        except ValidationError as e:
            error = e

        tracer = get_active_tracer()
        if tracer is not None:
            tracer.record(
                LLMCall(
                    label=label + attempt,
                    system=system_full,
                    user=attempt_user,
                    thinking=thinking,
                    response_text=text,
                    parsed=(parsed.model_dump(mode="json") if parsed is not None else None),
                    elapsed_ms=elapsed_ms,
                    usage=usage,
                )
            )

        if error is None:
            return parsed
        attempt_user = (
            f"{user}\n\nYour previous response was not valid JSON for the schema. "
            f"Validation error:\n{error}\n\nPrevious response:\n{text}\n\n"
            "Emit the corrected JSON only — fix the error without changing the content."
        )

    # Names the fields and never what was written: this message can reach the learner, and the prompt may hold
    # private notes the output copied. The full text is in the trace.
    fields = [e["loc"][0] if e["loc"] and e["loc"][0] in schema.model_fields else "the whole answer" for e in error.errors()[:5]]
    wrong = "; ".join(f"{field}: {e['type']}" for field, e in zip(fields, error.errors()))
    raise ValueError(
        f"LLM output failed schema validation for {schema.__name__} (label={label}) after a repair attempt: {wrong}"
    ) from error


# --- liveness ping (the 6-hourly uptime check, src/server/ops_check.py) ------

PING_MAX_TOKENS = 4


def ping(model: str) -> str:
    """
    Say "hi" to `model` with the production key: thinking off, output capped at a
    few tokens, a reply cut at the cap counts. Recorded in the daily spend like any
    other call. Returns the reply text (empty means the model gave nothing back).
    Raises ExternalCallError on failure; classify it with ping_error_class().
    """
    token = _ping_mode.set(True)
    try:
        text, _thinking, usage = call_with_retries(
            lambda: _generate(
                model=model, max_tokens=PING_MAX_TOKENS,
                system="Reply with one word.", user="hi",
            ),
            label="llm:ping",
        )
    finally:
        _ping_mode.reset(token)
    cost.record(model, usage)
    return text.strip()


TEACHER_PING_MAX_TOKENS = 256  # not PING_MAX_TOKENS: a reasoning model spends a few tokens before any text


def ping_jev() -> None:
    """Ask Jev one tiny question; raises JevError on failure."""
    from src.schemas import MethodQuestion

    ask_jev("print('hi')", [MethodQuestion(
        id="ping", question="Does this code print something?", wrong_answer="no",
        yes_means="it prints", no_means="it prints nothing")])


def teacher_model_id() -> str:
    """The model id the teacher uses first."""
    provider = (os.environ.get("ADAPTIVE_LEARNING_TEACHER_PROVIDER") or TEACHER_DEFAULT_PROVIDER).lower()
    return (os.environ.get("ADAPTIVE_LEARNING_TEACHER_MODEL")
            or TEACHER_DEFAULT_MODELS.get(provider, TEACHER_DEFAULT_MODEL))


def ping_teacher() -> str:
    """Say "hi" to the teacher's main model (never the backup), built as the teacher builds it.
    Recorded in the daily spend. Returns the reply text; raises on failure."""
    model = teacher_chat_model().bind(max_tokens=TEACHER_PING_MAX_TOKENS)
    reply = call_with_retries(lambda: model.invoke("Reply with one word: hi"), label="llm:ping_teacher")
    meta = getattr(reply, "usage_metadata", None) or {}
    cost.record(teacher_model_id(), {"input_tokens": meta.get("input_tokens", 0),
                                     "output_tokens": meta.get("output_tokens", 0)})
    content = reply.content
    if isinstance(content, list):
        content = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return content.strip()


def ping_error_class(exc: Exception) -> str:
    """
    A safe label for why a ping failed. Never the provider's text, which can echo
    request details: only the exception type and HTTP status are read.
    """
    cause = getattr(exc, "cause", exc)
    if isinstance(cause, JevError):
        # With no key at all, whatever Jev raised is that. Otherwise label the SDK error underneath.
        if not any(os.environ.get(k, "").strip() for k in ("TYPESAFE_API_KEY", "OPENROUTER_API_KEY")):
            return "missing_key"
        cause = cause.__cause__ or cause
    if isinstance(cause, ConfigError):
        return "missing_key"
    status = getattr(cause, "status_code", None)
    if isinstance(cause, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)) or status in (401, 403):
        return "auth"
    if status == 402 or type(cause).__name__ in ("InsufficientBalanceError",):
        return "credit"
    if isinstance(cause, anthropic.NotFoundError) or status == 404:
        return "model_not_found"
    if isinstance(cause, anthropic.RateLimitError) or status == 429:
        return "rate_limited"
    if isinstance(cause, (anthropic.APIConnectionError, anthropic.APITimeoutError)) or (status or 0) >= 500:
        return "outage"
    if status == 400:
        # Anthropic answers a spent balance with a 400; the text is read only to pick
        # the label, and never returned.
        return "credit" if "credit" in str(cause).lower() else "bad_request"
    return "unknown_error"


def complete_text(
    system: str,
    user: str,
    *,
    label: str = "llm_call",
    model: str = DEFAULT_MODEL,
    max_tokens: int = 4000,
) -> str:
    t0 = time.perf_counter()
    text, thinking, usage = _traced(label, system, user, model=model, max_tokens=max_tokens)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    cost.record(model, usage)  # feeds per-session + daily budget caps

    tracer = get_active_tracer()
    if tracer is not None:
        tracer.record(
            LLMCall(
                label=label,
                system=system,
                user=user,
                thinking=thinking,
                response_text=text,
                parsed=None,
                elapsed_ms=elapsed_ms,
                usage=usage,
            )
        )
    return text


_openrouter_client = None


def _generate_messages(*, model: str, max_tokens: int, messages: list[dict]) -> tuple[str, dict]:
    """One non-streamed round-trip for a chat-messages list; provider chosen by model name.

    Names with a "/" (e.g. "z-ai/glm-5.3:free", "deepseek/deepseek-r1") go to OpenRouter,
    then bare "deepseek*" names to DeepSeek, anything else to Anthropic. Returns (text, usage_dict).
    """
    global _openrouter_client
    if model.startswith("deepseek") or "/" in model:
        if "/" not in model:
            client = get_deepseek_client()
        else:
            key = os.environ.get("OPENROUTER_API_KEY")
            if not key:
                raise ConfigError("OPENROUTER_API_KEY is not set")
            if _openrouter_client is None:
                from openai import OpenAI

                _openrouter_client = OpenAI(api_key=key, base_url=OPENROUTER_BASE_URL)
            client = _openrouter_client
        resp = client.chat.completions.create(model=model, max_tokens=max_tokens, messages=messages)
        u = resp.usage
        usage = {
            "input_tokens": getattr(u, "prompt_tokens", 0) or 0,
            "output_tokens": getattr(u, "completion_tokens", 0) or 0,
        }
        return resp.choices[0].message.content or "", usage
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    chat = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]
    kwargs = {"system": system} if system else {}
    resp = get_client().messages.create(model=model, max_tokens=max_tokens, messages=chat, **kwargs)
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return text, _usage_dict(resp)


def complete_messages(
    messages: list[dict], *, model: str, max_tokens: int = 1000, label: str = "gateway"
) -> str:
    """Chat-messages in, text out; cost goes to the active meters and the daily total."""
    text, usage = call_with_retries(
        lambda: _generate_messages(model=model, max_tokens=max_tokens, messages=messages),
        label=f"llm:{label}",
    )
    cost.record(model, usage)
    return text


# ---------------------------------------------------------------------------
# Charts via Anthropic code execution (model-written code): the model WRITES matplotlib
# code and runs it in Anthropic's hosted sandbox; we retrieve the rendered PNG.
# No code executes on our infrastructure — the sandbox is Anthropic's.
# ---------------------------------------------------------------------------

CHARTS_ENABLED = os.environ.get("ADAPTIVE_LEARNING_CHARTS", "on").lower() != "off"
# Pinned to Sonnet independent of the pedagogy model: chart-writing is a
# code-gen task Sonnet does reliably (it completes the write→run→export tool
# dance), whereas Opus 4.8 tends to narrate and end its turn before the
# sandbox exports the figure. Also cheaper.
CHART_MODEL = os.environ.get("ADAPTIVE_LEARNING_CHART_MODEL", "claude-sonnet-4-6")
_CODE_EXEC_TOOL = {"type": "code_execution_20260120", "name": "code_execution"}


def _find_file_ids(obj) -> list[str]:
    """Collect every file_id anywhere in a model_dump'd response (dict/list tree)."""
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "file_id" and isinstance(v, str):
                found.append(v)
            else:
                found.extend(_find_file_ids(v))
    elif isinstance(obj, list):
        for v in obj:
            found.extend(_find_file_ids(v))
    return found


def generate_chart_png(instruction: str, *, max_tokens: int = 4096) -> bytes | None:
    """
    Ask Claude to write+run matplotlib in its sandbox and return the PNG bytes,
    or None if no chart was produced (model declined, or anything went wrong —
    a missing chart must never break a lesson). Cost is metered like any call.
    """
    if not CHARTS_ENABLED:
        return None
    client = get_client()
    file_ids: list[str] = []
    # The model occasionally ends its turn after one bash step, before the
    # sandbox exports the saved figure as a downloadable file. Retry until a
    # file appears (or we give up — a missing chart never breaks a lesson).
    nudge = (
        "\n\nAfter saving the figure, run a SECOND bash command "
        "`ls -la /tmp/chart.png` so the sandbox captures and exports the file."
    )
    for attempt in range(3):
        try:
            with tracing.span("chart", agent=tracing.in_agent(), model=CHART_MODEL) as span:
                span.content(prompt=instruction + nudge)
                response = client.messages.create(
                    model=CHART_MODEL,
                    max_tokens=max_tokens,
                    tools=[_CODE_EXEC_TOOL],
                    tool_choice={"type": "any"},  # force code execution, don't let it narrate
                    messages=[{"role": "user", "content": instruction + nudge}],
                    extra_headers={"anthropic-beta": "files-api-2025-04-14"},
                )
                span.set(outcome="ok")
                span.usage(CHART_MODEL, _usage_dict(response))
        except Exception:
            continue
        cost.record(CHART_MODEL, _usage_dict(response))
        file_ids = _find_file_ids(response.model_dump(warnings=False))
        if file_ids:
            break

    for file_id in file_ids:
        try:
            meta = client.beta.files.retrieve_metadata(file_id)
            mime = getattr(meta, "mime_type", "") or ""
            if mime and "image" not in mime:
                continue
            downloaded = client.beta.files.download(file_id)
            if hasattr(downloaded, "read"):
                return downloaded.read()
            import tempfile

            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                tmp = tf.name
            downloaded.write_to_file(tmp)
            with open(tmp, "rb") as f:
                return f.read()
        except Exception:
            continue
    return None


# --- Jev: calibrated yes/no answers about a learner's code (issue #101) ---
JEV_MODEL = "jev-latest"
# OpenRouter serves Jev too; the SDK appends /v1/systemone to the base URL.
JEV_OPENROUTER_BASE_URL = "https://openrouter.ai/api"
JEV_OPENROUTER_MODEL = "~typesafe/jev-latest"


class JevError(Exception):
    """Any failure talking to Jev (missing key, network, timeout, bad response)."""


def jev_client_and_model(model: str):
    """Pick the Jev route from whichever key exists: (client, model id to send).

    TypeSafe key first, then the OpenRouter key. With neither, the SDK is built with
    no arguments and raises its own missing-key error. A blank key counts as not set.
    """
    from typesafe_sdk import TypeSafeClient

    openrouter_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if os.environ.get("TYPESAFE_API_KEY", "").strip() or not openrouter_key:
        return TypeSafeClient(), model
    if model == JEV_MODEL:
        model = JEV_OPENROUTER_MODEL
    elif model.startswith("jev-"):
        model = f"typesafe/{model}"
    client = TypeSafeClient(api_key=openrouter_key, base_url=JEV_OPENROUTER_BASE_URL)
    return client, model


def ask_jev(code: str, questions: list, *, model: str = JEV_MODEL) -> dict[str, float]:
    """One Jev call: {question_id: P(yes)} for every question about `code`.

    The SDK is imported here so importing src.llm never needs the key or network.
    """
    try:
        qs: dict = {}
        for q in questions:
            spec: dict = {"type": "noul", "instructions": q.question}
            criteria = {}
            if q.yes_means:
                criteria["true"] = q.yes_means
            if q.no_means:
                criteria["false"] = q.no_means
            if criteria:
                spec["criteria"] = criteria
            qs[q.id] = spec
        client, model = jev_client_and_model(model)
        response = client.system_one(state={"code": code}, questions=qs, model=model)
        answers = {qid: response.nouls[qid].noul for qid in qs}
    except Exception as exc:  # SDK errors, timeouts, missing key, missing answers
        detail = f"{type(exc).__name__}: {exc}"
        safe = detail
        for name in ("TYPESAFE_API_KEY", "OPENROUTER_API_KEY"):
            key = os.environ.get(name, "").strip()
            if key:
                safe = safe.replace(key, "[key]")
        # A server error can quote the key back; then drop the cause too, so a
        # logged traceback doesn't print it.
        raise JevError(f"Jev call failed: {safe}") from (exc if safe == detail else None)
    # Count Jev spend like every other model call. Jev has no price in cost.PRICING
    # yet, so it is charged at the fallback price: over-counts, never under-counts.
    usage = getattr(response, "usage", None)
    cost.record(getattr(response, "model", None) or model, {
        "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
        "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
    })
    return answers

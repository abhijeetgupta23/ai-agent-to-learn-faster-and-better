"""
One OpenTelemetry trace per request (#197).

Two outside destinations, each optional and each decided by its own key (the private panel's
own copy, src/harness/traces.py, stays on our disk):

  Logfire    every span and failure event. Names, ids, timings, counts, outcome and error class.
  LangSmith  only spans opened with `agent=True`, plus the prompt and reply set with `.content()`.

LangChain's own LangSmith tracing is forced off: it would send a second, unredacted copy.

The content is never put on the span itself, so Logfire cannot receive it: the LangSmith
processor adds it to its own copy. Nothing here raises into the caller, and real exporters run
in the background, so telemetry never breaks or delays a reply.
"""

from __future__ import annotations

import contextvars
import functools
import logging
import os
import threading
import time
from contextlib import contextmanager

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON

from src.harness import cost
from src.harness.retry import refusal
from src.redact import redact

log = logging.getLogger(__name__)

MAX_CONTENT = 20_000
MAX_VALUE = 200
QUEUE_SIZE = 512  # spans waiting to be sent; more are dropped (512 MB machine)
EXPORT_TIMEOUT_S = 3
FLUSH_S = 3.0

# The only attributes a span can carry. Anything else is dropped, so learner text cannot reach
# Logfire through a new attribute by accident. Add a name here only if its value never holds text.
ATTRIBUTES = frozenset({
    "model", "outcome", "ms", "error_type", "http_status", "refused_by", "reason", "attempt", "tool", "course",
    "tokens", "cost_usd", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
    "http.request.method", "http.route", "http.response.status_code", "langsmith.is_root",
})
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
_SECRET_NAMES = ("_KEY", "_TOKEN", "_SECRET", "_WEBHOOK_URL")

# The nearest agent span above the current one: LangSmith never sees the spans in between.
_AGENT: contextvars.ContextVar = contextvars.ContextVar("agent_span", default=None)
# Set only while an agent span ends: (parent to show LangSmith, content).
_ENDING: contextvars.ContextVar = contextvars.ContextVar("ending_span", default=None)
_CURRENT: contextvars.ContextVar = contextvars.ContextVar("current_span", default=None)
# (trace id, span id) of the last topmost agent span: it has often ended when it is asked for.
_TOP: contextvars.ContextVar = contextvars.ContextVar("top_agent_span", default=("", 0))

_lock = threading.RLock()
_tracer = None
_processors: list[SpanProcessor] = []


def blank_secrets(text: str) -> str:
    """Replace the value of every secret environment variable."""
    secrets = [v for k, v in os.environ.items() if v and k.endswith(_SECRET_NAMES)]
    for value in sorted(secrets, key=len, reverse=True):
        text = text.replace(value, "[key]")
    return text


# ---- the two destinations ----------------------------------------------------


def _langsmith_names(attributes) -> dict:
    """Ours, plus the names LangSmith reads the run type and the model from."""
    model = None if attributes.get("tool") else attributes.get("model")  # a tool call is not billed
    kind = "llm" if model else "tool" if attributes.get("tool") else "chain"
    return {**attributes, "langsmith.span.kind": kind,
            **({"gen_ai.request.model": model} if model else {})}


class _AgentOnly(SpanProcessor):
    """Pass on agent spans only, with their content, parented on the nearest agent span."""

    def __init__(self, inner: SpanProcessor) -> None:
        self.inner = inner

    def on_end(self, span: ReadableSpan) -> None:
        ending = _ENDING.get()
        if ending is None:
            return
        parent, content = ending
        self.inner.on_end(ReadableSpan(
            name=span.name, context=span.context, parent=parent or span.parent,
            resource=span.resource, attributes={**_langsmith_names(span.attributes or {}), **content},
            events=span.events, links=span.links, kind=span.kind, status=span.status,
            start_time=span.start_time, end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope,
        ))

    def shutdown(self) -> None:
        self.inner.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self.inner.force_flush(timeout_millis)


def _background(endpoint: str, headers: dict) -> SpanProcessor:
    exporter = OTLPSpanExporter(endpoint=endpoint, headers=headers, timeout=EXPORT_TIMEOUT_S)
    return BatchSpanProcessor(exporter, max_queue_size=QUEUE_SIZE, max_export_batch_size=128)


def _from_env() -> dict[str, SpanProcessor]:
    """A processor for each service that has a key. A missing or blank key adds nothing."""
    found = {}
    token = os.environ.get("LOGFIRE_TOKEN", "").strip()
    key = os.environ.get("LANGSMITH_API_KEY", "").strip()
    if token:
        region = "eu" if token.startswith("pylf_v1_eu_") else "us"
        found["logfire"] = (f"https://logfire-{region}.pydantic.dev/v1/traces",
                            {"Authorization": token})
    if key:
        base = os.environ.get("LANGSMITH_ENDPOINT", "").strip() or "https://api.smith.langchain.com"
        found["langsmith"] = (f"{base.rstrip('/')}/otel/v1/traces",
                              {"x-api-key": key, "Langsmith-Project": "learn-faster"})
    built = {}
    for name, (endpoint, headers) in found.items():
        try:
            built[name] = _background(endpoint, headers)
        except Exception as e:  # a bad setting must not stop the server
            log.warning("tracing to %s is off: %s", name, type(e).__name__)
    return built


def _langchain_tracing_off() -> None:
    """Every variable `langsmith.utils.tracing_is_enabled` reads says "false", whatever the
    deployment set. Set, not removed, so a later `.env` load cannot turn it back on."""
    for name in ("LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2",
                 "LANGSMITH_TRACING", "LANGCHAIN_TRACING"):
        os.environ[name] = "false"
    try:
        from langsmith.utils import get_env_var
    except ImportError:
        return  # no LangSmith, nothing to turn off
    get_env_var.cache_clear()  # it remembers what it read before


def setup(exporters: dict | None = None) -> None:
    """Build the provider, replacing any earlier one.

    With `exporters=None` the environment decides, and the private panel's own store (#198) is
    always added. Otherwise `exporters` may hold "logfire", "langsmith" and "panel" span
    exporters, which are exported to synchronously (tests).
    """
    global _tracer, _processors
    _langchain_tracing_off()
    if exporters is None:
        from src.harness import traces  # it reads this module's allow list

        processors = _from_env()
        processors["panel"] = BatchSpanProcessor(
            traces.StoreExporter(), max_queue_size=QUEUE_SIZE, max_export_batch_size=128)
    else:
        processors = {name: SimpleSpanProcessor(e) for name, e in exporters.items()}
    if "langsmith" in processors:
        processors["langsmith"] = _AgentOnly(processors["langsmith"])
    # Always a real SDK provider, even with no exporter, so trace ids come from one place.
    provider = TracerProvider(
        sampler=ALWAYS_ON, resource=Resource.create({"service.name": "learn-faster"}),
        shutdown_on_exit=False)
    for processor in processors.values():
        provider.add_span_processor(processor)
    with _lock:
        old, _processors = _processors, list(processors.values())
        _tracer = provider.get_tracer("learnfaster")
    _close(old)


def _close(processors: list[SpanProcessor]) -> None:
    """Flush and stop, all at once, giving up after FLUSH_S."""
    def one(processor):
        try:
            processor.shutdown()
        except Exception as e:
            log.warning("tracing flush failed: %s", type(e).__name__)

    threads = [threading.Thread(target=one, args=(p,), daemon=True) for p in processors]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + FLUSH_S
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))


def shutdown() -> None:
    """Send what is waiting, for at most 3 seconds. Later spans are not exported."""
    setup({})


def _get_tracer():
    if _tracer is None:
        with _lock:
            if _tracer is None:
                setup({})  # nothing is sent until the server calls setup()
    return _tracer


# ---- spans -------------------------------------------------------------------


class _Span:
    """A started span, current until `end`. Every method swallows its own errors."""

    def __init__(self, name: str, agent: bool, attributes: dict, new_trace: bool = False) -> None:
        self._span = None
        self._agent = agent
        self._above = None
        self._content: dict[str, str] = {}
        self._outcome = None
        self._tokens = []
        self._outer = _CURRENT.set(self)
        try:
            parent = otel_context.Context() if new_trace else otel_context.get_current()
            self._span = _get_tracer().start_span(name, context=parent)
            self._tokens.append(otel_context.attach(trace.set_span_in_context(self._span, parent)))
            if agent:
                self._above = _AGENT.get()
                if self._above is None:
                    attributes = {**attributes, "langsmith.is_root": True}
                    _TOP.set((self.trace_id, self._span.get_span_context().span_id))
                self._agent_token = _AGENT.set(self._span.get_span_context())
            self.set(**attributes)
        except Exception as e:
            log.warning("tracing could not start a span: %s", type(e).__name__)

    @property
    def trace_id(self) -> str:
        """32 hex characters, or "" when there is no real span."""
        try:
            context = self._span.get_span_context()
            return format(context.trace_id, "032x") if context.is_valid else ""
        except Exception:
            return ""

    def set(self, **attributes) -> None:
        try:
            for key, value in attributes.items():
                if key not in ATTRIBUTES or not isinstance(value, (str, bool, int, float)):
                    continue
                if isinstance(value, str):
                    value = value[:MAX_VALUE]
                if key == "outcome":
                    self._outcome = value
                self._span.set_attribute(key, value)
        except Exception as e:
            log.warning("tracing could not set attributes: %s", type(e).__name__)

    def content(self, prompt=None, reply=None) -> None:
        """Text for LangSmith only, redacted and cut. Ignored on a span that is not `agent`."""
        if not self._agent:
            return
        try:
            for key, value in (("gen_ai.prompt", prompt), ("gen_ai.completion", reply)):
                if value is not None:  # cut last, so a half-cut secret can't slip through
                    self._content[key] = redact(blank_secrets(str(value))).text[:MAX_CONTENT]
        except Exception as e:
            log.warning("tracing could not keep content: %s", type(e).__name__)

    def usage(self, model: str, usage: dict) -> None:
        """Token counts of one model call, and the dollars when the model's price is known."""
        try:
            read = usage.get("cache_read_input_tokens", 0)
            if model.startswith("deepseek"):
                read = 0  # its input count already includes the cached part
            self.set(**{
                "gen_ai.usage.input_tokens": (usage.get("input_tokens", 0) + read
                                              + usage.get("cache_creation_input_tokens", 0)),
                "gen_ai.usage.output_tokens": usage.get("output_tokens", 0),
            })
            if model.endswith(":free") or model in cost.PRICING:
                self.set(cost_usd=cost.usd_for(usage, model))
        except Exception as e:
            log.warning("tracing could not note usage: %s", type(e).__name__)

    def rename(self, name: str) -> None:
        try:
            self._span.update_name(name)
        except Exception as e:
            log.warning("tracing could not rename a span: %s", type(e).__name__)

    def fail(self, exc: BaseException) -> None:
        """Note the error class and who refused, never the message. A caller's own failure outcome is kept.
        The span's status is what the viewers' error filters read."""
        if self._outcome in (None, "ok"):
            self.set(outcome="failed")
        refused = refusal(exc)
        self.set(error_type=type(exc).__name__, **refused)
        said = type(exc).__name__
        if refused:
            said += f": {refused['http_status']} from {refused['refused_by']}"
        try:
            self._span.set_status(trace.Status(trace.StatusCode.ERROR, said))
        except Exception as e:
            log.warning("tracing could not set a status: %s", type(e).__name__)

    def end(self) -> None:
        ending = None
        try:
            if self._agent:
                ending = _ENDING.set((self._above, self._content))
            if self._span is not None:
                self._span.end()
        except Exception as e:
            log.warning("tracing could not end a span: %s", type(e).__name__)
        finally:
            if ending is not None:
                _ENDING.reset(ending)
            if self._agent:
                try:
                    _AGENT.reset(self._agent_token)
                except (AttributeError, ValueError, RuntimeError):
                    pass  # never set, or ended in a copy of the context it started in
            for token in self._tokens:
                otel_context.detach(token)  # logs, and does not raise, on a mismatch
            try:
                _CURRENT.reset(self._outer)
            except (ValueError, RuntimeError):
                pass  # ended in a copy of the context it started in


class _NoSpan:
    """Stands in where there is no span to write to."""

    def set(self, **attributes) -> None: ...

    def content(self, prompt=None, reply=None) -> None: ...

    def usage(self, model: str, usage: dict) -> None: ...


def current():
    """The innermost span opened here, for code that did not open it."""
    return _CURRENT.get() or _NoSpan()


def in_agent() -> bool:
    """True inside an agent loop."""
    return _AGENT.get() is not None


def here():
    """The place in the trace, for `at` in a thread that carries the work on later."""
    return otel_context.get_current()


@contextmanager
def at(place):
    """Spans opened inside belong under `place`, also when its request has ended."""
    token = otel_context.attach(place)
    try:
        yield
    finally:
        otel_context.detach(token)


def top_agent_span(trace_id: str) -> int | None:
    """The id of this trace's topmost agent span, also after it ended; None when it has none.
    Asked by trace id, so one request never gets another's."""
    of, span_id = _TOP.get()
    return span_id if trace_id and of == trace_id else None


def transcript(turns: list[tuple[str, str]]) -> str:
    """(role, text) pairs, oldest first, as one prompt. The oldest are left out when it is too
    long, so the newest message survives the cut."""
    lines = [f"[{role}]\n{text}" for role, text in turns]
    size = sum(len(line) + 2 for line in lines)
    while len(lines) > 1 and size > MAX_CONTENT:
        size -= len(lines.pop(0)) + 2
    return "\n\n".join(lines)


@contextmanager
def agent_parent(name: str):
    """The one parent span of an agent loop. Inside another it adds nothing."""
    if in_agent():
        yield _NoSpan()
        return
    with span(name, agent=True) as parent:
        yield parent
        parent.set(outcome="ok")


def agent_loop(name: str):
    """Decorate a loop `fn(state, message, ...)`: it runs under `agent_parent(name)`, which keeps
    the message and what came back."""
    def decorate(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            with agent_parent(name) as parent:
                parent.content(prompt=args[1] if len(args) > 1 else None)
                reply = fn(*args, **kwargs)
                as_json = getattr(reply, "model_dump_json", None)
                parent.content(reply=as_json() if as_json else reply)
                return reply
        return inner
    return decorate


@contextmanager
def span(name: str, *, agent: bool = False, **attributes):
    """A span around the block. An exception marks it failed and is raised again."""
    current = _Span(name, agent, attributes)
    try:
        yield current
    except Exception as e:
        current.fail(e)
        raise
    finally:
        current.end()


def add_event(name: str, attributes: dict) -> None:
    """A span event on the current span; nothing happens outside one."""
    try:
        trace.get_current_span().add_event(
            name, {k: str(v)[:MAX_VALUE] for k, v in attributes.items()})
    except Exception as e:
        log.warning("tracing could not add an event: %s", type(e).__name__)


# ---- the request -------------------------------------------------------------

TRACE_ID_KEY = "learnfaster.trace_id"  # in the ASGI scope, for the middleware inside this one


class RequestSpanMiddleware:
    """The root span of a request, named `METHOD /route/template`, never the raw path.

    Plain ASGI and outermost: `self.app` returns only once the whole body has been sent, or the
    client has gone, so a streamed reply is inside the span.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        method = scope["method"] if scope["method"] in _METHODS else "OTHER"
        root = _Span(f"{method} unmatched", False, {"http.request.method": method}, new_trace=True)
        scope[TRACE_ID_KEY] = root.trace_id
        status = 0

        async def noting_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, noting_send)
        except BaseException as e:
            root.fail(e)
            status = status or 500
            raise
        else:
            root.set(outcome="failed" if status >= 500 else "ok")
        finally:
            # The router leaves the matched route in the scope; none means it never matched.
            # A converter ("{piece_id:path}") is not part of the template.
            path = (getattr(scope.get("route"), "path", None) or "").replace(":path}", "}")
            if path:
                root.rename(f"{method} {path}")
                root.set(**{"http.route": path})
            if status:
                root.set(**{"http.response.status_code": status})
            root.end()

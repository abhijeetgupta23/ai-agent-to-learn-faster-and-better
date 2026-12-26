"""
One log line per model call and per finished turn (#195). Each timed call is also a span (#197).

    step=<label> model=<id> ms=<n> outcome=<ok|timeout|error:<Type>|rejected>
    turn=<route> total_ms=<n> [outcome=<replay|budget>]

Only labels, model ids, numbers and exception type names are written, never learner
text, keys or model output.
"""

from __future__ import annotations

import logging
import sys
import time
from contextlib import contextmanager

from src.harness import cost, tracing
from src.harness.retry import is_timeout

log = logging.getLogger("learnfaster.timing")

_handler: logging.Handler | None = None


def configure_logging() -> None:
    """Print the timing lines on stderr. uvicorn only sets up its own loggers. Safe to call twice."""
    global _handler
    if _handler is None:
        _handler = logging.StreamHandler(sys.stderr)
        _handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(_handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def _ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


def _failure(exc: BaseException) -> str:
    # A wrapper such as JevError keeps the SDK's timeout as its cause.
    if is_timeout(exc) or (exc.__cause__ is not None and is_timeout(exc.__cause__)):
        return "timeout"
    return f"error:{type(exc).__name__}"


@contextmanager
def timed(label: str, model_id: str, *, agent: bool = False):
    """Time one model call, inside a span (`agent`: part of an agent loop). The caller may set `outcome` on the yielded dict."""
    note = {"outcome": "ok"}
    start = time.perf_counter()
    with tracing.span(label, agent=agent, model=model_id) as span, cost.meter() as paid:
        try:
            yield note
        except BaseException as e:
            note["outcome"] = _failure(e)
            raise
        finally:
            ms = _ms(start)
            span.set(outcome=note["outcome"], ms=ms)
            if paid.total_usd:  # Jev's calls set no usage of their own (#288)
                span.set(cost_usd=paid.total_usd)
            log.info("step=%s model=%s ms=%d outcome=%s", label, model_id, ms, note["outcome"])


def log_turn(route: str, start: float, outcome: str = "") -> None:
    """The total for one turn; `start` is a time.perf_counter() reading taken at route entry."""
    suffix = f" outcome={outcome}" if outcome else ""
    log.info("turn=%s total_ms=%d%s", route, _ms(start), suffix)


@contextmanager
def timed_turn(route: str):
    """log_turn around a route. A request refused with a 4xx is not a turn and is not logged."""
    note = {"outcome": ""}
    start = time.perf_counter()
    refused = False
    try:
        yield note
    except Exception as e:
        refused = 400 <= getattr(e, "status_code", 0) < 500
        raise
    finally:
        if not refused:
            log_turn(route, start, note["outcome"])

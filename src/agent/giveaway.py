"""
Did a tutor reply give away the answer? Scored after the reply, off the learner's path (#199).

`later` queues one reply; one background thread asks Jev the live check's question, saves the
score for the panel and, with a LangSmith key, puts it on that trace. An error saves no score:
it is recorded as a `giveaway_score` fallback, never counted as "did not give it away".

The Jev call is not attached to the request's trace, so it can't lengthen the request's time or
add to its steps. No text is kept once a reply is scored.
"""
from __future__ import annotations

import os
import queue
import threading
import time
import uuid

import httpx

from src import llm
from src.agent.checks_out import GIVES_FIX, TELL_RUNG, gives_fix_state, valid_probability
from src.harness import cost, events, traces, tracing
from src.harness.timing import timed
from src.redact import redact
from src.server import guards

# How often the scorer agreed with hand labels (0 to 1), from evals/giveaway_agreement.py. Set it
# only with a dated row of 30 or more replies in docs/scores.md. None: not measured.
AGREEMENT: float | None = None
THRESHOLD = 0.5  # a score this high or higher means "gave away the answer"
STEP = "giveaway_score"
MAX_WAITING = 100  # more are dropped: a 512 MB machine
FEEDBACK_TIMEOUT_S = 5

_queue: queue.Queue = queue.Queue(maxsize=MAX_WAITING)
_thread: threading.Thread | None = None
_thread_lock = threading.Lock()


class BadScore(ValueError):
    """Jev answered, but not with a number from 0 to 1."""


def score(text: str, code: str, *, jev=None) -> float:
    """Ask Jev about one reply, redacted. Raises when there is no score to trust, and
    `BudgetExceeded`, before asking, once the day's spend cap is reached."""
    cost.check_daily_cap(guards.DAILY_USD_CAP)
    ask = jev if jev is not None else llm.ask_jev
    text, code = (redact(tracing.blank_secrets(x)).text for x in (text, code))
    with timed(STEP, llm.JEV_MODEL):  # a step of its own: it runs after the request, and its cost must be seen
        p = ask(gives_fix_state(text, code), [GIVES_FIX])["gives_fix"]
    if not valid_probability(p):
        raise BadScore(f"not a number from 0 to 1: {type(p).__name__}")
    return float(p)


def later(text: str, code: str, rung: int, action: str, live: float | None = None, *, jev=None) -> None:
    """Queue one teacher reply for scoring and return at once. `live` is the live check's
    result, saved as the score. A rung-5 reply may give the fix, so it is not scored."""
    if rung >= TELL_RUNG:
        return
    trace_id = events.trace_id()
    item = tracing.here(), (text, code, live, jev, trace_id, tracing.top_agent_span(trace_id))
    _start()
    try:
        _queue.put_nowait(item)
    except queue.Full:
        events.record(STEP, "fallback", "QueueFull", f"{MAX_WAITING} replies already waiting")


def later_reply(state) -> None:
    """`later`, for the reply `teach_with_leak_check` left on `state` (none for a fixed line)."""
    reply, state.unscored = state.unscored, None
    if reply:
        later(*reply)


def drain(timeout: float = 5) -> None:
    """Wait until nothing is waiting or being scored, at most `timeout` seconds."""
    deadline = time.monotonic() + timeout
    with _queue.all_tasks_done:
        while _queue.unfinished_tasks and (left := deadline - time.monotonic()) > 0:
            _queue.all_tasks_done.wait(left)


def _start() -> None:
    global _thread
    with _thread_lock:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_work, name=STEP, daemon=True)
            _thread.start()


def _work() -> None:
    while True:
        item = _queue.get()
        try:
            place, reply = item
            with tracing.at(place):
                _handle(*reply)
        except Exception as e:  # the thread must outlive any one reply
            events.failure(STEP, "fallback", e)
        finally:
            item = reply = None  # no text is kept while waiting for the next one
            _queue.task_done()


def _handle(text, code, live, jev, trace_id, span_id) -> None:
    with events.scope(trace_id=trace_id):  # a failure is filed under the reply's trace
        try:
            p = live if live is not None else score(text, code, jev=jev)
        except cost.BudgetExceeded:
            return
        except Exception as e:
            events.failure(STEP, "fallback", e)
            return
        if trace_id:
            traces.TRACES.add_score(trace_id, p, "live" if live is not None else "later")
        if span_id:
            _send_feedback(span_id, p)


def _send_feedback(span_id: int, p: float) -> None:
    """Put the score on the LangSmith run. No text is sent; no key, nothing is sent."""
    key = os.environ.get("LANGSMITH_API_KEY", "").strip()
    if not key:
        return
    base = os.environ.get("LANGSMITH_ENDPOINT", "").strip() or "https://api.smith.langchain.com"
    run_id = str(uuid.UUID(int=span_id))  # the same id as the panel's link
    try:
        httpx.post(
            f"{base.rstrip('/')}/feedback", headers={"x-api-key": key}, timeout=FEEDBACK_TIMEOUT_S,
            json={"run_id": run_id, "trace_id": run_id, "key": "gave_away_answer", "score": p},
        ).raise_for_status()
    except Exception as e:
        status = getattr(getattr(e, "response", None), "status_code", "")
        events.record(STEP, "fallback", "LangSmithFeedback", f"{type(e).__name__} {status}".strip())

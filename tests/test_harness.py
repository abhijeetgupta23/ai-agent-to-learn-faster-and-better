"""
Offline tests for the failure-handling harness (src/harness/).

No API key, no network beyond this machine: failures are simulated and sleeps are injected as
no-ops, so these exercise the retry/budget primitives in isolation.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anthropic
import httpx
import pytest

from src.harness import ExternalCallError, IterationBudget, call_with_retries, is_transient

NO_SLEEP = lambda s: None  # noqa: E731


# ---------------------------------------------------------------------------
# retry wrapper
# ---------------------------------------------------------------------------

def _transient_error() -> Exception:
    return httpx.ConnectTimeout("simulated timeout")


def test_transient_failure_is_retried_then_succeeds():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise _transient_error()
        return "ok"

    assert call_with_retries(flaky, label="t", sleep=NO_SLEEP) == "ok"
    assert calls["n"] == 3  # initial + 2 retries, then success


def test_transient_failure_exhausts_retries():
    calls = {"n": 0}

    def always_down():
        calls["n"] += 1
        raise _transient_error()

    with pytest.raises(ExternalCallError) as ei:
        call_with_retries(always_down, label="t", sleep=NO_SLEEP)
    assert calls["n"] == 3  # initial + exactly 2 retries
    assert ei.value.transient is True
    assert ei.value.attempts == 3


def test_permanent_failure_is_not_retried():
    calls = {"n": 0}

    def broken():
        calls["n"] += 1
        raise ValueError("bad request, will never work")

    with pytest.raises(ExternalCallError) as ei:
        call_with_retries(broken, label="t", sleep=NO_SLEEP)
    assert calls["n"] == 1
    assert ei.value.transient is False


def test_backoff_schedule_is_linear():
    waits: list[float] = []

    def always_down():
        raise _transient_error()

    with pytest.raises(ExternalCallError):
        call_with_retries(always_down, label="t", sleep=waits.append)
    assert waits == [1.0, 2.0]


@pytest.mark.parametrize("kind, again", [
    ("overloaded_error", True), ("api_error", True), ("rate_limit_error", True),
    ("invalid_request_error", False), ("authentication_error", False), (None, False)])
def test_an_answer_dropped_after_it_started_is_tried_again(kind, again):
    """#274: the stream opens with HTTP 200 and the error arrives inside it, through the real SDK."""
    sse = f'event: error\ndata: {{"type": "error", "error": {{"type": {json.dumps(kind)}, "message": "x"}}}}\n\n'
    asked = []

    class Host(BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append(1)
            self.rfile.read(int(self.headers["content-length"]))
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            self.wfile.write(sse.encode())

        def log_message(self, *a):
            pass
    host = ThreadingHTTPServer(("127.0.0.1", 0), Host)
    threading.Thread(target=host.serve_forever, daemon=True).start()
    client = anthropic.Anthropic(api_key="test", base_url=f"http://127.0.0.1:{host.server_port}", max_retries=0)

    def ask():
        with client.messages.stream(model="m", max_tokens=1, messages=[{"role": "user", "content": "hi"}]) as s:
            return s.get_final_message()
    try:
        with pytest.raises(ExternalCallError) as failed:
            call_with_retries(ask, label="x", sleep=lambda _: None)
    finally:
        host.shutdown()
        host.server_close()
    assert failed.value.transient is again and len(asked) == (3 if again else 1)


def test_transient_classification():
    assert is_transient(httpx.ConnectError("boom"))
    assert is_transient(TimeoutError())
    assert not is_transient(ValueError("schema mismatch"))
    assert not is_transient(KeyError("missing"))


def test_error_payload_is_structured():
    err = ExternalCallError("llm:plan", attempts=3, transient=True, cause=TimeoutError("t"))
    payload = err.to_payload()
    assert payload["error"] == "external_call_failed"
    assert payload["label"] == "llm:plan"
    assert payload["attempts"] == 3
    assert payload["transient"] is True


# ---------------------------------------------------------------------------
# iteration budget
# ---------------------------------------------------------------------------

def test_budget_wrap_up_and_exhaustion():
    b = IterationBudget(max_steps=3)
    assert not b.on_final_step and not b.exhausted
    b.record_step()
    b.record_step()
    assert b.on_final_step and not b.exhausted  # executing step 3 of 3
    b.record_step()
    assert b.exhausted
    assert b.summary()["terminated_at_cap"] is True


def test_budget_rejects_nonpositive_cap():
    with pytest.raises(ValueError):
        IterationBudget(max_steps=0)

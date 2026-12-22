"""Issue #215: a trace says who refused a model call and with which code. Offline."""
# ruff: noqa: F811  (fixtures imported from the #196 and #197 tests are named again as arguments)

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import anthropic
import httpx
import openai
import pytest

import src.agent.teacher as teacher_mod
from src import llm
from src.harness.retry import ExternalCallError, refusal
from src.llm import JevError

from test_failure_log_196 import (  # noqa: F401  (the imported fixtures apply here too)
    _env, _model, client, events, jev, log, model, new_session, one, rows, turn, tutor,
)
from test_traces_197 import (  # noqa: F401
    MARK, _no_tracing_env, attrs, dump, failure_events, traces, tracing,
)

OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"


def refused(cls=openai.RateLimitError, status=429, url=OPENROUTER, host="Decart", raw=MARK, body=None):
    """The SDK's error as OpenRouter's answer makes it: `body` is the inside of `error`."""
    if body is None:
        body = {"message": "Provider returned error", "code": status}
        if host is not None:
            body["metadata"] = {"provider_name": host, "raw": raw}
    response = httpx.Response(status, request=httpx.Request("POST", url))
    return cls(f"Error code: {status} - Provider returned error", response=response, body=body)


@pytest.fixture
def turn_refused(monkeypatch, traces, log):
    """One tutor message whose first model raises `error`; the backup answers."""
    def go(error):
        primary, backup = _model(error=error), _model(replies=[turn(text="From backup.")])
        monkeypatch.setattr(teacher_mod, "teacher_chat_model",
                            lambda provider=None, model=None: backup if provider else primary)
        sid = new_session()
        traces.clear()
        assert tutor(sid).json()["text"] == "From backup."
        return one(log, "fallback")
    return go


def test_the_trace_names_the_host_that_refused(turn_refused, traces):
    turn_refused(refused())
    for spans in (traces.spans("teacher"), traces.agent("teacher")):
        assert spans
        for span in spans:
            assert attrs(span)["http_status"] == 429 and attrs(span)["refused_by"] == "Decart"
            assert span.status.description == "RateLimitError: 429 from Decart"


def test_the_failure_event_carries_the_same_facts(turn_refused, traces):
    turn_refused(refused())
    [event] = [e for e in failure_events(traces) if e["step"] == "teacher_model"]
    assert event["http_status"] == "429" and event["refused_by"] == "Decart"
    assert event["reason"] == "RateLimitError"


def test_the_failure_row_keeps_the_hosts_own_message(turn_refused):
    row = turn_refused(refused(raw="glm is temporarily rate-limited upstream"))
    assert row["reason"] == "RateLimitError"
    assert "429" in row["detail"] and "Decart" in row["detail"]
    assert "temporarily rate-limited upstream" in row["detail"]


def test_the_hosts_message_is_redacted_and_cut(turn_refused, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-secret-215")
    row = turn_refused(refused(raw="key sk-or-secret-215 for ann@example.com " + "x" * 900))
    assert "sk-or-secret-215" not in row["detail"] and "ann@example.com" not in row["detail"]
    assert len(row["detail"]) <= 300


def test_the_hosts_message_never_leaves_for_logfire_or_langsmith(turn_refused, traces):
    turn_refused(refused(raw=MARK))
    assert MARK not in dump(traces.spans()) and MARK not in dump(traces.agent())


def test_openrouters_own_limit_names_openrouter():
    assert refusal(refused(host=None)) == {"http_status": 429, "refused_by": "openrouter.ai"}


def test_a_refusal_by_anthropic_names_anthropic():
    error = refused(anthropic.RateLimitError, url="https://api.anthropic.com/v1/messages",
                    body={"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}})
    assert refusal(error) == {"http_status": 429, "refused_by": "api.anthropic.com"}


@pytest.mark.parametrize("name", ["the learner wrote: " + "x" * 60, "a\nb", "", 7, None, {"a": 1}, "<b>x</b>"])
def test_an_odd_host_name_is_not_used(name):
    error = refused(body={"message": "m", "metadata": {"provider_name": name, "raw": "r"}})
    assert refusal(error)["refused_by"] == "openrouter.ai"


@pytest.mark.parametrize("body", ["text", ["a"], {"metadata": "x"}, {"error": "x"}])
def test_an_odd_body_is_survived(body):
    assert refusal(refused(body=body)) == {"http_status": 429, "refused_by": "openrouter.ai"}


def test_a_wrapped_refusal_is_found():
    jev_error = JevError("Jev call failed")
    jev_error.__cause__ = refused()
    for error in (ExternalCallError("llm:teacher", 1, True, refused()), jev_error):
        assert refusal(error) == {"http_status": 429, "refused_by": "Decart"}


def test_an_error_without_an_http_answer_is_recorded_as_before(turn_refused, traces):
    assert refusal(ValueError("x")) == {}
    row = turn_refused(openai.APIConnectionError(message="no route", request=httpx.Request("POST", OPENROUTER)))
    assert row["reason"] == "APIConnectionError" and row["detail"] == "no route"
    assert traces.spans("teacher")
    for span in traces.spans("teacher"):
        assert not {"http_status", "refused_by"} & attrs(span).keys()
        assert span.status.description == "APIConnectionError"


# ---- the real client's error: its SDK has its own HTTP package, so its response is not httpx's ----

@pytest.fixture
def served():
    """A local server that refuses every call with `served.answer`."""
    class Refuse(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["content-length"]))
            body = json.dumps({"error": server.answer}).encode()
            self.send_response(429)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("metadata, who", [
    ({"provider_name": "Google AI Studio", "raw": "try later"}, "Google AI Studio"), (None, "127.0.0.1"),
], ids=["host-named", "no-host"])
def test_the_real_teacher_clients_refusal_is_read(served, monkeypatch, metadata, who):
    served.answer = {"message": "Provider returned error", "code": 429}
    if metadata:
        served.answer["metadata"] = metadata
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(llm, "OPENROUTER_BASE_URL", f"http://127.0.0.1:{served.server_port}/v1")
    with pytest.raises(openai.RateLimitError) as caught:
        llm.teacher_chat_model("openrouter").invoke("hi")
    assert refusal(caught.value) == {"http_status": 429, "refused_by": who}


@pytest.mark.parametrize("response", [None, "text", object(), SimpleNamespace(status_code="429"),
                                      SimpleNamespace(status_code=429, request=None)])
def test_an_odd_http_answer_gives_nothing(response):
    error = ValueError("x")
    error.response = response
    assert refusal(error) == {}

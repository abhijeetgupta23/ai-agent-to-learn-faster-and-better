"""Issue #197: one trace per learner message in Logfire, the agent loops also in LangSmith.

Offline: every model, Jev and the test runner are faked. Spans are read from in-memory
exporters; where the real exporters are built (from the environment) their `export` is
replaced, so nothing is ever sent.

`src.harness.tracing` is imported inside a fixture, so each test fails on its own until it exists.
"""
# ruff: noqa: F811  (fixtures imported from the #196 tests are named again as arguments)

import importlib
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import openai
import pytest
from anthropic.types import TextBlock, ToolUseBlock
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import src.agent.autonomous as autonomous_mod
import src.agent.teacher as teacher_mod
import src.course as course_mod
import src.server.app as app_mod
import src.server.guards as guards
from src import llm
from src.checks import RunUnavailable
from src.harness.timing import timed

from test_failure_log_196 import (  # noqa: F401  (the imported fixtures apply here too)
    COURSE, GRAPH, MS1, ROOT, TRACE, _env, _http_error, _model, agent_session, client, events, hdr,
    jev, log, model, new_session, one, respond, rows, run, start_stream, submit, turn, tutor,
)
from test_judge_gate_189_page import DOM, HTML, _Parser, _tree

MARK = "ZZMARKER197"
PHONE_HOME = ("LOGFIRE_TOKEN", "LANGSMITH_API_KEY", "LANGSMITH_ENDPOINT", "LANGSMITH_TRACING",
              "LANGCHAIN_TRACING_V2")
TUTOR_ROOT = "POST /agent/sessions/{session_id}/tutor"


@pytest.fixture(autouse=True)
def _no_tracing_env(monkeypatch):
    for name in PHONE_HOME:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def tracing():
    mod = importlib.import_module("src.harness.tracing")
    yield mod
    mod.setup({})  # nothing keeps exporting after the test


class Traces:
    def __init__(self):
        self.logfire, self.langsmith = InMemorySpanExporter(), InMemorySpanExporter()

    def spans(self, name=None):
        return [s for s in self.logfire.get_finished_spans() if name is None or s.name == name]

    def agent(self, name=None):
        return [s for s in self.langsmith.get_finished_spans() if name is None or s.name == name]

    def clear(self):
        self.logfire.clear()
        self.langsmith.clear()


@pytest.fixture
def traces(tracing):
    t = Traces()
    tracing.setup({"logfire": t.logfire, "langsmith": t.langsmith})
    return t


def attrs(span):
    return dict(span.attributes or {})


def tid(span):
    return format(span.context.trace_id, "032x")


def dump(spans):
    """Everything an exporter received: names, attributes, events, status, resource."""
    return "\n".join(s.to_json() for s in spans)


def root_of(traces, response):
    """The request's root span; also checks every span of it shares the header's trace id."""
    wanted = response.headers["x-trace-id"]
    mine = [s for s in traces.spans() if tid(s) == wanted]
    roots = [s for s in mine if s.parent is None]
    assert len(roots) == 1, [(s.name, s.parent) for s in mine]
    return roots[0]


def assert_one_trace(traces, response, name):
    root = root_of(traces, response)
    assert root.name == name
    assert {tid(s) for s in traces.spans()} == {response.headers["x-trace-id"]}, \
        [(s.name, tid(s)) for s in traces.spans()]
    assert all(s.end_time <= root.end_time for s in traces.spans()
               if s.name != "giveaway_score"), "the root ended too early"  # that one runs after the reply (#199)
    return root


def failed_with(span, error):
    """A timed span whose call raised: the timing outcome, or the plain span's two attributes."""
    got = attrs(span)
    return got.get("outcome") == f"error:{error}" or (
        got.get("outcome") == "failed" and got.get("error_type") == error)


def failure_events(traces):
    return [dict(e.attributes) for s in traces.spans() for e in s.events if e.name == "failure"]


# ---- the interface: span, content, agent spans ----

def test_span_exports_its_name_attributes_and_later_set_values(tracing, traces):
    with tracing.span("thing", course="c1") as s:
        s.set(tokens=12, cost_usd=0.5)
    [got] = traces.spans("thing")
    assert {"course": "c1", "tokens": 12, "cost_usd": 0.5}.items() <= attrs(got).items()
    assert traces.agent() == []


def test_an_exception_marks_the_span_failed_without_exporting_its_message(tracing, traces):
    with pytest.raises(ValueError, match=MARK):
        with tracing.span("thing", agent=True):
            raise ValueError(MARK)
    for [got] in (traces.spans("thing"), traces.agent("thing")):
        assert attrs(got)["outcome"] == "failed" and attrs(got)["error_type"] == "ValueError"
    assert MARK not in dump(traces.spans()) + dump(traces.agent())


def test_content_goes_to_langsmith_only_redacted_and_cut(tracing, traces):
    prompt = f"{MARK} mail someone@example.com " + "q" * 30_000
    reply = "r" * 19_990 + " someone@example.com " + "r" * 100  # redacted before it is cut
    with tracing.span("loop", agent=True) as s:
        s.content(prompt=prompt, reply=reply)
    [sent] = traces.agent("loop")
    got_prompt, got_reply = attrs(sent)["gen_ai.prompt"], attrs(sent)["gen_ai.completion"]
    assert got_prompt.startswith(f"{MARK} mail ") and "someone@example.com" not in got_prompt
    assert len(got_prompt) <= 20_000 and len(got_reply) <= 20_000
    assert "someone" not in got_reply
    [plain] = traces.spans("loop")
    assert not [k for k in attrs(plain) if k.startswith("gen_ai.prompt")
                or k.startswith("gen_ai.completion")]
    assert MARK not in dump(traces.spans()) and "rrrrr" not in dump(traces.spans())


def test_only_agent_spans_reach_langsmith_and_the_topmost_one_is_its_root(tracing, traces):
    with tracing.span("request"):
        with tracing.span("outer", agent=True):
            with tracing.span("plain"):
                pass
            with tracing.span("inner", agent=True):
                pass
    assert sorted(s.name for s in traces.agent()) == ["inner", "outer"]
    assert sorted(s.name for s in traces.spans()) == ["inner", "outer", "plain", "request"]
    flagged = [s.name for s in traces.agent()
               if str(attrs(s).get("langsmith.is_root", "")).lower() == "true"]
    assert flagged == ["outer"]


def test_setup_again_replaces_the_previous_setup(tracing, traces):
    second = InMemorySpanExporter()
    tracing.setup({"logfire": second})
    with tracing.span("after"):
        pass
    assert traces.spans() == []
    assert [s.name for s in second.get_finished_spans()] == ["after"]


def test_timed_also_opens_a_span_with_model_outcome_and_ms(traces):
    with timed("a_step", "a-model"):
        pass
    with pytest.raises(ValueError):
        with timed("b_step", "b-model"):
            raise ValueError(MARK)
    [a], [b] = traces.spans("a_step"), traces.spans("b_step")
    assert attrs(a)["model"] == "a-model" and attrs(a)["outcome"] == "ok"
    assert isinstance(attrs(a)["ms"], int) and attrs(a)["ms"] >= 0
    assert attrs(b)["model"] == "b-model" and failed_with(b, "ValueError")
    assert MARK not in dump(traces.spans())


# ---- criterion 1: the trace id finds the failure ----

def test_a_saved_failure_finds_its_trace_and_the_event_has_no_detail(traces, log, jev):
    sid = new_session()
    traces.clear()
    jev.down, jev.cause_text = True, MARK
    r = tutor(sid)
    row = one(log)
    assert row["trace_id"] == r.headers["x-trace-id"] == tid(root_of(traces, r))
    assert MARK in row["detail"]  # still saved on our own server
    [event] = failure_events(traces)
    assert (event["step"], event["outcome"], event["reason"]) == (
        "input_check", "failed", "TypeSafeBoom")
    assert "detail" not in event and MARK not in dump(traces.spans())


def test_record_outside_any_span_still_saves_the_row(traces, events, log):
    events.record("request", "failed", "E")
    assert len(rows(log)) == 1


# ---- criterion 2: the spans of one request ----

def test_a_tutor_message_is_one_trace_with_screen_teacher_and_leak_check(traces, log, model):
    sid = new_session()
    run(sid)
    traces.clear()
    model.replies = [turn("help", 1, "Which id is missing?")]
    r = tutor(sid)
    assert r.status_code == 200
    root = assert_one_trace(traces, r, TUTOR_ROOT)
    names = [s.name for s in traces.spans() if s is not root]
    assert {"jev_screen", "teacher", "leak_check"} <= set(names), names


def test_each_teacher_attempt_has_a_span_and_a_rejected_one_says_why(traces, model):
    sid = new_session()
    traces.clear()
    model.replies = [turn("help", 5, "Do this."), turn()]
    r = tutor(sid)
    for spans in (traces.spans("teacher"), traces.agent("teacher")):
        first, second = sorted(spans, key=lambda s: s.start_time)
        assert (attrs(first)["outcome"], attrs(second)["outcome"]) == ("rejected", "ok")
        said = json.dumps(attrs(first)) + json.dumps([dict(e.attributes) for e in first.events])
        assert re.search(r"try[_ ]first", said), said
    assert tid(traces.spans("teacher")[0]) == r.headers["x-trace-id"]


def test_a_gate_reason_that_quotes_the_model_is_not_sent_to_logfire(traces, model):
    sid = new_session()
    traces.clear()
    model.replies = [f"{MARK} is not json", turn()]
    assert tutor(sid).status_code == 200
    assert len(traces.spans("teacher")) == 2
    assert MARK not in dump(traces.spans())


def test_the_backup_model_has_its_own_span(traces, monkeypatch):
    primary = _model(error=_http_error(openai.RateLimitError, 429, MARK))
    backup = _model(replies=[turn(text="From backup.")])
    monkeypatch.setattr(teacher_mod, "teacher_chat_model",
                        lambda provider=None, model=None: backup if provider else primary)
    sid = new_session()
    traces.clear()
    r = tutor(sid)
    assert r.json()["text"] == "From backup."
    assert [attrs(s)["outcome"] for s in traces.spans("teacher_backup")] == ["ok"]
    assert traces.agent("teacher_backup")
    assert traces.spans("teacher")
    assert all(failed_with(s, "RateLimitError") for s in traces.spans("teacher"))
    assert MARK not in dump(traces.spans())


def _judge_models(monkeypatch):
    scorer = _model(replies=[json.dumps({"score": 0, "reason": f"{MARK}-judge"})] * 3)
    stronger = _model(replies=[json.dumps({"passed": False, "reason": f"{MARK}-judge"})] * 3)
    monkeypatch.setattr(llm, "teacher_chat_model",
                        lambda provider=None, model=None: stronger if provider else scorer)


def test_a_run_and_a_submit_have_sandbox_and_judge_spans_kept_out_of_langsmith(
        traces, monkeypatch):
    _judge_models(monkeypatch)
    sid = new_session()
    traces.clear()
    r = run(sid)
    root = assert_one_trace(traces, r, "POST /agent/sessions/{session_id}/action")
    assert [s for s in traces.spans() if s is not root and "sandbox" in s.name], \
        [s.name for s in traces.spans()]
    assert traces.agent() == []

    traces.clear()
    r = submit(sid)
    assert r.status_code == 200, r.text
    assert_one_trace(traces, r, "POST /agent/sessions/{session_id}/submit")
    assert traces.spans("judge_scorer") and traces.spans("jev_pressure")
    sent = {s.name for s in traces.agent()}
    assert not {n for n in sent if n.startswith(("judge", "jev", "POST", "GET"))}, sent


class _Stream:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter([])

    def get_final_message(self):
        return self.response


def _fake_lesson_models(monkeypatch):
    """The orchestrator asks for one tool (diagnose), which makes its own model call, then stops."""
    usage = SimpleNamespace(input_tokens=11, output_tokens=7,
                            cache_read_input_tokens=0, cache_creation_input_tokens=0)
    replies = [
        SimpleNamespace(stop_reason="tool_use", usage=usage, content=[
            ToolUseBlock(type="tool_use", id="t1", name="diagnose", input={})]),
        SimpleNamespace(stop_reason="end_turn", usage=usage, content=[
            TextBlock(type="text", text=f"{MARK}-done")]),
    ]
    fake = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: _Stream(replies.pop(0))))
    monkeypatch.setattr(autonomous_mod, "get_client", lambda: fake)
    gap = json.dumps({"target_concept_id": "c1", "suggested_difficulty": 1, "confidence": 1.0,
                      "rationale": f"{MARK}-gap"})
    # Faked at the SDK client, so the span may sit at any level above it.
    asked = SimpleNamespace(stop_reason="end_turn", usage=usage,
                            content=[TextBlock(type="text", text=gap)])
    under = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: _Stream(asked)))
    monkeypatch.setattr(llm, "get_client", lambda: under)
    monkeypatch.setattr(app_mod, "extract_learning_graph", lambda *a, **k: GRAPH)
    # This turn teaches nothing, so its early game is given up. Its threads would still add calls while the test counts.
    monkeypatch.setattr(autonomous_mod, "LessonGame", lambda *a: SimpleNamespace(abandon=lambda: None, claimed=False))
    monkeypatch.setattr(autonomous_mod.lesson_game, "nothing_known", lambda state: False)  # the tutor's own steps, not the short way in


def test_building_a_lesson_traces_each_model_call_and_tool_call_in_both(traces, monkeypatch):
    _fake_lesson_models(monkeypatch)
    r = start_stream()
    assert "event: session_ready" in r.text and '"ok": true' in r.text, r.text
    assert_one_trace(traces, r, "POST /agent/sessions/start_stream")

    def is_model(s):
        return attrs(s).get("model") in (autonomous_mod.AGENT_MODEL, llm.DEFAULT_MODEL)

    def is_tool(s):
        return "model" not in attrs(s) and (
            "diagnose" in s.name or "diagnose" in attrs(s).values())

    for spans in (traces.spans(), traces.agent()):
        assert len([s for s in spans if is_model(s)]) >= 3, [(s.name, attrs(s)) for s in spans]
        assert [s for s in spans if is_tool(s)], [s.name for s in spans]
    sent = json.dumps([attrs(s) for s in traces.agent()])
    assert f"{MARK}-done" in sent and f"{MARK}-gap" in sent
    assert MARK not in dump(traces.spans())


# ---- criteria 3 and 4: who receives what ----

def test_langsmith_gets_the_teacher_loop_with_redacted_prompts_and_replies(traces, model):
    sid = new_session()
    traces.clear()
    model.replies = [turn(text=f"{MARK}-reply?")]
    assert tutor(sid, text=f"{MARK}-asked, mail me at someone@example.com").status_code == 200
    [sent] = traces.agent("teacher")
    assert f"{MARK}-asked" in attrs(sent)["gen_ai.prompt"]
    assert f"{MARK}-reply" in attrs(sent)["gen_ai.completion"]
    assert "someone@example.com" not in dump(traces.agent())
    assert not {s.name for s in traces.agent()} & {"jev_screen", TUTOR_ROOT}

    ids = {s.context.span_id for s in traces.agent()}
    assert ids <= {s.context.span_id for s in traces.spans()}, "Logfire gets every span"
    roots = [s for s in traces.agent()
             if str(attrs(s).get("langsmith.is_root", "")).lower() == "true"]
    assert len(roots) == 1
    for s in traces.agent():
        assert s is roots[0] or (s.parent and s.parent.span_id in ids), f"orphan {s.name}"


def test_no_learner_text_code_prompt_reply_or_key_ever_reaches_logfire(
        traces, model, jev, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", f"{MARK}-key")
    _judge_models(monkeypatch)
    sid = new_session()
    traces.clear()

    # action: code, a test failure message, and a sandbox that breaks
    assert run(sid, f"x = '{MARK}-code'").status_code == 200

    # tutor: a question, a reply, a rejected reply, then a model that crashes
    model.replies = [f"{MARK}-badreply", turn(text=f"{MARK}-reply?")]
    assert tutor(sid, text=f"{MARK}-question").status_code == 200
    model.error = RuntimeError(f"{MARK}-crash")
    assert tutor(sid, text=f"{MARK}-question2").status_code >= 500
    model.error = None

    # submit: the explanation, the judge's words and the tutor's words
    model.replies = [turn(text=f"{MARK}-missing?")]
    r = submit_with(sid, f"I did it because {MARK}-explanation")
    assert r.status_code == 200, r.text

    # chat
    model.replies = [turn(text=f"{MARK}-chatreply?")]
    assert "event: turn_done" in respond(agent_session(), f"{MARK}-answer").text

    def down(*a, **k):
        try:
            raise ConnectionRefusedError(f"{MARK}-sandbox")
        except ConnectionRefusedError as e:
            raise RunUnavailable(f"{MARK}-unavailable") from e

    monkeypatch.setattr(course_mod, "run_tests", down)
    assert run(sid, f"y = '{MARK}-code2'").status_code == 503

    jev.down, jev.cause_text = True, f"{MARK}-jev"
    assert tutor(sid, text=f"{MARK}-question3").status_code == 200

    # a browser report, and a path made of learner text
    assert report(message=f"{MARK}-browser", source=f"{MARK}-source").status_code == 204
    assert client().get(f"/nope/{MARK}-path", headers=hdr()).status_code == 404

    assert len(traces.spans()) > 15
    got = dump(traces.spans())
    assert MARK not in got, got[got.index(MARK) - 400: got.index(MARK) + 100]


def submit_with(sid, explanation):
    return client().post(f"/agent/sessions/{sid}/submit", headers=hdr(), json={
        "action_id": "s-explain", "milestone_id": MS1, "explanation": explanation})


@pytest.mark.parametrize("path", [f"/agent/sessions/{MARK}", "/courses/" + MARK])
def test_the_root_span_is_named_by_the_route_template(traces, path):
    r = client().get(path, headers=hdr())
    name = root_of(traces, r).name
    assert name in ("GET /agent/sessions/{session_id}", "GET /courses/{course_id}")
    assert MARK not in dump(traces.spans())


def test_a_request_rejected_before_routing_never_names_the_raw_path(traces, monkeypatch):
    monkeypatch.setattr(guards, "DEMO_TOKEN", "fake")
    r = tutor(MARK)
    assert r.status_code == 401
    assert root_of(traces, r).name.startswith("POST ")
    assert MARK not in dump(traces.spans())


def test_a_streamed_chat_reply_is_one_trace_that_ends_with_the_stream(traces, model):
    r = respond(agent_session())
    assert "event: turn_done" in r.text
    assert_one_trace(traces, r, "POST /agent/sessions/{session_id}/respond_stream")
    assert traces.spans("teacher") and traces.agent("teacher")


# ---- criterion 5: browser errors ----

def report(headers=None, **body):
    body = {"trace_id": "0123456789abcdef" * 2, "kind": "error", "message": "boom",
            "source": "page.js:1", **body}
    return client().post("/client-errors", json=body, headers=headers or hdr())


@pytest.mark.parametrize("kind", ["error", "promise", "request"])
def test_a_browser_error_is_one_fallback_event_with_the_pages_trace_id(traces, log, kind):
    r = report(kind=kind, message="x is undefined for someone@example.com")
    assert r.status_code == 204 and r.content == b""
    [row] = rows(log)
    assert (row["step"], row["outcome"], row["reason"]) == ("browser", "fallback", kind)
    assert row["trace_id"] == "0123456789abcdef" * 2
    assert "x is undefined" in row["detail"] and "someone@example.com" not in row["detail"]
    assert client().get("/health").json()["errors_6h"] == 0
    assert [e["step"] for e in failure_events(traces)] == ["browser"]


@pytest.mark.parametrize("bad", ["", "a" * 31, "a" * 33, "g" * 32, "someone@example.com"])
def test_a_trace_id_that_is_not_32_hex_characters_is_dropped(traces, log, bad):
    assert report(trace_id=bad).status_code == 204
    [row] = rows(log)
    assert row["trace_id"] == "" or (TRACE.fullmatch(row["trace_id"]) and row["trace_id"] != bad)


def test_long_browser_fields_are_cut_and_a_body_over_4kb_is_refused(traces, log):
    assert report(message="m " * 800, source="s" * 800).status_code == 204
    assert 0 < len(one(log, "fallback")["detail"]) <= 300
    assert report(message="m" * 5000).status_code == 413
    assert len(rows(log)) == 1


def test_more_than_20_browser_reports_a_minute_from_one_client_get_429(traces, log):
    who = {"x-forwarded-for": "10.197.0.1"}
    assert [report(headers=who).status_code for _ in range(20)] == [204] * 20
    assert report(headers=who).status_code == 429
    assert len(rows(log)) == 20
    assert report(headers={"x-forwarded-for": "10.197.0.2"}).status_code == 204


def test_browser_reports_stop_at_200_an_hour_whatever_address_they_claim(traces, log, monkeypatch):
    monkeypatch.setattr(app_mod, "client_errors_total", guards.RateLimiter(max_per_hour=200))
    codes = [report(headers={"x-forwarded-for": f"10.198.0.{n}"}).status_code for n in range(201)]
    assert codes == [204] * 200 + [429]
    assert len(rows(log)) == 200


# Runs in the page's own context, before the page script: remembers its error listeners, gives
# every reply an X-Trace-Id, and can make the Run request fail.
SHIM = """
var __listeners = {};
window.addEventListener = (type, fn) => { (__listeners[type] = __listeners[type] || []).push(fn); };
var __trace = "1".repeat(32), __fail = "";
const __fetch = fetch;
fetch = async (url, opts) => {
  const r = await __fetch(url, opts);
  const headers = { get: n => n.toLowerCase() === "x-trace-id" ? __trace : null };
  if (__fail && /\\/action$/.test(url)) {
    if (__fail === "network") throw new TypeError("Failed to fetch");
    return { ...r, ok: false, status: 500, headers, json: async () => ({ detail: "broke" }) };
  }
  return { ...r, headers };
};
"""
FIRE = """
const fireError = () => {
  const error = new Error("kaboom");
  const e = { type: "error", message: "kaboom", error, filename: "page.js", lineno: 1, colno: 1,
              preventDefault() {} };
  if (window.onerror) window.onerror("kaboom", "page.js", 1, 1, error);
  (__listeners.error || []).forEach(f => f(e));
};
const fireRejection = () => {
  const e = { type: "unhandledrejection", reason: new Error("nope"), preventDefault() {} };
  if (window.onunhandledrejection) window.onunhandledrejection(e);
  (__listeners.unhandledrejection || []).forEach(f => f(e));
};
const sent = () => page.calls.filter(c => c.url.endsWith("/client-errors"));
"""
node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def play(scenario):
    parser = _Parser()
    parser.feed(HTML)
    server = {"view": app_mod._course(COURSE).public_view(),
              "run": {"result": {"failures": []}, "tests_passed": 5, "tests_total": 5,
                      "run_count": 1}}
    script = SHIM + "\n" + "\n".join(re.findall(r"<script>(.*?)</script>", HTML, flags=re.S))
    payload = {"tree": _tree(parser.root), "script": script, "server": server,
               "scenario": FIRE + scenario}
    done = subprocess.run(["node", str(DOM)], input=json.dumps(payload), capture_output=True,
                          text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@node
def test_the_page_reports_uncaught_errors_and_rejections_with_the_last_trace_id():
    got = play("""
    await page.open();
    __trace = "2".repeat(32);
    await page.click("run");
    fireError(); await page.tick();
    fireRejection(); await page.tick();
    return sent();
    """)
    assert [(c["method"], c["body"]["kind"]) for c in got] == [("POST", "error"),
                                                            ("POST", "promise")]
    assert {c["body"]["trace_id"] for c in got} == {"2" * 32}
    assert "kaboom" in got[0]["body"]["message"] and "nope" in got[1]["body"]["message"]


@node
@pytest.mark.parametrize("how", ["500", "network"])
def test_the_page_reports_a_failed_request(how):
    got = play(f"""
    await page.open();
    __fail = "{how}";
    await page.click("run");
    await page.tick();
    return sent();
    """)
    assert [c["body"]["kind"] for c in got] == ["request"]
    assert got[0]["body"]["trace_id"] == "1" * 32


@node
def test_the_page_sends_at_most_five_reports_per_load():
    got = play("""
    await page.open();
    for (let i = 0; i < 12; i++) { fireError(); fireRejection(); }
    await page.tick();
    return sent().length;
    """)
    assert got == 5


# ---- criterion 6: keys, outages, slowness ----

class Outbox:
    """Stands in for the network under the real exporters."""

    def __init__(self):
        self.built: list[tuple[object, str, dict]] = []  # exporter, endpoint, headers
        self.sent: list[tuple[object, list]] = []
        self.block = None
        self.error = None

    def to(self, host):
        return [s for exporter, spans in self.sent for s in spans
                for e, endpoint, _ in self.built if e is exporter and host in endpoint]


@pytest.fixture
def outbox(monkeypatch):
    box = Outbox()
    real_init = OTLPSpanExporter.__init__

    def init(self, *a, **kw):
        bound = inspect.signature(real_init).bind(self, *a, **kw).arguments
        box.built.append((self, bound.get("endpoint"), dict(bound.get("headers") or {})))
        real_init(self, *a, **kw)
        # On the instance, so a background thread that outlives the test still sends nothing.
        self.export = lambda spans: export(self, spans)

    def export(self, spans):
        if box.block is not None:
            box.block.wait(20)
        if box.error is not None:
            raise box.error
        box.sent.append((self, list(spans)))
        return SpanExportResult.SUCCESS

    monkeypatch.setattr(OTLPSpanExporter, "__init__", init)
    yield box
    if box.block is not None:
        box.block.set()


@pytest.mark.parametrize("env", [{}, {"LOGFIRE_TOKEN": "  ", "LANGSMITH_API_KEY": ""}],
                         ids=["missing", "blank"])
def test_without_keys_nothing_is_sent_and_the_app_works(outbox, tracing, monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    tracing.setup()
    sid = new_session()
    r = tutor(sid)
    assert r.status_code == 200 and TRACE.fullmatch(r.headers["x-trace-id"])
    tracing.shutdown()
    assert outbox.built == [] and outbox.sent == []


@pytest.mark.parametrize("token, region", [("pylf_v1_eu_abc", "eu"), ("pylf_v1_us_abc", "us"),
                                           ("some-other-token", "us")])
def test_the_logfire_token_picks_the_endpoint_and_is_the_authorization_header(
        outbox, tracing, monkeypatch, token, region):
    monkeypatch.setenv("LOGFIRE_TOKEN", token)
    tracing.setup()
    [(_, endpoint, headers)] = outbox.built
    assert endpoint == f"https://logfire-{region}.pydantic.dev/v1/traces"
    assert headers == {"Authorization": token}


@pytest.mark.parametrize("base", [None, "https://eu.example.invalid"])
def test_the_langsmith_key_adds_its_exporter(outbox, tracing, monkeypatch, base):
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake-ls-key")
    if base:
        monkeypatch.setenv("LANGSMITH_ENDPOINT", base)
    tracing.setup()
    [(_, endpoint, headers)] = outbox.built
    assert endpoint == f"{base or 'https://api.smith.langchain.com'}/otel/v1/traces"
    assert headers == {"x-api-key": "fake-ls-key", "Langsmith-Project": "learn-faster"}


def test_the_real_exporters_get_the_same_split(outbox, tracing, monkeypatch):
    monkeypatch.setenv("LOGFIRE_TOKEN", "fake-token")
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake-ls-key")
    tracing.setup()
    with tracing.span("plain"):
        with tracing.span("loop", agent=True) as s:
            s.content(prompt=f"{MARK}-p", reply=f"{MARK}-r")
    tracing.shutdown()
    assert sorted(s.name for s in outbox.to("logfire")) == ["loop", "plain"]
    assert [s.name for s in outbox.to("smith")] == ["loop"]
    assert MARK not in dump(outbox.to("logfire"))
    assert attrs(outbox.to("smith")[0])["gen_ai.prompt"] == f"{MARK}-p"


def _both_keys(monkeypatch, tracing):
    monkeypatch.setenv("LOGFIRE_TOKEN", "fake-token")
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake-ls-key")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:9")  # the scorer posts here (#199)
    tracing.setup()


def test_an_outage_at_both_services_breaks_nothing(outbox, tracing, monkeypatch):
    outbox.error = ConnectionError("service down")
    _both_keys(monkeypatch, tracing)
    sid = new_session()
    r = tutor(sid)
    assert r.status_code == 200 and r.json()["text"] == "What did you try?"
    tracing.shutdown()


def test_slow_services_delay_neither_replies_nor_shutdown(outbox, tracing, monkeypatch):
    outbox.block = threading.Event()
    _both_keys(monkeypatch, tracing)
    sid = new_session()
    start = time.monotonic()
    assert tutor(sid).status_code == 200
    for _ in range(5000):  # more than any queue holds: extra spans are dropped, not waited for
        with tracing.span("flood", agent=True):
            pass
    assert time.monotonic() - start < 8
    start = time.monotonic()
    tracing.shutdown()
    assert time.monotonic() - start < 4.5


def test_the_server_sets_tracing_up_at_start_and_flushes_it_at_stop(tmp_path):
    code = """
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace.export import SpanExportResult
def export(self, spans):
    print("SENT", "|".join(s.name for s in spans), flush=True)
    return SpanExportResult.SUCCESS
OTLPSpanExporter.export = export
from fastapi.testclient import TestClient
import src.server.app as app_mod
with TestClient(app_mod.app) as c:
    assert c.get("/health").status_code == 200
print("STOPPED", flush=True)
"""
    env = {"PATH": os.environ["PATH"], "LOGFIRE_TOKEN": "fake-token",
           "ADAPTIVE_LEARNING_STORE_DIR": str(tmp_path / "store")}
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "GET /health" in done.stdout.split("STOPPED")[0], done.stdout


def test_the_old_langsmith_wrap_is_gone_so_nothing_is_traced_twice(monkeypatch):
    wrappers = pytest.importorskip("langsmith.wrappers")
    wrapped = []
    monkeypatch.setattr(wrappers, "wrap_anthropic", lambda c: wrapped.append(c) or c)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-anthropic-key")
    monkeypatch.setattr(llm, "_client", None)
    llm.get_client()
    assert wrapped == []


# ---- criteria 4 and 7: the written notes ----

def _paragraphs(path):
    return (ROOT / path).read_text(encoding="utf-8").split("\n\n")


def test_parked_says_langsmith_text_is_hidden_before_real_learners_join():
    sections = (ROOT / "docs" / "PARKED.md").read_text(encoding="utf-8").split("\n## ")
    assert any("LangSmith" in s and re.search(r"(?i)hid|redact|mask", s)
               and re.search(r"(?i)real (learners|users)", s) for s in sections)


def test_deploy_md_says_langsmith_engine_stays_off_because_it_is_billed():
    assert any("LangSmith Engine" in p and re.search(r"(?i)\boff\b", p)
               and re.search(r"(?i)billed|per run|costs", p) for p in _paragraphs("DEPLOY.md"))


def test_a_failed_span_has_the_error_status_with_the_class_only(traces):
    """LangSmith's error filter reads the status, not our outcome (Codex on PR 206)."""
    from src.harness import tracing
    with pytest.raises(ValueError):
        with tracing.span("teacher", agent=True):
            raise ValueError(MARK)
    with tracing.span("teacher", agent=True):
        pass
    for bad, good in (traces.agent("teacher"), traces.spans("teacher")):
        assert (bad.status.status_code.name, bad.status.description) == ("ERROR", "ValueError")
        assert good.status.status_code.name == "UNSET"
    assert MARK not in dump(traces.spans("teacher"))


def test_langsmith_gets_its_own_names_for_the_run_type_and_the_model(traces):
    """It filters and prices by these, not by our `model` (Codex on PR 206)."""
    from src.harness import tracing
    with tracing.span("loop", agent=True):
        with tracing.span("teacher", agent=True, model="m-1"):
            pass
        with tracing.span("tool:teach", agent=True, tool="teach"):
            pass
    got = {s.name: attrs(s) for s in traces.agent()}
    assert {n: a["langsmith.span.kind"] for n, a in got.items()} == {
        "loop": "chain", "teacher": "llm", "tool:teach": "tool"}
    assert got["teacher"]["gen_ai.request.model"] == "m-1"
    assert "gen_ai.request.model" not in got["loop"]


def test_every_tutor_tool_call_is_a_step_of_the_loop_with_its_answer(traces):
    """The tools came with #201: what the tutor looked up, and what it was refused, is the "why"."""
    from types import SimpleNamespace

    from src.agent.middleware import GateMiddleware
    from src.agent.teacher_state import TeacherState
    from src.agent.tools import TurnTools
    sess = {"state": {"lesson_check": {"criteria": [MARK]}}}
    gate = GateMiddleware(TeacherState(piece_id="p"), tools=TurnTools(sess, kind="lesson"))
    request = SimpleNamespace(model=SimpleNamespace(model_name="m-1"))
    asked = {"name": "ask_check_question", "args": {"question": f"Why {MARK}?"}, "id": "1"}
    for call in (asked, {"name": "teach_next_step", "args": {}, "id": "2"},
                 {"name": "made_up", "args": {}, "id": "3"}):
        gate._run_tool(request, call, 1)
    got = [(s.name, attrs(s)) for s in traces.agent()]
    assert [(n, a["outcome"], a["langsmith.span.kind"]) for n, a in got] == [
        ("tool:ask_check_question", "ok", "tool"), ("tool:teach_next_step", "refused", "tool"),
        ("tool", "refused", "tool")]
    assert MARK in got[0][1]["gen_ai.prompt"] and "has not passed" in got[1][1]["gen_ai.completion"]
    assert "gen_ai.request.model" not in got[0][1]
    assert MARK not in dump(traces.spans())


def test_a_key_that_crosses_the_300_character_cut_of_a_browser_message_is_blanked(traces, log, monkeypatch):
    """Cut first, half the key would no longer be recognised (Codex on PR 206)."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "zq" * 30)
    for before in (240, 270, 295):
        assert report(message="m " * (before // 2) + "zq" * 30, source="").status_code == 204
    details = [r["detail"] for r in rows(log)]
    assert len(details) == 3 and not any("zq" in d or len(d) > 300 for d in details)

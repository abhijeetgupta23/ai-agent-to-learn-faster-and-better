"""Issue #196: every hidden failure is written down with its real reason and a trace id.

Offline: the teacher model, Jev (`llm.ask_jev`), the judge's models and the test runner are
faked; all file state is in tmp_path.

`src.harness.events` is imported inside fixtures, so each test fails on its own until it exists.
"""

import hashlib
import importlib
import itertools
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import openai
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import BaseModel, ValidationError

import src.agent.judge as judge_mod
import src.agent.teacher as teacher_mod
import src.course as course_mod
import src.graph.extractor as extractor_mod
import src.server.app as app_mod
import src.server.guards as guards
import src.server.ops_check as ops_mod
from src import llm
from src.agent import guard_in
from src.checks import RunUnavailable
from src.harness import ExternalCallError, cost
from src.harness import retry as retry_mod
from src.llm import JevError
from src.memory.store import MemoryStore
from src.schemas import (
    ConceptNode, LearnerModel, LearningGraph, Modality, RubricScore, TeacherAction, TeacherTurn, WorkflowStep,
)
from src.server.errors import ErrorLog
from src.server.session_store import MemorySessionStore, StoreUnavailable

ROOT = Path(__file__).resolve().parents[1]
_REAL_ASK_JEV = llm.ask_jev  # no key set, so it fails before any network call
COURSE = "support_bot"
MS1 = "order_status_tool"
TRACE = re.compile(r"[0-9a-f]{32}")
ROW_KEYS = {"at", "trace_id", "session", "path", "step", "outcome", "reason", "detail", "ms"}
LEAKY = "Replace the raise with return ORDERS[order_id]['status']"
_ip = itertools.count(1)
_aid = itertools.count(1)


def turn(action="ask", rung=1, text="What did you try?", feedback=""):
    return json.dumps({"feedback": feedback, "action": action, "rung": rung, "text": text})


class _Model(GenericFakeChatModel):
    """Plays queued replies (then a plain question); `error` makes every call raise it."""

    replies: list = []
    error: object = None

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        if self.error is not None:
            raise self.error
        content = self.replies.pop(0) if self.replies else turn()
        msg = AIMessage(content=content, usage_metadata={
            "input_tokens": 10, "output_tokens": 10, "total_tokens": 20})
        return ChatResult(generations=[ChatGeneration(message=msg)])


def _model(**kw):
    return _Model(messages=iter([]), **{"replies": [], **kw})


class TypeSafeBoom(Exception):
    """Stands for the SDK error underneath a JevError."""


class _Jev:
    def __init__(self):
        self.leak: list = []
        self.injection = 0.0
        self.off_topic = 0.0
        self.down = False
        self.cause_text = "no api key"

    def __call__(self, state, questions):
        if self.down:
            try:
                raise TypeSafeBoom(self.cause_text)
            except TypeSafeBoom as e:
                raise JevError(f"Jev call failed: {e}") from e
        ids = {q.id for q in questions}
        if "gives_fix" in ids:
            return {"gives_fix": self.leak.pop(0) if self.leak else 0.0}
        if "pressure" in ids:
            return {"pressure": 0.0}
        return {"injection": self.injection, "off_topic": self.off_topic}


def _http_error(cls, status, message="boom"):
    resp = httpx.Response(status, request=httpx.Request("POST", "https://example.invalid/v1"))
    return cls(message, response=resp, body=None)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "TYPESAFE_API_KEY",
              "ADAPTIVE_LEARNING_TEACHER_MODEL", "ADAPTIVE_LEARNING_TEACHER_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))
    monkeypatch.setattr(guards, "DEMO_TOKEN", "", raising=False)
    monkeypatch.setattr(app_mod, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(app_mod.rate_limiter, "check", lambda ip: True)
    monkeypatch.setattr(app_mod.run_limiter, "check", lambda ip: True)
    monkeypatch.setattr(app_mod, "STORE", MemorySessionStore(), raising=False)
    monkeypatch.setattr(app_mod, "store", MemoryStore(str(tmp_path / "memory")))
    monkeypatch.setattr(app_mod, "ERRORS", ErrorLog(tmp_path / "errors.jsonl"))

    def fake_runner(files, submission_file, content, *, runs=3, timeout=60, **kw):
        return 37 * runs, 37 * runs, []

    monkeypatch.setattr(course_mod, "run_tests", fake_runner)

    real = retry_mod.call_with_retries  # retry, but never sleep
    monkeypatch.setattr(teacher_mod, "call_with_retries",
                        lambda fn, *, label, **kw: real(fn, label=label, sleep=lambda s: None))


@pytest.fixture(autouse=True)
def model(monkeypatch):
    m = _model()
    monkeypatch.setattr(teacher_mod, "teacher_chat_model", lambda *a, **k: m)
    return m


@pytest.fixture(autouse=True)
def jev(monkeypatch):
    j = _Jev()
    monkeypatch.setattr(llm, "ask_jev", j)
    return j


@pytest.fixture
def events():
    return importlib.import_module("src.harness.events")


@pytest.fixture
def log(events, monkeypatch, tmp_path):
    store = events.EventStore(tmp_path / "events.sqlite")
    monkeypatch.setattr(events, "EVENTS", store)
    return store


def rows(log, **kw):
    return log.recent(limit=1000, **kw)


def one(log, outcome="failed"):
    found = rows(log, outcome=outcome)
    assert len(found) == 1, rows(log)
    return found[0]


def client():
    return TestClient(app_mod.app, raise_server_exceptions=False)


def hdr(**extra):
    return {"x-forwarded-for": f"10.96.{next(_ip) % 250}.{next(_ip) % 250}", **extra}


def new_session():
    r = client().post(f"/courses/{COURSE}/sessions", json={"user_id": "learner-196"}, headers=hdr())
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def run(sid, code="x = 1"):
    return client().post(f"/agent/sessions/{sid}/action", headers=hdr(), json={
        "action": "run", "course_id": COURSE, "milestone_id": MS1, "code": code,
        "action_id": f"run-{next(_aid)}"})


def tutor(sid, kind="message", text="why does it fail?"):
    return client().post(f"/agent/sessions/{sid}/tutor", headers=hdr(), json={
        "action_id": f"t-{next(_aid)}", "milestone_id": MS1, "kind": kind, "text": text})


def submit(sid):
    return client().post(f"/agent/sessions/{sid}/submit", headers=hdr(), json={
        "action_id": f"s-{next(_aid)}", "milestone_id": MS1,
        "explanation": "I look the order up so an unknown id fails loudly."})


def agent_session(sid="s196"):
    app_mod.STORE[sid] = {
        "mode": "agent", "user_id": "u", "domain_id": "d", "cost_usd": 0.0,
        "state": {"learner": LearnerModel(user_id="u", domain_id="d"), "steps_taught": 0}}
    return sid


def respond(sid, notes="my answer"):
    return client().post(f"/agent/sessions/{sid}/respond_stream", headers=hdr(),
                         json={"correct": False, "notes": notes, "typed": True})


def start_stream():
    return client().post("/agent/sessions/start_stream", headers=hdr(), json={
        "user_id": "u", "domain_id": "d", "source_text": "text", "domain_title": "D"})


GRAPH = LearningGraph(domain_id="d", domain_title="D", source_hash="h", edges=[],
                      nodes=[ConceptNode(concept_id="c1", name="C1", description="x", difficulty=1)])


@pytest.fixture
def temp_route():
    """Add a throwaway route to the app; removed after the test."""
    paths = []

    def add(path, fn):
        paths.append(path)
        app_mod.app.get(path)(fn)

    yield add
    app_mod.app.router.routes[:] = [
        r for r in app_mod.app.router.routes if getattr(r, "path", "") not in paths]


# ---- criterion 1: the trace id ----

def test_every_response_has_its_own_trace_id_header():
    ids = [client().get(p).headers.get("x-trace-id") for p in ["/health", "/courses", "/nope"] * 5]
    assert all(i and TRACE.fullmatch(i) for i in ids), ids
    assert len(set(ids)) == len(ids)


def test_unhandled_exception_response_still_has_a_trace_id(temp_route):
    def boom():
        raise RuntimeError("boom")

    temp_route("/__boom_196", boom)
    r = client().get("/__boom_196")
    assert r.status_code == 500
    assert TRACE.fullmatch(r.headers.get("x-trace-id", ""))


def test_rejected_request_has_a_trace_id(monkeypatch):
    monkeypatch.setattr(guards, "DEMO_TOKEN", "fake")
    r = tutor("whatever")
    assert r.status_code == 401
    assert TRACE.fullmatch(r.headers.get("x-trace-id", ""))


def test_a_trace_id_sent_by_the_client_is_ignored():
    sent = "a" * 32
    got = client().get("/health", headers={"X-Trace-Id": sent}).headers["x-trace-id"]
    assert TRACE.fullmatch(got) and got != sent


def test_trace_id_is_readable_in_a_plain_route(events, temp_route):
    temp_route("/__trace_196", lambda: {"id": events.trace_id()})
    r = client().get("/__trace_196")
    assert r.json()["id"] == r.headers["x-trace-id"]


def test_trace_id_is_readable_in_the_stream_and_its_teacher_thread(events, monkeypatch):
    seen = {}

    def record_answer(learner, t, store):
        seen["stream"] = events.trace_id()
        return learner

    def teacher(ts, message, context="", **kw):
        seen["worker"] = events.trace_id()
        return TeacherTurn(feedback="", action=TeacherAction.ask, rung=1, text="Why?")

    monkeypatch.setattr(app_mod, "update_learner_model", record_answer)
    monkeypatch.setattr(app_mod, "run_teacher_turn", teacher)
    sid = agent_session()
    sess = app_mod.STORE.get(sid)
    sess["state"]["current_step"] = WorkflowStep(
        step_number=1, concept_id="c1", modality=Modality.SOCRATIC, objective="o",
        pedagogy_principle="p")
    app_mod.STORE[sid] = sess
    r = respond(sid)
    assert "event: teacher_turn" in r.text, r.text
    assert seen == {"stream": r.headers["x-trace-id"], "worker": r.headers["x-trace-id"]}


def test_trace_id_is_readable_in_the_kickoff_worker_threads(events, monkeypatch):
    seen = {}

    def extract(*a, **k):
        seen["graph"] = events.trace_id()
        return GRAPH

    def agent(state, message, emit):
        seen["agent"] = events.trace_id()

    monkeypatch.setattr(app_mod, "extract_learning_graph", extract)
    monkeypatch.setattr(app_mod, "run_agent_turn", agent)
    r = start_stream()
    assert "event: session_ready" in r.text, r.text
    assert seen == {"graph": r.headers["x-trace-id"], "agent": r.headers["x-trace-id"]}


# ---- criterion 2: record ----

def test_record_saves_a_row_and_writes_one_json_line_to_stdout(events, log, capfd):
    tid = "0123456789abcdef" * 2
    with events.scope(trace_id=tid, path="/x", session_id="sess-secret-1"):
        events.record("sandbox", "failed", "RunUnavailable", "box died", ms=12)
    out = capfd.readouterr().out
    lines = [json.loads(x) for x in out.splitlines() if '"sandbox"' in x]
    assert len(lines) == 1
    row = one(log)
    for got in (row, lines[0]):
        assert ROW_KEYS <= set(got)
        assert got["trace_id"] == tid and got["path"] == "/x"
        assert got["session"] == hashlib.sha256(b"sess-secret-1").hexdigest()[:12]
        assert (got["step"], got["outcome"], got["reason"]) == ("sandbox", "failed", "RunUnavailable")
        assert got["detail"] == "box died" and got["ms"] == 12
        assert datetime.fromisoformat(got["at"]).utcoffset() == timedelta(0)
    assert "sess-secret-1" not in out + json.dumps(row)


def test_session_is_empty_when_unknown(events, log):
    with events.scope(trace_id="f" * 32, path="/x"):
        events.record("request", "failed", "E")
    assert one(log)["session"] == ""


def test_a_nested_scope_restores_the_outer_values(events):
    with events.scope(trace_id="a" * 32):
        with events.scope(trace_id="b" * 32):
            assert events.trace_id() == "b" * 32
        assert events.trace_id() == "a" * 32


def test_recent_is_newest_first_and_filters(events, log):
    for tid, step, outcome in (("a" * 32, "first", "failed"), ("b" * 32, "second", "fallback"),
                               ("a" * 32, "third", "failed")):
        with events.scope(trace_id=tid):
            events.record(step, outcome, "E")
    assert [r["step"] for r in log.recent()] == ["third", "second", "first"]
    assert [r["step"] for r in log.recent(limit=1)] == ["third"]
    assert [r["step"] for r in log.recent(outcome="fallback")] == ["second"]
    assert [r["step"] for r in log.recent(trace_id="a" * 32)] == ["third", "first"]
    assert log.count_failed_since(1) == 2


# ---- criterion 3 ----

@pytest.mark.parametrize("outcome", ["ok", "blocked", "FAILED", ""])
def test_any_other_outcome_raises_value_error(events, log, outcome):
    with pytest.raises(ValueError):
        events.record("request", outcome, "E")
    assert rows(log) == []


# ---- criterion 4: the places that record ----

def assert_row(row, response, step, outcome, sid=None):
    assert (row["step"], row["outcome"]) == (step, outcome), row
    assert row["trace_id"] == response.headers["x-trace-id"]
    if sid is not None:
        assert row["session"] == hashlib.sha256(sid.encode()).hexdigest()[:12]


def test_input_screen_that_cannot_run_is_a_failed_input_check(log, jev):
    sid = new_session()
    jev.down = True
    r = tutor(sid)
    assert r.status_code == 200 and r.json()["text"] == guard_in.TRY_AGAIN_REPLY
    row = one(log)
    assert_row(row, r, "input_check", "failed", sid)
    assert row["reason"] == "TypeSafeBoom" and "no api key" in row["detail"]
    assert "tutor" in row["path"]
    assert len(rows(log)) == 1


def test_missing_jev_key_is_recorded_with_the_real_reason(log, monkeypatch):
    monkeypatch.setattr(llm, "ask_jev", _REAL_ASK_JEV)
    sid = new_session()
    r = tutor(sid)
    assert r.json()["text"] == guard_in.TRY_AGAIN_REPLY
    row = one(log)
    assert_row(row, r, "input_check", "failed", sid)
    assert row["reason"] == "TypeSafeError" and "API key" in row["detail"]


@pytest.mark.parametrize("answer", [{"injection": math.nan, "off_topic": 0.0}, {}],
                         ids=["bad-probability", "missing-answer"])
def test_unusable_input_screen_answer_is_a_failed_input_check(log, monkeypatch, answer):
    sid = new_session()
    monkeypatch.setattr(llm, "ask_jev", lambda state, qs: answer)
    r = tutor(sid)
    assert r.json()["text"] == guard_in.TRY_AGAIN_REPLY
    row = one(log)
    assert_row(row, r, "input_check", "failed", sid)
    assert row["reason"]


def test_input_screen_failure_on_the_chat_stream_is_recorded(log, jev):
    sid = agent_session()
    jev.down = True
    r = respond(sid)
    assert guard_in.TRY_AGAIN_REPLY.split("'")[0] in r.text
    assert_row(one(log), r, "input_check", "failed", sid)


def test_exhausted_teacher_attempts_record_a_fallback_listing_each_gate(log, model):
    sid = new_session()
    help_too_early = turn("help", 5, "Do this.")
    model.replies = ["not json", turn()]  # an earlier turn with one rejected attempt
    assert tutor(sid).status_code == 200
    assert rows(log) == []  # it recovered: nothing to record
    model.replies = [help_too_early] * 3
    r = tutor(sid)
    assert r.json()["text"] == "Run your code and tell me what you see first."
    row = one(log, "fallback")
    assert_row(row, r, "teacher_gate", "fallback", sid)
    assert row["detail"].count("try_first") == 3 and "shape" not in row["detail"]
    assert len(rows(log)) == 1


def test_backup_teacher_model_records_a_fallback(log, monkeypatch):
    primary = _model(error=_http_error(openai.RateLimitError, 429))
    backup = _model(replies=[turn(text="From backup.")])
    monkeypatch.setattr(teacher_mod, "teacher_chat_model",
                        lambda provider=None, model=None: backup if provider else primary)
    sid = new_session()
    r = tutor(sid)
    assert r.status_code == 200 and r.json()["text"] == "From backup."
    row = one(log, "fallback")
    assert_row(row, r, "teacher_model", "fallback", sid)
    assert row["reason"] == "RateLimitError"
    assert len(rows(log)) == 1


def test_leak_check_that_cannot_run_records_a_fallback(log, jev, model):
    sid = new_session()
    run(sid)
    jev.down = True
    model.replies = [turn("help", 1, LEAKY), turn("help", 1, LEAKY)]
    r = tutor(sid, "stuck")
    assert r.json()["text"] == teacher_mod.SAFE_HINT
    found = [x for x in rows(log) if x["step"] == "leak_check"]
    assert found and all(x["outcome"] == "fallback" for x in found)
    assert found[0]["trace_id"] == r.headers["x-trace-id"]
    assert any(x["reason"] == "TypeSafeBoom" for x in found)
    assert rows(log, outcome="failed") == []


def test_two_leaking_hints_record_one_fallback(log, jev, model):
    sid = new_session()
    run(sid)
    jev.leak = [0.9, 0.9]
    model.replies = [turn("help", 1, LEAKY), turn("help", 1, LEAKY)]
    r = tutor(sid, "stuck")
    assert r.json()["text"] == teacher_mod.SAFE_HINT
    assert_row(one(log, "fallback"), r, "leak_check", "fallback", sid)
    assert len(rows(log)) == 1
    assert LEAKY not in json.dumps(rows(log))


def test_one_leaking_hint_that_is_retried_successfully_records_nothing(log, jev, model):
    sid = new_session()
    run(sid)
    jev.leak = [0.9, 0.0]
    model.replies = [turn("help", 1, LEAKY), turn("help", 1, "Which id is missing?")]
    assert tutor(sid, "stuck").json()["text"] == "Which id is missing?"
    assert rows(log) == []


def test_judge_unavailable_on_submit_records_one_failed_judge_row(log, monkeypatch):
    class GraderDown(Exception):
        pass

    def stronger(*a, **k):
        raise GraderDown("grader offline")

    monkeypatch.setattr(judge_mod, "default_teacher",
                        lambda *a, **k: RubricScore(score=4, reason="r"))
    monkeypatch.setattr(judge_mod, "default_stronger", stronger)
    sid = new_session()
    run(sid)
    r = submit(sid)
    assert r.status_code == 503 and app_mod.REVIEWER_BUSY in r.text
    row = one(log)
    assert_row(row, r, "judge", "failed", sid)
    assert row["reason"] == "GraderDown" and "grader offline" in row["detail"]


def test_run_unavailable_records_one_failed_sandbox_row(log, monkeypatch):
    def down(*a, **k):
        try:
            raise ConnectionRefusedError("provider refused")
        except ConnectionRefusedError as e:
            raise RunUnavailable("Run unavailable: the sandbox failed") from e

    monkeypatch.setattr(course_mod, "run_tests", down)
    sid = new_session()
    r = run(sid)
    assert r.status_code == 503 and "the sandbox failed" in r.text
    row = one(log)
    assert_row(row, r, "sandbox", "failed", sid)
    assert row["reason"] == "ConnectionRefusedError" and "provider refused" in row["detail"]


class _BrokenStore(MemorySessionStore):
    def _down(self):
        try:
            raise sqlite3.OperationalError("disk I/O error")
        except sqlite3.OperationalError as e:
            raise StoreUnavailable("saving failed") from e

    def get(self, session_id):
        self._down()

    def ping(self):
        self._down()


@pytest.mark.parametrize("call", [
    lambda: client().get("/agent/sessions/abc", headers=hdr()),
    lambda: tutor("abc"),
    lambda: run("abc"),
    start_stream,
], ids=["reload", "tutor", "run", "start_stream"])
def test_store_unavailable_records_one_failed_session_store_row(log, monkeypatch, call):
    monkeypatch.setattr(app_mod, "STORE", _BrokenStore())
    r = call()
    assert r.status_code == 503 and app_mod.SAVING_DOWN in r.text
    row = one(log)
    assert_row(row, r, "session_store", "failed")
    assert row["reason"] == "OperationalError" and "disk I/O error" in row["detail"]


def test_teacher_error_sent_as_a_502_records_one_failed_request_row(log, model):
    sid = new_session()
    model.error = _http_error(openai.AuthenticationError, 401, "bad credentials")
    r = tutor(sid)
    assert r.status_code == 502
    row = one(log)
    assert_row(row, r, "request", "failed", sid)
    assert row["reason"] == "AuthenticationError" and "bad credentials" in row["detail"]


@pytest.mark.parametrize("error, reason", [
    (RuntimeError("kaboom-marker"), "RuntimeError"),
    (ExternalCallError("teacher", 3, True, TimeoutError("kaboom-marker")), "TimeoutError"),
], ids=["plain", "external"])
def test_an_sse_error_event_records_one_failed_request_row(log, monkeypatch, error, reason):
    def down(*a, **k):
        raise error

    monkeypatch.setattr(app_mod, "run_teacher_turn", down)
    sid = agent_session()
    r = respond(sid)
    assert "event: error" in r.text
    row = one(log)
    assert_row(row, r, "request", "failed", sid)
    assert row["reason"] == reason and "kaboom-marker" in row["detail"]


def test_a_kickoff_stream_error_records_one_failed_request_row(log, monkeypatch):
    def down(*a, **k):
        raise KeyError("missing-thing")

    monkeypatch.setattr(app_mod, "extract_learning_graph", down)
    r = start_stream()
    assert "event: error" in r.text
    row = one(log)
    assert_row(row, r, "request", "failed")
    assert row["reason"] == "KeyError"


def test_an_unhandled_500_records_one_failed_request_row(log, temp_route):
    def boom():
        raise ZeroDivisionError("nope")

    temp_route("/__boom_row_196", boom)
    r = client().get("/__boom_row_196")
    assert r.status_code == 500
    row = one(log)
    assert (row["step"], row["reason"], row["path"]) == (
        "request", "ZeroDivisionError", "/__boom_row_196")
    assert TRACE.fullmatch(row["trace_id"])


def test_successful_requests_and_client_mistakes_record_nothing(log):
    sid = new_session()
    assert run(sid).status_code == 200
    assert tutor(sid).status_code == 200
    assert tutor("unknown-session").status_code == 404
    assert client().get("/nope").status_code == 404
    assert rows(log) == []


# ---- criterion 5: reason and detail ----

def test_reason_is_the_deepest_cause(events, log):
    try:
        try:
            try:
                raise ConnectionResetError("socket closed")
            except ConnectionResetError as a:
                raise KeyError("mid") from a
        except KeyError as b:
            raise RuntimeError("outer") from b
    except RuntimeError as e:
        events.failure("request", "failed", e)
    row = one(log)
    assert row["reason"] == "ConnectionResetError" and row["detail"] == "socket closed"


def test_reason_of_an_external_call_error_is_its_cause(events, log):
    events.failure("request", "failed", ExternalCallError("llm", 3, True, TimeoutError("slow")))
    row = one(log)
    assert row["reason"] == "TimeoutError" and row["detail"] == "slow"


def test_detail_is_at_most_300_characters(events, log):
    events.failure("request", "failed", RuntimeError("z " * 1000))
    assert 0 < len(one(log)["detail"]) <= 300


def test_detail_is_redacted_and_secret_env_values_are_replaced(events, log, monkeypatch, capfd):
    secrets = {"SOME_VENDOR_KEY": "plainvalue-key-111", "OPS_CHECK_TOKEN": "plainvalue-token-222",
               "WEBHOOK_SECRET": "plainvalue-secret-333"}
    for k, v in secrets.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("EMPTY_KEY", "")
    text = "failed for someone@example.com using " + " and ".join(secrets.values())
    events.failure("request", "failed", RuntimeError(text))
    row = one(log)
    out = capfd.readouterr().out
    for leaked in [*secrets.values(), "someone@example.com"]:
        assert leaked not in row["detail"] and leaked not in out
    assert row["detail"].count("[key]") == 3
    assert row["detail"].startswith("failed for [EMAIL] using ")


def test_a_secret_cut_by_the_length_limit_does_not_survive(events, log, monkeypatch):
    monkeypatch.setenv("LONG_API_KEY", "Q7" * 40)
    events.failure("request", "failed", RuntimeError("x" * 270 + " " + "Q7" * 40))
    assert "Q7Q7" not in one(log)["detail"]


def test_validation_error_detail_has_locations_and_types_only(events, log):
    class Reply(BaseModel):
        rung: int
        text: str

    try:
        Reply.model_validate({"rung": "MODEL-OUTPUT-MARKER"})
    except ValidationError as e:
        try:
            raise ValueError(str(e)) from e
        except ValueError as outer:
            events.failure("request", "failed", outer)
    row = one(log)
    assert row["reason"] == "ValidationError"
    for part in ("rung", "int_parsing", "text", "missing"):
        assert part in row["detail"]
    assert "MODEL-OUTPUT-MARKER" not in row["detail"]


# ---- criterion 6 ----

@pytest.mark.parametrize("kind", ["injection", "off_topic"])
def test_a_blocked_message_records_nothing(log, jev, kind):
    sid = new_session()
    setattr(jev, kind, 0.95)
    r = tutor(sid)
    assert r.status_code == 200
    assert r.json()["text"] in (guard_in.INJECTION_REPLY, guard_in.OFF_TOPIC_REPLY)
    r2 = respond(agent_session())
    assert "event: turn_done" in r2.text
    assert rows(log) == []


# ---- criterion 7: storage ----

def test_rows_live_in_events_sqlite_under_the_store_dir(events, tmp_path):
    store_dir = tmp_path / "vol"
    env = {**os.environ, "ADAPTIVE_LEARNING_STORE_DIR": str(store_dir)}
    code = "from src.harness import events; events.record('request', 'failed', 'E')"
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    path = store_dir / "events.sqlite"
    assert path.is_file()
    assert path.read_bytes().startswith(b"SQLite format 3")
    assert [r["reason"] for r in events.EventStore(path).recent()] == ["E"]


def _row(at, step, outcome="failed"):
    return {"at": at.isoformat(), "trace_id": "a" * 32, "session": "", "path": "/x", "step": step,
            "outcome": outcome, "reason": "E", "detail": "", "ms": None}


def test_rows_older_than_30_days_are_deleted(events, tmp_path):
    now = datetime.now(timezone.utc)
    path = tmp_path / "old.sqlite"
    first = events.EventStore(path)
    first.add(_row(now - timedelta(days=31), "too_old"))
    first.add(_row(now - timedelta(days=29), "kept"))
    later = events.EventStore(path)
    later.add(_row(now, "new"))
    assert [r["step"] for r in later.recent()] == ["new", "kept"]


def test_a_store_that_cannot_be_written_never_breaks_and_stdout_still_gets_the_line(
        events, monkeypatch, tmp_path, capfd, jev):
    (tmp_path / "a_file").write_text("not a folder")
    broken = events.EventStore(tmp_path / "a_file" / "events.sqlite")
    monkeypatch.setattr(events, "EVENTS", broken)
    sid = new_session()
    jev.down = True
    r = tutor(sid)
    assert r.status_code == 200 and r.json()["text"] == guard_in.TRY_AGAIN_REPLY
    out = capfd.readouterr().out
    assert any('"input_check"' in line for line in out.splitlines())
    assert client().get("/health").status_code == 200


# ---- criterion 8: /health ----

def errors_6h():
    body = client().get("/health").json()
    assert body["status"] == "ok"
    return body["errors_6h"]


def test_health_counts_a_failure_that_looked_like_a_normal_reply(log, jev):
    sid = new_session()
    assert errors_6h() == 0
    jev.down = True
    assert tutor(sid).status_code == 200
    assert errors_6h() == 1


def test_health_does_not_count_fallbacks_or_old_failures(events, log):
    events.record("teacher_model", "fallback", "E")
    log.add(_row(datetime.now(timezone.utc) - timedelta(hours=7), "old"))
    assert errors_6h() == 0
    events.record("request", "failed", "E")
    assert errors_6h() == 1


def test_health_still_counts_what_only_the_error_log_has(log):
    app_mod.ERRORS.record("/x", 500, "E")
    assert errors_6h() == 1


def test_health_counts_a_502_once(log, model):
    sid = new_session()
    model.error = _http_error(openai.AuthenticationError, 401)
    assert tutor(sid).status_code == 502
    assert errors_6h() == 1


def test_health_counts_a_stream_error_once(log, monkeypatch):
    def down(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(app_mod, "run_teacher_turn", down)
    assert "event: error" in respond(agent_session()).text
    assert errors_6h() == 1


def test_health_counts_a_store_outage_on_kickoff_once(log, monkeypatch):
    monkeypatch.setattr(app_mod, "STORE", _BrokenStore())
    assert start_stream().status_code == 503
    # The existing log counts this one itself; the event must not add to it.
    logged = app_mod.ERRORS.count_since(6)
    assert logged >= 1 and errors_6h() == logged


def test_health_counts_an_unhandled_exception_once(log, temp_route):
    def boom():
        raise RuntimeError("x")

    temp_route("/__boom_count_196", boom)
    client().get("/__boom_count_196")
    assert errors_6h() == 1


# ---- criterion 9: /ops/llm-check ----

TEACHER_ID = "vendor/teacher-model-196"


@pytest.fixture
def ops(monkeypatch):
    """A fresh router (fresh call limit); the other models answer."""
    monkeypatch.setenv("OPS_CHECK_TOKEN", "ops-fake")
    monkeypatch.setenv("ADAPTIVE_LEARNING_TEACHER_MODEL", TEACHER_ID)
    monkeypatch.setattr(llm, "DEFAULT_MODEL", "model-tutor")
    monkeypatch.setattr(llm, "JUDGE_MODEL", "model-judge")
    monkeypatch.setattr(llm, "CHART_MODEL", "model-chart")
    monkeypatch.setattr(extractor_mod, "EXTRACT_MODEL", "model-extract")
    down: set = set()

    def ping(model_id):
        if model_id in down:
            raise RuntimeError("provider text MARKER")
        return "hi"

    monkeypatch.setattr(llm, "ping", ping)

    def get():
        app = FastAPI()
        app.include_router(ops_mod.make_router())
        return TestClient(app, raise_server_exceptions=False).get(
            "/ops/llm-check", headers={"x-ops-token": "ops-fake"})

    get.down = down
    return get


@pytest.fixture
def teacher_factory(monkeypatch, model):
    """The one model factory the teacher uses, faked wherever it is looked up."""
    built = []

    def build(provider=None, model_name=None, **kw):
        built.append((provider, model_name or kw.get("model")))
        return model

    monkeypatch.setattr(llm, "teacher_chat_model", build)
    monkeypatch.setattr(teacher_mod, "teacher_chat_model", build)
    return built


def test_ping_jev_asks_one_question(monkeypatch):
    asked = []

    def ask(state, questions, **kw):
        asked.append(questions)
        return {q.id: 0.0 for q in questions}

    monkeypatch.setattr(llm, "ask_jev", ask)
    assert llm.ping_jev() is None
    assert len(asked) == 1 and len(asked[0]) == 1


def test_ping_jev_raises_on_failure(jev):
    jev.down = True
    ping = llm.ping_jev
    with pytest.raises(Exception):
        ping()


def test_ping_teacher_uses_the_teachers_main_model(teacher_factory):
    assert isinstance(llm.ping_teacher(), str)
    assert teacher_factory and all(p in (None, "openrouter") for p, _ in teacher_factory)


def test_ping_teacher_raises_and_does_not_try_the_backup(teacher_factory, model):
    model.error = _http_error(openai.AuthenticationError, 401)
    ping = llm.ping_teacher
    with pytest.raises(Exception) as e:
        ping()
    assert llm.ping_error_class(e.value) == "auth"
    assert all(p != "anthropic" for p, _ in teacher_factory)


def test_ping_error_class_labels_a_missing_jev_key_as_missing_key(monkeypatch):
    monkeypatch.setattr(llm, "ask_jev", _REAL_ASK_JEV)
    ping = llm.ping_jev
    with pytest.raises(Exception) as e:
        ping()
    assert llm.ping_error_class(e.value) == "missing_key"


def test_ping_error_class_labels_a_config_error_as_missing_key():
    assert llm.ping_error_class(llm.ConfigError("OPENROUTER_API_KEY is not set")) == "missing_key"


def test_ops_check_passes_when_jev_and_the_teacher_answer(ops, teacher_factory, monkeypatch):
    asked = []
    monkeypatch.setattr(llm, "ask_jev",
                        lambda s, qs, **k: asked.append(1) or {q.id: 0.0 for q in qs})
    r = ops()
    assert r.status_code == 200, r.text
    assert asked and teacher_factory


def test_ops_check_lists_jev_under_jev_with_a_safe_label(ops, teacher_factory, jev):
    jev.down = True
    jev.cause_text = "provider text MARKER"
    r = ops()
    assert r.status_code == 503
    assert set(r.json()["failing"]) == {"jev"}
    assert re.fullmatch(r"[a-z_]+", r.json()["failing"]["jev"])
    assert "MARKER" not in r.text


def test_ops_check_lists_the_teacher_under_its_model_id(ops, teacher_factory, model):
    model.error = _http_error(openai.AuthenticationError, 401, "provider text MARKER")
    r = ops()
    assert r.status_code == 503
    assert r.json()["failing"] == {TEACHER_ID: "auth"}
    assert "MARKER" not in r.text


def test_ops_check_one_failure_does_not_stop_the_others(ops, teacher_factory, model, jev):
    ops.down.add("model-tutor")
    jev.down = True
    model.error = _http_error(openai.AuthenticationError, 401)
    r = ops()
    assert r.status_code == 503
    assert set(r.json()["failing"]) == {"model-tutor", "jev", TEACHER_ID}


def test_ops_check_labels_missing_keys(ops, monkeypatch):
    monkeypatch.setattr(llm, "ask_jev", _REAL_ASK_JEV)
    monkeypatch.setattr(teacher_mod, "teacher_chat_model", llm.teacher_chat_model)
    r = ops()
    assert r.status_code == 503
    assert r.json()["failing"] == {"jev": "missing_key", TEACHER_ID: "missing_key"}


# ---- criterion 10: no feature switch ----

def test_failures_are_recorded_with_no_feature_switch(log, jev):
    jev.down = True
    tutor(new_session())
    assert len(rows(log)) == 1

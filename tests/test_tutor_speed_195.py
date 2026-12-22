"""Story #195: the tutor replies in seconds and the logs say where the time goes.

Offline: every model is fake, the clock is fake, no key and no waiting. Jev is faked at
`llm.jev_client_and_model`, below `ask_jev`, so a timing line may be written at either level.
"""

import importlib
import json
import logging
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

import src.agent.teacher as teacher_mod
import src.server.app as app_mod
import src.server.guards as guards
from src import llm
from src.agent import judge as judge_mod
from src.agent.teacher import run_teacher_turn, teach_with_leak_check
from src.agent.teacher_state import TeacherState
from src.harness import ExternalCallError, call_with_retries, cost
from src.harness import retry as retry_mod
from src.schemas import (
    JudgeRubric, LearnerModel, Modality, Workflow, WorkflowStep,
)
from src.server.session_store import MemorySessionStore

ROOT = Path(__file__).resolve().parents[1]
LOGGER = "learnfaster.timing"
STEP_LINE = re.compile(r"step=(\S+) model=(\S+) ms=(\d+) outcome=(ok|timeout|error:\w+|rejected)")
TURN_LINE = re.compile(r"turn=(\S+) total_ms=(\d+)")

FREE = "vendor/fake-free:free"
BACKUP = "fake-claude-backup"


# ---- fakes ----

class _Clock:
    """Stands still (bar a hair per reading) until a fake model 'takes' time."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        self.now += 1e-7
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(time, "perf_counter", c)
    monkeypatch.setattr(time, "monotonic", c)
    try:
        timing = importlib.import_module("src.harness.timing")
    except ImportError:
        return c  # the feature is missing; the test fails on its own assertions
    for name in ("perf_counter", "monotonic"):
        if hasattr(timing, name):
            monkeypatch.setattr(timing, name, c)
    return c


class _Model(GenericFakeChatModel):
    """Each call takes the next item of `script`: a reply text or an exception to raise."""

    model_name: str = FREE
    script: list = []
    calls: list = []
    clock: object = None
    seconds: float = 0.0

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        self.calls.append(1)
        if self.clock is not None:
            self.clock.advance(self.seconds)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, BaseException):
            raise item
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=item))])


def _model(*script, name=FREE, clock=None, seconds=0.0):
    return _Model(messages=iter([]), model_name=name, script=list(script), calls=[],
                  clock=clock, seconds=seconds)


def _turn(action="ask", rung=1, text="What did you try?"):
    return json.dumps({"feedback": "", "action": action, "rung": rung, "text": text})


def _request():
    return httpx.Request("POST", "https://example.invalid/v1")


def _status_error(cls, status, message="boom"):
    return cls(message, response=httpx.Response(status, request=_request()), body=None)


def _openai_timeout():
    return openai.APITimeoutError(request=_request())


TIMEOUTS = {
    "httpx_read": lambda: httpx.ReadTimeout("slow"),
    "openai": _openai_timeout,
    "anthropic": lambda: anthropic.APITimeoutError(request=_request()),
    "builtin": lambda: TimeoutError("slow"),
}


class _Jev:
    def __init__(self):
        self.leak = 0.0
        self.error = None
        self.calls = []

    def system_one(self, state, questions, model):
        self.calls.append(set(questions))
        if self.error is not None:
            raise self.error
        nouls = {q: SimpleNamespace(noul=self.leak if q == "gives_fix" else 0.0) for q in questions}
        return SimpleNamespace(nouls=nouls, usage=None, model=None)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "TYPESAFE_API_KEY",
              "ADAPTIVE_LEARNING_TEACHER_MODEL", "ADAPTIVE_LEARNING_TEACHER_PROVIDER",
              "STRONGER_MODEL", "JUDGE_BORDERLINE_BAND"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))
    monkeypatch.setattr(guards, "DEMO_TOKEN", "", raising=False)
    monkeypatch.setattr(app_mod, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(app_mod.rate_limiter, "check", lambda ip: True)
    monkeypatch.setattr(app_mod, "STORE", MemorySessionStore())
    monkeypatch.setattr(app_mod, "update_learner_model", lambda learner, turn, store: learner)
    real = retry_mod.call_with_retries
    monkeypatch.setattr(teacher_mod, "call_with_retries",
                        lambda fn, *, label, **kw: real(fn, label=label, sleep=lambda s: None))


@pytest.fixture(autouse=True)
def _capture(monkeypatch, caplog):
    monkeypatch.setattr(logging.getLogger(LOGGER), "propagate", True)
    caplog.set_level(logging.INFO, logger=LOGGER)


@pytest.fixture
def jev(monkeypatch):
    j = _Jev()
    monkeypatch.setattr(llm, "jev_client_and_model", lambda model: (j, model))
    return j


@pytest.fixture
def models(monkeypatch):
    """What the teacher builds: models[None] is the default, models["anthropic"] the backup."""
    built = {}
    monkeypatch.setattr(teacher_mod, "teacher_chat_model",
                        lambda provider=None, model=None: built[provider])
    return built


def _messages(caplog):
    return [r.getMessage() for r in caplog.records if r.name == LOGGER]


def _steps(caplog):
    """(label, model, ms, outcome) of every step line, in order."""
    out = []
    for msg in _messages(caplog):
        if msg.startswith("step="):
            m = STEP_LINE.fullmatch(msg)
            assert m, f"badly formed timing line: {msg!r}"
            out.append((m[1], m[2], int(m[3]), m[4]))
    return out


def _turn_lines(caplog):
    out = []
    for msg in _messages(caplog):
        if msg.startswith("turn="):
            m = TURN_LINE.fullmatch(msg)
            assert m, f"badly formed turn line: {msg!r}"
            out.append((m[1], int(m[2])))
    return out


def _state():
    s = TeacherState(piece_id="p1")
    s.record_run()
    return s


# ---- AC1: one line per model call ----

def test_timed_logs_label_model_milliseconds_and_ok(clock, caplog):
    timing = importlib.import_module("src.harness.timing")
    with timing.timed("some_step", "some-model"):
        clock.advance(2.5)
    [(label, model, ms, outcome)] = _steps(caplog)
    assert (label, model, outcome) == ("some_step", "some-model", "ok")
    assert 2500 <= ms < 2600


def test_timed_logs_the_error_type_only_and_reraises(clock, caplog):
    timing = importlib.import_module("src.harness.timing")
    with pytest.raises(ValueError):
        with timing.timed("some_step", "some-model"):
            raise ValueError("SECRET-DETAIL sk-test-not-a-real-key")
    assert [s[3] for s in _steps(caplog)] == ["error:ValueError"]
    assert "SECRET-DETAIL" not in caplog.text and "not-a-real-key" not in caplog.text


@pytest.mark.parametrize("kind", TIMEOUTS)
def test_timed_logs_every_kind_of_timeout_as_timeout(kind, clock, caplog):
    timing = importlib.import_module("src.harness.timing")
    exc = TIMEOUTS[kind]()
    with pytest.raises(type(exc)):
        with timing.timed("some_step", "some-model"):
            raise exc
    assert [s[3] for s in _steps(caplog)] == ["timeout"]


def test_a_teacher_attempt_writes_one_line_with_its_model(models, clock, caplog):
    models[None] = _model(_turn(), clock=clock, seconds=1.5)
    run_teacher_turn(_state(), "I'm stuck")
    [(_, model, ms, outcome)] = _steps(caplog)
    assert (model, outcome) == (FREE, "ok")
    assert 1500 <= ms < 1600


def test_a_gate_re_ask_is_logged_as_rejected_then_ok(models, caplog):
    models[None] = _model("not json", _turn())
    run_teacher_turn(_state(), "I'm stuck")
    assert [s[3] for s in _steps(caplog)] == ["rejected", "ok"]


def test_every_rejected_attempt_gets_its_own_line(models, caplog):
    models[None] = _model("not json")
    run_teacher_turn(_state(), "I'm stuck")
    steps = _steps(caplog)
    assert len(steps) == len(models[None].calls) == 3
    assert [s[3] for s in steps[:2]] == ["rejected", "rejected"]


def test_loading_a_skill_still_logs_one_line_per_model_call(models, caplog):
    models[None] = _model(_turn("load_skill", text="no_such_skill"), _turn())
    run_teacher_turn(_state(), "I'm stuck")
    assert len(_steps(caplog)) == len(models[None].calls) == 2


def test_each_retry_and_the_backup_write_their_own_lines(models, caplog):
    models[None] = _model(_status_error(openai.RateLimitError, 429))
    models["anthropic"] = _model(_turn(), name=BACKUP)
    run_teacher_turn(_state(), "I'm stuck")
    steps = _steps(caplog)
    assert [(s[1], s[3]) for s in steps] == [(FREE, "error:RateLimitError")] * 3 + [(BACKUP, "ok")]
    assert steps[0][0] != steps[-1][0], "the backup needs its own label"


def test_screen_teacher_and_leak_check_each_write_a_line(models, jev, caplog):
    models[None] = _model(_turn("help", 1, "Which value comes back?"))
    sid = _course_session()
    _tutor_state_has_run(sid)
    assert _tutor(sid, "message", "why does it fail?").status_code == 200
    steps = _steps(caplog)
    assert [s[3] for s in steps] == ["ok", "ok", "ok"]
    screen, teacher, leak = steps
    assert "jev" in screen[1] and teacher[1] == FREE and "jev" in leak[1]
    assert len({screen[0], teacher[0], leak[0]}) == 3


def test_a_failing_jev_call_is_logged_as_an_error(models, jev, caplog):
    jev.error = RuntimeError("SECRET-JEV-DETAIL")
    sid = _course_session()
    assert _tutor(sid, "message", "why does it fail?").status_code == 200
    [(_, model, _, outcome)] = _steps(caplog)
    assert "jev" in model and outcome.startswith("error:")
    assert "SECRET-JEV-DETAIL" not in "\n".join(_messages(caplog))


def _judge(monkeypatch, scorer, stronger):
    def build(provider=None, model=None):
        return stronger if provider == "anthropic" else scorer

    monkeypatch.setattr(llm, "teacher_chat_model", build)
    rubric = JudgeRubric(criteria=["it works"], min_score=0, max_score=4, pass_score=3)
    return judge_mod.judge_submission("x = 1", rubric=rubric, hints=[])


def test_judge_scorer_and_stronger_model_each_write_a_line(monkeypatch, jev, clock, caplog):
    scorer = _model('{"score": 3, "reason": "close"}', name="fake-scorer", clock=clock, seconds=2)
    strong = _model('{"passed": true, "reason": "fine"}', name="fake-strong", clock=clock, seconds=3)
    assert _judge(monkeypatch, scorer, strong).decided_by == "stronger"
    lines = {s[1]: s for s in _steps(caplog)}
    assert lines["fake-scorer"][3] == "ok" and 2000 <= lines["fake-scorer"][2] < 2100
    assert lines["fake-strong"][3] == "ok" and 3000 <= lines["fake-strong"][2] < 3100
    assert lines["fake-scorer"][0] != lines["fake-strong"][0]
    assert sum(s[1] in ("fake-scorer", "fake-strong") for s in _steps(caplog)) == 2


def test_a_judge_scorer_timeout_is_logged_as_timeout(monkeypatch, jev, caplog):
    scorer = _model(_openai_timeout(), name="fake-scorer")
    strong = _model('{"passed": false, "reason": "no"}', name="fake-strong")
    _judge(monkeypatch, scorer, strong)
    outcomes = [(s[1], s[3]) for s in _steps(caplog) if s[1].startswith("fake-")]
    assert outcomes == [("fake-scorer", "timeout"), ("fake-strong", "ok")]


def test_log_lines_never_hold_learner_text_code_keys_or_model_output(models, jev, monkeypatch,
                                                                     caplog):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key-SENTINELKEY")
    models[None] = _model(
        "SENTINELBADREPLY",
        _status_error(openai.RateLimitError, 429, "SENTINELPROVIDER"),
        _turn("help", 2, "SENTINELOUTPUT"),
    )
    teach_with_leak_check(_state(), "SENTINELLEARNER", "SENTINELCODE = 1",
                          context="SENTINELCONTEXT")
    assert _steps(caplog)
    assert "SENTINEL" not in "\n".join(_messages(caplog))
    assert all(not r.exc_info for r in caplog.records if r.name == LOGGER)


def test_the_running_app_prints_timing_lines_to_stderr_with_no_switch_to_turn_on():
    """AC1 and AC6: a bare environment, nothing configured but the app's own start-up."""
    code = (
        "import logging, src.server.app\n"
        "from src.harness.timing import timed\n"
        "with timed('smoke', 'fake-model'):\n    pass\n"
        "print(logging.getLogger('learnfaster.timing').propagate)\n"
    )
    env = {"PATH": "/usr/bin:/bin"}
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert len(re.findall(r"step=smoke model=fake-model ms=\d+ outcome=ok", done.stderr)) == 1
    assert done.stdout.strip() == "False"


# ---- AC2: the request timeout ----

def _timeout_and_retries(model):
    if type(model).__name__ == "ChatAnthropic":
        return model.default_request_timeout, model.max_retries
    return model.request_timeout, model.max_retries


def test_the_teacher_timeout_defaults_to_20_seconds():
    assert llm.TEACHER_TIMEOUT_SECONDS == 20


@pytest.mark.parametrize("provider", ["openrouter", "anthropic"])
def test_teacher_chat_models_have_the_timeout_and_no_sdk_retries(provider, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-openrouter-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-anthropic-key")
    assert _timeout_and_retries(llm.teacher_chat_model(provider)) == (20, 0)


@pytest.mark.parametrize("call", ["scorer", "stronger"])
def test_the_judges_model_clients_have_the_timeout_and_no_sdk_retries(call, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-openrouter-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-anthropic-key")
    seen = []

    def reply(model, system, user, schema):
        seen.append(_timeout_and_retries(model))
        return SimpleNamespace(passed=True)

    monkeypatch.setattr(judge_mod, "_reply_json", reply)  # no call leaves the machine
    rubric = JudgeRubric(criteria=["it works"])
    if call == "scorer":
        judge_mod.default_teacher("x = 1", rubric)
    else:
        judge_mod.default_stronger("x = 1", rubric, "borderline")
    assert seen == [(20, 0)]


def test_the_timeout_is_listed_in_parked_as_a_placeholder():
    text = (ROOT / "docs" / "PARKED.md").read_text(encoding="utf-8")
    assert "TEACHER_TIMEOUT_SECONDS" in text


# ---- AC3: a timeout is not retried ----

@pytest.mark.parametrize("kind", TIMEOUTS)
def test_a_timeout_is_not_retried(kind):
    calls, sleeps = [], []
    exc = TIMEOUTS[kind]()

    def slow():
        calls.append(1)
        raise exc

    with pytest.raises(ExternalCallError) as e:
        call_with_retries(slow, label="llm:teacher", sleep=sleeps.append)
    assert len(calls) == 1 and sleeps == []
    assert e.value.transient is True and e.value.attempts == 1 and e.value.cause is exc


@pytest.mark.parametrize("make", [
    lambda: httpx.ConnectTimeout("cannot connect"),
    lambda: _status_error(openai.RateLimitError, 429),
    lambda: _status_error(openai.InternalServerError, 503),
    lambda: _status_error(anthropic.RateLimitError, 429),
    lambda: openai.APIConnectionError(request=_request()),
], ids=["connect_timeout", "openai_429", "openai_503", "anthropic_429", "connection_error"])
def test_other_transient_errors_keep_their_retries(make):
    calls, sleeps = [], []

    def flaky():
        calls.append(1)
        raise make()

    with pytest.raises(ExternalCallError):
        call_with_retries(flaky, label="llm:teacher", sleep=sleeps.append)
    assert len(calls) == 3 and sleeps == [1.0, 2.0]


@pytest.mark.parametrize("kind", TIMEOUTS)
def test_a_timed_out_teacher_goes_straight_to_the_backup(kind, models, clock, caplog):
    models[None] = _model(TIMEOUTS[kind](), clock=clock, seconds=20)
    models["anthropic"] = _model(_turn(text="From backup."), name=BACKUP, clock=clock, seconds=4.1)
    assert run_teacher_turn(_state(), "I'm stuck").text == "From backup."
    assert len(models[None].calls) == 1 and len(models["anthropic"].calls) == 1
    first, second = _steps(caplog)
    assert (first[1], first[3]) == (FREE, "timeout") and 20000 <= first[2] < 20100
    assert (second[1], second[3]) == (BACKUP, "ok") and 4100 <= second[2] < 4200


def test_if_the_backup_times_out_too_each_model_is_called_once(models, caplog):
    models[None] = _model(_openai_timeout())
    models["anthropic"] = _model(anthropic.APITimeoutError(request=_request()), name=BACKUP)
    with pytest.raises(ExternalCallError) as e:
        run_teacher_turn(_state(), "I'm stuck")
    assert e.value.transient is True
    assert len(models[None].calls) == 1 and len(models["anthropic"].calls) == 1
    assert [s[3] for s in _steps(caplog)] == ["timeout", "timeout"]


# ---- AC4: one line per finished turn ----

def _course_session():
    r = TestClient(app_mod.app).post("/courses/support_bot/sessions",
                                     json={"user_id": "learner-195"})
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def _tutor_state_has_run(sid):
    """Help is only allowed after a Run; record one on the saved piece."""
    sess = app_mod.STORE.get(sid)
    sess["teacher_state"].record_run()
    app_mod.STORE[sid] = sess


def _tutor(sid, kind, text="", action_id="a1"):
    return TestClient(app_mod.app, raise_server_exceptions=False).post(
        f"/agent/sessions/{sid}/tutor",
        json={"action_id": action_id, "milestone_id": "order_status_tool", "kind": kind,
              "text": text})


def test_a_finished_tutor_turn_logs_its_route_and_total_time(models, jev, clock, caplog):
    models[None] = _model(_turn(), clock=clock, seconds=3)
    sid = _course_session()
    assert _tutor(sid, "message", "why does it fail?").status_code == 200
    [(route, total)] = _turn_lines(caplog)
    assert "tutor" in route and sid not in route
    assert 3000 <= total < 3200


def test_a_fixed_reply_tutor_turn_is_still_a_finished_turn(models, jev, caplog):
    jev.error = TimeoutError("slow")  # the screen is down: a fixed reply, no teacher model
    sid = _course_session()
    assert _tutor(sid, "message", "why does it fail?").status_code == 200
    assert len(_turn_lines(caplog)) == 1


def _step(n, cid):
    return WorkflowStep(step_number=n, concept_id=cid, modality=Modality.SOCRATIC,
                        objective=f"learn {cid}", pedagogy_principle="interleaving")


def _lesson_session():
    plan = Workflow(target_concept_id="c2", modality=Modality.SOCRATIC,
                    steps=[_step(1, "c1"), _step(2, "c2")], rationale="r")
    app_mod.STORE["lesson195"] = {
        "mode": "agent", "user_id": "u", "domain_id": "d", "cost_usd": 0.0,
        "state": {"learner": LearnerModel(user_id="u", domain_id="d"), "last_workflow": plan,
                  "steps_taught": 1, "current_step": plan.steps[0]},
    }


def _respond(**body):
    return TestClient(app_mod.app, raise_server_exceptions=False).post(
        "/agent/sessions/lesson195/respond_stream", json=body)


def test_a_finished_lesson_turn_logs_its_route_and_total_time(models, jev, clock, caplog):
    models[None] = _model(_turn(), clock=clock, seconds=5)
    _lesson_session()
    r = _respond(correct=False, notes="my answer", typed=True)
    assert "event: turn_done" in r.text
    [(route, total)] = _turn_lines(caplog)
    assert ("respond" in route or "lesson" in route) and "lesson195" not in route
    assert 5000 <= total < 5200
    assert FREE in [s[1] for s in _steps(caplog)]  # the worker thread's calls are logged too


def test_advancing_to_the_next_lesson_step_logs_a_turn_line(jev, clock, monkeypatch, caplog):
    def teach(name, args, state, emit):
        clock.advance(7)
        step = state["last_workflow"].steps[1]
        state["steps_taught"], state["current_step"] = step.step_number, step
        emit("artifact", {"step": step.model_dump(mode="json"),
                          "artifact": {"type": "reading", "title": "t", "body": "b",
                                       "key_takeaways": ["k"]}})
        return {"status": "delivered_to_learner"}

    monkeypatch.setattr(app_mod, "_execute_tool", teach)
    _lesson_session()
    r = _respond(correct=True, notes="")
    assert "event: turn_done" in r.text
    [(_, total)] = _turn_lines(caplog)
    assert 7000 <= total < 7200

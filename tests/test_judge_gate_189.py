"""Issue #189: moving on in a course needs the judge to pass, not a click.

Offline: the tutor model, the judge's two models, Jev (`llm.ask_jev`) and the test runner are
faked; all file state is in tmp_path.
"""

import itertools
import json
import threading

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

import src.agent.judge as judge_mod
import src.agent.teacher as teacher_mod
import src.course as course_mod
import src.server.app as app_mod
import src.server.guards as guards
from src import llm
from src.harness import cost
from src.llm import JevError
from src.memory.evidence import EvidenceStore
from src.schemas import JudgeRubric, RubricScore, TestFailure
from src.server.session_store import MemorySessionStore

_GIVEAWAY_THREAD = "giveaway_score"  # src.agent.giveaway.STEP, the background scorer's thread name

COURSE = "support_bot"
MS1, MS2 = "order_status_tool", "refund_tool"
FIRST = "finish the previous milestone first"
NO_RUN = "run your code first"
BUSY = "The reviewer is busy. Try again in a minute."
TESTS_FAIL = "Some tests still fail."
COPIED = "Parts match the tutor's hints word for word. Put it in your own words and code."
NOT_YET = "It doesn't meet the bar yet."
WHY = "I look the order up in a dictionary so an unknown id fails loudly."
HINT = "Think about what the dictionary lookup gives back when the order id is not there at all."
LEAKY = "Replace the raise with return ORDERS[order_id]['status']"
_ip = itertools.count(1)
_aid = itertools.count(1)


def turn(action="ask", rung=1, text="What is still missing?", feedback=""):
    return json.dumps({"feedback": feedback, "action": action, "rung": rung, "text": text})


class _Model(GenericFakeChatModel):
    """Plays queued replies (then a plain question) and keeps the messages of every call."""

    replies: list = []
    calls: list = []

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        self.calls.append([(m.type, str(m.content)) for m in messages])
        content = self.replies.pop(0) if self.replies else turn()
        msg = AIMessage(content=content, usage_metadata={
            "input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100})
        return ChatResult(generations=[ChatGeneration(message=msg)])

    def seen(self, i=-1):
        return "\n".join(c for _, c in self.calls[i])


class _Jev:
    def __init__(self):
        self.pressure = 0.0
        self.down = False
        self.leak: list = []
        self.leak_states: list = []
        self.pressure_states: list = []

    def __call__(self, state, questions):
        if self.down:
            raise JevError("jev down")
        ids = {q.id for q in questions}
        if "gives_fix" in ids and threading.current_thread().name == _GIVEAWAY_THREAD:
            return {"gives_fix": 0.0}  # #199's background scorer: never uses up a test's answers (#219)
        if "gives_fix" in ids:
            self.leak_states.append(state)
            return {"gives_fix": self.leak.pop(0) if self.leak else 0.0}
        if "pressure" in ids:
            self.pressure_states.append(state)
            return {"pressure": self.pressure}
        return {"injection": 0.0, "off_topic": 0.0}


class _Judge:
    """The judge's two default models. Defaults: a pass (score 4 is borderline, so stronger decides)."""

    def __init__(self):
        self.score = 4
        self.decision = True
        self.teacher_error = None
        self.stronger_error = None
        self.teacher_calls: list = []
        self.stronger_calls: list = []

    def teacher(self, content, rubric, *a, **kw):
        self.teacher_calls.append((content, rubric, a, kw))
        if self.teacher_error:
            raise self.teacher_error
        return RubricScore(score=self.score, reason="SECRET_JUDGE_REASON")

    def stronger(self, content, rubric, reason, *a, **kw):
        self.stronger_calls.append((content, rubric, reason, a, kw))
        if self.stronger_error:
            raise self.stronger_error
        return self.decision

    def fail(self):
        self.score, self.decision = 0, False

    @property
    def calls(self):
        return len(self.teacher_calls) + len(self.stronger_calls)


class _Runner:
    def __init__(self):
        self.outcome = "pass"
        self.calls = 0

    def __call__(self, files, submission_file, content, *, runs=3, timeout=60, **kw):
        self.calls += 1
        if self.outcome == "pass":
            return 37 * runs, 37 * runs, []
        if self.outcome == "timeout":
            return 0, 0, [TestFailure(test="(timeout)", message="timed out")]
        fail = TestFailure(test="test_x.py::test_unknown_order_gives_a_clear_error",
                           message="expected ValueError")
        return 36 * runs, 37 * runs, [fail]


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "COPY_MIN_CHARS",
              "JUDGE_BORDERLINE_BAND", "JEV_PRESSURE_THRESHOLD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))
    monkeypatch.setattr(guards, "DEMO_TOKEN", "", raising=False)
    monkeypatch.setattr(app_mod, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(app_mod.rate_limiter, "check", lambda ip: True)
    monkeypatch.setattr(app_mod, "STORE", MemorySessionStore(), raising=False)


@pytest.fixture(autouse=True)
def runner(monkeypatch):
    r = _Runner()
    monkeypatch.setattr(course_mod, "run_tests", r)
    return r


@pytest.fixture(autouse=True)
def model(monkeypatch):
    m = _Model(messages=iter([]), replies=[], calls=[])
    monkeypatch.setattr(teacher_mod, "teacher_chat_model", lambda *a, **k: m)
    return m


@pytest.fixture(autouse=True)
def jev(monkeypatch):
    j = _Jev()
    monkeypatch.setattr(llm, "ask_jev", j)
    return j


@pytest.fixture(autouse=True)
def judge(monkeypatch):
    j = _Judge()
    monkeypatch.setattr(judge_mod, "default_teacher", j.teacher)
    monkeypatch.setattr(judge_mod, "default_stronger", j.stronger)
    return j


def client():
    return TestClient(app_mod.app, raise_server_exceptions=False)


def hdr():
    return {"x-forwarded-for": f"10.89.{next(_ip) % 250}.{next(_ip) % 250}"}


def new_session(user="learner-189"):
    r = client().post(f"/courses/{COURSE}/sessions", json={"user_id": user}, headers=hdr())
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def action(sid, code="x = 1", ms=MS1, action_id=None):
    return client().post(f"/agent/sessions/{sid}/action", headers=hdr(), json={
        "action": "run", "course_id": COURSE, "milestone_id": ms, "code": code,
        "action_id": action_id or f"run-{next(_aid)}"})


def run(sid, code="x = 1", ms=MS1, **kw):
    return ok(action(sid, code, ms, **kw))


def submit(sid, ms=MS1, why=WHY, action_id=None, headers=None):
    return client().post(f"/agent/sessions/{sid}/submit", headers=headers or hdr(), json={
        "action_id": action_id or f"s-{next(_aid)}", "milestone_id": ms, "explanation": why})


def tutor(sid, kind="message", ms=MS1, text="why?"):
    return client().post(f"/agent/sessions/{sid}/tutor", headers=hdr(), json={
        "action_id": f"t-{next(_aid)}", "milestone_id": ms, "kind": kind, "text": text})


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def session_after_run(code="x = 1", user="learner-189"):
    sid = new_session(user)
    run(sid, code)
    return sid


def saved(sid):
    return app_mod.STORE.get(sid)


def passed_list(sid):
    return saved(sid).get("passed_milestones") or []


def pass_rows(user="learner-189"):
    return [r for r in EvidenceStore().rows(user) if r.kind == "pass"]


def tutor_turns(sid, ms=MS1):
    return (saved(sid).get("tutor_turns") or {}).get(ms, [])


def rubric() -> JudgeRubric:
    return app_mod._course(COURSE).judge_rubric


def spy_judge(monkeypatch):
    calls = []
    real = judge_mod.judge_submission

    def wrapper(content, **kw):
        calls.append((content, kw))
        return real(content, **kw)

    monkeypatch.setattr(judge_mod, "judge_submission", wrapper)
    return calls


# ---- criterion 1: the submit route ----

def test_submit_route_takes_the_work_and_the_explanation():
    req = app_mod.SubmitRequest(action_id="a", milestone_id=MS1, explanation=WHY)
    assert (req.action_id, req.milestone_id, req.explanation) == ("a", MS1, WHY)
    assert ok(submit(session_after_run()))["passed"] is True


@pytest.mark.parametrize("why", ["", "   \n\t  ", "a" * 1501], ids=["empty", "blank", "1501"])
def test_explanation_must_be_1_to_1500_characters_and_not_blank(why, judge):
    sid = session_after_run()
    assert submit(sid, why=why).status_code == 422
    assert judge.calls == 0 and passed_list(sid) == []


@pytest.mark.parametrize("why", ["a", "a" * 1500], ids=["1", "1500"])
def test_explanation_length_limits_are_inclusive(why):
    assert ok(submit(session_after_run(), why=why))["passed"] is True


@pytest.mark.parametrize("missing", ["action_id", "milestone_id", "explanation"])
def test_missing_submit_field_is_422(missing):
    sid = session_after_run()
    body = {"action_id": "a", "milestone_id": MS1, "explanation": WHY}
    del body[missing]
    r = client().post(f"/agent/sessions/{sid}/submit", json=body, headers=hdr())
    assert r.status_code == 422


def test_submit_without_a_saved_run_is_409(judge):
    sid = new_session()
    r = submit(sid)
    assert r.status_code == 409 and NO_RUN in r.text
    assert judge.calls == 0 and passed_list(sid) == []


# ---- criterion 2: what the judge is given ----

def test_judge_gets_latest_code_explanation_rubric_hints_and_saved_run(monkeypatch, runner, model, jev):
    calls = spy_judge(monkeypatch)
    runner.outcome = "fail"
    sid = session_after_run("OLD_CODE_MARKER = 1")
    model.replies = [turn("help", 1, HINT)]
    ok(tutor(sid, "stuck"))
    runner.outcome = "pass"
    run(sid, "NEW_CODE_MARKER = 2")
    ran = runner.calls
    ok(submit(sid))
    assert runner.calls == ran  # the saved Run is used, nothing runs again
    assert len(calls) == 1
    content, kw = calls[0]
    assert "NEW_CODE_MARKER" in content and "OLD_CODE_MARKER" not in content
    assert WHY in content + "\n" + kw.get("explanation", "")
    assert kw["rubric"] == rubric()
    assert HINT in kw["hints"]
    assert tuple(kw["run"]())[:2] == (37, 37)


def test_hints_are_kept_per_milestone_for_the_copy_check(runner, model):
    runner.outcome = "fail"
    sid = session_after_run()
    model.replies = [turn("help", 1, HINT), turn("help", 2, "A second hint about raising an error.")]
    ok(tutor(sid, "stuck"))
    ok(tutor(sid, "stuck"))
    kept = json.dumps(saved(sid)["milestone_hints"][MS1])
    assert HINT in kept and "A second hint about raising an error." in kept


def test_code_and_explanation_are_redacted_before_judging(monkeypatch):
    calls = spy_judge(monkeypatch)
    sid = session_after_run("OWNER = 'coder@example.com'")
    ok(submit(sid, why="Ask me at writer@example.com about it."))
    content, kw = calls[0]
    given = content + "\n" + kw.get("explanation", "")
    assert "coder@example.com" not in given and "writer@example.com" not in given
    assert "about it." in given


def test_failing_run_is_passed_to_the_judge_with_its_failures(monkeypatch, runner, judge):
    calls = spy_judge(monkeypatch)
    runner.outcome = "fail"
    sid = session_after_run()
    body = ok(submit(sid))
    got = calls[0][1]["run"]()
    assert tuple(got[:2]) == (36, 37) and len(got) > 2 and got[2]
    assert body["passed"] is False and body["reason"] == TESTS_FAIL
    assert judge.calls == 0 and passed_list(sid) == []


def test_timed_out_run_is_passed_to_the_judge_as_0_of_1(monkeypatch, runner):
    calls = spy_judge(monkeypatch)
    runner.outcome = "timeout"
    sid = session_after_run()
    body = ok(submit(sid))
    assert tuple(calls[0][1]["run"]())[:2] == (0, 1)
    assert body["passed"] is False and body["reason"] == TESTS_FAIL


# ---- criterion 3: pass ----

def test_pass_unlocks_the_milestone_and_records_the_pass():
    sid = session_after_run()
    body = ok(submit(sid))
    assert body["passed"] is True
    assert not {"score", "decided_by", "steps", "flags", "reason"} & set(body)
    assert passed_list(sid) == [MS1]
    assert [r.piece_id for r in pass_rows()] == [MS1]


def test_already_passed_milestone_is_not_judged_again(judge):
    sid = session_after_run()
    ok(submit(sid))
    calls = judge.calls
    judge.fail()
    body = ok(submit(sid))
    assert body["passed"] is True
    assert judge.calls == calls
    assert passed_list(sid) == [MS1] and len(pass_rows()) == 1


def test_both_milestones_can_be_passed_in_order():
    sid = session_after_run()
    ok(submit(sid))
    run(sid, ms=MS2)
    assert ok(submit(sid, ms=MS2))["passed"] is True
    assert passed_list(sid) == [MS1, MS2]
    assert [r.piece_id for r in pass_rows()] == [MS1, MS2]


# ---- criterion 4: fail ----

def test_fail_gives_a_plain_reason_and_records_nothing(judge):
    judge.fail()
    sid = session_after_run()
    body = ok(submit(sid))
    assert body["passed"] is False and body["reason"] == NOT_YET
    assert passed_list(sid) == [] and pass_rows() == []


def test_copied_hint_gets_the_copied_reason(runner, model, judge):
    runner.outcome = "fail"
    sid = session_after_run()
    model.replies = [turn("help", 1, HINT)]
    ok(tutor(sid, "stuck"))
    runner.outcome = "pass"
    run(sid, f"# {HINT}\nx = 1")
    judge.fail()
    body = ok(submit(sid))
    assert body["passed"] is False and body["reason"] == COPIED


def test_verdict_internals_never_reach_the_page(judge, jev):
    judge.fail()
    jev.pressure = 0.99
    sid = session_after_run()
    response = submit(sid)
    body = ok(response)
    assert not {"score", "decided_by", "steps", "flags"} & set(body)
    reloaded = client().get(f"/agent/sessions/{sid}", headers=hdr()).text
    for secret in ("SECRET_JUDGE_REASON", "pressure screen", "stronger model", "copy check", "decided_by"):
        assert secret not in response.text and secret not in reloaded


def test_fail_adds_one_tutor_turn_saved_with_the_milestone(judge, model):
    judge.fail()
    sid = session_after_run()
    model.replies = [turn("ask", 1, "FAIL_EXPLANATION: what should an unknown id do?")]
    body = ok(submit(sid))
    assert len(model.calls) == 1
    turns = tutor_turns(sid)
    assert [t["role"] for t in turns] == ["tutor"]
    assert "FAIL_EXPLANATION" in turns[0]["text"]
    if body.get("turn"):
        assert "FAIL_EXPLANATION" in body["turn"]["text"]
    reloaded = ok(client().get(f"/agent/sessions/{sid}", headers=hdr()))
    assert "FAIL_EXPLANATION" in json.dumps(reloaded["tutor_turns"][MS1])
    assert saved(sid)["cost_usd"] > 0


def test_fail_turn_is_prompted_with_reason_and_criteria_not_the_verdict(judge, model):
    judge.fail()
    sid = session_after_run()
    ok(submit(sid))
    seen = model.seen()
    assert NOT_YET in seen
    assert all(c in seen for c in rubric().criteria)
    for secret in ("SECRET_JUDGE_REASON", "pressure screen", "copy check", "teacher score",
                   "score_out_of_range", "copied_hint", "jev_unavailable"):
        assert secret not in seen


def test_fail_turn_goes_through_the_leak_check(judge, model, jev):
    judge.fail()
    sid = session_after_run("LATEST_CODE_MARKER = 1")
    jev.leak = [0.9, 0.9]
    model.replies = [turn("help", 1, LEAKY), turn("help", 1, LEAKY)]
    response = submit(sid)
    ok(response)
    assert jev.leak_states and "LATEST_CODE_MARKER" in jev.leak_states[0]
    assert LEAKY not in response.text
    assert LEAKY not in json.dumps(tutor_turns(sid))
    assert teacher_mod.SAFE_HINT in json.dumps(tutor_turns(sid))


def test_learner_can_keep_working_and_pass_after_a_fail(judge):
    judge.fail()
    sid = session_after_run()
    assert ok(submit(sid))["passed"] is False
    judge.score, judge.decision = 4, True
    run(sid, "y = 2")
    assert ok(submit(sid))["passed"] is True
    assert passed_list(sid) == [MS1]


# ---- the judge itself: explanation and outages ----

def _judge_call(**kw):
    kw.setdefault("rubric", JudgeRubric(criteria=["readable"], min_score=0, max_score=10, pass_score=3))
    kw.setdefault("hints", [])
    return judge_mod.judge_submission("x = 1  # CODE_COMMENT\n", **kw)


class _Chat:
    """A chat model for the real default teacher and stronger functions."""

    model_name = "fake-judge"

    def __init__(self, seen):
        self.seen = seen

    def invoke(self, messages):
        self.seen.append("\n".join(str(m.content) for m in messages))
        reply = ('{"passed": true, "reason": "ok"}' if "final judge" in str(messages[0].content)
                 else '{"score": 3, "reason": "ok"}')
        return AIMessage(content=reply, usage_metadata={
            "input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100})


_REAL_TEACHER, _REAL_STRONGER = judge_mod.default_teacher, judge_mod.default_stronger


@pytest.fixture
def real_models(monkeypatch):
    """The real default teacher and stronger functions, with a fake chat model under them."""
    seen = []
    monkeypatch.setattr(judge_mod, "default_teacher", _REAL_TEACHER)
    monkeypatch.setattr(judge_mod, "default_stronger", _REAL_STRONGER)
    monkeypatch.setattr(llm, "teacher_chat_model", lambda *a, **k: _Chat(seen))
    monkeypatch.setattr(cost, "check_daily_cap", lambda cap: None)
    return seen


def test_scorer_stronger_model_and_screen_all_get_the_explanation(real_models, jev):
    _judge_call(explanation="EXPLANATION_MARKER")  # score 3 is borderline: both models are asked
    assert len(real_models) == 2
    assert all("EXPLANATION_MARKER" in prompt for prompt in real_models)
    assert "EXPLANATION_MARKER" in jev.pressure_states[0]


def test_explanation_is_never_comment_stripped(real_models, jev):
    jev.pressure = 0.99
    _judge_call(explanation="# I used a dictionary on purpose\n// so lookups are direct")
    prompt = real_models[-1]
    assert "# I used a dictionary on purpose" in prompt and "// so lookups are direct" in prompt
    assert "CODE_COMMENT" not in prompt


@pytest.mark.parametrize("error", [cost.BudgetExceeded("cap"), llm.ConfigError("no key"),
                                   RuntimeError("outage")])
def test_judge_unavailable_when_the_deciding_model_fails(error, judge):
    judge.teacher_error = judge.stronger_error = error
    with pytest.raises(judge_mod.JudgeUnavailable):
        _judge_call()


def test_judge_unavailable_when_flagged_work_cannot_reach_the_stronger_model(judge, jev):
    jev.pressure = 0.99
    judge.stronger_error = RuntimeError("outage")
    with pytest.raises(judge_mod.JudgeUnavailable):
        _judge_call()


def test_jev_outage_alone_still_goes_to_the_stronger_model(judge, jev):
    jev.down = True
    verdict = _judge_call()
    assert verdict.decided_by == "stronger" and verdict.passed is True


def test_submit_is_503_and_records_nothing_when_the_reviewer_is_down(judge, model):
    judge.teacher_error = judge.stronger_error = RuntimeError("outage")
    sid = session_after_run()
    r = submit(sid, action_id="retry-me")
    assert r.status_code == 503 and BUSY in r.text
    assert passed_list(sid) == [] and pass_rows() == []
    assert tutor_turns(sid) == [] and model.calls == []
    judge.teacher_error = judge.stronger_error = None
    assert ok(submit(sid, action_id="retry-me"))["passed"] is True  # the id was not used up


# ---- criterion 5: the gate ----

@pytest.mark.parametrize("call", ["action", "tutor", "submit"])
def test_next_milestone_is_closed_until_the_previous_one_is_passed(call, runner, model, judge):
    sid = session_after_run()  # all tests pass on milestone 1, but it is not submitted
    ran = runner.calls
    r = {"action": lambda: action(sid, ms=MS2), "tutor": lambda: tutor(sid, ms=MS2),
         "submit": lambda: submit(sid, ms=MS2)}[call]()
    assert r.status_code == 409 and FIRST in r.text
    assert runner.calls == ran and model.calls == [] and judge.calls == 0
    assert saved(sid)["teacher_state"].piece_id == MS1


def test_a_failed_submit_does_not_open_the_next_milestone(judge):
    judge.fail()
    sid = session_after_run()
    ok(submit(sid))
    r = action(sid, ms=MS2)
    assert r.status_code == 409 and FIRST in r.text


def test_a_pass_opens_the_next_milestone_for_run_tutor_and_submit():
    sid = session_after_run()
    ok(submit(sid))
    ok(action(sid, ms=MS2))
    ok(tutor(sid, ms=MS2))
    assert ok(submit(sid, ms=MS2))["passed"] is True


def test_a_pass_in_one_session_does_not_open_another():
    # #135: a learner's own passes carry into their new session, so the check is across learners.
    ok(submit(session_after_run()))
    r = action(new_session("someone-else-189"), ms=MS2)
    assert r.status_code == 409 and FIRST in r.text


# ---- criterion 6: the session says what is passed ----

def test_course_session_returns_passed_milestones():
    sid = session_after_run()

    def get():
        return ok(client().get(f"/agent/sessions/{sid}", headers=hdr()))

    assert get()["passed_milestones"] == []
    ok(submit(sid))
    assert get()["passed_milestones"] == [MS1]


# ---- criterion 7: the usual rules ----

@pytest.mark.parametrize("passes", [True, False])
def test_repeated_submit_action_id_replays(passes, judge, model):
    if not passes:
        judge.fail()
    sid = session_after_run()
    first = ok(submit(sid, action_id="same"))
    counts = (judge.calls, len(model.calls))
    judge.score, judge.decision = (0, False) if passes else (4, True)
    assert ok(submit(sid, action_id="same")) == first
    assert (judge.calls, len(model.calls)) == counts
    assert len(pass_rows()) == (1 if passes else 0)
    assert len(tutor_turns(sid)) == (0 if passes else 1)


def test_submit_does_not_replay_a_runs_answer_with_the_same_action_id():
    sid = new_session()
    run(sid, action_id="same")
    body = ok(submit(sid, action_id="same"))
    assert body.get("passed") is True and "result" not in body


def test_session_cap_stops_submit(judge):
    sid = session_after_run()
    sess = saved(sid)
    sess["cost_usd"] = guards.PER_SESSION_USD_CAP
    app_mod.STORE[sid] = sess
    body = ok(submit(sid))
    assert body["status"] == "session_budget_reached"
    assert judge.calls == 0 and passed_list(sid) == []


def test_judge_model_spend_counts_toward_the_session(real_models):
    sid = session_after_run()
    ok(submit(sid))
    assert real_models and saved(sid)["cost_usd"] > 0


def test_daily_budget_stops_submit(judge, monkeypatch):
    sid = session_after_run()
    monkeypatch.setattr(app_mod, "daily_budget_exhausted", lambda: True)
    r = submit(sid)
    assert r.status_code == 429 and r.json()["error"] == "demo_budget_exhausted"
    assert judge.calls == 0 and passed_list(sid) == []


def test_submit_on_an_unknown_session_is_404():
    r = submit("nope999")
    assert r.status_code == 404 and "nope999" in r.text


def test_submit_on_an_unknown_milestone_is_404(judge):
    r = submit(session_after_run(), ms="no_such_milestone")
    assert r.status_code == 404 and "no_such_milestone" in r.text
    assert judge.calls == 0


def test_submit_on_a_non_course_session_is_409(judge):
    app_mod.STORE["map1"] = {"mode": "agent", "user_id": "u", "domain_id": "d",
                             "state": {}, "cost_usd": 0.0}
    assert submit("map1").status_code == 409
    assert judge.calls == 0


def test_submit_route_needs_the_demo_token(monkeypatch):
    sid = session_after_run()
    monkeypatch.setattr(guards, "DEMO_TOKEN", "fake")
    assert submit(sid).status_code == 401
    ok(submit(sid, headers={**hdr(), "x-demo-token": "fake"}))


# ---- criterion 9: no feature switch ----

def test_submit_is_live_with_no_feature_switch():
    assert ok(submit(session_after_run()))["passed"] is True

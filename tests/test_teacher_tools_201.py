"""Issue #201: the teacher picks its next move with tools, gated by code.

Offline: the chat model, the test runner, Jev (`llm.ask_jev`), the judge and the lesson tool are
faked; all file state is in tmp_path. The fake model sees which tools were bound to each call and
can answer with tool calls.
"""

import itertools
import json
import logging

import httpx
import openai
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

import src.agent.judge as judge_mod
import src.agent.teacher as teacher_mod
import src.course as course_mod
import src.server.app as app_mod
import src.server.guards as guards
from src import llm
from src.agent.middleware import SAFE_TURN
from src.harness import cost
from src.harness import retry as retry_mod
from src.memory.evidence import EvidenceStore
from src.schemas import TestFailure
from src.server.session_store import MemorySessionStore

from test_course_tutor_186 import (
    MS1, MS2, _Jev, client, hdr, milestone, new_session, ok, run, saved, tutor, view,
)
from test_lesson_check_192 import (  # noqa: F401  (`lessons` is a fixture)
    NO_TAKEAWAYS, TAKEAWAYS, events, lessons, named, post, seed, state,
)

COURSE_TOOLS = {"latest_run", "latest_code", "learner_history", "offer_review",
                "open_next_milestone", "draw_run_chart"}  # the last one is #131
LESSON_TOOLS = {"ask_check_question", "teach_next_step"}
TIMING = "learnfaster.timing"
FAIL_TEST = "test_unknown_order_gives_a_clear_error"
_call = itertools.count(1)


def turn(action="ask", rung=1, text="What did you try?", feedback=""):
    return json.dumps({"feedback": feedback, "action": action, "rung": rung, "text": text})


def calls(*wanted):
    """One model reply that asks for tools: calls("latest_run") or calls(("name", {args}))."""
    out = []
    for w in wanted:
        name, args = w if isinstance(w, tuple) else (w, {})
        out.append({"name": name, "args": args, "id": f"call-{next(_call)}", "type": "tool_call"})
    return out


class _Model(GenericFakeChatModel):
    """Plays queued replies: a str (TeacherTurn JSON), a list of tool calls, or an exception."""

    replies: list = []
    seen_calls: list = []  # per model call: (bound tool names, messages)
    no_tools_error: object = None  # raised whenever tools are bound

    def bind_tools(self, tools, **kw):
        return self.bind(tools=[getattr(t, "name", None) or t.get("name") for t in tools])

    def _generate(self, messages, *a, **kw):
        bound = list(kw.get("tools") or [])
        self.seen_calls.append((bound, list(messages)))
        if bound and self.no_tools_error is not None:
            raise self.no_tools_error
        item = self.replies.pop(0) if self.replies else turn()
        if isinstance(item, BaseException):
            raise item
        msg = AIMessage(
            content=item if isinstance(item, str) else "",
            tool_calls=item if isinstance(item, list) else [],
            usage_metadata={"input_tokens": 100, "output_tokens": 10, "total_tokens": 110})
        return ChatResult(generations=[ChatGeneration(message=msg)])

    def bound(self, i=0):
        return set(self.seen_calls[i][0])

    def seen(self, i=-1):
        return "\n".join(str(m.content) for m in self.seen_calls[i][1])

    def results(self, name=None):
        """The tool results handed back to the model, as of the last call."""
        return [str(m.content) for m in self.seen_calls[-1][1]
                if m.type == "tool" and (name is None or m.name == name)]


def _model(*replies, **kw):
    return _Model(messages=iter([]), replies=list(replies), seen_calls=[], **kw)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "TYPESAFE_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))
    monkeypatch.setattr(guards, "DEMO_TOKEN", "", raising=False)
    monkeypatch.setattr(app_mod, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(app_mod.rate_limiter, "check", lambda ip: True)
    monkeypatch.setattr(app_mod, "STORE", MemorySessionStore())
    monkeypatch.setattr(app_mod, "update_learner_model", lambda learner, t, store: learner)
    real = retry_mod.call_with_retries
    monkeypatch.setattr(teacher_mod, "call_with_retries",
                        lambda fn, *, label, **kw: real(fn, label=label, sleep=lambda s: None))

    def fake_runner(files, submission_file, content, *, runs=3, timeout=60, **kw):
        if "TIMEOUT" in content:
            return 0, 0, []
        if "PASS" in content:
            return 48 * runs, 48 * runs, []
        fail = TestFailure(test=f"test_x.py::{FAIL_TEST}",
                           message="FIRSTLINE: expected ValueError\nSECONDLINE traceback detail")
        return 41 * runs, 48 * runs, [fail]

    monkeypatch.setattr(course_mod, "run_tests", fake_runner)
    monkeypatch.setattr(llm, "ask_jev", _Jev())


@pytest.fixture
def jev(monkeypatch):
    j = _Jev()
    monkeypatch.setattr(llm, "ask_jev", j)
    return j


@pytest.fixture
def model(monkeypatch):
    m = _model()
    monkeypatch.setattr(teacher_mod, "teacher_chat_model", lambda *a, **k: m)
    return m


@pytest.fixture
def timing(monkeypatch, caplog):
    monkeypatch.setattr(logging.getLogger(TIMING), "propagate", True)
    caplog.set_level(logging.INFO, logger=TIMING)
    return lambda: [r.getMessage() for r in caplog.records if r.name == TIMING]


def course_tools(sess, ms=MS1):
    from src.agent.tools import TurnTools

    return TurnTools(sess, kind="course", milestone=milestone(ms),
                     course=app_mod._course("support_bot"))


def lesson_tools(sess):
    from src.agent.tools import TurnTools

    return TurnTools(sess, kind="lesson")


def play(sess, tools, *replies):
    """One teacher turn over a saved session with scripted replies."""
    m = _model(*replies)
    out = teacher_mod.run_teacher_turn(sess["teacher_state"], "hello", model=m, tools=tools)
    return out, m


def tool_gate_log(sess):
    return [g for g in sess["teacher_state"].gate_log if g.gate == "tool"]


def session(*codes, ms=MS1, user="learner-201"):
    sid = new_session(user)
    for code in codes:
        run(sid, code=code, ms=ms)
    return sid


def use(name, *codes, ms=MS1, passed=None):
    """Call one course tool through a turn; returns (its result text, the tools object, session)."""
    sid = session(*codes, ms=ms)
    sess = saved(sid)
    if passed is not None:
        sess["passed_milestones"] = passed
    tools = course_tools(sess, ms)
    _, m = play(sess, tools, calls(name), turn())
    [result] = m.results(name)
    return result, tools, sess


# ---- criterion 1: real tools on the agent; anything else is refused ----

def test_each_kind_offers_its_named_langchain_tools():
    from langchain_core.tools import BaseTool

    sess = saved(session())
    for tools, names in ((course_tools(sess), COURSE_TOOLS), (lesson_tools(sess), LESSON_TOOLS)):
        built = tools.tools()
        assert all(isinstance(t, BaseTool) for t in built)
        assert {t.name for t in built} == names
        assert tools.effects == []


def test_the_teacher_model_is_given_the_tools_and_reads_their_results():
    sess = saved(session("x = 1"))
    out, m = play(sess, course_tools(sess), calls("latest_run"), turn(text="One test fails."))
    assert m.bound() == COURSE_TOOLS
    assert m.results("latest_run")
    assert out.text == "One test fails."
    assert tool_gate_log(sess) == []


@pytest.mark.parametrize("name", ["set_format", "update_skill_state", "teach_next_step"])
def test_a_tool_outside_the_allow_list_is_refused(name):
    sess = saved(session("x = 1"))
    tools = course_tools(sess)
    out, m = play(sess, tools, calls(name), turn(text="Carry on?"))
    assert out.text == "Carry on?"
    assert tools.effects == []
    assert any(name in g.reason for g in tool_gate_log(sess))


def test_without_tools_the_teacher_binds_none_and_refuses_tool_calls():
    sess = saved(session("x = 1"))
    out, m = play(sess, None, calls("latest_run"), turn(text="Carry on?"))
    assert m.bound() == set() and out.text == "Carry on?"
    assert tool_gate_log(sess)


# ---- criterion 2: the course tools ----

def test_latest_run_reports_counts_first_error_lines_and_run_count():
    result, tools, _ = use("latest_run", *["x = 1"] * 5)
    assert "41" in result and "48" in result and "5" in result
    assert FAIL_TEST in result
    assert "FIRSTLINE" in result and "SECONDLINE" not in result
    assert tools.effects == []


def test_latest_run_is_for_this_milestone_and_the_latest_code_run():
    sid = session("x = 1")
    sess = saved(sid)
    sess["passed_milestones"] = [MS1]
    app_mod.STORE[sid] = sess
    run(sid, code="PASS = 1", ms=MS2)
    run(sid, code="x = 2", ms=MS1)
    sess = saved(sid)
    _, m = play(sess, course_tools(sess, MS1), calls("latest_run"), turn())
    assert "41" in m.results()[0] and FAIL_TEST in m.results()[0]


@pytest.mark.parametrize("name", ["latest_run", "latest_code", "learner_history"])
def test_reading_tools_work_before_any_run(name):
    sess = saved(session())
    out, m = play(sess, course_tools(sess), calls(name), turn(text="Run it first?"))
    assert out.text == "Run it first?"
    [result] = m.results(name)
    assert result and "FIRSTLINE" not in result


def test_latest_code_is_the_latest_redacted_and_capped():
    code = "# mail someone@example.com\nNEW_MARKER = 2\n" + "#" * 5000 + "\nTAIL_MARKER = 1"
    result, _, _ = use("latest_code", "OLD_MARKER = 1", code)
    assert "NEW_MARKER" in result and "OLD_MARKER" not in result
    assert "someone@example.com" not in result
    assert "TAIL_MARKER" not in result and len(result) <= 4100


def test_learner_history_reports_hints_concepts_and_evidence():
    concepts = milestone(MS1).task.skill_ids
    EvidenceStore().add_pass("historian", "earlier-piece", concepts)
    EvidenceStore().add_help("historian", "earlier-piece", concepts, 3)
    sid = session("x = 1", user="historian")
    sess = saved(sid)
    sess["milestone_hints"] = {MS1: ["HINT_GIVEN_EARLIER"]}
    sess["teacher_state"].hints.append("HINT_GIVEN_EARLIER")
    _, m = play(sess, course_tools(sess), calls("learner_history"), turn())
    [result] = m.results("learner_history")
    assert "HINT_GIVEN_EARLIER" in result
    assert all(c in result for c in concepts)


@pytest.mark.parametrize("change", ["rung", "passed", "evidence"])
def test_learner_history_changes_with_the_rung_the_pass_and_the_evidence(change):
    sid = session("x = 1")
    sess = saved(sid)

    def history():
        _, m = play(sess, course_tools(sess), calls("learner_history"), turn())
        return m.results("learner_history")[0]

    sess["teacher_state"].rung_allowed = 1
    before = history()
    if change == "rung":
        sess["teacher_state"].rung_allowed = 4
    elif change == "passed":
        sess["passed_milestones"] = [MS1]
    else:
        EvidenceStore().add_pass("learner-201", "earlier-piece", milestone(MS1).task.skill_ids)
    assert history() != before


def test_offer_review_is_allowed_when_the_latest_run_passed_every_test():
    result, tools, sess = use("offer_review", "PASS = 1")
    assert not result.startswith("refused")
    assert tools.effects == ["offer_review"]
    assert tool_gate_log(sess) == []


@pytest.mark.parametrize("codes", [(), ("x = 1",), ("TIMEOUT = 1",), ("PASS = 1", "x = 1")],
                         ids=["never-run", "failing", "timed-out", "passed-then-failed"])
def test_offer_review_is_refused_unless_the_latest_run_passed_every_test(codes):
    result, tools, sess = use("offer_review", *codes)
    assert result.startswith("refused: ")
    assert tools.effects == []
    assert tool_gate_log(sess)


def test_offer_review_ignores_a_passing_run_on_another_milestone():
    sid = session("x = 1")
    sess = saved(sid)
    sess["passed_milestones"] = [MS1]
    app_mod.STORE[sid] = sess
    run(sid, code="PASS = 1", ms=MS2)
    sess = saved(sid)
    tools = course_tools(sess, MS1)
    _, m = play(sess, tools, calls("offer_review"), turn())
    assert m.results()[0].startswith("refused: ") and tools.effects == []


def test_open_next_milestone_is_allowed_once_the_milestone_passed():
    result, tools, _ = use("open_next_milestone", "PASS = 1", passed=[MS1])
    assert not result.startswith("refused")
    assert tools.effects == ["open_next_milestone"]


def test_open_next_milestone_is_refused_before_the_judge_passed_it():
    result, tools, sess = use("open_next_milestone", "PASS = 1", passed=[])
    assert result.startswith("refused: ")
    assert tools.effects == [] and tool_gate_log(sess)
    assert MS1 not in (sess.get("passed_milestones") or [])


# ---- criterion 3: the map-lesson tools ----

def lesson_sess(**kw):
    """A saved map session with a teacher state, made the way the route makes one."""
    from src.agent.teacher_state import TeacherState

    seed(**kw)
    sess = app_mod.STORE["s192"]
    sess["teacher_state"] = TeacherState(piece_id="c1", user_id="learner-192", concept_ids=["c1"])
    return sess


def lesson_turn(model, *replies, **body):
    model.replies = list(replies)
    body.setdefault("notes", "Tell me more about it.")
    body.setdefault("typed", True)
    return events(post(**body))


def test_the_lesson_stream_offers_the_lesson_tools(lessons, model):  # noqa: F811
    seed()
    lesson_turn(model, turn())
    assert model.bound() == LESSON_TOOLS


def test_ask_check_question_saves_the_question_and_waits_for_the_answer(lessons, model):  # noqa: F811
    seed()
    evs = lesson_turn(model, calls(("ask_check_question", {"question": "Why give first?"})),
                      turn(text="Why give first?"))
    assert state()["check_pending"] is True
    assert state()["check_question"] == "Why give first?"
    assert state()["steps_taught"] == 1 and lessons.taught == []
    names = [n for n, _ in evs]
    assert names.index("effects") < names.index("turn_done")
    assert named(evs, "effects")[0]["effects"]


def test_ask_check_question_is_refused_on_a_lesson_with_no_criteria(lessons, model):  # noqa: F811
    seed(criteria=[])
    evs = lesson_turn(model, calls(("ask_check_question", {"question": "Why?"})), turn())
    assert model.results("ask_check_question")[0].startswith("refused: ")
    assert not state().get("check_pending") and not state().get("check_question")
    assert all(not d["effects"] for d in named(evs, "effects"))


def test_teach_next_step_advances_when_the_lesson_has_nothing_left_to_check(lessons, model):  # noqa: F811
    seed(criteria=[])  # the state after a passed check, and for a lesson with no criteria
    lessons.artifact = NO_TAKEAWAYS
    evs = lesson_turn(model, calls("teach_next_step"), turn(text="On to the next one."))
    assert lessons.taught == ["c2"] and state()["steps_taught"] == 2
    assert named(evs, "artifact")
    assert named(evs, "effects") and named(evs, "turn_done")


def test_teach_next_step_is_refused_until_the_check_passed(lessons, model):  # noqa: F811
    seed(criteria=TAKEAWAYS)
    evs = lesson_turn(model, calls("teach_next_step"), turn(text="Check first."))
    assert model.results("teach_next_step")[0].startswith("refused: ")
    assert lessons.taught == [] and state()["steps_taught"] == 1
    assert named(evs, "artifact") == []
    assert named(evs, "teacher_turn")[-1]["text"] == "Check first."
    assert tool_gate_log(app_mod.STORE["s192"])


def test_teach_next_step_refuses_a_pending_unanswered_check(lessons):  # noqa: F811
    sess = lesson_sess()
    sess["state"].update(check_pending=True, check_question="Why?")
    tools = lesson_tools(sess)
    _, m = play(sess, tools, calls("teach_next_step"), turn())
    assert m.results()[0].startswith("refused: ") and tools.effects == []
    assert lessons.taught == []


# ---- criterion 4: a refusal goes back to the model and is logged ----

def test_a_refusal_is_the_tool_result_and_the_model_picks_another_move(timing):
    sess = saved(session("PASS = 1"))
    tools = course_tools(sess)
    out, m = play(sess, tools, calls("open_next_milestone"), calls("offer_review"),
                  turn(text="Send it for review."))
    assert out.text == "Send it for review."
    assert m.results("open_next_milestone")[0].startswith("refused: ")
    assert len(m.results("open_next_milestone")[0]) > len("refused: ")
    assert tools.effects == ["offer_review"]
    assert len(tool_gate_log(sess)) == 1
    assert any("outcome=refused" in line for line in timing())


def test_an_allowed_tool_is_not_logged_as_refused(timing):
    use("offer_review", "PASS = 1")
    assert not any("outcome=refused" in line for line in timing())


# ---- criterion 5: at most 4 tool calls a turn ----

def test_four_tool_calls_are_allowed():
    sess = saved(session("PASS = 1"))
    tools = course_tools(sess)
    out, m = play(sess, tools, calls("latest_run"), calls("latest_code"),
                  calls("learner_history"), calls("offer_review"), turn(text="Done."))
    assert out.text == "Done." and tools.effects == ["offer_review"]
    assert len(m.results()) == 4 and not any(r.startswith("refused") for r in m.results())


@pytest.mark.parametrize("together", [False, True], ids=["one-by-one", "all-at-once"])
def test_a_fifth_tool_call_does_not_run(together):
    sess = saved(session("PASS = 1"))
    tools = course_tools(sess)
    four = ["latest_run", "latest_code", "learner_history", "latest_run"]
    replies = [calls(*four, "offer_review")] if together else [calls(n) for n in four + ["offer_review"]]
    out, _ = play(sess, tools, *replies, turn(text="Done."))
    assert out.text in ("Done.", SAFE_TURN.text)
    assert tools.effects == []


def test_a_model_that_only_calls_tools_ends_with_the_safe_turn():
    sess = saved(session("x = 1"))
    out, m = play(sess, course_tools(sess), *[calls("latest_run") for _ in range(30)])
    assert out.text == SAFE_TURN.text
    assert len(m.seen_calls) <= 8


def test_loading_a_skill_does_not_count_towards_the_tool_limit():
    sess = saved(session("PASS = 1"))
    tools = course_tools(sess)
    out, _ = play(sess, tools, turn("load_skill", 1, "card"), calls("latest_run"),
                  calls("latest_code"), calls("learner_history"), calls("offer_review"),
                  turn(text="Done."))
    assert out.text == "Done." and tools.effects == ["offer_review"]


def test_the_limit_is_per_turn():
    sess = saved(session("PASS = 1"))
    tools = course_tools(sess)
    for _ in range(2):
        out, m = play(sess, tools, calls("latest_run"), calls("latest_run"),
                      calls("latest_run"), calls("offer_review"), turn(text="Done."))
        assert out.text == "Done." and tools.effects == ["offer_review"]


# ---- criterion 6: the route context is the brief; Run details come from the tools ----

def test_the_prompt_holds_the_brief_but_not_the_run_details(model):
    sid = session("SECRET_CODE_MARKER = 1")
    model.replies = [calls("latest_run"), turn()]
    ok(tutor(sid, "run"))
    first = model.seen(0)
    v = view(MS1)
    assert v["title"] in first and v["brief"]["done_looks_like"] in first
    for detail in ("FIRSTLINE", "SECRET_CODE_MARKER", "41 of 48"):
        assert detail not in first
    assert "FIRSTLINE" in model.seen(1)


@pytest.mark.parametrize("kind", ["run", "stuck", "message"])
def test_every_tutor_turn_offers_the_course_tools(model, kind):
    sid = session("x = 1")
    ok(tutor(sid, kind, text="why?" if kind == "message" else None))
    assert model.bound() == COURSE_TOOLS


# ---- effects on the /tutor response ----

def test_the_tutor_response_carries_the_effects_and_replays_them(model):
    sid = session("PASS = 1")
    model.replies = [calls("offer_review"), turn(text="Send it in.")]
    first = ok(tutor(sid, "run", action_id="same"))
    assert first["effects"] == ["offer_review"] and first["text"] == "Send it in."
    assert ok(tutor(sid, "run", action_id="same")) == first


def test_open_next_milestone_reaches_the_page_after_a_pass(model):
    sid = session("PASS = 1")
    sess = saved(sid)
    sess["passed_milestones"] = [MS1]
    app_mod.STORE[sid] = sess
    model.replies = [calls("open_next_milestone"), turn()]
    assert ok(tutor(sid, "message", text="what now?"))["effects"] == ["open_next_milestone"]


@pytest.mark.parametrize("replies", [
    [turn()], [calls("offer_review"), turn()], [calls("open_next_milestone"), turn()]],
    ids=["no-tool", "refused-review", "refused-next"])
def test_the_effects_are_empty_when_nothing_was_allowed(model, replies):
    sid = session("x = 1")
    model.replies = list(replies)
    assert ok(tutor(sid, "run"))["effects"] == []


def test_effects_do_not_carry_over_to_the_next_turn(model):
    sid = session("PASS = 1")
    model.replies = [calls("offer_review"), turn()]
    assert ok(tutor(sid, "run"))["effects"] == ["offer_review"]
    assert ok(tutor(sid, "message", text="ok"))["effects"] == []


def test_a_leak_retry_starts_with_empty_effects(model, jev):
    sid = session("PASS = 1")
    jev.leak = [0.9, 0.0]
    model.replies = [calls("offer_review"), turn("help", 1, "return ORDERS[x]"),
                     turn(text="What did you expect?")]
    body = ok(tutor(sid, "run"))
    assert body["text"] == "What did you expect?" and body["effects"] == []


def test_the_backup_starts_with_empty_effects_and_has_the_tools(monkeypatch):
    sid = session("PASS = 1")
    default = _model(calls("offer_review"), httpx.ReadTimeout("slow"))
    backup = _model(turn(text="From the backup."))
    built = {None: default, "anthropic": backup}
    monkeypatch.setattr(teacher_mod, "teacher_chat_model",
                        lambda provider=None, model=None: built[provider])
    body = ok(tutor(sid, "run"))
    assert body["text"] == "From the backup." and body["effects"] == []
    assert backup.bound() == COURSE_TOOLS


def test_a_failed_turn_applies_no_lesson_effect(lessons, model):  # noqa: F811
    seed()
    lesson_turn_events = lesson_turn(
        model, calls(("ask_check_question", {"question": "Why?"})), ValueError("boom"))
    assert named(lesson_turn_events, "error")
    assert not state().get("check_pending") and not state().get("check_question")


# ---- criterion 7: code-only moves stay ----

def test_the_tools_never_run_the_judge_or_pass_a_milestone(model, monkeypatch):
    def no_judge(*a, **k):
        raise AssertionError("the judge runs only on Submit")

    monkeypatch.setattr(judge_mod, "judge_submission", no_judge)
    sid = session("PASS = 1")
    model.replies = [calls("offer_review"), calls("open_next_milestone"), turn()]
    assert ok(tutor(sid, "run"))["effects"] == ["offer_review"]
    assert not saved(sid).get("passed_milestones")
    assert tutor(sid, "message", ms=MS2, text="skip ahead").status_code == 409
    assert client().post(f"/agent/sessions/{sid}/action", headers=hdr(), json={
        "action": "run", "course_id": "support_bot", "milestone_id": MS2, "code": "x",
        "action_id": "skip-201"}).status_code == 409


# ---- criterion 9: a model without tool support falls back ----

def _bad_request(message):
    request = httpx.Request("POST", "https://example.invalid/v1")
    return openai.BadRequestError(message, response=httpx.Response(400, request=request), body=None)


@pytest.mark.parametrize("message", [
    "`tools` is not supported by this model",
    "This model does not support function calling"], ids=["tools", "function-calling"])
def test_a_model_that_cannot_call_tools_gets_the_old_context(model, timing, message):
    sid = session("FALLBACK_CODE_MARKER = 1")
    model.no_tools_error = _bad_request(message)
    model.replies = [turn(text="Look at the failing test.")]
    body = ok(tutor(sid, "run"))
    assert body["text"] == "Look at the failing test." and body["effects"] == []
    assert model.bound(-1) == set()
    assert "FIRSTLINE" in model.seen() and "FALLBACK_CODE_MARKER" in model.seen()
    assert len([b for b, _ in model.seen_calls if b]) == 1  # tried with tools once
    assert any("step=teacher " in x and "outcome=no_tools" in x for x in timing())


def test_the_backup_without_tool_support_falls_back_too(monkeypatch, timing):
    sid = session("x = 1")
    default = _model(httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow"))
    backup = _model(turn(text="Backup, no tools."), no_tools_error=_bad_request("tools unsupported"))
    built = {None: default, "anthropic": backup}
    monkeypatch.setattr(teacher_mod, "teacher_chat_model",
                        lambda provider=None, model=None: built[provider])
    body = ok(tutor(sid, "run"))
    assert body["text"] == "Backup, no tools."
    assert any("outcome=no_tools" in x for x in timing())


def test_another_provider_error_is_not_treated_as_missing_tools(model, timing):
    sid = session("x = 1")
    model.no_tools_error = _bad_request("invalid temperature")
    assert tutor(sid, "run").status_code == 502
    assert not any("outcome=no_tools" in x for x in timing())


# ---- criterion 10: no feature switch ----

def test_the_tools_are_on_with_no_setting_at_all(monkeypatch, model):
    import os

    keep = "ADAPTIVE_LEARNING_STORE_DIR"
    for name in [k for k in os.environ if k.startswith("ADAPTIVE_LEARNING_") and k != keep]:
        if name != "ADAPTIVE_LEARNING_RUNNER":  # only says where the faked tests run
            monkeypatch.delenv(name)
    sid = session("PASS = 1")
    model.replies = [calls("offer_review"), turn()]
    assert ok(tutor(sid, "run"))["effects"] == ["offer_review"]

"""Issue #134: dispute the tutor, with the learner's code and run log attached.

Offline: the tutor model, the dispute ruling (`judge.rule_dispute`), Jev (`llm.ask_jev`) and the
test runner are faked (the fakes of #189); all file state is in tmp_path.
"""
# ruff: noqa: F811  (tests take the imported fixtures by name)

import itertools
import threading
import time

import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel

import src.agent.judge as judge_mod
import src.course as course_mod
import src.server.app as app_mod
from src import llm
from src.harness import ExternalCallError
from src.memory.evidence import EvidenceStore
from src.schemas import TestFailure, TestResult

from test_judge_gate_189 import (  # noqa: F401  (the autouse fixtures come with the import)
    MS1, MS2, _env, action, client, hdr, jev, judge, model, new_session, ok, run, runner, saved,
    submit, turn,
)

USER = "learner-134"
CODE = "def get_order_status(order_id):\n    return 'CODE_MARK_134'\n"
CLAIM = "Your function never looks at order_id, so every order gets the same answer."
NOTE = "It does use order_id, look at line two."
_n = itertools.count(1)


class _Ruling(BaseModel):
    upheld: bool
    reason: str


class _Ruler:
    """Stands in for judge.rule_dispute and keeps what it was asked."""

    def __init__(self):
        self.upheld = True
        self.reason = "RULING_REASON_134"
        self.error = None
        self.delay = 0.0
        self.calls: list = []

    def __call__(self, claim, note, code, rerun):
        self.calls.append({"claim": claim, "note": note, "code": code, "rerun": rerun})
        time.sleep(self.delay)
        if self.error:
            raise self.error
        return _Ruling(upheld=self.upheld, reason=self.reason)


@pytest.fixture
def ruler(monkeypatch):
    r = _Ruler()
    monkeypatch.setattr(judge_mod, "rule_dispute", r, raising=False)
    return r


def tutor(sid, kind="message", ms=MS1, text="why?"):
    return client().post(f"/agent/sessions/{sid}/tutor", headers=hdr(), json={
        "action_id": f"t134-{next(_n)}", "milestone_id": ms, "kind": kind, "text": text})


def say(sid, model, words=CLAIM, ms=MS1, kind="run", text=""):
    """The tutor says `words`; returns the reply, which carries the turn's id."""
    model.replies = [turn("ask", 1, words)]
    reply = ok(tutor(sid, kind, ms=ms, text=text))
    assert reply["text"] == words
    return reply


def claimed(model, code=CODE, user=USER):
    """A session with a Run and one tutor claim about it: (session id, turn id)."""
    sid = new_session(user)
    run(sid, code)
    return sid, say(sid, model)["id"]


def dispute(sid, turn_id, ms=MS1, note=NOTE):
    body = {"milestone_id": ms, "turn_id": turn_id}
    if note is not None:
        body["note"] = note
    return client().post(f"/agent/sessions/{sid}/dispute", headers=hdr(), json=body)


def view(sid):
    return ok(client().get(f"/agent/sessions/{sid}", headers=hdr()))


def rows(kind="dispute", user=USER):
    return [r for r in EvidenceStore().rows(user) if r.kind == kind]


def disputes_of(sid):
    return saved(sid).get("disputes") or {}


def open_second(sid):
    """Milestone 2 opens only after the judge passed milestone 1 (#189)."""
    sess = saved(sid)
    sess["passed_milestones"] = [MS1]
    app_mod.STORE[sid] = sess


# ---- turn ids: what a Dispute button points at ----

def test_every_tutor_turn_has_an_id_in_the_reply_and_on_reload(model):
    sid = new_session(USER)
    run(sid, CODE)
    replies = [say(sid, model, "First claim."),
               say(sid, model, "Second claim.", kind="message", text="why?"),
               say(sid, model, "Third claim.", kind="stuck")]
    ids = [r["id"] for r in replies]
    assert all(isinstance(i, str) and i for i in ids) and len(set(ids)) == 3
    kept = [t for t in view(sid)["tutor_turns"][MS1] if t["role"] == "tutor"]
    assert [t["id"] for t in kept] == ids


def test_turn_ids_stay_unique_after_old_turns_are_dropped_and_across_milestones(model):
    sid = new_session(USER)
    run(sid, CODE)
    ids = [say(sid, model, f"Claim number {n}.")["id"] for n in range(app_mod.MAX_TUTOR_TURNS + 3)]
    open_second(sid)
    run(sid, CODE, ms=MS2)
    ids.append(say(sid, model, "On the next milestone.", ms=MS2)["id"])
    assert len(set(ids)) == len(ids)


def test_the_tutor_turn_after_a_failed_review_has_an_id_and_can_be_disputed(model, judge, ruler):
    sid = new_session(USER)
    run(sid, CODE)
    judge.fail()
    model.replies = [turn("ask", 1, CLAIM)]
    body = ok(submit(sid))
    assert body["passed"] is False
    tid = body["turn"]["id"]
    assert view(sid)["tutor_turns"][MS1][-1]["id"] == tid
    assert ok(dispute(sid, tid))["dispute"]["status"] == "upheld"


# ---- criterion 2: the code, last run and a fresh rerun go along by themselves ----

def test_dispute_attaches_code_last_run_and_a_fresh_rerun(model, ruler, runner, monkeypatch):
    runner.outcome = "fail"
    sid, tid = claimed(model)
    ran = []

    def fresh(files, submission_file, content, *, runs=3, timeout=60, **kw):
        ran.append(content)
        return 0, runs, [TestFailure(test="t.py::test_x", message="FRESH_RERUN_134")]

    monkeypatch.setattr(course_mod, "run_tests", fresh)
    ok(dispute(sid, tid))

    assert ran == [CODE]  # the server's own copy: the request carried no code
    (asked,) = ruler.calls
    assert CLAIM in str(asked["claim"])
    assert asked["note"] == NOTE
    assert "CODE_MARK_134" in str(asked["code"])
    assert "FRESH_RERUN_134" in str(asked["rerun"])


# ---- criterion 3: the record is saved; an upheld one is a tutor error for evals ----

@pytest.mark.parametrize("upheld, status", [(True, "upheld"), (False, "stands")])
def test_a_decided_dispute_is_returned_saved_and_logged(model, ruler, runner, upheld, status):
    runner.outcome = "fail"
    ruler.upheld = upheld
    sid, tid = claimed(model)
    body = ok(dispute(sid, tid))
    assert body["dispute"] == {"turn_id": tid, "status": status, "reason": "RULING_REASON_134"}

    record = repr(disputes_of(sid)[tid])
    for part in (status, "CODE_MARK_134", NOTE, "test_unknown_order_gives_a_clear_error"):
        assert part in record, part
    got = view(sid)["disputes"][tid]
    assert (got["status"], got["reason"]) == (status, "RULING_REASON_134")

    (row,) = rows()
    assert (row.turn_id, row.milestone_id, row.upheld) == (tid, MS1, upheld)


def test_the_note_is_optional(model, ruler):
    sid, tid = claimed(model)
    assert ok(dispute(sid, tid, note=None))["dispute"]["status"] == "upheld"
    assert not ruler.calls[0]["note"]


def test_a_note_of_300_characters_is_taken_and_301_is_refused(model, ruler):
    sid, tid = claimed(model)
    assert dispute(sid, tid, note="x" * 301).status_code == 422
    assert ruler.calls == [] and disputes_of(sid) == {}
    assert dispute(sid, tid, note="x" * 300).status_code == 200


# ---- criterion 4: upheld gives credit, and is not a help press ----

def test_an_upheld_dispute_does_not_count_as_help_or_pass_the_milestone(model, ruler, runner):
    sid, tid = claimed(model)
    before = view(sid)
    assert ok(dispute(sid, tid))["dispute"]["status"] == "upheld"
    after = view(sid)
    assert after["help"] == before["help"]
    assert rows("help") == [] and rows("pass") == []
    assert after["passed_milestones"] == []
    assert after["built_alone"] == before["built_alone"]
    model.replies = [turn("ask", 1, "What did you expect?")]
    assert ok(tutor(sid, "stuck"))["rung"] == 1  # the first press is still the first rung
    assert tutor(sid, ms=MS2).status_code == 409


@pytest.mark.parametrize("first, again", [("fail", "pass"), ("pass", "fail"), ("pass", "timeout")])
def test_the_rerun_changes_nothing_the_learner_has(model, ruler, runner, first, again):
    runner.outcome = first
    sid, tid = claimed(model)
    before, runs_before = view(sid), repr(saved(sid)["runs"])
    calls = runner.calls
    runner.outcome = again
    ok(dispute(sid, tid))
    assert runner.calls == calls + 1
    after = view(sid)
    for key in ("help", "passing_milestones", "passed_milestones", "last_result"):
        assert after[key] == before[key], key
    assert repr(saved(sid)["runs"]) == runs_before  # run count and last result
    assert run(sid, CODE)["run_count"] == 2


# ---- criterion 5 (failure): no run yet ----

def test_dispute_with_no_run_asks_the_learner_to_run_first(model, ruler, runner):
    sid = new_session(USER)
    tid = say(sid, model, kind="message", text="where do I start?")["id"]
    r = dispute(sid, tid)
    assert r.status_code == 409 and r.json()["detail"] == "run your code first"
    assert ruler.calls == [] and runner.calls == 0
    assert disputes_of(sid) == {} and not view(sid).get("disputes")
    assert rows() == []


def test_a_run_on_another_milestone_does_not_count(model, ruler):
    sid = new_session(USER)
    run(sid, CODE)
    open_second(sid)
    tid = say(sid, model, ms=MS2, kind="message", text="where do I start?")["id"]
    r = dispute(sid, tid, ms=MS2)
    assert r.status_code == 409 and r.json()["detail"] == "run your code first"
    assert ruler.calls == []


# ---- criterion 6 (failure): one dispute per message ----

@pytest.mark.parametrize("upheld", [True, False])
def test_a_second_press_shows_the_saved_result_without_asking_again(model, ruler, runner, upheld):
    ruler.upheld = upheld
    sid, tid = claimed(model)
    first = ok(dispute(sid, tid))
    calls = runner.calls
    ruler.upheld, ruler.reason = not upheld, "A different answer"
    again = ok(dispute(sid, tid, note="and another thing"))
    assert again["dispute"] == first["dispute"]
    assert len(ruler.calls) == 1 and runner.calls == calls
    assert len(rows()) == 1


def test_two_presses_at_once_ask_the_model_once(model, ruler, runner):
    sid, tid = claimed(model)
    ruler.delay = 0.3
    calls, got = runner.calls, []
    threads = [threading.Thread(target=lambda: got.append(dispute(sid, tid))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert [r.status_code for r in got] == [200, 200]
    assert got[0].json()["dispute"] == got[1].json()["dispute"]
    assert len(ruler.calls) == 1 and runner.calls == calls + 1
    assert len(rows()) == 1


def test_each_message_has_its_own_dispute(model, ruler):
    sid, first = claimed(model)
    second = say(sid, model, "Another claim.")["id"]
    ok(dispute(sid, first))
    ruler.upheld = False
    assert ok(dispute(sid, second))["dispute"]["status"] == "stands"
    assert set(view(sid)["disputes"]) == {first, second}
    assert [(r.turn_id, r.upheld) for r in rows()] == [(first, True), (second, False)]


# ---- model down ----

@pytest.mark.parametrize("error", [
    RuntimeError("PROVIDER_DETAIL"),
    ExternalCallError("judge", 3, True, TimeoutError("PROVIDER_DETAIL")),
    ValueError("PROVIDER_DETAIL: the reply was not JSON"),
])
def test_when_the_ruling_fails_the_dispute_stays_open_and_can_be_retried(model, ruler, error):
    sid, tid = claimed(model)
    ruler.error = error
    for _ in range(2):
        got = ok(dispute(sid, tid))["dispute"]
        assert (got["turn_id"], got["status"]) == (tid, "open")
        assert "check" in got["reason"].lower() and "yet" in got["reason"].lower()
        assert "PROVIDER_DETAIL" not in got["reason"]
    assert rows() == []
    ruler.error = None
    assert ok(dispute(sid, tid))["dispute"]["status"] == "upheld"
    assert len(ruler.calls) == 3
    assert len(rows()) == 1


# ---- refusals ----

def test_unknown_session_turn_or_a_learner_turn_is_404(model, ruler):
    sid = new_session(USER)
    run(sid, CODE)
    tid = say(sid, model, kind="message", text="why?")["id"]
    sess = saved(sid)
    mine = sess["tutor_turns"][MS1][0]
    assert mine["role"] == "learner"
    learner_id = mine.setdefault("id", "learner-turn-134")
    app_mod.STORE[sid] = sess

    assert dispute("no-such-session", tid).status_code == 404
    assert dispute(sid, "no-such-turn").status_code == 404
    assert dispute(sid, learner_id).status_code == 404
    assert dispute(sid, tid, ms=MS2).status_code == 404  # not a turn of that milestone
    assert ruler.calls == [] and rows() == []
    assert dispute(sid, tid).status_code == 200  # the route is there: the refusals were real


def test_a_map_lesson_session_is_refused_with_409(ruler):
    app_mod.STORE["map-134"] = {"mode": "agent", "user_id": USER}
    assert dispute("map-134", "any-turn").status_code == 409
    assert ruler.calls == []


def test_dispute_is_locked_while_the_milestone_is_rebuilt_alone(model, ruler, runner):
    sid, tid = claimed(model)
    open_second(sid)  # milestone 1 is passed, so it can be rebuilt
    ok(client().post(f"/agent/sessions/{sid}/rebuild", headers=hdr(),
                     json={"milestone_id": MS1, "action": "start"}))
    calls = runner.calls
    r = dispute(sid, tid)
    assert r.status_code == 409 and r.json()["detail"] == "hints locked"
    assert ruler.calls == [] and runner.calls == calls and disputes_of(sid) == {}


# ---- the ruling itself: judge.rule_dispute, with the chat model faked ----

class _Chat:
    """The stronger chat model: keeps what it was sent, answers with `reply`."""

    def __init__(self, reply):
        self.reply, self.sent, self.built = reply, [], []

    def build(self, provider=None, model=None):
        self.built.append(model)
        return self

    def invoke(self, messages, *a, **kw):
        self.sent.append("\n".join(str(m.content) for m in messages))
        return AIMessage(content=self.reply, usage_metadata={
            "input_tokens": 10, "output_tokens": 10, "total_tokens": 20})


def stronger_chat(monkeypatch, reply):
    """Fake both ways the repo calls a model, so neither can reach the network."""
    chat = _Chat(reply)
    monkeypatch.setenv("STRONGER_MODEL", "stronger-134")
    monkeypatch.setattr(llm, "teacher_chat_model", chat.build)

    def complete_json(system, user, schema, *, model=None, **kw):
        chat.built.append(model)
        chat.sent.append(f"{system}\n{user}")
        return schema.model_validate_json(llm._extract_json(chat.reply))

    monkeypatch.setattr(llm, "complete_json", complete_json)
    return chat


def rerun_result():
    return TestResult(submission_id="s-134", passed=0, total=1,
                      failures=[TestFailure(test="t.py::test_x", message="RERUN_MARK_134")])


def test_rule_dispute_asks_the_stronger_model_and_parses_its_answer(monkeypatch):
    chat = stronger_chat(monkeypatch, '{"upheld": true, "reason": "order_id is used"}')
    got = judge_mod.rule_dispute(CLAIM, NOTE, CODE, rerun_result())
    assert isinstance(got, BaseModel)
    assert (got.upheld, got.reason) == (True, "order_id is used")
    assert chat.built == ["stronger-134"]
    (prompt,) = chat.sent
    for part in (CLAIM, NOTE, "CODE_MARK_134", "RERUN_MARK_134"):
        assert part in prompt, part


def test_rule_dispute_never_reads_prose_as_a_ruling(monkeypatch):
    stronger_chat(monkeypatch, "Yes, the learner is right.")
    with pytest.raises(Exception) as err:
        judge_mod.rule_dispute(CLAIM, NOTE, CODE, rerun_result())
    assert not isinstance(err.value, AttributeError)


def test_the_stronger_model_never_sees_the_chat_history(model, monkeypatch):
    sid = new_session(USER)
    run(sid, CODE)
    say(sid, model, "EARLIER_TUTOR_WORDS_134", kind="message", text="EARLIER_LEARNER_WORDS_134")
    tid = say(sid, model)["id"]
    chat = stronger_chat(monkeypatch, '{"upheld": false, "reason": "the claim holds"}')
    assert ok(dispute(sid, tid))["dispute"]["status"] == "stands"
    (prompt,) = chat.sent
    assert CLAIM in prompt
    assert "EARLIER_TUTOR_WORDS_134" not in prompt
    assert "EARLIER_LEARNER_WORDS_134" not in prompt

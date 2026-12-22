"""Issue #132: the help ladder. "I'm stuck" unlocks after a Run and climbs one rung per press.

Offline: the tutor model, the judge's two models, Jev (`llm.ask_jev`) and the test runner are
faked (the fakes of #189); all file state is in tmp_path.
"""
# ruff: noqa: F811  (tests take the imported fixtures by name)

import copy
import threading

import pytest

import src.agent.teacher as teacher_mod
import src.server.app as app_mod
from src.memory.evidence import EvidenceStore

from test_judge_gate_189 import (  # noqa: F401  (the autouse fixtures come with the import)
    MS1, MS2, _env, client, hdr, jev, judge, model, new_session, ok, run, runner, saved, submit,
    turn,
)

LOCKED = "run once first"
NAMES = {1: "ask", 2: "point", 3: "hint", 4: "principle"}


def press(sid, ms=MS1, action_id=None, kind="stuck", text=""):
    press.n += 1
    return client().post(f"/agent/sessions/{sid}/tutor", headers=hdr(), json={
        "action_id": action_id or f"p132-{press.n}", "milestone_id": ms, "kind": kind, "text": text})


press.n = 0


def get(sid):
    return ok(client().get(f"/agent/sessions/{sid}", headers=hdr()))


def assert_help(body, ms, used, rung):
    got = body["help"][ms]
    assert (got["used"], got["rung"]) == (used, rung), got
    if rung:
        assert got["rung_name"] == NAMES[rung]


def climb(sid, times, ms=MS1):
    """Press `times` times; the fake tutor answers at the rung the press should open."""
    return [ok(press(sid, ms)) for _ in range(times)]


def ran(user="learner-132"):
    sid = new_session(user)
    run(sid)
    return sid


def open_second(sid):
    """Milestone 2 opens only after the judge passed milestone 1 (#189)."""
    sess = saved(sid)
    sess["passed_milestones"] = [MS1]
    app_mod.STORE[sid] = sess


def snapshot(sid):
    return {k: copy.deepcopy(v.to_dict() if k == "teacher_state" else v)
            for k, v in saved(sid).items()}


def help_rows(user="learner-132"):
    return [r for r in EvidenceStore().rows(user) if r.kind == "help"]


# ---- criterion 1: locked until the milestone has a Run ----

def test_help_is_refused_until_the_milestone_has_a_run(model):
    sid = new_session("learner-132")
    r = press(sid)
    assert r.status_code == 409
    assert r.json()["detail"] == LOCKED
    assert model.calls == []


@pytest.mark.parametrize("outcome", ["fail", "pass", "timeout"])
def test_any_run_unlocks_help(outcome, runner):
    runner.outcome = outcome
    sid = new_session()
    assert press(sid).status_code == 409
    run(sid)
    assert_help(ok(press(sid)), MS1, 1, 1)


def test_a_run_on_one_milestone_does_not_unlock_another(model):
    sid = ran()
    open_second(sid)
    r = press(sid, MS2)
    assert r.status_code == 409 and r.json()["detail"] == LOCKED
    assert model.calls == []


def test_going_back_to_a_milestone_keeps_its_runs_and_its_rung():
    sid = ran()
    climb(sid, 2)
    open_second(sid)
    run(sid, ms=MS2)
    assert_help(ok(press(sid, MS2)), MS2, 1, 1)
    body = ok(press(sid, MS1))  # no new Run on milestone 1
    assert body["rung"] == 3
    assert_help(body, MS1, 3, 3)
    assert_help(body, MS2, 1, 1)


# ---- criterion 2: the first press starts at the starting rung ----

@pytest.mark.parametrize("evidence", ["none", "seen", "used"])
def test_first_press_starts_at_ask_until_the_grader_measures_more(evidence):
    user = f"learner-132-{evidence}"
    skills = next(m for m in app_mod._course("support_bot").milestones if m.id == MS1).task.skill_ids
    if evidence == "seen":
        EvidenceStore().add_help(user, "earlier", skills, rung=1)
    if evidence == "used":
        EvidenceStore().add_pass(user, "earlier", skills)
    body = ok(press(ran(user)))
    assert body["rung"] == 1
    assert_help(body, MS1, 1, 1)


# ---- criterion 3: exactly one rung per press, never past principle ----

def test_each_press_goes_up_one_rung_and_stops_at_principle(model):
    sid = ran()
    for n, rung in enumerate([1, 2, 3, 4, 4], start=1):
        model.replies = [turn("help", rung, f"Words for press {n}")]
        body = ok(press(sid))
        assert body["rung"] == rung and body["text"] == f"Words for press {n}"
        assert_help(body, MS1, n, rung)
    assert len(model.calls) == 5


def test_the_teacher_cannot_skip_ahead_of_the_rung(model):
    sid = ran()
    model.replies = [turn("help", 4, "Too much too soon"), turn("help", 1, "What did you expect?")]
    assert ok(press(sid))["rung"] == 1
    model.replies = [turn("help", 5, "The fix")] * 6
    body = ok(press(sid))
    assert body["rung"] == 2 and body["text"] != "The fix"
    assert_help(body, MS1, 2, 2)


def test_the_returned_rung_is_the_press_rung_even_if_the_teacher_says_less(model):
    sid = ran()
    climb(sid, 2)
    model.replies = [turn("ask", 1, "What did you try?")]
    body = ok(press(sid))
    assert body["rung"] == 3
    assert_help(body, MS1, 3, 3)


# ---- criterion 4: one rung down after a passing run ----

@pytest.mark.parametrize("presses, next_start", [(0, 1), (1, 1), (2, 1), (3, 2), (4, 3), (6, 3)])
def test_after_a_passing_run_the_next_milestone_starts_one_rung_lower(presses, next_start, runner):
    runner.outcome = "fail"
    sid = ran()
    climb(sid, presses)
    runner.outcome = "pass"
    run(sid)
    run(sid)  # a second pass does not step down twice
    open_second(sid)
    runner.outcome = "fail"
    run(sid, ms=MS2)
    body = ok(press(sid, MS2))
    assert body["rung"] == next_start
    assert_help(body, MS2, 1, next_start)
    assert ok(press(sid, MS2))["rung"] == next_start + 1  # and climbs from there


# ---- criterion 5: every press is on the session; the counter reads from it ----

def test_before_any_press_the_counter_reads_zero():
    sid = new_session()
    assert_help(get(sid), MS1, 0, 0)
    run(sid)
    assert_help(ok(press(sid, kind="run")), MS1, 0, 0)
    assert_help(get(sid), MS1, 0, 0)


def test_every_press_is_recorded_and_the_session_returns_the_same_counter():
    sid = ran()
    for n in (1, 2, 3):
        body = ok(press(sid))
        assert_help(body, MS1, n, n)
        assert get(sid)["help"][MS1] == body["help"][MS1]


def test_typed_messages_and_after_run_turns_do_not_change_the_counter():
    sid = ran()
    climb(sid, 2)
    run(sid)
    assert_help(ok(press(sid, kind="run")), MS1, 2, 2)
    assert_help(ok(press(sid, kind="message", text="why does it fail?")), MS1, 2, 2)
    assert_help(get(sid), MS1, 2, 2)
    assert_help(ok(press(sid)), MS1, 3, 3)


# ---- criterion 6: a help press marks the task "not built alone" ----

def test_a_help_press_stays_on_the_task_and_it_is_not_listed_as_built_alone():
    sid = ran()
    ok(press(sid))
    run(sid)
    assert ok(submit(sid))["passed"] is True
    body = get(sid)
    assert_help(body, MS1, 1, 1)  # passing does not wipe the help that was used
    assert MS1 not in body["built_alone"]


# ---- criterion 7: two fast presses give one rung ----

def test_the_same_press_sent_twice_counts_once(model):
    sid = ran()
    first = ok(press(sid, action_id="same-132"))
    again = ok(press(sid, action_id="same-132"))
    assert again == first
    assert_help(get(sid), MS1, 1, 1)
    assert len(model.calls) == 1


def test_the_same_press_sent_twice_at_once_gives_one_rung(model):
    sid = ran()
    got = []
    threads = [threading.Thread(target=lambda: got.append(press(sid, action_id="fast-132")))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert [r.status_code for r in got] == [200, 200]
    assert got[0].json() == got[1].json()
    assert_help(get(sid), MS1, 1, 1)
    assert len(model.calls) == 1


def test_retrying_a_press_after_the_tutor_failed_still_gives_one_rung(model, monkeypatch):
    class Down(type(model)):
        def _generate(self, *a, **k):
            raise RuntimeError("model down")

    sid = ran()
    broken = Down(messages=iter([]), replies=[], calls=[])
    monkeypatch.setattr(teacher_mod, "teacher_chat_model", lambda *a, **k: broken)
    assert press(sid, action_id="retry-132").status_code == 502
    monkeypatch.setattr(teacher_mod, "teacher_chat_model", lambda *a, **k: model)
    body = ok(press(sid, action_id="retry-132"))
    assert body["rung"] == 1
    assert_help(body, MS1, 1, 1)


# ---- criterion 8: a refused request logs nothing ----

def test_a_refused_press_saves_and_logs_nothing(model, jev):
    sid = new_session("learner-132")
    before, rows = snapshot(sid), len(EvidenceStore().rows("learner-132"))
    assert press(sid, action_id="early-132").status_code == 409
    assert snapshot(sid) == before
    assert help_rows() == [] and len(EvidenceStore().rows("learner-132")) == rows
    assert model.calls == [] and jev.leak_states == []
    assert_help(get(sid), MS1, 0, 0)
    run(sid)  # the refused id was not used up
    assert_help(ok(press(sid, action_id="early-132")), MS1, 1, 1)

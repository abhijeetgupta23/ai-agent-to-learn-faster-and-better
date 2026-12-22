"""Issue #133: rebuild it alone, with the tutor locked; it counts only when the build is clean.

Offline: the tutor model, the judge's two models, Jev (`llm.ask_jev`) and the test runner are
faked (the fakes of #189); all file state is in tmp_path.
"""
# ruff: noqa: F811  (tests take the imported fixtures by name)

import itertools

import pytest

import src.server.app as app_mod
import src.server.guards as guards
from src.memory.evidence import EvidenceStore

from test_judge_gate_189 import (  # noqa: F401  (the autouse fixtures come with the import)
    MS1, MS2, _env, action, client, hdr, jev, judge, model, new_session, ok, run, runner, saved,
    submit, turn,
)

USER = "learner-189"
HINT = "Think about what the dictionary lookup gives back when the order id is not there at all."
CARD = "A tool description tells the model when to call the tool and what comes back from it."
# 40+ characters, and already part of milestone 1's starter code
STARTER_LINE = '"""Return the status of an order; raise ValueError for an unknown id."""'
OWN_CODE = "def get_order_status(order_id):\n    return ORDERS[order_id]['status']\n"
_tid = itertools.count(1)


def mark_passed(sid, *ids):
    sess = saved(sid)
    sess["passed_milestones"] = list(ids or (MS1,))
    app_mod.STORE[sid] = sess


def passed_session(user=USER):
    sid = new_session(user)
    run(sid)
    mark_passed(sid)
    return sid


def rebuild(sid, act="start", ms=MS1, headers=None):
    return client().post(f"/agent/sessions/{sid}/rebuild", headers=headers or hdr(),
                         json={"milestone_id": ms, "action": act})


def rebuilding(user=USER):
    sid = passed_session(user)
    ok(rebuild(sid))
    return sid


def tutor(sid, kind="message", ms=MS1, text="why?"):
    return client().post(f"/agent/sessions/{sid}/tutor", headers=hdr(), json={
        "action_id": f"t133-{next(_tid)}", "milestone_id": ms,
        "kind": kind, "text": text})


def shown_to_learner(sid, model, text, action_="help", rung=1, ms=MS1):
    """The tutor says `text` to this learner (before the rebuild starts)."""
    model.replies = [turn(action_, rung, text)]
    kind = "stuck" if action_ == "help" else "message"
    assert ok(tutor(sid, kind, ms=ms))["text"] == text


def view(sid):
    return ok(client().get(f"/agent/sessions/{sid}", headers=hdr()))


def rows(kind, user=USER):
    return [r for r in EvidenceStore().rows(user) if r.kind == kind]


def skills(ms=MS1):
    return next(m for m in app_mod._course("support_bot").milestones if m.id == ms).task.skill_ids


def active(body, ms=MS1):
    return (body["rebuild"].get(ms) or {}).get("active", False)


def assert_built_alone(sid, body, user=USER):
    assert body["rebuild"] == {"built_alone": True, "copied": False}
    assert [r.piece_id for r in rows("built_alone", user)] == [MS1]
    assert view(sid)["built_alone"] == [MS1]


def assert_not_built_alone(sid, body, *, copied):
    assert body["rebuild"] == {"built_alone": False, "copied": copied}
    assert rows("built_alone") == []
    assert view(sid)["built_alone"] == []


# ---- criterion 1: rebuild mode is a server state the page can read back ----

def test_start_switches_the_milestone_to_rebuild_mode_and_leave_switches_it_off():
    sid = passed_session()
    before = view(sid)
    assert not active(before) and before["built_alone"] == []
    started = ok(rebuild(sid))
    assert started == {"rebuild": {MS1: {"active": True}}, "built_alone": []}
    assert active(view(sid))
    left = ok(rebuild(sid, "leave"))
    assert left == {"rebuild": {MS1: {"active": False}}, "built_alone": []}
    assert not active(view(sid))


def test_rebuild_needs_a_judge_pass_first():
    sid = new_session()
    run(sid)
    r = rebuild(sid)
    assert r.status_code == 409
    assert not active(view(sid))
    mark_passed(sid)
    ok(rebuild(sid))
    assert rebuild(sid, ms=MS2).status_code == 409  # that milestone has not passed


def test_rebuild_opens_after_the_real_submit_route_passes():
    sid = new_session()
    run(sid)
    assert rebuild(sid).status_code == 409
    assert ok(submit(sid))["passed"] is True
    assert active(ok(rebuild(sid)))


def test_unknown_rebuild_action_is_422():
    sid = passed_session()
    assert rebuild(sid, "finish").status_code == 422
    assert not active(view(sid))


def test_rebuild_route_needs_the_demo_token(monkeypatch):
    sid = passed_session()
    monkeypatch.setattr(guards, "DEMO_TOKEN", "fake")
    assert rebuild(sid).status_code == 401
    ok(rebuild(sid, headers={**hdr(), "x-demo-token": "fake"}))


# ---- criterion 2: the server refuses help ----

@pytest.mark.parametrize("kind", ["run", "stuck", "message"])
def test_server_refuses_help_requests_in_rebuild_mode(kind, model, jev):
    sid = rebuilding()
    before = saved(sid)
    rung, hints = before["teacher_state"].rung_allowed, list(before["teacher_state"].hints)
    spent, turns = before["cost_usd"], dict(before.get("tutor_turns") or {})
    r = tutor(sid, kind, text="how do I do the lookup?")
    assert r.status_code == 409 and "hints locked" in r.json()["detail"].lower()
    after = saved(sid)
    assert model.calls == [] and jev.leak_states == [] and jev.pressure_states == []
    assert after["cost_usd"] == spent
    assert after["teacher_state"].rung_allowed == rung and after["teacher_state"].hints == hints
    assert (after.get("tutor_turns") or {}) == turns


def test_locked_message_is_not_even_screened_by_jev(monkeypatch):
    from src import llm

    sid = rebuilding()
    calls = []
    monkeypatch.setattr(llm, "ask_jev", lambda *a, **k: calls.append(a) or {
        "injection": 0.0, "off_topic": 0.0, "gives_fix": 0.0, "pressure": 0.0})
    assert tutor(sid, "message").status_code == 409
    assert calls == []


def test_leaving_rebuild_unlocks_the_tutor(model):
    sid = rebuilding()
    assert tutor(sid).status_code == 409
    ok(rebuild(sid, "leave"))
    ok(tutor(sid))
    assert len(model.calls) == 1


def test_lock_covers_only_the_milestone_being_rebuilt(model):
    sid = rebuilding()
    ok(tutor(sid, ms=MS2))
    assert tutor(sid, ms=MS1).status_code == 409
    assert len(model.calls) == 1


# ---- criterion 3: built alone only when every test passes, no help, no copy ----

def test_passing_rebuild_with_no_help_and_no_copy_is_built_alone(runner):
    sid = rebuilding()
    ran = runner.calls
    body = run(sid, OWN_CODE)
    assert runner.calls == ran + 1 and body["tests_passed"] == body["tests_total"] == 37
    assert_built_alone(sid, body)
    row = rows("built_alone")[0]
    assert row.user_id == USER and row.concept_ids == skills()


@pytest.mark.parametrize("outcome", ["fail", "timeout"])
def test_rebuild_that_does_not_pass_every_test_is_not_built_alone(outcome, runner):
    sid = rebuilding()
    runner.outcome = outcome
    assert_not_built_alone(sid, run(sid, OWN_CODE), copied=False)


def test_help_used_before_the_rebuild_does_not_count_against_it(model, runner):
    runner.outcome = "fail"
    sid = new_session()
    run(sid)
    shown_to_learner(sid, model, HINT)
    mark_passed(sid)
    ok(rebuild(sid))
    assert tutor(sid, "stuck").status_code == 409  # refused, so help in this mode stays at 0
    runner.outcome = "pass"
    assert_built_alone(sid, run(sid, OWN_CODE))


def test_runs_outside_rebuild_mode_never_write_built_alone():
    sid = passed_session()
    assert "rebuild" not in run(sid, OWN_CODE)
    ok(rebuild(sid))
    ok(rebuild(sid, "leave"))
    assert "rebuild" not in run(sid, OWN_CODE)
    assert rows("built_alone") == [] and view(sid)["built_alone"] == []


def test_a_repeated_run_action_id_writes_built_alone_once():
    sid = rebuilding()
    first = run(sid, OWN_CODE, action_id="same-133")
    again = run(sid, OWN_CODE, action_id="same-133")
    assert first == again
    assert_built_alone(sid, first)


def test_a_second_clean_run_does_not_list_the_milestone_twice():
    sid = rebuilding()
    run(sid, OWN_CODE)
    assert run(sid, OWN_CODE)["rebuild"]["built_alone"] is True
    assert view(sid)["built_alone"] == [MS1]


# ---- criterion 4: the copy check ----

def test_copy_check_flags_hint_text(model, runner):
    sid = passed_session()
    shown_to_learner(sid, model, HINT)
    ok(rebuild(sid))
    assert_not_built_alone(sid, run(sid, f"# {HINT}\n{OWN_CODE}"), copied=True)


def test_copy_check_flags_card_text_that_was_never_a_hint(model):
    sid = passed_session()
    shown_to_learner(sid, model, CARD, action_="ask", rung=1)
    assert CARD not in str(saved(sid).get("milestone_hints"))
    ok(rebuild(sid))
    assert_not_built_alone(sid, run(sid, f'"""{CARD}"""\n{OWN_CODE}'), copied=True)


def test_copy_check_ignores_differences_in_whitespace(model):
    sid = passed_session()
    shown_to_learner(sid, model, HINT)
    ok(rebuild(sid))
    reflowed = "# " + "   \n\t ".join(HINT.split())
    assert_not_built_alone(sid, run(sid, reflowed + "\n" + OWN_CODE), copied=True)


def test_copy_check_flags_one_copied_line_of_a_longer_hint(model):
    line = "return ORDERS[order_id]['status'] if order_id in ORDERS else fail()"
    sid = passed_session()
    shown_to_learner(sid, model, f"Here is one way.\n{line}\nThen run it again.",
                     action_="ask", rung=1)
    ok(rebuild(sid))
    assert_not_built_alone(sid, run(sid, f"def f(order_id):\n    {line}\n"), copied=True)


def test_copy_check_checks_saved_hints_after_their_turns_are_gone(model):
    sid = passed_session()
    shown_to_learner(sid, model, HINT)
    sess = saved(sid)
    sess["tutor_turns"] = {}  # only the last 20 turns are kept
    app_mod.STORE[sid] = sess
    ok(rebuild(sid))
    assert_not_built_alone(sid, run(sid, f"# {HINT}\n{OWN_CODE}"), copied=True)


def test_starter_code_lines_quoted_by_the_tutor_are_not_a_copy(model):
    starter = app_mod._course("support_bot").public_view()["milestones"][0]["starter_code"]
    assert STARTER_LINE in starter
    sid = passed_session()
    shown_to_learner(sid, model, f"Read your docstring again:\n{STARTER_LINE}")
    ok(rebuild(sid))
    code = starter.replace("raise NotImplementedError", "return ORDERS[order_id]['status']")
    assert_built_alone(sid, run(sid, code))


def test_a_short_shared_phrase_is_not_a_copy(model):
    sid = passed_session()
    shown_to_learner(sid, model, "Look up the order id.")
    ok(rebuild(sid))
    assert_built_alone(sid, run(sid, f"# Look up the order id.\n{OWN_CODE}"))


def test_the_learners_own_question_is_not_tutor_text(model):
    question = "why does my lookup blow up with a KeyError for order 9999 here?"
    sid = passed_session()
    ok(tutor(sid, "message", text=question))
    ok(rebuild(sid))
    assert_built_alone(sid, run(sid, f"# {question}\n{OWN_CODE}"))


def test_hints_from_another_milestone_or_learner_are_not_a_copy(model):
    other = passed_session("someone-else-133")
    shown_to_learner(other, model, HINT)
    sid = passed_session()
    mark_passed(sid, MS1, MS2)
    run(sid, ms=MS2)
    shown_to_learner(sid, model, CARD, action_="ask", rung=1, ms=MS2)
    ok(rebuild(sid))
    assert_built_alone(sid, run(sid, f"# {HINT}\n# {CARD}\n{OWN_CODE}"))


# ---- criterion 5: passing with copied text ----

def test_passing_tests_with_copied_hint_text_is_not_built_alone_and_can_be_redone(model):
    sid = passed_session()
    shown_to_learner(sid, model, HINT)
    ok(rebuild(sid))
    body = run(sid, f"# {HINT}\n{OWN_CODE}")
    assert body["tests_passed"] == body["tests_total"] == 37
    assert_not_built_alone(sid, body, copied=True)  # `copied` is what the page tells them from
    assert active(view(sid))  # still rebuilding
    assert_built_alone(sid, run(sid, OWN_CODE))


# ---- criterion 6: a self-report writes nothing ----

def test_a_correct_self_report_alone_never_writes_built_alone_or_mastery():
    sid = rebuilding()
    before = len(EvidenceStore().rows(USER))
    r = client().post(f"/agent/sessions/{sid}/respond_stream", headers=hdr(),
                      json={"correct": True, "notes": "correct, I rebuilt it alone"})
    assert r.status_code == 409
    # claims smuggled into the rebuild call are ignored or refused, never believed
    client().post(f"/agent/sessions/{sid}/rebuild", headers=hdr(), json={
        "milestone_id": MS1, "action": "start", "correct": True, "built_alone": True})
    assert len(EvidenceStore().rows(USER)) == before
    assert view(sid)["built_alone"] == []


# ---- criterion 7: evidence only ----

def test_built_alone_is_evidence_only_and_leaves_skill_state_alone(monkeypatch, judge):
    def forbidden(*a, **k):
        raise AssertionError("rebuild must not write skill state")

    monkeypatch.setattr(app_mod, "update_learner_model", forbidden)
    sid = rebuilding()
    before = EvidenceStore().rows(USER)
    profile = EvidenceStore().load_profile(USER)
    assert_built_alone(sid, run(sid, OWN_CODE))
    added = sorted(r.kind for r in EvidenceStore().rows(USER)[len(before):])
    assert added == ["built_alone", "run"]  # no pass, no due date
    assert EvidenceStore().load_profile(USER) == profile
    assert saved(sid)["passed_milestones"] == [MS1]
    assert judge.calls == 0


def test_evidence_store_writes_one_built_alone_row(tmp_path):
    store = EvidenceStore(str(tmp_path / "direct"))
    store.add_built_alone("u133", MS1, skills())
    got = store.rows("u133")
    assert [(r.kind, r.piece_id, r.concept_ids) for r in got] == [("built_alone", MS1, skills())]
    assert store.due("u133", got[0].at) == []

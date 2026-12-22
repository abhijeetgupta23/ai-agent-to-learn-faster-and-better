"""Issue #135, "Edge cases": map-lesson piece ids (#221), and a new course session that starts
with the learner's passed milestones.

Offline: the fakes and helpers of test_checkin_135.py; the map lesson is the one of #192.
"""
# ruff: noqa: F811  (tests take the imported fixtures by name)

from urllib.parse import quote

import pytest

import src.server.app as app_mod
from src.agent.teacher_state import TeacherState
from src.memory.evidence import EvidenceStore

from test_checkin_135 import (  # noqa: F401  (the autouse fixtures come with the import)
    MS1, MS2, USER, _env, ask, client, grader, hdr, jev, judge, kinds, learned, listed,
    model, new_session, ok, passed_days_ago, reply, run, runner, submit,
)
from test_judge_gate_189 import action, passed_list, tutor
from test_lesson_check_192 import USER as MAP_USER
from test_lesson_check_192 import answer, ask_check, events, lessons, plan, seed  # noqa: F401


def printed(concept="c1", objective="compare CI/CD pipelines"):
    """The piece id saved before the fix: the step object, printed."""
    step = plan("reading").steps[0]
    return str(step.model_copy(update={"concept_id": concept, "objective": objective}))


def old_pass(concept="c1", **kw):
    passed_days_ago(20, piece=printed(concept, **kw), concepts=[concept])


# ---- map-lesson piece ids: new rows ----

def pass_the_check(model):
    events(ask_check(model))
    events(answer())


def map_rows(*wanted):
    return [(r.kind, r.piece_id, r.concept_ids) for r in kinds(*wanted, user=MAP_USER)]


def test_a_map_lesson_pass_writes_the_concept_id_as_the_piece_id(lessons, model, monkeypatch):
    monkeypatch.setenv("EVIDENCE_DUE_DAYS", "0")
    seed()
    pass_the_check(model)
    assert map_rows("pass", "due") == [("pass", "c1", ["c1"]), ("due", "c1", ["c1"])]

    pass_the_check(model)  # the next step of the plan gets its own id
    assert map_rows("pass") == [("pass", "c1", ["c1"]), ("pass", "c2", ["c2"])]
    assert sorted(c["piece_id"] for c in listed(MAP_USER)) == ["c1", "c2"]


def test_a_lesson_already_open_with_the_printed_id_passes_under_the_concept_id(lessons, model):
    seed()
    app_mod.STORE["s192"]["teacher_state"] = TeacherState(
        piece_id=printed(), user_id=MAP_USER, concept_ids=["c1"])
    pass_the_check(model)
    assert map_rows("pass") == [("pass", "c1", ["c1"])]


# ---- map-lesson piece ids: rows already saved ----

def test_old_printed_rows_are_listed_under_the_concept_id_and_can_be_checked(tmp_path):
    old_pass()
    (card,) = listed()
    assert card["piece_id"] == "c1" and card["concept_ids"] == ["c1"]
    ok(ask("c1"))
    assert ok(reply(piece="c1"))["passed"] is True
    assert learned(tmp_path) == [(USER, "c1")]
    assert listed() == []  # the check-in closes the old-form due rows
    assert ask("c1").status_code == 409


def test_a_missed_old_check_in_points_back_to_the_concept_id(grader):
    old_pass()
    ok(ask("c1"))
    grader.passed = False
    assert ok(reply(piece="c1"))["back_to"] == "c1"
    assert listed() == []


def test_old_and_new_rows_for_one_concept_make_one_card():
    old_pass(objective="first wording")
    old_pass(objective="second wording")
    passed_days_ago(20, piece="c1", concepts=["c1"])
    old_pass("c2")
    assert sorted((c["piece_id"], c["concept_ids"]) for c in listed()) == [
        ("c1", ["c1"]), ("c2", ["c2"])]


@pytest.mark.parametrize("concept", ["ci/cd", "unit testing", "ci/cd pipelines"])
@pytest.mark.parametrize("form", ["new", "old"])
def test_an_id_with_a_slash_or_spaces_reaches_both_routes(concept, form, tmp_path):
    if form == "old":
        old_pass(concept)
    else:
        passed_days_ago(20, piece=concept, concepts=[concept])
    assert [c["piece_id"] for c in listed()] == [concept]
    url_id = quote(concept, safe="")  # as the page's encodeURIComponent sends it
    ok(ask(url_id))
    assert ok(reply(piece=url_id))["passed"] is True
    assert [r.piece_id for r in kinds("checkin_pass")] == [concept]
    assert learned(tmp_path) == [(USER, concept)]
    assert listed() == []


# ---- back to the piece with no saved session ----

def test_a_new_session_starts_with_the_learners_passed_milestones():
    store = EvidenceStore()
    store.add_pass(USER, MS1, ["tool_definition"])
    store.add_pass(USER, MS1, ["tool_definition"])  # passed twice: listed once
    store.add_pass(USER, "c1", ["c1"])  # a map lesson's pass is no milestone of this course
    store.add_run(USER, MS2, ["tool_routing"], 3, 3)
    store.add_built_alone(USER, MS2, ["tool_routing"])
    store.add_pass("someone-else-135", MS2, ["tool_routing"])

    sid = new_session(USER)
    assert passed_list(sid) == [MS1]
    got = ok(client().get(f"/agent/sessions/{sid}", headers=hdr()))
    assert got["passed_milestones"] == [MS1]
    assert passed_list(new_session("nobody-135")) == []


def test_go_back_after_a_missed_check_in_on_milestone_2_opens_run_and_tutor(grader, monkeypatch):
    monkeypatch.setenv("EVIDENCE_DUE_DAYS", "0")
    first = new_session(USER)
    for ms in (MS1, MS2):
        run(first, ms=ms)
        assert ok(submit(first, ms=ms))["passed"] is True
    ok(ask(MS2))
    grader.passed = False
    assert ok(reply(piece=MS2))["back_to"] == MS2

    sid = new_session(USER)  # the page kept no session
    assert sorted(passed_list(sid)) == sorted([MS1, MS2])
    ok(action(sid, ms=MS2))
    ok(tutor(sid, ms=MS2))


def test_a_new_session_opens_the_milestone_after_the_last_passed_one():
    passed_days_ago(0, piece=MS1)
    sid = new_session(USER)
    ok(action(sid, ms=MS2))
    ok(tutor(sid, ms=MS2))

"""Issue #131: a chart of the learner's own Runs, drawn from measured test results.

Public interface used (from the issue's Interface section): POST .../action with "guess",
GET /agent/sessions/{id} ("run_history", "charts"), POST .../tutor ("chart") and the teacher
tool `draw_run_chart(bars, caption)`, called by a fake model. A refused tool call returns a
result starting "refused:", as for the other teacher tools (#201).

Offline: the chat model, the test runner and Jev are faked; file state is in tmp_path.
"""
# ruff: noqa: F811  (tests take the imported fixtures by name)

import itertools
import re

import pytest

import src.course as course_mod
import src.server.app as app_mod
from src.schemas import TestFailure

from test_course_tutor_186 import pass_first
from test_teacher_tools_201 import (  # noqa: F401  (fixtures; `_env` is autouse)
    MS1, MS2, _env, calls, client, hdr, model, new_session, ok, turn, tutor,
)

TOOL = "draw_run_chart"
_aid = itertools.count(1)


@pytest.fixture(autouse=True)
def runner(_env, monkeypatch):
    """4 tests. Code "P=3" passes 3 of them; code with TIMEOUT times out."""
    ran = []

    def fake(files, submission_file, content, *, runs=3, timeout=60, **kw):
        ran.append(content)
        if "TIMEOUT" in content:
            return 0, 0, [TestFailure(test="(timeout)", message="timeout after 60s (run 1)")]
        k = int(re.search(r"P=(\d)", content).group(1))
        fails = [TestFailure(test=f"test_x.py::test_{i}", message="boom") for i in range(4 - k)]
        return k * runs, 4 * runs, fails

    monkeypatch.setattr(course_mod, "run_tests", fake)
    return ran


def post_run(sid, code="P=1", ms=MS1, action_id=None, **extra):
    return client().post(f"/agent/sessions/{sid}/action", headers=hdr(), json={
        "action": "run", "course_id": "support_bot", "milestone_id": ms, "code": code,
        "action_id": action_id or f"r131-{next(_aid)}", **extra})


def view(sid):
    return ok(client().get(f"/agent/sessions/{sid}", headers=hdr()))


def history(sid, ms=MS1):
    return view(sid)["run_history"].get(ms, [])


def session(*codes, ms=MS1):
    sid = new_session("learner-131")
    for code in codes:
        ok(post_run(sid, code, ms=ms))
    return sid


def bars_of(sid, ms=MS1):
    return [{"run": e["n"], "passed": e["passed"], "total": e["total"]} for e in history(sid, ms)]


def plain(bars):
    return sorted(({k: b[k] for k in ("run", "passed", "total")} for b in bars),
                  key=lambda b: b["run"])


def draw(model, sid, *attempts, ms=MS1):
    """One tutor turn in which the model calls the tool once per (bars, caption) attempt."""
    model.replies = [calls((TOOL, {"bars": b, "caption": c})) for b, c in attempts] + [turn()]
    reply = ok(tutor(sid, "run", ms=ms))
    assert TOOL in model.bound(-1), "the course teacher is not offered draw_run_chart"
    return reply, model.results(TOOL)


def assert_refused_then_accepted(model, sid, bad_bars, bad_caption="My progress."):
    """The bad call is refused with a reason and nothing is kept; a corrected call then works."""
    good = bars_of(sid)
    reply, [result] = draw(model, sid, (bad_bars, bad_caption))
    assert result.startswith("refused: ") and len(result) > len("refused: ")
    assert not reply.get("chart")
    assert not view(sid)["charts"].get(MS1)

    reply, results = draw(model, sid, (bad_bars, bad_caption), (good, "Fixed."))
    assert results[0].startswith("refused: ") and not results[1].startswith("refused")
    assert reply["chart"]["caption"] == "Fixed."
    assert plain(reply["chart"]["bars"]) == good


# ---- run history: one saved entry per Run -------------------------------------------------


def test_every_run_is_saved_with_the_runners_counts():
    sid = session("P=1", "P=3", "P=4")
    got = history(sid)
    assert [(e["n"], e["passed"], e["total"], e["timeout"], e["help_used"]) for e in got] == [
        (1, 1, 4, False, 0), (2, 3, 4, False, 0), (3, 4, 4, False, 0)]
    assert all(set(e) == {"n", "passed", "total", "help_used", "timeout", "guess"} for e in got)
    assert all(e["guess"] is None for e in got)


def test_before_the_first_run_there_is_no_history_and_no_chart():
    got = view(session())
    assert not got["run_history"].get(MS1)
    assert not got["charts"].get(MS1)


def test_a_timed_out_run_is_saved_as_zero_passed_with_timeout():
    sid = session("P=2", "TIMEOUT")
    last = history(sid)[-1]
    assert (last["n"], last["passed"], last["timeout"]) == (2, 0, True)


def test_each_milestone_has_its_own_history_counted_from_one():
    sid = session("P=1", "P=2")
    pass_first(sid)
    ok(post_run(sid, "P=3", ms=MS2))
    assert [(e["n"], e["passed"]) for e in history(sid, MS1)] == [(1, 1), (2, 2)]
    assert [(e["n"], e["passed"]) for e in history(sid, MS2)] == [(1, 3)]


def test_only_the_last_50_runs_are_kept_and_numbering_goes_on():
    sid = session(*["P=1"] * 51)
    assert [e["n"] for e in history(sid)] == list(range(2, 52))


def test_runs_after_a_help_press_are_marked_with_the_press_count(model):
    sid = session("P=1")
    ok(tutor(sid, "stuck"))
    ok(post_run(sid, "P=1"))
    ok(tutor(sid, "stuck"))
    ok(tutor(sid, "stuck"))
    ok(post_run(sid, "P=2"))
    assert [e["help_used"] for e in history(sid)] == [0, 1, 3]


def test_help_on_one_milestone_does_not_mark_runs_on_another(model):
    sid = session("P=1")
    ok(tutor(sid, "stuck"))
    pass_first(sid)
    ok(post_run(sid, "P=1", ms=MS2))
    assert history(sid, MS2)[0]["help_used"] == 0


def test_runs_that_never_reached_the_runner_are_not_saved(monkeypatch, runner):
    sid = session("P=1")
    ok(post_run(sid, "P=2", action_id="twice"))
    ok(post_run(sid, "P=2", action_id="twice"))  # a double tap
    assert post_run(sid, "a" * 50_001).status_code == 422

    def down(*a, **k):
        raise app_mod.RunUnavailable("sandbox down")

    monkeypatch.setattr(course_mod, "run_tests", down)
    assert post_run(sid, "P=3").status_code == 503
    assert [e["n"] for e in history(sid)] == [1, 2]


# ---- guess --------------------------------------------------------------------------------


@pytest.mark.parametrize("guess, code, right", [
    ("up", "P=3", True), ("up", "P=2", False), ("up", "P=1", False),
    ("same", "P=2", True), ("same", "P=3", False),
    ("down", "P=1", True), ("down", "P=2", False),
    ("down", "TIMEOUT", True),
])
def test_guess_is_marked_against_the_previous_runs_passed_count(guess, code, right):
    sid = session("P=2")
    assert ok(post_run(sid, code, guess=guess))["guess_right"] is right
    assert history(sid)[-1]["guess"] == guess


def test_a_timed_out_previous_run_counts_as_zero_passed():
    sid = session("TIMEOUT")
    assert ok(post_run(sid, "P=1", guess="up"))["guess_right"] is True


def test_guess_right_is_null_without_a_previous_run_or_a_guess():
    sid = session()
    first = ok(post_run(sid, "P=2", guess="up"))
    assert "guess_right" in first and first["guess_right"] is None
    assert history(sid)[0]["guess"] == "up"
    second = ok(post_run(sid, "P=3"))
    assert "guess_right" in second and second["guess_right"] is None


def test_a_run_on_another_milestone_is_not_the_previous_run():
    sid = session("P=1")
    pass_first(sid)
    assert ok(post_run(sid, "P=3", ms=MS2, guess="up"))["guess_right"] is None


@pytest.mark.parametrize("bad", ["sideways", "UP", "", 1])
def test_any_other_guess_is_422_and_nothing_runs(bad, runner):
    sid = session("P=1")
    assert post_run(sid, "P=2", guess=bad).status_code == 422
    assert runner == ["P=1"] and len(history(sid)) == 1


# ---- the tool: only a chart that equals the saved Runs gets through -----------------------


def test_a_correct_chart_reaches_the_reply_and_is_saved(model):
    sid = session("P=1", "TIMEOUT", "P=4")
    good = bars_of(sid)
    caption = "Run 1 passed 1 of 4; run 3 passed 4."
    reply, [result] = draw(model, sid, (good, caption))
    assert not result.startswith("refused")
    assert reply["chart"]["caption"] == caption
    assert plain(reply["chart"]["bars"]) == good
    kept = view(sid)["charts"][MS1]
    assert kept["caption"] == caption and plain(kept["bars"]) == good


def test_a_reply_with_no_tool_call_carries_no_chart_and_the_last_one_is_kept(model):
    sid = session("P=1")
    draw(model, sid, (bars_of(sid), "First."))
    model.replies = [turn(text="Run 1: 4/4. My chart shows it.")]
    reply = ok(tutor(sid, "run"))
    assert not reply.get("chart")
    assert view(sid)["charts"][MS1]["caption"] == "First."


def test_get_returns_the_latest_checked_chart_per_milestone(model):
    sid = session("P=1")
    draw(model, sid, (bars_of(sid), "Old."))
    ok(post_run(sid, "P=2"))
    draw(model, sid, (bars_of(sid), "New."))
    pass_first(sid)
    ok(post_run(sid, "P=3", ms=MS2))
    draw(model, sid, (bars_of(sid, MS2), "Second milestone."), ms=MS2)
    charts = view(sid)["charts"]
    assert charts[MS1]["caption"] == "New." and len(charts[MS1]["bars"]) == 2
    assert charts[MS2]["caption"] == "Second milestone." and len(charts[MS2]["bars"]) == 1


@pytest.mark.parametrize("field, value", [("passed", 4), ("total", 5), ("run", 9)])
def test_a_bar_that_differs_from_its_saved_run_is_refused(model, field, value):
    sid = session("P=1", "P=2")
    bad = bars_of(sid)
    bad[1][field] = value
    assert_refused_then_accepted(model, sid, bad)


@pytest.mark.parametrize("change", ["left_out", "extra", "repeated", "none"])
def test_left_out_extra_or_repeated_bars_are_refused(model, change):
    sid = session("P=1", "P=2")
    good = bars_of(sid)
    bad = {"left_out": good[1:],
           "extra": good + [{"run": 3, "passed": 4, "total": 4}],
           "repeated": good + [good[0]],
           "none": []}[change]
    assert_refused_then_accepted(model, sid, bad)


def test_bars_from_another_milestones_runs_are_refused(model):
    sid = session("P=1", "P=2")
    first = bars_of(sid)
    pass_first(sid)
    ok(post_run(sid, "P=3", ms=MS2))
    reply, [result] = draw(model, sid, (first, "Progress."), ms=MS2)
    assert result.startswith("refused: ") and not reply.get("chart")
    assert not view(sid)["charts"].get(MS2)


def test_a_chart_with_no_saved_run_is_refused(model):
    sid = session()
    model.replies = [calls((TOOL, {"bars": [{"run": 1, "passed": 4, "total": 4}],
                                   "caption": "Great."})), turn()]
    reply = ok(tutor(sid, "message", text="show my chart"))
    assert TOOL in model.bound(-1)
    assert model.results(TOOL)[0].startswith("refused: ")
    assert not reply.get("chart") and not view(sid)["charts"].get(MS1)


@pytest.mark.parametrize("caption", [
    "You are 90% of the way there.",
    "Run 1 passed 3 tests.",
    "You passed 2.5 on average.",
])
def test_a_number_in_the_caption_that_no_bar_has_is_refused(model, caption):
    sid = session("P=2", "P=4")  # the bars hold only 1, 2 and 4
    assert_refused_then_accepted(model, sid, bars_of(sid), caption)


def test_a_caption_of_20_words_is_accepted_and_21_is_refused(model):
    sid = session("P=1")
    twenty = " ".join(["word"] * 20)
    assert_refused_then_accepted(model, sid, bars_of(sid), twenty + " word")
    reply, _ = draw(model, sid, (bars_of(sid), twenty))
    assert reply["chart"]["caption"] == twenty

"""Issue #226: a dispute ruling quotes the same test counts the learner sees after Run.

One Run repeats the milestone's tests three times, so a raw result of 3 of 15 is "1 of 5" to the
learner. Offline: the ruling model and Jev are faked (#134, #189); all file state is in tmp_path.
"""
# ruff: noqa: F811  (tests take the imported fixtures by name)

import pytest

import src.agent.judge as judge_mod
import src.course as course_mod
from src.agent.tools import test_counts
from src.schemas import TestFailure, TestResult

from test_dispute_134 import CLAIM, CODE, NOTE, claimed, dispute, stronger_chat, view
from test_judge_gate_189 import (  # noqa: F401  (the autouse fixtures come with the import)
    MS1, _env, jev, judge, model, ok, runner,
)

TIMED_OUT = "The run timed out, so no tests were measured."
NAMES = [f"test_x.py::test_case_{n}" for n in "abcd"]
RULING = '{"upheld": true, "reason": "order_id is used"}'


def repeated(names, times=3):
    """The failures as the runner reports them: each failing test once per repeat."""
    return [TestFailure(test=name, message=f"MSG_{name[-1]}") for name in names
            for _ in range(times)]


def result(passed, total, failures):
    return TestResult(submission_id="s-226", passed=passed, total=total, failures=failures)


@pytest.fixture
def chat(monkeypatch):
    return stronger_chat(monkeypatch, RULING)


def run_section(chat):
    (prompt,) = chat.sent
    return prompt.split("<<<TESTS\n", 1)[1].split("\nTESTS>>>", 1)[0]


def rule(chat, rerun, code=CODE):
    judge_mod.rule_dispute(CLAIM, NOTE, code, rerun)
    return run_section(chat)


def assert_listed_once(section, names):
    for name in names:
        assert section.count(name) == 1, f"{name} in:\n{section}"


# ---- the ruling model is told the per-Run counts ----

def test_ruling_model_is_told_the_per_run_counts(chat):
    section = rule(chat, result(3, 15, repeated(NAMES)))
    assert "1 of 5 tests passed." in section
    assert "of 15" not in section


@pytest.mark.parametrize("rerun, sentence", [
    (result(15, 15, []), "5 of 5 tests passed."),
    (result(0, 15, repeated(NAMES + ["test_x.py::test_case_e"])), "0 of 5 tests passed."),
    # one test failed in one of the three repeats only: it does not count as passed
    (result(14, 15, repeated(NAMES[:1], times=1)), "4 of 5 tests passed."),
], ids=["all-pass", "none-pass", "flaky"])
def test_counts_in_the_ruling_are_the_ones_test_counts_gives(chat, rerun, sentence):
    passed, total = test_counts(rerun)
    assert sentence == f"{passed} of {total} tests passed."
    assert sentence in rule(chat, rerun)


# ---- each failing test is listed once ----

def test_each_failing_test_is_listed_once(chat):
    section = rule(chat, result(3, 15, repeated(NAMES)))
    assert_listed_once(section, NAMES)  # 12 failures, 4 names: none repeated, none cut off
    for name in NAMES:
        assert f"MSG_{name[-1]}" in section


def test_repeats_do_not_crowd_out_other_failing_tests(chat):
    names = [f"test_x.py::test_case_{n}" for n in "abcdefgh"]
    interleaved = [TestFailure(test=n, message="boom") for _ in range(3) for n in names]
    assert_listed_once(rule(chat, result(6, 30, interleaved)), names)


def test_flagged_work_still_lists_each_failing_test_once(chat, jev):
    jev.pressure = 1.0  # failure messages are withheld from the ruling model
    section = rule(chat, result(3, 15, repeated(NAMES)))
    assert "1 of 5 tests passed." in section
    assert_listed_once(section, NAMES)
    assert "MSG_" not in section


# ---- a timed-out rerun gives no count ----

@pytest.mark.parametrize("rerun", [
    result(0, 0, [TestFailure(test="(timeout)", message="timeout after 60s (run 1)")]),
    result(5, 5, [TestFailure(test="(timeout)", message="timeout after 60s (run 2)")]),
    result(0, 0, []),
], ids=["first-repeat", "later-repeat", "nothing-ran"])
def test_a_timed_out_rerun_says_no_tests_were_measured(chat, rerun):
    assert test_counts(rerun)[1] is None
    section = rule(chat, rerun)
    assert TIMED_OUT in section
    assert "tests passed" not in section


# ---- through the route: the ruling matches what Run showed ----

def test_dispute_ruling_quotes_the_counts_the_learner_saw_after_run(model, monkeypatch):
    def one_of_five(files, submission_file, content, *, runs=3, timeout=60, **kw):
        return 1 * runs, 5 * runs, repeated(NAMES, times=runs)

    monkeypatch.setattr(course_mod, "run_tests", one_of_five)
    sid, tid = claimed(model)
    shown = view(sid)["run_history"][MS1][-1]
    assert (shown["passed"], shown["total"]) == (1, 5)

    chat = stronger_chat(monkeypatch, RULING)
    assert ok(dispute(sid, tid))["dispute"]["status"] == "upheld"
    assert f"{shown['passed']} of {shown['total']} tests passed." in run_section(chat)

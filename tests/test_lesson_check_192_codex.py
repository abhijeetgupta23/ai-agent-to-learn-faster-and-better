"""Codex on PR 194: a failed check answer is recorded in the learner model, not only in evidence."""

from test_lesson_check_192 import ask_check, answer, events, named, seed, state  # noqa: F401
from test_lesson_check_192 import _env, jev, judge, lessons, model  # noqa: F401  (fixtures)


def test_a_failed_check_updates_the_learner_model(lessons, model, judge):  # noqa: F811
    seed()
    events(ask_check(model))
    judge.fail()
    before = len(state()["learner"].session_history)
    evs = events(answer(text="dunno"))
    learner = state()["learner"]
    assert len(learner.session_history) == before + 1
    assert learner.session_history[-1].correct is False
    assert named(evs, "learner")

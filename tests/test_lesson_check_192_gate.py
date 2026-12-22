"""Gate: on a checked lesson, a typed "I've got it" before any check question marks nothing mastered (#192)."""

from test_lesson_check_192 import answer, events, mastered, named, seed, state, turn  # noqa: F401
from test_lesson_check_192 import _env, jev, judge, judged, lessons, model  # noqa: F401  (fixtures)


def test_typed_got_it_before_the_check_marks_nothing_mastered(lessons, model, judged):  # noqa: F811
    seed()
    model.replies = [turn(text="Good, now why?")]
    evs = events(answer())
    assert judged == [] and lessons.taught == []
    assert "c1" not in mastered()
    assert not any("c1" in d["learner"]["mastered_concepts"] for d in named(evs, "learner"))
    assert state()["steps_taught"] == 1

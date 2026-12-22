"""Gates for Codex findings on PR 208 (#133)."""
import src.server.app as app_mod

from test_judge_gate_189 import (  # noqa: F401  (the autouse fixtures come with the import)
    _env, jev, judge, model, ok, run, runner, saved,
)
from test_rebuild_alone_133 import CARD, OWN_CODE, assert_not_built_alone, passed_session, rebuild, shown_to_learner


def test_card_text_trimmed_from_the_shown_turns_still_counts_as_copied(model):  # noqa: F811
    # Only the last 20 turns stay on screen; the copy check must still see older ones.
    sid = passed_session()
    shown_to_learner(sid, model, CARD, action_="ask", rung=1)
    for i in range(app_mod.MAX_TUTOR_TURNS + 2):
        shown_to_learner(sid, model, f"Question {i}: what does the lookup return?", action_="ask", rung=1)
    assert CARD not in str(saved(sid)["tutor_turns"])
    ok(rebuild(sid))
    assert_not_built_alone(sid, run(sid, f'"""{CARD}"""\n{OWN_CODE}'), copied=True)


def test_replaying_a_failed_review_is_locked_during_a_rebuild(judge, model):  # noqa: F811
    from test_judge_gate_189 import session_after_run, submit, turn
    judge.fail()
    sid = session_after_run()
    model.replies = [turn("ask", 1, "REVIEW_HINT: what should an unknown id do?")]
    failed = submit(sid, action_id="review-1")
    assert failed.json()["passed"] is False
    judge.score, judge.decision = 4, True
    run(sid, "y = 2")
    assert ok(submit(sid))["passed"] is True
    ok(rebuild(sid))
    replay = submit(sid, action_id="review-1")
    assert replay.status_code == 409 and "hints locked" in replay.text
    assert "REVIEW_HINT" not in replay.text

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

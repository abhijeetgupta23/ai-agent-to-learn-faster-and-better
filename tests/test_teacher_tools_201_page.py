"""Issue #201, criterion 8: the page shows Submit and Next when the tutor offers them.

The page's own script runs in Node against the fake browser of #189; no network, no model calls.
"""

import json

from test_judge_gate_189_page import FAILING, MS1, PASSING, node, play


def reply(*effects):
    return {"feedback": "", "action": "ask", "rung": 1, "text": "ok", "cost": {},
            "effects": list(effects)}


ASK = """
page.type("tutor-ask", "and now?");
await page.click("tutor-send");
"""
RUN = """
await page.open();
await page.click("run");
"""
BUTTONS = 'return { submit: page.shown("submit-milestone"), next: page.shown("next-milestone") };'


@node
def test_passing_tests_alone_do_not_show_submit():
    assert play(RUN + BUTTONS, run=PASSING, tutor=reply()) == {"submit": False, "next": False}


@node
def test_offer_review_shows_submit():
    got = play(RUN + BUTTONS, run=PASSING, tutor=reply("offer_review"))
    assert got == {"submit": True, "next": False}


@node
def test_offer_review_never_shows_submit_over_a_failing_run():
    got = play(RUN + BUTTONS, run=FAILING, tutor=reply("offer_review"))
    assert got["submit"] is False


@node
def test_an_offer_stays_for_the_rest_of_the_milestone():
    got = play(RUN + ASK + BUTTONS, run=PASSING, tutor=[reply("offer_review"), reply()])
    assert got["submit"] is True


@node
def test_a_later_offer_shows_submit_after_a_typed_question():
    got = play(RUN + ASK + BUTTONS, run=PASSING, tutor=[reply(), reply("offer_review")])
    assert got["submit"] is True


@node
def test_a_failed_tutor_call_does_not_trap_a_passing_learner():
    got = play(RUN + BUTTONS, run=PASSING, tutor=reply(), tutor_status=502)
    assert got["submit"] is True
    got = play(RUN + BUTTONS, run=FAILING, tutor=reply(), tutor_status=502)
    assert got["submit"] is False


@node
def test_open_next_milestone_shows_next():
    saved = json.dumps({"course_id": "support_bot", "session_id": "sid1", "milestone_id": MS1})
    got = play("await page.tick();" + ASK + BUTTONS,
               storage={"lf_course_session": saved},
               session={"kind": "course", "course_id": "support_bot", "milestone_id": MS1,
                        "last_result": None, "tutor_turns": {}, "passed_milestones": []},
               tutor=reply("open_next_milestone"))
    assert got["next"] is True

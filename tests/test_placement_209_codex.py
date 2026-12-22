# ruff: noqa: F811
"""Gates for Codex findings on PR 223 (#209)."""
from test_judge_gate_189 import (  # noqa: F401  (the autouse fixtures come with the import)
    MS1, _env, client, hdr, jev, judge, model, new_session, ok, run, runner, saved, turn,
)
from test_judge_gate_189_page import node, play
from test_placement_209 import grader, send  # noqa: F401
from test_placement_209_page import QUESTIONS


def test_a_run_reply_names_the_placed_next_rung(grader):
    ok(send(skip=True))
    sid = new_session("learner-209")
    got = run(sid)
    assert got["help"][MS1]["next"] == "point"


def test_without_placement_the_next_rung_is_ask(grader):
    sid = new_session("learner-209")
    assert run(sid)["help"][MS1]["next"] == "ask"


SESSION = {"kind": "course", "course_id": "support_bot", "milestone_id": "order_status_tool",
           "last_result": None, "tutor_turns": {}, "passed_milestones": []}


@node
def test_a_reload_asks_questions_the_grader_could_not_write_before():
    got = play("""
    for (let i = 0; i < 6; i++) await page.tick();
    return { text: page.visible(), run: page.shown("run") };
    """, storage={"lf_learner_id": "learner-209",
                  "lf_course_session": '{"course_id": "support_bot", "session_id": "sid1"}'},
        session=SESSION, placement_questions={"done": False, "questions": QUESTIONS})
    assert "QUESTION_209_1" in got["text"]
    assert got["run"] is False


@node
def test_the_help_line_shows_the_servers_next_rung():
    got = play("""
    for (let i = 0; i < 4; i++) await page.tick();
    await openCourse("support_bot");
    for (let i = 0; i < 4; i++) await page.tick();
    await page.click("run");
    for (let i = 0; i < 6; i++) await page.tick();
    return { line: page.byId("help-used").textContent };
    """, storage={"lf_learner_id": "learner-209"},
        run={"result": {"failures": []}, "tests_passed": 0, "tests_total": 3, "run_count": 1,
             "guess_right": None,
             "help": {"order_status_tool": {"used": 0, "rung": 0, "rung_name": "", "runs": 1,
                                            "next": "point"}}})
    assert "Next press: point" in got["line"]

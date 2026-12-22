"""Codex on PR 220: the tutor's chart caption is tutor text, so it is hidden while rebuilding alone."""
# ruff: noqa: F811  (tests take the imported fixtures by name)

from test_judge_gate_189_page import node, play
from test_run_chart_131 import (  # noqa: F401  (fixtures; `_env` and `runner` are autouse)
    MS1, _env, model, runner,
)
from test_run_chart_131_page import CAPTION, COLUMNS, SAVED, drawn_chart


@node
def test_the_tutor_caption_is_hidden_while_rebuilding_after_a_reload(model):
    drawn = drawn_chart(model)
    drawn["session"] = {**drawn["session"], "rebuild": {MS1: {"active": True}}}
    got = play("await page.tick();" + COLUMNS +
               'return { cols: columns(), text: page.visible("work") };',
               storage={"lf_course_session": SAVED}, **drawn)
    assert len(got["cols"]) == 4  # the bars are measured Runs, not tutor help
    assert CAPTION not in got["text"]


@node
def test_the_caption_is_shown_when_not_rebuilding(model):
    drawn = drawn_chart(model)
    got = play("await page.tick();" + 'return page.visible("work");',
               storage={"lf_course_session": SAVED}, **drawn)
    assert CAPTION in got

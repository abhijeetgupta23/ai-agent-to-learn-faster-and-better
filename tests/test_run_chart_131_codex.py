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


from test_run_chart_131 import assert_refused_then_accepted, bars_of, session  # noqa: E402
import pytest  # noqa: E402


@pytest.mark.parametrize("caption", [
    "Ninety percent of tests passed.", "You passed thirty tests.", "Half the tests pass.",
    "Run 1 passed 25% of tests.", "Twice as many tests pass now.",
])
def test_an_amount_the_check_cannot_match_is_refused(model, caption):
    sid = session("P=1")
    assert_refused_then_accepted(model, sid, bars_of(sid), caption)


from test_run_chart_131 import draw  # noqa: E402


def test_the_chart_caption_is_queued_for_giveaway_scoring(model, monkeypatch):
    """Codex on PR 220: a non-help turn's caption is read by the learner, so #199 scores it too."""
    from src.agent import giveaway
    queued = []
    monkeypatch.setattr(giveaway, "later", lambda text, *a, **k: queued.append(text))
    sid = session("P=1")
    reply, _ = draw(model, sid, (bars_of(sid), "Run 1 CAPTIONMARK"))
    assert reply["chart"]["caption"] == "Run 1 CAPTIONMARK"
    assert any("CAPTIONMARK" in t for t in queued)

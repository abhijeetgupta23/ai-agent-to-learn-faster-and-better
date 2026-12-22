"""Issue #131: the course page's run chart and guess buttons.

The page's own script runs in Node against the fake browser of #189 (tests/page_dom_189.js).
Charts and session views come from the real server (its model and test runner faked).

The issue names no page hooks, so these tests set the smallest set they can measure:
  #run-chart            the chart area (also holds the empty-state line)
    .run-col            one per Run, oldest first; its text includes "timeout" for a timed-out Run
      .run-bar          one per column, with a percentage (or px) `style.height`
      .run-dot          only on Runs made after help was used
Build these with createElement: the fake browser does not parse innerHTML.
"""
# ruff: noqa: F811  (tests take the imported fixtures by name)

import json

import pytest

from test_judge_gate_189_page import PASSING, node, play
from test_run_chart_131 import (  # noqa: F401  (fixtures; `_env` and `runner` are autouse)
    MS1, _env, bars_of, draw, model, ok, post_run, runner, session, tutor, view,
)

EMPTY = "Run your code to see your progress"
CAPTION = "Run 4 passed all 4."
SAVED = json.dumps({"course_id": "support_bot", "session_id": "sid1", "milestone_id": MS1})

COLUMNS = """
const columns = () => {
  const chart = page.byId("run-chart");
  if (!chart || !page.shown("run-chart")) return [];
  return chart.querySelectorAll(".run-col").map(col => {
    const bars = col.querySelectorAll(".run-bar");
    const style = bars.length ? (bars[0].style.height || bars[0].getAttribute("style") || "") : "";
    const height = String(style).replace(/^.*?height\\s*:\\s*/, "");
    return { bars: bars.length, height: parseFloat(height), text: col.textContent,
             dot: !!col.querySelector(".run-dot") };
  });
};
"""


def drawn_chart(model):
    """Four real Runs (timeout, 1/4, then help, 1/4 and 4/4) and a checked chart of them."""
    sid = session("TIMEOUT", "P=1")
    ok(tutor(sid, "stuck"))
    ok(post_run(sid, "P=1"))
    last = ok(post_run(sid, "P=4"))
    reply, _ = draw(model, sid, (bars_of(sid), CAPTION))
    return {"session": view(sid), "tutor": reply, "run": last}


def assert_chart(cols):
    assert [c["bars"] for c in cols] == [1, 1, 1, 1]
    heights = [c["height"] for c in cols]
    assert heights[0] == 0 and heights[3] > 0
    assert heights[1] == pytest.approx(heights[3] / 4, rel=0.02)
    assert heights[2] == pytest.approx(heights[3] / 4, rel=0.02)
    assert ["timeout" in c["text"].lower() for c in cols] == [True, False, False, False]
    assert [c["dot"] for c in cols] == [False, False, True, True]


@node
def test_before_the_first_run_the_chart_area_says_to_run():
    got = play(COLUMNS + """
    await page.open();
    return { text: page.visible("run-chart"), cols: columns().length };
    """, run=PASSING)
    assert EMPTY.lower() in got["text"].lower()
    assert got["cols"] == 0


@node
def test_a_chart_from_the_tutor_is_drawn_one_bar_per_run(model):
    drawn = drawn_chart(model)
    got = play(COLUMNS + """
    await page.open();
    await page.click("run");
    await page.tick();
    return { cols: columns(), text: page.visible("work") };
    """, **drawn)
    assert_chart(got["cols"])
    assert CAPTION in got["text"]
    assert EMPTY.lower() not in got["text"].lower()


@node
def test_bars_come_from_the_checked_chart_never_from_the_reply_text(model):
    drawn = drawn_chart(model)
    drawn["tutor"] = {**drawn["tutor"], "text": "Run 5: 9 of 9 passed. ▇▇▇"}
    got = play(COLUMNS + 'await page.open(); await page.click("run"); await page.tick();'
               " return columns();", **drawn)
    assert_chart(got)


@node
def test_the_chart_and_history_come_back_after_a_reload(model):
    drawn = drawn_chart(model)
    got = play("await page.tick();" + COLUMNS +
               'return { cols: columns(), text: page.visible("work") };',
               storage={"lf_course_session": SAVED}, **drawn)
    assert_chart(got["cols"])
    assert CAPTION in got["text"]


GUESS = """
const guesses = () => page.byId("work").querySelectorAll("button").filter(b => {
  if (!/^(up|same|down)$/i.test(b.textContent.trim())) return false;
  for (let n = b; n; n = n.parentNode) if (n.hidden || n.style.display === "none") return false;
  return true;
});
const names = () => guesses().map(b => b.textContent.trim().toLowerCase());
const runs = () => page.calls.filter(c => c.url.endsWith("/action"));
"""


@node
def test_guess_buttons_show_from_the_second_run_and_the_guess_goes_with_it():
    got = play(GUESS + """
    await page.open();
    page.byId("run").click();
    await page.tick();
    const first = names();
    await page.releaseRun();
    page.byId("run").click();
    await page.tick();
    const second = names();
    const same = guesses().find(b => /same/i.test(b.textContent));
    if (same) { same.click(); await page.tick(); }
    await page.releaseRun();
    return { first, second, sent: runs().map(c => c.body.guess || null) };
    """, run=[{**PASSING, "guess_right": None}, {**PASSING, "guess_right": True, "run_count": 2}],
         run_hold=True)
    assert got == {"first": [], "second": ["up", "same", "down"], "sent": [None, "same"]}


@node
@pytest.mark.parametrize("guess, right, line", [
    ("up", True, "you guessed up: right"),
    ("down", False, "you guessed down: not this time"),
])
def test_after_the_result_the_page_says_whether_the_guess_was_right(guess, right, line):
    got = play(GUESS + f"""
    await page.open();
    page.byId("run").click();
    await page.tick();
    await page.releaseRun();
    page.byId("run").click();
    await page.tick();
    const b = guesses().find(x => x.textContent.trim().toLowerCase() === "{guess}");
    if (b) {{ b.click(); await page.tick(); }}
    await page.releaseRun();
    return page.visible("work");
    """, run=[{**PASSING, "guess_right": None}, {**PASSING, "guess_right": right}], run_hold=True)
    assert line in got.lower()

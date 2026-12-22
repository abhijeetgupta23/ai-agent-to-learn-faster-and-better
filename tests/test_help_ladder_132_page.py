"""Issue #132: the course page's locked help button and help counter.

The page's own script runs in Node against the fake browser of #189 (tests/page_dom_189.js).
Replies the page reads are taken from the real server (its models and test runner faked), so
these tests assume no field beyond what the server itself sends.
"""
# ruff: noqa: F811  (tests take the imported fixtures by name)

import itertools
import json

from test_judge_gate_189 import (  # noqa: F401  (the autouse fixtures come with the import)
    _env, action, client, hdr, jev, judge, model, new_session, ok, run, runner, tutor,
)
from test_judge_gate_189_page import PASSING, SUBMIT, node, play

MS1 = "order_status_tool"
LOCKED_LABEL = "Run once to unlock help"
SAVED = json.dumps({"course_id": "support_bot", "session_id": "sid1", "milestone_id": MS1})
_n = itertools.count(1)

BUTTON = """
const button = () => {
  const b = page.byId("tutor-stuck");
  return { disabled: !!b.disabled, label: b.textContent.trim().replace("\u2019", "'") };
};
"""
LOCKED = {"disabled": True, "label": LOCKED_LABEL}
OPEN = {"disabled": False, "label": "I'm stuck"}


def view(sid):
    return ok(client().get(f"/agent/sessions/{sid}", headers=hdr()))


def stuck(sid):
    return ok(client().post(f"/agent/sessions/{sid}/tutor", headers=hdr(), json={
        "action_id": f"pg132-{next(_n)}", "milestone_id": MS1, "kind": "stuck"}))


def reopen(scenario, **server):
    return play("await page.tick();" + BUTTON + scenario,
                storage={"lf_course_session": SAVED}, **server)


@node
def test_button_is_disabled_and_says_why_until_the_first_run():
    got = play(BUTTON + """
    await page.open();
    const before = button();
    await page.click("tutor-stuck");
    const sent = page.calls.filter(c => c.url.endsWith("/tutor")).length;
    await page.click("run");
    await page.tick();
    return { before, sent, after: button() };
    """, run=PASSING)
    assert got == {"before": LOCKED, "sent": 0, "after": OPEN}


@node
def test_a_run_that_never_reached_the_runner_keeps_help_locked():
    got = play(BUTTON + 'await page.open(); await page.click("run"); return button();',
               run={}, runStatus=503)
    assert got == LOCKED


@node
def test_a_typed_question_does_not_unlock_help():
    got = play(BUTTON + """
    await page.open();
    page.type("tutor-ask", "where do I start?");
    await page.click("tutor-send");
    await page.tick();
    return button();
    """)
    assert got == LOCKED


@node
def test_the_next_milestone_starts_locked_again():
    got = play(SUBMIT + BUTTON + """
    const before = button();
    await page.click("next-milestone");
    return { before, after: button() };
    """, run=PASSING, submit={"passed": True})
    assert got == {"before": OPEN, "after": LOCKED}


@node
def test_reload_keeps_help_locked_without_a_run_and_open_after_one():
    sid = new_session()
    assert reopen("return button();", session=view(sid)) == LOCKED
    run(sid)
    assert reopen("return button();", session=view(sid)) == OPEN


@node
def test_reload_restores_the_help_counter_and_the_next_rung():
    sid = new_session()
    run(sid)
    stuck(sid)
    stuck(sid)
    got = reopen('return page.visible("help-used");', session=view(sid))
    assert "Help used: 2" in got
    assert "hint" in got.lower()


@node
def test_a_double_click_sends_one_press_and_the_counter_updates_under_the_button():
    sid = new_session()
    run(sid)
    session = view(sid)
    reply = stuck(sid)
    got = reopen("""
    const b = page.byId("tutor-stuck");
    b.click(); b.click();
    await page.tick();
    return { sent: page.calls.filter(c => c.url.endsWith("/tutor")).map(c => c.body.kind),
             help: page.visible("help-used") };
    """, session=session, tutor=reply)
    assert got["sent"] == ["stuck"]
    assert "Help used: 1" in got["help"]
    assert "point" in got["help"].lower()


def test_the_counter_sits_under_the_stuck_button():
    from test_visual_accessibility import HTML

    assert 'id="help-used"' in HTML
    assert HTML.index('id="tutor-stuck"') < HTML.index('id="help-used"') < HTML.index('id="tutor-ask"')

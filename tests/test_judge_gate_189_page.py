"""Issue #189, criterion 8: the course page. The page's own script runs in Node against a
fake browser (tests/page_dom_189.js) with a fake server; no network, no model calls."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import src.server.app as app_mod

from test_visual_accessibility import HTML, _Parser

MS1, MS2 = "order_status_tool", "refund_tool"
DOM = Path(__file__).with_name("page_dom_189.js")
node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

PASSING = {"result": {"failures": []}, "tests_passed": 5, "tests_total": 5, "run_count": 1}
FAILING = {"result": {"failures": [{"test": "t.py::test_a", "message": "boom"}]},
           "tests_passed": 4, "tests_total": 5, "run_count": 1}
TIMEOUT = {"result": {"failures": []}, "tests_passed": 0, "tests_total": None, "run_count": 1}


def _tree(el):
    return {"tag": el.tag, "attrs": el.attrs, "text": el.text if el.tag not in ("script", "style") else "",
            "children": [_tree(c) for c in el.children if c.tag not in ("script", "style")]}


def play(scenario, **server):
    parser = _Parser()
    parser.feed(HTML)
    server.setdefault("view", app_mod._course("support_bot").public_view())
    server.setdefault("tutor", {"feedback": "", "action": "ask", "rung": 1, "text": "ok",
                                "cost": {}, "effects": ["offer_review"]})  # #201
    script = "\n".join(re.findall(r"<script>(.*?)</script>", HTML, flags=re.S))
    payload = {"tree": _tree(parser.root), "script": script, "server": server, "scenario": scenario}
    done = subprocess.run(["node", str(DOM)], input=json.dumps(payload), capture_output=True,
                          text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


SUBMIT = """
await page.open();
await page.click("run");
page.type("submit-why", "because a lookup is clear");
await page.click("submit-milestone");
"""


def test_page_has_the_submit_button_and_the_labelled_why_box():
    assert re.search(r'<button[^>]*id="submit-milestone"[^>]*>\s*Submit for review', HTML)
    assert re.search(r'<(textarea|input)[^>]*id="submit-why"', HTML)
    assert "Why did you build it this way?" in HTML


@node
def test_submit_is_offered_by_the_tutor_and_only_when_every_test_passes():
    scenario = """
    await page.open();
    const before = page.shown("submit-milestone");
    await page.click("run");
    return { before, button: page.shown("submit-milestone"), why: page.shown("submit-why"),
             next: page.shown("next-milestone") };
    """
    got = play(scenario, run=PASSING)
    assert got == {"before": False, "button": True, "why": True, "next": False}
    quiet = {"feedback": "", "action": "ask", "rung": 1, "text": "ok", "cost": {}, "effects": []}
    got = play(scenario, run=PASSING, tutor=quiet)  # #201: passing tests alone offer nothing
    assert got["button"] is False and got["why"] is False
    for run in (FAILING, TIMEOUT):
        got = play(scenario, run=run)
        assert got["button"] is False and got["next"] is False


@node
def test_a_pass_reply_shows_next_milestone_and_sends_the_explanation():
    got = play(SUBMIT + """
    const next = page.shown("next-milestone");
    const sent = page.calls.filter(c => c.url.endsWith("/submit"));
    await page.click("next-milestone");
    return { next, sent, title: page.title() };
    """, run=PASSING, submit={"passed": True})
    assert got["next"] is True
    assert len(got["sent"]) == 1
    call = got["sent"][0]
    assert call["method"] == "POST" and call["url"] == "/agent/sessions/sid1/submit"
    assert call["body"]["milestone_id"] == MS1
    assert call["body"]["explanation"] == "because a lookup is clear"
    assert call["body"]["action_id"]
    assert got["title"] == app_mod._course("support_bot").public_view()["milestones"][1]["title"]


@node
def test_a_fail_reply_shows_the_tutor_turn_and_keeps_next_hidden():
    turn = {"feedback": "", "action": "ask", "rung": 1, "text": "FAIL_TURN_TEXT"}
    got = play(SUBMIT + 'return { next: page.shown("next-milestone"), panel: page.panel() };',
               run=PASSING, submit={"passed": False, "reason": "It doesn't meet the bar yet.", "turn": turn})
    assert got["next"] is False
    assert "FAIL_TURN_TEXT" in got["panel"]


@node
@pytest.mark.parametrize("passed, shown", [([MS1], True), ([], False)])
def test_reload_restores_the_passed_milestones(passed, shown):
    saved = json.dumps({"course_id": "support_bot", "session_id": "sid1", "milestone_id": MS1})
    got = play('await page.tick(); return { next: page.shown("next-milestone"), title: page.title() };',
               storage={"lf_course_session": saved},
               session={"kind": "course", "course_id": "support_bot", "milestone_id": MS1,
                        "last_result": None, "tutor_turns": {}, "passed_milestones": passed})
    assert got["title"]  # the course did reopen
    assert got["next"] is shown


@node
def test_passing_the_last_milestone_says_course_complete_and_offers_no_next():
    saved = json.dumps({"course_id": "support_bot", "session_id": "sid1", "milestone_id": MS2})
    got = play("""
    await page.tick();
    await page.click("run");
    page.type("submit-why", "because");
    await page.click("submit-milestone");
    return { next: page.shown("next-milestone"), panel: page.panel() };
    """, storage={"lf_course_session": saved}, run=PASSING, submit={"passed": True},
               session={"kind": "course", "course_id": "support_bot", "milestone_id": MS2,
                        "last_result": None, "tutor_turns": {}, "passed_milestones": [MS1]})
    assert got["next"] is False
    assert "Course complete. Nice work." in got["panel"]

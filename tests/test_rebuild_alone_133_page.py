"""Issue #133: the course page in rebuild mode. The page's own script runs in Node against the
fake browser of #189 (tests/page_dom_189.js) with a fake server; no network, no model calls."""

import json

import src.server.app as app_mod

from test_judge_gate_189_page import PASSING, SUBMIT, node, play

MS1, MS2 = "order_status_tool", "refund_tool"
STARTER = app_mod._course("support_bot").public_view()["milestones"][0]["starter_code"]
CODE_KEY = f"lf_course_code_support_bot_{MS1}"
HELPED = "HELPED_SOLUTION = 1"
SAVED = json.dumps({"course_id": "support_bot", "session_id": "sid1", "milestone_id": MS1})
TURN = {"role": "tutor", "action": "help", "rung": 3, "text": "OLD_HINT_TEXT", "feedback": ""}


def session(active=False, built=(), passed=(MS1,)):
    return {"kind": "course", "course_id": "support_bot", "milestone_id": MS1, "last_result": None,
            "tutor_turns": {MS1: [TURN]}, "passed_milestones": list(passed),
            "rebuild": {MS1: {"active": True}} if active else {}, "built_alone": list(built)}


def reopen(scenario, storage=None, **server):
    server.setdefault("session", session())
    return play("await page.tick();" + scenario,
                storage={"lf_course_session": SAVED, **(storage or {})}, **server)


def rebuild_run(built_alone, copied, **extra):
    return {**PASSING, **extra, "rebuild": {"built_alone": built_alone, "copied": copied}}


START = 'await page.click("rebuild-start");'
STATE = """
return {
  code: page.byId("code").value,
  bar: page.visible("rebuild-bar"),
  leave: page.shown("rebuild-leave"),
  start: page.shown("rebuild-start"),
  side: ["tutor-turns", "tutor-stuck", "tutor-ask", "tutor-send"].filter(id => page.shown(id)),
  prev: page.shown("prev-code"),
  work: page.visible("work"),
  built: page.visible("built-alone"),
};
"""


def assert_locked(got):
    assert "Rebuild alone" in got["bar"] and got["leave"] is True and got["start"] is False
    assert got["side"] == [] and got["prev"] is False
    assert "Hints locked" in got["work"] and "OLD_HINT_TEXT" not in got["work"]


@node
def test_rebuild_button_appears_only_after_a_judge_pass():
    got = play("""
    await page.open();
    const before = page.shown("rebuild-start");
    await page.click("run");
    const tested = page.shown("rebuild-start");
    page.type("submit-why", "because");
    await page.click("submit-milestone");
    return { before, tested, after: page.shown("rebuild-start"), label: page.visible("rebuild-start") };
    """, run=PASSING, submit={"passed": True})
    assert got == {"before": False, "tested": False, "after": True, "label": "Rebuild it alone"}


@node
def test_a_failed_review_offers_no_rebuild_but_a_pass_does():
    scenario = SUBMIT + 'return page.shown("rebuild-start");'
    assert play(scenario, run=PASSING, submit={"passed": False, "reason": "Not yet."}) is False
    assert play(scenario, run=PASSING, submit={"passed": True}) is True


@node
def test_rebuild_mode_resets_the_editor_to_the_starter_and_shows_hints_locked():
    got = reopen("""
    const before = page.byId("code").value;
    """ + START + """
    const sent = page.calls.filter(c => c.url.endsWith("/rebuild"));
    """ + STATE.replace("return {", "return { before, sent,"), storage={CODE_KEY: HELPED})
    assert got["before"] == HELPED
    assert [(c["method"], c["url"], c["body"]) for c in got["sent"]] == [
        ("POST", "/agent/sessions/sid1/rebuild", {"milestone_id": MS1, "action": "start"})]
    assert got["code"] == STARTER
    assert_locked(got)


@node
def test_a_run_in_rebuild_mode_does_not_ask_the_tutor():
    got = reopen(START + """
    await page.click("run");
    await page.tick();
    return { tutor: page.calls.filter(c => c.url.endsWith("/tutor")).length,
             runs: page.calls.filter(c => c.url.endsWith("/action")).length,
             work: page.visible("work") };
    """, run=rebuild_run(False, False, tests_passed=4, result={"failures": [
        {"test": "t.py::test_a", "message": "boom"}]}))
    assert got["runs"] == 1 and got["tutor"] == 0
    assert "Hints locked" in got["work"]
    assert "Built alone" not in got["work"] and "Write it your own way" not in got["work"]


@node
def test_a_clean_passing_rebuild_shows_built_alone():
    got = reopen(START + """
    const before = page.shown("built-alone");
    await page.click("run");
    return { before, after: page.visible("built-alone"), work: page.visible("work") };
    """, run=rebuild_run(True, False))
    assert got["before"] is False
    assert "Built alone" in got["after"]
    assert "Write it your own way" not in got["work"]


@node
def test_copied_text_tells_the_learner_to_write_it_their_own_way():
    got = reopen(START + """
    await page.click("run");
    return { built: page.shown("built-alone"), work: page.visible("work") };
    """, run=rebuild_run(False, True))
    assert got["built"] is False
    assert "Write it your own way" in got["work"]


@node
def test_leaving_rebuild_brings_the_tutor_back():
    got = reopen(START + """
    await page.click("rebuild-leave");
    const last = page.calls.filter(c => c.url.endsWith("/rebuild")).slice(-1)[0].body;
    """ + STATE.replace("return {", "return { last,"))
    assert got["last"] == {"milestone_id": MS1, "action": "leave"}
    assert got["bar"] == "" and got["start"] is True
    assert got["side"] == ["tutor-turns", "tutor-stuck", "tutor-ask", "tutor-send"]
    assert "Hints locked" not in got["work"] and "OLD_HINT_TEXT" in got["work"]


@node
def test_reload_restores_rebuild_mode_without_the_helped_code():
    first = reopen(START + "return page.storage();", storage={CODE_KEY: HELPED})
    got = reopen(STATE, storage=first, session=session(active=True))
    assert_locked(got)
    assert got["code"] == STARTER
    assert got["built"] == ""


@node
def test_reload_restores_built_alone():
    got = reopen(STATE, session=session(active=True, built=[MS1]))
    assert_locked(got)
    assert "Built alone" in got["built"]

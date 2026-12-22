"""Issue #134: the Dispute button on the course page.

The page's own script runs in Node against the fake browser of #189 (tests/page_dom_189.js),
with a fake server; no network, no model calls.
"""

import json

import pytest

from test_judge_gate_189_page import node, play

MS1 = "order_status_tool"
SAVED = json.dumps({"course_id": "support_bot", "session_id": "sid1", "milestone_id": MS1})
RIGHT = "You're right: the tutor was wrong"
STANDS = "The tutor's point stands"

HELPERS = """
const seen = el => el.hidden || el.style.display === "none" ? ""
  : el.tagName === "#TEXT" ? el.data : el.kids.map(seen).join("");
const shownEl = el => { for (let n = el; n; n = n.parentNode) if (n.hidden || n.style.display === "none") return false; return true; };
const turns = () => document.getElementById("tutor-turns").children;
const words = el => seen(el).replace(/\\u2019/g, "'");
const buttons = (el, label) => el.querySelectorAll("button")
  .filter(b => shownEl(b) && b.textContent.trim().startsWith(label));
const noteBox = el => el.querySelectorAll("input, textarea").filter(shownEl)[0];
const press = async (el, label) => {
  const b = buttons(el, label)[0];
  if (!b) throw new Error("no " + label + " button");
  b.click(); await page.tick();
};
const posts = () => page.calls.filter(c => c.url.endsWith("/dispute"));
"""


def session(**extra):
    said = [{"id": "turn-a", "role": "tutor", "action": "ask", "rung": 1, "feedback": "", "text": "CLAIM_A"},
            {"id": "turn-l", "role": "learner", "text": "why?"},
            {"id": "turn-b", "role": "tutor", "action": "ask", "rung": 1, "feedback": "", "text": "CLAIM_B"}]
    return {"kind": "course", "course_id": "support_bot", "milestone_id": MS1, "last_result": None,
            "tutor_turns": {MS1: said}, "passed_milestones": [], **extra}


def reopen(scenario, **server):
    server.setdefault("session", session())
    return play("await page.tick();" + HELPERS + scenario,
                storage={"lf_course_session": SAVED}, **server)


def answer(status, reason):
    return {"dispute": {"turn_id": "turn-b", "status": status, "reason": reason}}


@node
def test_each_tutor_turn_has_a_dispute_button_and_learner_lines_do_not():
    got = reopen('return turns().map(li => buttons(li, "Dispute").length);')
    assert got == [1, 0, 1]


@node
def test_a_reply_that_just_arrived_has_a_dispute_button_too():
    got = play(HELPERS + """
    await page.open();
    page.type("tutor-ask", "where do I start?");
    await page.click("tutor-send");
    await page.tick();
    return turns().map(li => buttons(li, "Dispute").length);
    """, tutor={"id": "turn-live", "feedback": "", "action": "ask", "rung": 1, "text": "ok",
                "cost": {}, "effects": []})
    assert got == [0, 1]


@node
def test_send_posts_the_turn_and_the_note_and_says_checking_meanwhile():
    got = reopen("""
    const li = turns()[2];
    await press(li, "Dispute");
    const box = noteBox(li);
    const before = posts().length;
    box.value = "line two uses it";
    const send = buttons(li, "Send")[0];
    send.click(); send.click();
    await page.tick();
    const during = words(li);
    await page.release();
    return { tag: box.tagName, before, during, sent: posts(), after: words(li) };
    """, dispute=answer("upheld", "order_id is used"), dispute_hold=True)
    assert got["tag"] == "INPUT"  # one line
    assert got["before"] == 0  # opening the box sends nothing
    assert "Checking\u2026" in got["during"]
    (call,) = got["sent"]  # a double click is one dispute
    assert call["method"] == "POST" and call["url"] == "/agent/sessions/sid1/dispute"
    assert call["body"] == {"milestone_id": MS1, "turn_id": "turn-b", "note": "line two uses it"}
    assert "Checking" not in got["after"]


DISPUTE_B = """
const li = turns()[2];
await press(li, "Dispute");
await press(li, "Send");
return { mine: words(turns()[2]), other: words(turns()[0]) };
"""


@node
@pytest.mark.parametrize("status, headline", [("upheld", RIGHT), ("stands", STANDS)])
def test_the_outcome_and_the_reason_show_on_the_disputed_turn(status, headline):
    got = reopen(DISPUTE_B, dispute=answer(status, "REASON_134"))
    assert headline in got["mine"] and "REASON_134" in got["mine"]
    assert (RIGHT in got["mine"]) == (status == "upheld")
    assert headline not in got["other"] and "REASON_134" not in got["other"]


@node
def test_an_open_dispute_says_it_could_not_be_checked_yet():
    got = reopen(DISPUTE_B, dispute=answer("open", "It couldn't be checked yet."))
    assert "be checked yet" in got["mine"]
    assert RIGHT not in got["mine"] and STANDS not in got["mine"]


@node
def test_a_dispute_with_no_run_asks_the_learner_to_run_first():
    got = reopen("""
    const li = turns()[2];
    await press(li, "Dispute");
    await press(li, "Send");
    return words(document.querySelector(".work-side"));
    """, dispute={"detail": "run your code first"}, dispute_status=409)
    assert "run your code first" in got.lower()
    assert "Checking" not in got


@node
def test_dispute_is_hidden_while_rebuilding_alone():
    got = reopen("""
    const count = () => buttons(document.querySelector(".work-side"), "Dispute").length;
    const before = count();
    await page.click("rebuild-start");
    return { before, during: count() };
    """, session=session(passed_milestones=[MS1]))
    assert got == {"before": 2, "during": 0}

"""Issue #135: the check-in card and screen on the home page.

The page's own script runs in Node against the fake browser of #189 (tests/page_dom_189.js),
with a fake server; no network, no model calls.
"""

import json
import re

import src.server.app as app_mod

from test_judge_gate_189_page import node, play

PIECE, TITLE = "refund_tool", app_mod._course("support_bot").public_view()["milestones"][1]["title"]
FIRST_TITLE = app_mod._course("support_bot").public_view()["milestones"][0]["title"]
QUESTION = "QUESTION_135: what should a refund tool check first?"

HELPERS = """
await page.tick(); await page.tick();
const shownEl = el => { for (let n = el; n; n = n.parentNode) if (n.hidden || (n.style && n.style.display === "none")) return false; return true; };
const all = sel => document.body.querySelectorAll(sel).filter(shownEl);
const clickable = () => all("button").concat(all("a"));
const words = () => page.visible();
const both = el => el.textContent.includes("Check-in due") && el.textContent.includes(TITLE);
const cards = () => document.body.all().filter(e => shownEl(e) && both(e) && !e.children.some(both));
const openCard = async () => {
  const card = cards()[0];
  if (!card) throw new Error("no Check-in due card");
  const b = card.tagName === "BUTTON" || card.tagName === "A" ? card
    : card.querySelector("button") || card.querySelector("a") || card.closest("button");
  (b || card).click();
  await page.tick(); await page.tick();
};
const boxes = () => all("textarea").concat(all("input").filter(i => i.getAttribute("type") !== "hidden"));
const submitButton = () => all("button").find(b => b.textContent.trim().startsWith("Submit"));
const send = async text => {
  boxes()[0].value = text;
  boxes()[0].dispatchEvent(page.event("input"));
  submitButton().click();
  await page.tick(); await page.tick();
};
const posted = end => page.calls.filter(c => c.method === "POST" && c.url.endsWith(end));
"""


def home(scenario, due=True, **server):
    checkins = [{"piece_id": PIECE, "concept_ids": ["tool_routing"],
                 "due_at": "2026-01-01T00:00:00+00:00"}] if due else []
    server.setdefault("checkins", {"checkins": checkins})
    server.setdefault("checkin_question", {"question": QUESTION})
    server.setdefault("courses", [{"id": "support_bot", "title": "Build a support bot's tools"}])
    server.setdefault("session", {"kind": "course", "course_id": "support_bot",
                                  "milestone_id": PIECE, "last_result": None, "tutor_turns": {},
                                  "passed_milestones": ["order_status_tool", PIECE]})
    head = f"const TITLE = {json.dumps(TITLE)};"
    return play(head + HELPERS + scenario, storage={"lf_learner_id": "learner-135"}, **server)


@node
def test_the_home_page_shows_a_check_in_due_card_only_for_a_due_piece():
    scenario = """
    return { cards: cards().length, text: words(),
             asked: page.calls.filter(c => c.url.includes("/agent/checkins")).map(c => c.url) };
    """
    got = home(scenario)
    assert got["cards"] == 1
    assert got["asked"] == ["/agent/checkins?user_id=learner-135"]  # read on load, no model route
    none = home(scenario, due=False)
    assert none["asked"] == ["/agent/checkins?user_id=learner-135"]
    assert "Check-in due" not in none["text"]


@node
def test_the_check_in_screen_has_one_answer_box_submit_and_no_help_buttons():
    got = home("""
    await openCard();
    return { text: words(), boxes: boxes().length, submit: !!submitButton(),
             labels: clickable().map(b => b.textContent.trim()),
             tutor: [page.shown("tutor-stuck"), page.shown("tutor-form")],
             sent: posted("/question") };
    """)
    assert QUESTION in got["text"]
    assert got["boxes"] == 1 and got["submit"] is True
    helpish = re.compile(r"stuck|hint|dispute|tutor|^help|^explain|^example|^ask", re.I)
    assert [x for x in got["labels"] if helpish.search(x)] == []
    assert got["tutor"] == [False, False]
    (call,) = got["sent"]
    assert call["url"] == f"/agent/checkins/{PIECE}/question"
    assert call["body"] == {"user_id": "learner-135"}


@node
def test_a_pass_shows_learned_and_the_reason():
    got = home("""
    await openCard();
    const before = words();
    await send("check the order first");
    return { before, after: words(), sent: posted("/answer"),
             tutor: page.calls.filter(c => c.url.includes("/tutor")).length };
    """, checkin_answer={"passed": True, "reason": "REASON_135"})
    assert "REASON_135" not in got["before"]
    assert "Learned" in got["after"] and "REASON_135" in got["after"]
    assert "Not yet" not in got["after"]
    (call,) = got["sent"]
    assert call["url"] == f"/agent/checkins/{PIECE}/answer"
    assert call["body"] == {"user_id": "learner-135", "answer": "check the order first"}
    assert got["tutor"] == 0


@node
def test_a_miss_shows_not_yet_with_a_button_back_to_that_piece():
    got = home("""
    await openCard();
    const old = new Set(clickable());
    await send("no idea");
    const text = words();
    let back = clickable().filter(b => !old.has(b));
    if (!back.length) back = clickable().filter(b => /back|go over|practi|open/i.test(b.textContent));
    if (!back.length) throw new Error("no button back to the piece");
    back[0].click();
    await page.tick(); await page.tick(); await page.tick();
    return { text, work: page.shown("work"), title: page.title() };
    """, checkin_answer={"passed": False, "reason": "REASON_135", "back_to": PIECE})
    assert "Not yet" in got["text"] and "REASON_135" in got["text"]
    assert got["work"] is True
    assert got["title"] == TITLE != FIRST_TITLE


@node
def test_an_unavailable_grader_shows_no_result_and_keeps_the_answer():
    got = home("""
    await openCard();
    await send("my answer 135");
    return { text: words(), box: boxes().map(b => b.value), submit: !!submitButton() };
    """, checkin_answer={"detail": "The grader is busy. Try again in a minute."},
               checkin_answer_status=503)
    assert "Learned" not in got["text"] and "Not yet" not in got["text"]
    assert got["box"] == ["my answer 135"] and got["submit"] is True

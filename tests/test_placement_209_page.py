"""Issue #209: the course screen asks "3 quick questions before you start".

The page's own script runs in Node against the fake browser of #189 (tests/page_dom_189.js),
with a fake server; no network, no model calls.
"""

import src.server.app as app_mod

from test_judge_gate_189_page import node, play

HEADING = "3 quick questions before you start"
FIRST_TITLE = app_mod._course("support_bot").public_view()["milestones"][0]["title"]
QUESTIONS = [{"id": f"q{i}", "text": f"QUESTION_209_{i}: what would you do here?",
              "concept_ids": ["tool_definition"]} for i in (1, 2, 3)]
ASKING = {"done": False, "questions": QUESTIONS}
PLACED = {"placements": {"tool_definition": "new"}}

HELPERS = """
const settle = async () => { for (let i = 0; i < 4; i++) await page.tick(); };
const shownEl = el => { for (let n = el; n; n = n.parentNode) if (n.hidden || (n.style && n.style.display === "none")) return false; return true; };
const buttons = root => root.querySelectorAll("button").filter(shownEl);
const named = (root, re) => buttons(root).find(b => re.test(b.textContent.trim()));
// the smallest part of the screen holding every question and the Skip button
const panel = () => document.body.all().filter(e => shownEl(e)
  && [1, 2, 3].every(i => e.textContent.includes("QUESTION_209_" + i)) && named(e, /^Skip/)).pop();
const boxes = () => { const p = panel(); return p ? p.querySelectorAll("textarea")
  .concat(p.querySelectorAll("input").filter(i => i.getAttribute("type") !== "hidden")).filter(shownEl) : []; };
const posted = end => page.calls.filter(c => c.method === "POST" && c.url.endsWith(end));
const screen = () => ({ text: page.visible(), run: page.shown("run"), title: page.title(),
  asking: page.visible().includes("QUESTION_209_") });
await settle();
await openCourse("support_bot");
await settle();
"""


def course(scenario, **server):
    server.setdefault("placement_questions", ASKING)
    server.setdefault("placement_answers", PLACED)
    return play(HELPERS + scenario, storage={"lf_learner_id": "learner-209"}, **server)


@node
def test_a_new_course_shows_the_questions_with_a_box_each_submit_and_skip():
    got = course("""
    return { ...screen(), boxes: boxes().length, submit: !!(panel() && named(panel(), /^Submit/)),
             skip: !!panel(), asked: posted("/placement/questions") };
    """)
    assert HEADING in got["text"]
    assert got["boxes"] == 3 and got["submit"] is True and got["skip"] is True
    assert got["run"] is False  # milestone 1 has not started
    (call,) = got["asked"]
    assert call["url"] == "/courses/support_bot/placement/questions"
    assert call["body"] == {"user_id": "learner-209"}


@node
def test_submit_sends_each_answer_and_opens_milestone_one():
    got = course("""
    boxes().forEach((b, i) => { b.value = "answer " + (i + 1); b.dispatchEvent(page.event("input")); });
    named(panel(), /^Submit/).click();
    await settle();
    return { ...screen(), sent: posted("/placement/answers") };
    """)
    (call,) = got["sent"]
    assert call["url"] == "/courses/support_bot/placement/answers"
    assert call["body"]["user_id"] == "learner-209"
    assert call["body"]["answers"] == {"q1": "answer 1", "q2": "answer 2", "q3": "answer 3"}
    assert not call["body"].get("skip")
    assert got["asking"] is False and got["run"] is True and got["title"] == FIRST_TITLE


@node
def test_skip_sends_skip_and_opens_milestone_one():
    got = course("""
    named(panel(), /^Skip/).click();
    await settle();
    return { ...screen(), sent: posted("/placement/answers") };
    """)
    (call,) = got["sent"]
    assert call["body"]["skip"] is True and call["body"]["user_id"] == "learner-209"
    assert got["asking"] is False and got["run"] is True and got["title"] == FIRST_TITLE


@node
def test_an_already_placed_learner_goes_straight_to_milestone_one():
    got = course('return { ...screen(), asked: posted("/placement/questions").length };',
                 placement_questions={"done": True, "questions": []})
    assert got["asked"] == 1
    assert HEADING not in got["text"]
    assert got["run"] is True and got["title"] == FIRST_TITLE


@node
def test_an_unavailable_grader_shows_a_plain_line_and_opens_milestone_one():
    placed = course("return screen();", placement_questions={"done": True, "questions": []})
    got = course('return { ...screen(), asked: posted("/placement/questions").length };',
                 placement_questions={"detail": "The grader is busy."},
                 placement_questions_status=503)
    assert got["asked"] == 1
    assert got["run"] is True and got["title"] == FIRST_TITLE
    assert HEADING not in got["text"]
    assert len(got["text"]) > len(placed["text"])  # something says what happened
    assert "503" not in got["text"]


@node
def test_a_grader_that_fails_on_the_answers_still_opens_milestone_one():
    got = course("""
    boxes().forEach(b => { b.value = "an answer"; b.dispatchEvent(page.event("input")); });
    named(panel(), /^Submit/).click();
    await settle();
    return screen();
    """, placement_answers={"detail": "The grader is busy."}, placement_answers_status=503)
    assert got["asking"] is False
    assert got["run"] is True and got["title"] == FIRST_TITLE

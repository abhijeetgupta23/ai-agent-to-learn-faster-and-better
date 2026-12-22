"""Issue #201, "Follow-ups (from the step answers)": the check question, the saved offers and the
safe hint. Offline, with the fakes of test_teacher_tools_201.py.
"""

# ruff: noqa: F811  (tests take imported fixtures as arguments)
import json

import pytest

from test_course_tutor_186 import MS1, MS2, hdr, ok, run, saved, tutor
from test_judge_gate_189_page import node, play as play_page
from test_lesson_check_192 import lessons, named, seed, state  # noqa: F401  (`lessons` is a fixture)
from test_teacher_tools_201 import (  # noqa: F401  (`_env`, `jev`, `model` are fixtures)
    _env, app_mod, calls, client, jev, lesson_sess, lesson_tools, lesson_turn, model, play,
    session, tool_gate_log, turn,
)

QUESTION = "Why should you give something before asking?"


def words(n):
    return " ".join(["why"] * (n - 1) + ["this?"])


def ask(question):
    return calls(("ask_check_question", {"question": question}))


def shown_text(evs):
    return named(evs, "teacher_turn")[-1]["text"]


def try_question(question, **check_state):
    """One ask_check_question call on a lesson with criteria; returns (result, tools, sess)."""
    sess = lesson_sess()
    sess["state"].update(check_state)
    tools = lesson_tools(sess)
    _, m = play(sess, tools, ask(question), turn())
    [result] = m.results("ask_check_question")
    return result, tools, sess


# ---- the learner always sees the question that is judged ----

@pytest.mark.parametrize("reply", ["Quick check before we go on.", "Why give first?"],
                         ids=["no-question", "a-different-question"])
def test_a_reply_without_the_question_gets_it_on_a_new_line(lessons, model, reply):
    seed()
    evs = lesson_turn(model, ask(QUESTION), turn(text=reply))
    assert shown_text(evs) == f"{reply}\n{QUESTION}"
    assert state()["check_question"] == QUESTION


def test_a_reply_that_already_asks_the_question_is_left_alone(lessons, model):
    seed()
    text = f"Quick check. {QUESTION} Take your time."
    evs = lesson_turn(model, ask(QUESTION), turn(text=text))
    assert shown_text(evs) == text


# ---- ask_check_question refusals ----

def test_ask_check_question_is_refused_while_a_check_is_pending():
    result, tools, sess = try_question("A second question?", check_pending=True,
                                       check_question=QUESTION)
    assert result.startswith("refused: ") and tools.effects == []
    assert sess["state"]["check_question"] == QUESTION
    assert tool_gate_log(sess)


@pytest.mark.parametrize("question", ["", "   \n\t "], ids=["empty", "blank"])
def test_ask_check_question_is_refused_when_the_question_is_empty(question):
    result, tools, sess = try_question(question)
    assert result.startswith("refused: ") and tools.effects == []
    assert tool_gate_log(sess)


def test_the_check_question_cap_is_40_words():
    from src.agent import tools as tools_mod

    assert tools_mod.CHECK_QUESTION_MAX_WORDS == 40


def test_a_question_of_40_words_is_allowed():
    result, tools, sess = try_question(words(40))
    assert not result.startswith("refused")
    assert tools.effects == ["ask_check_question"] and tool_gate_log(sess) == []


@pytest.mark.parametrize("question", [words(41), words(41).replace(" ", "\n"), words(200)],
                         ids=["41", "41-on-many-lines", "200"])
def test_a_question_over_40_words_is_refused(question):
    result, tools, sess = try_question(question)
    assert result.startswith("refused: ") and tools.effects == []
    assert tool_gate_log(sess)


def test_a_too_long_question_is_neither_saved_nor_shown(lessons, model):
    seed()
    long = words(41)
    evs = lesson_turn(model, ask(long), turn(text="Let me put that shorter."))
    assert shown_text(evs) == "Let me put that shorter."
    assert not state().get("check_pending") and not state().get("check_question")
    assert all(not d["effects"] for d in named(evs, "effects"))


def test_after_a_too_long_question_the_model_can_ask_a_shorter_one(lessons, model):
    seed()
    lesson_turn(model, ask(words(41)), ask(QUESTION), turn(text=QUESTION))
    assert state()["check_pending"] is True and state()["check_question"] == QUESTION


# ---- the allowed offers are saved per milestone ----

def offer(model, sid, tool="offer_review", ms=MS1, kind="run"):
    model.replies = [calls(tool), turn()]
    return ok(tutor(sid, kind, ms=ms, text="what now?" if kind == "message" else None))


def reopened(sid):
    r = client().get(f"/agent/sessions/{sid}", headers=hdr())
    assert r.status_code == 200, r.text
    return r.json()


def pass_first_milestone(sid):
    sess = saved(sid)
    sess["passed_milestones"] = [MS1]
    app_mod.STORE[sid] = sess


def test_an_allowed_offer_is_saved_and_returned_when_the_session_is_reopened(model):
    sid = session("PASS = 1")
    assert reopened(sid)["tutor_offers"] == {}
    offer(model, sid)
    assert saved(sid)["tutor_offers"] == {MS1: ["offer_review"]}
    assert reopened(sid)["tutor_offers"] == {MS1: ["offer_review"]}


def test_a_refused_offer_is_not_saved(model):
    sid = session("x = 1")
    offer(model, sid)
    assert reopened(sid)["tutor_offers"] == {}


def test_a_later_turn_neither_drops_nor_repeats_a_saved_offer(model):
    sid = session("PASS = 1")
    offer(model, sid)
    offer(model, sid, kind="message")
    model.replies = [turn()]
    ok(tutor(sid, "message", text="ok"))
    assert reopened(sid)["tutor_offers"] == {MS1: ["offer_review"]}


def test_offers_are_kept_apart_for_each_milestone(model):
    sid = session("PASS = 1")
    offer(model, sid)
    pass_first_milestone(sid)
    offer(model, sid, tool="open_next_milestone", kind="message")
    run(sid, code="PASS = 1", ms=MS2)
    offer(model, sid, ms=MS2)
    assert reopened(sid)["tutor_offers"] == {
        MS1: ["offer_review", "open_next_milestone"], MS2: ["offer_review"]}


# ---- on reload the page applies the saved offers together with the latest Run ----

def reload_page(sid):
    """Reopen the page on what the server really returns for this session."""
    stored = json.dumps({"course_id": "support_bot", "session_id": "sid1", "milestone_id": MS1})
    return play_page(
        "await page.tick();"
        'return { submit: page.shown("submit-milestone"), next: page.shown("next-milestone") };',
        storage={"lf_course_session": stored}, session=reopened(sid))


@node
def test_reload_shows_submit_again_after_an_offer(model):
    sid = session("PASS = 1")
    offer(model, sid)
    assert reload_page(sid) == {"submit": True, "next": False}


@node
def test_reload_of_a_passing_run_without_an_offer_shows_no_submit():
    assert reload_page(session("PASS = 1"))["submit"] is False


@node
def test_reload_hides_submit_when_the_latest_run_no_longer_passes(model):
    sid = session("PASS = 1")
    offer(model, sid)
    run(sid, code="x = 1", ms=MS1)
    assert reload_page(sid)["submit"] is False


# ---- a SAFE_HINT turn counts as a fallback ----

LEAK = turn("help", 2, "return ORDERS[x]")


def test_a_safe_hint_turn_is_marked_as_a_fallback(model, jev):
    from src.agent.teacher import SAFE_HINT

    sid = session("x = 1")
    jev.leak = [0.9, 0.9]
    model.replies = [LEAK, LEAK]
    body = ok(tutor(sid, "stuck"))
    assert body["text"] == SAFE_HINT and body["fallback"] is True


@pytest.mark.parametrize("scores,replies", [
    ([], [turn()]), ([0.9, 0.0], [LEAK, turn(text="What did you expect?")])],
    ids=["clean", "leak-then-clean"])
def test_a_turn_the_model_wrote_is_not_a_fallback(model, jev, scores, replies):
    sid = session("x = 1")
    jev.leak = list(scores)
    model.replies = list(replies)
    assert ok(tutor(sid, "stuck"))["fallback"] is False

"""Issue #288: the panel knows about games, the robot tutor, spent credit and spend per day."""
# ruff: noqa: F811  (fixtures imported from the #198 and #235 tests are named again as arguments)

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import anthropic
import httpx
import openai
import pytest
from anthropic.types import TextBlock, ToolUseBlock
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src import llm
from src.agent import autonomous, lab_tutor, lesson_game
from src.harness import cost, timing
from src.harness import events as real_events
from src.harness import tracing as tracing_module
from src.harness.retry import ExternalCallError, out_of_credit
from src.schemas import LabTurn, ReadingArtifact
from src.server import alerts, guards, ops_check, run_tokens

from test_admin_panel_198 import (  # noqa: F401  (the imported fixtures apply here too)
    ROOT, _admin_env, _env, _no_tracing_env, admin, client, detail, events, get, hdr, jev, listed, log,
    made_span, mod, model, new_session, ok_span, panel, parts, start_stream, store, tracing, tutor, _fake_lesson_models,
)
from test_traces_197 import GRAPH, _Stream
from test_discord_alert_235 import sent  # noqa: F401
from test_admin_panel_198_page import api, node, overview, play, served

SPENT = "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing."


def refused(kind, status, host, text=SPENT):
    response = httpx.Response(status, request=httpx.Request("POST", f"https://{host}/v1/messages"))
    return kind(text, response=response, body={"error": {"message": text}})


def empty_claude():
    return ExternalCallError("llm:x", 1, False, refused(anthropic.BadRequestError, 400, "api.anthropic.com"))


def ask_robot(monkeypatch, answer):
    def reply(req):
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(lab_tutor, "answer", reply)
    return client().post("/lab/tutor", headers=hdr(), json=ROBOT)


ROBOT = {"kind": "ask", "room": "pay", "floor": ["S.....", "..#...", ".~#..D", "......"], "rules": {"door": 10, "dust": 3},
         "text": "what if the floor was wet?"}


# ---- the robot tutor ------------------------------------------------------------

def test_a_question_to_the_robot_tutor_is_listed(admin, monkeypatch):
    r = ask_robot(monkeypatch, LabTurn.model_construct(say="Try it."))
    assert r.status_code == 200, r.text
    assert listed(admin)[0]["action"] == "Asked the robot tutor"
    assert listed(admin)[0]["trace_id"] == r.headers["x-trace-id"]


def test_a_robot_tutor_that_fails_is_the_teachers_failure_not_the_pages(admin, monkeypatch):
    r = ask_robot(monkeypatch, ExternalCallError("llm:lab_tutor", 3, True, TimeoutError("slow")))
    assert r.status_code == 502
    assert admin("/admin/api/overview")["headline"] == "The tutor is failing at the teacher"
    assert [s["part"] for s in detail(admin, r)["steps"] if s["name"] == "request"] == ["teacher"]


# ---- lessons without a game --------------------------------------------------------

def lesson(monkeypatch, game, *, broken=False):
    monkeypatch.setattr(lesson_game, "make_play", game)
    monkeypatch.setattr(lesson_game.play_review, "make_plan", lambda *a: None)
    monkeypatch.setattr(lesson_game, "PLAY_WAIT_SECONDS", 0.2)
    monkeypatch.setattr("src.tools.charts.chart_data_url", lambda *a, **k: None)

    def write(*a, **k):
        if broken:
            raise ValueError("no lesson")
        return ReadingArtifact(title="T", body="B", key_takeaways=[])

    monkeypatch.setattr(autonomous, "generate_artifact", write)
    _fake_lesson_models(monkeypatch)
    monkeypatch.setattr(autonomous, "LessonGame", lesson_game.LessonGame)  # the real one again
    usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    replies = [
        SimpleNamespace(stop_reason="tool_use", usage=usage, content=[ToolUseBlock(
            type="tool_use", id="t1", name="teach", input={
                "concept_id": GRAPH.nodes[0].concept_id, "modality": "reading", "objective": "o", "pedagogy_principle": "p"})]),
        SimpleNamespace(stop_reason="end_turn", usage=usage, content=[TextBlock(type="text", text="done")])]
    monkeypatch.setattr(autonomous, "get_client", lambda: SimpleNamespace(
        messages=SimpleNamespace(stream=lambda **kw: _Stream(replies.pop(0)))))
    return start_stream()


def no_game(step, concept, learner, source, seen, stop, why, running, **_):
    why.append("refused: the picture covers a word")
    return None


def test_a_lesson_without_a_game_says_so_and_why(admin, monkeypatch):
    r = lesson(monkeypatch, no_game)
    row = listed(admin)[0]
    assert (row["result"], row["no_game"]) == ("ok", True)
    [step] = [s for s in detail(admin, r)["steps"] if s["name"] == "game"]
    assert (step["reason"], step["detail"], step["part"]) == ("NoGame", "refused: the picture covers a word", "game")
    assert (parts(admin)["game"]["state"], parts(admin)["game"]["fallback"]) == ("recovered", 1)
    assert listed(admin, result="fallback") == []


@pytest.mark.parametrize("game", [no_game, lambda *a, **_: a[5].wait(5) and None], ids=["given up", "still being written"])
def test_a_lesson_that_failed_itself_has_no_missing_game(admin, monkeypatch, game):
    r = lesson(monkeypatch, game, broken=True)
    assert [s for s in detail(admin, r)["steps"] if s["name"] == "game"] == []
    assert not listed(admin)[0]["no_game"]


# ---- spent credit ------------------------------------------------------------------

@pytest.mark.parametrize("error, account", [
    (refused(anthropic.BadRequestError, 400, "api.anthropic.com"), "Claude"),
    (refused(openai.APIStatusError, 402, "openrouter.ai", "Insufficient credits"), "OpenRouter"),
    (refused(openai.APIStatusError, 402, "api.deepseek.com", "Insufficient Balance"), "DeepSeek"),
    (refused(anthropic.BadRequestError, 400, "api.anthropic.com", "max_tokens is too large"), ""),
    (refused(anthropic.RateLimitError, 429, "api.anthropic.com", "slow down"), ""),
    (refused(openai.APIStatusError, 402, "example.com", "pay"), ""),
    (ValueError(SPENT), ""),
])
def test_only_a_spent_account_counts_as_out_of_credit(error, account):
    assert out_of_credit(error) == account


def test_the_top_line_names_the_empty_account_until_it_answers_again(admin, monkeypatch, tracing):
    r = ask_robot(monkeypatch, empty_claude())
    got = admin("/admin/api/overview")
    assert got["headline"] == "The site ran out of Claude credit"
    assert got["fix"] == {"text": "Add Claude credit", "url": "https://platform.claude.com/settings/billing"}
    assert "ClaudeOutOfCredit" in [s["reason"] for s in detail(admin, r)["steps"]]
    with tracing.span("jev_screen", model="~typesafe/jev-latest") as s:  # another account proves nothing
        s.set(outcome="ok", cost_usd=0.001)
    assert admin("/admin/api/overview")["fix"]
    with tracing.span("lab_tutor", model="claude-haiku-5-5") as s:
        s.set(outcome="ok", cost_usd=0.001)
    got = admin("/admin/api/overview")
    assert got["fix"] is None and "credit" not in got["headline"]


def test_a_free_models_answer_does_not_prove_there_is_credit_again(admin, log, tracing):
    real_events.failure("input_check", "failed", refused(openai.APIStatusError, 402, "openrouter.ai", "Insufficient credits"))
    with tracing.span("teacher", model="z-ai/glm-5.3:free") as s:
        s.set(outcome="ok", cost_usd=0.0)
    assert admin("/admin/api/overview")["headline"] == "The site ran out of OpenRouter credit"


@pytest.mark.parametrize("typesafe_key, still_empty", [("", False), ("fake", True)])
def test_a_paid_safety_check_proves_the_account_that_pays_for_it(admin, log, monkeypatch, typesafe_key, still_empty):
    monkeypatch.setenv("TYPESAFE_API_KEY", typesafe_key)
    real_events.failure("input_check", "failed", refused(openai.APIStatusError, 402, "openrouter.ai", "Insufficient credits"))
    with timing.timed("jev_screen", llm.JEV_MODEL):
        cost.record("claude-haiku-5-5", {"input_tokens": 1_000_000})
    assert bool(admin("/admin/api/overview")["fix"]) == still_empty


def test_an_empty_account_is_still_named_after_an_idle_day(admin, log, monkeypatch):
    now = real_events._ago
    with monkeypatch.context() as m:
        m.setattr(real_events, "_ago", lambda **d: now(days=2) if not d else now(**d))
        real_events.failure("request", "failed", empty_claude())
    assert admin("/admin/api/overview")["headline"] == "The site ran out of Claude credit"


def test_discord_says_it_once_whichever_step_met_it_and_when_a_backup_hid_it(sent, log):
    with real_events.scope(trace_id="ab" * 16):
        real_events.failure("judge", "fallback", empty_claude())
        real_events.failure("request", "failed", empty_claude())
    assert alerts.drain(5)
    [message] = sent
    assert "The site ran out of Claude credit" in message.content
    assert "https://platform.claude.com/settings/billing" in message.content
    assert "/admin?open=" + "ab" * 16 in message.content
    assert "Plans & Billing" not in message.content


# ---- spend per day -------------------------------------------------------------------

def test_spend_is_split_by_day_and_by_what_it_went_on(admin, mod, store):
    # A UTC day may end while this runs: ages are whole days, and only sums and order are compared.
    store.add([mod._row(made_span(name, timedelta(days=days), cost_usd=usd)) for name, days, usd in (
        ("generate:play", 0, 0.5), ("generate:play:repair", 1, 0.25), ("review:play", 1, 0.25), ("lab_tutor", 0, 0.1),
        ("generate:reading:grounded", 0, 0.2), ("teacher", 0, 0.05), ("teacher", 8, 9.0))])
    spend = admin("/admin/api/overview")["spend"]
    assert [d["usd"] for d in spend["days"]] == pytest.approx([0, 0, 0, 0, 0, 0.5, 0.85])
    assert spend["days"][-1]["date"] == datetime.now(timezone.utc).date().isoformat()
    assert [(k["label"], k["usd"]) for k in spend["kinds"]] == [
        ("Lesson games", 1.0), ("Writing lessons", 0.2), ("Robot lesson", 0.1), ("Tutor's replies", 0.05)]


def test_a_timed_call_that_only_charges_the_meter_still_has_its_cost_on_the_step(admin, store):
    """Jev is charged through cost.record and sets no usage on its step (Codex on PR 289)."""
    with timing.timed("jev_screen", "~typesafe/jev-latest"):
        usd = cost.record("claude-haiku-5-5", {"input_tokens": 1_000_000})
    assert store.query("SELECT cost_usd FROM spans WHERE name = 'jev_screen'") == [(usd,)] and usd > 0


def test_calls_outside_a_lesson_are_in_the_spend_too(admin, monkeypatch):
    """Learners' own code and the 6-hourly model check (Codex on PR 289)."""
    def paid(*a, **k):
        cost.record("claude-haiku-5-5", {"input_tokens": 1_000_000})
        return "hello"
    monkeypatch.setattr(llm, "complete_messages", paid)
    ticket = run_tokens.issue("run-288", 60)
    r = client().post("/gateway/v1/chat/completions", headers={**hdr(), "authorization": f"Bearer {ticket}"},
                      json={"model": llm.TEACHER_DEFAULT_MODEL, "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200, r.text
    monkeypatch.setenv("OPS_CHECK_TOKEN", "fake-ops-token-288-long-enough-to-count")
    for name in ("ping", "ping_jev", "ping_teacher"):
        monkeypatch.setattr(llm, name, paid)
    alone = FastAPI()  # its own hourly count: the app's is shared with the other tests
    alone.include_router(ops_check.make_router())
    r = TestClient(alone).get(guards.OPS_CHECK_PATH, headers={guards.OPS_TOKEN_HEADER: "fake-ops-token-288-long-enough-to-count"})
    assert r.status_code == 200, r.text
    spend = admin("/admin/api/overview")["spend"]
    assert {k["label"] for k in spend["kinds"]} == {"Learners' project code", "Checking the models still answer"}
    assert spend["days"][-1]["usd"] == pytest.approx(spend["today_usd"])  # every charge is on a step


def test_scoring_a_reply_is_a_step_of_that_reply(admin, store):
    from src.agent import giveaway

    def jev(state, questions):
        cost.record("claude-haiku-5-5", {"input_tokens": 1_000_000})
        return {"gives_fix": 0.1}
    with tracing_module.span("tutor_turn") as reply:
        with real_events.scope(reply.trace_id):
            giveaway.later("What does the loop count?", "x = 1", 1, "ask", jev=jev)
    giveaway.drain()
    assert store.query("SELECT trace_id, cost_usd > 0 FROM spans WHERE name = 'giveaway_score'") == [(reply.trace_id, 1)]


# ---- the panel can't fall behind again ----------------------------------------------------

def _step_names() -> set[str]:
    """Every literal name the code gives a step: label=, span(...) and timed(...). `{...}` is an ending."""
    found = set()

    def text(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
        elif isinstance(node, ast.JoinedStr) and isinstance(node.values[0], ast.Constant):
            found.add(node.values[0].value)

    for path in (ROOT / "src").rglob("*.py"):
        for call in ast.walk(ast.parse(path.read_text())):
            if not isinstance(call, ast.Call):
                continue
            name = getattr(call.func, "attr", getattr(call.func, "id", ""))
            if name in ("span", "timed") and call.args:
                text(call.args[0])
            if name in ("complete_json", "complete_text", "complete_messages"):
                for given in call.keywords:
                    if given.arg == "label":
                        text(given.value)
    return found - {"tool:"}  # tools have their own test


def test_every_model_step_has_a_plain_name_and_a_kind_of_spend():
    from src.server import panel
    names = _step_names()
    assert {"lab_tutor", "review:play", "plan", "jev_screen", "generate:reading"} <= names
    for name in names:
        assert name in panel._LABELS, f"{name}: add it to panel._LABELS"
        assert name == "sandbox" or any(k.match(name) for _, k in panel._KINDS), f"{name}: add it to panel._KINDS"


def test_every_route_a_visitor_can_post_to_is_listed():
    from src.harness import traces
    from src.server.app import app
    posts = {path for path, methods in app.openapi()["paths"].items()
             if "post" in methods and not path.startswith("/admin")}
    assert posts - set(traces.ACTIONS) == {"/client-errors"}  # the page's own error report


# ---- the page --------------------------------------------------------------------------------

@node
def test_the_page_shows_the_fix_the_days_and_a_missing_game(log):
    spend = {"today_usd": 1.23, "cap_usd": 45.0, "days": [{"date": "2026-12-25", "usd": 2.5}, {"date": "2026-12-26", "usd": 1.23}],
             "kinds": [{"label": "Lesson games", "usd": 3.0}, {"label": "Robot lesson", "usd": 0.73}]}
    over = overview("The site ran out of Claude credit", spend=spend,
                    fix={"text": "Add Claude credit", "url": "https://platform.claude.com/settings/billing"})
    row = {"trace_id": "cd" * 16, "at": "2026-12-26T11:02:00+00:00", "action": "Started a map lesson",
           "result": "ok", "ms": 4321, "cost_usd": 0.4, "no_game": True}
    seen = play(served().text, "await page.tick(); await page.tick(); return page.visible();", api(over, rows=(row,)))
    for words in ("The site ran out of Claude credit", "Add Claude credit", "$2.50", "Today", "Lesson games", "Robot lesson", "No game"):
        assert words in seen, words


@node
def test_the_page_hides_the_fix_and_the_days_when_there_is_nothing_to_say(log):
    seen = play(served().text, "await page.tick(); await page.tick(); return page.visible();", api())
    assert "Spend, last 7 days" not in seen and "No game" not in seen

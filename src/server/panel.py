"""
What the private panel (#198) shows, built from the saved steps and the failure events.

Three pure reads: the overview, the list of learner requests and one request. None of them
returns learner text: only names, ids, times, counts, costs and the events' redacted reasons.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

from src import llm
from src.agent import giveaway
from src.harness import cost, events, traces
from src.server import guards

# The parts of the tutor, in the order they are drawn, with the name the top line uses.
PARTS = {
    "page": "learner's page",
    "safety": "safety check",
    "teacher": "teacher",
    "giveaway": "giveaway check",
    "game": "game maker",
    "run": "Run box",
    "reviewer": "reviewer",
    "storage": "saved work",
}
_EVENT_PART = {
    "browser": "page", "request": "page", "input_check": "safety", "teacher_model": "teacher",
    "teacher_gate": "teacher", "leak_check": "giveaway", "sandbox": "run", "judge": "reviewer",
    "pressure_check": "reviewer", "session_store": "storage", "learner_history": "storage", "evidence": "storage",
    "teacher_tools": "teacher", "giveaway_score": "giveaway", "grader": "reviewer",
    "game": "game", "shift_maker": "game",
}
# Here "request" means the model did not answer, so the learner's page is fine.
_TEACHING = re.compile(r"/lab/tutor|/shift/(teacher|read|partner|grade)$|/street/teacher$|/agent/sessions/(start_stream|[^/]+/respond_stream)")
_SPAN_PART = {  # a span with outcome "ok" is a good signal for its part
    "jev_screen": "safety", "teacher": "teacher", "teacher_backup": "teacher", "orchestrator": "teacher",
    "leak_check": "giveaway", "sandbox": "run", "jev_pressure": "reviewer",
    "judge_scorer": "reviewer", "judge_stronger": "reviewer",
    "grader_question": "reviewer", "grader_verdict": "reviewer",
    "grader_placement_questions": "reviewer", "grader_placement": "reviewer",
    "lab_tutor": "teacher", "map_pick": "teacher", "diagnose": "teacher", "plan": "teacher", "generate:reading": "teacher",
    "generate:interactive": "teacher", "generate:socratic": "teacher", "plan:play": "game",
    "generate:play": "game", "generate:play_simple": "game", "generate:play_fixed": "game", "review:play": "game",
    "shift_teacher": "teacher", "shift_reader": "teacher", "shift_partner": "teacher", "shift_grader": "reviewer",
    "shift_maker": "game", "street_teacher": "teacher",
}
_AGAIN = (":grounded", ":repair")  # endings of the same step: with the learner's own source, and asked again
# What the money went on: the first match wins, on a step's name without those endings.
_KINDS = (
    ("Lesson games", re.compile(r"(plan|generate|review):play")),
    ("Writing lessons", re.compile(r"orchestrator|map_|learner_why|diagnose|plan|generate:|extract_graph|chart")),
    ("Robot lesson", re.compile(r"lab_tutor")),
    ("Cake shop lesson", re.compile(r"order_desk")),
    ("Night shift game", re.compile(r"shift_")),
    ("The street", re.compile(r"street_")),
    ("Tutor's replies", re.compile(r"teacher")),
    ("Reviews and check-ins", re.compile(r"judge_|grader_|method_check")),
    ("Safety and giveaway checks", re.compile(r"jev_|leak_check|giveaway_score")),
    ("Learners' project code", re.compile(r"gateway")),
    ("Checking the models still answer", re.compile(r"model_check")),
)
_OTHER = "Everything else"
SPEND_DAYS = 7
_WRAPPERS = ("tutor_turn", "lesson_build")  # they only hold other steps
_LABELS = {
    "jev_screen": "Safety check", "input_check": "Safety check", "teacher": "Teacher",
    "teacher_backup": "Backup teacher", "teacher_model": "Teacher model",
    "teacher_gate": "Teacher's reply checks", "orchestrator": "Lesson planner",
    "leak_check": "Giveaway check", "sandbox": "Run box", "jev_pressure": "Pressure check",
    "pressure_check": "Pressure check", "judge_scorer": "Reviewer",
    "judge_stronger": "Stronger reviewer", "judge": "Reviewer", "grader": "Check-in grader",
    "grader_question": "Check-in question", "grader_verdict": "Check-in grading",
    "grader_placement_questions": "Placement questions", "grader_placement": "Placement grading",
    "session_store": "Saved work",
    "browser": "Learner's page", "request": "Request", "gateway": "Project code's model call",
    "giveaway_score": "Scoring the reply", "discord_alert": "Discord alert", "learner_history": "Saved work, past pieces",
    "evidence": "Learning record", "learner_why": "Why an answer went wrong", "teacher_tools": "Tutor's tools",
    "teacher_tool": "Tutor's tools", "tool": "Tutor asked for an unknown tool",
    "lab_tutor": "Robot tutor", "order_desk": "Cake shop AI",
    "shift_teacher": "Night shift teacher", "shift_reader": "Read the learner's typed rules",
    "shift_partner": "Night shift partner", "shift_grader": "Night shift grader", "shift_maker": "Night shift game maker",
    "street_teacher": "Teacher on the street",
    "map_pick": "Looked for the topic in your course maps", "map_topic": "Used your course maps", "chart": "Drew the Run chart", "extract_graph": "Read the learner's source",
    "model_check": "Checked that a model answers", "method_check": "Checked the method",
    "diagnose": "Found the learner's gap", "plan": "Planned the lessons",
    "generate:reading": "Wrote the lesson", "generate:interactive": "Wrote the lesson",
    "generate:socratic": "Wrote the lesson", "game": "Lesson game", "plan:play": "Planned the game",
    "generate:play": "Wrote the game", "generate:play_simple": "Wrote a simpler game",
    "generate:play_fixed": "Fixed the game", "review:play": "Looked at the game's pictures",
    "tool:look_up_mistakes": "Tutor looked in your course maps",
    "tool:latest_run": "Tutor looked at the latest Run",
    "tool:latest_code": "Tutor looked at the latest code",
    "tool:learner_history": "Tutor looked at past work",
    "tool:offer_review": "Tutor offered review",
    "tool:draw_run_chart": "Tutor drew the Run chart",
    "tool:open_next_milestone": "Tutor opened the next milestone",
    "tool:ask_check_question": "Tutor asked a check question",
    "tool:teach_next_step": "Tutor moved to the next lesson",
}
_TRACE_ID = re.compile(r"[0-9a-f]{32}")
_CURSOR = re.compile(r"(\d{1,19})-([0-9a-f]{32})")


def _iso(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, timezone.utc).isoformat(timespec="microseconds")


def _ns(at: str) -> int:
    return int(datetime.fromisoformat(at).timestamp() * 1e9)


# ---- gave away the answer (#199) ---------------------------------------------


def _rate() -> dict:
    """The last 7 days. A reply that could not be scored has no row, so is not counted."""
    found = traces.TRACES.query("SELECT COUNT(*), SUM(score >= ?) FROM scores WHERE at >= ?",
                                (giveaway.THRESHOLD, time.time_ns() - 7 * traces.DAY_NS))
    scored, gave = found[0] if found else (0, 0)
    return {"scored": scored, "gave_away": gave or 0,
            "checked": giveaway.AGREEMENT is not None, "agreement": giveaway.AGREEMENT}


# ---- spend and credit (#288) ---------------------------------------------------

# Account -> (where credit is added, the models it pays for as an SQL LIKE pattern).
_ACCOUNTS = {
    "Claude": ("https://platform.claude.com/settings/billing", "claude%"),
    "OpenRouter": ("https://openrouter.ai/settings/credits", "%/%"),
    "DeepSeek": ("https://platform.deepseek.com/top_up", "deepseek-%"),
}


def credit_fix(reason: str) -> dict | None:
    """What to tell the owner about a failure that means an account is empty; None for any other."""
    account = reason.removesuffix(events.OUT_OF_CREDIT)
    if account == reason or account not in _ACCOUNTS:
        return None
    return {"headline": f"The site ran out of {account} credit", "text": f"Add {account} credit",
            "url": _ACCOUNTS[account][0], "account": account}


def _paid_by(account: str) -> tuple[str, str]:
    """Two LIKE patterns for the models this account pays for. Jev's steps say "jev-latest" whoever
    serves it, and that is OpenRouter unless there is a TypeSafe key (llm.jev_client_and_model)."""
    models = _ACCOUNTS[account][1]
    jev = account == "OpenRouter" and not os.environ.get("TYPESAFE_API_KEY", "").strip()
    return models, llm.JEV_MODEL if jev else models


def _empty_account() -> dict | None:
    """The newest account that ran out and has not answered a paid call since, however long ago."""
    for reason, at in events.EVENTS.spent_credit():
        fix = credit_fix(reason)
        if fix and not traces.TRACES.query(
                "SELECT 1 FROM spans WHERE start > ? AND outcome = 'ok' AND cost_usd > 0 "
                "AND (json_extract(attrs, '$.model') LIKE ? OR json_extract(attrs, '$.model') LIKE ?) LIMIT 1",
                (_ns(at), *_paid_by(fix["account"]))):
            return fix
    return None


def _base(name: str) -> str:
    for ending in reversed(_AGAIN):
        name = name.removesuffix(ending)
    return name


def _spend() -> dict:
    """Today against the cap, then the last 7 days (UTC, like the cap) from the saved steps."""
    today = datetime.now(timezone.utc).date()
    dates = [(today - timedelta(days=n)).isoformat() for n in reversed(range(SPEND_DAYS))]
    since = _ns(f"{dates[0]}T00:00:00+00:00")
    days, kinds = dict.fromkeys(dates, 0.0), {}
    for day, name, usd in traces.TRACES.query(
            "SELECT date(start / 1000000000, 'unixepoch'), name, SUM(cost_usd) FROM spans "
            "WHERE start >= ? AND cost_usd > 0 GROUP BY 1, 2", (since,)):
        kind = next((label for label, names in _KINDS if names.match(_base(name))), _OTHER)
        kinds[kind] = kinds.get(kind, 0.0) + usd
        if day in days:
            days[day] += usd
    return {"today_usd": cost.DAILY.today_usd(), "cap_usd": guards.DAILY_USD_CAP,
            "days": [{"date": d, "usd": round(usd, 6)} for d, usd in days.items()],
            "kinds": [{"label": k, "usd": round(usd, 6)}
                      for k, usd in sorted(kinds.items(), key=lambda found: -found[1])]}


# ---- overview ----------------------------------------------------------------


def _event_part(event: dict) -> str | None:
    if event["step"] == "request" and _TEACHING.fullmatch(event["path"]) and not event["reason"].startswith("HTTP"):
        return "teacher"
    return _EVENT_PART.get(event["step"])


def _span_part(name: str) -> str | None:
    return _SPAN_PART.get(_base(name)) or ("teacher" if name.startswith("tool:") else None)


def _headline(parts: list[dict], failed_requests: int, used: bool) -> str:
    failing = [p for p in parts if p["state"] == "failing"]
    if failing:
        newest = max(failing, key=lambda p: p["last_at"])
        return f"The tutor is failing at the {PARTS[newest['id']]}"
    if failed_requests:
        noun = "request" if failed_requests == 1 else "requests"
        return f"The tutor is working, but {failed_requests} {noun} failed in the last 24 hours"
    return "The tutor is working" if used else "Nobody has used the tutor in the last 24 hours"


def overview() -> dict:
    since = time.time_ns() - traces.DAY_NS
    recent = events.EVENTS.since(_iso(since))  # oldest first
    signals: dict[str, list[tuple[int, str]]] = {part: [] for part in PARTS}
    broke: dict[str, set[str]] = {}  # trace id -> the parts that failed in it
    failed_requests = set()
    for n, event in enumerate(recent):
        part = _event_part(event)
        if part:
            signals[part].append((_ns(event["at"]), event["outcome"]))
        if event["outcome"] == "failed":
            failed_requests.add(event["trace_id"] or n)
            broke.setdefault(event["trace_id"], set()).add(part)

    for name, at in traces.TRACES.query(
            "SELECT name, MAX(end) FROM spans WHERE start >= ? AND outcome = 'ok' GROUP BY name", (since,)):
        part = _SPAN_PART.get(_base(name))
        if part:
            signals[part].append((at, "ok"))

    asked = traces.TRACES.query(
        "SELECT trace_id, end, status, action FROM spans WHERE action != '' AND start >= ? "
        "ORDER BY start DESC", (since,))
    failed_requests.update(trace_id for trace_id, _, status, _ in asked if status >= 500)
    for part in ("page", "storage"):
        # The newest request answered below 400 in which this part did not fail. A Run box's
        # model call opens no page and no saved session, so it proves neither (Codex on PR 210).
        good = next((end for trace_id, end, status, action in asked
                     if 0 < status < 400 and action != guards.GATEWAY_PATH and part not in broke.get(trace_id, ())), None)
        if good is not None:
            signals[part].append((good, "ok"))

    parts = []
    for part, seen in signals.items():
        seen.sort()
        failed = sum(1 for _, s in seen if s == "failed")
        fallback = sum(1 for _, s in seen if s == "fallback")
        if not seen:
            state = "quiet"
        elif seen[-1][1] == "failed":
            state = "failing"
        else:
            state = "recovered" if failed or fallback else "working"
        parts.append({"id": part, "state": state, "failed": failed, "fallback": fallback,
                      "last_at": _iso(seen[-1][0]) if seen else None})

    used = bool(asked) or any(p["state"] != "quiet" for p in parts)
    newest = next((e for e in reversed(recent) if e["outcome"] == "failed"), None)
    detail = (f"Newest failure: {label(newest['step'])}, {newest['reason']}." if newest
              else "No failures in the last 24 hours.")
    fix = _empty_account()
    if fix:
        detail = f"No {fix['account']} answer has worked since. Add credit, then ask the tutor something to check."
    return {
        "headline": fix["headline"] if fix else _headline(parts, len(failed_requests), used),
        "fix": fix and {"text": fix["text"], "url": fix["url"]},
        "detail": detail,
        "last_failure_at": events.EVENTS.last_failed_at(),
        "spend": _spend(),
        "parts": parts,
        "giveaway": _rate(),
    }


# ---- requests ----------------------------------------------------------------

_ROW = "SELECT trace_id, start, end, status, action FROM spans WHERE action != ''"


def _outcomes() -> tuple[set[str], set[str]]:
    """The trace ids with a `failed` event, and those with a `fallback` one."""
    failed, fallback = set(), set()
    for trace_id, outcome in events.EVENTS.trace_outcomes():
        (failed if outcome == "failed" else fallback).add(trace_id)
    return failed, fallback


def _rows(found: list[tuple], failed: set[str], fallback: set[str]) -> list[dict]:
    ids = [r[0] for r in found]
    spent = dict(traces.TRACES.query(  # one query for the whole page of rows
        f"SELECT trace_id, SUM(cost_usd) FROM spans WHERE trace_id IN "
        f"({', '.join('?' * len(ids))}) GROUP BY trace_id", ids)) if ids else {}
    gave = dict(traces.TRACES.query(
        f"SELECT trace_id, score >= ? FROM scores WHERE trace_id IN "
        f"({', '.join('?' * len(ids))})", (giveaway.THRESHOLD, *ids))) if ids else {}
    gameless = events.EVENTS.with_step("game", ids)
    rows = []
    for trace_id, start, end, status, action in found:
        if trace_id in failed or status >= 500:
            result = "failed"
        elif trace_id in fallback:
            result = "fallback"
        else:
            result = "refused" if 400 <= status else "ok"
        rows.append({"trace_id": trace_id, "at": _iso(start), "action": traces.ACTIONS[action],
                     "result": result, "ms": (end - start) // 1_000_000,
                     "cost_usd": round(spent.get(trace_id) or 0.0, 6),
                     "no_game": trace_id in gameless,
                     "gave_away": bool(gave[trace_id]) if trace_id in gave else None})
    return rows


def requests(result: str | None = None, before: str | None = None, limit: int = 30) -> dict:
    """Newest first. `result` is None, "failed" or "fallback". ValueError: a bad `before`."""
    failed, fallback = _outcomes()
    sql, params = _ROW, []
    if before:
        cursor = _CURSOR.fullmatch(before)
        if not cursor or int(cursor[1]) >= 2**63:  # more than SQLite can hold
            raise ValueError("bad cursor")
        sql += " AND (start, trace_id) < (?, ?)"
        params += [int(cursor[1]), cursor[2]]
    listed = "trace_id IN (SELECT value FROM json_each(?))"
    if result == "failed":
        sql += f" AND (status >= 500 OR {listed})"
        params.append(json.dumps(list(failed)))
    elif result == "fallback":
        sql += f" AND status < 500 AND {listed}"
        params.append(json.dumps(list(fallback - failed)))
    found = traces.TRACES.query(f"{sql} ORDER BY start DESC, trace_id DESC LIMIT ?",
                                (*params, limit + 1))
    more, found = len(found) > limit, found[:limit]
    return {"requests": _rows(found, failed, fallback),
            "next": f"{found[-1][1]}-{found[-1][0]}" if more else None}


# ---- one request -------------------------------------------------------------


def label(name: str) -> str:
    again, name = name.endswith(":repair"), _base(name)
    said = _label(name)
    return f"{said}, second try" if again else said


def _label(name: str) -> str:
    if name.startswith("tool:") and name not in _LABELS:
        return f"Lesson step: {name[5:].replace('_', ' ')}"
    return _LABELS.get(name) or name.replace("_", " ").replace(":", ", ").capitalize()


def _step(name, part, start_ms, ms, outcome, reason="", detail="", model=None, cost_usd=None) -> dict:
    return {"name": name, "part": part, "label": label(name), "start_ms": max(0, start_ms), "ms": ms,
            "outcome": outcome, "reason": reason, "detail": detail, "model": model,
            "cost_usd": cost_usd}


def _https(name: str) -> str | None:
    url = os.environ.get(name, "").strip().rstrip("/")
    return url if url.startswith("https://") else None


def request(trace_id: str) -> dict | None:
    """One learner request with its steps in time order, or None for an unknown id."""
    if not _TRACE_ID.fullmatch(trace_id):
        return None
    found = traces.TRACES.query(f"{_ROW} AND trace_id = ?", (trace_id,))
    if not found:
        return None
    began = found[0][1]
    saved = list(reversed(events.EVENTS.recent(limit=200, trace_id=trace_id)))
    failed = {trace_id} if any(e["outcome"] == "failed" for e in saved) else set()
    fallback = {trace_id} if any(
        e["outcome"] == "fallback" and e["step"] not in events.NOT_A_BACKUP for e in saved) else set()
    got = _rows(found[:1], failed, fallback)[0]

    steps, run_id = [], None
    for span_id, name, start, end, action, attrs in traces.TRACES.query(
            "SELECT span_id, name, start, end, action, attrs FROM spans WHERE trace_id = ? "
            "ORDER BY start", (trace_id,)):
        attrs = json.loads(attrs)
        if run_id is None and attrs.get("langsmith.is_root"):  # the topmost agent span
            run_id = uuid.UUID(hex=span_id.zfill(32))
        if action or name in _WRAPPERS:
            continue
        steps.append(_step(name, _span_part(name), (start - began) // 1_000_000, (end - start) // 1_000_000,
                           attrs.get("outcome", ""),
                           attrs.get("reason") or attrs.get("error_type", ""),
                           model=attrs.get("model"), cost_usd=attrs.get("cost_usd")))
    steps += [_step(e["step"], "teacher" if e["step"] == "teacher_tool" else _event_part(e), (_ns(e["at"]) - began) // 1_000_000, None, e["outcome"],
                    e["reason"], e["detail"]) for e in saved]
    for step in steps:
        if step["name"] == "giveaway_score":  # it runs after the reply: keep it on the request's time line
            step["start_ms"] = min(step["start_ms"], got["ms"])
    steps.sort(key=lambda s: s["start_ms"])

    logfire, langsmith = _https("LOGFIRE_PROJECT_URL"), _https("LANGSMITH_PROJECT_URL")
    return {**got, "steps": steps, "links": {
        "logfire": f"{logfire}?q=trace_id%3D%27{trace_id}%27" if logfire else None,
        "langsmith": f"{langsmith}/r/{run_id}?poll=true" if langsmith and run_id else None,
    }}

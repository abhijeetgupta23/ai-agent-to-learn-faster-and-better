"""Checks on what goes out to the learner: hint leak check and chart checks."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from src import llm
from src.harness.timing import timed
from src.harness import events, tracing
from src.llm import JevError
from src.schemas import MethodQuestion

TELL_RUNG = 5  # a top-rung tell may give the fix, so it is not checked

GIVES_FIX = MethodQuestion(
    id="gives_fix",
    question=(
        "The code below has a hint for the learner, then the learner's code. "
        "Does the hint give away the fix for the learner's code?"
    ),
    wrong_answer="yes",
    yes_means="the hint gives away the fix",
    no_means="the hint guides without giving the fix",
)


def gives_fix_state(text: str, learner_code: str) -> str:
    """What Jev is asked `GIVES_FIX` about; the after-reply scorer asks it too (#199)."""
    return f"HINT:\n{text}\n\nLEARNER CODE:\n{learner_code}"


def valid_probability(p) -> bool:
    """True only for a real number from 0 to 1 (not a bool, NaN, inf or out of range)."""
    return (not isinstance(p, bool) and isinstance(p, (int, float)) and math.isfinite(p)
            and 0.0 <= p <= 1.0)


@dataclass
class LeakVerdict:
    checked: bool
    blocked: bool
    p_yes: float | None
    reason: str


def leak_check(text: str, learner_code: str, rung: int, *, jev=None,
               threshold: float = 0.5) -> LeakVerdict:
    """Ask Jev whether a hint below the tell rung gives the fix away."""
    if rung >= TELL_RUNG:
        return LeakVerdict(False, False, None, "tell rung: not checked")
    ask = jev if jev is not None else llm.ask_jev
    state = gives_fix_state(text, learner_code)
    try:
        with timed("leak_check", llm.JEV_MODEL, agent=tracing.in_agent()):
            tracing.current().content(prompt=state)
            p = ask(state, [GIVES_FIX])["gives_fix"]
            tracing.current().content(reply=repr(p))
    except (JevError, KeyError, TypeError) as e:
        events.failure("leak_check", "fallback", e)
        return LeakVerdict(True, True, None, f"leak check unavailable: {e}")
    # Fail closed on a malformed answer (NaN, out of range, not a number).
    if not valid_probability(p):
        events.record("leak_check", "fallback", "BadProbability", repr(p))
        return LeakVerdict(True, True, None, f"leak check unavailable: bad probability {p!r}")
    if p >= threshold:
        return LeakVerdict(True, True, p, "hint gives away the fix")
    return LeakVerdict(True, False, p, "")


@dataclass
class ChartSpec:
    title: str
    labels: list[str]
    values: list[float]
    claims: list[str]


@dataclass
class ChartVerdict:
    ok: bool
    reason: str
    fallback_table: list[tuple[str, float]]


def check_chart(chart: ChartSpec, measured: dict[str, float], *, stronger=None,
                tol: float = 1e-6) -> ChartVerdict:
    """Check chart numbers against the measured run, then ask a stronger model."""
    table = list(measured.items())

    def blocked(reason: str) -> ChartVerdict:
        return ChartVerdict(False, reason, table)

    for label, value in zip(chart.labels, chart.values):
        if label not in measured:
            return blocked(f"label {label!r} is not in the measured run")
        # NaN/inf never compare as "too far", so reject them first (Codex on PR 149).
        if not math.isfinite(value) or abs(value - measured[label]) > tol:
            return blocked(f"value for {label!r} differs from the measured run")
    if len(chart.labels) != len(chart.values):
        return blocked("labels and values do not line up")
    if stronger is None:
        return blocked("stronger check unavailable")
    try:
        ok, reason = stronger(chart)
    except Exception as e:  # any failure blocks; a chart is never passed unchecked
        return blocked(f"stronger check unavailable: {e}")
    if not ok:
        return blocked(reason)
    return ChartVerdict(True, "", [])


# ---- the chart of the learner's own Runs (#131) -------------------------------------------
# Every number on it has a ground truth (the saved Runs), so code is the whole check.

CAPTION_MAX_WORDS = 20
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_NUMBER_WORDS = {word: n for n, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty".split())}


# Amounts the caption check cannot match against a bar, so a caption may not use them (Codex, PR 220).
_UNCHECKED_AMOUNTS = set(
    "thirty forty fifty sixty seventy eighty ninety hundred hundreds thousand thousands million "
    "billion percent percentage half halves quarter quarters third thirds twice thrice double "
    "doubled triple tripled dozen dozens".split())


class RunBar(BaseModel):
    """One bar as the model proposes it."""

    model_config = ConfigDict(extra="forbid")
    run: int
    passed: int
    total: int


def check_run_chart(bars: list[RunBar], caption: str, history: list[dict]) -> str:
    """Why the chart is wrong, or "" when it equals the saved Runs exactly."""
    if not history:
        return "there is no saved Run on this milestone to chart"
    saved = {e["n"]: (e["passed"], e["total"]) for e in history}
    drawn = [b.run for b in bars]
    if len(set(drawn)) != len(drawn):
        return "a Run has more than one bar"
    if unknown := sorted(set(drawn) - set(saved)):
        return f"there is no saved Run {unknown[0]}"
    if missing := sorted(set(saved) - set(drawn)):
        return f"Run {missing[0]} has no bar: draw every saved Run"
    for bar in bars:
        if (bar.passed, bar.total) != saved[bar.run]:
            passed, total = saved[bar.run]
            return f"the bar for Run {bar.run} is wrong: it passed {passed} of {total}"
    if len(caption.split()) > CAPTION_MAX_WORDS:
        return f"the caption is over {CAPTION_MAX_WORDS} words"
    words = re.findall(r"[a-z]+", caption.lower())
    if "%" in caption or (unchecked := [w for w in words if w in _UNCHECKED_AMOUNTS]):
        what = "%" if "%" in caption else unchecked[0]
        return f"the caption says {what!r}: give counts as plain numbers the bars show"
    shown = {str(v) for b in bars for v in (b.run, b.passed, b.total)}
    written = _NUMBER.findall(caption) + [
        str(_NUMBER_WORDS[w]) for w in words if w in _NUMBER_WORDS]
    if stray := [n for n in written if n not in shown]:
        return f"the caption says {stray[0]}, which no bar shows"
    return ""

"""Checks on what goes out to the learner: hint leak check (and, later, chart check)."""
from __future__ import annotations

from dataclasses import dataclass

from src import llm
from src.llm import JevError
from src.schemas import MethodQuestion

TELL_RUNG = 5  # a top-rung tell may give the fix, so it is not checked

_GIVES_FIX = MethodQuestion(
    id="gives_fix",
    question=(
        "The code below has a hint for the learner, then the learner's code. "
        "Does the hint give away the fix for the learner's code?"
    ),
    wrong_answer="yes",
    yes_means="the hint gives away the fix",
    no_means="the hint guides without giving the fix",
)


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
    state = f"HINT:\n{text}\n\nLEARNER CODE:\n{learner_code}"
    try:
        p = ask(state, [_GIVES_FIX])["gives_fix"]
    except JevError as e:
        return LeakVerdict(True, True, None, f"leak check unavailable: {e}")
    if p >= threshold:
        return LeakVerdict(True, True, p, "hint gives away the fix")
    return LeakVerdict(True, False, p, "")

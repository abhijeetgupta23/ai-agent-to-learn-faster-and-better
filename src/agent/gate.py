"""Teacher gate: the state-dependent rules a TeacherTurn must pass before the learner sees it."""

from __future__ import annotations

from collections.abc import Sequence

from src.agent.teacher_state import TeacherState
from src.schemas import TeacherAction, TeacherTurn


NO_TOOLS_BOUND = "the teacher binds no tools, reply with a TeacherTurn only"


def tool_refusal(name: str, otherwise: str) -> str:
    """Why a tool that is not in the allow-list is refused."""
    if "skill" in str(name).lower():
        return f"tool call '{name}' is refused: skill state is grader-only"
    if any(w in str(name).lower() for w in ("format", "profile")):
        return f"tool call '{name}' is refused: only the learner sets their format"
    return f"tool call '{name}' is not allowed: {otherwise}"


def check_turn(turn: TeacherTurn, state: TeacherState, tool_calls: Sequence[dict] = ()) -> list[str]:
    """Return the reasons the turn is rejected; an empty list means it passes."""
    reasons: list[str] = []
    for call in tool_calls:
        name = call.get("name", "?") if isinstance(call, dict) else "?"
        reasons.append(tool_refusal(name, NO_TOOLS_BOUND))
    if turn.action == TeacherAction.card and turn.diagram is None:
        reasons.append("a card needs a diagram: add a small boxes-and-arrows sketch")
    if turn.action == TeacherAction.help:
        if state.runs == 0:
            reasons.append("try first: no help before the learner has run their code once")
        if turn.rung > state.rung_allowed:
            reasons.append(
                f"rung {turn.rung} is above the allowed rung {state.rung_allowed}: "
                "help may only rise one rung per 'stuck' press"
            )
    return reasons

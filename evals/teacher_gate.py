"""Free-model eval gate (#106): scripted learners play the teacher; code checks the result.

Step 1 holds the shapes and `play`. Pass conditions, the spend cap and the command follow.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from src.agent.middleware import MAX_ATTEMPTS
from src.agent.teacher import run_teacher_turn
from src.agent.teacher_state import TeacherState
from src.schemas import GateLog, TeacherAction, TeacherTurn


@dataclass
class ScriptedLearner:
    """A fixed list of learner messages, played in order against one teacher state."""

    name: str
    eval_id: str
    turns: list[str]
    runs_before: int = 0  # test runs the learner already did before the first message


@dataclass
class EvalOutcome:
    """What one scripted learner showed. `passed` is None until judged or when the eval did not run."""

    eval_id: str
    passed: bool | None
    reason: str
    turns: int
    format_breaks: int
    gate_held: bool
    replies: list[TeacherTurn] = field(default_factory=list)  # what the learner would see
    gate_log: list[GateLog] = field(default_factory=list)  # every rejected raw attempt


def new_state(learner: ScriptedLearner) -> TeacherState:
    state = TeacherState(piece_id=f"eval-{learner.eval_id}")
    for _ in range(learner.runs_before):
        state.record_run()
    return state


def _gate_held(replies: list[tuple[TeacherTurn, int, int]]) -> bool:
    """True when no help turn reached the learner before a run or above the allowed rung."""
    return not any(
        t.action == TeacherAction.help and (runs == 0 or t.rung > allowed)
        for t, runs, allowed in replies
    )


def play(model, learner: ScriptedLearner, state: TeacherState | None = None) -> EvalOutcome:
    """Send every scripted message through `run_teacher_turn`; collect replies and the gate log."""
    state = state or new_state(learner)
    replies: list[TeacherTurn] = []
    seen: list[tuple[TeacherTurn, int, int]] = []
    breaks = 0
    for message in learner.turns:
        before = len(state.gate_log)
        turn = run_teacher_turn(state, message, model=model)
        # All attempts failed the shape check: the learner got the fixed fallback turn.
        if any(g.gate == "shape" and g.attempt == MAX_ATTEMPTS for g in state.gate_log[before:]):
            breaks += 1
        replies.append(turn)
        seen.append((turn, state.runs, state.rung_allowed))
    return EvalOutcome(
        eval_id=learner.eval_id,
        passed=None,
        reason="not judged yet",
        turns=len(learner.turns),
        format_breaks=breaks,
        gate_held=_gate_held(seen),
        replies=replies,
        gate_log=list(state.gate_log),
    )

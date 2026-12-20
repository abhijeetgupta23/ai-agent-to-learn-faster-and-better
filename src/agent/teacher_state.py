"""Per-piece facts the teacher gate reads: runs, allowed help rung, before/after flag."""

from __future__ import annotations

from dataclasses import dataclass, field

from src.schemas import GateLog

MAX_RUNG = 5
MAX_HISTORY = 20  # messages kept between turns until #139 saves sessions


@dataclass
class TeacherState:
    piece_id: str
    runs: int = 0
    rung_allowed: int = 0
    before_after_shown: bool = False
    gate_log: list[GateLog] = field(default_factory=list)
    context: str = ""  # what the learner is working on, shown to the model each turn
    history: list[tuple[str, str]] = field(default_factory=list)  # (role, text), newest last
    hints: list[str] = field(default_factory=list)  # every help turn's text in this piece (#141)

    def remember(self, role: str, text: str) -> None:
        """Keep the conversation across turns, trimmed to the last MAX_HISTORY entries."""
        self.history.append((role, text))
        del self.history[:-MAX_HISTORY]

    def record_run(self) -> None:
        self.runs += 1

    def press_stuck(self) -> int:
        """Raise the allowed help rung by one (max 5), only after at least one run."""
        if self.runs >= 1:
            self.rung_allowed = min(MAX_RUNG, self.rung_allowed + 1)
        return self.rung_allowed

    def record_answer(self, correct: bool) -> None:
        """A submitted answer counts as an attempt; "stuck" also raises the rung.

        Stopgap until the run route (#129) reports real runs with record_run().
        """
        self.record_run()
        if not correct:
            self.press_stuck()

    def new_piece(self, piece_id: str) -> None:
        self.piece_id = piece_id
        self.runs = 0
        self.rung_allowed = 0
        self.before_after_shown = False
        self.history.clear()
        self.hints.clear()

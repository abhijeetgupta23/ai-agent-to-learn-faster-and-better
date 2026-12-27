"""Per-piece facts the teacher gate reads: runs, allowed help rung, before/after flag."""

from __future__ import annotations

from dataclasses import dataclass, field

import logging

from src.memory.evidence import EvidenceStore
from src.memory.patterns import starting_rung
from src.schemas import GateLog

log = logging.getLogger(__name__)

MAX_RUNG = 5
MAX_HISTORY = 20  # messages kept between turns (and in a saved session)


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
    user_id: str = ""  # who the evidence rows belong to; "" means no memory (nothing is saved)
    concept_ids: list[str] = field(default_factory=list)  # concepts the current piece teaches
    named_patterns: list[str] = field(default_factory=list)  # patterns the model named; shown only once counted
    format_choice: str = "picture_text"  # the learner's own pick (#154); only the format route sets it
    stage: str = "build"  # which stage skill applies (#186); "stuck" only during a stuck turn
    evidence: EvidenceStore | None = None  # default: the shared store dir, made on first use
    notes: str = ""  # this concept's part of a private course map, for the prompt only; never saved
    learned: str = ""  # this learner's part of their own graph (#304), read again each turn; never saved here
    unscored: tuple | None = None  # the last reply, waiting for giveaway.later_reply; never saved

    def to_dict(self) -> dict:
        """Plain facts for a saved session (#139). The evidence handle is not saved: it is made again on use."""
        return {
            "piece_id": self.piece_id,
            "runs": self.runs,
            "rung_allowed": self.rung_allowed,
            "before_after_shown": self.before_after_shown,
            "gate_log": [g.model_dump(mode="json") for g in self.gate_log],
            "context": self.context,
            "history": [[role, text] for role, text in self.history],
            "hints": list(self.hints),
            "user_id": self.user_id,
            "concept_ids": list(self.concept_ids),
            "named_patterns": list(self.named_patterns),
            "format_choice": self.format_choice,
            "stage": self.stage,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "TeacherState":
        return cls(
            piece_id=data["piece_id"],
            runs=data.get("runs", 0),
            rung_allowed=data.get("rung_allowed", 0),
            before_after_shown=data.get("before_after_shown", False),
            gate_log=[GateLog.model_validate(g) for g in data.get("gate_log", [])],
            context=data.get("context", ""),
            history=[(r, t) for r, t in data.get("history", [])],
            hints=list(data.get("hints", [])),
            user_id=data.get("user_id", ""),
            concept_ids=list(data.get("concept_ids", [])),
            named_patterns=list(data.get("named_patterns", [])),
            format_choice=data.get("format_choice", "picture_text"),
            stage=data.get("stage", "build"),
        )

    def store(self) -> EvidenceStore | None:
        """The evidence store, or None when there is no learner to remember."""
        if not self.user_id or not self.concept_ids:
            return None
        if self.evidence is None:
            self.evidence = EvidenceStore()
        return self.evidence

    def _save(self, write) -> None:
        """Run an evidence write; a disk problem is logged, never fatal to a turn."""
        store = self.store()
        if store is None:
            return
        try:
            write(store)
        except OSError:
            log.warning("could not save evidence row", exc_info=True)

    def remember(self, role: str, text: str) -> None:
        """Keep the conversation across turns, trimmed to the last MAX_HISTORY entries."""
        self.history.append((role, text))
        del self.history[:-MAX_HISTORY]

    def record_run(self, passed: int | None = None, total: int | None = None) -> None:
        """Count a run and save one dated run row; test counts only when a runner measured them."""
        self.runs += 1
        self._save(lambda s: s.add_run(self.user_id, self.piece_id, self.concept_ids, passed, total))

    def press_stuck(self) -> int:
        """Raise the allowed help rung by one (max 5), only after at least one run."""
        if self.runs >= 1:
            self.rung_allowed = min(MAX_RUNG, self.rung_allowed + 1)
            rung = max(1, self.rung_allowed)
            self.record_help(rung)
        return self.rung_allowed

    def record_help(self, rung: int) -> None:
        """Save one dated help row: the learner asked for help and got it at this rung."""
        self._save(lambda s: s.add_help(self.user_id, self.piece_id, self.concept_ids, rung))

    def record_answer(self, correct: bool) -> None:
        """A submitted answer counts as an attempt; "stuck" also raises the rung.

        Stopgap until the run route (#129) reports real runs with record_run().
        """
        # A self-reported answer is an attempt, never a measured test result (no counts).
        self.record_run()
        if not correct:
            self.press_stuck()

    def record_trap(self, family: str) -> None:
        """Save one dated trap row (the code saw the learner hit this trap family)."""
        self._save(lambda s: s.add_trap(self.user_id, self.piece_id, self.concept_ids, family))

    def record_pass(self) -> None:
        """A judge pass (#141): save a pass row and a check-in date per concept."""
        self._save(lambda s: s.add_pass(self.user_id, self.piece_id, self.concept_ids))

    def record_built_alone(self) -> None:
        """A clean rebuild (#133): evidence only, never a skill level."""
        self._save(lambda s: s.add_built_alone(self.user_id, self.piece_id, self.concept_ids))

    def new_piece(self, piece_id: str, concept_ids: list[str] | None = None) -> None:
        self.piece_id = piece_id
        if concept_ids is not None:
            self.concept_ids = list(concept_ids)
        self.runs = 0
        self.rung_allowed = 0
        store = self.store()
        if store is not None:
            self.rung_allowed = starting_rung(store.rows(self.user_id), self.concept_ids)
        self.before_after_shown = False
        self.stage = "build"
        self.history.clear()
        self.hints.clear()

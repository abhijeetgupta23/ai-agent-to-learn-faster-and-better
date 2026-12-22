"""Evidence the code saw about a learner: dated rows, a profile and teacher notes.

One append-only JSONL file per user, so a restart loses nothing. There is no
method here that writes skill state: only the grader may do that.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import ValidationError

from src.schemas import (
    DueCheckin,
    EvidenceRow,
    LearnerProfile,
    SavedPlacement,
    SavedQuestion,
    TeacherNote,
)

log = logging.getLogger(__name__)

_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def due_days() -> int:
    """Days from a pass to its check-in. A placeholder until measured."""
    return int(os.environ.get("EVIDENCE_DUE_DAYS", "14"))


def _piece_id(row: EvidenceRow) -> str:
    """Map lessons once saved the printed step object as the piece id (#221): use its concept."""
    if row.piece_id.startswith("step_number=") and row.concept_ids:
        return row.concept_ids[0]
    return row.piece_id


def _now() -> datetime:
    return datetime.now(timezone.utc)


class EvidenceStore:
    def __init__(self, root: str | None = None):
        root = root or os.environ.get("ADAPTIVE_LEARNING_STORE_DIR", "./data/store")
        self.root = Path(root)
        for d in ("evidence", "profiles", "notes", "checkins", "placements", "mastery"):
            (self.root / d).mkdir(parents=True, exist_ok=True)

    def _path(self, folder: str, user: str, ext: str) -> Path:
        # Readable prefix plus a digest of the full id, so "alice+demo" and "alice_demo"
        # never share a file.
        digest = hashlib.sha256(user.encode("utf-8")).hexdigest()[:16]
        return self.root / folder / f"{_SAFE.sub('_', user)}-{digest}.{ext}"

    # --- evidence rows ----------------------------------------------------

    def _append(self, row: EvidenceRow) -> None:
        with open(self._path("evidence", row.user_id, "jsonl"), "a", encoding="utf-8") as f:
            f.write(row.model_dump_json() + "\n")

    def add_run(self, user, piece, concepts, passed, total, at=None) -> None:
        self._append(
            EvidenceRow(user_id=user, kind="run", piece_id=piece, concept_ids=list(concepts),
                        at=at or _now(), tests_passed=passed, tests_total=total)
        )

    def add_help(self, user, piece, concepts, rung, at=None) -> None:
        self._append(
            EvidenceRow(user_id=user, kind="help", piece_id=piece, concept_ids=list(concepts),
                        at=at or _now(), rung=rung)
        )

    def add_trap(self, user, piece, concepts, family, at=None) -> None:
        self._append(
            EvidenceRow(user_id=user, kind="trap", piece_id=piece, concept_ids=list(concepts),
                        at=at or _now(), trap_family=family)
        )

    def add_pass(self, user, piece, concepts, at=None) -> None:
        """One pass row, plus one due row per concept, due_days() later."""
        at = at or _now()
        self._append(EvidenceRow(user_id=user, kind="pass", piece_id=piece,
                                 concept_ids=list(concepts), at=at))
        due_at = at + timedelta(days=due_days())
        for c in concepts:
            self._append(EvidenceRow(user_id=user, kind="due", piece_id=piece,
                                     concept_ids=[c], at=at, due_at=due_at))

    def add_built_alone(self, user, piece, concepts, at=None) -> None:
        """A clean rebuild (#133): every test passed, no tutor help, nothing copied."""
        self._append(EvidenceRow(user_id=user, kind="built_alone", piece_id=piece,
                                 concept_ids=list(concepts), at=at or _now()))

    def add_dispute(self, user, piece, concepts, turn_id, upheld, at=None) -> None:
        """A decided dispute (#134): `upheld` means the tutor's claim was wrong. No skill changes."""
        self._append(EvidenceRow(user_id=user, kind="dispute", piece_id=piece,
                                 concept_ids=list(concepts), at=at or _now(),
                                 turn_id=turn_id, milestone_id=piece, upheld=upheld))

    def add_checkin(self, user, piece, concepts, passed: bool, at=None) -> None:
        """A graded check-in (#135). Either result closes the due rows written before `at`.

        A miss schedules the next check-in, due_days() later, so the piece can still be learned:
        its milestone stays passed, so no new pass will ever write a due row for it."""
        at = at or _now()
        self._append(EvidenceRow(user_id=user, kind="checkin_pass" if passed else "checkin_missed",
                                 piece_id=piece, concept_ids=list(concepts), at=at))
        if passed:
            return
        later = at + timedelta(microseconds=1)  # written after the miss, so the miss doesn't close it
        for c in concepts:
            self._append(EvidenceRow(user_id=user, kind="due", piece_id=piece, concept_ids=[c],
                                     at=later, due_at=at + timedelta(days=due_days())))

    def add_placement(self, user, course_id, levels: dict[str, str], source, at=None) -> None:
        """Where each concept of a course starts (#209): one row per concept."""
        at = at or _now()
        for concept, level in levels.items():
            self._append(EvidenceRow(user_id=user, kind="placement", piece_id=course_id,
                                     concept_ids=[concept], at=at, level=level,
                                     course_id=course_id, source=source))

    def rows(self, user: str) -> list[EvidenceRow]:
        path = self._path("evidence", user, "jsonl")
        if not path.exists():
            return []
        out = []
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = EvidenceRow.model_validate_json(line)
            except ValidationError:
                log.warning("skipping bad evidence line %d for %s", n, user)
                continue
            if row.user_id == user:
                out.append(row)
        return out

    def due(self, user: str, now: datetime) -> list[str]:
        """Concepts whose latest due date has arrived and that were not passed again since."""
        latest: dict[str, datetime] = {}
        passes: dict[str, datetime] = {}
        for r in self.rows(user):
            for c in r.concept_ids:
                if r.kind == "due" and r.due_at and (c not in latest or r.due_at > latest[c]):
                    latest[c] = r.due_at
                elif r.kind == "pass" and (c not in passes or r.at > passes[c]):
                    passes[c] = r.at
        return sorted(
            c for c, d in latest.items() if d <= now and not (c in passes and passes[c] > d)
        )

    # --- check-ins (#135) -------------------------------------------------

    def checkins(self, user: str, now: datetime) -> list[DueCheckin]:
        """One per piece with a due date that has arrived and no graded check-in since."""
        rows = self.rows(user)
        closed: dict[str, datetime] = {}
        for r in rows:
            if r.kind in ("checkin_pass", "checkin_missed"):
                piece = _piece_id(r)
                closed[piece] = max(r.at, closed.get(piece, r.at))
        due: dict[str, list[EvidenceRow]] = {}
        for r in rows:
            piece = _piece_id(r)
            if (r.kind == "due" and r.due_at and r.due_at <= now
                    and (piece not in closed or r.at > closed[piece])):
                due.setdefault(piece, []).append(r)
        return [DueCheckin(piece_id=piece,
                           concept_ids=sorted({c for r in found for c in r.concept_ids}),
                           due_at=min(r.due_at for r in found))
                for piece, found in due.items()]

    def save_question(self, user: str, question: SavedQuestion) -> None:
        with open(self._path("checkins", user, "jsonl"), "a", encoding="utf-8") as f:
            f.write(question.model_dump_json() + "\n")

    def saved_question(self, user: str, piece: str, due_at: datetime) -> str | None:
        """The question already written for this due date; a later due date has none yet."""
        path = self._path("checkins", user, "jsonl")
        if not path.exists():
            return None
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                saved = SavedQuestion.model_validate_json(line)
            except ValidationError:
                log.warning("skipping bad check-in line for %s", user)
                continue
            if saved.piece_id == piece and saved.due_at == due_at:
                return saved.question
        return None

    # --- placement questions (#209) ---------------------------------------

    def placed(self, user: str, course_id: str) -> bool:
        """Answered or skipped: the placement rows are the record."""
        return any(r.kind == "placement" and r.course_id == course_id for r in self.rows(user))

    def save_placement(self, user: str, placement: SavedPlacement) -> None:
        with open(self._path("placements", user, "jsonl"), "a", encoding="utf-8") as f:
            f.write(placement.model_dump_json() + "\n")

    def saved_placement(self, user: str, course_id: str) -> SavedPlacement | None:
        """The latest questions written for this course, or None."""
        path = self._path("placements", user, "jsonl")
        if not path.exists():
            return None
        found = None
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                saved = SavedPlacement.model_validate_json(line)
            except ValidationError:
                log.warning("skipping bad placement line for %s", user)
                continue
            if saved.course_id == course_id:
                found = saved
        return found

    # --- profile ----------------------------------------------------------

    def save_profile(self, user: str, profile: LearnerProfile) -> None:
        self._path("profiles", user, "json").write_text(profile.model_dump_json(indent=2), encoding="utf-8")

    def load_profile(self, user: str) -> LearnerProfile | None:
        path = self._path("profiles", user, "json")
        if not path.exists():
            return None
        try:
            return LearnerProfile.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError:
            log.warning("bad profile file for %s", user)
            return None

    # --- teacher notes (hunches) -------------------------------------------

    def add_note(self, user: str, text: str, at=None) -> None:
        note = TeacherNote(text=text, at=at or _now())
        with open(self._path("notes", user, "jsonl"), "a", encoding="utf-8") as f:
            f.write(note.model_dump_json() + "\n")

    def notes(self, user: str, last: int = 5) -> list[TeacherNote]:
        path = self._path("notes", user, "jsonl")
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(TeacherNote.model_validate_json(line))
            except ValidationError:
                log.warning("skipping bad note line for %s", user)
        return out[-last:] if last > 0 else []

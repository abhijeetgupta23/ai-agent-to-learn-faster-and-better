"""Counted patterns and the starting help rung, both from measured evidence.

A pattern the model names counts only if the code saw it enough times. Prior
knowledge is read from rows, never from what the learner says.
"""

from __future__ import annotations

import os
from collections import Counter

from src.schemas import EvidenceRow, PlacementLevel, PriorLevel

# Placeholders until measured with real learners (see docs/PARKED.md).
_RUNG_BY_LEVEL: dict[str, int] = {"none": 2, "seen": 1, "used": 0}


def pattern_min_count() -> int:
    return int(os.environ.get("PATTERN_MIN_COUNT", "2"))


def count_patterns(rows: list[EvidenceRow]) -> dict[str, int]:
    """How many trap rows each trap family has."""
    return dict(Counter(r.trap_family for r in rows if r.kind == "trap" and r.trap_family))


def usable_patterns(named: list[str], counts: dict[str, int]) -> list[str]:
    """Keep only named patterns whose counted evidence reaches the minimum."""
    need = max(pattern_min_count(), 1)
    return [n for n in named if counts.get(n, 0) >= need]


def prior_level(rows: list[EvidenceRow], concept: str) -> PriorLevel:
    """used = all tests passed or a pass row; seen = any other row; none = no rows.
    A placement (#209) is an answer to a question, not work seen, so it counts as no row."""
    mine = [r for r in rows if concept in r.concept_ids and r.kind != "placement"]
    if not mine:
        return "none"
    for r in mine:
        if r.kind == "pass":
            return "used"
        if r.kind == "run" and r.tests_total and r.tests_passed == r.tests_total:
            return "used"
    return "seen"


def placement_levels(rows: list[EvidenceRow], course_id: str) -> dict[str, PlacementLevel]:
    """Where each concept of a course was placed before milestone 1 (#209); empty if never asked."""
    return {c: r.level for r in rows
            if r.kind == "placement" and r.course_id == course_id and r.level
            for c in r.concept_ids}


def placement_rung(levels: dict[str, PlacementLevel], concepts: list[str]) -> int | None:
    """A course milestone's starting rung: point (2) if any concept is new, else ask (1).
    None when the learner was never placed, so today's start applies."""
    if not levels:
        return None
    return 2 if any(levels.get(c) == "new" for c in concepts) else 1


def starting_rung(rows: list[EvidenceRow], concepts: list[str]) -> int:
    """Least help to start with: the lowest rung over the piece's concepts."""
    if not concepts:
        return _RUNG_BY_LEVEL["none"]
    return min(_RUNG_BY_LEVEL[prior_level(rows, c)] for c in concepts)

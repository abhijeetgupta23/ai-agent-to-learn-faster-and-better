"""Every finished play of a game (#323): which game, which board, what was done and which mistakes were made.

One append-only file per learner. A line holds the board's number and the moves, so a play can be played back and judged
again (docs/visual/window-engine.js), and one game can be compared with another on the same topic later.
"""

from __future__ import annotations

import logging

from pydantic import ValidationError

from src.memory.evidence import EvidenceStore
from src.memory.learner_graph import keeps
from src.schemas import GamePlay

log = logging.getLogger(__name__)
MAX_READ = 2000  # newest lines read per learner


def _path(user: str):
    store = EvidenceStore()
    (store.root / "plays").mkdir(parents=True, exist_ok=True)
    return store._path("plays", user, "jsonl")


def add(user: str, play: GamePlay) -> bool:
    """False when it isn't kept: a shared demo learner, or a play that is there already (the page sends again after a lost answer)."""
    if not keeps(user) or any(p.id == play.id for p in read(user)):
        return False
    with open(_path(user), "a", encoding="utf-8") as f:
        f.write(play.model_dump_json(exclude_defaults=True) + "\n")
    return True


def read(user: str) -> list[GamePlay]:
    try:
        lines = _path(user).read_text(encoding="utf-8").splitlines() if keeps(user) else []
    except OSError:
        return []
    out = []
    for line in lines[-MAX_READ:]:
        try:
            out.append(GamePlay.model_validate_json(line))
        except ValidationError:
            log.warning("skipping a bad line in a learner's plays")
    return out

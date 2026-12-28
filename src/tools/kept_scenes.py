"""First scenes that passed every check, kept for the next new learner who starts with the same idea (#325).

A new learner waits for the first scene, and nothing in it is about them: it is written from the topic's own material, the
idea and the level. So the first good one is used again, and only the later scenes are written fresh. The key holds the
hash of the material, so a scene made from someone's own text is only ever shown to someone who brought that same text.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

from src import course_graph
from src.schemas import ConceptNode, FirstTry, KeptScene, PlayPlan
from src.tools import play as play_tool
from src.tools import play_review

log = logging.getLogger(__name__)


def _path(source_hash: str, concept: ConceptNode, level: int) -> Path:
    # New words for the writers, the reviewer or a new course map make new scenes: an old one was not checked against them.
    rules = [play_tool.PLAY_SYSTEM, play_tool.FIRST_TRY, play_review.PLAN_SYSTEM, play_review.REVIEW_SYSTEM]
    key = json.dumps([source_hash, concept.concept_id, concept.name, concept.description, level, rules, course_graph.version()])
    return Path(os.environ.get("ADAPTIVE_LEARNING_STORE_DIR", "./data/store")) / "first_scenes" / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}.json"


def find(source_hash: str, concept: ConceptNode, level: int) -> KeptScene | None:
    try:
        return KeptScene.model_validate_json(_path(source_hash, concept, level).read_text(encoding="utf-8"))
    except OSError:
        return None
    except ValueError:  # an older form
        log.warning("a kept first scene doesn't fit the form any more")
        return None


def drop(source_hash: str, concept: ConceptNode, level: int) -> None:
    """Its plan gave the last learner no later scenes: the next one gets a new game."""
    try:
        _path(source_hash, concept, level).unlink(missing_ok=True)
    except OSError:
        log.warning("a kept first scene could not be dropped", exc_info=True)


def keep(source_hash: str, concept: ConceptNode, level: int, plan: PlayPlan, play: FirstTry, from_map: bool) -> None:
    """Never an error for the lesson. The file appears whole or not at all."""
    try:
        path = _path(source_hash, concept, level)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(f".{os.getpid()}.{id(play)}.part")
        part.write_text(KeptScene(plan=plan, play=play.model_dump(mode="json"), from_map=from_map).model_dump_json(), encoding="utf-8")
        part.replace(path)
    except (OSError, ValueError):
        log.warning("a first scene could not be kept", exc_info=True)

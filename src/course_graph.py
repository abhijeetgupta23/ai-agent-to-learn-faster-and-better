"""The private map of a course: its topics, what people get wrong in each, and how to catch it.

It never lives in this public repo or in anything a page receives. The owner uploads it on /admin, it is kept on the
server's own disk, and only a tutor's prompt reads it. `copied` is the gate that keeps its wording out of a reply.
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Literal

from pydantic import BaseModel, Field, ValidationError

MAX_BYTES = 1_000_000
RUN = 6  # this many words in a row from the map is a copy
_lock = threading.Lock()


class Mistake(BaseModel):  # fields the tutor has no use for are dropped
    belief: str = Field(min_length=1, max_length=400)
    goes_wrong: str = Field(default="", max_length=600)
    ask: str = Field(default="", max_length=400)
    caught_by: str = Field(default="", max_length=400)
    status: Literal["seen", "reported", "guess"] = "guess"


class Why(BaseModel):
    text: str = Field(default="", max_length=600)


class How(BaseModel):
    teach: str = Field(default="", max_length=600)
    build: str = Field(default="", max_length=600)


class Topic(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9-]{1,60}$")
    name: str = Field(min_length=1, max_length=120)
    idea: str = Field(default="", max_length=600)
    rooms: list[str] = Field(default_factory=list, max_length=20)
    needs: list[str] = Field(default_factory=list, max_length=20)
    why_it_matters: Why = Field(default_factory=Why)
    how: How = Field(default_factory=How)
    mistakes: list[Mistake] = Field(default_factory=list, max_length=30)


class CourseGraph(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9-]{1,60}$")
    name: str = Field(min_length=1, max_length=120)
    made: str = Field(default="", max_length=40)
    topics: list[Topic] = Field(min_length=1, max_length=300)


def _folder() -> Path:
    return Path(os.environ.get("ADAPTIVE_LEARNING_STORE_DIR", "./data/store")) / "course_maps"  # not graphs/: GET /graphs reads and serves that one


def _about(graph: CourseGraph, saved: float) -> dict:
    """What the owner's panel shows: counts, never the content."""
    return {"id": graph.id, "name": graph.name, "made": graph.made, "topics": len(graph.topics),
            "mistakes": sum(len(t.mistakes) for t in graph.topics),
            "saved": datetime.fromtimestamp(saved, timezone.utc).isoformat()}


def save(raw: bytes) -> dict:
    """Check an uploaded map and keep it. Raises ValueError, without the map's words in it."""
    try:
        graph = CourseGraph.model_validate_json(raw)
    except ValidationError as e:
        where = "; ".join(".".join(map(str, x["loc"])) or "the file" for x in e.errors()[:3])
        raise ValueError(f"not a course map: look at {where}") from None
    folder = _folder()
    folder.mkdir(parents=True, exist_ok=True)
    path, part = folder / f"{graph.id}.json", folder / f"{uuid.uuid4().hex}.part"
    part.write_text(graph.model_dump_json(), encoding="utf-8")
    part.replace(path)  # a reader sees the old map or the new one, never half
    return _about(graph, path.stat().st_mtime)


_read: dict[Path, tuple[int, CourseGraph]] = {}


def load(course: str) -> CourseGraph | None:
    """The saved map, or None: a lesson works without one."""
    path = _folder() / f"{course}.json"
    try:
        stamp = path.stat().st_mtime_ns
        with _lock:
            if path not in _read or _read[path][0] != stamp:
                _read[path] = (stamp, CourseGraph.model_validate_json(path.read_bytes()))
            return _read[path][1]
    except (OSError, ValueError):
        return None


def saved() -> list[dict]:
    found = [(load(p.stem), p) for p in sorted(_folder().glob("*.json"))]
    return [_about(graph, path.stat().st_mtime) for graph, path in found if graph]


def for_room(course: str, room: str) -> str:
    """The part of the map one room's tutor may read, as JSON; "" when there is none."""
    graph = load(course)
    topics = [t for t in graph.topics if room in t.rooms] if graph else []
    return json.dumps([t.model_dump(exclude={"id", "rooms", "needs"}) for t in topics], ensure_ascii=False) if topics else ""


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower().replace("’", "").replace("'", ""))


def _texts(part) -> Iterator[str]:
    if isinstance(part, str):
        yield part
    elif isinstance(part, (dict, list)):
        for inner in part.values() if isinstance(part, dict) else part:
            yield from _texts(inner)


def copied(say: str, private: str) -> bool:
    """Does `say` repeat a run of words from the map?"""
    if not private:
        return False
    said = _words(say)
    runs = {tuple(said[i:i + RUN]) for i in range(len(said) - RUN + 1)}
    for text in _texts(json.loads(private)):
        held = _words(text)
        if any(tuple(held[i:i + RUN]) in runs for i in range(len(held) - RUN + 1)):
            return True
    return False


def for_concept(name: str, description: str = "") -> str:
    return ""  # STAND-IN: the real one comes from the course map branch

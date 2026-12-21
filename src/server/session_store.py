"""Saved sessions (#139): one row per session in a SQLite file on the data volume.

A store is used like a dict: store[sid] = session, store.get(sid), sid in store.
Sessions hold objects that are not plain data (TeacherState, pydantic models, the
MemoryStore handle), so they go through a small tagged-JSON codec. Only plain facts
are written; the MemoryStore handle is made again on load. Any database problem
raises StoreUnavailable, which the routes turn into a 503.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel

import src.schemas as schemas
from src.agent.teacher_state import TeacherState
from src.memory.store import MemoryStore


class StoreUnavailable(Exception):
    """The session database could not be read or written."""


# ---- codec -------------------------------------------------------------------

_TAG = "__t"


def _encode(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, TeacherState):
        return {_TAG: "teacher_state", "d": _encode(obj.to_dict())}
    if isinstance(obj, BaseModel):
        known = getattr(schemas, type(obj).__name__, None)
        if known is not type(obj):  # e.g. an SDK message block: saved as a plain dict, which the API accepts back
            return {k: _encode(v) for k, v in obj.model_dump(mode="json").items()}
        return {_TAG: "model", "cls": type(obj).__name__, "d": obj.model_dump(mode="json")}
    if isinstance(obj, MemoryStore):
        return {_TAG: "memory_store"}
    if isinstance(obj, tuple):
        return {_TAG: "tuple", "d": [_encode(x) for x in obj]}
    if isinstance(obj, (list, set)):
        return [_encode(x) for x in obj]
    if isinstance(obj, datetime):
        return {_TAG: "datetime", "d": obj.isoformat()}
    if isinstance(obj, dict):
        return {str(k): _encode(v) for k, v in obj.items()}
    raise TypeError(f"cannot save a {type(obj).__name__} in a session")


def _decode(obj: Any) -> Any:
    if isinstance(obj, list):
        return [_decode(x) for x in obj]
    if not isinstance(obj, dict):
        return obj
    tag = obj.get(_TAG)
    if tag == "teacher_state":
        return TeacherState.from_dict(_decode(obj["d"]))
    if tag == "model":
        cls = getattr(schemas, obj["cls"], None)
        if not (isinstance(cls, type) and issubclass(cls, BaseModel)):
            raise ValueError(f"unknown saved model: {obj['cls']}")
        return cls.model_validate(obj["d"])
    if tag == "memory_store":
        return MemoryStore()
    if tag == "tuple":
        return tuple(_decode(x) for x in obj["d"])
    if tag == "datetime":
        return datetime.fromisoformat(obj["d"])
    return {k: _decode(v) for k, v in obj.items()}


def dumps(session: dict) -> str:
    return json.dumps(_encode(session))


def loads(text: str) -> dict:
    return _decode(json.loads(text))


def _piece_of(session: dict) -> str:
    ts = session.get("teacher_state")
    return getattr(ts, "piece_id", "") or ""


def _updated_at(session: dict) -> str:
    return str(session.get("updated_at") or datetime.now(timezone.utc).isoformat())


# ---- stores ------------------------------------------------------------------


class SessionStore:
    """Base: the mapping interface, built on get/put/delete/list_for."""

    def get(self, session_id: str) -> dict | None:
        raise NotImplementedError

    def put(self, session_id: str, session: dict) -> None:
        raise NotImplementedError

    def ping(self) -> None:
        """Cheap check that saving works; raises StoreUnavailable when it does not."""

    def delete(self, session_id: str) -> None:
        raise NotImplementedError

    def list_for(self, user_id: str) -> list[str]:
        raise NotImplementedError

    def __getitem__(self, session_id: str) -> dict:
        session = self.get(session_id)
        if session is None:
            raise KeyError(session_id)
        return session

    def __setitem__(self, session_id: str, session: dict) -> None:
        self.put(session_id, session)

    def __delitem__(self, session_id: str) -> None:
        if self.get(session_id) is None:
            raise KeyError(session_id)
        self.delete(session_id)

    def __contains__(self, session_id: object) -> bool:
        return isinstance(session_id, str) and self.get(session_id) is not None

    def pop(self, session_id: str, default: Any = None) -> Any:
        session = self.get(session_id)
        if session is None:
            return default
        self.delete(session_id)
        return session


class MemorySessionStore(SessionStore):
    """For tests: same codec as the database, so what comes back is what a restart would give."""

    def __init__(self) -> None:
        self._rows: dict[str, tuple[str, str]] = {}  # sid -> (user_id, json)
        self._lock = threading.Lock()

    def get(self, session_id: str) -> dict | None:
        with self._lock:
            row = self._rows.get(session_id)
        return None if row is None else loads(row[1])

    def put(self, session_id: str, session: dict) -> None:
        text = dumps(session)
        with self._lock:
            self._rows[session_id] = (str(session.get("user_id") or ""), text)

    def delete(self, session_id: str) -> None:
        with self._lock:
            self._rows.pop(session_id, None)

    def list_for(self, user_id: str) -> list[str]:
        with self._lock:
            return [sid for sid, (uid, _) in self._rows.items() if uid == user_id]


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    course     TEXT NOT NULL,
    piece      TEXT NOT NULL,
    state      TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""


class SqliteSessionStore(SessionStore):
    """One SQLite file. A connection per call (cheap, thread-safe); one transaction per put.

    path=None follows the environment at call time, so tests can point it at a temp dir.
    """

    def __init__(self, path: str | os.PathLike | None = None) -> None:
        self._path = path

    def _file(self) -> Path:
        if self._path is not None:
            return Path(self._path)
        explicit = os.environ.get("ADAPTIVE_LEARNING_SESSION_DB")
        if explicit:
            return Path(explicit)
        root = os.environ.get("ADAPTIVE_LEARNING_STORE_DIR", "./data/store")
        return Path(root) / "sessions.sqlite"

    def _connect(self) -> sqlite3.Connection:
        path = self._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=5)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(_SCHEMA)
        return conn

    def _run(self, fn):
        try:
            conn = self._connect()
            try:
                with conn:  # one transaction
                    return fn(conn)
            finally:
                conn.close()
        except (sqlite3.Error, OSError) as e:
            raise StoreUnavailable(str(e)) from e

    def ping(self) -> None:
        self._run(lambda c: c.execute("SELECT 1").fetchone())

    def get(self, session_id: str) -> dict | None:
        row = self._run(
            lambda c: c.execute("SELECT state FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        )
        return None if row is None else loads(row[0])

    def put(self, session_id: str, session: dict) -> None:
        text = dumps(session)
        args = (
            session_id,
            str(session.get("user_id") or ""),
            str(session.get("domain_id") or ""),
            _piece_of(session),
            text,
            _updated_at(session),
        )
        self._run(lambda c: c.execute(
            "INSERT OR REPLACE INTO sessions (session_id, user_id, course, piece, state, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)", args))

    def delete(self, session_id: str) -> None:
        self._run(lambda c: c.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,)))

    def list_for(self, user_id: str) -> list[str]:
        rows = self._run(lambda c: c.execute(
            "SELECT session_id FROM sessions WHERE user_id = ? ORDER BY updated_at", (user_id,)).fetchall())
        return [r[0] for r in rows]


def store_from_env() -> SessionStore:
    """The default store: a SQLite file under the store dir; ':memory:' gives the test store."""
    if os.environ.get("ADAPTIVE_LEARNING_SESSION_DB") == ":memory:":
        return MemorySessionStore()
    return SqliteSessionStore()


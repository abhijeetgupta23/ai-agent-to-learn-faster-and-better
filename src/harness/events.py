"""
Failure events (#196): every hidden failure is written down with its real reason and a trace id.

One row per failure in `<store>/events.sqlite`, plus one JSON line on stdout. `/health` counts
the `failed` rows the error log (src/server/errors.py) does not already have.

Unlike the error log this keeps the error's message, because the real reason is the point. It is
redacted, secret environment values are blanked, and it is cut short. A session id is only ever
stored as a short hash.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import ValidationError

from src.harness import tracing
from src.harness.retry import ExternalCallError, host_message, out_of_credit, refusal
from src.redact import redact

OUTCOMES = ("failed", "fallback")  # did not get what they asked for / got a weaker substitute
KEEP_DAYS = 30
MAX_DETAIL = 300
_COLUMNS = ("at", "trace_id", "session", "path", "step", "outcome", "reason", "detail", "ms")
_SESSION_PATH = re.compile(r"^/agent/sessions/(?!start_stream(?:/|$))([^/]+)")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY,
    at       TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    session  TEXT NOT NULL,
    path     TEXT NOT NULL,
    step     TEXT NOT NULL,
    outcome  TEXT NOT NULL,
    reason   TEXT NOT NULL,
    detail   TEXT NOT NULL,
    ms       INTEGER,
    counted  INTEGER NOT NULL DEFAULT 0  -- 1: the error log has this request, so /health skips it
)
"""

_ALERTS = "CREATE TABLE IF NOT EXISTS alerts (key TEXT PRIMARY KEY, at TEXT NOT NULL)"


def _ago(**delta) -> str:
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat(timespec="microseconds")


# Fallbacks that did not weaken the reply: a page's report, and a wrong tool call (asked
# again), the scorer that runs after the reply, an alert that could not be sent, and a lesson
# that came without its game (it has its own mark in the panel).
NOT_A_BACKUP = ("browser", "teacher_tool", "giveaway_score", "discord_alert", "game")
OUT_OF_CREDIT = "OutOfCredit"  # a reason ends with it: "ClaudeOutOfCredit" (#288)


class EventStore:
    """One SQLite file, a connection per call. A database problem is swallowed: recording a
    failure must never cause one."""

    def __init__(self, path: str | os.PathLike) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _run(self, fn, default=None):
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(self.path, timeout=5)
                try:
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute(_SCHEMA)
                    with conn:  # one transaction
                        return fn(conn)
                finally:
                    conn.close()
        except (sqlite3.Error, OSError):
            return default

    def add(self, row: dict) -> None:
        values = [row.get(c) for c in _COLUMNS] + [int(bool(row.get("counted")))]

        def write(c):
            c.execute(f"INSERT INTO events ({', '.join(_COLUMNS)}, counted) "
                      f"VALUES ({', '.join('?' * len(values))})", values)
            c.execute("DELETE FROM events WHERE at < ?", (_ago(days=KEEP_DAYS),))

        self._run(write)

    def recent(self, limit: int = 100, outcome: str | None = None, trace_id: str | None = None) -> list[dict]:
        """Newest first."""
        wanted = {k: v for k, v in (("outcome", outcome), ("trace_id", trace_id)) if v is not None}
        where = f"WHERE {' AND '.join(f'{k} = ?' for k in wanted)} " if wanted else ""
        query = f"SELECT {', '.join(_COLUMNS)} FROM events {where}ORDER BY id DESC LIMIT ?"
        found = self._run(lambda c: c.execute(query, (*wanted.values(), limit)).fetchall(), [])
        return [dict(zip(_COLUMNS, r)) for r in found]

    def since(self, at: str) -> list[dict]:
        """Rows from `at` (ISO time) on, oldest first."""
        query = f"SELECT {', '.join(_COLUMNS)} FROM events WHERE at >= ? ORDER BY at, id"
        found = self._run(lambda c: c.execute(query, (at,)).fetchall(), [])
        return [dict(zip(_COLUMNS, r)) for r in found]

    def trace_outcomes(self) -> list[tuple[str, str]]:
        """Each (trace id, outcome) once, without fallbacks that are not a weaker reply."""
        return self._run(lambda c: c.execute(
            f"SELECT DISTINCT trace_id, outcome FROM events WHERE NOT (outcome = 'fallback' "
            f"AND step IN ({', '.join('?' * len(NOT_A_BACKUP))}))", NOT_A_BACKUP).fetchall(), [])

    def with_step(self, step: str, trace_ids: list[str]) -> set[str]:
        """Those of these requests that saved a row for this step."""
        return {t for (t,) in self._run(lambda c: c.execute(
            "SELECT DISTINCT trace_id FROM events WHERE step = ? AND trace_id IN (SELECT value FROM json_each(?))",
            (step, json.dumps(trace_ids))).fetchall(), [])}

    def spent_credit(self) -> list[tuple[str, str]]:
        """(reason, newest time) of each account that ran out, for as long as rows are kept."""
        return self._run(lambda c: c.execute(
            "SELECT reason, MAX(at) FROM events WHERE reason LIKE ? GROUP BY reason ORDER BY 2 DESC",
            (f"%{OUT_OF_CREDIT}",)).fetchall(), [])

    def last_failed_at(self) -> str | None:
        return self._run(lambda c: c.execute(
            "SELECT MAX(at) FROM events WHERE outcome = 'failed'").fetchone()[0])

    def count_failed_since(self, hours: float) -> int:
        """`failed` rows the error log does not already have."""
        return self._run(lambda c: c.execute(
            "SELECT COUNT(*) FROM events WHERE outcome = 'failed' AND counted = 0 AND at >= ?",
            (_ago(hours=hours),)).fetchone()[0], 0)

    def claim_alert(self, key: str, quiet_minutes: float | None = None) -> bool | None:
        """True if this alert may go out: never sent, or last sent over `quiet_minutes` ago.
        The claim is atomic. None: the file could not be used, so nobody knows."""
        def claim(c):
            c.execute(_ALERTS)
            again = "" if quiet_minutes is None else " DO UPDATE SET at = excluded.at WHERE at <= ?"
            params = (key, _ago()) + (() if quiet_minutes is None else (_ago(minutes=quiet_minutes),))
            return c.execute("INSERT INTO alerts (key, at) VALUES (?, ?) "
                             f"ON CONFLICT (key){again or ' DO NOTHING'}", params).rowcount == 1

        return self._run(claim)

    def release_alert(self, key: str) -> None:
        self._run(lambda c: c.execute("DELETE FROM alerts WHERE key = ?", (key,)))

    def mark_counted(self, trace_id: str) -> None:
        self._run(lambda c: c.execute("UPDATE events SET counted = 1 WHERE trace_id = ?", (trace_id,)))


def _default_path() -> Path:
    return Path(os.environ.get("ADAPTIVE_LEARNING_STORE_DIR", "./data/store")) / "events.sqlite"


EVENTS = EventStore(_default_path())

# Called with (row, refused) after each `failed` row. The server sets it (src/server/alerts.py).
on_failed = None


# ---- the current request -----------------------------------------------------


@dataclass
class _Scope:
    """Mutable on purpose: worker threads and stream steps run in copies of the context, and
    what one of them notes here must be seen by the others."""

    trace_id: str
    path: str = ""
    session: str = ""
    failed: bool = False  # a `failed` row was recorded for this request
    logged: bool = False  # the error log has this request


_SCOPE: contextvars.ContextVar[_Scope | None] = contextvars.ContextVar("event_scope", default=None)


@contextmanager
def scope(trace_id: str | None = None, path: str = "", session_id: str = ""):
    """Set the trace id (new when not given), path and session for everything inside."""
    in_path = _SESSION_PATH.match(path)
    if in_path:  # keep the session id out of the saved path
        session_id = session_id or in_path.group(1)
        path = "/agent/sessions/{id}" + path[in_path.end():]
    session = hashlib.sha256(session_id.encode()).hexdigest()[:12] if session_id else ""
    token = _SCOPE.set(_Scope(trace_id or uuid.uuid4().hex, path[:200], session))
    try:
        yield
    finally:
        _SCOPE.reset(token)


def trace_id() -> str:
    current = _SCOPE.get()
    return current.trace_id if current else ""


def failed_recorded() -> bool:
    """True once this request has a `failed` row, so one failure does not give two."""
    current = _SCOPE.get()
    return bool(current and current.failed)


def counted_by_error_log() -> None:
    """The error log has this request: its events must not be counted again."""
    current = _SCOPE.get()
    if current:
        current.logged = True
        EVENTS.mark_counted(current.trace_id)


# ---- recording ---------------------------------------------------------------


def _clean(detail: str) -> str:
    return redact(tracing.blank_secrets(detail)).text[:MAX_DETAIL]  # cut last, so a half-cut secret can't slip through


def record(step: str, outcome: str, reason: str, detail: str = "", ms: int | None = None,
           refused: dict | None = None) -> None:
    """Write one JSON line to stdout, save one row and mark the current span. `refused`: who
    refused a call and with which code (retry.refusal), for the span only."""
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {OUTCOMES}, not {outcome!r}")
    current = _SCOPE.get() or _Scope("")
    row = {
        "at": _ago(), "trace_id": current.trace_id, "session": current.session, "path": current.path,
        "step": step, "outcome": outcome, "reason": reason, "detail": _clean(detail), "ms": ms,
    }
    if outcome == "failed":
        current.failed = True
    # No detail: it can hold a provider's text.
    tracing.add_event("failure", {"step": step, "outcome": outcome, "reason": reason, **(refused or {})})
    print(json.dumps(row), flush=True)
    EVENTS.add({**row, "counted": current.logged})
    # Spent credit is told even when a backup hid it: only the owner can fix it.
    if on_failed and (outcome == "failed" or reason.endswith(OUT_OF_CREDIT)):
        on_failed(row, refused)


def _root(exc: BaseException) -> BaseException:
    """The real error under the wrappers."""
    seen: set[int] = set()
    while id(exc) not in seen:
        seen.add(id(exc))
        grouped = getattr(exc, "exceptions", None)  # an ExceptionGroup (no builtin on 3.10)
        if isinstance(grouped, (tuple, list)) and grouped:
            exc = grouped[0]
        elif isinstance(exc, ExternalCallError) and exc.cause is not None:
            exc = exc.cause
        elif exc.__cause__ is not None:
            exc = exc.__cause__
        else:
            break
    return exc


def failure(step: str, outcome: str, exc: BaseException) -> None:
    """`record`, with the reason and detail taken from an exception."""
    root = _root(exc)
    if isinstance(root, ValidationError):  # its message quotes model output
        detail = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['type']}" for err in root.errors())
    else:
        detail = str(root)
    refused, said = refusal(root), host_message(root)
    if said:
        detail = f"{detail} ({refused.get('refused_by', 'host')}: {said})"
    spent = out_of_credit(root)
    record(step, outcome, f"{spent}{OUT_OF_CREDIT}" if spent else type(root).__name__, detail, refused=refused)

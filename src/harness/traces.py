"""
Saved steps for the private panel (#198): the same spans tracing sends away, kept on our disk.
Also the "gave away the answer" score of a reply (#199).

One SQLite file, `<store>/traces.sqlite`, 30 days. Only a span's ids, name, times and the
attributes on tracing's allow list are saved; the text LangSmith gets is never saved here.
A database problem loses the step and nothing else.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

from src.harness import tracing

KEEP_DAYS = 30
TIMEOUT_S = 1
DAY_NS = 24 * 3600 * 10**9

# What a learner does, by route template: the only requests the panel lists. All are POSTs.
ACTIONS = {
    "/agent/sessions/{session_id}/tutor": "Asked the tutor",
    "/agent/sessions/{session_id}/action": "Ran their code",
    "/agent/sessions/{session_id}/submit": "Submitted for review",
    "/agent/sessions/{session_id}/rebuild": "Started or left a rebuild",
    "/agent/sessions/{session_id}/dispute": "Disputed a tutor message",
    "/agent/sessions/{session_id}/respond_stream": "Answered a lesson",
    "/agent/sessions/{session_id}/format": "Changed the format",
    "/agent/checkins/{piece_id}/question": "Opened a check-in",
    "/agent/checkins/{piece_id}/answer": "Answered a check-in",
    "/learner/graph/answer": "Corrected what we know about them",
    "/agent/sessions/start_stream": "Started a map lesson",
    "/courses/{course_id}/sessions": "Started a course",
    "/courses/{course_id}/placement/questions": "Opened the placement questions",
    "/courses/{course_id}/placement/answers": "Answered or skipped placement",
    "/lab/tutor": "Asked the robot tutor",
    "/desk/open": "Opened the cake shop",
    "/shift/start": "Started a night shift",
    "/shift/open": "Opened the night shop",
    "/shift/teacher": "Heard the night shift teacher",
    "/shift/read": "Typed a rule for the night shift",
    "/shift/partner": "Talked to the night shift partner",
    "/shift/grade": "Answered the night shift grader",
    "/shift/make": "Asked for a new night shift",
    "/street/walk": "Walked down the street",
    "/street/day": "Opened the shop on the street",
    "/street/teacher": "Talked to the teacher on the street",
    "/window/seen": "Opened the AI window games",
    "/window/play": "Finished an AI window game",
    "/gateway/v1/chat/completions": "Project code asked a model",
}

# `action`: the route of a learner's request on its root span, "" on every other span.
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS spans (
        trace_id TEXT NOT NULL,
        span_id  TEXT NOT NULL,
        parent_id TEXT NOT NULL,
        name     TEXT NOT NULL,
        start    INTEGER NOT NULL,  -- nanoseconds since 1970
        end      INTEGER NOT NULL,
        action   TEXT NOT NULL,
        status   INTEGER NOT NULL,
        outcome  TEXT NOT NULL,
        cost_usd REAL,
        attrs    TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS spans_trace ON spans (trace_id)",
    "CREATE INDEX IF NOT EXISTS spans_start ON spans (start)",
    "CREATE INDEX IF NOT EXISTS spans_actions ON spans (start, trace_id) WHERE action != ''",
    # "gave away the answer" per trace (#199); no text. `source`: "live" or "later".
    """CREATE TABLE IF NOT EXISTS scores (
        trace_id TEXT PRIMARY KEY,
        at       INTEGER NOT NULL,  -- nanoseconds since 1970
        score    REAL NOT NULL,
        source   TEXT NOT NULL
    )""",
)


def _prune(c) -> None:
    oldest = time.time_ns() - KEEP_DAYS * DAY_NS
    c.execute("DELETE FROM spans WHERE start < ?", (oldest,))
    c.execute("DELETE FROM scores WHERE at < ?", (oldest,))


class TraceStore:
    """A connection per call, like the failure events' store."""

    def __init__(self, path: str | os.PathLike) -> None:
        self.path = Path(path)
        self._setup = threading.Lock()

    def _run(self, fn, default=None):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path, timeout=TIMEOUT_S)
            try:
                # One at a time: SQLite does not wait for its turn here, so two first writes to a
                # new file would lose one.
                with self._setup:
                    conn.execute("PRAGMA journal_mode=WAL")
                    for statement in _SCHEMA:
                        conn.execute(statement)
                with conn:  # one transaction
                    return fn(conn)
            finally:
                conn.close()
        except (sqlite3.Error, OSError):
            return default

    def add_score(self, trace_id: str, score: float, source: str) -> None:
        """Keep one score a trace (a later one replaces it) and drop what is too old."""
        def write(c):
            c.execute("INSERT OR REPLACE INTO scores VALUES (?, ?, ?, ?)",
                      (trace_id, time.time_ns(), score, source))
            _prune(c)

        self._run(write)

    def add(self, rows: list[tuple]) -> bool:
        """Save one batch and drop what is too old. False when the database would not take it."""
        def write(c):
            c.executemany(f"INSERT INTO spans VALUES ({', '.join('?' * 11)})", rows)
            _prune(c)
            return True

        return self._run(write, False)

    def query(self, sql: str, params=()) -> list[tuple]:
        """The rows of one SELECT, or none when the database cannot be read."""
        return self._run(lambda c: c.execute(sql, params).fetchall(), [])


def _default_path() -> Path:
    return Path(os.environ.get("ADAPTIVE_LEARNING_STORE_DIR", "./data/store")) / "traces.sqlite"


TRACES = TraceStore(_default_path())


def _row(span) -> tuple | None:
    """None for a request that is not worth keeping: the health check alone runs every 30 s."""
    attrs = {k: v for k, v in (span.attributes or {}).items() if k in tracing.ATTRIBUTES}
    parent = format(span.parent.span_id, "016x") if span.parent else ""
    action, status = "", 0
    if not parent and "http.request.method" in attrs:  # the root span of a request
        route = attrs.get("http.route", "")
        status = int(attrs.get("http.response.status_code", 0))
        if route == "/admin" or route.startswith("/admin/"):
            return None
        if attrs["http.request.method"] == "POST" and route in ACTIONS:
            action = route
        elif status < 500:
            return None
    return (format(span.context.trace_id, "032x"), format(span.context.span_id, "016x"), parent,
            span.name, span.start_time, span.end_time, action, status,
            str(attrs.get("outcome", "")), attrs.get("cost_usd"), json.dumps(attrs))


class StoreExporter(SpanExporter):
    """Writes spans to `store`, or to whatever `TRACES` is when the batch arrives."""

    def __init__(self, store: TraceStore | None = None) -> None:
        self.store = store

    def export(self, spans) -> SpanExportResult:
        try:
            rows = [row for row in map(_row, spans) if row]
            if not rows or (self.store or TRACES).add(rows):
                return SpanExportResult.SUCCESS
        except Exception as e:  # telemetry never raises into the caller
            tracing.log.warning("saving steps failed: %s", type(e).__name__)
        return SpanExportResult.FAILURE

    def shutdown(self) -> None: ...

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return True

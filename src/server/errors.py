"""
Server error log, so the 6-hourly uptime check can alert on errors, not only on downtime.

Every 5xx response, unhandled exception, and error sent mid-stream on an SSE endpoint is
appended to `<store>/errors.jsonl` (on the Fly volume, so it survives the machine sleeping).
`/health` reports how many happened in the last 6 hours (plus `failed` events from
src/harness/events.py that are not already here); `scripts/smoke_live.py --errors`
fails when that is above zero, and a failed uptime run emails the owner.

Only the time, path, status and error class name are kept: never messages, bodies or learner
input, so nothing personal is stored and `/health` stays safe to expose.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.harness import events

KEEP_LINES = 500  # trimmed back to this once the file passes twice as many


class ErrorLog:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def record(self, path: str, status: int, kind: str) -> None:
        line = json.dumps({
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "path": path[:200],
            "status": status,
            "kind": kind[:80],
        })
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
                lines = self.path.read_text(encoding="utf-8").splitlines()
                if len(lines) > 2 * KEEP_LINES:
                    # Write a copy, then swap it in, so a reader never sees a half-written file.
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text("\n".join(lines[-KEEP_LINES:]) + "\n", encoding="utf-8")
                    os.replace(tmp, self.path)
        except OSError:
            return  # logging an error must never cause one
        events.counted_by_error_log()

    def count_since(self, hours: float) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        try:
            with self._lock:
                lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return 0
        n = 0
        for line in lines:
            try:
                if datetime.fromisoformat(json.loads(line)["at"]) >= cutoff:
                    n += 1
            except (ValueError, KeyError, TypeError):
                continue
        return n


def _default_path() -> Path:
    return Path(os.environ.get("ADAPTIVE_LEARNING_STORE_DIR", "./data/store")) / "errors.jsonl"


ERRORS = ErrorLog(_default_path())

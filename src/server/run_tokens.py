"""Run tokens: one short-lived ticket per Run, so a box can call the model gateway.

A token is 32 random bytes (hex). Only its SHA-256 is stored, and lookups compare in
constant time. A ticket stops working when it expires or when its Run finishes. It also
carries the Run's spend (`usd`) and call count (`calls`) for the gateway caps.
In-process on purpose: one Fly machine today (multi-machine is parked).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass


@dataclass
class RunTicket:
    run_id: str
    expires: float  # time.monotonic() deadline
    usd: float = 0.0
    calls: int = 0
    finished: bool = False


_lock = threading.Lock()
_tickets: dict[str, tuple[str, RunTicket]] = {}  # run_id -> (token sha256, ticket)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue(run_id: str, ttl_s: float) -> str:
    """Make a fresh token for `run_id` that expires in `ttl_s` seconds."""
    token = secrets.token_hex(32)
    with _lock:
        _purge()
        _tickets[run_id] = (_digest(token), RunTicket(run_id, time.monotonic() + ttl_s))
    return token


def verify(token: str) -> RunTicket | None:
    """The live ticket for `token`, or None (unknown, expired or finished)."""
    if not token:
        return None
    want = _digest(token)
    now = time.monotonic()
    found = None
    with _lock:
        for digest, ticket in _tickets.values():
            if hmac.compare_digest(digest, want):
                found = ticket
        if found is None or found.finished or found.expires <= now:
            return None
        return found


def finish(run_id: str) -> None:
    """End the Run: its token stops working."""
    with _lock:
        entry = _tickets.get(run_id)
        if entry:
            entry[1].finished = True


def _purge() -> None:
    now = time.monotonic()
    for rid in [r for r, (_, t) in _tickets.items() if t.finished or t.expires <= now]:
        del _tickets[rid]

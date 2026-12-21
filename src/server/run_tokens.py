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
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field


SETTLE_TIMEOUT_S = 120.0  # longer than one gateway model call can take


@dataclass
class RunTicket:
    run_id: str
    expires: float  # time.monotonic() deadline
    usd: float = 0.0
    calls: int = 0
    finished: bool = False
    usd_cap: float | None = None  # the session's remaining budget when the Run started
    in_flight: bool = False  # one model call at a time per Run, so spend can't race the cap


@dataclass
class RunOwner:
    """Who a Run's model spend belongs to (a session), and how much it may still spend."""

    session_id: str
    usd_left: float
    tickets: list[RunTicket] = field(default_factory=list)

    @property
    def usd(self) -> float:
        return sum(t.usd for t in self.tickets)

    def settle(self, timeout_s: float | None = None) -> float:
        """Wait (up to `timeout_s`) for this owner's in-flight gateway calls, then return
        the total spend. Called after the Run, whose tokens are already finished, so no
        new call can start; this only lets a call that outlived the box record its cost."""
        deadline = time.monotonic() + (SETTLE_TIMEOUT_S if timeout_s is None else timeout_s)
        with _changed:
            while any(t.in_flight for t in self.tickets):
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                _changed.wait(left)
        return self.usd


_owner: ContextVar[RunOwner | None] = ContextVar("run_owner", default=None)


@contextmanager
def owned_by(session_id: str, usd_left: float):
    """Tickets issued inside this block belong to `session_id` and stop at `usd_left`."""
    owner = RunOwner(session_id, max(0.0, usd_left))
    tok = _owner.set(owner)
    try:
        yield owner
    finally:
        _owner.reset(tok)


_lock = threading.Lock()
_changed = threading.Condition(_lock)
_tickets: dict[str, tuple[str, RunTicket]] = {}  # run_id -> (token sha256, ticket)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue(run_id: str, ttl_s: float) -> str:
    """Make a fresh token for `run_id` that expires in `ttl_s` seconds."""
    token = secrets.token_hex(32)
    owner = _owner.get()
    ticket = RunTicket(run_id, time.monotonic() + ttl_s)
    if owner is not None:
        ticket.usd_cap = owner.usd_left
        owner.tickets.append(ticket)
    with _lock:
        _purge()
        _tickets[run_id] = (_digest(token), ticket)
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


def begin_call(ticket: RunTicket) -> bool:
    """Claim the Run's single call slot. False if a call is already running, or if the
    Run finished or the token expired since it was verified (the request body may have
    been slow to arrive), so no call can start after the session's spend is settled."""
    with _lock:
        if ticket.in_flight or ticket.finished or ticket.expires <= time.monotonic():
            return False
        ticket.in_flight = True
        return True


def end_call(ticket: RunTicket, usd: float) -> None:
    """Record a call's cost and free the slot."""
    with _changed:
        ticket.usd += usd
        ticket.in_flight = False
        _changed.notify_all()


def finish(run_id: str) -> None:
    """End the Run: its token stops working."""
    with _lock:
        entry = _tickets.get(run_id)
        if entry:
            entry[1].finished = True


def _purge() -> None:
    now = time.monotonic()
    for rid in [r for r, (_, t) in _tickets.items() if (t.finished or t.expires <= now) and not t.in_flight]:
        del _tickets[rid]

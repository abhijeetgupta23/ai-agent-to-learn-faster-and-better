"""
Tell the owner on Discord when a learner hits an error (#235).

Every `failed` row in the failure log (src/harness/events.py) sends one message, at most one an
hour for the same step and reason. Spent credit sends one an hour whichever step met it. It is sent in the background, and a problem with Discord
never reaches the learner. The message says which step broke and links to the panel. It never
holds the row's detail, which can quote a provider or a learner.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor, wait

from src.harness import events
from src.server import panel

STEP = "discord_alert"
QUIET_MINUTES = 60
TIMEOUT_S = 5
_WEBHOOK = re.compile(r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+")

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix=STEP)
_lock = threading.Lock()
_waiting: set[Future] = set()
_claimed: dict[str, float] = {}  # used only while the failure log can't be written


def _webhook() -> str | None:
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    return url if _WEBHOOK.fullmatch(url) else None


def failed(row: dict, refused: dict | None = None) -> None:
    """Send one message about a `failed` row, unless the same one went out in the last hour."""
    url = _webhook()
    spent = row["reason"].endswith(events.OUT_OF_CREDIT)  # every step meets it: one message for all
    key = row["reason"] if spent else f"{row['step']}|{row['reason']}"
    if url and _claim(key):
        _send(url, _message(row, refused or {}), key, row["trace_id"])


def hello() -> None:
    """Say once that this webhook works, so the owner sees it without waiting for a failure."""
    url = _webhook()
    if url is None:
        if os.environ.get("DISCORD_WEBHOOK_URL", "").strip():
            events.record(STEP, "fallback", "BadWebhook", "DISCORD_WEBHOOK_URL is not a Discord webhook address")
        return
    key = f"hello|{hashlib.sha256(url.encode()).hexdigest()[:16]}"
    if events.EVENTS.claim_alert(key):  # unknown (None): stay quiet, or every start would say it
        _send(url, "Alerts are connected. I will write here when a learner hits an error.", key)


def drain(timeout: float) -> bool:
    """Wait for the sends in progress. False if some are still going."""
    with _lock:
        waiting = set(_waiting)
    return not wait(waiting, timeout=timeout).not_done


def _claim(key: str) -> bool:
    got = events.EVENTS.claim_alert(key, QUIET_MINUTES)
    if got is not None:
        return got
    with _lock:
        now = time.monotonic()
        if key in _claimed and now - _claimed[key] < QUIET_MINUTES * 60:
            return False
        _claimed[key] = now
        return True


def _release(key: str) -> None:
    """The message did not go out: let the next failure try again."""
    events.EVENTS.release_alert(key)
    with _lock:
        _claimed.pop(key, None)


def _message(row: dict, refused: dict) -> str:
    fix = panel.credit_fix(row["reason"])
    if fix:
        lines = [f"**{fix['headline']}**, <t:{int(time.time())}:f>",
                 f"Parts of the tutor stay broken until you add some: {fix['url']}"]
        return "\n".join(lines + _footer(row))
    why = f"`{row['reason']}`"
    if refused:
        why += f" ({refused.get('http_status')} from {refused.get('refused_by')})"
    lines = [f"**A learner hit an error: {panel.label(row['step'])}**", f"{why}, <t:{int(time.time())}:f>"]
    return "\n".join(lines + _footer(row))


def _footer(row: dict) -> list[str]:
    app = os.environ.get("FLY_APP_NAME", "").strip()
    link = [f"See what happened: https://{app}.fly.dev/admin?open={row['trace_id']}"] if app else []
    return link + [f"-# The same error is sent at most once every {QUIET_MINUTES} minutes."]


def _send(url: str, content: str, key: str, trace_id: str = "") -> None:
    body = {"content": content, "allowed_mentions": {"parse": []}}
    try:
        future = _worker.submit(_deliver, url, body, key, trace_id)
    except RuntimeError:  # the server is stopping
        return _release(key)
    with _lock:
        _waiting.add(future)
    future.add_done_callback(_done)


def _done(future: Future) -> None:
    with _lock:
        _waiting.discard(future)


def _deliver(url: str, body: dict, key: str, trace_id: str) -> None:
    try:
        _post(url, body)
    except Exception as e:
        _release(key)
        with events.scope(trace_id=trace_id):  # the error's text can hold the address: keep the class only
            events.record(STEP, "fallback", type(e).__name__, f"HTTP {getattr(e, 'code', 'none')}")


def _post(url: str, body: dict) -> None:
    """urllib, because httpx logs the address and the address is the secret."""
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "learn-faster-alerts"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S):
        pass

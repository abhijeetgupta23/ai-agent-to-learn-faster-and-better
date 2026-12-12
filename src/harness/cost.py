"""
Runtime cost accounting.

The offline `scripts/cost_analysis.py` reports cost from captured traces; this
module is the *live* counterpart — it accumulates real spend as calls happen,
so the server can enforce budget caps (per-session and per-day).

One entry point, `record(model, usage)`, is called once per LLM response from
`src/llm.py`. It fans the cost out to:
  - any active per-request `CostMeter`s (a contextvar stack), used for the
    per-session cap, and
  - a persistent `DailySpend` counter, used for the global daily cap. The
    counter is JSON on disk so a process restart doesn't reset the day's
    spend (a demo on a small host restarts often).

Prices are live LangSmith prices (see prices.py). A model with no price is
refused (ModelNotPriced) rather than guessed.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import threading
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from src.harness.prices import (  # noqa: F401
    ModelNotPriced,
    PriceBook,
    langsmith_fetcher,
    refresh_seconds_from_env,
)

log = logging.getLogger(__name__)

# Prices come live from LangSmith via `prices.PriceBook` (USD per token). With
# Anthropic prompt caching, a cache WRITE costs 1.25x base input (5-min TTL) and
# a cache READ costs 0.10x; a price row's own cache prices win when it has them.
# The write premium is real spend, so a cached run is measured honestly.
_CACHE_READ_X = 0.10
_CACHE_WRITE_X = 1.25


def _default_store_dir() -> Path:
    return Path(os.environ.get("ADAPTIVE_LEARNING_STORE_DIR", "./data/store"))


# Process-wide price book. Nothing is fetched until the first lookup, so importing
# never needs the network or a key. Tests swap it with monkeypatch.
PRICES = PriceBook(
    fetcher=langsmith_fetcher(),
    store_dir=_default_store_dir(),
    refresh_seconds=refresh_seconds_from_env(),
)


def _as_utc(at: datetime | None) -> datetime:
    at = at or datetime.now(timezone.utc)
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def usd_for(usage: dict, model: str, at: datetime | None = None) -> float:
    """USD for one call. Raises ModelNotPriced if `model` has no price at `at`."""
    when = _as_utc(at)
    prompt_tokens = (usage.get("input_tokens", 0)
                     + usage.get("cache_read_input_tokens", 0)
                     + usage.get("cache_creation_input_tokens", 0))
    p_in, p_out = PRICES.price_for(model, when, prompt_tokens)
    read_p, write_p = PRICES.cache_prices(model, when, prompt_tokens)
    if read_p is None:
        read_p = p_in * _CACHE_READ_X
    if write_p is None:
        write_p = p_in * _CACHE_WRITE_X
    return (
        usage.get("input_tokens", 0) * p_in
        + usage.get("output_tokens", 0) * p_out
        + usage.get("cache_read_input_tokens", 0) * read_p
        + usage.get("cache_creation_input_tokens", 0) * write_p
    )


class CostMeter:
    """A running total for one logical scope (e.g. one HTTP request/session)."""

    def __init__(self) -> None:
        self.total_usd = 0.0
        self.n_calls = 0

    def add(self, usd: float) -> None:
        self.total_usd += usd
        self.n_calls += 1


_active_meters: contextvars.ContextVar[tuple[CostMeter, ...]] = contextvars.ContextVar(
    "active_cost_meters", default=()
)


@contextmanager
def use_meter(m: CostMeter):
    """
    Accumulate LLM-call costs inside this block into an existing meter.

    For code running where the request's context isn't ambient — e.g. worker
    threads behind an SSE generator (Starlette runs each next() of a sync
    generator in a fresh context copy, so a contextvar set in the generator
    body does not survive across iterations).
    """
    token = _active_meters.set(_active_meters.get() + (m,))
    try:
        yield m
    finally:
        _active_meters.reset(token)


@contextmanager
def meter():
    """Accumulate the cost of LLM calls made inside this block."""
    with use_meter(CostMeter()) as m:
        yield m


def _utc_today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


class DailySpend:
    """
    Persistent per-day spend counter. Resets when the UTC date rolls over.

    Backed by a small JSON file so restarts on the host don't zero the day's
    spend mid-demo. Thread-safe for the single-process server.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> tuple[str, float]:
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text())
                return d["date"], float(d["usd"])
            except (json.JSONDecodeError, KeyError, ValueError):
                pass
        return _utc_today(), 0.0

    def _today_usd_unlocked(self) -> float:
        day, usd = self._load()
        return usd if day == _utc_today() else 0.0

    def today_usd(self) -> float:
        with self._lock:
            return self._today_usd_unlocked()

    def add(self, usd: float) -> None:
        with self._lock:
            current = self._today_usd_unlocked()
            self.path.write_text(
                json.dumps({"date": _utc_today(), "usd": current + usd})
            )


def _default_daily_path() -> Path:
    root = os.environ.get("ADAPTIVE_LEARNING_STORE_DIR", "./data/store")
    return Path(root) / "daily_spend.json"


# Process-wide daily counter. Lazily resolvable so tests can point it elsewhere.
DAILY = DailySpend(_default_daily_path())


class CallLog:
    """Append-only JSONL of every call's token counts (no learner ids)."""

    FIELDS = ("input_tokens", "output_tokens",
              "cache_read_input_tokens", "cache_creation_input_tokens")

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def append(self, model: str, usage: dict, at: datetime) -> None:
        line = {"model": model, **{f: int(usage.get(f, 0) or 0) for f in self.FIELDS},
                "time": at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")}
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a") as fh:
                    fh.write(json.dumps(line) + "\n")
        except OSError as exc:  # never let logging stop spend counting
            log.warning("Could not write call log %s: %s", self.path, exc)

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for ln in self.path.read_text().splitlines():
            try:
                out.append(json.loads(ln))
            except ValueError:
                log.warning("Skipping unreadable call-log line")
        return out


CALLS = CallLog(_default_store_dir() / "calls.jsonl")


def record(model: str, usage: dict, at: datetime | None = None) -> float:
    """
    Account for one LLM call. Called once per response from src/llm.py.

    Returns the call's cost. Raises ModelNotPriced (charging and logging
    nothing) if the model has no price.
    """
    when = _as_utc(at)
    usd = usd_for(usage, model, when)
    for m in _active_meters.get():
        m.add(usd)
    DAILY.add(usd)
    CALLS.append(model, usage, when)
    return usd


def recompute_day(day: date, calls: list[dict] | None = None) -> float:
    """
    Re-price one UTC day from the saved call log, each call at its own time.

    Uses the current price book, so it shows what the day cost under today's
    price list. A call whose model has no price is skipped with a warning.
    """
    total = 0.0
    for c in CALLS.read() if calls is None else calls:
        try:
            at = datetime.fromisoformat(str(c["time"]).replace("Z", "+00:00"))
            if at.tzinfo is None:
                at = at.replace(tzinfo=timezone.utc)
            at = at.astimezone(timezone.utc)
            if at.date() != day:
                continue
            total += usd_for(c, c["model"], at)
        except ModelNotPriced:
            log.warning("recompute_day: no price for %s, skipped", c.get("model"))
        except (KeyError, ValueError):
            log.warning("recompute_day: skipping malformed call-log line")
    return total

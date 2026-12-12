"""
Live model prices from LangSmith's price map.

Prices are not hard-coded. A `PriceBook` fetches the price map (all rows, paged),
keeps it in memory, refreshes it once per `refresh_seconds`, and saves each
successful fetch as a dated snapshot so a LangSmith outage falls back to the
newest saved copy. A model with no matching price raises `ModelNotPriced`:
nothing is ever guessed or priced at zero by accident.

Row shape used (LangSmith model-price-map): name, match_pattern (regex),
prompt_cost / completion_cost (USD per token), start_time (ISO or null),
scope ("BUILTIN" for LangSmith's own rows; anything else is the organisation's
and wins over built-in rows).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import httpx

from src.harness.retry import call_with_retries

log = logging.getLogger(__name__)

PRICE_MAP_URL = "https://api.smith.langchain.com/api/v1/model-price-map"
PAGE_SIZE = 100
SNAPSHOT_PREFIX = "price_map_"
SNAPSHOTS_KEPT = 30
RETRY_AFTER_FAILURE_SECONDS = 300


class ModelNotPriced(Exception):
    """No price row matches this model, so the call must not be made."""

    def __init__(self, model: str):
        self.model = model
        super().__init__(f"No price found for model '{model}'; refusing to call it.")


def refresh_seconds_from_env() -> float:
    try:
        return float(os.environ.get("PRICE_REFRESH_HOURS", "24")) * 3600
    except ValueError:
        return 86400.0


def langsmith_fetcher(api_key: str | None = None, url: str = PRICE_MAP_URL) -> Callable[[], list[dict]]:
    """Zero-arg callable returning every row of the price map (paged, retried)."""

    def fetch() -> list[dict]:
        key = api_key or os.environ.get("LANGSMITH_API_KEY", "")
        if not key:
            raise RuntimeError("LANGSMITH_API_KEY is not set")
        rows: list[dict] = []
        offset = 0
        while True:
            def page(offset=offset):
                r = httpx.get(url, params={"limit": PAGE_SIZE, "offset": offset},
                              headers={"x-api-key": key}, timeout=10.0)
                r.raise_for_status()
                data = r.json()
                if not isinstance(data, list):
                    raise ValueError("price map is not a list")
                return data

            batch = call_with_retries(page, label="langsmith_price_map")
            rows.extend(batch)
            if len(batch) < PAGE_SIZE:
                return rows
            offset += PAGE_SIZE

    return fetch


def _parse_time(s) -> datetime | None:
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _num(x) -> float | None:
    """A finite, non-negative number (int, float or decimal string); else None."""
    if isinstance(x, bool):
        return None
    if isinstance(x, str):
        try:
            x = float(x.strip())
        except ValueError:
            return None
    elif not isinstance(x, (int, float)):
        return None
    x = float(x)
    return x if math.isfinite(x) and x >= 0 else None


_SCOPE_RANK = {"WORKSPACE": 2, "ORGANIZATION": 1}


def _provider_of(model: str) -> str | None:
    """The provider a model name implies, or None when we can't tell."""
    m = model.lower()
    if m.startswith("claude-"):
        return "anthropic"
    if m.startswith("deepseek-"):
        return "deepseek"
    return None


class PriceBook:
    def __init__(self, fetcher: Callable[[], list[dict]], store_dir,
                 refresh_seconds: float = 86400, now: Callable[[], datetime] | None = None):
        self._fetcher = fetcher
        self._dir = Path(store_dir)
        self._refresh = refresh_seconds
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._rows: list[dict] | None = None
        self._next_refresh: datetime | None = None
        self._lock = threading.Lock()

    # --- loading -----------------------------------------------------------
    def _ensure_fresh(self) -> None:
        with self._lock:
            now = self._now()
            if self._rows is not None and self._next_refresh and now < self._next_refresh:
                return
            try:
                rows = self._fetcher()
                if not isinstance(rows, list):
                    raise ValueError("price map is not a list")
            except Exception as exc:  # network, HTTP, bad JSON, missing key
                log.warning("Price refresh failed (%s: %s); using newest snapshot",
                            type(exc).__name__, exc)
                if self._rows is None:
                    self._rows = self._load_snapshot()
                self._next_refresh = now + _seconds(RETRY_AFTER_FAILURE_SECONDS)
                return
            self._rows = rows
            self._next_refresh = now + _seconds(self._refresh)
            self._save_snapshot(rows, now)

    def _snapshots(self) -> list[Path]:
        return sorted(self._dir.glob(f"{SNAPSHOT_PREFIX}*.json"))

    def _load_snapshot(self) -> list[dict]:
        for path in reversed(self._snapshots()):
            try:
                data = json.loads(path.read_text())
                if isinstance(data, list):
                    return data
            except (OSError, ValueError):
                log.warning("Unreadable price snapshot %s", path)
        return []

    def _save_snapshot(self, rows: list[dict], now: datetime) -> None:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            path = self._dir / f"{SNAPSHOT_PREFIX}{now.astimezone(timezone.utc).date().isoformat()}.json"
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(rows))
            tmp.replace(path)
            for old in self._snapshots()[:-SNAPSHOTS_KEPT]:
                old.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Could not save price snapshot: %s", exc)

    # --- lookup ------------------------------------------------------------
    def _match(self, model: str, at: datetime | None, prompt_tokens: int | None = None) -> dict | None:
        self._ensure_fresh()
        when = at or self._now()
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        best = None  # (is_org, start, row)
        provider = _provider_of(model)
        for r in self._rows or []:
            row_provider = r.get("provider")
            if (provider and isinstance(row_provider, str) and row_provider
                    and row_provider.lower() != provider):
                continue
            pattern = r.get("match_pattern")
            if not isinstance(pattern, str):
                continue
            try:
                if not re.fullmatch(pattern, model):
                    continue
            except re.error:
                continue
            if _num(r.get("prompt_cost")) is None or _num(r.get("completion_cost")) is None:
                continue
            above = r.get("prompt_tokens_above")
            if above is not None:
                a = _num(above)
                if a is None or prompt_tokens is None or prompt_tokens <= a:
                    continue
            start = _parse_time(r.get("start_time"))
            if start and start > when:
                continue
            key = (_SCOPE_RANK.get(r.get("scope"), 0),
                   start or datetime.min.replace(tzinfo=timezone.utc))
            if best is None or key >= best[0]:
                best = (key, r)
        return best[1] if best else None

    def price_for(self, model: str, at: datetime | None = None,
                  prompt_tokens: int | None = None) -> tuple[float, float]:
        """(prompt, completion) USD per token for `model` at time `at` (default now).

        Rows with `prompt_tokens_above` count only when `prompt_tokens` is strictly above it."""
        r = self._match(model, at, prompt_tokens)
        if r is None:
            raise ModelNotPriced(model)
        return _num(r["prompt_cost"]), _num(r["completion_cost"])

    def cache_prices(self, model: str, at: datetime | None = None,
                     prompt_tokens: int | None = None) -> tuple[float | None, float | None]:
        """(cache read, cache write) USD per token if the row has them, else None each."""
        r = self._match(model, at, prompt_tokens)
        if r is None:
            raise ModelNotPriced(model)
        d = r.get("prompt_cost_details") if isinstance(r.get("prompt_cost_details"), dict) else {}
        return (_num(d.get("cache_read", r.get("cache_read_cost"))),
                _num(d.get("cache_creation", r.get("cache_creation_cost"))))

    def require(self, model: str) -> None:
        """Raise ModelNotPriced unless `model` has a price right now."""
        self.price_for(model)


def _seconds(n: float):
    from datetime import timedelta

    return timedelta(seconds=n)

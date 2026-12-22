"""Shared fixtures. Offline tests use the local runner unless a test says otherwise (#103)."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _local_runner_by_default(monkeypatch):
    monkeypatch.setenv("ADAPTIVE_LEARNING_RUNNER", "local")
    monkeypatch.delenv("FLY_APP_NAME", raising=False)


@pytest.fixture(autouse=True)
def _events_in_tmp(monkeypatch, tmp_path):
    """Failure events (#196) go to tmp_path, never data/, and no test counts another's rows."""
    try:
        from src.harness import events
    except ImportError:  # before #196 is built
        return
    monkeypatch.setattr(events, "EVENTS", events.EventStore(tmp_path / "events-default.sqlite"))


@pytest.fixture(autouse=True)
def _traces_in_tmp(monkeypatch, tmp_path):
    """Saved spans (#198) go to tmp_path, never data/."""
    try:
        from src.harness import traces
    except ImportError:  # before #198 is built
        return
    monkeypatch.setattr(traces, "TRACES", traces.TraceStore(tmp_path / "traces-default.sqlite"))


@pytest.fixture(autouse=True)
def _scores_finished(_events_in_tmp, _traces_in_tmp, monkeypatch):
    """Replies are scored in the background (#199): finish before this test's stores are undone."""
    yield
    try:
        from src.agent import giveaway
    except ImportError:  # before #199 is built
        return
    giveaway.drain()

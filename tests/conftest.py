"""Shared fixtures. Offline tests use the local runner unless a test says otherwise (#103)."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _local_runner_by_default(monkeypatch):
    monkeypatch.setenv("ADAPTIVE_LEARNING_RUNNER", "local")
    monkeypatch.delenv("FLY_APP_NAME", raising=False)

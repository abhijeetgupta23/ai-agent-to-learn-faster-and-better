"""Server errors are logged (no messages, no learner input) and counted on /health."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import src.server.app as app_mod
from src.server.errors import ErrorLog


@pytest.fixture
def log(tmp_path, monkeypatch):
    fresh = ErrorLog(tmp_path / "errors.jsonl")
    monkeypatch.setattr(app_mod, "ERRORS", fresh)
    return fresh


def test_health_reports_zero_errors_when_none(log):
    body = TestClient(app_mod.app).get("/health").json()
    assert body == {"status": "ok", "errors_6h": 0}


def test_unhandled_exception_is_logged_and_counted(log):
    @app_mod.app.get("/__boom_for_test")
    def boom():
        raise RuntimeError("secret learner text must not be stored")

    try:
        client = TestClient(app_mod.app, raise_server_exceptions=False)
        assert client.get("/__boom_for_test").status_code == 500
        assert client.get("/health").json()["errors_6h"] == 1
        entry = json.loads(log.path.read_text().splitlines()[0])
        assert entry["path"] == "/__boom_for_test" and entry["kind"] == "RuntimeError"
        assert "secret" not in log.path.read_text()
    finally:
        app_mod.app.router.routes[:] = [
            r for r in app_mod.app.router.routes if getattr(r, "path", "") != "/__boom_for_test"
        ]


def test_old_errors_fall_out_of_the_window(log):
    old = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat(timespec="seconds")
    log.path.write_text(json.dumps({"at": old, "path": "/x", "status": 500, "kind": "E"}) + "\n")
    log.record("/y", 502, "ExternalCallError")
    assert log.count_since(6) == 1


def test_file_is_trimmed(log, monkeypatch):
    monkeypatch.setattr("src.server.errors.KEEP_LINES", 3)
    for i in range(7):
        log.record(f"/p{i}", 500, "E")
    assert len(log.path.read_text().splitlines()) <= 6
    assert log.count_since(1) >= 3


def test_bad_lines_are_skipped(log):
    log.path.write_text("not json\n")
    log.record("/z", 500, "E")
    assert log.count_since(6) == 1

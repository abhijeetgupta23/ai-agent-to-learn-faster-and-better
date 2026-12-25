"""Discord tells the owner when a learner hits an error (#235)."""

from __future__ import annotations

import http.server
import json
import threading
import urllib.error
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.harness import events
from src.server import alerts
from src.server.app import app

WEBHOOK = "https://discord.com/api/webhooks/123456789/made-Up_token"
TRACE = "ab" * 16


@pytest.fixture
def sent(monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", WEBHOOK)
    monkeypatch.setenv("FLY_APP_NAME", "some-app")
    got = []
    monkeypatch.setattr(alerts, "_post", lambda url, body: got.append(SimpleNamespace(url=url, **body)))
    yield got
    alerts.drain(5)


def _fail(step="input_check", reason="AuthenticationError", detail="", refused=None, trace=TRACE, session="s-1"):
    with events.scope(trace_id=trace, path="/agent/sessions/s-1/ask", session_id=session):
        events.record(step, "failed", reason, detail, refused=refused)
    assert alerts.drain(5)


def test_a_failure_sends_one_message_with_step_reason_who_refused_and_panel_link(sent):
    _fail(refused={"http_status": 401, "refused_by": "openrouter.ai"})
    assert len(sent) == 1
    assert sent[0].url == WEBHOOK
    for part in ("Safety check", "AuthenticationError", "401", "openrouter.ai",
                 f"https://some-app.fly.dev/admin?open={TRACE}"):
        assert part in sent[0].content
    assert sent[0].allowed_mentions == {"parse": []}


def test_the_message_holds_no_detail_or_session(sent):
    _fail(detail="the learner wrote: my cat is called Biscuit", session="secret-session")
    assert "Biscuit" not in str(sent[0])
    assert "secret-session" not in str(sent[0])


def test_the_request_does_not_wait_for_discord(monkeypatch, sent):
    release = threading.Event()
    monkeypatch.setattr(alerts, "_post", lambda url, body: release.wait(10))
    with events.scope(trace_id=TRACE):
        events.record("judge", "failed", "Timeout")  # returns while the send is still held
    assert not alerts.drain(0.05)
    release.set()
    assert alerts.drain(5)


def test_the_same_failure_is_sent_once_an_hour_and_others_still_are(monkeypatch, sent):
    _fail()
    _fail()
    # a restart: only the file remembers
    monkeypatch.setattr(events, "EVENTS", events.EventStore(events.EVENTS.path))
    _fail()
    assert len(sent) == 1
    _fail(reason="RateLimitError")
    _fail(step="judge")
    assert len(sent) == 3


def test_the_same_failure_is_sent_again_after_an_hour(monkeypatch, sent):
    _fail()
    monkeypatch.setattr(alerts, "QUIET_MINUTES", 0)
    _fail()
    assert len(sent) == 2


def test_a_new_webhook_says_connected_once(monkeypatch, sent):
    for _ in range(2):
        with TestClient(app):
            pass
    assert [m.content for m in sent if "Alerts are connected" in m.content] == [sent[0].content]
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", WEBHOOK + "2")
    alerts.hello()
    alerts.drain(5)
    assert len(sent) == 2


@pytest.mark.parametrize("error", [
    urllib.error.HTTPError(WEBHOOK, 404, f"gone {WEBHOOK}", {}, None), OSError(f"no route {WEBHOOK}")])
def test_a_discord_failure_changes_nothing_and_the_next_one_tries_again(monkeypatch, sent, capsys, error):
    calls = []

    def refuse(url, body):
        calls.append(url)
        raise error

    monkeypatch.setattr(alerts, "_post", refuse)
    _fail()
    _fail()
    assert len(calls) == 2
    rows = events.EVENTS.recent()
    assert [r["step"] for r in rows if r["outcome"] == "failed"] == ["input_check"] * 2
    assert "made-Up_token" not in capsys.readouterr().out + json.dumps(rows)


def test_a_fallback_sends_nothing(sent):
    with events.scope(trace_id=TRACE):
        events.record("teacher_model", "fallback", "RateLimitError")
    alerts.drain(5)
    assert sent == []


@pytest.mark.parametrize("url", ["", "http://discord.com/api/webhooks/1/a", "https://example.com/api/webhooks/1/a",
                                 "https://discord.com.example.com/api/webhooks/1/a", "nonsense"])
def test_no_or_a_wrong_webhook_sends_nothing(monkeypatch, sent, url, capsys):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", url)
    alerts.hello()
    _fail()
    assert sent == []
    if url:
        assert url not in capsys.readouterr().out


def test_an_unwritable_failure_log_still_alerts_and_still_once(monkeypatch, sent, tmp_path):
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(events, "EVENTS", events.EventStore(tmp_path / "file" / "events.sqlite"))
    _fail(step="session_store", reason="StoreUnavailable")
    _fail(step="session_store", reason="StoreUnavailable")
    assert len(sent) == 1


def test_a_failed_page_request_alerts(monkeypatch, sent):
    from src.server import app as app_module

    monkeypatch.setattr(app_module.STORE, "ping", lambda: (_ for _ in ()).throw(app_module.StoreUnavailable("x")))
    with TestClient(app) as client:
        assert client.post("/agent/sessions/start_stream", json={"user_id": "a", "domain_id": "ai", "domain_title": "AI"}).status_code == 503
    alerts.drain(5)
    assert len([m for m in sent if "hit an error" in m.content]) == 1


def test_post_sends_json_and_raises_on_a_refusal():
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.headers["Content-Type"], json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(204 if self.path == "/ok" else 404)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        alerts._post(base + "/ok", {"content": "hi"})
        with pytest.raises(urllib.error.HTTPError):
            alerts._post(base + "/gone", {"content": "hi"})
    finally:
        server.shutdown()
        server.server_close()
    assert seen[0] == ("application/json", {"content": "hi"})

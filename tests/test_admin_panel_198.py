"""Issue #198: one private page that says whether the tutor is working, and if not, why.

Offline: the teacher model, Jev, the lesson models and the test runner are faked. Spans reach the
panel's store through `tracing.setup({"panel": traces.StoreExporter(...)})`, synchronously.

Signing in is rate limited, so every login here happens at its own hour of a patched clock
(`later`); nothing sleeps.

`src.harness.traces` is imported inside fixtures, so each test fails on its own until it exists.
"""
# ruff: noqa: F811  (fixtures imported from the #196 and #197 tests are named again as arguments)

import base64
import importlib
import itertools
import json
import logging
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie

import openai
import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.trace import SpanContext

import src.agent.teacher as teacher_mod
import src.course as course_mod
import src.server.guards as guards
from src import llm
from src.checks import RunUnavailable
from src.harness import cost
from src.server import run_tokens

from test_failure_log_196 import (  # noqa: F401  (the imported fixtures apply here too)
    ROOT, _env, _http_error, _model, agent_session, client, events, hdr, jev, log, model,
    new_session, respond, run, start_stream, submit, turn, tutor,
)
from test_traces_197 import (  # noqa: F401
    Traces, _fake_lesson_models, _judge_models, _no_tracing_env, attrs, report, tid, traces,
    tracing,
)

TOKEN = "fake-admin-token-198"
MARK = "ZZMARKER198"
PART_IDS = ["page", "safety", "teacher", "giveaway", "game", "run", "reviewer", "storage"]
PART_NAMES = {"page": "learner's page", "safety": "safety check", "teacher": "teacher",
              "giveaway": "giveaway check", "run": "Run box", "reviewer": "reviewer",
              "storage": "saved work", "game": "game maker"}
EVENT_STEPS = [("browser", "page"), ("request", "page"), ("input_check", "safety"),
               ("teacher_model", "teacher"), ("teacher_gate", "teacher"),
               ("leak_check", "giveaway"), ("sandbox", "run"), ("judge", "reviewer"),
               ("pressure_check", "reviewer"), ("session_store", "storage")]
OK_SPANS = [("jev_screen", "safety"), ("teacher", "teacher"), ("teacher_backup", "teacher"),
            ("orchestrator", "teacher"), ("leak_check", "giveaway"), ("sandbox", "run"),
            ("jev_pressure", "reviewer"), ("judge_scorer", "reviewer"),
            ("judge_stronger", "reviewer")]
NOBODY = "Nobody has used the tutor in the last 24 hours"
WORKING = "The tutor is working"
STEP_KEYS = {"name", "part", "label", "start_ms", "ms", "outcome", "reason", "detail", "model", "cost_usd"}
ROW_KEYS = {"trace_id", "at", "action", "result", "ms", "cost_usd", "gave_away", "no_game"}  # #199, #288
DATA_ROUTES = ["/admin/api/overview", "/admin/api/requests", "/admin/api/requests/" + "0" * 32]
ALL_ROUTES = [("GET", "/admin"), ("POST", "/admin/login"), ("POST", "/admin/logout")] + [
    ("GET", p) for p in DATA_ROUTES]

_hours = itertools.count(1)
_ips = itertools.count(1)


@pytest.fixture(autouse=True)
def _admin_env(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    monkeypatch.delenv("LOGFIRE_PROJECT_URL", raising=False)
    monkeypatch.delenv("LANGSMITH_PROJECT_URL", raising=False)


@contextmanager
def later(seconds=None):
    """Move the clock forward, by default to an hour no other login has used."""
    offset = next(_hours) * 3700 if seconds is None else seconds
    real_time, real_mono = time.time, time.monotonic
    with pytest.MonkeyPatch.context() as m:
        m.setattr(time, "time", lambda: real_time() + offset)
        m.setattr(time, "monotonic", lambda: real_mono() + offset)
        yield offset


def someone():
    n = next(_ips)
    return {"x-forwarded-for": f"10.{198 + n // 60000}.{n // 250 % 250}.{n % 250}"}


def login(token=TOKEN, who=None, **headers):
    return client().post("/admin/login", json={"token": token},
                         headers={**(who or someone()), **headers})


def morsel(response):
    jar = SimpleCookie()
    for line in response.headers.get_list("set-cookie"):
        jar.load(line)
    return jar["admin_session"]


def signed_in():
    """Headers carrying a fresh session cookie."""
    with later():
        r = login()
    assert r.status_code == 204, (r.status_code, r.text)
    return {"cookie": f"admin_session={morsel(r).value}"}


def get(path, cookie=None, **params):
    return client().get(path, headers={**hdr(), **(cookie or {})}, params=params or None)


@pytest.fixture
def mod():
    return importlib.import_module("src.harness.traces")


@pytest.fixture
def store(mod, monkeypatch, tmp_path):
    s = mod.TraceStore(tmp_path / "traces.sqlite")
    monkeypatch.setattr(mod, "TRACES", s)
    return s


@pytest.fixture
def panel(mod, store, log, tracing):
    """Every span goes to the panel's store, and to two in-memory services."""
    t = Traces()
    tracing.setup({"panel": mod.StoreExporter(store), "logfire": t.logfire,
                   "langsmith": t.langsmith})
    return t


@pytest.fixture
def admin(panel):
    cookie = signed_in()

    def read(path, **params):
        r = get(path, cookie, **params)
        assert r.status_code == 200, (r.status_code, r.text)
        return r.json()

    read.cookie = cookie
    return read


def listed(admin, **params):
    return admin("/admin/api/requests", **params)["requests"]


def detail(admin, response):
    return admin(f"/admin/api/requests/{response.headers['x-trace-id']}")


def parts(admin):
    return {p["id"]: p for p in admin("/admin/api/overview")["parts"]}


def db_dump(path):
    """Every value in every table of the SQLite file."""
    conn = sqlite3.connect(path)
    try:
        names = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return repr([conn.execute(f'SELECT * FROM "{n}"').fetchall() for n in names])
    finally:
        conn.close()


def made_span(name, age=timedelta(0), outcome="ok", **attributes):
    """A finished span as an exporter receives it, `age` old."""
    end = int((datetime.now(timezone.utc) - age).timestamp() * 1e9)
    context = SpanContext(uuid.uuid4().int >> 1, uuid.uuid4().int >> 65, is_remote=False)
    return ReadableSpan(name=name, context=context, start_time=end - 5_000_000, end_time=end,
                        attributes={"outcome": outcome, **attributes})


def ok_span(tracing, name):
    with tracing.span(name) as s:
        s.set(outcome="ok")


def sandbox_down(monkeypatch, message="no machines"):
    def down(*a, **k):
        raise RunUnavailable(message)

    monkeypatch.setattr(course_mod, "run_tests", down)


def failed_run(monkeypatch, sid, message="no machines"):
    with pytest.MonkeyPatch.context() as m:
        sandbox_down(m, message)
        r = run(sid)
    assert r.status_code == 503, r.text
    return r


def backup_answers(monkeypatch):
    primary = _model(error=_http_error(openai.RateLimitError, 429))
    backup = _model(replies=[turn(text="From backup.")] * 5)
    monkeypatch.setattr(teacher_mod, "teacher_chat_model",
                        lambda provider=None, model=None: backup if provider else primary)


def set_format(sid):
    return client().post(f"/agent/sessions/{sid}/format", headers=hdr(),
                         json={"format_choice": "picture_text"})


# ---- saved steps --------------------------------------------------------------

def test_the_store_keeps_each_spans_name_and_allowed_attributes(mod, store, tracing):
    tracing.setup({"panel": mod.StoreExporter(store)})
    with tracing.span("outer-198"):
        with tracing.span("inner-198", model="model-198", course="course-198"):
            pass
    got = db_dump(store.path if hasattr(store, "path") else store)
    for wanted in ("outer-198", "inner-198", "model-198", "course-198"):
        assert wanted in got


def test_content_for_langsmith_is_never_saved_in_the_store(mod, tracing, traces, tmp_path):
    with tracing.span("loop", agent=True) as s:
        s.content(prompt=f"{MARK}-prompt", reply=f"{MARK}-reply")
    [sent] = traces.agent("loop")
    assert f"{MARK}-prompt" in attrs(sent)["gen_ai.prompt"]
    path = tmp_path / "direct.sqlite"
    mod.StoreExporter(mod.TraceStore(path)).export([sent])  # even handed the copy with the text
    got = db_dump(path)
    assert "loop" in got and MARK not in got


def test_rows_older_than_30_days_are_deleted(mod, tmp_path):
    path = tmp_path / "old.sqlite"
    exporter = mod.StoreExporter(mod.TraceStore(path))
    exporter.export([made_span("ancient-198", age=timedelta(days=31))])
    exporter.export([made_span("recent-198", age=timedelta(days=29))])
    exporter.export([made_span("new-198")])
    got = db_dump(path)
    assert "new-198" in got and "recent-198" in got and "ancient-198" not in got


def test_a_broken_database_loses_the_step_and_nothing_else(mod, log, tracing, monkeypatch,
                                                           tmp_path):
    broken = tmp_path / "broken.sqlite"
    broken.write_bytes(b"this is not a database" * 100)
    for path in (broken, tmp_path):  # a corrupt file, then a folder where the file should be
        store = mod.TraceStore(path)
        monkeypatch.setattr(mod, "TRACES", store)
        exporter = mod.StoreExporter(store)
        exporter.export([made_span("lost")])
        tracing.setup({"panel": exporter})
        r = tutor(new_session())
        assert r.status_code == 200 and r.json()["text"] == "What did you try?"
        cookie = signed_in()
        assert get("/admin/api/overview", cookie).status_code == 200
        r = get("/admin/api/requests", cookie)
        assert r.status_code == 200 and r.json()["requests"] == []


def test_setup_with_no_keys_saves_steps_to_the_store_folder(tmp_path):
    code = """
from src.harness import tracing
tracing.setup()
with tracing.span("saved-198"):
    pass
tracing.shutdown()
"""
    folder = tmp_path / "store"
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120,
        env={"PATH": "/usr/bin:/bin", "ADAPTIVE_LEARNING_STORE_DIR": str(folder)})
    assert done.returncode == 0, done.stderr
    assert "saved-198" in db_dump(folder / "traces.sqlite")


def test_saving_steps_never_delays_a_reply(store, tracing):
    tracing.setup()  # the real setup: the store is filled in the background
    sid = new_session()
    tracing.setup()  # flushes, so the database exists
    path = store.path
    lock = sqlite3.connect(path, isolation_level=None)
    try:
        lock.execute("BEGIN EXCLUSIVE")
        start = time.monotonic()
        assert tutor(sid).status_code == 200
        assert time.monotonic() - start < 3
    finally:
        lock.close()


# ---- sign-in ------------------------------------------------------------------

@pytest.mark.parametrize("value", [None, "", "   "], ids=["unset", "empty", "blank"])
def test_without_a_configured_token_every_admin_route_answers_404(panel, monkeypatch, value):
    old = signed_in()
    if value is None:
        monkeypatch.delenv("ADMIN_TOKEN")
    else:
        monkeypatch.setenv("ADMIN_TOKEN", value)
    for method, path in ALL_ROUTES:
        for token in (TOKEN, "", "   "):
            r = client().request(method, path, headers={**someone(), **old},
                                 json={"token": token} if method == "POST" else None)
            assert r.status_code == 404, (method, path, token, r.status_code)


@pytest.mark.parametrize("cookie", [{}, {"cookie": "admin_session="},
                                    {"cookie": "admin_session=1"},
                                    {"cookie": f"admin_session={TOKEN}"},
                                    {"x-admin-token": TOKEN},
                                    {"authorization": f"Bearer {TOKEN}"}],
                         ids=["none", "empty", "forged", "token-as-cookie", "header", "bearer"])
def test_without_the_right_sign_in_every_admin_route_answers_401(panel, cookie):
    for path in ["/admin", *DATA_ROUTES]:
        r = get(path, cookie)
        assert r.status_code == 401, (path, r.status_code)


def test_signed_out_admin_shows_a_sign_in_form(panel):
    r = get("/admin")
    assert r.status_code == 401
    assert "text/html" in r.headers["content-type"]
    assert "<form" in r.text and "<input" in r.text and TOKEN not in r.text


@pytest.mark.parametrize("bad", ["wrong", "", TOKEN[:-1], TOKEN + "x", TOKEN.upper(), "tökén-🔑"])
def test_a_wrong_token_gets_401_and_no_cookie(panel, bad):
    with later():
        r = login(bad)
    assert r.status_code == 401
    assert not r.headers.get_list("set-cookie")


@pytest.mark.parametrize("body", [b"", b"not json", b"{}", b"[]", b'{"token": 5}'])
def test_a_malformed_login_is_refused_without_a_server_error(panel, body):
    with later():
        r = client().post("/admin/login", content=body,
                          headers={**someone(), "content-type": "application/json"})
    assert r.status_code in (400, 401, 422)
    assert not r.headers.get_list("set-cookie")


def test_the_right_token_gets_a_locked_down_12_hour_cookie_that_opens_the_panel(panel):
    with later():
        r = login()
    assert r.status_code == 204 and r.content == b""
    got = morsel(r)
    assert got["httponly"] and got["samesite"].lower() == "strict" and got["path"] == "/admin"
    assert not got["secure"]  # plain http
    assert got["max-age"] == str(12 * 3600) or got["expires"]
    cookie = {"cookie": f"admin_session={got.value}"}
    page = get("/admin", cookie)
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    for path in DATA_ROUTES[:2]:
        assert get(path, cookie).status_code == 200


def test_the_cookie_is_secure_when_the_request_came_over_https(panel):
    with later():
        r = login(**{"x-forwarded-proto": "https"})
    assert morsel(r)["secure"]


def test_the_cookie_does_not_contain_the_token(panel):
    with later():
        value = morsel(login()).value
    for form in (TOKEN, TOKEN.encode().hex(), base64.b64encode(TOKEN.encode()).decode().rstrip("="),
                 base64.urlsafe_b64encode(TOKEN.encode()).decode().rstrip("=")):
        assert form not in value
    for chunk in value.replace("|", ".").split("."):
        padded = chunk + "=" * (-len(chunk) % 4)
        try:
            assert TOKEN.encode() not in base64.urlsafe_b64decode(padded)
        except ValueError:
            pass


def test_an_altered_cookie_does_not_work(panel):
    value = signed_in()["cookie"].split("=", 1)[1]

    def swap(i):
        return value[:i] + ("1" if value[i] != "1" else "2") + value[i + 1:]

    for bad in [swap(0), swap(len(value) // 2), swap(len(value) - 2), value[:-4], value + "00"]:
        r = get("/admin/api/overview", {"cookie": f"admin_session={bad}"})
        assert r.status_code == 401, bad


def test_the_cookie_stops_working_after_12_hours(panel):
    with later() as at:
        value = morsel(login()).value
    cookie = {"cookie": f"admin_session={value}"}
    with later(at + 11 * 3600):
        assert get("/admin/api/overview", cookie).status_code == 200
    with later(at + 12 * 3600 + 60):
        assert get("/admin/api/overview", cookie).status_code == 401


def test_the_cookie_stops_working_when_the_admin_token_changes(panel, monkeypatch):
    cookie = signed_in()
    monkeypatch.setenv("ADMIN_TOKEN", "a-new-fake-token")
    for path in ["/admin", *DATA_ROUTES]:
        assert get(path, cookie).status_code == 401
    with later():
        assert login().status_code == 401
        assert login("a-new-fake-token").status_code == 204


def test_more_than_5_attempts_a_minute_from_one_client_get_429_even_with_the_right_token(panel):
    who = someone()
    with later() as at:
        assert [login("wrong", who).status_code for _ in range(5)] == [401] * 5
        r = login(TOKEN, who)
        assert r.status_code == 429 and not r.headers.get_list("set-cookie")
        assert login(TOKEN).status_code == 204  # another client is not held back
    with later(at + 61):
        assert login(TOKEN, who).status_code == 204


def test_more_than_60_attempts_an_hour_in_total_get_429_even_with_the_right_token(panel):
    with later() as at:
        codes = [login("wrong").status_code for _ in range(60)]
        assert codes == [401] * 60
        assert login(TOKEN).status_code == 429
    with later(at + 3601):
        assert login(TOKEN).status_code == 204


def test_the_token_is_compared_in_constant_time(panel, monkeypatch):
    import hmac
    import secrets

    calls = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append(1)
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    monkeypatch.setattr(secrets, "compare_digest", spy)
    with later():
        assert login("wrong").status_code == 401
    assert calls


def test_the_token_never_appears_in_a_log_a_trace_or_an_event(panel, store, log, capfd, caplog):
    caplog.set_level(logging.DEBUG)
    cookie = signed_in()
    with later():
        login("wrong-" + TOKEN)
    get("/admin?token=" + TOKEN)
    get("/admin/api/overview", cookie)
    out = capfd.readouterr()
    ours = [r.getMessage() for r in caplog.records if not r.name.startswith("httpx")]
    for text in (out.out, "\n".join(ours), db_dump(store.path),
                 "\n".join(s.to_json() for s in panel.spans()), repr(log.recent(limit=100))):
        assert TOKEN not in text
    # the app's own stderr (the test client's request line, which quotes the URL, is httpx's)
    assert TOKEN not in "\n".join(line for line in out.err.splitlines() if "HTTP Request" not in line)


def test_a_token_in_the_url_never_signs_anyone_in(panel):
    for path in ["/admin", *DATA_ROUTES]:
        r = get(path, token=TOKEN)
        assert r.status_code == 401, (path, r.status_code)
        assert not r.headers.get_list("set-cookie")
    with later():
        r = client().post(f"/admin/login?token={TOKEN}", json={}, headers=someone())
    assert r.status_code in (400, 401, 422) and not r.headers.get_list("set-cookie")


def test_admin_routes_ignore_the_demo_token(panel, monkeypatch):
    monkeypatch.setattr(guards, "DEMO_TOKEN", "fake-demo-token")
    for path in DATA_ROUTES[:2]:
        demo = client().get(path, headers={**hdr(), "x-demo-token": "fake-demo-token"},
                            params={"token": "fake-demo-token"})
        assert demo.status_code == 401
    cookie = signed_in()  # sends no demo token
    assert get("/admin", cookie).status_code == 200
    for path in DATA_ROUTES[:2]:
        assert get(path, cookie).status_code == 200


def test_every_admin_response_carries_the_protective_headers(panel):
    cookie = signed_in()
    who = someone()
    with later():
        answers = [login(), *[login("wrong", who) for _ in range(6)],
                   client().post("/admin/logout", headers={**someone(), **cookie})]
    answers += [get(p) for p in ["/admin", *DATA_ROUTES]]
    answers += [get(p, cookie) for p in ["/admin", *DATA_ROUTES]]
    answers.append(get("/admin/api/requests", cookie, result="nonsense"))
    assert {200, 204, 401, 404, 422, 429} <= {r.status_code for r in answers}
    for r in answers:
        where = (r.request.method, str(r.request.url), r.status_code)
        assert r.headers.get("cache-control") == "no-store", where
        assert r.headers.get("x-frame-options") == "DENY", where
        assert r.headers.get("content-security-policy"), where


def test_logout_answers_204_and_clears_the_cookie(panel):
    cookie = signed_in()
    r = client().post("/admin/logout", headers={**someone(), **cookie})
    assert r.status_code == 204
    got = morsel(r)
    assert got["path"] == "/admin"
    assert got.value in ("", '""') or got["max-age"] == "0"
    assert got["max-age"] == "0" or "1970" in got["expires"]


# ---- the top line and the parts ----------------------------------------------

def test_an_unused_tutor_says_nobody_has_used_it_and_every_part_is_quiet(admin):
    got = admin("/admin/api/overview")
    assert got["headline"] == NOBODY
    assert isinstance(got["detail"], str)
    assert got["last_failure_at"] is None
    assert [p["id"] for p in got["parts"]] == PART_IDS
    for p in got["parts"]:
        assert set(p) == {"id", "state", "failed", "fallback", "last_at"}
        assert (p["state"], p["failed"], p["fallback"]) == ("quiet", 0, 0), p


def test_a_good_learner_request_says_the_tutor_is_working(admin):
    new_session()
    got = admin("/admin/api/overview")
    assert got["headline"] == WORKING and got["last_failure_at"] is None
    for part in ("page", "storage"):
        assert parts(admin)[part]["state"] == "working"
        datetime.fromisoformat(parts(admin)[part]["last_at"].replace("Z", "+00:00"))


def test_a_refused_request_is_not_a_good_signal_for_page_and_storage(admin):
    assert set_format("nope").status_code == 404
    got = parts(admin)
    assert got["page"]["state"] == "quiet" and got["storage"]["state"] == "quiet"


@pytest.mark.parametrize("step, part", EVENT_STEPS)
def test_a_failed_step_marks_its_part_failing_and_the_top_line_names_it(admin, events, step, part):
    events.record(step, "failed", "Boom")
    got = admin("/admin/api/overview")
    states = {p["id"]: p["state"] for p in got["parts"]}
    assert states == {**{p: "quiet" for p in PART_IDS}, part: "failing"}
    assert got["headline"] == f"The tutor is failing at the {PART_NAMES[part]}"
    at = datetime.fromisoformat(got["last_failure_at"].replace("Z", "+00:00"))
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    assert abs((datetime.now(timezone.utc) - at).total_seconds()) < 60


@pytest.mark.parametrize("name, part", OK_SPANS)
def test_a_step_that_went_well_marks_its_part_working(admin, tracing, name, part):
    ok_span(tracing, name)
    states = {p: v["state"] for p, v in parts(admin).items()}
    assert states == {**{p: "quiet" for p in PART_IDS}, part: "working"}


@pytest.mark.parametrize("signals, state", [
    (["ok", "failed"], "failing"),
    (["failed", "ok"], "recovered"),
    (["fallback", "ok"], "recovered"),
    (["ok", "fallback"], "recovered"),
    (["failed", "fallback"], "recovered"),
    (["fallback", "failed"], "failing"),
], ids=lambda v: "-".join(v) if isinstance(v, list) else v)
def test_a_parts_state_follows_its_newest_signal(admin, tracing, events, signals, state):
    for signal in signals:
        if signal == "ok":
            ok_span(tracing, "sandbox")
        else:
            events.record("sandbox", signal, "Boom")
    got = parts(admin)["run"]
    assert got["state"] == state
    assert got["failed"] == signals.count("failed")
    assert got["fallback"] == signals.count("fallback")


def test_counts_and_states_cover_only_the_last_24_hours(admin, mod, store, log):
    old = timedelta(hours=25)
    log.add({"at": (datetime.now(timezone.utc) - old).isoformat(timespec="microseconds"),
             "trace_id": "a" * 32, "session": "", "path": "", "step": "sandbox",
             "outcome": "failed", "reason": "Boom", "detail": "", "ms": None})
    mod.StoreExporter(store).export([made_span("jev_screen", age=old)])
    got = admin("/admin/api/overview")
    assert got["headline"] == NOBODY
    assert all((p["state"], p["failed"]) == ("quiet", 0) for p in got["parts"]), got["parts"]


@pytest.mark.parametrize("count, words", [(1, "1 request"), (2, "2 requests")])
def test_past_failures_are_counted_in_the_top_line_once_everything_works_again(
        admin, monkeypatch, count, words):
    sid = new_session()
    for _ in range(count):
        failed_run(monkeypatch, sid)
    assert run(sid).status_code == 200
    got = admin("/admin/api/overview")
    assert got["headline"] == f"The tutor is working, but {words} failed in the last 24 hours"
    assert parts(admin)["run"]["state"] == "recovered"
    assert got["last_failure_at"]


def test_the_overview_shows_todays_spend_and_the_daily_cap(admin):
    spend = admin("/admin/api/overview")["spend"]
    assert (spend["today_usd"], spend["cap_usd"]) == (0, guards.DAILY_USD_CAP)
    cost.DAILY.add(1.25)
    assert admin("/admin/api/overview")["spend"]["today_usd"] == pytest.approx(1.25)


# ---- recent requests ----------------------------------------------------------

def test_everything_a_learner_did_is_listed_newest_first_in_plain_words(admin, monkeypatch):
    _judge_models(monkeypatch)
    sid = new_session()
    run(sid)
    tutor(sid)
    submit(sid)
    respond(agent_session())
    assert set_format(sid).status_code == 200
    with pytest.MonkeyPatch.context() as m:
        _fake_lesson_models(m)
        assert "session_ready" in start_stream().text
    monkeypatch.setattr(llm, "complete_messages", lambda *a, **k: "hello")
    ticket = run_tokens.issue("run-198", 60)
    r = client().post("/gateway/v1/chat/completions",
                      headers={**hdr(), "authorization": f"Bearer {ticket}"},
                      json={"model": llm.TEACHER_DEFAULT_MODEL,
                            "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200, r.text
    got = listed(admin)
    assert [x["action"] for x in got] == [
        "Project code asked a model", "Started a map lesson", "Changed the format",
        "Answered a lesson", "Submitted for review", "Asked the tutor", "Ran their code",
        "Started a course"]
    assert got[0]["trace_id"] == r.headers["x-trace-id"]
    for row in got:
        assert set(row) == ROW_KEYS
        assert isinstance(row["ms"], int) and row["ms"] >= 0
        assert isinstance(row["cost_usd"], (int, float)) and row["cost_usd"] >= 0
    ats = [datetime.fromisoformat(x["at"].replace("Z", "+00:00")) for x in got]
    assert ats == sorted(ats, reverse=True)


def test_page_reads_health_checks_and_admin_calls_are_not_listed_or_counted(admin):
    for path in ["/health", "/courses", "/courses/support_bot", "/nope", "/agent/sessions/x",
                 "/admin", "/admin/api/overview", "/admin/nope"]:
        get(path)
        get(path, admin.cookie)
    report()
    with later():
        login("wrong")
        login()
    assert listed(admin) == []
    got = parts(admin)
    assert got["storage"]["state"] == "quiet"
    assert got["page"]["state"] == "recovered"  # the browser report, nothing else


def test_admin_calls_alone_leave_the_tutor_unused(admin):
    for path in ["/admin", *DATA_ROUTES[:2]]:
        get(path, admin.cookie)
    with later():
        login()
    got = admin("/admin/api/overview")
    assert got["headline"] == NOBODY
    assert all(p["state"] == "quiet" for p in got["parts"])


def test_each_request_says_whether_it_was_ok_refused_fell_back_or_failed(admin, jev, monkeypatch):
    sid = new_session()
    ok = run(sid)
    refused = set_format("nope")
    broke = failed_run(monkeypatch, sid)
    jev.down = True
    hidden = tutor(sid)
    assert hidden.status_code == 200  # the learner saw a reply, a step failed underneath
    jev.down = False
    with pytest.MonkeyPatch.context() as m:
        backup_answers(m)
        weaker = tutor(sid)
        assert weaker.json()["text"] == "From backup."
    got = {x["trace_id"]: x["result"] for x in listed(admin)}
    wanted = {ok: "ok", refused: "refused", broke: "failed", hidden: "failed", weaker: "fallback"}
    assert {r.headers["x-trace-id"]: got[r.headers["x-trace-id"]] for r in wanted} == {
        r.headers["x-trace-id"]: v for r, v in wanted.items()}


def test_a_browser_report_does_not_turn_a_request_into_a_fallback(admin, log):
    r = run(new_session())
    assert report(trace_id=r.headers["x-trace-id"]).status_code == 204
    assert [e["step"] for e in log.recent(trace_id=r.headers["x-trace-id"])] == ["browser"]
    got = {x["trace_id"]: x["result"] for x in listed(admin)}
    assert got[r.headers["x-trace-id"]] == "ok"


def test_failures_and_fallbacks_can_be_filtered(admin, monkeypatch):
    sid = new_session()
    broke = failed_run(monkeypatch, sid)
    with pytest.MonkeyPatch.context() as m:
        backup_answers(m)
        weaker = tutor(sid)
    for _ in range(3):
        run(sid)
    for result, r in (("failed", broke), ("fallback", weaker)):
        got = listed(admin, result=result, limit=2)  # older than the first unfiltered page
        assert [(x["trace_id"], x["result"]) for x in got] == [(r.headers["x-trace-id"], result)]


@pytest.mark.parametrize("bad", ["ok", "refused", "nonsense", "FAILED"])
def test_any_other_result_filter_gets_422(admin, bad):
    assert get("/admin/api/requests", admin.cookie, result=bad).status_code == 422


def test_the_list_pages_backwards_with_next(admin):
    sent = [set_format("nope").headers["x-trace-id"] for _ in range(5)]
    seen, params, sizes = [], {"limit": 2}, []
    for _ in range(5):
        got = admin("/admin/api/requests", **params)
        seen += [x["trace_id"] for x in got["requests"]]
        sizes.append(len(got["requests"]))
        if got["next"] is None:
            break
        params = {"limit": 2, "before": got["next"]}
    assert seen == sent[::-1] and sizes == [2, 2, 1]


def test_the_list_shows_30_by_default_and_never_more_than_100(admin):
    for _ in range(101):
        set_format("nope")
    got = admin("/admin/api/requests")
    assert len(got["requests"]) == 30 and got["next"]
    r = get("/admin/api/requests", admin.cookie, limit=1000)
    assert r.status_code == 422 or len(r.json()["requests"]) == 100
    assert len(listed(admin, limit=100)) == 100


def test_an_empty_list_has_no_next(admin):
    assert admin("/admin/api/requests") == {"requests": [], "next": None}


def test_a_requests_cost_adds_up_its_priced_model_calls(admin, panel):
    with pytest.MonkeyPatch.context() as m:
        _fake_lesson_models(m)
        r = start_stream()
    priced = [attrs(s)["cost_usd"] for s in panel.spans()
              if tid(s) == r.headers["x-trace-id"] and "cost_usd" in attrs(s)]
    assert len(priced) >= 2 and sum(priced) > 0
    [row] = listed(admin)
    assert row["cost_usd"] == pytest.approx(sum(priced), abs=1e-6)
    assert detail(admin, r)["cost_usd"] == row["cost_usd"]


# ---- one request, step by step ------------------------------------------------

def test_opening_a_request_shows_its_steps_in_time_order(admin, model):
    sid = new_session()
    run(sid)
    model.replies = [turn("help", 1, "Which id is missing?")]
    r = tutor(sid)
    got = detail(admin, r)
    [row] = [x for x in listed(admin) if x["trace_id"] == r.headers["x-trace-id"]]
    assert {k: got[k] for k in ROW_KEYS} == row
    assert set(got) == ROW_KEYS | {"steps", "links"}
    names = [s["name"] for s in got["steps"]]
    assert {"jev_screen", "teacher", "leak_check"} <= set(names), names
    assert names.index("jev_screen") < names.index("teacher") < names.index("leak_check")
    assert not [n for n in names if n.startswith("POST ") or n in ("tutor_turn", "lesson_build")]
    starts = [s["start_ms"] for s in got["steps"]]
    assert starts == sorted(starts) and 0 <= starts[0] and starts[-1] <= got["ms"] + 50
    for s in got["steps"]:
        assert set(s) == STEP_KEYS
        assert isinstance(s["label"], str) and s["label"]


def test_a_lesson_build_leaves_out_the_wrapper_spans(admin, panel):
    with pytest.MonkeyPatch.context() as m:
        _fake_lesson_models(m)
        r = start_stream()
    names = [s["name"] for s in detail(admin, r)["steps"]]
    assert names and not [n for n in names
                          if n.startswith("POST ") or n in ("tutor_turn", "lesson_build")], names


def test_a_broken_step_is_shown_with_its_reason_and_detail(admin, jev):
    sid = new_session()
    jev.down, jev.cause_text = True, "no api key"
    r = tutor(sid)
    got = detail(admin, r)
    broken = [s for s in got["steps"] if s["reason"] == "TypeSafeBoom" and s["ms"] is None]
    assert broken, got["steps"]
    assert broken[0]["outcome"] == "failed" and "no api key" in broken[0]["detail"]
    assert got["result"] == "failed"


@pytest.mark.parametrize("bad", ["0" * 32, "f" * 32, "abc", "g" * 32, "a" * 33,
                                 "%27%20OR%201=1--"])
def test_an_unknown_or_malformed_id_is_404(admin, bad):
    tutor(new_session())
    assert get(f"/admin/api/requests/{bad}", admin.cookie).status_code == 404
    assert listed(admin)  # the route exists and there is something to find


def test_links_go_to_the_trace_in_logfire_and_langsmith(admin, panel, monkeypatch):
    monkeypatch.setenv("LOGFIRE_PROJECT_URL", "https://logfire.example.invalid/me/proj")
    monkeypatch.setenv("LANGSMITH_PROJECT_URL", "https://smith.example.invalid/o/1/projects/p/2")
    sid = new_session()
    panel.clear()
    r = tutor(sid)
    trace_id = r.headers["x-trace-id"]
    [top] = [s for s in panel.agent() if str(attrs(s).get("langsmith.is_root")).lower() == "true"]
    run_id = uuid.UUID(int=top.context.span_id)
    assert detail(admin, r)["links"] == {
        "logfire": f"https://logfire.example.invalid/me/proj?q=trace_id%3D%27{trace_id}%27",
        "langsmith": f"https://smith.example.invalid/o/1/projects/p/2/r/{run_id}?poll=true"}


def test_a_request_with_no_agent_step_has_no_langsmith_link(admin, monkeypatch):
    monkeypatch.setenv("LOGFIRE_PROJECT_URL", "https://logfire.example.invalid/me/proj")
    monkeypatch.setenv("LANGSMITH_PROJECT_URL", "https://smith.example.invalid/o/1/projects/p/2")
    links = detail(admin, run(new_session()))["links"]
    assert links["langsmith"] is None and links["logfire"].startswith("https://logfire.example")


@pytest.mark.parametrize("value", [None, "", "http://plain.example.invalid/p",
                                   "javascript:alert(1)", "//example.invalid/p"])
def test_an_unset_or_non_https_setting_gives_no_link(admin, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv("LOGFIRE_PROJECT_URL", value)
        monkeypatch.setenv("LANGSMITH_PROJECT_URL", value)
    assert detail(admin, tutor(new_session()))["links"] == {"logfire": None, "langsmith": None}


def test_no_learner_text_code_reply_or_key_is_on_the_panel(admin, store, model, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", f"{MARK}-key")
    _judge_models(monkeypatch)
    sid = new_session()
    sent = [run(sid, f"x = '{MARK}-code'")]
    model.replies = [turn(text=f"{MARK}-reply?")]
    sent.append(tutor(sid, text=f"{MARK}-question"))
    sent.append(client().post(f"/agent/sessions/{sid}/submit", headers=hdr(), json={
        "action_id": "s-198", "milestone_id": "order_status_tool",
        "explanation": f"because {MARK}-explanation"}))
    model.replies = [f"{MARK}-badreply", turn()]
    sent.append(respond(agent_session(), f"{MARK}-answer"))
    sent.append(failed_run(monkeypatch, sid, f"refused for key {MARK}-key"))
    bodies = [get("/admin", admin.cookie).text, get("/admin/api/overview", admin.cookie).text,
              get("/admin/api/requests", admin.cookie, limit=100).text]
    assert len(listed(admin)) == 6
    bodies += [json.dumps(detail(admin, r)) for r in sent]
    for body in bodies:
        assert MARK not in body, body[max(0, body.find(MARK) - 200): body.find(MARK) + 100]
    assert MARK not in db_dump(store.path)


def test_every_step_name_the_code_uses_belongs_to_a_part():
    """A renamed step would leave its part's state stale without any error."""
    from pathlib import Path
    src = Path(__file__).parents[1] / "src"
    code = "\n".join(p.read_text() for p in [*src.glob("agent/*.py"), *src.glob("tools/*.py"), *src.glob("shift/*.py"), *src.glob("street/*.py"), src / "course.py", src / "course_graph.py"])
    from src.server import panel
    for name in panel._SPAN_PART:
        assert f'"{name}' in code, name


def test_every_learner_route_is_listed_on_the_panel():
    """A new route a learner can post to must be named, or the panel never shows it."""
    from src.harness import traces
    from src.server import app as app_mod
    posts = {path for path, methods in app_mod.app.openapi()["paths"].items()
             if "post" in methods and path.startswith(("/agent/", "/courses/"))}
    assert posts <= set(traces.ACTIONS)


def test_every_failure_the_code_can_save_has_a_plain_name():
    """A new failure step must not reach the panel under its code name."""
    import re
    from pathlib import Path

    from src.server import panel
    code = "\n".join(p.read_text() for p in (Path(__file__).parents[1] / "src").rglob("*.py"))
    saved = set(re.findall(r'events\.failure\(\s*"([a-z_]+)"', code))
    assert saved and saved <= set(panel._LABELS)
    assert saved - set(panel._EVENT_PART) == {"teacher_tool"}  # only makes the tutor ask again


def test_every_tutor_tool_has_a_plain_name():
    from src.agent.tools import TurnTools
    from src.server import panel
    tools = [t for made in (TurnTools({}, kind="lesson"), TurnTools({}, milestone=object()))
             for t in made.tools()]
    assert {f"tool:{t.name}" for t in tools} <= set(panel._LABELS)


def test_a_run_boxs_model_call_does_not_mark_saved_work_as_working_again(admin, events, monkeypatch):
    """The gateway never touches the session store (Codex on PR 210)."""
    events.record("session_store", "failed", "StoreUnavailable")
    monkeypatch.setattr(llm, "complete_messages", lambda *a, **k: "hello")
    ticket = run_tokens.issue("run-198-store", 60)
    r = client().post("/gateway/v1/chat/completions",
                      headers={**hdr(), "authorization": f"Bearer {ticket}"},
                      json={"model": llm.TEACHER_DEFAULT_MODEL,
                            "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200, r.text
    assert parts(admin)["storage"]["state"] == "failing"
    new_session()
    assert parts(admin)["storage"]["state"] == "recovered"


def test_a_wrong_tool_call_that_was_asked_again_is_not_a_backup(admin, monkeypatch):
    from src.harness import events as real
    from src.server import app as app_mod
    tutor_turn = app_mod.teach_with_leak_check

    def once(*args, **kwargs):
        real.failure("teacher_tool", "fallback", ValueError("bad"))
        return tutor_turn(*args, **kwargs)
    monkeypatch.setattr(app_mod, "teach_with_leak_check", once)
    r = tutor(new_session())
    got = detail(admin, r)
    assert got["result"] == "ok" and "teacher_tool" in [s["name"] for s in got["steps"]]
    assert listed(admin)[0]["result"] == "ok"


def test_first_writes_to_a_new_file_at_the_same_moment_are_all_kept(mod, tmp_path):
    import threading
    for n in range(60):  # without the lock, about 1 in 10 of these lost a write
        store, start = mod.TraceStore(tmp_path / f"{n}.sqlite"), threading.Barrier(4)
        kept = []

        def write():
            start.wait()
            kept.append(store.add([mod._row(made_span("teacher"))]))
        threads = [threading.Thread(target=write) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert kept == [True] * 4

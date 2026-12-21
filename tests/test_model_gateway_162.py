"""Issue #162: a model gateway so a Run box can call a model without a key or open network.

Assumed public interface (from the issue's Interface section):
  - Milestone.calls_model: bool = False
  - src.checks.run_tests(..., calls_model=False): a model-calling Run gets a Modal box with an
    outbound allowlist (gateway host only) and exactly four env vars on the exec; others keep
    block_network=True and no policy
  - src.server.run_tokens: issue(run_id, ttl_s) -> str, verify(token) -> RunTicket | None,
    finish(run_id); tickets carry .usd and .calls
  - POST /gateway/v1/chat/completions with "Authorization: Bearer <run token>":
    200 OpenAI-shaped, 401 bad token, 400 model not allowed, 402 USD cap, 429 call cap
  - the gateway reaches the model through src.llm.complete_messages(messages, *, model,
    max_tokens, label) -> str (ASSUMED name; replaced by the real one if the plan names it
    differently). The fake below records cost through the existing meter like the real one.
Placeholders: USD cap 0.05, 20 calls per Run. No network, no API key, no live model.
"""

from __future__ import annotations

import sys
import time
import types

import pytest
from fastapi.testclient import TestClient

import src.course as course_mod
import src.harness.cost as cost
import src.llm as llm
import src.server.app as app_mod
import src.server.guards as guards
from src.checks import run_tests
from src.schemas import Milestone

URL = "/gateway/v1/chat/completions"
GATEWAY = "https://gateway.example.test"
MODEL = llm.TEACHER_DEFAULT_MODEL
SECRET_ENV = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY")


# ---- fake Modal ----------------------------------------------------------------------------

class _Rec:
    def __init__(self, name, *a, **k):
        self.name, self.a, self.k = name, a, k


class FakeBox:
    instances: list["FakeBox"] = []

    def __init__(self, kwargs):
        self.create_kwargs = kwargs
        self.exec_kwargs: list[dict] = []
        self.tokens_seen_valid: list[bool] = []
        self.terminated = 0

    @property
    def filesystem(self):
        class FS:
            def write_text(self, *a):
                pass

            def stat(self, p):
                raise FileNotFoundError(p)

            def read_bytes(self, p):
                raise FileNotFoundError(p)

        return FS()

    def exec(self, *cmd, **kw):
        self.exec_kwargs.append(kw)
        return types.SimpleNamespace(wait=lambda: 0, returncode=0)

    def terminate(self):
        self.terminated += 1

    @classmethod
    def create(cls, *a, **kw):
        box = cls(kw)
        cls.instances.append(box)
        return box


@pytest.fixture
def modal_env(monkeypatch, tmp_path):
    FakeBox.instances = []
    mod = types.ModuleType("modal")
    exc = types.ModuleType("modal.exception")
    exc.TimeoutError = type("FakeTimeout", (Exception,), {})
    mod.exception = exc
    mod.Sandbox = FakeBox

    class Any:
        def __call__(self, *a, **k):
            return self

        def __getattr__(self, n):
            if n.startswith("__"):
                raise AttributeError(n)
            return self

    mod.App = Any()
    mod.Image = Any()
    mod.OutboundPolicy = lambda **k: _Rec("policy", **k)
    route = types.SimpleNamespace(
        tls=lambda **k: _Rec("tls", **k),
        any=lambda: types.SimpleNamespace(block=lambda: _Rec("block")),
    )
    mod.OutboundRoute = route
    monkeypatch.setitem(sys.modules, "modal", mod)
    monkeypatch.setitem(sys.modules, "modal.exception", exc)
    monkeypatch.setenv("ADAPTIVE_LEARNING_RUNNER", "modal")
    monkeypatch.setenv("ADAPTIVE_LEARNING_GATEWAY_URL", GATEWAY)
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    for k in SECRET_ENV:
        monkeypatch.setenv(k, "sk-server-secret")
    monkeypatch.setenv("MODAL_TOKEN_SECRET", "modal-secret")
    return FakeBox


def _run(tmp_path, **kw):
    t = tmp_path / "test_x.py"
    t.write_text("def test_a():\n    assert True\n")
    return run_tests([t], "x.py", "x = 1", runs=1, timeout=5, **kw)


# ---- fake model + server -------------------------------------------------------------------

@pytest.fixture
def model_calls(monkeypatch, tmp_path):
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily.json"))
    class Log(list):
        state: dict = {}

    log = Log()
    state = {"out_tokens": 0}

    def fake(messages, *, model, max_tokens=1000, label="gateway"):
        log.append({"messages": messages, "model": model})
        cost.record("claude-sonnet-4-6", {"input_tokens": 0, "output_tokens": state["out_tokens"]})
        return "hello from the fake model"

    monkeypatch.setattr(llm, "complete_messages", fake, raising=False)
    log.state = state
    return log


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(guards, "DEMO_TOKEN", "demo-secret", raising=False)  # gateway is not behind it
    return TestClient(app_mod.app)


def _tokens():
    from src.server import run_tokens
    return run_tokens


def call(client, token="__none__", model=MODEL, **over):
    headers = {} if token == "__none__" else {"Authorization": f"Bearer {token}"}
    body = {"model": model, "messages": [{"role": "user", "content": "hi"}], **over}
    return client.post(URL, json=body, headers=headers)


# ---- AC1: token + env ----------------------------------------------------------------------

def test_model_run_gets_a_fresh_single_run_token_and_only_four_env_vars(modal_env, tmp_path):
    _run(tmp_path, calls_model=True)
    _run(tmp_path, calls_model=True)
    boxes = modal_env.instances
    envs = [b.exec_kwargs[0]["env"] for b in boxes]
    for env in envs:
        assert set(env) == {"LF_GATEWAY_URL", "LF_RUN_TOKEN", "OPENAI_BASE_URL", "OPENAI_API_KEY"}
        assert env["LF_GATEWAY_URL"] == env["OPENAI_BASE_URL"]
        assert env["LF_RUN_TOKEN"] == env["OPENAI_API_KEY"]
        assert env["LF_GATEWAY_URL"].startswith(GATEWAY)
        assert not any("sk-server-secret" in v or "modal-secret" in v for v in env.values())
    assert envs[0]["LF_RUN_TOKEN"] != envs[1]["LF_RUN_TOKEN"]
    assert len(envs[0]["LF_RUN_TOKEN"]) >= 32
    # the Run is over, so its token no longer works
    assert _tokens().verify(envs[0]["LF_RUN_TOKEN"]) is None


def test_token_is_valid_while_the_run_is_in_progress(modal_env, tmp_path, monkeypatch):
    seen = []
    orig = FakeBox.exec

    def spy(self, *cmd, **kw):
        seen.append(_tokens().verify(kw["env"]["LF_RUN_TOKEN"]))
        return orig(self, *cmd, **kw)

    monkeypatch.setattr(FakeBox, "exec", spy)
    _run(tmp_path, calls_model=True)
    assert seen and all(t is not None for t in seen)


# ---- AC2: network allowlist ----------------------------------------------------------------

def test_model_run_box_allows_only_the_gateway_domain(modal_env, tmp_path):
    _run(tmp_path, calls_model=True)
    kw = modal_env.instances[0].create_kwargs
    assert not kw.get("block_network")
    policy = kw["outbound_policy"]
    tls, block = policy.k["routes"]
    assert tls.name == "tls" and tls.k["domains"] == ["gateway.example.test"]
    assert block.name == "block"


def test_other_pieces_keep_block_network_and_no_policy(modal_env, tmp_path):
    _run(tmp_path)
    kw = modal_env.instances[0].create_kwargs
    assert kw["block_network"] is True and "outbound_policy" not in kw
    env = modal_env.instances[0].exec_kwargs[0].get("env") or {}
    assert not any(k.startswith(("LF_", "OPENAI_")) for k in env)


def test_milestone_calls_model_defaults_to_false():
    assert Milestone.model_fields["calls_model"].default is False


def test_course_passes_the_piece_flag_to_the_runner(monkeypatch):
    seen = []

    def fake(files, sub, content, **kw):
        seen.append(kw.get("calls_model"))
        return 1, 1, []

    monkeypatch.setattr(course_mod, "run_tests", fake)
    course = course_mod.load_course("courses/support_bot")
    m = course.milestones[0]
    m.calls_model = True
    from src.schemas import Submission
    course.check_submission(Submission(id="s", learner_id="l", milestone_id=m.id, content="x=1",
                                       submitted_at=__import__("datetime").datetime.now(
                                           __import__("datetime").timezone.utc)), m.id, runs=1)
    assert seen == [True]


def test_reference_check_never_issues_a_token(monkeypatch, modal_env):
    rt = _tokens()
    issued = []
    monkeypatch.setattr(rt, "issue", lambda *a, **k: issued.append(a) or "t" * 40)
    course = course_mod.load_course("courses/support_bot")
    for m in course.milestones:
        m.calls_model = True
    try:
        course.run_reference_solution()
    except Exception:
        pass
    assert issued == []


# ---- run tokens ----------------------------------------------------------------------------

def test_tokens_are_random_verifiable_and_end_with_the_run():
    rt = _tokens()
    a, b = rt.issue("r1", 60), rt.issue("r2", 60)
    assert a != b and len(a) >= 32
    t = rt.verify(a)
    assert t is not None and t.usd == 0 and t.calls == 0
    assert rt.verify("nope") is None and rt.verify("") is None
    rt.finish("r1")
    assert rt.verify(a) is None
    assert rt.verify(b) is not None


def test_expired_token_does_not_verify():
    rt = _tokens()
    tok = rt.issue("r-exp", 0.05)
    time.sleep(0.15)
    assert rt.verify(tok) is None


# ---- AC3: the route ------------------------------------------------------------------------

def test_valid_token_gets_an_openai_shaped_reply_and_uses_the_server_model_path(client, model_calls):
    tok = _tokens().issue("r-ok", 60)
    r = call(client, tok)  # also proves the route is outside the demo token gate
    assert r.status_code == 200
    body = r.json()
    assert body["choices"][0]["message"] == {"role": "assistant", "content": "hello from the fake model"}
    assert "usage" in body
    assert len(model_calls) == 1 and model_calls[0]["model"] == MODEL
    assert model_calls[0]["messages"][-1]["content"] == "hi"


# ---- AC4: bad tokens -----------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["missing", "wrong", "expired", "finished"])
def test_bad_token_gets_401_and_no_model_call(client, model_calls, kind):
    rt = _tokens()
    if kind == "missing":
        r = call(client)
    elif kind == "wrong":
        r = call(client, "not-a-real-token")
    elif kind == "expired":
        tok = rt.issue("r-e", 0.05)
        time.sleep(0.15)
        r = call(client, tok)
    else:
        tok = rt.issue("r-f", 60)
        rt.finish("r-f")
        r = call(client, tok)
    assert r.status_code == 401
    assert model_calls == []


# ---- AC5: caps -----------------------------------------------------------------------------

def test_usd_cap_gives_402_with_a_message_and_no_further_call(client, model_calls):
    rt = _tokens()
    tok = rt.issue("r-usd", 60)
    model_calls.state["out_tokens"] = 4000  # 4000 * $15/M = $0.06, over the $0.05 cap
    assert call(client, tok).status_code == 200
    assert rt.verify(tok).usd >= 0.05
    r = call(client, tok)
    assert r.status_code == 402
    assert "cap" in r.text.lower() or "limit" in r.text.lower()
    assert len(model_calls) == 1


def test_call_cap_gives_429_after_20_calls(client, model_calls):
    tok = _tokens().issue("r-calls", 60)
    for _ in range(20):
        assert call(client, tok).status_code == 200
    r = call(client, tok)
    assert r.status_code == 429
    assert len(model_calls) == 20
    assert _tokens().verify(tok).calls == 20


def test_gateway_spend_counts_toward_the_existing_cost_meter(client, model_calls):
    tok = _tokens().issue("r-meter", 60)
    model_calls.state["out_tokens"] = 1000  # $0.015
    before = cost.DAILY.today_usd()
    assert call(client, tok).status_code == 200
    assert cost.DAILY.today_usd() == pytest.approx(before + 0.015)
    assert _tokens().verify(tok).usd == pytest.approx(0.015)


def test_one_runs_spend_does_not_cap_another_run(client, model_calls):
    rt = _tokens()
    a, b = rt.issue("r-a", 60), rt.issue("r-b", 60)
    model_calls.state["out_tokens"] = 4000
    call(client, a)
    assert call(client, a).status_code == 402
    assert call(client, b).status_code == 200


# ---- AC6: model allowlist ------------------------------------------------------------------

def test_model_not_on_the_allowed_list_is_refused(client, model_calls):
    tok = _tokens().issue("r-model", 60)
    r = call(client, tok, model="claude-opus-4-8")
    assert r.status_code == 400
    assert model_calls == []


# ---- AC7: milestone tests stay offline -----------------------------------------------------

def test_milestone_tests_in_the_box_get_no_provider_key(modal_env, tmp_path):
    """The only credential in a model-calling box is the Run token; tests use a fake model."""
    _run(tmp_path, calls_model=True)
    env = modal_env.instances[0].exec_kwargs[0]["env"]
    assert not set(env) & (set(SECRET_ENV) | {"MODAL_TOKEN_SECRET", "MODAL_TOKEN_ID"})


# ---- AC8: docs -----------------------------------------------------------------------------

def test_docs_mention_the_gateway():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert "gateway" in (root / "docs/DESIGN_DECISIONS.md").read_text().lower().split("## d-034")[-1]
    assert "ADAPTIVE_LEARNING_GATEWAY_URL" in (root / "DEPLOY.md").read_text()
    assert "gateway" in (root / "docs/PARKED.md").read_text().lower()
    assert "gateway" in (root / "docs/HOW_IT_WORKS.md").read_text().lower()

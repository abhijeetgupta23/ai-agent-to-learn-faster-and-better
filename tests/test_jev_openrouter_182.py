"""Story #182: send Jev checks through OpenRouter when there is no TypeSafe key.

Offline: `typesafe_sdk.TypeSafeClient` is replaced by a fake that records how it was
built and what it was asked.

Interface under test: llm.ask_jev, llm.jev_client_and_model, llm.JEV_OPENROUTER_BASE_URL,
llm.JEV_OPENROUTER_MODEL, and the four callers of ask_jev.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import typesafe_sdk

from src import llm, schemas
from src.harness import cost
from src.schemas import MethodQuestion

SAMPLE = Path(__file__).resolve().parent.parent / "courses" / "support_bot"
TS_KEY = "ts-test-key-182-abcdef"
OR_KEY = "sk-or-v1-test-key-182-abcdef"
OR_URL = "https://openrouter.ai/api"
QUESTION = MethodQuestion(id="q1", question="Routes by keyword?", wrong_answer="yes")


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for name in ("TYPESAFE_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))


@pytest.fixture
def built(monkeypatch):
    """Fake TypeSafeClient; returns the list of clients built."""
    clients = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.args, self.kwargs, self.models = args, kwargs, []
            clients.append(self)

        def system_one(self, state, questions, model):
            self.models.append(model)
            return SimpleNamespace(
                model=model,
                nouls={qid: SimpleNamespace(noul=0.1) for qid in questions},
                usage=SimpleNamespace(input_tokens=1000, output_tokens=10),
            )

    monkeypatch.setattr(typesafe_sdk, "TypeSafeClient", FakeClient)
    return clients


def _assert_openrouter(client):
    assert client.args == ()
    assert client.kwargs == {"api_key": OR_KEY, "base_url": OR_URL}


def _assert_plain(client):
    assert client.args == ()
    assert client.kwargs == {}


# ---- 1. TypeSafe key set: as today -----------------------------------------

@pytest.mark.parametrize("openrouter_set", [False, True])
@pytest.mark.parametrize("model", ["jev-latest", "jev-1", "typesafe/jev-1"])
def test_with_typesafe_key_the_client_and_model_are_unchanged(
        monkeypatch, built, openrouter_set, model):
    monkeypatch.setenv("TYPESAFE_API_KEY", TS_KEY)
    if openrouter_set:
        monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    assert llm.ask_jev("code", [QUESTION], model=model) == {"q1": pytest.approx(0.1)}
    assert len(built) == 1
    _assert_plain(built[0])
    assert built[0].models == [model]


# ---- 2. only an OpenRouter key: OpenRouter route ----------------------------

def test_interface_constants():
    assert llm.JEV_OPENROUTER_BASE_URL == OR_URL
    assert llm.JEV_OPENROUTER_MODEL == "~typesafe/jev-latest"


def test_without_typesafe_key_the_default_model_goes_through_openrouter(monkeypatch, built):
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    assert llm.ask_jev("code", [QUESTION]) == {"q1": pytest.approx(0.1)}
    assert len(built) == 1
    _assert_openrouter(built[0])
    assert built[0].models == ["~typesafe/jev-latest"]


@pytest.mark.parametrize("given,sent", [
    ("jev-latest", "~typesafe/jev-latest"),
    ("jev-1", "typesafe/jev-1"),
    ("jev-2.5-mini", "typesafe/jev-2.5-mini"),
    ("typesafe/jev-1", "typesafe/jev-1"),
    ("typesafe/jev-latest", "typesafe/jev-latest"),
    ("~typesafe/jev-latest", "~typesafe/jev-latest"),
])
def test_openrouter_model_ids_are_mapped(monkeypatch, built, given, sent):
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    llm.ask_jev("code", [QUESTION], model=given)
    _assert_openrouter(built[-1])
    assert built[-1].models == [sent]


def test_jev_client_and_model_returns_the_client_and_the_mapped_model(monkeypatch, built):
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    client, model = llm.jev_client_and_model("jev-latest")
    assert model == "~typesafe/jev-latest"
    assert client is built[-1]
    _assert_openrouter(client)


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_blank_typesafe_key_counts_as_not_set(monkeypatch, built, blank):
    monkeypatch.setenv("TYPESAFE_API_KEY", blank)
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    llm.ask_jev("code", [QUESTION])
    _assert_openrouter(built[-1])
    assert built[-1].models == ["~typesafe/jev-latest"]


def test_the_keys_are_read_at_call_time(monkeypatch, built):
    monkeypatch.setenv("TYPESAFE_API_KEY", TS_KEY)
    llm.ask_jev("code", [QUESTION])
    monkeypatch.delenv("TYPESAFE_API_KEY")
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    llm.ask_jev("code", [QUESTION])
    _assert_plain(built[0])
    _assert_openrouter(built[1])


# ---- 3. neither key ----------------------------------------------------------

@pytest.mark.parametrize("openrouter", [None, "", "   "])
def test_with_neither_key_the_client_is_built_with_no_arguments(monkeypatch, built, openrouter):
    if openrouter is not None:
        monkeypatch.setenv("OPENROUTER_API_KEY", openrouter)
    llm.ask_jev("code", [QUESTION])
    _assert_plain(built[-1])
    assert built[-1].models == ["jev-latest"]


def test_with_neither_key_the_sdk_failure_surfaces_as_jev_error():
    with pytest.raises(llm.JevError):  # real SDK: fails before any network call
        llm.ask_jev("code", [QUESTION])


@pytest.mark.parametrize("fails_in", ["constructor", "call"])
def test_the_openrouter_key_never_appears_in_the_error_text(monkeypatch, fails_in):
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    seen = []

    class Leaky:
        def __init__(self, **kwargs):
            seen.append(kwargs.get("api_key"))
            if fails_in == "constructor":
                raise ValueError(f"bad api_key {OR_KEY}")

        def system_one(self, state, questions, model):
            raise RuntimeError(f"401 for Authorization: Bearer {OR_KEY}")

    monkeypatch.setattr(typesafe_sdk, "TypeSafeClient", Leaky)
    with pytest.raises(llm.JevError) as err:
        llm.ask_jev("code", [QUESTION])
    assert seen == [OR_KEY]  # the OpenRouter route was the one that failed
    assert OR_KEY not in str(err.value)


# ---- 4. cost is recorded for every call --------------------------------------

@pytest.mark.parametrize("key_name,key", [
    ("TYPESAFE_API_KEY", TS_KEY),
    ("OPENROUTER_API_KEY", OR_KEY),
])
def test_cost_is_recorded_for_every_call(monkeypatch, built, key_name, key):
    monkeypatch.setenv(key_name, key)
    with cost.meter() as m:
        llm.ask_jev("code", [QUESTION])
        llm.ask_jev("code", [QUESTION], model="jev-1")
    assert m.n_calls == 2 and m.total_usd > 0
    assert cost.DAILY.today_usd() == pytest.approx(m.total_usd)
    if key_name == "OPENROUTER_API_KEY":
        assert [c.models for c in built] == [["~typesafe/jev-latest"], ["typesafe/jev-1"]]


# ---- 5. every caller gets the new route --------------------------------------

def _input_screen():
    from src.agent.guard_in import screen_message

    assert screen_message("my refund test fails").allowed


def _leak_check():
    from src.agent.checks_out import leak_check

    assert not leak_check("think about the input", "def f(): pass", 2).blocked


def _method_check():
    from src.course import load_course

    code = (SAMPLE / "milestones/02_refund/reference/support_agent.py").read_text()
    sub = schemas.Submission(id="s1", task_id="task_refund", learner_id="l1", content=code,
                             ts=datetime(2026, 1, 2, tzinfo=timezone.utc))
    load_course(SAMPLE).check_method(sub, "refund_tool")


def _pressure_screen():
    from src.agent.judge import judge_submission

    rubric = schemas.JudgeRubric(criteria=["works"], min_score=0, max_score=10, pass_score=5)
    verdict = judge_submission(
        "def f(): return 1", rubric=rubric, hints=[],
        teacher=lambda content, r: schemas.RubricScore(score=10, reason="fine"),
        stronger=lambda content, r, reason: True,
    )
    assert "jev_unavailable" not in verdict.flags


@pytest.mark.parametrize("caller", [_input_screen, _leak_check, _method_check, _pressure_screen],
                         ids=["input_screen", "leak_check", "method_check", "pressure_screen"])
def test_every_caller_goes_through_openrouter(monkeypatch, built, caller):
    monkeypatch.setenv("OPENROUTER_API_KEY", OR_KEY)
    caller()
    assert len(built) == 1
    _assert_openrouter(built[0])
    assert built[0].models == ["~typesafe/jev-latest"]

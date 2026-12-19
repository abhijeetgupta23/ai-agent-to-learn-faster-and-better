"""Story #138: teacher chat model via LangChain + cost-meter middleware. Offline."""

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage

from src import llm
from src.harness import cost


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in (
        "ADAPTIVE_LEARNING_TEACHER_PROVIDER",
        "ADAPTIVE_LEARNING_TEACHER_MODEL",
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))


def _msg(inp=100, out=50):
    return AIMessage(
        content="hi",
        usage_metadata={"input_tokens": inp, "output_tokens": out, "total_tokens": inp + out},
    )


class _CountingModel(GenericFakeChatModel):
    calls: int = 0

    def _generate(self, *a, **kw):
        self.calls += 1
        return super()._generate(*a, **kw)


def _run(model_name, cap=None, inp=100, out=50, usd_seed=0.0):
    from src.agent.middleware import CostMeterMiddleware

    model = _CountingModel(messages=iter([_msg(inp, out)]))
    agent = create_agent(
        model, middleware=[CostMeterMiddleware(cap_usd=cap, model_name=model_name)]
    )
    agent.invoke({"messages": [HumanMessage("hello")]})
    return model


def test_default_teacher_model_is_free_openrouter_and_env_overrides(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    m = llm.teacher_chat_model()
    assert m.model_name == "z-ai/glm-5.3:free"
    assert "openrouter.ai" in str(m.openai_api_base)
    monkeypatch.setenv("ADAPTIVE_LEARNING_TEACHER_MODEL", "other/model:free")
    assert llm.teacher_chat_model().model_name == "other/model:free"


def test_fake_model_call_adds_tokens_and_dollars_to_daily_spend():
    _run("claude-sonnet-4-6", cap=100.0, inp=1_000_000, out=0)
    assert cost.DAILY.today_usd() == pytest.approx(3.00)


def test_call_refused_before_model_when_daily_cap_reached():
    cost.DAILY.add(5.0)
    from src.agent.middleware import CostMeterMiddleware

    model = _CountingModel(messages=iter([_msg()]))
    agent = create_agent(model, middleware=[CostMeterMiddleware(cap_usd=5.0, model_name="x")])
    with pytest.raises(cost.BudgetExceeded):
        agent.invoke({"messages": [HumanMessage("hello")]})
    assert model.calls == 0
    assert cost.DAILY.today_usd() == pytest.approx(5.0)


def test_free_model_records_zero_dollars_and_is_not_refused(monkeypatch):
    assert cost.usd_for({"input_tokens": 10**6, "output_tokens": 10**6}, "z-ai/glm-5.3:free") == 0.0
    recorded = []
    real = cost.record
    monkeypatch.setattr(cost, "record", lambda m, u: recorded.append((m, u)) or real(m, u))
    model = _run("z-ai/glm-5.3:free", cap=1.0, inp=1234, out=56)
    assert model.calls == 1
    assert cost.DAILY.today_usd() == 0.0
    assert len(recorded) == 1
    model_id, usage = recorded[0]
    assert model_id == "z-ai/glm-5.3:free"
    assert usage["input_tokens"] == 1234 and usage["output_tokens"] == 56


def test_missing_openrouter_key_is_a_clear_config_error():
    with pytest.raises(llm.ConfigError, match="OPENROUTER_API_KEY"):
        llm.teacher_chat_model()


def test_unknown_provider_is_a_config_error():
    with pytest.raises(llm.ConfigError):
        llm.teacher_chat_model(provider="nonsense")


def test_cap_defaults_to_server_guard_cap(monkeypatch):
    from src.server import guards

    monkeypatch.setattr(guards, "DAILY_USD_CAP", 1.0)
    cost.DAILY.add(1.0)
    from src.agent.middleware import CostMeterMiddleware

    model = _CountingModel(messages=iter([_msg()]))
    agent = create_agent(model, middleware=[CostMeterMiddleware(model_name="x")])
    with pytest.raises(cost.BudgetExceeded):
        agent.invoke({"messages": [HumanMessage("hello")]})
    assert model.calls == 0


def test_cached_tokens_are_not_charged_twice(monkeypatch):
    """Codex on PR 146: LangChain input_tokens includes cache reads; charge them once."""
    from langchain_core.messages import AIMessage

    from src.agent.middleware import _usage_dict

    msg = AIMessage(
        content="x",
        usage_metadata={
            "input_tokens": 1_000_000,
            "output_tokens": 0,
            "total_tokens": 1_000_000,
            "input_token_details": {"cache_read": 1_000_000},
        },
    )
    usage = _usage_dict(msg)
    assert usage["input_tokens"] == 0
    assert usage["cache_read_input_tokens"] == 1_000_000
    assert abs(cost.usd_for(usage, "claude-sonnet-4-6") - 0.30) < 1e-9


def test_anthropic_provider_gets_an_anthropic_default_model(monkeypatch):
    """Codex on PR 146: switching provider must not keep the OpenRouter model id."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    m = llm.teacher_chat_model(provider="anthropic")
    assert m.model == llm.DEFAULT_MODEL
    assert not m.model.endswith(":free")

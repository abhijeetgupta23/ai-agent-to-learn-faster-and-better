"""
Story #105: model prices come live from LangSmith's price map, and spend can be
recomputed from saved tokens. Offline: a fake fetcher stands in for LangSmith.

Interface under test (new, in src/harness/prices.py and src/harness/cost.py):
  PriceBook(fetcher, store_dir, refresh_seconds=86400, now=callable -> aware datetime)
    .price_for(model, at=None) -> (prompt_usd_per_token, completion_usd_per_token)
    .require(model)            -> raises ModelNotPriced (names the model)
  prices.ModelNotPriced
  cost.PRICES                  -> process-wide PriceBook (tests monkeypatch it)
  cost.CALLS                   -> cost.CallLog(path); .read() -> list[dict]
  cost.usd_for(usage, model, at=None)
  cost.record(model, usage, at=None)
  cost.recompute_day(day, calls=None) -> float
"""
import json
import logging
from datetime import date, datetime, timedelta, timezone

import pytest

from src.harness import cost
from src.harness.prices import ModelNotPriced, PriceBook

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def row(name, pattern, prompt, completion, start=None):
    r = {"name": name, "match_pattern": pattern,
         "prompt_cost": prompt, "completion_cost": completion}
    if start is not None:
        r["start_time"] = start
    return r


ROWS = [
    row("claude-opus-4-8", r"^claude-opus-4-8$", 5e-6, 25e-6),
    row("claude-sonnet-4-6", r"^claude-sonnet-4-6$", 3e-6, 15e-6),
    row("claude-haiku-4-5", r"^claude-haiku-4-5(-\d+)?$", 1e-6, 5e-6),
    row("typesafe_jev", r"^jev(-latest|-preview|-\d+(\.\d+)*)?$", 4.2e-08, 0),
]


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class Fetcher:
    def __init__(self, rows=ROWS, error=None):
        self.rows, self.error, self.calls = rows, error, 0

    def __call__(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.rows


def book(tmp_path, fetcher=None, clock=None, **kw):
    return PriceBook(fetcher=fetcher or Fetcher(), store_dir=tmp_path,
                     now=clock or Clock(), **kw)


@pytest.fixture
def wired(tmp_path, monkeypatch):
    """Cost module wired to a fake price book, daily counter and call log under tmp_path."""
    b = book(tmp_path)
    monkeypatch.setattr(cost, "PRICES", b)
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily.json"))
    monkeypatch.setattr(cost, "CALLS", cost.CallLog(tmp_path / "calls.jsonl"))
    return b


# --- prices from the map ----------------------------------------------------

def test_claude_and_jev_get_prices_from_matching_rows(tmp_path):
    b = book(tmp_path)
    assert b.price_for("claude-opus-4-8") == (5e-6, 25e-6)
    assert b.price_for("claude-sonnet-4-6") == (3e-6, 15e-6)
    assert b.price_for("claude-haiku-4-5") == (1e-6, 5e-6)
    assert b.price_for("jev-latest") == (4.2e-08, 0)


def test_claude_costs_equal_todays_hardcoded_pricing(wired):
    usage = {"input_tokens": 1_000_000, "output_tokens": 500_000,
             "cache_read_input_tokens": 2_000_000, "cache_creation_input_tokens": 400_000}
    for model, p in {"claude-opus-4-8": (5.0, 25.0), "claude-sonnet-4-6": (3.0, 15.0),
                     "claude-haiku-4-5": (1.0, 5.0)}.items():
        expected = p[0] + 0.5 * p[1] + 2 * p[0] * 0.10 + 0.4 * p[0] * 1.25
        assert cost.usd_for(usage, model) == pytest.approx(expected)


def test_model_name_is_matched_by_regex_pattern(tmp_path):
    b = book(tmp_path)
    assert b.price_for("jev-1.14.0") == b.price_for("jev-latest") == (4.2e-08, 0)
    assert b.price_for("claude-haiku-4-5-20251001") == (1e-6, 5e-6)


def test_latest_start_time_on_or_before_call_time_wins(tmp_path):
    rows = [
        row("m-old", r"^m$", 1e-6, 1e-6, "2026-01-01T00:00:00Z"),
        row("m-new", r"^m$", 2e-6, 2e-6, "2026-06-01T00:00:00Z"),
        row("m-future", r"^m$", 9e-6, 9e-6, "2027-01-01T00:00:00Z"),
    ]
    b = book(tmp_path, Fetcher(rows))
    at = lambda y, m, d: datetime(y, m, d, tzinfo=timezone.utc)  # noqa: E731
    assert b.price_for("m", at=at(2026, 3, 1)) == (1e-6, 1e-6)
    assert b.price_for("m", at=at(2026, 6, 1)) == (2e-6, 2e-6)  # on the start time
    assert b.price_for("m", at=at(2026, 12, 1)) == (2e-6, 2e-6)  # future row not yet in effect


def test_row_without_start_time_applies_at_any_time(tmp_path):
    b = book(tmp_path, Fetcher([row("m", r"^m$", 3e-6, 4e-6)]))
    assert b.price_for("m", at=datetime(1999, 1, 1, tzinfo=timezone.utc)) == (3e-6, 4e-6)
    assert b.price_for("m", at=datetime(2999, 1, 1, tzinfo=timezone.utc)) == (3e-6, 4e-6)


# --- unknown model is refused ----------------------------------------------

def test_unknown_model_is_refused_naming_the_model(wired):
    with pytest.raises(ModelNotPriced, match="mystery-model-9"):
        wired.require("mystery-model-9")


def test_unknown_model_charges_nothing(wired):
    with cost.meter() as m:
        with pytest.raises(ModelNotPriced):
            cost.record("mystery-model-9", {"input_tokens": 1_000_000})
    assert m.total_usd == 0 and cost.DAILY.today_usd() == 0
    assert cost.CALLS.read() == []


# --- fetching, caching, snapshots -------------------------------------------

def test_price_map_fetched_once_per_refresh_period(tmp_path):
    f, clock = Fetcher(), Clock()
    b = book(tmp_path, f, clock)
    for _ in range(5):
        b.price_for("jev-latest")
    assert f.calls == 1
    clock.t = T0 + timedelta(hours=23)
    b.price_for("jev-latest")
    assert f.calls == 1
    clock.t = T0 + timedelta(hours=25)
    b.price_for("jev-latest")
    assert f.calls == 2


def test_each_successful_fetch_writes_a_dated_snapshot(tmp_path):
    clock = Clock()
    b = book(tmp_path, Fetcher(), clock)
    b.price_for("jev-latest")
    snaps = sorted(tmp_path.glob("*price*"))
    assert len(snaps) == 1
    assert "2026-12-10" in snaps[0].name
    assert json.loads(snaps[0].read_text())  # holds the rows
    clock.t = T0 + timedelta(days=2)
    b.price_for("jev-latest")
    assert len(list(tmp_path.glob("*price*"))) == 2


@pytest.mark.parametrize("err", [OSError("network down"), RuntimeError("HTTP 500"),
                                 ValueError("bad JSON")])
def test_langsmith_failure_uses_newest_snapshot_and_warns(tmp_path, caplog, err):
    clock = Clock()
    book(tmp_path, Fetcher(), clock).price_for("jev-latest")  # writes a snapshot
    old = tmp_path / "price_map_2020-01-01.json"
    old.write_text(json.dumps([row("jev", r"^jev$", 99, 99)]))  # older, must lose
    clock.t = T0 + timedelta(days=3)
    b = book(tmp_path, Fetcher(error=err), clock)
    with caplog.at_level(logging.WARNING):
        assert b.price_for("jev-latest") == (4.2e-08, 0)
    assert any(r.levelno >= logging.WARNING for r in caplog.records)


def test_langsmith_failure_without_snapshot_refuses_calls(tmp_path):
    b = book(tmp_path, Fetcher(error=OSError("network down")))
    with pytest.raises(ModelNotPriced):
        b.require("claude-opus-4-8")
    with pytest.raises(ModelNotPriced):
        b.price_for("claude-opus-4-8")


# --- saved calls and recompute ----------------------------------------------

def test_recorded_call_keeps_tokens_and_utc_time_and_no_learner_id(wired):
    cost.record("claude-haiku-4-5", {
        "input_tokens": 10, "output_tokens": 20,
        "cache_read_input_tokens": 30, "cache_creation_input_tokens": 40,
    }, at=T0)
    (call,) = cost.CALLS.read()
    assert call["model"] == "claude-haiku-4-5"
    assert (call["input_tokens"], call["output_tokens"]) == (10, 20)
    assert (call["cache_read_input_tokens"], call["cache_creation_input_tokens"]) == (30, 40)
    assert datetime.fromisoformat(call["time"].replace("Z", "+00:00")).utcoffset() == timedelta(0)
    assert set(call) == {"model", "input_tokens", "output_tokens",
                         "cache_read_input_tokens", "cache_creation_input_tokens", "time"}
    raw = (cost.CALLS.path).read_text()
    assert "learner" not in raw and "session" not in raw


def test_recompute_matches_recorded_total_when_prices_unchanged(wired):
    for _ in range(3):
        cost.record("claude-sonnet-4-6", {"input_tokens": 100_000, "output_tokens": 50_000}, at=T0)
    cost.record("jev-latest", {"input_tokens": 1_000_000}, at=T0)
    recorded = sum(
        cost.usd_for({k: c[k] for k in c if k.endswith("tokens")}, c["model"], at=T0)
        for c in cost.CALLS.read()
    )
    assert cost.recompute_day(T0.date()) == pytest.approx(recorded)
    assert cost.recompute_day(T0.date()) == pytest.approx(3 * (0.3 + 0.75) + 0.042)


def test_recompute_uses_new_price_after_change_dated_on_or_before_the_day(tmp_path, monkeypatch):
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily.json"))
    monkeypatch.setattr(cost, "CALLS", cost.CallLog(tmp_path / "calls.jsonl"))
    monkeypatch.setattr(cost, "PRICES", book(tmp_path / "a"))
    cost.record("claude-haiku-4-5", {"input_tokens": 1_000_000}, at=T0)
    assert cost.recompute_day(T0.date()) == pytest.approx(1.0)

    changed = ROWS + [row("claude-haiku-4-5", r"^claude-haiku-4-5(-\d+)?$", 2e-6, 10e-6,
                          "2026-12-10T00:00:00Z")]
    monkeypatch.setattr(cost, "PRICES", book(tmp_path / "b", Fetcher(changed)))
    assert cost.recompute_day(T0.date()) == pytest.approx(2.0)

    later = ROWS + [row("claude-haiku-4-5", r"^claude-haiku-4-5(-\d+)?$", 2e-6, 10e-6,
                        "2026-12-11T00:00:00Z")]
    monkeypatch.setattr(cost, "PRICES", book(tmp_path / "c", Fetcher(later)))
    assert cost.recompute_day(T0.date()) == pytest.approx(1.0)  # change is after that day


def test_recompute_only_counts_the_requested_day(wired):
    cost.record("claude-haiku-4-5", {"input_tokens": 1_000_000}, at=T0)
    cost.record("claude-haiku-4-5", {"input_tokens": 1_000_000}, at=T0 + timedelta(days=1))
    assert cost.recompute_day(date(2026, 12, 10)) == pytest.approx(1.0)
    assert cost.recompute_day(date(2026, 12, 9)) == 0.0


# --- caps keep working ------------------------------------------------------

def test_daily_cap_and_session_meters_still_accumulate(wired):
    with cost.meter() as m:
        cost.record("claude-haiku-4-5", {"input_tokens": 1_000_000})
        cost.record("claude-haiku-4-5", {"input_tokens": 1_000_000})
    assert m.total_usd == pytest.approx(2.0) and m.n_calls == 2
    assert cost.DAILY.today_usd() == pytest.approx(2.0)


def test_jev_is_charged_its_own_price_not_opus(wired):
    usage = {"input_tokens": 1_000_000}
    assert cost.usd_for(usage, "jev-latest") == pytest.approx(0.042)
    assert cost.usd_for(usage, "jev-latest") != cost.usd_for(usage, "claude-opus-4-8")


# --- refused before the model is called (public entry points of src/llm.py) --

@pytest.fixture
def unpriced_llm(tmp_path, monkeypatch):
    from src import llm

    monkeypatch.setattr(cost, "PRICES", book(tmp_path, Fetcher([])))  # no matching row
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily.json"))
    monkeypatch.setattr(cost, "CALLS", cost.CallLog(tmp_path / "calls.jsonl"))
    touched = []

    class Fake:
        def __getattr__(self, name):
            touched.append(name)
            raise AssertionError("model client was called")

    fake = Fake()
    monkeypatch.setattr(llm, "get_client", lambda *a, **k: touched.append("get_client") or fake)
    monkeypatch.setattr(llm, "get_deepseek_client", lambda *a, **k: touched.append("deepseek") or fake)
    monkeypatch.setattr(llm, "_client", fake)
    return llm, touched


def test_complete_json_refuses_unpriced_model_before_calling(unpriced_llm):
    from pydantic import BaseModel

    llm, touched = unpriced_llm

    class Out(BaseModel):
        x: int = 0

    with pytest.raises(ModelNotPriced, match="mystery-model-9"):
        llm.complete_json(system="s", user="u", schema=Out, model="mystery-model-9")
    assert touched == []


def test_complete_text_refuses_unpriced_model_before_calling(unpriced_llm):
    llm, touched = unpriced_llm
    with pytest.raises(ModelNotPriced, match="mystery-model-9"):
        llm.complete_text(system="s", user="u", model="mystery-model-9")
    assert touched == []


def test_ask_jev_refuses_unpriced_model_before_calling(unpriced_llm, monkeypatch):
    llm, touched = unpriced_llm
    import sys
    import types

    sdk = types.ModuleType("typesafe_sdk")
    sdk.TypeSafeClient = lambda *a, **k: touched.append("jev_client")
    monkeypatch.setitem(sys.modules, "typesafe_sdk", sdk)
    with pytest.raises(ModelNotPriced, match="mystery-jev"):
        llm.ask_jev("code", [], model="mystery-jev")
    assert touched == []


# --- review round: real LangSmith row shapes --------------------------------

def test_string_prices_price_the_same_as_float_prices(wired, tmp_path):
    strs = [row("m", r"^m$", "0.000005", "0.000025")]
    floats = [row("m", r"^m$", 5e-6, 25e-6)]
    a = book(tmp_path / "a", Fetcher(strs))
    b = book(tmp_path / "b", Fetcher(floats))
    assert a.price_for("m") == pytest.approx(b.price_for("m"))
    assert a.price_for("m") == pytest.approx((5e-6, 25e-6))


@pytest.mark.parametrize("bad", ["abc", "-0.000005", "", "nan"])
def test_unusable_string_price_makes_row_unusable_not_free(tmp_path, bad):
    b = book(tmp_path, Fetcher([row("m", r"^m$", bad, "0.000025")]))
    with pytest.raises(ModelNotPriced, match="m"):
        b.price_for("m")


def test_unusable_row_does_not_shadow_a_good_row(tmp_path):
    bad = dict(row("m", r"^m$", "abc", "0.1"), scope="WORKSPACE")
    good = dict(row("m", r"^m$", "0.000001", "0.000002"), scope="BUILTIN")
    b = book(tmp_path, Fetcher([bad, good]))
    assert b.price_for("m") == pytest.approx((1e-6, 2e-6))


def _long_ctx_rows():
    return [
        row("m", r"^m$", "0.000003", "0.000015"),
        dict(row("m-long", r"^m$", "0.000006", "0.0000225"), prompt_tokens_above=200_000),
        dict(row("m-null", r"^other$", "0.000001", "0.000001"), prompt_tokens_above=None),
    ]


def test_long_context_row_applies_only_above_its_threshold(wired, tmp_path, monkeypatch):
    monkeypatch.setattr(cost, "PRICES", book(tmp_path, Fetcher(_long_ctx_rows())))
    short = cost.usd_for({"input_tokens": 1_000}, "m")
    long_ = cost.usd_for({"input_tokens": 250_000}, "m")
    assert short == pytest.approx(1_000 * 3e-6)
    assert long_ == pytest.approx(250_000 * 6e-6)
    at_threshold = cost.usd_for({"input_tokens": 200_000}, "m")
    assert at_threshold == pytest.approx(200_000 * 3e-6)  # "exceeds" means strictly above


def test_pre_call_check_ignores_threshold_rows(tmp_path):
    b = book(tmp_path, Fetcher(_long_ctx_rows()))
    assert b.price_for("m") == pytest.approx((3e-6, 15e-6))
    assert b.price_for("m", prompt_tokens=None) == pytest.approx((3e-6, 15e-6))
    assert b.price_for("m", prompt_tokens=250_000) == pytest.approx((6e-6, 22.5e-6))
    b.require("m")


def test_require_fails_when_only_a_threshold_row_exists(tmp_path):
    only_long = [dict(row("m", r"^m$", "0.000006", "0.0000225"), prompt_tokens_above=200_000)]
    b = book(tmp_path, Fetcher(only_long))
    with pytest.raises(ModelNotPriced, match="m"):
        b.require("m")


def test_workspace_beats_organization_beats_builtin_regardless_of_start_time(tmp_path):
    rows = [
        dict(row("builtin", r"^m$", 1e-6, 1e-6, "2026-12-01T00:00:00Z"), scope="BUILTIN"),
        dict(row("org", r"^m$", 2e-6, 2e-6, "2026-11-01T00:00:00Z"), scope="ORGANIZATION"),
        dict(row("ws", r"^m$", 3e-6, 3e-6, "2026-01-01T00:00:00Z"), scope="WORKSPACE"),
    ]
    b = book(tmp_path, Fetcher(rows))
    assert b.price_for("m") == (3e-6, 3e-6)
    no_ws = book(tmp_path / "x", Fetcher(rows[:2]))
    assert no_ws.price_for("m") == (2e-6, 2e-6)


def test_scope_winner_must_still_be_in_effect(tmp_path):
    rows = [
        dict(row("org", r"^m$", 2e-6, 2e-6), scope="ORGANIZATION"),
        dict(row("ws-future", r"^m$", 3e-6, 3e-6, "2027-01-01T00:00:00Z"), scope="WORKSPACE"),
    ]
    assert book(tmp_path, Fetcher(rows)).price_for("m") == (2e-6, 2e-6)


def test_within_one_scope_latest_start_time_wins(tmp_path):
    rows = [
        dict(row("a", r"^m$", 1e-6, 1e-6, "2026-01-01T00:00:00Z"), scope="WORKSPACE"),
        dict(row("b", r"^m$", 2e-6, 2e-6, "2026-06-01T00:00:00Z"), scope="WORKSPACE"),
        dict(row("c", r"^m$", 9e-6, 9e-6, "2026-12-30T00:00:00Z"), scope="WORKSPACE"),
    ]
    assert book(tmp_path, Fetcher(rows)).price_for("m") == (2e-6, 2e-6)


# --- langsmith_fetcher: transient vs permanent HTTP errors -------------------

def _fake_get(monkeypatch, status):
    import httpx

    from src.harness import retry

    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        return httpx.Response(status, json=[], request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.setitem(retry.call_with_retries.__kwdefaults__, "sleep", lambda s: None)
    return calls


@pytest.mark.parametrize("status", [429, 500, 503])
def test_fetcher_retries_transient_http_errors(monkeypatch, status):
    import httpx

    from src.harness.prices import langsmith_fetcher
    from src.harness.retry import ExternalCallError

    calls = _fake_get(monkeypatch, status)
    with pytest.raises(ExternalCallError) as ei:
        langsmith_fetcher(api_key="k")()
    assert len(calls) > 1
    assert ei.value.transient is True
    assert isinstance(ei.value.cause, httpx.HTTPStatusError)
    assert ei.value.cause.response.status_code == status


@pytest.mark.parametrize("status", [400, 401, 404])
def test_fetcher_does_not_retry_permanent_http_errors(monkeypatch, status):
    import httpx

    from src.harness.prices import langsmith_fetcher
    from src.harness.retry import ExternalCallError

    calls = _fake_get(monkeypatch, status)
    with pytest.raises(ExternalCallError) as ei:
        langsmith_fetcher(api_key="k")()
    assert len(calls) == 1
    assert ei.value.transient is False
    assert isinstance(ei.value.cause, httpx.HTTPStatusError)


# --- provider filtering -----------------------------------------------------

def _sonnet(scope, provider, price):
    return dict(row(f"sonnet-{scope}-{provider}", r"^claude-sonnet-4-6$", price, price),
                scope=scope, provider=provider)


def test_workspace_row_for_another_provider_does_not_override(tmp_path, monkeypatch):
    rows = [_sonnet("BUILTIN", "anthropic", 3e-6), _sonnet("WORKSPACE", "bedrock", 9e-6)]
    b = book(tmp_path, Fetcher(rows))
    assert b.price_for("claude-sonnet-4-6") == (3e-6, 3e-6)
    monkeypatch.setattr(cost, "PRICES", b)
    assert cost.usd_for({"input_tokens": 1_000_000}, "claude-sonnet-4-6") == pytest.approx(3.0)


def test_workspace_row_for_the_right_provider_overrides(tmp_path):
    rows = [_sonnet("BUILTIN", "anthropic", 3e-6), _sonnet("WORKSPACE", "anthropic", 2e-6)]
    assert book(tmp_path, Fetcher(rows)).price_for("claude-sonnet-4-6") == (2e-6, 2e-6)


def test_null_provider_row_applies_to_any_call(tmp_path):
    rows = [_sonnet("BUILTIN", None, 3e-6),
            dict(row("ds", r"^deepseek-chat$", 2.7e-7, 1.1e-6), provider=None)]
    b = book(tmp_path, Fetcher(rows))
    assert b.price_for("claude-sonnet-4-6") == (3e-6, 3e-6)
    assert b.price_for("deepseek-chat") == (2.7e-7, 1.1e-6)


def test_deepseek_calls_use_deepseek_provider_rows(tmp_path):
    rows = [dict(row("ds-x", r"^deepseek-chat$", 9e-6, 9e-6), scope="WORKSPACE", provider="other"),
            dict(row("ds", r"^deepseek-chat$", 2.7e-7, 1.1e-6), provider="deepseek")]
    assert book(tmp_path, Fetcher(rows)).price_for("deepseek-chat") == (2.7e-7, 1.1e-6)


@pytest.mark.parametrize("provider", ["typesafe", "anything", None])
def test_jev_row_prices_jev_with_any_provider(tmp_path, monkeypatch, provider):
    rows = [dict(row("typesafe_jev", r"^jev(-latest|-preview|-\d+(\.\d+)*)?$", 4.2e-08, 0),
                 provider=provider)]
    b = book(tmp_path, Fetcher(rows))
    assert b.price_for("jev-latest") == (4.2e-08, 0)
    monkeypatch.setattr(cost, "PRICES", b)
    assert cost.usd_for({"input_tokens": 1_000_000}, "jev-latest") == pytest.approx(0.042)


# --- regex search semantics (LangSmith uses search, not full match) ----------

def test_pattern_without_end_anchor_matches_by_prefix(tmp_path):
    b = book(tmp_path, Fetcher([row("s4", r"^claude-sonnet-4", 3e-6, 15e-6)]))
    assert b.price_for("claude-sonnet-4-6") == (3e-6, 15e-6)
    b.require("claude-sonnet-4-6")


def test_unanchored_pattern_matches_anywhere_in_the_name(tmp_path):
    b = book(tmp_path, Fetcher([row("x", r"sonnet", 3e-6, 15e-6)]))
    assert b.price_for("claude-sonnet-4-6") == (3e-6, 15e-6)


def test_pattern_with_end_anchor_still_requires_the_end(tmp_path):
    b = book(tmp_path, Fetcher([row("jev", r"^jev(-latest)?$", 4.2e-08, 0)]))
    assert b.price_for("jev-latest") == (4.2e-08, 0)
    with pytest.raises(ModelNotPriced, match="jev-latest-x"):
        b.require("jev-latest-x")


def test_pattern_with_start_anchor_does_not_match_mid_name(tmp_path):
    b = book(tmp_path, Fetcher([row("s4", r"^claude-sonnet-4", 3e-6, 15e-6)]))
    with pytest.raises(ModelNotPriced):
        b.require("my-claude-sonnet-4-6")

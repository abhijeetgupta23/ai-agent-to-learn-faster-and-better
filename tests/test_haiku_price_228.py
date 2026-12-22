"""Claude Haiku 5.5 is counted at its listed price, which rises for a prompt over 100,000 tokens."""

import pytest

from src.harness import cost

HAIKU = "claude-haiku-5-5"


@pytest.mark.parametrize("usage, usd", [
    ({"input_tokens": 100_000}, 0.01),
    ({"output_tokens": 1_000_000}, 0.50),
    ({"cache_read_input_tokens": 100_000}, 0.001),
    ({"cache_creation_input_tokens": 100_000}, 0.0125),
    ({"input_tokens": 100_001}, 0.0500005),
    ({"input_tokens": 200_000, "output_tokens": 100_000}, 0.35),
    ({"input_tokens": 1, "cache_read_input_tokens": 100_000}, 0.0050005),
    ({"input_tokens": 50_000, "cache_creation_input_tokens": 50_001}, 0.056250625),
])
def test_haiku_5_5_is_counted_at_its_listed_price(usage, usd):
    assert cost.usd_for(usage, HAIKU) == pytest.approx(usd)


def test_the_other_prices_stay():
    usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
    assert cost.usd_for(usage, "claude-sonnet-4-6") == pytest.approx(18.0)
    assert cost.usd_for(usage, "claude-haiku-4-5") == pytest.approx(6.0)
    assert cost.usd_for(usage, "unknown-model") == pytest.approx(30.0)

from reviewer.cost import cache_savings_usd, estimate_cost_usd
from reviewer.schemas import TokenUsage


def test_estimate_cost_opus():
    usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)
    # opus-4-7: $5 in + $25 out per 1M
    assert estimate_cost_usd(usage, "claude-opus-4-7") == 30.0


def test_estimate_cost_haiku_cheaper():
    usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)
    assert estimate_cost_usd(usage, "claude-haiku-4-5") == 6.0  # $1 + $5


def test_cache_tokens_priced_low():
    usage = TokenUsage(cache_read_tokens=1_000_000)
    # 0.1x of $5 input
    assert round(estimate_cost_usd(usage, "claude-opus-4-7"), 2) == 0.5


def test_cache_savings():
    usage = TokenUsage(cache_read_tokens=1_000_000)
    # saved 0.9 * $5
    assert round(cache_savings_usd(usage, "claude-opus-4-7"), 2) == 4.5


def test_unknown_model_defaults_to_opus_rates():
    usage = TokenUsage(input_tokens=1_000_000)
    assert estimate_cost_usd(usage, "some-future-model") == 5.0

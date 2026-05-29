"""Token-cost estimation for monitoring/transparency.

Prices are USD per 1M tokens (Anthropic list prices, cached). Cache reads bill at
~0.1x input and cache writes at ~1.25x input. Estimates use the primary review
model's rates (the dominant cost); the summary model is cheaper, so this slightly
over-estimates — fine for a transparency footer.
"""

from __future__ import annotations

from .schemas import TokenUsage

# model-id substring -> (input $/1M, output $/1M)
_PRICING: dict[str, tuple[float, float]] = {
    "opus-4-7": (5.0, 25.0),
    "opus-4-6": (5.0, 25.0),
    "opus-4-5": (5.0, 25.0),
    "sonnet-4-6": (3.0, 15.0),
    "haiku-4-5": (1.0, 5.0),
}
_DEFAULT_RATES = (5.0, 25.0)

_CACHE_READ_MULT = 0.1
_CACHE_WRITE_MULT = 1.25


def _rates(model: str) -> tuple[float, float]:
    for tag, rates in _PRICING.items():
        if tag in model:
            return rates
    return _DEFAULT_RATES


def estimate_cost_usd(usage: TokenUsage, model: str) -> float:
    """Estimated USD cost of a run's token usage."""
    in_rate, out_rate = _rates(model)
    million = 1_000_000
    return (
        usage.input_tokens / million * in_rate
        + usage.output_tokens / million * out_rate
        + usage.cache_creation_tokens / million * in_rate * _CACHE_WRITE_MULT
        + usage.cache_read_tokens / million * in_rate * _CACHE_READ_MULT
    )


def cache_savings_usd(usage: TokenUsage, model: str) -> float:
    """How much cache reads saved vs. paying full input price for them."""
    in_rate, _ = _rates(model)
    return usage.cache_read_tokens / 1_000_000 * in_rate * (1 - _CACHE_READ_MULT)

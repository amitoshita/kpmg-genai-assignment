"""Token prices for cost estimates (USD per 1M tokens: input, output).

List-price assumptions for Azure OpenAI global deployments; update to your contract prices. Used
for the Part 1 per-run summary and the eval's model comparison, never for billing.
"""

PRICES_PER_1M: dict[str, tuple[float, float]] = {"gpt-4o": (2.50, 10.00), "gpt-4o-mini": (0.15, 0.60)}


def price_key(model: str) -> str | None:
    """Map a deployment or model version ('gpt-4o-2024-11-20') to a price entry; most specific first."""
    for key in sorted(PRICES_PER_1M, key=len, reverse=True):
        if model.startswith(key):
            return key
    return None


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float | None:
    key = price_key(model)
    if key is None:
        return None
    price_in, price_out = PRICES_PER_1M[key]
    return round((prompt_tokens * price_in + completion_tokens * price_out) / 1e6, 6)

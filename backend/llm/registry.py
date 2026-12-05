"""Documented standard text rates and the explicit inference allowlist."""

from decimal import Decimal

from backend.schemas.llm import (
    CostEstimate,
    LLMProvider,
    ModelCapabilities,
    ModelPricing,
    TokenUsage,
)

MILLION = Decimal(1_000_000)
MODELS = {
    ("gemini", "gemini-3.5-flash-lite"): ModelCapabilities(
        provider="gemini",
        model="gemini-3.5-flash-lite",
        documentation="https://aistudio.google.com/docs/models/gemini-3.5-flash-lite",
        input_limit=1_048_576,
        output_limit=65_536,
        token_count_endpoint="POST /v1beta/models/{model}:countTokens",
        pricing=ModelPricing(
            input_per_million=Decimal("0.30"),
            output_per_million=Decimal("2.50"),
            cached_per_million=Decimal("0.03"),
            source="https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite",
            free_tier="Documented for eligible projects; current quota and billing unverified",
        ),
    ),
    ("openai", "gpt-5.4-mini"): ModelCapabilities(
        provider="openai",
        model="gpt-5.4-mini",
        documentation="https://developers.openai.com/api/docs/models/gpt-5.4-mini",
        input_limit=400_000,
        output_limit=128_000,
        token_count_endpoint="POST /v1/responses/input_tokens",
        pricing=ModelPricing(
            input_per_million=Decimal("0.75"),
            output_per_million=Decimal("4.50"),
            cached_per_million=Decimal("0.075"),
            source="https://developers.openai.com/api/docs/pricing",
            free_tier="No free API tier documented for this model",
        ),
    ),
}


def supported_models(provider: LLMProvider) -> tuple[str, ...]:
    return tuple(
        model
        for (name, model), caps in MODELS.items()
        if name == provider
        and caps.structured_output
        and caps.strict_budget_compatible
        and caps.pricing is not None
    )


def model_variable(provider: LLMProvider) -> str:
    return f"{provider.upper()}_DEFAULT_MODEL"


def model_configuration(provider: LLMProvider, configured: str) -> tuple[str | None, str | None]:
    allowed = supported_models(provider)
    if configured in allowed:
        return configured, None
    choices = ", ".join(allowed) or "none"
    issue = f"Set {model_variable(provider)} or select a supported {provider} model: {choices}."
    return None, issue


def estimate_input_tokens(*parts: str) -> int:
    # Count UTF-8 bytes plus a framing reserve. This is intentionally conservative.
    return 192 + sum(len(part.encode("utf-8")) for part in parts)


def price_request(pricing: ModelPricing, input_tokens: int, output_tokens: int) -> Decimal:
    return (
        input_tokens * pricing.input_per_million + output_tokens * pricing.output_per_million
    ) / MILLION


def sum_usage(usages: list[TokenUsage]) -> TokenUsage:
    totals = {}
    for field in TokenUsage.model_fields:
        values = [getattr(usage, field) for usage in usages]
        totals[field] = sum(values) if values and None not in values else None
    return TokenUsage(**totals)


def estimate_cost(pricing: ModelPricing, usage: TokenUsage, reserved: Decimal) -> CostEstimate:
    if usage.input_tokens is None or usage.billable_output_tokens is None:
        return CostEstimate(reserved_usd=reserved, estimated_usage_usd=None)
    upper = price_request(pricing, usage.input_tokens, usage.billable_output_tokens)
    savings = None
    if pricing.cached_per_million is not None and usage.cached_tokens is not None:
        if usage.cached_tokens <= usage.input_tokens:
            savings = (
                usage.cached_tokens
                * (pricing.input_per_million - pricing.cached_per_million)
                / MILLION
            )
    return CostEstimate(
        reserved_usd=reserved,
        estimated_usage_usd=upper - (savings or 0),
        estimated_cache_savings_usd=savings,
    )

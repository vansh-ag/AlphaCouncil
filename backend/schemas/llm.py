"""Typed provider contracts without SDK-specific fields."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

LLMProvider = Literal["gemini", "openai"]
Tokens = Annotated[int, Field(strict=True, ge=0, le=100_000_000)]


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ModelPricing(Frozen):
    version: str = "2026-12-03"
    currency: Literal["USD"] = "USD"
    input_per_million: Decimal
    output_per_million: Decimal
    cached_per_million: Decimal | None
    source: str
    verified_on: date = date(2026, 12, 3)
    free_tier: str
    reasoning_treatment: str = "Reasoning tokens billed at the output rate"


class ModelCapabilities(Frozen):
    provider: LLMProvider
    model: str
    documentation: str
    input_limit: int
    output_limit: int
    structured_output: bool = True
    strict_budget_compatible: bool = True
    token_count_endpoint: str
    pricing: ModelPricing | None
    account_status: Literal["not_tested", "unconfigured", "listed", "unavailable"] = "not_tested"


class ProviderInfo(Frozen):
    supported_models: tuple[str, ...] = ()
    model_configuration_issue: str | None = None
    provider: LLMProvider
    configured: bool
    default: bool
    default_model: str | None
    availability: Literal["unconfigured", "not_tested", "listed", "unavailable"]
    live_inference_enabled: bool


class LLMRequest(Frozen):
    model: str
    system: str
    evidence: str
    output_limit: int


class TokenUsage(Frozen):
    input_tokens: Tokens | None = None
    output_tokens: Tokens | None = None
    cached_tokens: Tokens | None = None
    reasoning_tokens: Tokens | None = None
    total_tokens: Tokens | None = None
    billable_output_tokens: Tokens | None = None


class CostEstimate(Frozen):
    reserved_usd: Decimal
    estimated_usage_usd: Decimal | None
    actual_billed_usd: Decimal | None = None
    estimated_cache_savings_usd: Decimal | None = None


class LLMResponse(Frozen):
    provider: LLMProvider
    requested_model: str
    actual_model: str | None = None
    request_id: str | None = None
    finish_reason: str | None = None
    output: str | None = Field(default=None, exclude=True)
    error: str | None = None
    usage: TokenUsage = Field(default_factory=TokenUsage)
    estimated_cost_usd: Decimal | None = None
    latency_ms: int
    estimated_input_tokens: int = 0
    attempt: int
    purpose: Literal["initial", "retry", "repair"] = "initial"
    warnings: tuple[str, ...] = ()

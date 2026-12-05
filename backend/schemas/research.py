"""Immutable provenance and structured research contracts."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, FiniteFloat, field_validator

from backend.market_data.base import InstrumentKey
from backend.schemas.llm import CostEstimate, Frozen, LLMProvider, LLMResponse, TokenUsage

Role = Literal["bull", "bear"]
Horizon = Literal["short_term", "medium_term", "long_term"]
Kind = Literal["fundamental", "technical", "risk", "quote", "news", "impact", "metadata"]
Text = Annotated[str, Field(min_length=1, max_length=350)]
EvidenceID = Annotated[str, Field(pattern=r"^(FUND|TECH|RISK|QUOTE|NEWS|IMPACT|META)-[0-9]{3}$")]
Section = Literal[
    "support", "catalyst", "fundamental", "technical", "risk", "counterevidence", "invalidation"
]


class EvidenceItem(Frozen):
    id: EvidenceID
    security_id: str
    kind: Kind
    original_id: str
    label: str
    value: FiniteFloat | str | None
    unit: str | None = None
    period: tuple[date, date] | None = None
    observed_at: AwareDatetime | None = None
    as_of: AwareDatetime
    sources: tuple[str, ...] = ()
    quality: Literal["verified", "reported", "limitation"]
    limitations: tuple[str, ...] = ()


class EvidenceSufficiency(Frozen):
    current_quote_verified: bool = False
    verified_quote_at: AwareDatetime | None = None
    strict_risk_verified: bool = False
    status: Literal["sufficient", "partial", "insufficient", "invalid_or_stale"]
    scopes: tuple[Kind, ...]
    limitations: tuple[str, ...]


class EvidenceSnapshot(Frozen):
    horizon: Horizon | None = None
    symbols: tuple[str, ...] = ()
    snapshot_id: str
    content_hash: str
    security_id: str
    name: str
    as_of: AwareDatetime
    items: tuple[EvidenceItem, ...]
    sufficiency: EvidenceSufficiency
    available_count: int
    included_count: int
    omitted_count: int
    truncation: str | None = None
    estimated_input_tokens: int


class ResearchClaim(Frozen):
    section: Section
    kind: Literal["fact", "interpretation", "assumption"]
    text: Text
    evidence_ids: Annotated[tuple[EvidenceID, ...], Field(min_length=1, max_length=4)]
    value: FiniteFloat | None
    unit: Annotated[str, Field(max_length=40)] | None
    period: Annotated[str, Field(max_length=21)] | None
    operation: Literal["difference"] | None


class AgentAnalysis(Frozen):
    role: Role
    status: Literal["analysis", "abstained"]
    horizon: Horizon
    summary: Text
    conviction: Literal["low", "moderate", "high", "insufficient_evidence"]
    claims: Annotated[tuple[ResearchClaim, ...], Field(max_length=10)]
    missing_information: Annotated[tuple[EvidenceID, ...], Field(max_length=10)]


class ClaimCheck(Frozen):
    index: int
    classification: Literal[
        "supported", "partially_supported", "unsupported", "contradicted", "semantic_review"
    ]
    code: str


class GroundingResult(Frozen):
    accepted: bool
    checks: tuple[ClaimCheck, ...]
    issues: tuple[str, ...] = ()
    semantic_review_required: bool = True


class AgentResult(Frozen):
    role: Role
    status: Literal["validated", "abstained", "failed"]
    analysis: AgentAnalysis | None = None
    grounding: GroundingResult | None = None
    error: str | None = None
    prompt_version: str
    prompt_hash: str
    estimated_input_tokens: int = 0
    usage: TokenUsage = Field(default_factory=TokenUsage)
    attempts: tuple[LLMResponse, ...] = ()


class RunBudget(Frozen):
    max_cost_usd: Annotated[Decimal, Field(gt=0, le=10, max_digits=12, decimal_places=8)] | None = (
        None
    )
    max_total_tokens: Annotated[int, Field(strict=True, ge=1, le=100_000)] | None = None
    max_attempts: Annotated[int, Field(strict=True, ge=1, le=4)] | None = None


class ResearchRequest(Frozen):
    instrument_key: InstrumentKey
    provider: LLMProvider | None = None
    model: Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[a-z0-9.-]+$")] | None = (
        None
    )
    research_horizon: Horizon = "medium_term"
    as_of: AwareDatetime | None = None
    news_run_id: UUID | None = None
    impact_run_id: UUID | None = None
    force_refresh: bool = False
    budget: RunBudget | None = None

    @field_validator("as_of", mode="before")
    @classmethod
    def explicit_timestamp(cls, value):
        if isinstance(value, str) and ("T" not in value or len(value) > 40):
            raise ValueError("Use an ISO 8601 timestamp with an offset")
        if value is not None and not isinstance(value, (str, datetime)):
            raise ValueError("Use an ISO 8601 timestamp with an offset")
        return value


class ResearchDiagnostics(Frozen):
    total_estimated_tokens: int
    usage: TokenUsage
    usage_by_model: dict[str, TokenUsage] = Field(default_factory=dict)
    attempts: int
    retries: int
    repairs: int
    cost: CostEstimate
    cache_status: Literal["new", "cached", "coalesced"] = "new"


class ResearchRun(Frozen):
    news_run_id: UUID | None = None
    impact_run_id: UUID | None = None
    run_id: UUID
    security_id: str
    provider: LLMProvider
    model: str | None
    snapshot_id: str
    snapshot_hash: str
    as_of: AwareDatetime
    started_at: AwareDatetime
    completed_at: AwareDatetime
    status: Literal["complete", "partial", "abstained", "failed"]
    bull: AgentResult
    bear: AgentResult
    sufficiency: EvidenceSufficiency
    diagnostics: ResearchDiagnostics
    warnings: tuple[str, ...] = ()

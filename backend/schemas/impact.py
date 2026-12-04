"""Serializable evidence and output contracts for security impact research."""

import math
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, HttpUrl, model_validator

from backend.market_data.base import Exchange, Instrument, MasterSource
from backend.schemas.news import MarketTime

Direction = Literal["POSITIVE", "NEGATIVE", "MIXED", "UNCERTAIN"]
MappingType = Literal["DIRECT", "INDIRECT", "CONTEXTUAL"]
UniverseChoice = Literal["nifty500", "direct_only"]
Membership = Literal["member", "non_member", "unknown"]
Movement = Literal["increase", "decrease", "unchanged", "unspecified"]
EventStatus = Literal[
    "confirmed",
    "announced",
    "expectation",
    "forecast",
    "rumor",
    "conditional",
    "historical",
    "denied",
    "unknown",
]
CatalystKind = Literal[
    "interest_rates",
    "inflation",
    "inr",
    "crude_oil",
    "commodities",
    "earnings",
    "profit_warning",
    "order_win",
    "contract_cancellation",
    "merger_acquisition",
    "regulation",
    "infrastructure_spending",
    "government_spending",
    "taxation_subsidies",
    "trade_restrictions",
    "supply_disruption",
    "us_technology_demand",
    "global_demand",
    "institutional_flows",
    "governance",
    "credit_rating",
    "product_approval",
    "operational_disruption",
]
ExposureKind = Literal[
    "export_orientation",
    "import_dependency",
    "commodity_input",
    "commodity_production",
    "fuel_cost",
    "refining_margins",
    "rate_sensitivity",
    "geographic_revenue",
    "government_orders",
    "regulatory_exposure",
    "related_company",
]
Point = Annotated[FiniteFloat, Field(ge=0, le=100)]
Weight = Annotated[FiniteFloat, Field(strict=True, ge=0, le=1)]
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")]
BoundedText = Annotated[str, Field(min_length=1, max_length=320)]


class _Weights(BaseModel, frozen=True):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    def model_post_init(self, __context: object) -> None:
        if not math.isclose(sum(self.model_dump().values()), 1, abs_tol=1e-9, rel_tol=0):
            raise ValueError("Impact weights must sum to 1")


class MappingWeights(_Weights):
    resolution: Weight = 0.30
    evidence: Weight = 0.30
    exposure: Weight = 0.25
    certainty: Weight = 0.15


class PriorityWeights(_Weights):
    event_importance: Weight = 0.60
    mapping_strength: Weight = 0.40


class ImpactRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    news_run_id: UUID
    max_stocks: Annotated[int, Field(strict=True, ge=1, le=50)] | None = None
    universe: UniverseChoice | None = None


class Alias(BaseModel, frozen=True):
    model_config = ConfigDict(extra="forbid")
    alias: BoundedText
    target_name: BoundedText
    kind: Literal["abbreviation", "brand", "historical"] = "abbreviation"
    source: HttpUrl
    context_terms: tuple[BoundedText, ...] = Field(default=(), max_length=16)
    effective_from: date | None = None
    effective_until: date | None = None

    @model_validator(mode="after")
    def date_order(self) -> "Alias":
        if (
            self.effective_from
            and self.effective_until
            and self.effective_from > self.effective_until
        ):
            raise ValueError("Invalid alias date range")
        return self


class Security(BaseModel, frozen=True):
    security_id: str
    name: str
    isin: str | None
    listings: tuple[Instrument, ...]
    preferred_instrument_key: str
    identity_status: Literal["valid_isin", "missing_isin", "invalid_isin", "conflicting_metadata"]


class ResolvedEntity(BaseModel, frozen=True):
    security: Security
    method: Literal[
        "company_name", "symbol", "bse_code", "isin", "abbreviation", "brand", "historical"
    ]
    quality: Point
    alias: Alias | None = None


class AmbiguousEntity(BaseModel, frozen=True):
    alternatives: tuple[str, ...]
    reason: str
    alternative_count: int


class CompanyMention(BaseModel, frozen=True):
    mention: str
    article_id: str
    event_id: str
    evidence: str
    role: Literal["subject", "contextual", "unknown"]
    resolution: Literal["resolved", "ambiguous", "unresolved"]
    entity: ResolvedEntity | None = None
    ambiguity: AmbiguousEntity | None = None
    uncertainty: str | None = None


class TopicMention(BaseModel, frozen=True):
    event_id: str
    article_id: str
    evidence: str
    kind: Literal["organization", "sector"]
    value: str


class ImpactEvidence(BaseModel, frozen=True):
    event_id: str
    article_ids: tuple[str, ...]
    excerpt: str
    article_title: str
    article_excerpt: str | None
    urls: tuple[str, ...]
    published_at: MarketTime
    source_tier: int


class FinancialCatalyst(BaseModel, frozen=True):
    catalyst_id: str
    kind: CatalystKind
    movement: Movement
    status: EventStatus
    scope: Literal["india", "global", "issuer", "unknown"]
    cue: str
    evidence: ImpactEvidence


class Sector(BaseModel, frozen=True):
    sector_id: Key
    name: BoundedText
    parent: Key | None = None


class SectorClassification(BaseModel, frozen=True):
    sector_id: Key
    parent_sector_id: Key | None = None
    provider_label: BoundedText
    source: HttpUrl
    effective_date: date | None = None
    method: Literal["index_industry_label", "issuer_disclosure"]


class IssuerClassification(BaseModel, frozen=True):
    company_name: BoundedText
    classification: SectorClassification


class CompanyExposure(BaseModel, frozen=True):
    model_config = ConfigDict(extra="forbid")
    security_id: BoundedText
    exposure_type: ExposureKind
    value: BoundedText | None = None
    source: HttpUrl
    effective_date: date
    verification: Literal["verified", "unverified"]
    limitations: BoundedText


class TransmissionRule(BaseModel, frozen=True):
    model_config = ConfigDict(extra="forbid")
    rule_id: Key
    version: Annotated[str, Field(pattern=r"^\d+\.\d+\.\d+$")] = "1.0.0"
    catalyst: CatalystKind
    movement: Movement
    sector_id: Key
    direction: Direction
    exposure: ExposureKind
    rationale: BoundedText
    limitation: BoundedText


class SectorExposure(BaseModel, frozen=True):
    sector_id: Key
    mapping_type: Literal["DIRECT", "INDIRECT"] = "INDIRECT"
    rule_id: Key | None = None
    rule_version: str | None = None
    catalyst: FinancialCatalyst
    direction: Direction
    rationale: str
    uncertainty: str


class MappingScores(BaseModel, frozen=True):
    resolution: Point
    evidence: Point
    exposure: Point
    certainty: Point


class UniverseStatus(BaseModel, frozen=True):
    universe: Literal["nifty500"] = "nifty500"
    verification: Literal["verified", "stale", "unavailable"]
    source_url: str
    retrieved_at: MarketTime | None = None
    effective_date: date | None = None
    sha256: str | None = None
    membership_count: int | None = None
    warning: str | None = None


class SecurityImpact(BaseModel, frozen=True):
    security: Security
    membership: Membership
    classification: SectorClassification | None
    mapping_type: MappingType
    direction: Direction
    catalyst: FinancialCatalyst
    mention: CompanyMention | None = None
    rule: TransmissionRule | None = None
    company_exposure: CompanyExposure | None = None
    scores: MappingScores
    mapping_strength: Point
    event_impact_score: Point
    research_priority: Point
    rationale: str
    uncertainty: tuple[str, ...]
    ranking_contributions: dict[str, float]
    score_explanations: tuple[str, ...]


class ConsolidatedStockCandidate(BaseModel, frozen=True):
    security: Security
    membership: Membership
    classification: SectorClassification | None
    mapping_type: Literal["DIRECT", "INDIRECT"]
    direction: Direction
    contradictory_impacts: bool
    mapping_strength: Point
    research_priority: Point
    event_ids: tuple[str, ...]
    impacts: tuple[SecurityImpact, ...]
    rule_version: str
    uncertainty: tuple[str, ...]


class MappingDiagnostics(BaseModel, frozen=True):
    input_events: int = 0
    duplicate_events: int = 0
    eligible_articles: int = 0
    excluded_articles: int = 0
    company_mentions: int = 0
    resolved_mentions: int = 0
    ambiguous_mentions: int = 0
    unresolved_mentions: int = 0
    contextual_mentions: int = 0
    catalysts: int = 0
    direct_mappings: int = 0
    indirect_mappings: int = 0
    sector_hypotheses: int = 0
    affected_sectors: int = 0
    unique_securities: int = 0
    ranked_candidates: int = 0
    universe_matched: int | None = None
    universe_classified: int | None = None
    candidates_with_known_membership: int = 0
    candidates_classified: int = 0
    below_threshold: int = 0
    omitted_direct: int = 0
    omitted_indirect: int = 0
    omitted_consolidated: int = 0
    selection_rationale: str
    paid_api_calls: Literal[0] = 0
    llm_inference_calls: Literal[0] = 0


class SectorTaxonomy(BaseModel):
    sectors: tuple[Sector, ...]
    industry_mapping: dict[str, str]
    issuer_classifications: tuple[IssuerClassification, ...]


class ImpactMappingRun(BaseModel, frozen=True):
    run_id: UUID
    news_run_id: UUID
    status: Literal["complete", "partial", "unavailable"]
    started_at: MarketTime
    completed_at: MarketTime
    universe: UniverseChoice
    universe_status: UniverseStatus
    instruments: MasterSource | None
    rule_version: str
    sectors: tuple[SectorExposure, ...]
    candidates: tuple[ConsolidatedStockCandidate, ...]
    mentions: tuple[CompanyMention, ...]
    topic_mentions: tuple[TopicMention, ...]
    catalysts: tuple[FinancialCatalyst, ...]
    diagnostics: MappingDiagnostics
    warnings: tuple[str, ...]


class RulesCatalog(BaseModel):
    version: str
    rules: tuple[TransmissionRule, ...]
    mapping_weights: MappingWeights
    priority_weights: PriorityWeights
    preferred_exchange: Exchange

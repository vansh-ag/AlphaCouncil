"""Typed contracts for news research and its evidence."""

import math
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    PlainSerializer,
    field_validator,
)

MARKET_TZ = ZoneInfo("Asia/Kolkata")
MarketTime = Annotated[
    AwareDatetime,
    PlainSerializer(
        lambda value: value.astimezone(MARKET_TZ).isoformat(),
        return_type=str,
        when_used="json",
    ),
]

Provider = Literal["google_rss", "publisher_rss", "gdelt"]
PROVIDERS: tuple[Provider, ...] = ("google_rss", "publisher_rss", "gdelt")
Category = Literal[
    "monetary_policy",
    "macroeconomics",
    "corporate_earnings",
    "corporate_developments",
    "government_policy",
    "regulation",
    "commodities",
    "currency",
    "geopolitics",
    "global_markets",
    "institutional_flows",
    "sector_developments",
    "other",
]
Tier = Literal[1, 2, 3, 4]
TopCount = Literal[5, 10]
Hours = Annotated[int, Field(strict=True, ge=1, le=24)]
Health = Literal[
    "disabled",
    "not_tested",
    "available",
    "temporarily_unavailable",
    "rate_limited",
    "invalid_response",
    "unsupported",
]
PublicationSource = Literal["publisher_rss", "publisher_atom", "google_rss"]
URLSource = Literal["publisher_feed", "google_redirect", "google_reported", "gdelt_reported"]
Weight = Annotated[FiniteFloat, Field(strict=True, ge=0, le=1)]


class NewsWeights(BaseModel, frozen=True):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    financial_impact: Weight = 0.30
    india_relevance: Weight = 0.25
    source_credibility: Weight = 0.20
    recency: Weight = 0.15
    corroboration: Weight = 0.10

    def model_post_init(self, __context: object) -> None:
        if not math.isclose(sum(self.model_dump().values()), 1, abs_tol=1e-9, rel_tol=0):
            raise ValueError("News ranking weights must sum to 1")


class NewsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    top_n: TopCount | None = None
    lookback_hours: Hours | None = None
    providers: Annotated[tuple[Provider, ...], Field(min_length=1, max_length=3)] | None = None
    force_refresh: Annotated[bool, Field(strict=True)] = False

    @field_validator("top_n", mode="before")
    @classmethod
    def exact_integer(cls, value: object) -> object:
        if value is not None and type(value) is not int:
            raise ValueError("Use integer 5 or 10")
        return value

    @field_validator("providers")
    @classmethod
    def unique_providers(cls, values: tuple[Provider, ...] | None) -> tuple[Provider, ...] | None:
        if values is not None and len(set(values)) != len(values):
            raise ValueError("News providers must be unique")
        return values


class Discovery(BaseModel, frozen=True):
    provider: Provider
    source_id: str
    source_url: str
    discovery_url: str | None = None
    query: str | None = None
    provider_article_id: str | None = None
    retrieved_at: MarketTime
    seen_at: MarketTime | None = None
    published_at: MarketTime | None = None
    timestamp_provenance: PublicationSource | None = None
    url_provenance: URLSource
    cached: bool = False
    stale: bool = False


class Article(BaseModel, frozen=True):
    article_id: str
    title: str
    excerpt: str | None = None
    original_url: str | None = None
    canonical_url: str | None = None
    publisher: str | None = None
    publisher_domain: str | None = None
    publisher_article_id: str | None = None
    source_quality_tier: Tier
    published_at: MarketTime | None = None
    modified_at: MarketTime | None = None
    publication_status: Literal["dated", "missing", "invalid", "discovery_only"]
    timestamp_provenance: PublicationSource | None = None
    discoveries: tuple[Discovery, ...]
    validation_status: Literal["pending", "eligible", "excluded"] = "pending"
    exclusion_reason: str | None = None
    inclusion_reason: str | None = None


class Scores(BaseModel, frozen=True):
    financial_impact: float
    india_relevance: float
    source_credibility: float
    recency: float
    corroboration: float


class Event(BaseModel, frozen=True):
    event_id: str
    headline: str
    excerpt: str | None
    primary_category: Category
    secondary_categories: tuple[Category, ...]
    earliest_published_at: MarketTime
    latest_published_at: MarketTime
    article_ids: tuple[str, ...]
    source_urls: tuple[str, ...]
    independent_sources: int
    discovery_providers: tuple[Provider, ...]
    scores: Scores
    impact_score: float
    explanation: tuple[str, ...]


class SourceDiagnostic(BaseModel):
    source_id: str
    provider: Provider
    health: Health = "not_tested"
    warning: str | None = None
    requests: int = 0
    retries: int = 0
    redirects: int = 0
    cache_hits: int = 0
    stale: bool = False
    candidates: int = 0
    publication_timestamps: int = 0
    original_urls: int = 0


class ProviderHealth(BaseModel):
    provider: Provider
    enabled: bool
    health: Health
    capabilities: tuple[str, ...]
    checked_at: MarketTime | None = None


class Diagnostics(BaseModel):
    providers_attempted: tuple[Provider, ...]
    providers_succeeded: tuple[Provider, ...]
    providers_failed: tuple[Provider, ...]
    requests_attempted: int
    retries: int
    redirects: int
    cache_hits: int
    candidates_retrieved: int
    publication_timestamps: int
    original_urls: int
    invalid_articles: int
    outside_window: int
    uncertain_timestamps: int
    irrelevant_articles: int
    eligible_articles: int
    duplicates_removed: int
    unique_articles: int
    corroborating_discoveries: int
    unique_events: int
    events_returned: int
    exclusion_reasons: dict[str, int]
    sources: tuple[SourceDiagnostic, ...]
    partial: bool
    duration_seconds: float
    paid_news_api_calls: Literal[0] = 0
    llm_inference_calls: Literal[0] = 0


class NewsRunProblem(BaseModel, frozen=True):
    code: Literal["all_news_sources_failed"] = "all_news_sources_failed"
    message: str = "No news discovery sources returned usable results"


class NewsRun(BaseModel):
    run_id: UUID
    status: Literal["complete", "partial", "failed"]
    started_at: MarketTime
    window_start: MarketTime
    completed_at: MarketTime
    top_n: TopCount
    lookback_hours: Hours
    events: tuple[Event, ...]
    evidence: tuple[Article, ...]
    diagnostics: Diagnostics
    warnings: tuple[str, ...]
    error: NewsRunProblem | None = None


class CategoryInfo(BaseModel):
    category: Category
    description: str

"""Typed configuration for the local service and readiness checks."""

from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, StringConstraints, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.news_engine.sources import FEEDS, GDELT_QUERIES, GOOGLE_QUERIES, FeedId
from backend.schemas.impact import (
    Alias,
    CompanyExposure,
    IssuerClassification,
    MappingWeights,
    PriorityWeights,
    Sector,
    TransmissionRule,
    UniverseChoice,
)
from backend.schemas.news import Category, NewsWeights, Tier

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
NewsTerm = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
NewsTerms = Annotated[tuple[NewsTerm, ...], Field(max_length=30)]
NewsDomain = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=253,
        pattern=r"(?i)^[a-z0-9][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$",
    ),
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8-sig",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_name: NonEmptyStr = "AlphaCouncil"
    app_env: Literal["development", "test", "production"] = "development"
    market: Literal["INDIA"] = "INDIA"
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    upstox_analytics_token: SecretStr | None = None
    tavily_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    openai_default_model: str = ""
    gemini_default_model: str = ""
    default_llm_provider: Literal["openai", "gemini"] = "gemini"
    allow_paid_fallback: bool = False
    llm_enable_live_inference: bool = False
    llm_max_input_tokens_per_agent: int | None = Field(default=None, ge=1000, le=16000)
    llm_max_output_tokens_per_agent: int = Field(default=1200, ge=256, le=4000)
    llm_max_total_tokens_per_run: int | None = Field(default=None, ge=512, le=100000)
    llm_max_inference_attempts_per_run: int | None = Field(default=None, ge=2, le=8)
    llm_max_concurrent_requests: int = Field(default=2, ge=1, le=4)
    llm_request_timeout_seconds: float = Field(default=45, ge=1, le=90)
    llm_run_timeout_seconds: float | None = Field(default=None, ge=2, le=300)
    llm_max_cost_per_run_usd: Decimal | None = Field(default=None, gt=0, le=10, allow_inf_nan=False)
    llm_daily_budget_usd: Decimal | None = Field(default=None, gt=0, le=100, allow_inf_nan=False)
    llm_enable_output_repair: bool = False
    llm_cache_ttl_seconds: int = Field(default=900, ge=1, le=3600)

    council_default_debate_rounds: int = Field(default=1, ge=0, le=2)
    council_max_debate_rounds: int = Field(default=2, ge=0, le=2)
    council_max_challenges_per_agent: int = Field(default=3, ge=1, le=3)
    council_max_opening_output_tokens: int = Field(default=1200, ge=256, le=4000)
    council_max_debate_output_tokens: int = Field(default=800, ge=128, le=4000)
    council_max_judge_output_tokens: int = Field(default=1200, ge=256, le=4000)
    council_max_total_tokens_per_run: int = Field(default=40000, ge=512, le=100000)
    council_max_inference_attempts_per_run: int = Field(default=8, ge=1, le=8)
    council_max_cost_per_run_usd: Decimal = Field(default=Decimal("0.10"), gt=0, le=10)
    council_max_concurrent_requests: int = Field(default=2, ge=1, le=2)
    council_run_timeout_seconds: float = Field(default=240, ge=1, le=300)
    council_enable_output_repair: bool = False
    council_cache_ttl_seconds: int = Field(default=900, ge=1, le=3600)

    news_lookback_hours: int = Field(default=24, ge=1, le=24)
    top_news_count: Literal[5, 10] = 10
    max_debate_rounds: int = Field(default=2, ge=1, le=10)
    max_stocks_per_run: int = Field(default=10, ge=1, le=100)
    max_cost_per_run_usd: Decimal = Field(default=Decimal("0.50"), gt=0, allow_inf_nan=False)
    request_timeout_seconds: float = Field(default=30, gt=0, le=120)

    instrument_cache_dir: Path = PROJECT_ROOT / "data" / "raw" / "instruments"
    instrument_refresh_seconds: int = Field(default=86_400, ge=60, le=604_800)
    quote_cache_ttl_seconds: int = Field(default=10, ge=1, le=120)
    history_cache_ttl_seconds: int = Field(default=300, ge=1, le=3600)
    quote_freshness_seconds: int = Field(default=120, ge=1, le=1800)
    market_quote_batch_size: int = Field(default=50, ge=1, le=500)
    market_history_max_days: int = Field(default=3660, ge=1, le=20_000)
    market_history_max_chunks: int = Field(default=16, ge=1, le=30)
    market_history_max_candles: int = Field(default=20_000, ge=1, le=50_000)
    market_max_retries: int = Field(default=2, ge=0, le=3)
    market_retry_max_delay_seconds: float = Field(default=5, gt=0, le=30)
    analytics_data_dir: Path = PROJECT_ROOT / "data" / "raw" / "analytics"
    analytics_trading_days_per_year: int = Field(default=252, ge=100, le=366)
    analytics_default_benchmark: Annotated[str, Field(min_length=1, max_length=96)] = "NIFTY50"
    analytics_risk_lookback_days: int = Field(default=365, ge=90, le=3660)
    analytics_min_risk_observations: int = Field(default=60, ge=2, le=1000)
    analytics_min_beta_observations: int = Field(default=60, ge=2, le=1000)
    analytics_min_var_observations: int = Field(default=250, ge=250, le=2000)
    analytics_require_known_adjustment_for_strict_risk: bool = True

    news_enable_google_rss: bool = True
    news_enable_publisher_rss: bool = True
    news_enable_gdelt: bool = True
    news_google_queries: tuple[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=240)], ...
    ] = Field(default=GOOGLE_QUERIES, min_length=1, max_length=20)
    news_gdelt_queries: tuple[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=240)], ...
    ] = Field(default=GDELT_QUERIES, min_length=1, max_length=8)
    news_feeds: tuple[FeedId, ...] = Field(
        default=tuple(key for key, feed in FEEDS.items() if feed.enabled), max_length=10
    )
    news_google_max_queries: int = Field(default=8, ge=1, le=8)
    news_publisher_max_feeds: int = Field(default=10, ge=1, le=10)
    news_gdelt_max_queries: int = Field(default=2, ge=1, le=2)
    news_max_http_attempts: int = Field(default=24, ge=1, le=24)
    news_max_concurrent_requests: int = Field(default=3, ge=1, le=3)
    news_cache_ttl_seconds: int = Field(default=900, ge=1, le=3600)
    news_request_timeout_seconds: float = Field(default=10, ge=1, le=30)
    news_run_timeout_seconds: float = Field(default=90, ge=1, le=120)
    news_run_ttl_seconds: int = Field(default=3600, ge=1, le=86400)
    news_weights: NewsWeights = Field(default_factory=NewsWeights)
    news_category_keywords: dict[Category, NewsTerms] = Field(default_factory=dict, max_length=13)
    news_source_quality: dict[NewsDomain, Tier] = Field(default_factory=dict, max_length=100)

    impact_default_universe: UniverseChoice = "nifty500"
    impact_preferred_exchange: Literal["NSE", "BSE"] = "NSE"
    impact_max_stocks_per_run: int = Field(default=10, ge=1, le=50)
    impact_max_direct_stocks_per_event: int = Field(default=5, ge=1, le=20)
    impact_max_indirect_stocks_per_event: int = Field(default=5, ge=1, le=20)
    impact_max_stocks_per_sector: int = Field(default=3, ge=1, le=10)
    impact_min_mapping_strength: float = Field(default=50, ge=0, le=100)
    impact_universe_cache_dir: Path = PROJECT_ROOT / "data" / "raw" / "impact"
    impact_universe_cache_ttl_seconds: int = Field(default=86_400, ge=60, le=2_592_000)
    impact_run_cache_ttl_seconds: int = Field(default=1_800, ge=1, le=86_400)
    impact_mapping_weights: MappingWeights = Field(default_factory=MappingWeights)
    impact_priority_weights: PriorityWeights = Field(default_factory=PriorityWeights)
    impact_aliases: tuple[Alias, ...] = Field(default=(), max_length=200)
    impact_company_exposures: tuple[CompanyExposure, ...] = Field(default=(), max_length=500)
    impact_extra_sectors: tuple[Sector, ...] = Field(default=(), max_length=32)
    impact_issuer_classifications: tuple[IssuerClassification, ...] = Field(
        default=(), max_length=200
    )
    impact_industry_mapping: dict[str, str] = Field(default_factory=dict, max_length=100)
    impact_rules: tuple[TransmissionRule, ...] | None = Field(default=None, max_length=100)

    database_url: SecretStr = SecretStr("sqlite+aiosqlite:///./data/alphacouncil.db")
    database_enabled: bool = True
    database_busy_timeout_ms: int = Field(default=5000, ge=100, le=15000)
    database_enable_wal: bool = True
    job_max_queued_runs: int = Field(default=20, ge=1, le=100)
    job_shutdown_grace_seconds: float = Field(default=15, ge=0, le=60)
    job_heartbeat_interval_seconds: float = Field(default=10, gt=0, le=60)
    sse_heartbeat_interval_seconds: float = Field(default=15, gt=0, le=60)
    sse_max_connections: int = Field(default=20, ge=1, le=100)
    sse_replay_batch_size: int = Field(default=100, ge=1, le=200)
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    enable_trade_execution: bool = False

    @field_validator("cors_origins")
    @classmethod
    def validate_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            parsed = urlsplit(origin)
            # Accessing port also validates its syntax and range.
            port = parsed.port
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or "*" in origin
                or any(char.isspace() for char in origin)
                or origin != f"{parsed.scheme}://{parsed.netloc}"
                or parsed.username is not None
                or parsed.password is not None
                or port == 0
            ):
                raise ValueError("CORS origins must be exact HTTP(S) origins")
        return origins

    @field_validator("top_news_count", mode="before")
    @classmethod
    def parse_top_news_count(cls, value: object) -> object:
        if isinstance(value, str) and value in {"5", "10"}:
            return int(value)
        return value

    @field_validator("news_feeds")
    @classmethod
    def approved_feeds(cls, sources: tuple[FeedId, ...]) -> tuple[FeedId, ...]:
        if any(not FEEDS[source].enabled for source in sources):
            raise ValueError("News feed is outside the approved registry")
        return tuple(dict.fromkeys(sources))

    @field_validator(
        "upstox_analytics_token",
        "tavily_api_key",
        "openai_api_key",
        "google_api_key",
        "langsmith_api_key",
    )
    @classmethod
    def normalize_optional_key(cls, value: SecretStr | None) -> SecretStr | None:
        key = value.get_secret_value().strip() if value is not None else ""
        if any(not 33 <= ord(char) <= 126 for char in key):
            raise ValueError("API credentials must contain printable ASCII without whitespace")
        return SecretStr(key) if key else None

    @field_validator("enable_trade_execution")
    @classmethod
    def require_research_only(cls, value: bool) -> bool:
        if value:
            raise ValueError("Trade execution must remain disabled")
        return value

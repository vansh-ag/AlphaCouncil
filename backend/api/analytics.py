"""Read-only Phase 4 analytics routes."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime, BeforeValidator

from backend.analytics.providers import capabilities
from backend.analytics.registry import REGISTRY
from backend.analytics.service import AnalyticsEngine
from backend.api.market import ErrorResponse, Interval, MarketDate
from backend.market_data.base import IST, InstrumentKey, MarketDataError
from backend.schemas.analytics import (
    FundamentalResult,
    MetricDefinition,
    Profile,
    ProviderCapability,
    RiskResult,
    Scope,
    TechnicalResult,
)

router = APIRouter(
    prefix="/api/v1",
    tags=["stock analytics"],
    responses={422: {"model": ErrorResponse, "description": "Invalid analytics request"}},
)


def engine(request: Request) -> AnalyticsEngine:
    return request.app.state.analytics_engine


def parse_as_of(value: object) -> datetime:
    if not isinstance(value, str) or len(value) > 40 or "T" not in value:
        raise ValueError("Use an ISO 8601 timestamp with an offset")
    return datetime.fromisoformat(value)


AsOf = Annotated[AwareDatetime, BeforeValidator(parse_as_of)]
Service = Annotated[AnalyticsEngine, Depends(engine)]


def analysis_time(as_of: datetime | None) -> datetime:
    now = datetime.now(IST)
    if as_of is None:
        return now
    if as_of > now or as_of.year < 1900:
        raise MarketDataError("invalid_request")
    return as_of.astimezone(IST)


@router.get("/stocks/fundamentals")
async def stock_fundamentals(
    service: Service,
    instrument_key: InstrumentKey,
    as_of: AsOf | None = None,
    scope: Scope = "consolidated",
) -> FundamentalResult:
    return await service.fundamentals(
        instrument_key, analysis_time(as_of), scope, as_of is not None
    )


@router.get("/stocks/technicals")
async def stock_technicals(
    service: Service,
    instrument_key: InstrumentKey,
    interval: Interval,
    start_date: MarketDate,
    end_date: MarketDate,
    roc_periods: Annotated[int, Query(ge=1, le=252)] = 12,
    limit: Annotated[int, Query(ge=0, le=500)] = 100,
) -> TechnicalResult:
    return await service.technicals(
        instrument_key,
        interval,
        start_date,
        end_date,
        analysis_time(None),
        roc=roc_periods,
        limit=limit,
    )


@router.get("/stocks/risk")
async def stock_risk(
    service: Service,
    instrument_key: InstrumentKey,
    start_date: MarketDate,
    end_date: MarketDate,
    benchmark: Annotated[str, Query(min_length=1, max_length=96, pattern=r"\S")] | None = None,
    risk_free_rate: Annotated[float, Query(gt=-1, le=1, allow_inf_nan=False)] | None = None,
    strict: bool | None = None,
    annualize: bool = False,
    limit: Annotated[int, Query(ge=0, le=1000)] = 500,
) -> RiskResult:
    return await service.risk(
        instrument_key,
        benchmark,
        start_date,
        end_date,
        analysis_time(None),
        rate=risk_free_rate,
        strict=strict,
        annualize=annualize,
        limit=limit,
    )


@router.get("/stocks/profile")
async def stock_profile(
    service: Service,
    instrument_key: InstrumentKey,
    as_of: AsOf | None = None,
    news_run_id: UUID | None = None,
    impact_run_id: UUID | None = None,
    scope: Scope = "consolidated",
) -> Profile:
    return await service.profile(
        instrument_key,
        analysis_time(as_of),
        scope,
        as_of is not None,
        news_run_id,
        impact_run_id,
    )


@router.get("/analytics/metrics")
async def analytics_metrics() -> list[MetricDefinition]:
    return list(REGISTRY.values())


@router.get("/analytics/providers")
async def analytics_providers(service: Service) -> list[ProviderCapability]:
    token = service.settings.upstox_analytics_token
    return capabilities(bool(token and token.get_secret_value().strip()))

"""Read-only Phase 1 REST routes."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, BeforeValidator

from backend.market_data.base import (
    CandleSeries,
    Exchange,
    IndexQuote,
    InstrumentKey,
    InstrumentResult,
    MarketDataError,
    MarketStatus,
    Quote,
    SearchResult,
)
from backend.market_data.service import MarketService


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


router = APIRouter(
    prefix="/api/v1",
    tags=["market data"],
    responses={422: {"model": ErrorResponse, "description": "Invalid market data request"}},
)


def market_service(request: Request) -> MarketService:
    return request.app.state.market_service


Service = Annotated[MarketService, Depends(market_service)]
QueryText = Annotated[str, Query(min_length=1, max_length=120, pattern=r"\S")]
Interval = Annotated[str, Query(min_length=2, max_length=5)]


def parse_date(value: object) -> date:
    if not isinstance(value, str) or len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise ValueError("Use YYYY-MM-DD")
    return date.fromisoformat(value)


MarketDate = Annotated[date, BeforeValidator(parse_date)]


@router.get("/market/status")
async def market_status(service: Service, exchange: Exchange | None = None) -> list[MarketStatus]:
    return await service.market_status(exchange)


@router.get("/market/indices")
async def indices(service: Service) -> list[IndexQuote]:
    return await service.indices()


@router.get("/stocks/search")
async def search(
    service: Service,
    q: QueryText,
    exchange: Exchange | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SearchResult:
    return await service.search(q, exchange, limit)


@router.get("/stocks/instrument")
async def instrument(
    service: Service,
    instrument_key: InstrumentKey | None = None,
    q: QueryText | None = None,
    exchange: Exchange | None = None,
) -> InstrumentResult:
    return await service.instrument(instrument_key, q, exchange)


@router.get("/stocks/quote")
async def quote(service: Service, instrument_key: InstrumentKey) -> Quote:
    return await service.quote(instrument_key)


@router.get("/stocks/history")
async def history(
    service: Service,
    instrument_key: InstrumentKey,
    interval: Interval,
    start_date: MarketDate,
    end_date: MarketDate,
) -> CandleSeries:
    return await service.candles(instrument_key, interval, (start_date, end_date))


@router.get("/stocks/intraday")
async def intraday(
    service: Service,
    instrument_key: InstrumentKey,
    interval: Interval = "1m",
) -> CandleSeries:
    return await service.candles(instrument_key, interval, None)


def market_error_payload(error: MarketDataError) -> ErrorResponse:
    return ErrorResponse(error=ErrorDetail(code=error.code, message=error.message))

"""Read-only Upstox Analytics market data adapter."""

import asyncio
import gzip
import io
import json
import logging
import math
import random
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Annotated, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from backend.config import Settings
from backend.market_data.base import (
    IST,
    Candle,
    CandleInterval,
    Exchange,
    Holiday,
    Instrument,
    MarketDataError,
    MarketStatus,
    Price,
    Quantity,
    Quote,
    SessionState,
    TradingWindow,
)

API = "https://api.upstox.com"
MASTER = "https://assets.upstox.com/market-quote/instruments/exchange"
GZIP_LIMIT = 32 * 1024 * 1024
MASTER_LIMIT = 128 * 1024 * 1024
API_LIMIT = 8 * 1024 * 1024
LOG = logging.getLogger(__name__)
Epoch = Annotated[int, Field(strict=True, gt=0)]
T = TypeVar("T")
STATES: dict[str, SessionState] = {
    "NORMAL_OPEN": "open",
    "NORMAL_CLOSE": "closed",
    "PRE_OPEN_START": "pre_open",
    "PRE_OPEN_M_END": "pre_open",
    "PRE_OPEN_END": "pre_open",
    "CLOSING_START": "closing",
    "CLOSING_END": "closed",
}


class _OHLC(BaseModel):
    open: Price | None = None
    high: Price | None = None
    low: Price | None = None


class _QuoteRow(BaseModel):
    instrument_token: str
    last_price: Price | None = None
    ohlc: _OHLC | None = None
    prev_close_price: Price | None = None
    volume: Quantity | None = None
    last_trade_time: str | Annotated[int, Field(strict=True)] | None = None
    timestamp: str | None = None


class _StatusRow(BaseModel):
    exchange: str
    status: str
    last_updated: Epoch


class _TimingRow(BaseModel):
    exchange: str
    start_time: Epoch
    end_time: Epoch


class _HolidayRow(BaseModel):
    date: date
    holiday_type: str
    closed_exchanges: list[str]
    open_exchanges: list[_TimingRow]


def _validate(adapter: TypeAdapter[T], value: object) -> T:
    try:
        return adapter.validate_python(value)
    except ValidationError:
        raise MarketDataError("invalid_upstream_response") from None


def _timestamp(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(IST)
    except (ValueError, OverflowError):
        raise MarketDataError("invalid_upstream_response") from None


def _epoch(value: str | int) -> datetime:
    try:
        if isinstance(value, str) and (not value.isascii() or not value.isdecimal()):
            raise ValueError
        millis = int(value)
        if millis <= 0:
            raise ValueError
        return datetime.fromtimestamp(millis / 1000, IST)
    except (ValueError, OverflowError, OSError):
        raise MarketDataError("invalid_upstream_response") from None


def _retry_after(header: str | None) -> int | None:
    if not header:
        return None
    try:
        if header.isascii() and header.isdecimal():
            return min(int(header), 2_147_483_647)
        return max(
            0, math.ceil((parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds())
        )
    except (ValueError, TypeError, OverflowError):
        return None


def _decode_master(raw: bytes) -> list[object]:
    try:
        if raw.startswith(b"\x1f\x8b"):
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as file:
                raw = file.read(MASTER_LIMIT + 1)
        if len(raw) > MASTER_LIMIT:
            raise ValueError
        payload = json.loads(raw)
    except (ValueError, OSError, EOFError, RecursionError):
        raise MarketDataError("invalid_upstream_response") from None
    if not isinstance(payload, list):
        raise MarketDataError("invalid_upstream_response")
    return payload


def _windows(rows: list[_TimingRow], day: date) -> dict[Exchange, tuple[TradingWindow, ...]]:
    by_exchange: dict[Exchange, list[TradingWindow]] = defaultdict(list)
    for row in rows:
        if row.exchange not in {"NSE", "BSE"}:
            continue
        start, end = _epoch(row.start_time), _epoch(row.end_time)
        if start.date() != day or end.date() != day or start >= end:
            raise MarketDataError("invalid_upstream_response")
        by_exchange[row.exchange].append(TradingWindow(opens_at=start, closes_at=end))
    return {
        exchange: tuple(sorted(windows, key=lambda window: window.opens_at))
        for exchange, windows in by_exchange.items()
    }


class Upstox:
    name = "upstox"

    def __init__(self, client: httpx.AsyncClient, settings: Settings) -> None:
        self.client = client
        self.settings = settings
        self._requests = asyncio.Semaphore(6)

    def require_auth(self) -> None:
        if self.settings.upstox_analytics_token is None:
            raise MarketDataError("provider_not_configured")

    async def _request(
        self,
        path: str,
        operation: str,
        *,
        params: dict[str, str] | None = None,
        auth: bool = True,
    ) -> bytes:
        headers = {"Accept": "application/json"}
        limit = GZIP_LIMIT
        if auth:
            self.require_auth()
            token = self.settings.upstox_analytics_token
            assert token is not None
            headers["Authorization"] = f"Bearer {token.get_secret_value()}"
            limit = API_LIMIT

        for attempt in range(self.settings.market_max_retries + 1):
            try:
                async with asyncio.timeout(self.settings.request_timeout_seconds):
                    async with (
                        self._requests,
                        self.client.stream(
                            "GET",
                            f"{API}{path}" if auth else path,
                            params=params,
                            headers=headers,
                            follow_redirects=False,
                        ) as response,
                    ):
                        status = response.status_code
                        if response.is_success:
                            raw = bytearray()
                            async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                                raw.extend(chunk)
                                if len(raw) > limit:
                                    raise MarketDataError("invalid_upstream_response")
                            return bytes(raw)
                        retry_after = _retry_after(response.headers.get("Retry-After"))
            except (TimeoutError, httpx.TimeoutException):
                error, retry = MarketDataError("upstream_timeout"), True
            except httpx.DecodingError:
                raise MarketDataError("invalid_upstream_response") from None
            except httpx.RequestError:
                error, retry = MarketDataError("upstream_unavailable"), True
            else:
                if status in {401, 403} and auth:
                    error, retry = MarketDataError("provider_authentication_failed"), False
                elif status == 429:
                    error, retry = MarketDataError("rate_limit", retry_after=retry_after), True
                elif status in {500, 502, 503, 504}:
                    error = MarketDataError(
                        "upstream_unavailable", retry_after=retry_after if status == 503 else None
                    )
                    retry = True
                else:
                    error, retry = MarketDataError("invalid_upstream_response"), False

            LOG.warning(
                "market_provider_request_failed",
                extra={
                    "provider": self.name,
                    "operation": operation,
                    "error_code": error.code,
                    "attempt": attempt + 1,
                },
            )
            delay_limit = self.settings.market_retry_max_delay_seconds
            if (
                not retry
                or attempt == self.settings.market_max_retries
                or (error.retry_after is not None and error.retry_after > delay_limit)
            ):
                raise error from None
            backoff = min(delay_limit, 0.25 * 2**attempt)
            delay = max(error.retry_after or 0, random.uniform(backoff / 2, backoff))
            await asyncio.sleep(delay)

        raise AssertionError("Retry loop exhausted")

    async def _data(
        self,
        path: str,
        operation: str,
        params: dict[str, str] | None = None,
    ) -> object:
        raw = await self._request(path, operation, params=params)
        try:
            payload = json.loads(raw)
        except (ValueError, RecursionError):
            raise MarketDataError("invalid_upstream_response") from None
        if (
            not isinstance(payload, dict)
            or payload.get("status") != "success"
            or "data" not in payload
        ):
            raise MarketDataError("invalid_upstream_response")
        return payload["data"]

    async def download_master(self, exchange: Exchange) -> tuple[str, list[object]]:
        url = f"{MASTER}/{exchange}.json.gz"
        raw = await self._request(url, "instrument_master", auth=False)
        return url, await asyncio.to_thread(_decode_master, raw)

    async def get_quotes(self, instruments: list[Instrument]) -> dict[str, Quote]:
        if not instruments or len(instruments) > 500:
            raise MarketDataError("invalid_request")
        by_key = {instrument.instrument_key: instrument for instrument in instruments}
        result = await self._data(
            "/v3/market-quote/quotes", "quotes", {"instrument_key": ",".join(by_key)}
        )
        rows = _validate(TypeAdapter(dict[str, _QuoteRow]), result)
        retrieved_at = datetime.now(IST)
        quotes = {}
        for row in rows.values():
            key = row.instrument_token
            if key not in by_key or key in quotes:
                raise MarketDataError("invalid_upstream_response")
            instrument = by_key[key]
            last, previous = row.last_price, row.prev_close_price
            change = None if last is None or previous is None else last - previous
            percent = None if change is None or not previous else (change / previous) * 100
            if percent is not None and not math.isfinite(percent):
                raise MarketDataError("invalid_upstream_response")
            ohlc = row.ohlc or _OHLC()
            if ohlc.high is not None and ohlc.low is not None and ohlc.high < ohlc.low:
                raise MarketDataError("invalid_upstream_response")
            # Some instruments have no applicable last-trade timestamp.
            trade_time = (
                _epoch(row.last_trade_time)
                if row.last_trade_time not in (None, "", "0", 0)
                else None
            )
            provider_time = _timestamp(row.timestamp) if row.timestamp is not None else None
            quotes[key] = Quote(
                instrument_key=key,
                trading_symbol=instrument.trading_symbol,
                exchange=instrument.exchange,
                last_price=last,
                open=ohlc.open,
                high=ohlc.high,
                low=ohlc.low,
                previous_close=previous,
                price_change=change,
                percent_change=percent,
                volume=row.volume,
                exchange_timestamp=trade_time,
                provider_timestamp=provider_time,
                retrieved_at=retrieved_at,
                currency="INR" if instrument.segment.endswith("_EQ") else None,
                provider=self.name,
            )
        return quotes

    @staticmethod
    def history_ranges(
        interval: CandleInterval,
        start: date,
        end: date,
        max_chunks: int,
    ) -> list[tuple[date, date]]:
        short_interval = interval.unit in {"minutes", "hours"}
        if end < start or start < date(2022 if short_interval else 2000, 1, 1):
            raise MarketDataError("invalid_request")
        # Fixed day windows conservatively fit any calendar month, quarter or decade.
        if interval.unit == "minutes" and interval.count <= 15:
            days = 28
        elif short_interval:
            days = 89
        elif interval.unit == "days":
            days = 3650
        else:
            return [(start, end)]
        size = (end - start).days + 1
        if (size + days - 1) // days > max_chunks:
            raise MarketDataError("invalid_request")
        return [
            (start + timedelta(days=offset), start + timedelta(days=min(offset + days, size) - 1))
            for offset in range(0, size, days)
        ]

    async def get_candles(
        self,
        instrument: Instrument,
        interval: CandleInterval,
        dates: tuple[date, date] | None,
    ) -> tuple[Candle, ...]:
        key = quote(instrument.instrument_key, safe="")
        tail = f"{key}/{interval.unit}/{interval.count}"
        if dates is None:
            path = f"/v3/historical-candle/intraday/{tail}"
        else:
            start, end = dates
            path = f"/v3/historical-candle/{tail}/{end.isoformat()}/{start.isoformat()}"
        data = await self._data(path, "intraday" if dates is None else "historical")
        if not isinstance(data, dict) or not isinstance(data.get("candles"), list):
            raise MarketDataError("invalid_upstream_response")

        now = datetime.now(IST)
        candles = []
        adapter = TypeAdapter(Candle)
        for row in data["candles"]:
            if not isinstance(row, list) or len(row) not in {6, 7} or not isinstance(row[0], str):
                raise MarketDataError("invalid_upstream_response")
            timestamp = _timestamp(row[0])
            candle = _validate(
                adapter,
                {
                    "timestamp": timestamp,
                    "open": row[1],
                    "high": row[2],
                    "low": row[3],
                    "close": row[4],
                    "volume": row[5],
                    "open_interest": row[6] if len(row) == 7 else None,
                    "instrument_key": instrument.instrument_key,
                    "interval": interval.label,
                    "source": self.name,
                },
            )
            if (
                timestamp > now
                or not candle.low <= candle.open <= candle.high
                or not candle.low <= candle.close <= candle.high
            ):
                raise MarketDataError("invalid_upstream_response")
            # This adapter supports cash equities and indices, which have no open interest.
            candles.append(candle.model_copy(update={"open_interest": None}))
        return tuple(candles)

    async def get_market_status(self, exchange: Exchange) -> MarketStatus:
        data = await self._data(f"/v2/market/status/{exchange}", "market_status")
        row = _validate(TypeAdapter(_StatusRow), data)
        now, updated = datetime.now(IST), _epoch(row.last_updated)
        if row.exchange != exchange or updated > now:
            raise MarketDataError("invalid_upstream_response")
        state = STATES.get(row.status, "unknown")
        return MarketStatus(
            exchange=exchange,
            state=state,
            available=True,
            retrieved_at=now,
            provider_status=row.status if state != "unknown" else None,
            updated_at=updated,
            source=self.name,
            reason="unrecognized_market_state" if state == "unknown" else None,
        )

    async def get_market_timings(self, day: date) -> dict[Exchange, tuple[TradingWindow, ...]]:
        data = await self._data(f"/v2/market/timings/{day.isoformat()}", "market_timings")
        return _windows(_validate(TypeAdapter(list[_TimingRow]), data), day)

    async def get_holidays(self) -> dict[date, Holiday]:
        data = await self._data("/v2/market/holidays", "market_holidays")
        rows = _validate(TypeAdapter(list[_HolidayRow]), data)
        holidays = {}
        for row in rows:
            if row.holiday_type in {"TRADING_HOLIDAY", "SPECIAL_TIMING"}:
                windows = _windows(row.open_exchanges, row.date)
                holidays[row.date] = Holiday(
                    date=row.date, closed=frozenset(row.closed_exchanges), special=windows
                )
        return holidays

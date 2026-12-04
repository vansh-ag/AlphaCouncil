"""Public market data contracts and provider boundary."""

from datetime import date
from typing import Annotated, Literal, Protocol
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, Field, FiniteFloat, StringConstraints

IST = ZoneInfo("Asia/Kolkata")
Exchange = Literal["NSE", "BSE"]
Segment = Literal["NSE_EQ", "BSE_EQ", "NSE_INDEX", "BSE_INDEX"]
Unit = Literal["minutes", "hours", "days", "weeks", "months"]
InstrumentKey = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=8,
        max_length=96,
        pattern=r"^(NSE|BSE)_(EQ|INDEX)\|[^|,\\/?#%\r\n\t]+$",
    ),
]
Price = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
Quantity = Annotated[int, Field(strict=True, ge=0)]
Freshness = Literal["fresh", "stale", "last_available_market_close", "unknown", "unavailable"]
SessionState = Literal["open", "pre_open", "closing", "closed", "unknown"]

# Stable response codes with text independent of upstream input.
ERRORS: dict[str, tuple[int, str]] = {
    "invalid_request": (422, "Invalid market data request"),
    "instrument_not_found": (404, "Instrument not found in the current master"),
    "ambiguous_instrument": (409, "Multiple listings match. Specify exchange or instrument_key"),
    "instrument_not_available": (404, "Instrument is unavailable from the provider"),
    "provider_not_configured": (503, "Market data provider credentials are not configured"),
    "provider_authentication_failed": (502, "Market data provider denied authentication or access"),
    "rate_limit": (429, "Market data provider rate limit reached"),
    "upstream_timeout": (504, "Market data provider timed out"),
    "upstream_unavailable": (503, "Market data provider is unavailable"),
    "invalid_upstream_response": (502, "Market data provider returned an invalid response"),
}


class MarketDataError(Exception):
    def __init__(self, code: str, *, retry_after: int | None = None) -> None:
        self.code = code
        self.status, self.message = ERRORS[code]
        self.retry_after = retry_after
        super().__init__(self.message)


class Instrument(BaseModel, frozen=True):
    instrument_key: InstrumentKey
    trading_symbol: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=250)
    exchange: Exchange
    segment: Segment
    instrument_type: str = Field(min_length=1, max_length=30)
    isin: str | None = Field(default=None, pattern=r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
    exchange_token: str | None = Field(default=None, max_length=32)
    tick_size: Price | None = None
    lot_size: Quantity | None = None


class MasterSource(BaseModel, frozen=True):
    sources: tuple[str, ...]
    downloaded_at: AwareDatetime
    stale: bool = False


class InstrumentResult(BaseModel):
    master: MasterSource
    instrument: Instrument


class SearchResult(BaseModel):
    master: MasterSource
    matches: list[Instrument]
    total: int
    ambiguous: bool


class Quote(BaseModel, frozen=True):
    instrument_key: InstrumentKey
    trading_symbol: str
    exchange: Exchange
    last_price: Price | None = None
    open: Price | None = None
    high: Price | None = None
    low: Price | None = None
    previous_close: Price | None = None
    price_change: FiniteFloat | None = None
    percent_change: FiniteFloat | None = None
    volume: Quantity | None = None
    exchange_timestamp: AwareDatetime | None = None
    provider_timestamp: AwareDatetime | None = None
    retrieved_at: AwareDatetime
    currency: Literal["INR"] | None
    provider: str
    freshness: Freshness = "unknown"
    cached: bool = False
    stale_if_error: bool = False


class Candle(BaseModel, frozen=True):
    timestamp: AwareDatetime
    open: Price
    high: Price
    low: Price
    close: Price
    volume: Quantity | None
    open_interest: Quantity | None
    instrument_key: InstrumentKey
    interval: str
    source: str


class CandleSeries(BaseModel):
    instrument_key: InstrumentKey
    interval: str
    source: str
    candles: tuple[Candle, ...]
    retrieved_at: AwareDatetime
    cached: bool = False
    adjustment: Literal["unknown"] = "unknown"


class MarketStatus(BaseModel, frozen=True):
    exchange: Exchange
    state: SessionState
    available: bool
    provider_status: str | None = None
    updated_at: AwareDatetime | None = None
    retrieved_at: AwareDatetime
    source: str
    reason: str | None = None


class IndexQuote(BaseModel):
    name: str
    exchange: Exchange
    availability: Literal["available", "unavailable"]
    instrument_key: InstrumentKey | None = None
    quote: Quote | None = None
    reason: str | None = None


class TradingWindow(BaseModel, frozen=True):
    opens_at: AwareDatetime
    closes_at: AwareDatetime


class Holiday(BaseModel, frozen=True):
    date: date
    closed: frozenset[str]
    special: dict[Exchange, tuple[TradingWindow, ...]]


class CandleInterval(BaseModel, frozen=True):
    unit: Unit
    count: int

    @classmethod
    def parse(cls, value: str, *, intraday: bool = False) -> "CandleInterval":
        suffixes: dict[str, tuple[Unit, int]] = {
            "m": ("minutes", 300),
            "h": ("hours", 5),
            "d": ("days", 1),
            "w": ("weeks", 1),
            "mo": ("months", 1),
        }
        numbers = value.rstrip("mhdwo")
        if not numbers.isascii() or not numbers.isdecimal() or len(numbers) > 3:
            raise MarketDataError("invalid_request")
        suffix = value[len(numbers) :]
        if suffix not in suffixes:
            raise MarketDataError("invalid_request")
        unit, maximum = suffixes[suffix]
        count = int(numbers)
        if not 1 <= count <= maximum or (intraday and unit in {"weeks", "months"}):
            raise MarketDataError("invalid_request")
        return cls(unit=unit, count=count)

    @property
    def label(self) -> str:
        suffix = "mo" if self.unit == "months" else self.unit[0]
        return f"{self.count}{suffix}"


class MarketDataProvider(Protocol):
    name: str

    def require_auth(self) -> None: ...

    async def download_master(self, exchange: Exchange) -> tuple[str, list[object]]: ...

    async def get_quotes(self, instruments: list[Instrument]) -> dict[str, Quote]: ...

    def history_ranges(
        self,
        interval: CandleInterval,
        start: date,
        end: date,
        max_chunks: int,
    ) -> list[tuple[date, date]]: ...

    async def get_candles(
        self,
        instrument: Instrument,
        interval: CandleInterval,
        dates: tuple[date, date] | None,
    ) -> tuple[Candle, ...]: ...

    async def get_market_status(self, exchange: Exchange) -> MarketStatus: ...

    async def get_market_timings(self, day: date) -> dict[Exchange, tuple[TradingWindow, ...]]: ...

    async def get_holidays(self) -> dict[date, Holiday]: ...

"""Validated local data and typed analytics responses."""

from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    field_validator,
    model_validator,
)

from backend.market_data.base import (
    IST,
    CandleInterval,
    Instrument,
    InstrumentKey,
    MarketDataError,
    MasterSource,
    Quote,
)

Scope = Literal["consolidated", "standalone"]
SectorType = Literal["industrial", "bank", "nbfc", "insurance", "unknown"]
Adjustment = Literal["raw", "split_adjusted", "dividend_adjusted", "total_return", "unknown"]
Status = Literal[
    "available",
    "missing_input",
    "not_applicable",
    "insufficient_history",
    "invalid_denominator",
    "unverified_source",
]
Amount = Annotated[Decimal, Field(allow_inf_nan=False, max_digits=28, decimal_places=10)]
Positive = Annotated[Amount, Field(gt=0)]
Nonnegative = Annotated[Amount, Field(ge=0)]
Text = Annotated[str, Field(min_length=1, max_length=500)]
ISIN = Annotated[str, Field(pattern=r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")]
UNITS = {"inr": 1, "thousands": 1000, "lakhs": 100_000, "crores": 10_000_000, "millions": 1_000_000}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Provenance(Input):
    provider: Text
    reference: Text
    filed_at: AwareDatetime | None = None
    filing_precision: Literal["timestamp", "date"] = "timestamp"
    retrieved_at: AwareDatetime
    verified: bool = False
    llm_shareable: bool = False

    @field_validator("filed_at", "retrieved_at", mode="before")
    @classmethod
    def explicit_timestamps(cls, value):
        if value is not None and not isinstance(value, (str, datetime)):
            raise ValueError("Use an ISO 8601 timestamp with an offset")
        return value

    @model_validator(mode="after")
    def chronology(self):
        if self.filed_at and self.filed_at > self.retrieved_at:
            raise ValueError("Filing follows retrieval")
        if self.filing_precision == "date" and (
            self.filed_at is None or self.filed_at.astimezone(IST).time() != time.max
        ):
            raise ValueError("Date-only publications use the end of their India publication day")
        return self

    def known(self, as_of: datetime) -> bool:
        return self.verified and self.filed_at is not None and self.filed_at <= as_of


class Period(Input):
    start: date
    end: date
    fiscal_year: Annotated[int, Field(ge=1900, le=2200)]
    quarter: Annotated[int, Field(ge=1, le=4)] | None = None

    @model_validator(mode="after")
    def chronology(self):
        duration = (self.end - self.start).days + 1
        if not 1 <= duration <= (180 if self.quarter else 550):
            raise ValueError("Invalid quarterly or annual reporting duration")
        return self

    @property
    def comparable_duration(self) -> bool:
        minimum, maximum = (70, 110) if self.quarter else (350, 380)
        return minimum <= (self.end - self.start).days + 1 <= maximum


class Income(Input):
    revenue: Amount | None = None
    gross_profit: Amount | None = None
    operating_profit: Amount | None = None
    ebitda: Amount | None = None
    net_income: Amount | None = None
    interest: Nonnegative | None = None
    cogs: Nonnegative | None = None
    eps: Amount | None = None
    eps_basis: Text | None = None


class Balance(Input):
    assets: Nonnegative | None = None
    equity: Amount | None = None
    debt: Nonnegative | None = None
    cash: Nonnegative | None = None
    preferred_equity: Nonnegative | None = None
    minority_interest: Amount | None = None
    current_assets: Nonnegative | None = None
    current_liabilities: Nonnegative | None = None
    inventory: Nonnegative | None = None
    receivables: Nonnegative | None = None
    prepayments: Nonnegative | None = None


class CashFlow(Input):
    operating_cash_flow: Amount | None = None
    capex: Nonnegative | None = None
    basis: Literal["period", "ytd"] = "period"
    comparability_basis: Text | None = None


class Statement(Input):
    period: Period
    source: Provenance
    scope: Scope
    currency: Literal["INR"] = "INR"
    units: Literal["inr", "thousands", "lakhs", "crores", "millions"]
    audit: Literal["audited", "unaudited", "unknown"] = "unknown"
    restated: bool = False
    income: Income | None = None
    balance: Balance | None = None
    cash_flow: CashFlow | None = None

    @model_validator(mode="after")
    def report(self):
        if all(item is None for item in (self.income, self.balance, self.cash_flow)):
            raise ValueError("At least one statement section is required")
        if self.source.filed_at and self.source.filed_at.astimezone(IST).date() < self.period.end:
            raise ValueError("Filing precedes period end")
        return self

    def normalized(self, section: str, field: str) -> Decimal | None:
        value = getattr(getattr(self, section), field, None)
        if value is None or field == "eps":
            return value
        return value * UNITS[self.units]


class DatedDisclosure(Input):
    effective_date: date
    source: Provenance


class Shares(DatedDisclosure):
    outstanding: Positive


class Dividend(DatedDisclosure):
    inr_per_share: Nonnegative


class CorporateAction(DatedDisclosure):
    kind: Literal["split", "bonus", "cash_dividend", "other"]
    new_to_old_shares: Positive | None = None

    @model_validator(mode="after")
    def split_ratio(self):
        if (self.kind in {"split", "bonus"}) != (self.new_to_old_shares is not None):
            raise ValueError("Only splits and bonuses require new-to-old share ratios")
        return self


class Coverage(Input):
    start: date
    end: date
    source: Provenance

    @model_validator(mode="after")
    def date_order(self):
        if self.start > self.end:
            raise ValueError("Coverage end precedes start")
        return self


Fraction = Annotated[Amount, Field(ge=0, le=1)]


class Shareholding(DatedDisclosure):
    promoter: Fraction | None = None
    foreign_institutional: Fraction | None = None
    domestic_institutional: Fraction | None = None
    public: Fraction | None = None


class SectorDisclosure(Input):
    period: Period
    source: Provenance
    scope: Scope
    sector: Literal["bank", "nbfc", "insurance"]
    net_interest_margin: Amount | None = None
    gross_npa_ratio: Fraction | None = None
    net_npa_ratio: Fraction | None = None
    casa_ratio: Fraction | None = None
    capital_adequacy: Nonnegative | None = None
    credit_growth: Amount | None = None
    deposit_growth: Amount | None = None
    aum_growth: Amount | None = None
    funding_cost: Nonnegative | None = None
    solvency_ratio: Nonnegative | None = None
    premium_growth: Amount | None = None
    vnb_margin: Amount | None = None

    @model_validator(mode="after")
    def filing_date(self):
        if self.source.filed_at and self.source.filed_at.astimezone(IST).date() < self.period.end:
            raise ValueError("Filing precedes period end")
        return self


class PriceBar(Input):
    timestamp: AwareDatetime
    open: Positive
    high: Positive
    low: Positive
    close: Positive
    volume: Nonnegative | None = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def explicit_timestamp(cls, value):
        return Provenance.explicit_timestamps(value)

    @model_validator(mode="after")
    def ohlc(self):
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Inconsistent OHLC")
        return self


class PriceHistory(Input):
    instrument_key: InstrumentKey
    interval: Annotated[str, Field(pattern=r"^(?:[1-9][0-9]{0,2}[mh]|1d|1w|1mo)$")]
    adjustment: Adjustment
    includes_split_adjustment: bool | None = None
    source: Provenance
    calendar: Coverage | None = None
    sessions: Annotated[tuple[date, ...], Field(max_length=5000)] = ()
    bars: Annotated[tuple[PriceBar, ...], Field(max_length=20_000)]

    @model_validator(mode="after")
    def ordering(self):
        try:
            CandleInterval.parse(self.interval)
        except MarketDataError:
            raise ValueError("Unsupported candle interval") from None
        if self.includes_split_adjustment is not None and self.adjustment != "dividend_adjusted":
            raise ValueError("Explicit split basis is only needed for dividend-adjusted prices")
        if any(a.timestamp >= b.timestamp for a, b in zip(self.bars, self.bars[1:])):
            raise ValueError("Bars must be sorted with distinct timestamps")
        if self.calendar is None and self.sessions:
            raise ValueError("Sessions require calendar coverage")
        if self.calendar and (
            self.sessions != tuple(sorted(set(self.sessions)))
            or any(not self.calendar.start <= day <= self.calendar.end for day in self.sessions)
        ):
            raise ValueError("Invalid trading sessions")
        if self.bars and self.bars[-1].timestamp > self.source.retrieved_at:
            raise ValueError("Bar timestamp follows retrieval")
        return self


class BenchmarkHistory(PriceHistory):
    schema_version: Literal["1"]


class Rate(DatedDisclosure):
    annual_rate: Annotated[Amount, Field(gt=-1, le=1)]


class FinancialBundle(Input):
    schema_version: Literal["1"]
    security_id: ISIN
    statement_versions_complete: bool = False
    statements: Annotated[tuple[Statement, ...], Field(max_length=1000)] = ()
    shares: Annotated[tuple[Shares, ...], Field(max_length=2000)] = ()
    dividends: Annotated[tuple[Dividend, ...], Field(max_length=2000)] = ()
    dividend_coverage: Coverage | None = None
    actions: Annotated[tuple[CorporateAction, ...], Field(max_length=2000)] = ()
    action_coverage: Coverage | None = None
    shareholdings: Annotated[tuple[Shareholding, ...], Field(max_length=2000)] = ()
    sector_disclosures: Annotated[tuple[SectorDisclosure, ...], Field(max_length=2000)] = ()
    price_histories: Annotated[tuple[PriceHistory, ...], Field(max_length=20)] = ()
    risk_free_rates: Annotated[tuple[Rate, ...], Field(max_length=2000)] = ()

    @model_validator(mode="after")
    def distinct_versions(self):
        keys = {
            "statements": lambda x: (x.period.start, x.period.end, x.scope, x.source.filed_at),
            "shares": lambda x: (x.effective_date, x.source.filed_at),
            "dividends": lambda x: (x.effective_date, x.source.reference, x.source.filed_at),
            "actions": lambda x: (x.effective_date, x.kind, x.source.filed_at),
            "shareholdings": lambda x: (x.effective_date, x.source.filed_at),
            "sector_disclosures": lambda x: (
                x.period.start,
                x.period.end,
                x.scope,
                x.sector,
                x.source.filed_at,
            ),
            "price_histories": lambda x: (x.instrument_key, x.interval),
            "risk_free_rates": lambda x: (x.effective_date, x.source.filed_at),
        }
        for field, key in keys.items():
            values = [key(row) for row in getattr(self, field)]
            if len(set(values)) != len(values):
                raise ValueError(f"Duplicate record version in {field}")
        for history in self.price_histories:
            if history.instrument_key.split("|", 1)[1] != self.security_id:
                raise ValueError("Stock price identity must match the bundle security")
        return self


class MetricDefinition(BaseModel):
    id: str
    name: str
    unit: str
    formula_id: str
    formula: str
    applicability: tuple[SectorType, ...]
    methodology_version: str = "1.0"


class Metric(BaseModel):
    id: str
    name: str
    value: FiniteFloat | None = None
    unit: str
    formula_id: str
    status: Status
    period: tuple[date, date] | None = None
    as_of: AwareDatetime
    inputs: tuple[str, ...] = ()
    provenance: tuple[Provenance, ...] = ()
    methodology_version: str = "1.0"
    warnings: tuple[str, ...] = ()


class PriceQuality(BaseModel):
    instrument_key: InstrumentKey
    interval: str
    adjustment: Adjustment = "unknown"
    provider_adjustment: Adjustment = "unknown"
    split_basis_verified: bool = False
    source: Provenance | None = None
    observations: int = 0
    period: tuple[date, date] | None = None
    excluded_incomplete: int = 0
    excluded_invalid: int = 0
    gaps: int = 0
    expected_sessions: int | None = None
    issues: tuple[str, ...] = ()


class FundamentalResult(BaseModel):
    instrument_key: InstrumentKey
    as_of: AwareDatetime
    scope: Scope
    status: Literal["available", "partial", "missing_fundamental_data"]
    metrics: list[Metric]
    filed_statements: int
    excluded_statements: int
    latest_filing: AwareDatetime | None = None
    latest_period_end: date | None = None
    versions_complete: bool = False
    statement_sections: tuple[str, ...] = ()
    shareholding: Shareholding | None = None
    corporate_actions: tuple[CorporateAction, ...] = ()
    warnings: tuple[str, ...] = ()


class TechnicalPoint(BaseModel):
    timestamp: AwareDatetime
    values: dict[str, FiniteFloat | None]


class TechnicalResult(BaseModel):
    as_of: AwareDatetime
    prices: PriceQuality
    latest: list[Metric]
    series: list[TechnicalPoint]


class ReturnPoint(BaseModel):
    start: date
    end: date
    simple: FiniteFloat
    logarithmic: FiniteFloat


class DrawdownPoint(BaseModel):
    date: date
    timestamp: AwareDatetime
    drawdown: FiniteFloat


class Alignment(BaseModel):
    benchmark: str
    benchmark_prices: PriceQuality | None = None
    stock_observations: int
    benchmark_observations: int
    matched_observations: int
    dropped_stock: int
    dropped_benchmark: int
    coverage_percentage: FiniteFloat
    period: tuple[date, date] | None = None


class RiskResult(BaseModel):
    as_of: AwareDatetime
    prices: PriceQuality
    metrics: list[Metric]
    alignment: Alignment
    returns: list[ReturnPoint]
    drawdowns: list[DrawdownPoint]
    peak: date | None = None
    trough: date | None = None
    peak_timestamp: AwareDatetime | None = None
    trough_timestamp: AwareDatetime | None = None
    annual_risk_free_rate: FiniteFloat | None = None
    risk_free_source: Provenance | None = None
    strict: bool
    warnings: tuple[str, ...] = ()


class Evidence(BaseModel):
    run_id: str
    event_id: str
    title: str | None = None
    references: tuple[str, ...] = ()
    observed_at: AwareDatetime | None = None
    excerpt: str | None = None
    direction: str | None = None
    mapping_type: str | None = None
    limitations: tuple[str, ...] = ()


class ProfileQuality(BaseModel):
    classification_available: bool
    verified_statement_versions: bool
    latest_reporting_period: date | None
    technical_warmup_unavailable: int
    benchmark_overlap_percentage: FiniteFloat
    missing_inputs: tuple[str, ...]
    warnings: tuple[str, ...]


class Profile(BaseModel):
    as_of: AwareDatetime
    status: Literal["available", "partial"]
    security_id: str
    name: str
    listings: tuple[Instrument, ...]
    master: MasterSource
    sector: str | None = None
    subsector: str | None = None
    sector_type: SectorType
    sector_provenance: tuple[str, ...] = ()
    quote: Quote | None = None
    market_capitalization: Metric
    fundamentals: FundamentalResult
    technicals: TechnicalResult
    risk: RiskResult
    news: list[Evidence]
    impact: list[Evidence]
    quality: ProfileQuality


class ProviderCapability(BaseModel):
    dataset: str
    source: str
    authentication: str
    usage: str
    coverage: str
    frequency: str
    point_in_time: str
    adjustment: str
    verification: str
    reference: str

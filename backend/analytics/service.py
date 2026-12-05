"""Compose local data, existing market sources and retained evidence."""

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from pydantic import TypeAdapter, ValidationError

from backend.analytics import fundamentals, risk, technical
from backend.analytics.prices import Prices, prepare
from backend.analytics.store import LocalStore
from backend.config import Settings
from backend.impact_engine.identity import EQUITY_TYPES, valid_isin
from backend.impact_engine.pipeline import ImpactEngine, ImpactError
from backend.market_data.base import IST, CandleInterval, InstrumentKey, MarketDataError, Quote
from backend.market_data.instruments import Catalog
from backend.market_data.service import MarketService
from backend.news_engine.pipeline import NewsEngine, NewsError
from backend.schemas.analytics import (
    Evidence,
    FinancialBundle,
    FundamentalResult,
    PriceBar,
    PriceHistory,
    PriceQuality,
    Profile,
    ProfileQuality,
    Provenance,
    RiskResult,
    Scope,
    SectorType,
    TechnicalResult,
)
from backend.schemas.impact import SectorClassification, Security

KEY = TypeAdapter(InstrumentKey)
SECTORS: dict[str, SectorType] = {
    "banking": "bank",
    "nbfc": "nbfc",
    "insurance": "insurance",
    "financial_services": "unknown",
}


@dataclass(frozen=True)
class ResearchInput:
    catalog: Catalog
    security: Security
    classification: SectorClassification | None
    sector: SectorType
    bundle: FinancialBundle | None
    issues: tuple[str, ...]


class AnalyticsEngine:
    def __init__(
        self, market: MarketService, impact: ImpactEngine, news: NewsEngine, settings: Settings
    ):
        self.market, self.impact, self.news, self.settings = market, impact, news, settings
        self.store = LocalStore(settings.analytics_data_dir)

    async def identify(self, key: str, as_of: datetime) -> ResearchInput:
        if not key.split("|", 1)[0].endswith("_EQ"):
            raise MarketDataError("invalid_request")
        catalog = await self.market.master.get()
        item = catalog.by_key.get(key)
        if item is None:
            raise MarketDataError("instrument_not_found")
        if item.instrument_type not in EQUITY_TYPES[item.exchange]:
            raise MarketDataError("invalid_request")
        index, _ = await asyncio.to_thread(self.impact._index, catalog)
        issuer_id = item.isin if valid_isin(item.isin) else key
        security = index.securities.get(issuer_id)
        if security is None or security.identity_status == "conflicting_metadata":
            security = Security(
                security_id=key,
                name=item.name,
                isin=None,
                listings=(item,),
                preferred_instrument_key=key,
                identity_status=security.identity_status if security else "missing_isin",
            )
        snapshot, _ = await asyncio.to_thread(self.impact.store.read, datetime.now(IST), as_of)
        members = snapshot.match(index) if snapshot and not catalog.master.stale else {}
        classified = self.impact._sector(security, members, snapshot, as_of.date())
        if (
            classified
            and classified.effective_date is None
            and as_of.date() < datetime.now(IST).date()
        ):
            classified = None
        sector: SectorType = (
            SECTORS.get(
                classified.sector_id,
                "unknown" if classified.parent_sector_id == "financial_services" else "industrial",
            )
            if classified
            else "unknown"
        )
        bundle = None
        issues = []
        if security.isin:
            try:
                bundle = await asyncio.to_thread(self.store.load, security.isin)
            except (OSError, ValueError):
                issues.append("local_fundamental_data_invalid")
        else:
            issues.append("canonical_equity_identity_unverified")
        if catalog.master.stale:
            issues.append("instrument_master_stale")
        if catalog.master.downloaded_at > as_of:
            issues.append("catalog_identity_from_current_snapshot")
        return ResearchInput(catalog, security, classified, sector, bundle, tuple(issues))

    def dates(self, start: date, end: date, as_of: datetime) -> None:
        if (
            end < start
            or end > as_of.date()
            or (end - start).days >= self.settings.market_history_max_days
        ):
            raise MarketDataError("invalid_request")

    @staticmethod
    def empty(key: str, interval: str, reason: str) -> Prices:
        return Prices(
            (),
            PriceQuality(
                instrument_key=key,
                interval=interval,
                issues=(reason, "insufficient_price_history"),
            ),
        )

    async def prices(
        self,
        key: str,
        interval: str,
        start: date,
        end: date,
        as_of: datetime,
        bundle: FinancialBundle | None,
        *,
        historical: bool = False,
        benchmark: bool = False,
    ) -> Prices:
        parsed = CandleInterval.parse(interval, intraday=False)
        self.dates(start, end, as_of)
        local = (
            next(
                (
                    row
                    for row in bundle.price_histories
                    if row.instrument_key == key and row.interval == parsed.label
                ),
                None,
            )
            if bundle
            else None
        )
        if benchmark:
            try:
                local = await asyncio.to_thread(self.store.benchmark, key)
            except (OSError, ValueError):
                return self.empty(key, interval, "local_benchmark_data_invalid")
        if local is not None:
            if local.source.retrieved_at > as_of:
                return self.empty(key, interval, "price_snapshot_not_available_as_of")
            return await asyncio.to_thread(
                prepare,
                local,
                start,
                end,
                as_of,
                bundle,
                historical=historical,
            )
        if historical:
            return self.empty(key, interval, "no_point_in_time_price_snapshot")
        try:
            series = await self.market.candles(key, parsed.label, (start, end))
        except MarketDataError as error:
            if error.code == "invalid_request":
                raise
            return self.empty(key, interval, error.code)

        if len(series.candles) > 20_000:
            raise MarketDataError("invalid_request")

        def normalize():
            bars = []
            invalid = 0
            for bar in series.candles:
                if bar.timestamp > series.retrieved_at:
                    invalid += 1
                    continue
                try:
                    bars.append(
                        PriceBar(
                            timestamp=bar.timestamp,
                            open=Decimal(str(bar.open)),
                            high=Decimal(str(bar.high)),
                            low=Decimal(str(bar.low)),
                            close=Decimal(str(bar.close)),
                            volume=bar.volume,
                        )
                    )
                except ValidationError:
                    invalid += 1
            history = PriceHistory(
                instrument_key=key,
                interval=parsed.label,
                adjustment=series.adjustment,
                source=Provenance(
                    provider=series.source,
                    reference="Upstox historical candles",
                    retrieved_at=series.retrieved_at,
                    verified=True,
                ),
                bars=tuple(bars),
            )
            return prepare(history, start, end, as_of, bundle, invalid=invalid)

        return await asyncio.to_thread(normalize)

    async def quote(
        self, key: str, as_of: datetime, historical: bool
    ) -> tuple[Quote | None, str | None]:
        if historical:
            return None, "historical_quote_unavailable"
        try:
            quote = await self.market.quote(key)
        except MarketDataError as error:
            return None, error.code
        if quote.exchange_timestamp is None or quote.exchange_timestamp > as_of:
            return None, "quote_exchange_timestamp_unverified"
        return quote, None

    @staticmethod
    def valuation(
        data: ResearchInput,
        key: str,
        quote: Quote | None,
        as_of: datetime,
        historical: bool,
    ) -> fundamentals.InputValue:
        if (
            quote
            and quote.last_price
            and quote.currency == "INR"
            and not quote.stale_if_error
            and quote.freshness in {"fresh", "last_available_market_close"}
        ):
            day = quote.exchange_timestamp.astimezone(IST).date()
            return fundamentals.InputValue(
                Decimal(str(quote.last_price)),
                ("quote.last_price",),
                (
                    Provenance(
                        provider=quote.provider,
                        reference="exchange-timestamped quote",
                        filed_at=quote.exchange_timestamp,
                        retrieved_at=quote.retrieved_at,
                        verified=True,
                    ),
                ),
                (day, day),
            )
        history = (
            next(
                (
                    row
                    for row in data.bundle.price_histories
                    if row.instrument_key == key
                    and row.interval == "1d"
                    and row.adjustment == "raw"
                ),
                None,
            )
            if data.bundle
            else None
        )
        if not history or not history.source.verified or history.source.retrieved_at > as_of:
            return fundamentals.MISSING
        prices = prepare(
            history,
            as_of.date() - timedelta(days=7),
            as_of.date(),
            as_of,
            historical=historical,
        )
        if not prices.bars:
            return fundamentals.UNVERIFIED if historical else fundamentals.MISSING
        bar = prices.bars[-1]
        day = bar.timestamp.astimezone(IST).date()
        if data.bundle and any(
            day < action.effective_date <= as_of.date() and action.kind in {"split", "bonus"}
            for action in data.bundle.actions
        ):
            return fundamentals.UNVERIFIED
        return fundamentals.InputValue(
            bar.close,
            ("raw_daily_close",),
            prices.sources,
            (day, day),
        )

    async def fundamentals(
        self,
        key: str,
        as_of: datetime,
        scope: Scope,
        historical: bool,
    ) -> FundamentalResult:
        data = await self.identify(key, as_of)
        quote, issue = await self.quote(key, as_of, historical)

        def compute():
            price = self.valuation(data, key, quote, as_of, historical)
            result = fundamentals.calculate(key, data.bundle, scope, data.sector, as_of, price)
            result.warnings += (*data.issues, *((issue,) if issue else ()))
            return result

        return await asyncio.to_thread(compute)

    async def technicals(
        self,
        key: str,
        interval: str,
        start: date,
        end: date,
        as_of: datetime,
        *,
        roc: int,
        limit: int,
    ) -> TechnicalResult:
        inputs = await self.identify(key, as_of)
        prices = await self.prices(key, interval, start, end, as_of, inputs.bundle)
        return await asyncio.to_thread(technical.calculate, prices, as_of, roc=roc, limit=limit)

    def benchmark_key(self, catalog: Catalog, requested: str | None) -> tuple[str, bool]:
        query = requested or self.settings.analytics_default_benchmark
        if "|" in query:
            try:
                value = KEY.validate_python(query)
            except ValidationError:
                raise MarketDataError("invalid_request") from None
            if not value.split("|", 1)[0].endswith("_INDEX"):
                raise MarketDataError("invalid_request")
            return value, value in catalog.by_key
        normalized = "".join(query.upper().split())
        matches = [
            row.instrument_key
            for row in catalog.by_key.values()
            if row.segment.endswith("_INDEX")
            and normalized
            in {"".join(row.name.upper().split()), "".join(row.trading_symbol.upper().split())}
        ]
        if normalized == "NIFTY50":
            matches = [key for key in matches if key.startswith("NSE_INDEX|")]
        return (matches[0], True) if len(matches) == 1 else (query, False)

    async def compute_risk(
        self,
        prices: Prices,
        data: ResearchInput,
        benchmark: str | None,
        start: date,
        end: date,
        as_of: datetime,
        strict: bool,
        annualize: bool,
        rate: float | None,
        limit: int,
        historical: bool,
    ) -> RiskResult:
        benchmark_key, found = self.benchmark_key(data.catalog, benchmark)
        comparison = (
            await self.prices(
                benchmark_key, "1d", start, end, as_of, None, historical=historical, benchmark=True
            )
            if found
            else None
        )
        source = None
        if rate is not None:
            source = Provenance(
                provider="user",
                reference="Explicit annual risk-free assumption",
                retrieved_at=as_of,
            )
        elif data.bundle and risk.eligible(prices, strict):
            returns = risk.return_intervals(prices)
            if returns:
                first_session = datetime.combine(returns[0].start, datetime.min.time(), IST)
                official = fundamentals.latest_dated(data.bundle.risk_free_rates, first_session)
                if official:
                    rate, source = float(official.annual_rate), official.source
        return await asyncio.to_thread(
            risk.calculate,
            prices,
            comparison,
            benchmark_key,
            as_of,
            strict=strict,
            annualize=annualize,
            annual_rate=rate,
            rate_source=source,
            trading_days=self.settings.analytics_trading_days_per_year,
            min_risk=self.settings.analytics_min_risk_observations,
            min_beta=self.settings.analytics_min_beta_observations,
            min_var=self.settings.analytics_min_var_observations,
            limit=limit,
        )

    async def risk(
        self,
        key: str,
        benchmark: str | None,
        start: date,
        end: date,
        as_of: datetime,
        *,
        rate: float | None,
        strict: bool | None,
        annualize: bool,
        limit: int,
    ) -> RiskResult:
        data = await self.identify(key, as_of)
        self.benchmark_key(data.catalog, benchmark)
        prices = await self.prices(key, "1d", start, end, as_of, data.bundle)
        strict_mode = (
            self.settings.analytics_require_known_adjustment_for_strict_risk
            if strict is None
            else strict
        )
        return await self.compute_risk(
            prices,
            data,
            benchmark,
            start,
            end,
            as_of,
            strict_mode,
            annualize,
            rate,
            limit,
            False,
        )

    async def evidence(
        self,
        data: ResearchInput,
        as_of: datetime,
        news_id: UUID | None,
        impact_id: UUID | None,
    ) -> tuple[list[Evidence], list[Evidence], list[str]]:
        issues, related, mapped = [], [], []
        if news_id is not None:
            try:
                retained = await self.news.retained(news_id)
            except NewsError:
                issues.append("retained_news_run_unavailable")
            else:
                if retained.completed_at > as_of:
                    issues.append("retained_news_run_after_as_of")
                else:
                    _, resolver = await asyncio.to_thread(self.impact._index, data.catalog)
                    articles = {article.article_id: article for article in retained.evidence}
                    for event in retained.events:
                        references = []
                        matched = []
                        for article_id in event.article_ids:
                            article = articles.get(article_id)
                            if (
                                not article
                                or article.validation_status != "eligible"
                                or not article.published_at
                                or article.published_at > as_of
                                or not article.canonical_url
                            ):
                                continue
                            text = " ".join((article.title, article.excerpt or ""))
                            if any(
                                hit.mention.entity
                                and hit.mention.entity.security.security_id
                                == data.security.security_id
                                for hit in resolver.mentions(
                                    text,
                                    event.event_id,
                                    article_id,
                                    article.published_at.astimezone(IST).date(),
                                )
                            ):
                                references.append(str(article.canonical_url))
                                matched.append(article)
                        if references:
                            related.append(
                                Evidence(
                                    run_id=str(news_id),
                                    event_id=event.event_id,
                                    title=event.headline,
                                    references=tuple(dict.fromkeys(references)),
                                    observed_at=max(article.published_at for article in matched),
                                    excerpt=matched[0].title[:160],
                                )
                            )
        if impact_id is not None:
            try:
                retained_impact = await self.impact.retained(impact_id)
            except ImpactError:
                issues.append("retained_impact_run_unavailable")
            else:
                if retained_impact.completed_at > as_of:
                    issues.append("retained_impact_run_after_as_of")
                else:
                    for candidate in retained_impact.candidates:
                        if candidate.security.security_id != data.security.security_id:
                            continue
                        for entry in candidate.impacts:
                            evidence = entry.catalyst.evidence
                            mapped.append(
                                Evidence(
                                    run_id=str(impact_id),
                                    event_id=evidence.event_id,
                                    title=evidence.article_title,
                                    references=evidence.urls,
                                    observed_at=evidence.published_at,
                                    excerpt=evidence.excerpt[:160],
                                    direction=entry.direction,
                                    mapping_type=entry.mapping_type,
                                    limitations=entry.uncertainty,
                                )
                            )
        return related[:10], mapped[:10], issues

    async def profile(
        self,
        key: str,
        as_of: datetime,
        scope: Scope,
        historical: bool,
        news_id: UUID | None = None,
        impact_id: UUID | None = None,
    ) -> Profile:
        data = await self.identify(key, as_of)
        today = as_of.date()
        start = today - timedelta(days=min(540, self.settings.market_history_max_days - 1))
        risk_start = today - timedelta(
            days=min(
                self.settings.analytics_risk_lookback_days - 1,
                self.settings.market_history_max_days - 1,
            )
        )
        start = min(start, risk_start)
        quote_result, stock_prices = await asyncio.gather(
            self.quote(key, as_of, historical),
            self.prices(key, "1d", start, today, as_of, data.bundle, historical=historical),
        )
        quote, quote_issue = quote_result

        def summaries():
            valuation = self.valuation(data, key, quote, as_of, historical)
            fundamental = fundamentals.calculate(
                key, data.bundle, scope, data.sector, as_of, valuation
            )
            return fundamental, technical.calculate(stock_prices, as_of, limit=0)

        (fundamental, indicators), risk_result = await asyncio.gather(
            asyncio.to_thread(summaries),
            self.profile_risk(stock_prices, data, risk_start, today, as_of, historical),
        )
        related, mapped, evidence_issues = await self.evidence(
            data,
            as_of,
            news_id,
            impact_id,
        )
        issues = list(data.issues) + evidence_issues + list(fundamental.warnings)
        issues += list(stock_prices.quality.issues) + list(risk_result.warnings)
        if quote_issue:
            issues.append(quote_issue)
        if fundamental.latest_period_end and (today - fundamental.latest_period_end).days > 180:
            issues.append("latest_filing_period_older_than_180_days")
        missing = [
            name
            for name, absent in (
                ("quote", quote is None or quote.last_price is None),
                ("fundamentals", fundamental.status != "available"),
                ("technicals", not any(item.status == "available" for item in indicators.latest)),
                ("risk", not any(item.status == "available" for item in risk_result.metrics)),
                ("classification", data.classification is None),
                ("benchmark", not risk_result.alignment.matched_observations),
            )
            if absent
        ]
        cap = next(item for item in fundamental.metrics if item.id == "market_cap")
        classified = data.classification
        return Profile(
            as_of=as_of,
            status="partial" if missing or evidence_issues else "available",
            security_id=data.security.security_id,
            name=data.security.name,
            listings=data.security.listings,
            master=data.catalog.master,
            sector=(classified.parent_sector_id or classified.sector_id) if classified else None,
            subsector=classified.provider_label if classified else None,
            sector_type=data.sector,
            sector_provenance=((str(classified.source), classified.method) if classified else ()),
            quote=quote,
            market_capitalization=cap,
            fundamentals=fundamental,
            technicals=indicators,
            risk=risk_result,
            news=related,
            impact=mapped,
            quality=ProfileQuality(
                classification_available=classified is not None,
                verified_statement_versions=fundamental.versions_complete,
                latest_reporting_period=fundamental.latest_period_end,
                technical_warmup_unavailable=sum(
                    item.status == "insufficient_history" for item in indicators.latest
                ),
                benchmark_overlap_percentage=risk_result.alignment.coverage_percentage,
                missing_inputs=tuple(missing),
                warnings=tuple(dict.fromkeys(issues)),
            ),
        )

    async def profile_risk(
        self,
        prices: Prices,
        data: ResearchInput,
        start: date,
        end: date,
        as_of: datetime,
        historical: bool,
    ) -> RiskResult:
        # Use the exact risk window for return calculations and coverage.
        if prices.quality.period and prices.quality.period[0] < start:
            prices = await self.prices(
                prices.quality.instrument_key,
                "1d",
                start,
                end,
                as_of,
                data.bundle,
                historical=historical,
            )
        return await self.compute_risk(
            prices,
            data,
            None,
            start,
            end,
            as_of,
            self.settings.analytics_require_known_adjustment_for_strict_risk,
            False,
            None,
            0,
            historical,
        )

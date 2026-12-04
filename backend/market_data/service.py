"""Provider-neutral search, quotes, historical data and market status."""

import asyncio
from datetime import date, datetime

from backend.config import Settings
from backend.market_data.base import (
    IST,
    Candle,
    CandleInterval,
    CandleSeries,
    Exchange,
    IndexQuote,
    Instrument,
    InstrumentResult,
    MarketDataError,
    MarketDataProvider,
    MarketStatus,
    Quote,
    SearchResult,
)
from backend.market_data.cache import TTLCache
from backend.market_data.instruments import EXCHANGES, InstrumentMaster
from backend.market_data.sessions import Sessions, freshness

INDICES: tuple[tuple[str, Exchange, frozenset[str]], ...] = (
    ("NIFTY 50", "NSE", frozenset({"nifty 50"})),
    ("SENSEX", "BSE", frozenset({"sensex", "s&p bse sensex", "bse sensex"})),
    ("NIFTY BANK", "NSE", frozenset({"nifty bank", "bank nifty"})),
    ("INDIA VIX", "NSE", frozenset({"india vix"})),
    ("NIFTY 500", "NSE", frozenset({"nifty 500"})),
)
TRANSIENT_ERRORS = {"upstream_timeout", "upstream_unavailable", "rate_limit"}


class MarketService:
    def __init__(self, provider: MarketDataProvider, settings: Settings) -> None:
        self.provider = provider
        self.settings = settings
        self.master = InstrumentMaster(
            provider, settings.instrument_cache_dir, settings.instrument_refresh_seconds
        )
        self.sessions = Sessions(provider)
        self.quotes = TTLCache[str, Quote](512, settings.quote_cache_ttl_seconds)
        self.history = TTLCache[tuple[str, str, date, date | None], CandleSeries](
            32, settings.history_cache_ttl_seconds
        )
        self._quote_lock = asyncio.Lock()

    async def search(
        self,
        query: str,
        exchange: Exchange | None,
        limit: int,
    ) -> SearchResult:
        catalog = await self.master.get()
        ranked = catalog.rank(query, exchange)
        ambiguous = False
        if ranked and ranked[0][0] <= 1:
            try:
                catalog.resolve(query, exchange, ranked=ranked)
            except MarketDataError as error:
                ambiguous = error.code == "ambiguous_instrument"
        return SearchResult(
            master=catalog.master,
            matches=[item for _, item in ranked[:limit]],
            total=len(ranked),
            ambiguous=ambiguous,
        )

    async def instrument(
        self,
        key: str | None,
        query: str | None = None,
        exchange: Exchange | None = None,
    ) -> InstrumentResult:
        if (key is None) == (query is None) or (key is not None and exchange is not None):
            raise MarketDataError("invalid_request")
        catalog = await self.master.get()
        if key is not None:
            item = catalog.by_key.get(key)
            if item is None:
                raise MarketDataError("instrument_not_found")
        else:
            assert query is not None
            item = catalog.resolve(query, exchange)
        return InstrumentResult(master=catalog.master, instrument=item)

    async def market_status(self, exchange: Exchange | None) -> list[MarketStatus]:
        return list(
            await asyncio.gather(
                *(
                    self.sessions.status(item)
                    for item in (EXCHANGES if exchange is None else (exchange,))
                )
            )
        )

    async def quote(self, key: str) -> Quote:
        self.provider.require_auth()
        instrument = (await self.instrument(key)).instrument
        quotes = await self.get_quotes([instrument])
        if key not in quotes:
            raise MarketDataError("instrument_not_available")
        return quotes[key]

    async def get_quotes(self, instruments: list[Instrument]) -> dict[str, Quote]:
        self.provider.require_auth()
        results: dict[str, Quote] = {}
        async with self._quote_lock:
            missing = []
            for item in instruments:
                cached = self.quotes.get(item.instrument_key)
                if cached is None:
                    missing.append(item)
                else:
                    results[item.instrument_key] = cached.model_copy(update={"cached": True})
            size = self.settings.market_quote_batch_size
            for offset in range(0, len(missing), size):
                batch = missing[offset : offset + size]
                try:
                    fetched = await self.provider.get_quotes(batch)
                except MarketDataError as error:
                    if error.code not in TRANSIENT_ERRORS:
                        raise
                    fallback = {}
                    for item in batch:
                        stale = self.quotes.get(item.instrument_key, max_age=300)
                        if stale is None:
                            raise error from None
                        fallback[item.instrument_key] = stale.model_copy(
                            update={"cached": True, "stale_if_error": True}
                        )
                    results.update(fallback)
                else:
                    for key, quote in fetched.items():
                        self.quotes.put(key, quote)
                    results.update(fetched)

        as_of = datetime.now(IST)
        exchanges = {
            quote.exchange
            for quote in results.values()
            if quote.last_price is not None
            and quote.exchange_timestamp is not None
            and not quote.stale_if_error
        }
        contexts = await self.sessions.contexts(exchanges, as_of)
        for key, quote in results.items():
            status, close = contexts.get(quote.exchange, (None, None))
            state = freshness(quote, as_of, status, close, self.settings.quote_freshness_seconds)
            results[key] = quote.model_copy(update={"freshness": state})
        return results

    async def indices(self) -> list[IndexQuote]:
        try:
            self.provider.require_auth()
            catalog = await self.master.get()
        except MarketDataError as error:
            return [
                IndexQuote(
                    name=name, exchange=exchange, availability="unavailable", reason=error.code
                )
                for name, exchange, _ in INDICES
            ]

        indices = []
        resolved = []
        for name, exchange, aliases in INDICES:
            matches = [
                item
                for item in catalog.by_key.values()
                if item.segment == f"{exchange}_INDEX"
                and aliases.intersection(
                    (
                        " ".join(item.name.casefold().split()),
                        " ".join(item.trading_symbol.casefold().split()),
                    )
                )
            ]
            if len(matches) != 1:
                indices.append(
                    IndexQuote(
                        name=name,
                        exchange=exchange,
                        availability="unavailable",
                        reason="ambiguous_instrument" if matches else "instrument_not_found",
                    )
                )
            else:
                instrument = matches[0]
                resolved.append(instrument)
                indices.append(
                    IndexQuote(
                        name=name,
                        exchange=exchange,
                        availability="unavailable",
                        instrument_key=instrument.instrument_key,
                        reason="instrument_not_available",
                    )
                )
        try:
            quotes = await self.get_quotes(resolved) if resolved else {}
        except MarketDataError as error:
            for index in indices:
                if index.instrument_key is not None:
                    index.reason = error.code
            return indices
        for index in indices:
            quote = quotes.get(index.instrument_key or "")
            if quote is not None and quote.last_price is not None:
                index.availability, index.quote, index.reason = "available", quote, None
        return indices

    async def candles(
        self,
        key: str,
        interval: str,
        dates: tuple[date, date] | None,
    ) -> CandleSeries:
        now = datetime.now(IST)
        parsed = CandleInterval.parse(interval, intraday=dates is None)
        if dates is None:
            start, end = now.date(), None
            ranges = [None]
        else:
            start, end = dates
            if (
                end < start
                or end > now.date()
                or ((end - start).days + 1 > self.settings.market_history_max_days)
            ):
                raise MarketDataError("invalid_request")
            ranges = self.provider.history_ranges(
                parsed, start, end, self.settings.market_history_max_chunks
            )
        self.provider.require_auth()
        item = (await self.instrument(key)).instrument
        cache_key = (key, parsed.label, start, end)

        async def fetch() -> CandleSeries:
            unique: dict[datetime, Candle] = {}
            for date_range in ranges:
                candles = await self.provider.get_candles(item, parsed, date_range)
                for candle in candles:
                    day = candle.timestamp.date()
                    if start <= day <= (end or start):
                        existing = unique.setdefault(candle.timestamp, candle)
                        if existing != candle:
                            raise MarketDataError("invalid_upstream_response")
                        if len(unique) > self.settings.market_history_max_candles:
                            raise MarketDataError("invalid_request")
            return CandleSeries(
                instrument_key=key,
                interval=parsed.label,
                source=self.provider.name,
                candles=tuple(unique[time] for time in sorted(unique)),
                retrieved_at=datetime.now(IST),
            )

        result, cached = await self.history.load(
            cache_key, fetch, cache_if=lambda series: len(series.candles) <= 2000
        )
        return result.model_copy(update={"cached": True}) if cached else result

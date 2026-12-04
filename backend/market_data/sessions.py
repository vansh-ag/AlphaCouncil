"""Exchange calendars and conservative quote freshness."""

import asyncio
from datetime import date, datetime, timedelta

from backend.market_data.base import (
    IST,
    Exchange,
    Freshness,
    Holiday,
    MarketDataError,
    MarketDataProvider,
    MarketStatus,
    Quote,
    TradingWindow,
)
from backend.market_data.cache import TTLCache


class Sessions:
    def __init__(self, provider: MarketDataProvider) -> None:
        self.provider = provider
        self.statuses = TTLCache[Exchange, MarketStatus](2, 15)
        self.timings = TTLCache[date, dict[Exchange, tuple[TradingWindow, ...]]](32, 900)
        self.holidays = TTLCache[int, dict[date, Holiday]](1, 3600)

    async def status(self, exchange: Exchange) -> MarketStatus:
        try:
            status, _ = await self.statuses.load(
                exchange, lambda: self.provider.get_market_status(exchange)
            )
        except MarketDataError as error:
            return MarketStatus(
                exchange=exchange,
                state="unknown",
                available=False,
                reason=error.code,
                retrieved_at=datetime.now(IST),
                source=self.provider.name,
            )
        now = datetime.now(IST)
        if (
            status.state in {"open", "pre_open", "closing"}
            and status.updated_at is not None
            and status.updated_at.date() != now.date()
        ):
            return status.model_copy(
                update={"state": "unknown", "reason": "market_state_from_previous_day"}
            )
        return status

    async def _schedule(
        self,
        exchange: Exchange,
        day: date,
        current_year: int,
    ) -> tuple[TradingWindow, ...] | None:
        # The holidays endpoint only covers the current year.
        holidays = None
        if day.year == current_year:
            try:
                holidays, _ = await self.holidays.load(current_year, self.provider.get_holidays)
            except MarketDataError:
                pass
        holiday = holidays.get(day) if holidays is not None else None
        if holiday is not None:
            if exchange in holiday.special:
                return holiday.special[exchange]
            if exchange in holiday.closed:
                return ()

        try:
            timings, _ = await self.timings.load(day, lambda: self.provider.get_market_timings(day))
        except MarketDataError:
            return None
        if exchange in timings:
            return timings[exchange]
        # A successful timings response and holiday lookup can rule out special weekend sessions.
        if day.weekday() >= 5 and holidays is not None:
            return ()
        return None

    async def last_close(
        self, exchange: Exchange, state: str, now: datetime
    ) -> TradingWindow | None:
        for days_ago in range(8):
            day = now.date() - timedelta(days=days_ago)
            schedule = await self._schedule(exchange, day, now.year)
            if schedule is None:
                return None
            if not days_ago and any(
                window.opens_at <= now < window.closes_at for window in schedule
            ):
                return None
            completed = [window for window in schedule if window.closes_at <= now]
            if completed:
                if not days_ago and state == "pre_open":
                    return None
                return max(completed, key=lambda window: window.closes_at)
        return None

    async def contexts(
        self,
        exchanges: set[Exchange],
        now: datetime,
    ) -> dict[Exchange, tuple[MarketStatus, TradingWindow | None]]:
        async def context(exchange: Exchange) -> tuple[MarketStatus, TradingWindow | None]:
            status = await self.status(exchange)
            close = (
                await self.last_close(exchange, status.state, now)
                if status.state in {"closed", "pre_open"}
                else None
            )
            return status, close

        return dict(
            zip(exchanges, await asyncio.gather(*(context(e) for e in exchanges)), strict=True)
        )


def freshness(
    quote: Quote,
    now: datetime,
    status: MarketStatus | None,
    close: TradingWindow | None,
    threshold_seconds: int,
) -> Freshness:
    if quote.last_price is None:
        return "unavailable"
    if quote.stale_if_error:
        return "stale"
    trade = quote.exchange_timestamp
    if trade is None or trade > now or status is None:
        return "unknown"
    threshold = timedelta(seconds=threshold_seconds)
    if status.state in {"open", "closing"}:
        if trade.date() != now.date() or now - trade > threshold:
            return "stale"
        return "fresh"
    if status.state in {"closed", "pre_open"} and close is not None:
        if max(close.opens_at, close.closes_at - threshold) <= trade <= close.closes_at:
            return "last_available_market_close"
        if trade < close.closes_at:
            return "stale"
    return "unknown"

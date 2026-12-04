from datetime import date, datetime, time, timedelta

import pytest

from backend.market_data.base import (
    IST,
    Holiday,
    MarketDataError,
    MarketStatus,
    Quote,
    TradingWindow,
)
from backend.market_data.sessions import Sessions, freshness


def stamp(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), IST)


FRIDAY = date(2026, 11, 27)
SATURDAY = date(2026, 11, 28)
MONDAY = date(2026, 11, 30)


def trading_window(day, start=9, end=15):
    return TradingWindow(opens_at=stamp(day, start, 15), closes_at=stamp(day, end, 30))


def status(state, now):
    return MarketStatus(
        exchange="NSE", state=state, available=True, retrieved_at=now, source="test"
    )


def quote(when, price=101, **flags):
    return Quote(
        instrument_key="NSE_EQ|INZ000000001",
        trading_symbol="TEST",
        exchange="NSE",
        last_price=price,
        exchange_timestamp=when,
        retrieved_at=stamp(FRIDAY, 15, 30),
        provider="test",
        currency="INR",
        **flags,
    )


class Calendar:
    name = "test"

    def __init__(self, holidays, timings):
        self.holidays = holidays
        self.timings = timings

    async def get_holidays(self):
        return self.holidays

    async def get_market_timings(self, day):
        if day not in self.timings:
            raise MarketDataError("upstream_unavailable")
        return self.timings[day]


def test_open_freshness_uses_trade_time_and_marks_gaps():
    now = stamp(FRIDAY, 11)
    assert (
        freshness(quote(now - timedelta(seconds=60)), now, status("open", now), None, 120)
        == "fresh"
    )
    assert (
        freshness(quote(now - timedelta(minutes=3)), now, status("open", now), None, 120) == "stale"
    )
    assert (
        freshness(quote(now + timedelta(seconds=1)), now, status("open", now), None, 120)
        == "unknown"
    )
    assert freshness(quote(None), now, status("open", now), None, 120) == "unknown"
    assert freshness(quote(now, None), now, status("open", now), None, 120) == "unavailable"
    assert (
        freshness(quote(now, stale_if_error=True), now, status("open", now), None, 120) == "stale"
    )


@pytest.mark.asyncio
async def test_weekend_and_holiday_preserve_verified_friday_last_close():
    friday = trading_window(FRIDAY)
    sunday = SATURDAY + timedelta(days=1)
    sessions = Sessions(
        Calendar(
            {MONDAY: Holiday(date=MONDAY, closed={"NSE"}, special={})},
            {FRIDAY: {"NSE": (friday,)}, SATURDAY: {}, sunday: {}},
        )
    )
    for day in (SATURDAY, MONDAY):
        now = stamp(day, 12)
        last = await sessions.last_close("NSE", "closed", now)
        assert last == friday
        assert (
            freshness(quote(stamp(FRIDAY, 15, 29)), now, status("closed", now), last, 120)
            == "last_available_market_close"
        )
        assert (
            freshness(quote(stamp(FRIDAY, 15, 20)), now, status("closed", now), last, 120)
            == "stale"
        )


@pytest.mark.asyncio
async def test_special_session_and_unknown_calendar():
    special = trading_window(SATURDAY, 10, 12)
    sessions = Sessions(
        Calendar(
            {SATURDAY: Holiday(date=SATURDAY, closed={"BSE"}, special={"NSE": (special,)})},
            {},
        )
    )
    assert await sessions.last_close("NSE", "closed", stamp(SATURDAY, 13)) == special
    assert await sessions.last_close("NSE", "closed", stamp(SATURDAY, 11)) is None
    assert await sessions.last_close("NSE", "closed", stamp(MONDAY, 11)) is None
    assert (
        freshness(
            quote(stamp(FRIDAY, 15, 29)),
            stamp(MONDAY, 11),
            status("closed", stamp(MONDAY, 11)),
            None,
            120,
        )
        == "unknown"
    )

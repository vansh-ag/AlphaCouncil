import gzip
import json
from datetime import date, datetime, timedelta

import httpx
import pytest
import pytest_asyncio

from backend.config import Settings
from backend.market_data.base import IST, CandleInterval, MarketDataError
from backend.market_data.instruments import parse_instruments
from backend.providers.upstox import Upstox, _retry_after


@pytest_asyncio.fixture
async def adapter(respx_mock):
    settings = Settings(
        _env_file=None, upstox_analytics_token="offline-test-secret", market_max_retries=1
    )
    async with httpx.AsyncClient() as client:
        yield Upstox(client, settings)


@pytest.fixture
def equity(instrument_rows):
    return next(iter(parse_instruments("NSE", instrument_rows["NSE"]).values()))


@pytest.mark.asyncio
async def test_download_decompresses_official_format_without_sending_token(
    adapter, respx_mock, instrument_rows
):
    url = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
    route = respx_mock.get(url).respond(
        content=gzip.compress(json.dumps(instrument_rows["NSE"]).encode())
    )
    source, rows = await adapter.download_master("NSE")
    assert source == url
    assert rows == instrument_rows["NSE"]
    assert "authorization" not in route.calls.last.request.headers


@pytest.mark.asyncio
async def test_provider_uses_full_quote_and_distinguishes_timestamps(adapter, equity, respx_mock):
    route = respx_mock.get("https://api.upstox.com/v3/market-quote/quotes").respond(
        json={
            "status": "success",
            "data": {
                "NSE_EQ:TEST": {
                    "instrument_token": equity.instrument_key,
                    "last_price": 105.0,
                    "prev_close_price": 100.0,
                    "ohlc": {"open": 99, "high": 109, "low": 95, "close": 104},
                    "volume": 59,
                    "last_trade_time": "1764131400000",
                    "timestamp": "2025-11-26T12:41:00+05:30",
                }
            },
        }
    )
    quote = (await adapter.get_quotes([equity]))[equity.instrument_key]
    assert quote.last_price == 105
    assert (quote.price_change, quote.percent_change, quote.previous_close) == (5, 5, 100)
    assert quote.exchange_timestamp != quote.provider_timestamp
    assert quote.exchange_timestamp.tzinfo == IST
    assert quote.open == 99 and quote.volume == 59 and quote.currency == "INR"
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer offline-test-secret"
    assert request.url.params["instrument_key"] == equity.instrument_key


@pytest.mark.asyncio
async def test_missing_quote_fields_zero_denominator_and_empty_response(
    adapter, equity, respx_mock
):
    route = respx_mock.get("https://api.upstox.com/v3/market-quote/quotes").respond(
        json={
            "status": "success",
            "data": {
                "TEST": {
                    "instrument_token": equity.instrument_key,
                    "last_price": 105,
                    "prev_close_price": 0,
                }
            },
        }
    )
    quote = (await adapter.get_quotes([equity]))[equity.instrument_key]
    assert quote.previous_close == 0 and quote.percent_change is None
    assert all(value is None for value in (quote.volume, quote.open, quote.exchange_timestamp))
    route.respond(json={"status": "success", "data": {}})
    assert await adapter.get_quotes([equity]) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("last_price", [-1, "NaN", True])
async def test_invalid_quote_numbers_are_rejected(adapter, respx_mock, equity, last_price):
    respx_mock.get("https://api.upstox.com/v3/market-quote/quotes").respond(
        json={
            "status": "success",
            "data": {
                "TEST": {
                    "instrument_token": equity.instrument_key,
                    "last_price": last_price,
                }
            },
        }
    )
    with pytest.raises(MarketDataError, match="invalid response"):
        await adapter.get_quotes([equity])


@pytest.mark.asyncio
async def test_missing_credentials_make_no_requests(equity, respx_mock):
    async with httpx.AsyncClient() as client:
        provider = Upstox(client, Settings(_env_file=None))
        with pytest.raises(MarketDataError) as exc:
            await provider.get_quotes([equity])
    assert exc.value.code == "provider_not_configured"
    assert not respx_mock.calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "code", "attempts"),
    [
        (httpx.Response(401, text="offline-test-secret"), "provider_authentication_failed", 1),
        (httpx.Response(429, headers={"Retry-After": "60"}), "rate_limit", 1),
        (httpx.Response(503), "upstream_unavailable", 2),
        (httpx.ReadTimeout("offline-test-secret"), "upstream_timeout", 2),
        (httpx.Response(200, text="{"), "invalid_upstream_response", 1),
        (
            httpx.Response(200, json={"status": "success", "data": []}),
            "invalid_upstream_response",
            1,
        ),
    ],
)
async def test_sanitized_errors_and_bounded_retry(
    adapter, equity, respx_mock, caplog, response, code, attempts
):
    route = respx_mock.get("https://api.upstox.com/v3/market-quote/quotes")
    if isinstance(response, Exception):
        route.mock(side_effect=response)
    else:
        route.mock(side_effect=lambda _: response)
    with pytest.raises(MarketDataError) as exc:
        await adapter.get_quotes([equity])
    assert (exc.value.code, len(route.calls)) == (code, attempts)
    assert "offline-test-secret" not in str(exc.value) + caplog.text


@pytest.mark.asyncio
async def test_retry_after_short_delay_and_http_date(adapter, equity, respx_mock, monkeypatch):
    waits = []

    async def wait(seconds):
        waits.append(seconds)

    monkeypatch.setattr("backend.providers.upstox.asyncio.sleep", wait)
    route = respx_mock.get("https://api.upstox.com/v3/market-quote/quotes").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(200, json={"status": "success", "data": {}}),
        ]
    )
    assert await adapter.get_quotes([equity]) == {}
    assert waits == [2] and len(route.calls) == 2
    assert _retry_after("Mon, 01 Jan 2024 00:00:00 GMT") == 0
    assert _retry_after("malformed") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "row",
    [
        ["2025-01-02T00:00:00+05:30", 120, 100, 95, 96, 0, 0],
        ["2025-01-02T00:00:00+05:30", 97, 100, 95, 96, -1, 0],
        ["2025-01-02T00:00:00", 97, 100, 95, 96, 1, 0],
        ["2999-01-02T00:00:00+05:30", 97, 100, 95, 96, 0, 0],
    ],
)
async def test_invalid_candles_are_rejected(adapter, equity, respx_mock, row):
    respx_mock.get(
        f"https://api.upstox.com/v3/historical-candle/{equity.instrument_key.replace('|', '%7C')}"
        "/days/1/2025-01-02/2025-01-02"
    ).respond(json={"status": "success", "data": {"candles": [row]}})
    with pytest.raises(MarketDataError, match="invalid response"):
        await adapter.get_candles(
            equity, CandleInterval.parse("1d"), (date(2025, 1, 2), date(2025, 1, 2))
        )


@pytest.mark.asyncio
async def test_market_status_timings_and_holidays_contract(adapter, respx_mock):
    day = date(2025, 1, 2)
    window = {"exchange": "NSE", "start_time": 1735789500000, "end_time": 1735812000000}
    respx_mock.get("https://api.upstox.com/v2/market/status/NSE").respond(
        json={
            "status": "success",
            "data": {
                "status": "PRE_OPEN_START",
                "exchange": "NSE",
                "last_updated": window["start_time"],
            },
        }
    )
    respx_mock.get(f"https://api.upstox.com/v2/market/timings/{day}").respond(
        json={"status": "success", "data": [window]}
    )
    respx_mock.get("https://api.upstox.com/v2/market/holidays").respond(
        json={
            "status": "success",
            "data": [
                {
                    "date": str(day),
                    "holiday_type": "SPECIAL_TIMING",
                    "open_exchanges": [window],
                    "closed_exchanges": ["BSE"],
                }
            ],
        }
    )
    assert (await adapter.get_market_status("NSE")).state == "pre_open"
    times = await adapter.get_market_timings(day)
    assert times["NSE"][0].opens_at.date() == day
    assert (await adapter.get_holidays())[day].special == times


def test_chunk_limits_are_conservative_and_inclusive():
    start, end = date(2025, 1, 1), date(2025, 2, 1)
    ranges = Upstox.history_ranges(CandleInterval.parse("1m"), start, end, 2)
    assert ranges == [(start, date(2025, 1, 28)), (date(2025, 1, 29), end)]
    with pytest.raises(MarketDataError):
        Upstox.history_ranges(CandleInterval.parse("1m"), start, end, 1)
    assert Upstox.history_ranges(CandleInterval.parse("1mo"), start, end, 1) == [(start, end)]


@pytest.mark.asyncio
async def test_intraday_normalizes_with_market_timezone(adapter, equity, respx_mock):
    timestamp = (datetime.now(IST) - timedelta(minutes=1)).isoformat()
    key = equity.instrument_key.replace("|", "%7C")
    respx_mock.get(f"https://api.upstox.com/v3/historical-candle/intraday/{key}/minutes/1").respond(
        json={"status": "success", "data": {"candles": [[timestamp, 10, 11, 9, 10, None]]}}
    )
    candles = await adapter.get_candles(equity, CandleInterval.parse("1m", intraday=True), None)
    assert candles[0].timestamp.tzinfo == IST
    assert candles[0].volume is None and candles[0].open_interest is None

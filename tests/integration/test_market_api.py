import asyncio
from datetime import datetime

import httpx
import pytest
import pytest_asyncio

from backend.config import Settings
from backend.market_data.base import IST

pytestmark = pytest.mark.asyncio
ASSETS = "https://assets.upstox.com/market-quote/instruments/exchange"
QUOTES = "https://api.upstox.com/v3/market-quote/quotes"
RELIANCE = "NSE_EQ|INZ000000001"
BASE = "/api/v1"


@pytest_asyncio.fixture
async def api(tmp_path, respx_mock, instrument_rows):
    from backend.main import create_app

    for exchange, rows in instrument_rows.items():
        respx_mock.get(f"{ASSETS}/{exchange}.json.gz").respond(json=rows)
    settings = Settings(
        _env_file=None,
        instrument_cache_dir=tmp_path,
        upstox_analytics_token="fixture-auth-token",
        market_max_retries=0,
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        yield client


async def test_search_and_exact_resolution_handle_both_listings(api):
    response = await api.get(f"{BASE}/stocks/search", params={"q": "reLIance", "limit": 2})
    assert response.status_code == 200
    result = response.json()
    assert result["ambiguous"] and result["total"] == 2
    assert [row["exchange"] for row in result["matches"]] == ["NSE", "BSE"]
    assert len(result["master"]["sources"]) == 2
    conflict = await api.get(f"{BASE}/stocks/instrument", params={"q": "reliance"})
    assert (
        conflict.status_code == 409 and conflict.json()["error"]["code"] == "ambiguous_instrument"
    )
    listing = await api.get(
        f"{BASE}/stocks/instrument", params={"q": "reliance-b", "exchange": "BSE"}
    )
    assert listing.json()["instrument"]["isin"] == "INZ000000001"
    exact = await api.get(f"{BASE}/stocks/instrument", params={"instrument_key": RELIANCE})
    assert exact.json()["instrument"]["instrument_key"] == RELIANCE
    missing = await api.get(f"{BASE}/stocks/instrument", params={"q": "missing"})
    assert missing.status_code == 404


async def test_quote_cache_suppresses_duplicates_and_labels_expired_fallback(
    api, respx_mock, monkeypatch
):
    clock = [100.0]
    monkeypatch.setattr("backend.market_data.cache.monotonic", lambda: clock[0])
    route = respx_mock.get(QUOTES).respond(
        json={
            "status": "success",
            "data": {
                "NSE_EQ:FIXTURE": {
                    "instrument_token": RELIANCE,
                    "last_price": 105,
                    "prev_close_price": 100,
                }
            },
        }
    )
    path, params = f"{BASE}/stocks/quote", {"instrument_key": RELIANCE}
    responses = await asyncio.gather(api.get(path, params=params), api.get(path, params=params))
    assert len(route.calls) == 1
    assert sorted(response.json()["cached"] for response in responses) == [False, True]
    assert responses[0].json()["freshness"] == "unknown"
    assert responses[0].json()["percent_change"] == 5

    clock[0] += 11
    route.respond(503, text="fixture-auth-token")
    fallback = await api.get(path, params=params)
    assert fallback.status_code == 200
    assert fallback.json()["cached"] and fallback.json()["stale_if_error"]
    assert fallback.json()["freshness"] == "stale"

    route.respond(401, text="fixture-auth-token")
    denied = await api.get(path, params=params)
    assert denied.status_code == 502
    assert denied.json()["error"]["code"] == "provider_authentication_failed"
    assert "fixture-auth-token" not in denied.text


async def test_history_deduplicates_sorts_and_caches_by_query(api, respx_mock):
    root = "https://api.upstox.com/v3/historical-candle/NSE_EQ%7CINZ000000001/minutes/1"
    early = ["2025-01-02T10:00:00+05:30", 97, 100, 95, 96, None, 0]
    later = ["2025-01-03T10:00:00+05:30", 97, 100, 95, 96, 0, 0]
    first = respx_mock.get(f"{root}/2025-01-28/2025-01-01").respond(
        json={"status": "success", "data": {"candles": [later, early, early]}}
    )
    second = respx_mock.get(f"{root}/2025-02-01/2025-01-29").respond(
        json={"status": "success", "data": {"candles": []}}
    )
    query = {
        "instrument_key": RELIANCE,
        "interval": "1m",
        "start_date": "2025-01-01",
        "end_date": "2025-02-01",
    }
    response = await api.get(f"{BASE}/stocks/history", params=query)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["adjustment"] == "unknown"
    assert [row["timestamp"] for row in payload["candles"]] == [early[0], later[0]]
    assert [row["volume"] for row in payload["candles"]] == [None, 0]
    assert payload["cached"] is False
    assert (await api.get(f"{BASE}/stocks/history", params=query)).json()["cached"] is True
    assert len(first.calls) == len(second.calls) == 1
    second_only = await api.get(
        f"{BASE}/stocks/history", params={**query, "start_date": "2025-01-29"}
    )
    assert second_only.json()["candles"] == []
    assert len(second.calls) == 2


async def test_index_batch_and_market_status_report_partial_availability(api, respx_mock):
    index = "NSE_INDEX|Fixture 50"
    quote = respx_mock.get(QUOTES).respond(
        json={
            "status": "success",
            "data": {"NSE_INDEX:FIXTURE": {"instrument_token": index, "last_price": 10}},
        }
    )
    response = await api.get(f"{BASE}/market/indices")
    assert response.status_code == 200 and len(response.json()) == 5
    rows = {row["name"]: row for row in response.json()}
    assert rows["NIFTY 50"]["availability"] == "available"
    assert rows["NIFTY 50"]["quote"]["currency"] is None
    assert rows["SENSEX"]["reason"] == "instrument_not_available"
    assert rows["NIFTY 500"]["reason"] == "instrument_not_found"
    assert set(quote.calls.last.request.url.params["instrument_key"].split(",")) == {
        index,
        "BSE_INDEX|Fixture Sensex",
    }

    now = datetime.now(IST)
    respx_mock.get("https://api.upstox.com/v2/market/status/NSE").respond(
        json={
            "status": "success",
            "data": {
                "exchange": "NSE",
                "status": "NORMAL_CLOSE",
                "last_updated": int(now.timestamp() * 1000),
            },
        }
    )
    respx_mock.get("https://api.upstox.com/v2/market/status/BSE").respond(503)
    states = (await api.get(f"{BASE}/market/status")).json()
    assert states[0]["state"] == "closed" and states[0]["available"]
    assert states[1]["state"] == "unknown" and not states[1]["available"]
    assert states[1]["reason"] == "upstream_unavailable"


async def test_route_validation_is_consistent_and_redacts_inputs(api):
    queries = [
        ("/stocks/quote", {"instrument_key": "fixture-auth-token"}),
        ("/stocks/search", {"q": " ", "limit": 0}),
        ("/stocks/instrument", {"q": "RELIANCE", "instrument_key": RELIANCE}),
        ("/stocks/intraday", {"instrument_key": RELIANCE, "interval": "1w"}),
        (
            "/stocks/history",
            {
                "instrument_key": RELIANCE,
                "interval": "10d",
                "start_date": "2025-01-02",
                "end_date": "2025-01-01",
            },
        ),
        (
            "/stocks/history",
            {
                "instrument_key": RELIANCE,
                "interval": "1d",
                "start_date": "2025-01-02",
                "end_date": "2025-01-01",
            },
        ),
    ]
    for path, params in queries:
        response = await api.get(BASE + path, params=params)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "invalid_request"
        assert "fixture-auth-token" not in response.text


async def test_no_credentials_keep_app_and_market_availability_running(tmp_path, respx_mock):
    from backend.main import create_app

    app = create_app(Settings(_env_file=None, instrument_cache_dir=tmp_path))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        assert (await client.get("/")).status_code == 200
        response = await client.get(f"{BASE}/stocks/quote", params={"instrument_key": RELIANCE})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "provider_not_configured"
        for route in ("/market/status", "/market/indices"):
            result = await client.get(BASE + route)
            assert result.status_code == 200
            assert all(row["reason"] == "provider_not_configured" for row in result.json())
    assert not respx_mock.calls

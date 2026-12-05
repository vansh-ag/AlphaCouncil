"""Offline API and local-import integration with the preceding phases."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from backend.config import Settings
from backend.main import create_app
from backend.market_data.base import IST, Instrument, Quote
from backend.market_data.instruments import Catalog
from backend.schemas.analytics import (
    BenchmarkHistory,
    FinancialBundle,
    PriceBar,
    PriceHistory,
    Provenance,
)

AS_OF = datetime(2026, 12, 3, 1, tzinfo=IST)
KEY = "NSE_EQ|INE002Z01015"
INDEX = "NSE_INDEX|Nifty 50"
ROOT = "/api/v1"
FIXTURE = Path(__file__).parents[1] / "fixtures" / "financials" / "sample.json"


@pytest.fixture
def analytics_now(request):
    return getattr(request, "param", AS_OF)


@pytest_asyncio.fixture
async def analytics_api(tmp_path, impact_catalog, monkeypatch, analytics_now):
    def reject_network(request):
        raise AssertionError(f"Unexpected network request to {request.url.host}")

    class FixtureDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return analytics_now.astimezone(tz) if tz else analytics_now.replace(tzinfo=None)

    monkeypatch.setattr("backend.api.analytics.datetime", FixtureDateTime)
    monkeypatch.setattr("backend.analytics.service.datetime", FixtureDateTime)
    monkeypatch.setattr("backend.market_data.service.datetime", FixtureDateTime)
    monkeypatch.setattr(
        "backend.main.news_client",
        lambda _: httpx.AsyncClient(transport=httpx.MockTransport(reject_network)),
    )

    app = create_app(
        Settings(
            _env_file=None,
            analytics_data_dir=tmp_path,
            impact_universe_cache_dir=tmp_path,
            instrument_cache_dir=tmp_path,
            analytics_min_beta_observations=2,
            analytics_min_risk_observations=2,
        )
    )
    index = Instrument(
        instrument_key=INDEX,
        trading_symbol="Nifty 50",
        name="NIFTY 50",
        exchange="NSE",
        segment="NSE_INDEX",
        instrument_type="INDEX",
    )
    catalog = Catalog(impact_catalog.master, {**impact_catalog.by_key, INDEX: index})

    async def get_master():
        return catalog

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://fixture",
        ) as client,
    ):
        app.state.market_service.provider.client = httpx.AsyncClient(
            transport=httpx.MockTransport(reject_network)
        )
        async with app.state.market_service.provider.client:
            monkeypatch.setattr(app.state.market_service.master, "get", get_master)
            monkeypatch.setattr(app.state.impact_engine, "clock", lambda: analytics_now)
            yield client, app


def prices(key, adjustment):
    source = Provenance(
        provider="Synthetic test fixture",
        reference="fixture:daily",
        retrieved_at=AS_OF,
        filed_at=AS_OF,
        verified=True,
    )
    days = [date(2025, 6, 1) + timedelta(days=i) for i in range(550)]
    bars = [
        PriceBar(
            timestamp=datetime.combine(day, time(9, 15), IST),
            open=price,
            high=price,
            low=price,
            close=price,
            volume=100,
        )
        for i, day in enumerate(day for day in days if day.weekday() < 5)
        for price in [Decimal(100) + i / Decimal(10) + Decimal(i % 5) / 2]
    ]
    return PriceHistory(
        instrument_key=key, interval="1d", adjustment=adjustment, source=source, bars=bars
    )


@pytest.mark.asyncio
async def test_partial_manual_profile_and_retained_runs(analytics_api, make_impact_news):
    client, app = analytics_api
    source = make_impact_news("TCS reports quarterly earnings", " Crude oil prices rise")
    app.state.news_engine.runs.put(source.run_id, source)
    empty = make_impact_news()
    app.state.news_engine.runs.put(empty.run_id, empty)
    mapping = (
        await client.post(f"{ROOT}/impact/run", json={"news_run_id": str(empty.run_id)})
    ).json()
    assert mapping["candidates"] == []
    response = await client.get(
        f"{ROOT}/stocks/profile",
        params={
            "instrument_key": KEY,
            "news_run_id": str(source.run_id),
            "impact_run_id": mapping["run_id"],
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "partial" and data["sector_type"] == "industrial"
    assert len(data["listings"]) == 2 and data["security_id"] == "INE002Z01015"
    assert data["quote"] is None and data["market_capitalization"]["value"] is None
    assert data["fundamentals"]["status"] == "missing_fundamental_data"
    assert "provider_not_configured" in data["quality"]["warnings"]
    assert data["news"][0]["event_id"] == "event-0" and not data["impact"]
    assert data["technicals"]["series"] == data["risk"]["returns"] == []
    assert "benchmark_unavailable" in data["risk"]["warnings"]
    assert app.state.impact_engine.latest_id is not None
    absent = await client.get(
        f"{ROOT}/stocks/profile", params={"instrument_key": KEY, "news_run_id": str(uuid4())}
    )
    assert "retained_news_run_unavailable" in absent.json()["quality"]["warnings"]


@pytest.mark.asyncio
async def test_imported_data_powers_all_analytics_routes(analytics_api, monkeypatch):
    client, app = analytics_api
    source = prices(KEY, "raw")
    stock_document = FinancialBundle.model_validate_json(FIXTURE.read_bytes()).model_dump(
        mode="json"
    )
    stock_document["security_id"] = KEY.split("|")[1]
    stock_document["price_histories"] = [source.model_dump(mode="json")]
    stock_document["action_coverage"] = {
        "start": "2025-06-01",
        "end": "2026-12-03",
        "source": source.source.model_dump(mode="json"),
    }
    stock_document["dividend_coverage"] = {
        **stock_document["action_coverage"],
        "start": "2025-12-01",
    }
    for year in (2021, 2023):
        annual = stock_document["statements"][0]
        stock_document["statements"].append(
            {
                **annual,
                "period": {
                    "start": f"{year - 1}-04-01",
                    "end": f"{year}-03-31",
                    "fiscal_year": year,
                },
            }
        )
    for year, annual in zip((2025, 2026), stock_document["statements"][:2]):
        stock_document["statements"].append(
            {
                **annual,
                "period": {
                    "start": f"{year}-01-01",
                    "end": f"{year}-03-31",
                    "fiscal_year": year,
                    "quarter": 4,
                },
            }
        )
    store = app.state.analytics_engine.store
    store.put(FinancialBundle.model_validate(stock_document).model_dump_json().encode())
    benchmark = BenchmarkHistory(schema_version="1", **prices(INDEX, "raw").model_dump())
    store.put_benchmark(benchmark.model_dump_json().encode())

    async def quote(_):
        return Quote(
            instrument_key=KEY,
            trading_symbol="TCS",
            exchange="NSE",
            last_price=180.0,
            currency="INR",
            provider="Synthetic test",
            exchange_timestamp=AS_OF - timedelta(hours=10),
            retrieved_at=AS_OF,
            freshness="last_available_market_close",
        )

    monkeypatch.setattr(app.state.market_service, "quote", quote)
    common = {"instrument_key": KEY}
    history = {**common, "start_date": "2025-06-02", "end_date": "2026-12-03", "limit": 3}
    for path, params in [
        ("stocks/fundamentals", common),
        ("stocks/technicals", {**history, "interval": "1d"}),
        ("stocks/risk", {**history, "annualize": True, "risk_free_rate": 0.05}),
        ("stocks/profile", common),
        ("analytics/metrics", {}),
        ("analytics/providers", {}),
    ]:
        response = await client.get(f"{ROOT}/{path}", params=params)
        assert response.status_code == 200, (path, response.text[:400])
        assert "NaN" not in response.text and "Infinity" not in response.text
        result = response.json()
        if path == "stocks/fundamentals":
            assert next(row for row in result["metrics"] if row["id"] == "pe")["value"] == 10
        elif path == "stocks/technicals":
            assert len(result["series"]) == 3
            assert next(row for row in result["latest"] if row["id"] == "sma_200")["value"]
        elif path == "stocks/risk":
            assert len(result["returns"]) == 3
            assert result["prices"]["adjustment"] == "split_adjusted"
            assert result["alignment"]["coverage_percentage"] == 100
            assert next(row for row in result["metrics"] if row["id"] == "beta")[
                "value"
            ] == pytest.approx(1)
        elif path == "stocks/profile":
            assert result["status"] == "available"
            assert result["quote"]["last_price"] == 180
            assert result["market_capitalization"]["value"] == 1.8e9
            assert result["news"] == result["impact"] == []
            assert result["technicals"]["series"] == result["risk"]["returns"] == []
            assert result["risk"]["alignment"]["matched_observations"] >= 200
        elif path == "analytics/metrics":
            assert len(result) >= 95
            assert any(row["id"] == "cvar_99" for row in result)
        else:
            assert any("Analytics Token missing" in row["authentication"] for row in result)
    original_paths = {
        path
        for path in app.openapi()["paths"]
        if not path.startswith(
            (
                "/api/v1/llm/",
                "/api/v1/research/",
                "/api/v1/council/",
                "/api/v1/jobs",
                "/api/v1/usage/",
            )
        )
    }
    assert len(original_paths) == 27


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "analytics_now",
    [AS_OF, AS_OF + timedelta(days=1), datetime(2027, 1, 1, 1, tzinfo=IST)],
    indirect=True,
    ids=["dec-03", "dec-04", "jan-01"],
)
async def test_analytics_validation_and_historical_abstention(
    analytics_api, analytics_now, make_impact_news
):
    client, app = analytics_api
    future = make_impact_news("TCS reports quarterly earnings").model_copy(
        update={"completed_at": analytics_now + timedelta(seconds=1)}
    )
    app.state.news_engine.runs.put(future.run_id, future)
    response = await client.get(
        f"{ROOT}/stocks/profile", params={"instrument_key": KEY, "news_run_id": str(future.run_id)}
    )
    assert response.status_code == 200
    current = response.json()
    assert datetime.fromisoformat(current["as_of"]) == analytics_now
    assert current["sector_type"] == "industrial" and current["status"] == "partial"
    assert current["news"] == []
    assert "retained_news_run_after_as_of" in current["quality"]["warnings"]
    assert (
        await client.get(f"{ROOT}/stocks/profile", params={"instrument_key": "NSE_EQ|unknown"})
    ).status_code == 404
    for path, params in (
        ("stocks/profile", {"as_of": "private-fixture-token"}),
        (
            "stocks/technicals",
            {"start_date": "2026-12-01", "end_date": "2026-11-01", "interval": "1d"},
        ),
        (
            "stocks/technicals",
            {"start_date": "2026-11-01", "end_date": "2026-12-01", "interval": "6h"},
        ),
        (
            "stocks/risk",
            {"start_date": "2026-11-01", "end_date": "2026-12-01", "risk_free_rate": "nan"},
        ),
        ("stocks/risk", {"start_date": "2026-11-01", "end_date": "2026-12-01", "benchmark": KEY}),
    ):
        response = await client.get(f"{ROOT}/{path}", params={"instrument_key": KEY, **params})
        assert response.status_code == 422, response.text
        assert "private-fixture-token" not in response.text
    response = await client.get(
        f"{ROOT}/stocks/profile",
        params={
            "instrument_key": KEY,
            "as_of": "2025-08-31T12:00:00+05:30",
        },
    )
    assert response.status_code == 200
    historical = response.json()
    assert historical["sector_type"] == "unknown" and historical["status"] == "partial"
    assert "no_point_in_time_price_snapshot" in historical["quality"]["warnings"]

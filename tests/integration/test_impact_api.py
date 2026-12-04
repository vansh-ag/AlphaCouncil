from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from backend.config import Settings
from backend.impact_engine.pipeline import ImpactEngine
from backend.impact_engine.universe import UniverseStore

PREFIX = "/api/v1/impact"
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def impact_api(tmp_path, monkeypatch, impact_catalog, impact_now):
    from backend.main import create_app

    class Master:
        async def get(self):
            return impact_catalog

    def no_network(request):
        raise AssertionError(f"Unexpected upstream request to {request.url.host}")

    monkeypatch.setattr(
        "backend.main.news_client",
        lambda _: httpx.AsyncClient(transport=httpx.MockTransport(no_network)),
    )
    settings = Settings(
        _env_file=None, impact_max_stocks_per_run=3, impact_run_cache_ttl_seconds=60
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://fixture",
        ) as client,
    ):
        app.state.impact_engine = ImpactEngine(
            Master(),
            settings,
            clock=lambda: impact_now,
            store=UniverseStore(tmp_path, 3600),
        )
        yield client, app.state.news_engine


async def test_impact_route_contract_and_read_only_lookup(impact_api, make_impact_news):
    client, news_engine = impact_api
    assert (await client.get("/api/v1/health")).status_code == 200
    assert (await client.get("/api/v1/news/categories")).status_code == 200
    assert (await client.get(f"{PREFIX}/latest")).status_code == 404
    metadata = (await client.get(f"{PREFIX}/universe")).json()
    assert metadata["verification"] == "unavailable" and metadata["membership_count"] is None
    sectors = (await client.get(f"{PREFIX}/sectors")).json()
    assert len(sectors["sectors"]) >= 20 and sectors["issuer_classifications"]
    rules = (await client.get(f"{PREFIX}/rules")).json()
    assert rules["version"].startswith("phase3-") and rules["rules"]

    source = make_impact_news("RIL wins a contract", "Crude oil prices rise")
    news_engine.runs.put(source.run_id, source)
    response = await client.post(f"{PREFIX}/run", json={"news_run_id": str(source.run_id)})
    assert response.status_code == 200, response.text
    output = response.json()
    assert output["news_run_id"] == str(source.run_id)
    assert output["status"] == "partial" and output["candidates"][0]["mapping_type"] == "DIRECT"
    assert output["diagnostics"]["ranked_candidates"] == 1
    assert (
        output["diagnostics"]["paid_api_calls"] == output["diagnostics"]["llm_inference_calls"] == 0
    )
    assert (await client.get(f"{PREFIX}/runs/{output['run_id']}")).json() == output
    assert (await client.get(f"{PREFIX}/latest")).json() == output


async def test_errors_and_expiry(impact_api, make_impact_news, monkeypatch):
    client, news_engine = impact_api
    invalid = await client.post(f"{PREFIX}/run", json={"news_run_id": "private-fixture-text"})
    assert invalid.status_code == 422 and "private-fixture-text" not in invalid.text
    absent = await client.post(f"{PREFIX}/run", json={"news_run_id": str(uuid4())})
    assert (
        absent.status_code == 404 and absent.json()["error"]["code"] == "source_news_run_not_found"
    )
    assert (await client.get(f"{PREFIX}/runs/invalid")).status_code == 422
    stamp = [10.0]
    monkeypatch.setattr("backend.market_data.cache.monotonic", lambda: stamp[0])
    source = make_impact_news()
    news_engine.runs.put(source.run_id, source)
    payload = {"news_run_id": str(source.run_id)}
    for bad in ({"max_stocks": 4}, {"max_stocks": "2"}, {"universe": "all"}, {"symbol": "extra"}):
        assert (await client.post(f"{PREFIX}/run", json={**payload, **bad})).status_code == 422
    empty = (await client.post(f"{PREFIX}/run", json=payload)).json()
    assert empty["status"] == "complete" and empty["candidates"] == []
    stamp[0] += 3601
    assert (await client.post(f"{PREFIX}/run", json=payload)).status_code == 404
    assert (await client.get(f"{PREFIX}/runs/{empty['run_id']}")).status_code == 404
    assert (await client.get(f"{PREFIX}/latest")).status_code == 404

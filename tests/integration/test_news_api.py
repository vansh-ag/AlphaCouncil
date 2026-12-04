import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from xml.sax.saxutils import escape

import httpx
import pytest
import pytest_asyncio

from backend.config import Settings
from backend.news_engine.pipeline import NewsEngine
from backend.schemas.news import NewsRequest

NOW = datetime(2026, 12, 2, 5, tzinfo=UTC)
FILES = Path(__file__).parents[1] / "fixtures" / "news"
API = "/api/v1/news"
EMPTY = b"<rss><channel/></rss>"


def rss(*items):
    rows = []
    for number, title, date in items:
        rows.append(
            "<item>"
            f"<title>{escape(title)}</title><link>https://www.livemint.com/test/{number}</link>"
            f"<pubDate>{date}</pubDate></item>"
        )
    return ("<rss><channel>" + "".join(rows) + "</channel></rss>").encode()


def xml_response(body=EMPTY, **headers):
    return httpx.Response(200, content=body, headers={"Content-Type": "text/xml", **headers})


@pytest.fixture(autouse=True)
def no_provider_wait(monkeypatch):
    from backend.news_engine.transport import PROVIDER_INTERVAL

    for provider in PROVIDER_INTERVAL:
        monkeypatch.setitem(PROVIDER_INTERVAL, provider, 0.0)


@pytest_asyncio.fixture
async def api(monkeypatch):
    from backend.main import create_app

    def fixture(request):
        if request.url.host == "news.google.com":
            return xml_response((FILES / "google.xml").read_bytes())
        if request.url.host == "www.livemint.com":
            return xml_response(
                (FILES / "publisher.xml").read_bytes(), **{"Cache-Control": "max-age=10"}
            )
        if request.url.host == "api.gdeltproject.org":
            return httpx.Response(
                200,
                content=(FILES / "gdelt.json").read_bytes(),
                headers={"Content-Type": "application/json"},
            )
        raise AssertionError("Unexpected network target")

    settings = Settings(
        _env_file=None,
        news_google_max_queries=1,
        news_feeds=("mint_markets",),
        news_gdelt_max_queries=1,
    )
    outbound = httpx.AsyncClient(transport=httpx.MockTransport(fixture), trust_env=False)
    monkeypatch.setattr("backend.main.news_client", lambda _: outbound)
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        app.state.news_engine.clock = lambda: NOW
        app.state.news_engine.collector.clock = lambda: NOW
        yield client, app.state.news_engine


@pytest.mark.asyncio
async def test_all_news_routes_and_existing_health(api):
    client, _ = api
    assert (await client.get("/")).status_code == 200
    assert (await client.get("/api/v1/health")).json() == {"status": "ok"}
    assert (await client.get("/api/v1/market/status")).status_code == 200
    assert len((await client.get(f"{API}/categories")).json()) == 13
    assert all(
        row["health"] == "not_tested" for row in (await client.get(f"{API}/providers")).json()
    )
    assert (await client.get(f"{API}/latest")).status_code == 404

    response = await client.post(f"{API}/run", json={"top_n": 5})
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "complete" and payload["started_at"].endswith("+05:30")
    assert len(payload["events"]) == 1
    assert payload["diagnostics"]["requests_attempted"] == 3
    assert payload["diagnostics"]["duplicates_removed"] == 1
    assert payload["diagnostics"]["corroborating_discoveries"] == 1
    assert payload["diagnostics"]["uncertain_timestamps"] == 2
    assert payload["diagnostics"]["irrelevant_articles"] == 1
    assert set(payload["events"][0]["discovery_providers"]) == {
        "google_rss",
        "publisher_rss",
        "gdelt",
    }
    assert (await client.get(f"{API}/runs/{payload['run_id']}")).json() == payload
    assert (await client.get(f"{API}/latest")).json() == payload
    assert all(
        row["health"] == "available" for row in (await client.get(f"{API}/providers")).json()
    )


@pytest.mark.asyncio
async def test_api_rejects_invalid_selection_and_expired_runs(api, monkeypatch):
    client, _ = api
    for bad in (
        {"top_n": 7},
        {"top_n": "5"},
        {"lookback_hours": 25},
        {"providers": ["tavily"]},
        {"providers": ["google_rss", "google_rss"]},
        {"feed_url": "https://169.254.169.254/smoke-secret"},
    ):
        result = await client.post(f"{API}/run", json=bad)
        assert result.status_code == 422 and result.json()["error"]["code"] == "invalid_request"
        assert "smoke-secret" not in result.text
    assert (await client.get(f"{API}/runs/invalid")).status_code == 422
    assert (await client.get(f"{API}/runs/{uuid4()}")).status_code == 404

    mono = [100.0]
    monkeypatch.setattr("backend.market_data.cache.monotonic", lambda: mono[0])
    stored = (await client.post(f"{API}/run", json={"providers": ["publisher_rss"]})).json()
    mono[0] += 3601
    assert (await client.get(f"{API}/runs/{stored['run_id']}")).status_code == 404
    assert (await client.get(f"{API}/latest")).status_code == 404


@pytest.mark.asyncio
async def test_exact_window_and_cached_revalidation(monkeypatch):
    count = 0
    rows = rss(
        (1, "Indian stock markets respond to new policy", "2026-12-01T05:00:00Z"),
        (2, "Indian stock markets adjust to late disclosures", "2026-12-01T04:59:59Z"),
        (3, "Indian equities open lower on borrowing data", "2026-12-02T05:00:01Z"),
        (4, "Indian equities respond to bond yields", "2026-12-02"),
        (5, "Indian equities open higher after investment", ""),
        (6, "Indian equities trade near a new level", "invalid timestamp"),
        (7, "", "2026-12-02T05:00:00Z"),
    )

    def fixture(_):
        nonlocal count
        count += 1
        return xml_response(rows)

    settings = Settings(_env_file=None, news_feeds=("mint_markets",))
    clock = [NOW]
    async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
        engine = NewsEngine(client, settings, clock=lambda: clock[0])
        request = NewsRequest(providers=("publisher_rss",))
        result = await engine.run(request)
        assert len(result.events) == 1
        assert result.events[0].earliest_published_at == NOW - timedelta(hours=24)
        assert result.diagnostics.outside_window == 2
        assert result.diagnostics.uncertain_timestamps == 3
        assert result.diagnostics.invalid_articles == 1

        clock[0] += timedelta(seconds=2)
        later = await engine.run(request)
        assert later.diagnostics.cache_hits == 1 and count == 1
        assert later.diagnostics.outside_window == 2
        assert later.events[0].earliest_published_at == NOW + timedelta(seconds=1)
        assert later.evidence[0].discoveries[0].cached


@pytest.mark.asyncio
async def test_top_counts_and_empty_success():
    rows = rss(
        *(
            (i, f"Indian stock markets update on topic {i}", "2026-12-02T04:00:00Z")
            for i in range(12)
        )
    )
    current = [rows]
    settings = Settings(_env_file=None, news_feeds=("mint_markets",))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: xml_response(current[0]))
    ) as client:
        engine = NewsEngine(client, settings, clock=lambda: NOW)
        for top in (5, 10):
            run = await engine.run(NewsRequest(top_n=top, providers=("publisher_rss",)))
            assert len(run.events) == top and run.diagnostics.unique_events == 12
        current[0] = EMPTY
        run = await engine.run(NewsRequest(providers=("publisher_rss",), force_refresh=True))
        assert run.status == "complete" and not run.events


@pytest.mark.asyncio
async def test_provider_failures_yield_partial_then_failed(monkeypatch):
    from backend.main import create_app

    current = {"google_success": True}

    def fixture(request):
        if request.url.host == "news.google.com" and current["google_success"]:
            return xml_response()
        return httpx.Response(403, text="upstream-secret-body")

    settings = Settings(
        _env_file=None,
        news_google_max_queries=1,
        news_feeds=("mint_markets",),
        news_gdelt_max_queries=1,
    )
    outbound = httpx.AsyncClient(transport=httpx.MockTransport(fixture))
    monkeypatch.setattr("backend.main.news_client", lambda _: outbound)
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        first = await client.post(f"{API}/run")
        assert first.status_code == 200
        assert first.json()["status"] == "partial" and first.json()["diagnostics"]["partial"]
        assert set(first.json()["diagnostics"]["providers_failed"]) == {"publisher_rss", "gdelt"}
        current["google_success"] = False
        denied = await client.post(f"{API}/run", json={"force_refresh": True})
        assert denied.status_code == 503
        assert denied.json()["status"] == "failed"
        assert denied.json()["error"]["code"] == "all_news_sources_failed"
        assert "upstream-secret-body" not in denied.text
        assert (await client.get(f"{API}/latest")).json()["status"] == "failed"


@pytest.mark.asyncio
async def test_run_deadline_cancels_slow_provider_and_retains_progress(monkeypatch):
    cancelled = asyncio.Event()

    async def fixture(request):
        if request.url.host == "news.google.com":
            return xml_response()
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.set()
        raise AssertionError("run did not cancel")

    settings = Settings(
        _env_file=None,
        news_feeds=("mint_markets",),
        news_google_max_queries=1,
        news_run_timeout_seconds=1,
        news_enable_gdelt=False,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
        engine = NewsEngine(client, settings, clock=lambda: NOW)
        result = await engine.run(NewsRequest())
        assert result.status == "partial" and cancelled.is_set()
        assert result.warnings == ("mint_markets: run_timeout",)
        assert engine.providers()[-1].health == "disabled"

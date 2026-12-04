import asyncio
import socket
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from backend.config import Settings
from backend.news_engine.pipeline import NewsEngine
from backend.news_engine.sources import GDELT, GOOGLE
from backend.news_engine.transport import (
    MAX_BODY,
    PROVIDER_INTERVAL,
    DiscoveryError,
    NewsHTTP,
    RequestBudget,
    checked_url,
    public_address,
)
from backend.schemas.news import NewsRequest, SourceDiagnostic

NOW = datetime(2026, 12, 2, 5, tzinfo=UTC)
PUBLISHER = (Path(__file__).parents[1] / "fixtures" / "news" / "publisher.xml").read_bytes()


@pytest.fixture(autouse=True)
def fast_limits(monkeypatch):
    for provider in PROVIDER_INTERVAL:
        monkeypatch.setitem(PROVIDER_INTERVAL, provider, 0)


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/rss/search",
        "https://169.254.169.254/rss/search",
        "https://news.google.com:444/rss/search",
        "https://news.google.com@evil.example/rss/search",
        "https://news.google.com.evil.example/rss/search",
        "http://news.google.com/rss/search",
    ],
)
def test_outbound_destination_is_restricted(url):
    with pytest.raises(DiscoveryError, match="unapproved_destination"):
        checked_url(url)


@pytest.mark.asyncio
async def test_dns_rejects_unsafe_addresses_including_mixed_answers(monkeypatch):
    loop = asyncio.get_running_loop()
    addresses = ["8.8.8.8", "192.168.1.1"]

    async def lookup(host, port, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, port))
            for ip in addresses
        ]

    monkeypatch.setattr(loop, "getaddrinfo", lookup)
    with pytest.raises(DiscoveryError, match="non_public_destination"):
        await public_address("news.google.com")
    addresses.pop()
    assert await public_address("news.google.com") == "8.8.8.8"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("responses", "allowed", "expected", "counts"),
    [
        ([302, 503, 200], 3, None, (3, 1, 1)),
        ([302, 503, 200], 2, "request_budget_exhausted", (2, 0, 1)),
        ([429, 200], 2, "rate_limited", (1, 0, 0)),
        (["timeout", "timeout"], 4, "upstream_timeout", (2, 1, 0)),
        (["unsafe"], 4, "unapproved_destination", (1, 0, 0)),
        (["oversized"], 4, "oversized_response", (1, 0, 0)),
    ],
)
async def test_request_limits_retries_and_redirects(responses, allowed, expected, counts):
    outcomes = iter(responses)

    def fixture(request):
        outcome = next(outcomes)
        if outcome == "timeout":
            raise httpx.ReadTimeout("secret remote text", request=request)
        if outcome == "unsafe":
            return httpx.Response(
                302, headers={"Location": "https://169.254.169.254/latest/meta-data/"}
            )
        if outcome == "oversized":
            return httpx.Response(200, content=b"x" * (MAX_BODY + 1))
        headers = (
            {"Location": GOOGLE}
            if outcome == 302
            else {"Retry-After": "60"}
            if outcome == 429
            else {}
        )
        return httpx.Response(outcome, headers=headers, content=b"ok")

    async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
        network = NewsHTTP(client, 3, 10)
        report = SourceDiagnostic(source_id="test", provider="google_rss")
        budget = RequestBudget(allowed, {"google_rss": 5})
        if expected:
            with pytest.raises(DiscoveryError) as exc:
                await network.fetch(GOOGLE, {}, budget, report)
            assert exc.value.code == expected
            assert "secret remote text" not in str(exc.value)
        else:
            assert (await network.fetch(GOOGLE, {}, budget, report)).body == b"ok"
        assert (report.requests, report.retries, report.redirects) == counts


@pytest.mark.asyncio
async def test_retry_after_within_budget_is_honored(monkeypatch):
    waits = []
    responses = iter(
        [httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, content=b"ok")]
    )

    async def wait(seconds):
        waits.append(seconds)

    monkeypatch.setattr("backend.news_engine.transport.asyncio.sleep", wait)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: next(responses))
    ) as client:
        network = NewsHTTP(client, 3, 10)
        report = SourceDiagnostic(source_id="test", provider="gdelt")
        result = await network.fetch(GDELT, {}, RequestBudget(4, {"gdelt": 4}), report)
    assert result.body == b"ok"
    assert waits[0] == 2 and report.retries == 1


@pytest.mark.asyncio
async def test_network_concurrency_is_bounded_globally_and_per_provider():
    active, google, peak, google_peak = 0, 0, 0, 0

    async def fixture(request):
        nonlocal active, google, peak, google_peak
        is_google = request.url.host == "news.google.com"
        active += 1
        google += is_google
        peak, google_peak = max(peak, active), max(google_peak, google)
        await asyncio.sleep(0.01)
        active -= 1
        google -= is_google
        return httpx.Response(200, content=b"ok")

    async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
        network = NewsHTTP(client, 3, 10)
        budget = RequestBudget(12, {"google_rss": 6, "gdelt": 6})
        await asyncio.gather(
            *(
                network.fetch(
                    url, {}, budget, SourceDiagnostic(source_id=str(index), provider=provider)
                )
                for index, (url, provider) in enumerate(
                    [(GOOGLE, "google_rss"), (GDELT, "gdelt")] * 6
                )
            )
        )
    assert peak == 3 and google_peak == 2


@pytest.mark.asyncio
async def test_rss_conditional_requests_expired_cache_and_stale_fallback(monkeypatch):
    counts, monotonic_clock = [], [100.0]
    monkeypatch.setattr("backend.news_engine.collector.monotonic", lambda: monotonic_clock[0])
    monkeypatch.setattr("backend.market_data.cache.monotonic", lambda: monotonic_clock[0])

    def fixture(request):
        counts.append(request)
        if len(counts) == 1:
            return httpx.Response(
                200,
                content=PUBLISHER,
                headers={
                    "Content-Type": "text/xml",
                    "Cache-Control": "max-age=2",
                    "ETag": '"rss-fixture"',
                    "Last-Modified": "Wed, 02 Dec 2026 04:30:00 GMT",
                },
            )
        assert request.headers["If-None-Match"] == '"rss-fixture"'
        assert "If-Modified-Since" in request.headers
        if len(counts) == 2:
            return httpx.Response(304)
        return httpx.Response(503, headers={"Retry-After": "60"})

    settings = Settings(_env_file=None, news_feeds=("mint_markets",), news_cache_ttl_seconds=10)
    async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
        engine = NewsEngine(client, settings, clock=lambda: NOW)
        request = NewsRequest(providers=("publisher_rss",))
        first = await engine.run(request)
        assert first.status == "complete"
        assert (await engine.run(request)).diagnostics.cache_hits == 1 and len(counts) == 1
        monotonic_clock[0] += 3
        confirmed = await engine.run(request)
        assert confirmed.status == "complete" and confirmed.diagnostics.cache_hits == 1
        assert confirmed.diagnostics.requests_attempted == 1
        monotonic_clock[0] += 3
        fallback = await engine.run(request)
        assert fallback.status == "partial" and len(fallback.events) == 1
        assert fallback.evidence[0].discoveries[0].stale
        assert fallback.diagnostics.providers_failed == ("publisher_rss",)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mime", "body", "reason"),
    [
        ("text/xml", b"<rss><broken>", "malformed_xml"),
        ("text/html", b"<html>blocked</html>", "unexpected_content_type"),
        (
            "text/xml",
            b'<!DOCTYPE rss [<!ENTITY test SYSTEM "file:///secret">]><rss/>',
            "xml_document_type_forbidden",
        ),
        ("application/json", b"{bad", "malformed_json"),
    ],
)
async def test_malformed_hostile_or_unexpected_responses(mime, body, reason):
    def fixture(request):
        assert request.url.host in {"www.livemint.com", "api.gdeltproject.org"}
        return httpx.Response(200, content=body, headers={"Content-Type": mime})

    settings = Settings(_env_file=None, news_feeds=("mint_markets",), news_gdelt_max_queries=1)
    provider = "gdelt" if mime == "application/json" else "publisher_rss"
    async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as client:
        run = await NewsEngine(client, settings, clock=lambda: NOW).run(
            NewsRequest(providers=(provider,))
        )
    assert run.status == "failed"
    assert run.diagnostics.sources[0].warning == reason
    assert run.diagnostics.sources[0].health == "invalid_response"
    assert not run.events and "file:///" not in run.model_dump_json()

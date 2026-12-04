"""Bounded provider collection and conditional metadata caching."""

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from time import monotonic

import httpx

from backend.market_data.cache import TTLCache
from backend.news_engine.base import Job, NewsProvider, parse_timestamp
from backend.news_engine.transport import DiscoveryError, NewsHTTP, RequestBudget
from backend.schemas.news import Article, SourceDiagnostic, Tier

STALE_LIMIT = 7200
VALIDATOR_RETENTION = 86400


@dataclass(frozen=True)
class Snapshot:
    articles: tuple[Article, ...]
    fresh_until: float
    headers: httpx.Headers
    stale_allowed: bool


def cache_policy(headers: httpx.Headers, ttl: int, now: datetime) -> tuple[bool, bool, float]:
    directives = {
        directive.strip().casefold() for directive in headers.get("Cache-Control", "").split(",")
    }
    names = {directive.partition("=")[0].strip() for directive in directives}
    if "no-store" in names or headers.get("Vary", "").strip() == "*":
        return False, False, 0
    if "no-cache" in names:
        return True, False, 0
    ages = [
        int(match.group(1))
        for directive in directives
        if (match := re.fullmatch(r'max-age="?([0-9]{1,9})"?', directive))
    ]
    age = headers.get("Age", "")
    elapsed = int(age) if age.isascii() and age.isdigit() and len(age) < 10 else 0
    expires = parse_timestamp(headers.get("Expires"))
    freshness = min(ttl, max(0, min(ages) - elapsed)) if ages else max(0, ttl - elapsed)
    if not ages and expires is not None:
        freshness = min(freshness, max(0, (expires - now).total_seconds()))
    return True, "must-revalidate" not in names, freshness


def cached_articles(articles: tuple[Article, ...], stale: bool) -> tuple[Article, ...]:
    return tuple(
        article.model_copy(
            update={
                "discoveries": tuple(
                    row.model_copy(update={"cached": True, "stale": stale})
                    for row in article.discoveries
                )
            }
        )
        for article in articles
    )


class Collector:
    def __init__(
        self,
        network: NewsHTTP,
        ttl: int,
        clock: Callable[[], datetime],
        tiers: dict[str, Tier],
    ) -> None:
        self.network = network
        self.ttl = ttl
        self.clock = clock
        self.tiers = tiers
        self.cache = TTLCache[tuple[str, str, str], Snapshot](48, ttl)

    async def collect(
        self,
        provider: NewsProvider,
        job: Job,
        report: SourceDiagnostic,
        budget: RequestBudget,
        force_refresh: bool,
    ) -> tuple[Article, ...]:
        key = (job.provider, job.source_id, job.request_url)
        previous = self.cache.get(key, max_age=VALIDATOR_RETENTION)
        articles: tuple[Article, ...] = ()
        if previous is not None and not force_refresh and monotonic() < previous.fresh_until:
            report.cache_hits = 1
            report.health = "available"
            articles = cached_articles(previous.articles, False)
        else:
            headers = {
                "Accept": "application/json"
                if job.provider == "gdelt"
                else "application/rss+xml,application/atom+xml,application/xml,text/xml"
            }
            if previous is not None and job.provider != "gdelt":
                for original, conditional in (
                    ("ETag", "If-None-Match"),
                    ("Last-Modified", "If-Modified-Since"),
                ):
                    value = previous.headers.get(original, "")
                    if (
                        value
                        and len(value) <= 512
                        and all(32 <= ord(char) <= 126 for char in value)
                    ):
                        headers[conditional] = value
            try:
                result = await self.network.fetch(job.request_url, headers, budget, report)
                now = self.clock()
                if result.not_modified:
                    if previous is None or len(headers) == 1:
                        raise DiscoveryError("unexpected_not_modified", "invalid_response")
                    merged_headers = httpx.Headers(previous.headers)
                    merged_headers.pop("Age", None)
                    merged_headers.update(result.headers)
                    response_headers = merged_headers
                    snapshot_articles = previous.articles
                    report.cache_hits = 1
                    articles = cached_articles(snapshot_articles, False)
                else:
                    response_headers = result.headers
                    mime = response_headers.get("Content-Type", "").split(";", 1)[0].lower().strip()
                    snapshot_articles = await asyncio.to_thread(
                        provider.parse, job, result.body, mime, now, self.tiers
                    )
                    articles = snapshot_articles
                store, stale_allowed, freshness = cache_policy(response_headers, self.ttl, now)
                if store:
                    safe_headers = httpx.Headers(
                        {
                            name: response_headers[name]
                            for name in (
                                "ETag",
                                "Last-Modified",
                                "Cache-Control",
                                "Expires",
                                "Vary",
                            )
                            if name in response_headers
                        }
                    )
                    self.cache.put(
                        key,
                        Snapshot(
                            snapshot_articles, monotonic() + freshness, safe_headers, stale_allowed
                        ),
                    )
                else:
                    self.cache.discard(key)
                report.health = "available"
            except DiscoveryError as error:
                report.health = error.health
                report.warning = error.code
                if (
                    (error.retryable or error.code == "retry_after_cooldown")
                    and previous
                    and previous.stale_allowed
                    and all(
                        (self.clock() - article.discoveries[0].retrieved_at).total_seconds()
                        <= STALE_LIMIT
                        for article in previous.articles
                    )
                    and self.cache.get(key, max_age=STALE_LIMIT) is not None
                ):
                    report.cache_hits = 1
                    report.stale = True
                    articles = cached_articles(previous.articles, True)
        report.candidates = len(articles)
        report.publication_timestamps = sum(
            article.published_at is not None for article in articles
        )
        report.original_urls = sum(article.original_url is not None for article in articles)
        return articles

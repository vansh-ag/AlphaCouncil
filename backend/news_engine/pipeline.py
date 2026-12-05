"""News run orchestration, diagnostics and short-lived results."""

import asyncio
from collections import Counter, deque
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import TypeVar
from uuid import UUID, uuid4

import httpx

from backend.config import Settings
from backend.market_data.cache import TTLCache
from backend.news_engine.analysis import Candidate, classify, deduplicate, rank_events
from backend.news_engine.base import Job, NewsProvider
from backend.news_engine.collector import Collector
from backend.news_engine.sources import CAPABILITIES, TIERS
from backend.news_engine.transport import NewsHTTP, RequestBudget
from backend.providers.gdelt import Gdelt
from backend.providers.google_news import GoogleNews
from backend.providers.rss import PublisherRSS
from backend.schemas.news import (
    PROVIDERS,
    Article,
    Diagnostics,
    NewsRequest,
    NewsRun,
    NewsRunProblem,
    Provider,
    ProviderHealth,
    SourceDiagnostic,
)

MAX_CANDIDATES = 100
T = TypeVar("T")
ERRORS = {
    "invalid_request": (422, "Invalid news request or provider selection"),
    "news_run_not_found": (404, "News run has expired or was not found"),
    "news_run_in_progress": (429, "A news run is already in progress"),
}


class NewsError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        self.status, self.message = ERRORS[code]
        super().__init__(self.message)


def fair_order(streams: Iterable[Iterable[T]]) -> list[T]:
    queues = deque(deque(stream) for stream in streams)
    values = []
    while queues:
        queue = queues.popleft()
        if queue:
            values.append(queue.popleft())
            if queue:
                queues.append(queue)
    return values


class NewsEngine:
    def __init__(
        self,
        client: httpx.AsyncClient,
        settings: Settings,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        providers: Iterable[NewsProvider] | None = None,
    ) -> None:
        self.settings = settings
        self.repository = None
        self.clock = clock
        self.adapters = {
            adapter.name: adapter
            for adapter in (
                (GoogleNews(), PublisherRSS(), Gdelt()) if providers is None else providers
            )
        }
        self.enabled = {
            "google_rss": settings.news_enable_google_rss,
            "publisher_rss": settings.news_enable_publisher_rss,
            "gdelt": settings.news_enable_gdelt,
        }
        self.health: dict[Provider, ProviderHealth] = {}
        self.runs = TTLCache[UUID, NewsRun](16, settings.news_run_ttl_seconds)
        self.latest_id: UUID | None = None
        self._active = asyncio.Lock()
        self.collector = Collector(
            NewsHTTP(
                client, settings.news_max_concurrent_requests, settings.news_request_timeout_seconds
            ),
            settings.news_cache_ttl_seconds,
            clock,
            {**TIERS, **settings.news_source_quality},
        )

    def get(self, run_id: UUID | None = None) -> NewsRun:
        key = run_id if run_id is not None else self.latest_id
        result = self.runs.get(key) if key is not None else None
        if result is None:
            raise NewsError("news_run_not_found")
        return result

    def providers(self) -> list[ProviderHealth]:
        return [
            self.health.get(name)
            or ProviderHealth(
                provider=name,
                enabled=self.enabled[name],
                health="not_tested" if self.enabled[name] else "disabled",
                capabilities=CAPABILITIES[name],
            )
            for name in PROVIDERS
        ]

    async def retained(self, run_id: UUID | None = None) -> NewsRun:
        if self.repository is not None:
            result = await self.repository.get(NewsRun, run_id)
            if result is not None:
                return result
        return self.get(run_id)

    async def run(self, request: NewsRequest, *, probe: bool = False) -> NewsRun:
        if self._active.locked():
            raise NewsError("news_run_in_progress")
        selected = request.providers or tuple(name for name in PROVIDERS if self.enabled[name])
        if not selected or any(
            not self.enabled[name] or name not in self.adapters for name in selected
        ):
            raise NewsError("invalid_request")
        async with self._active:
            return await self._run(selected, request, probe=probe)

    async def _run(
        self,
        selected: tuple[Provider, ...],
        request: NewsRequest,
        *,
        probe: bool,
    ) -> NewsRun:
        start = self.clock().astimezone(UTC)
        started = monotonic()
        run_id = uuid4()
        hours = request.lookback_hours or self.settings.news_lookback_hours
        top = request.top_n or self.settings.top_news_count
        window_start = start - timedelta(hours=hours)
        plans = {name: self.adapters[name].plan(self.settings, hours) for name in selected}
        if probe:
            for name in ("google_rss", "gdelt"):
                if name in plans:
                    plans[name] = plans[name][:1]
        jobs: list[Job] = fair_order(plans.values())
        reports = [SourceDiagnostic(source_id=job.source_id, provider=job.provider) for job in jobs]
        for name, plan in plans.items():
            if not plan:
                reports.append(
                    SourceDiagnostic(
                        source_id=name,
                        provider=name,
                        health="unsupported",
                        warning="no_approved_sources",
                    )
                )
        budget = RequestBudget(
            self.settings.news_max_http_attempts,
            {name: len(plan) + (2 if name != "gdelt" else 1) for name, plan in plans.items()},
        )
        tasks = [
            asyncio.create_task(
                self.collector.collect(
                    self.adapters[job.provider],
                    job,
                    report,
                    budget,
                    request.force_refresh,
                )
            )
            for job, report in zip(jobs, reports)
        ]
        pending = set()
        batches: list[tuple[Article, ...]] = []
        try:
            if tasks:
                _, pending = await asyncio.wait(
                    tasks, timeout=self.settings.news_run_timeout_seconds
                )
            for task, report in zip(tasks, reports):
                if task in pending:
                    report.warning = "run_timeout"
                    report.health = "temporarily_unavailable"
                else:
                    batches.append(task.result())
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

        source_rows = fair_order(batches)
        rejected: Counter[str] = Counter()
        if len(source_rows) > MAX_CANDIDATES:
            rejected["candidate_limit"] = len(source_rows) - MAX_CANDIDATES
        accepted, uncertain = [], []
        for article in source_rows[:MAX_CANDIDATES]:
            stamp = article.published_at
            if not article.title or not article.discoveries[0].discovery_url:
                rejected["invalid_article"] += 1
            elif stamp is None:
                rejected[f"timestamp_{article.publication_status}"] += 1
                if article.publication_status == "discovery_only":
                    uncertain.append(article)
            elif not window_start <= stamp <= start:
                rejected["future_publication" if stamp > start else "older_than_window"] += 1
            elif article.source_quality_tier == 4:
                rejected["low_source_quality"] += 1
            else:
                features = classify(article, self.settings.news_category_keywords)
                if not features.relevance:
                    rejected[features.reason] += 1
                    continue
                accepted.append(
                    Candidate(
                        article.model_copy(
                            update={
                                "validation_status": "eligible",
                                "inclusion_reason": features.reason,
                            }
                        ),
                        features,
                    )
                )

        unique, corroborating = deduplicate(accepted, uncertain)
        all_events = rank_events(unique, window_start, start, self.settings.news_weights)
        ranked = tuple(all_events[:top])
        wanted = {key for event in ranked for key in event.article_ids}
        evidence = tuple(item.article for item in unique if item.article.article_id in wanted)
        finished = max(start, self.clock().astimezone(UTC))
        successes, failures, warnings = [], [], []
        for name in selected:
            rows = [row for row in reports if row.provider == name]
            failed = [row for row in rows if row.health != "available"]
            if any(row.health == "available" for row in rows):
                successes.append(name)
                health = "available"
            else:
                failures.append(name)
                health = failed[0].health
            self.health[name] = ProviderHealth(
                provider=name,
                enabled=True,
                health=health,
                capabilities=CAPABILITIES[name],
                checked_at=finished,
            )
            warnings.extend(f"{row.source_id}: {row.warning}" for row in failed if row.warning)
        # A validated empty feed is a success. Stale-only evidence is a partial result.
        status = "failed" if not successes and not ranked else "partial" if warnings else "complete"
        if status == "failed":
            warnings.insert(0, "all_news_sources_failed")
        diagnostics = Diagnostics(
            providers_attempted=selected,
            providers_succeeded=tuple(successes),
            providers_failed=tuple(failures),
            requests_attempted=sum(row.requests for row in reports),
            retries=sum(row.retries for row in reports),
            redirects=sum(row.redirects for row in reports),
            cache_hits=sum(row.cache_hits for row in reports),
            candidates_retrieved=len(source_rows),
            publication_timestamps=sum(row.publication_timestamps for row in reports),
            original_urls=sum(row.original_urls for row in reports),
            invalid_articles=rejected["invalid_article"],
            outside_window=rejected["future_publication"] + rejected["older_than_window"],
            uncertain_timestamps=sum(
                count for key, count in rejected.items() if key.startswith("timestamp_")
            ),
            irrelevant_articles=sum(
                rejected[key]
                for key in (
                    "promotional",
                    "no_indian_market_link",
                    "low_source_quality",
                )
            ),
            eligible_articles=len(accepted),
            duplicates_removed=len(accepted) - len(unique),
            unique_articles=len(unique),
            corroborating_discoveries=corroborating,
            unique_events=len(all_events),
            events_returned=len(ranked),
            exclusion_reasons=dict(rejected),
            sources=tuple(reports),
            partial=status == "partial",
            duration_seconds=round(monotonic() - started, 4),
        )
        result = NewsRun(
            run_id=run_id,
            status=status,
            started_at=start,
            window_start=window_start,
            completed_at=finished,
            top_n=top,
            lookback_hours=hours,
            events=ranked,
            evidence=evidence,
            diagnostics=diagnostics,
            warnings=tuple(warnings),
            error=NewsRunProblem() if status == "failed" else None,
        )
        if self.repository is not None:
            await self.repository.save(result)
        self.runs.put(run_id, result)
        self.latest_id = run_id
        return result

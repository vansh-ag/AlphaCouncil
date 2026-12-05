import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from backend.config import Settings
from backend.market_data.base import Instrument, MasterSource
from backend.market_data.instruments import Catalog
from backend.schemas.news import Article, Diagnostics, Event, NewsRun, Scores


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch):
    """Never read private dotenv values or process settings during tests."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in Settings.model_fields:
        for key in (name, name.upper()):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DATABASE_ENABLED", "false")


@pytest.fixture
def instrument_rows():
    path = Path(__file__).parent / "fixtures" / "upstox" / "instruments.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def impact_now():
    return datetime(2026, 12, 2, 12, tzinfo=UTC)


@pytest.fixture
def impact_catalog(impact_now):
    path = Path(__file__).parent / "fixtures" / "impact" / "instruments.json"
    values = json.loads(path.read_text(encoding="utf-8"))
    rows = [
        Instrument.model_validate({"segment": f"{row['exchange']}_EQ", **row}) for row in values
    ]
    return Catalog(
        MasterSource(sources=("https://assets.upstox.com/fixture",), downloaded_at=impact_now),
        {item.instrument_key: item for item in rows},
    )


@pytest.fixture
def make_impact_news(impact_now):
    def make(*headlines, tier=2, status="complete"):
        events, articles = [], []
        for i, headline in enumerate(headlines):
            ago = impact_now - timedelta(hours=2)
            url = f"https://source.example/articles/fixture-{i}"
            articles.append(
                Article(
                    article_id=f"article-{i}",
                    title=headline,
                    original_url=url,
                    canonical_url=url,
                    publisher="Synthetic fixture",
                    publisher_domain="source.example",
                    source_quality_tier=tier,
                    published_at=ago,
                    publication_status="dated",
                    timestamp_provenance="publisher_rss",
                    discoveries=(),
                    validation_status="eligible",
                )
            )
            events.append(
                Event(
                    event_id=f"event-{i}",
                    headline=headline,
                    excerpt=None,
                    primary_category="other",
                    secondary_categories=(),
                    earliest_published_at=ago,
                    latest_published_at=ago,
                    article_ids=(f"article-{i}",),
                    source_urls=(url,),
                    independent_sources=1,
                    discovery_providers=("publisher_rss",),
                    scores=Scores(
                        financial_impact=70,
                        india_relevance=80,
                        source_credibility=80,
                        recency=70,
                        corroboration=0,
                    ),
                    impact_score=70 - i,
                    explanation=("Synthetic fixture",),
                )
            )
        count = len(events)
        diagnostics = Diagnostics(
            providers_attempted=(),
            providers_succeeded=(),
            providers_failed=(),
            requests_attempted=0,
            retries=0,
            redirects=0,
            cache_hits=0,
            candidates_retrieved=count,
            publication_timestamps=count,
            original_urls=count,
            invalid_articles=0,
            outside_window=0,
            uncertain_timestamps=0,
            irrelevant_articles=0,
            eligible_articles=count,
            duplicates_removed=0,
            unique_articles=count,
            corroborating_discoveries=0,
            unique_events=count,
            events_returned=count,
            exclusion_reasons={},
            sources=(),
            partial=status == "partial",
            duration_seconds=0,
        )
        return NewsRun(
            run_id=uuid4(),
            status=status,
            started_at=impact_now,
            window_start=impact_now - timedelta(hours=24),
            completed_at=impact_now,
            top_n=10,
            lookback_hours=24,
            events=tuple(events),
            evidence=tuple(articles),
            diagnostics=diagnostics,
            warnings=(),
        )

    return make

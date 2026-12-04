from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.config import Settings
from backend.news_engine.analysis import Candidate, classify, deduplicate, rank_events
from backend.news_engine.base import (
    Job,
    canonical_link,
    normalize,
    parse_timestamp,
    plain_text,
    safe_link,
)
from backend.news_engine.sources import FEEDS, TIERS
from backend.providers.gdelt import Gdelt
from backend.providers.google_news import GoogleNews
from backend.providers.rss import PublisherRSS, xml_feed
from backend.schemas.news import NewsWeights

NOW = datetime(2026, 12, 2, 5, tzinfo=UTC)
FILES = Path(__file__).parents[1] / "fixtures" / "news"


def test_adapter_provenance_and_dedup_across_three_providers():
    settings = Settings(_env_file=None)
    publisher, google, gdelt = PublisherRSS(), GoogleNews(), Gdelt()
    picked = publisher.plan(settings, 24)[0]
    (direct,) = publisher.parse(
        picked, (FILES / "publisher.xml").read_bytes(), "text/xml", NOW, TIERS
    )
    discovery, spoof = google.parse(
        google.plan(settings, 24)[0],
        (FILES / "google.xml").read_bytes(),
        "application/xml",
        NOW,
        TIERS,
    )
    cross, unrelated = gdelt.parse(
        gdelt.plan(settings, 24)[0],
        (FILES / "gdelt.json").read_bytes(),
        "application/json",
        NOW,
        TIERS,
    )
    assert direct.original_url and direct.excerpt is None
    assert direct.canonical_url.endswith("?report=3")
    assert direct.published_at == NOW - timedelta(hours=1)
    assert discovery.original_url is None and discovery.canonical_url is None
    assert discovery.discoveries[0].url_provenance == "google_redirect"
    assert discovery.discoveries[0].provider_article_id == "synthetic-discovery-3"
    assert spoof.source_quality_tier == 4
    assert cross.published_at is None and cross.discoveries[0].seen_at is not None
    merged, corroborating = deduplicate(
        [Candidate(row, classify(row, {})) for row in (direct, discovery)],
        [cross, unrelated],
    )
    assert len(merged) == corroborating == 1
    assert merged[0].article.article_id == direct.article_id
    assert {view.provider for view in merged[0].article.discoveries} == {
        "publisher_rss",
        "google_rss",
        "gdelt",
    }


def test_atom_dates_and_html_sanitization():
    adapter = PublisherRSS()
    job = Job("publisher_rss", "rbi_press", FEEDS["rbi_press"].url, 10)
    dated, update_only = adapter.parse(
        job, (FILES / "atom.xml").read_bytes(), "application/atom+xml", NOW, TIERS
    )
    assert dated.timestamp_provenance == "publisher_atom"
    assert dated.published_at < dated.modified_at
    assert dated.excerpt == "Test notice."
    assert update_only.published_at is None and update_only.modified_at is not None
    assert xml_feed(b"<rss><channel/></rss>", "text/xml") == ([], False)
    assert plain_text("<![hostile[ markup ]]>", 200) is None


@pytest.mark.parametrize(
    "value", ["2026-12-02", "bad date", "2026-12-02T04:00:00", "Wed, 02 Dec 2026 04:00:00 -0000"]
)
def test_reject_ambiguous_publication_dates(value):
    assert parse_timestamp(value) is None


def test_url_normalization_keeps_significant_parameters():
    assert canonical_link("https://Reuters.com/a?chapter=1&utm_campaign=t&chapter=2#anchor") == (
        "https://reuters.com/a?chapter=1&chapter=2"
    )
    for value in (
        "https://127.0.0.1/a",
        "https://169.254.169.254/a",
        "https://user@reuters.com/x",
        "https://metadata.google.internal/a",
        "javascript:alert(1)",
    ):
        assert safe_link(value) is None


def candidate(title, domain, number, *, excerpt=None, guid=None, hours=12):
    job = Job("publisher_rss", "rbi_press", FEEDS["rbi_press"].url, 10)
    article = normalize(
        job,
        NOW,
        TIERS,
        title=title,
        href=f"https://{domain}/story/{number}",
        publisher_host=domain,
        guid=guid,
        excerpt=excerpt,
        published=(NOW - timedelta(hours=hours)).isoformat(),
        timestamp_source="publisher_rss",
        url_source="publisher_feed",
    )
    return Candidate(article, classify(article, {}))


def test_shared_guid_and_syndication_collapse_but_distinct_events_remain():
    topic = "RBI cuts repo rate 25 bps as Indian inflation cools"
    main = candidate(topic, "rbi.org.in", 1, guid="release")
    rerun = candidate("Revised title", "rbi.org.in", 2, guid="release")
    wire = candidate(topic, "reuters.com", 3, excerpt="Reuters publication attribution")
    independent = candidate("RBI cuts repo rate 25 bps as India inflation slows", "livemint.com", 4)
    other = candidate("RBI sets new bank cash reserve rules in India", "livemint.com", 5)
    duplicates, _ = deduplicate([main, rerun, wire], [])
    assert len(duplicates) <= 2
    unique, _ = deduplicate([main, wire, independent, other], [])
    assert len(unique) == 3
    events = rank_events(unique, NOW - timedelta(hours=24), NOW, NewsWeights())
    assert len(events) == 2
    leading = events[0]
    assert leading.primary_category == "monetary_policy"
    assert "macroeconomics" in leading.secondary_categories
    assert leading.independent_sources == 2
    assert leading.scores.model_dump() == {
        "financial_impact": 62.0,
        "india_relevance": 95.0,
        "source_credibility": 100.0,
        "recency": 50.0,
        "corroboration": 25.0,
    }
    assert leading.impact_score == 72.35
    assert events == rank_events(
        list(reversed(unique)), NOW - timedelta(hours=24), NOW, NewsWeights()
    )


def test_rank_ties_are_broken_stably_and_weights_validate():
    rows = [
        candidate("India stock markets gain on improving midcap demand", "livemint.com", 1),
        candidate("India stock markets fall on thin smallcap trading", "livemint.com", 2),
    ]
    weights = NewsWeights(
        financial_impact=1, india_relevance=0, source_credibility=0, recency=0, corroboration=0
    )
    events = rank_events(rows, NOW - timedelta(hours=24), NOW, weights)
    assert [event.impact_score for event in events] == [30, 30]
    assert [event.event_id for event in events] == sorted(event.event_id for event in events)
    with pytest.raises(ValidationError, match="sum to 1"):
        NewsWeights(financial_impact=0)
    with pytest.raises(ValidationError):
        NewsWeights(corroboration=-1)


def test_classification_overrides_and_relevance_channels():
    domestic = candidate(
        "SEBI circular changes Indian stock market disclosure norms", "sebi.gov.in", 1
    )
    assert domestic.features.labels[0] == "regulation"
    assert classify(domestic.article, {"regulation": ("nothing",)}).labels == ("other",)
    assert (
        candidate("Brent crude oil supply falls as OPEC meets", "reuters.com", 2).features.relevance
        == 65
    )
    assert (
        candidate("Sponsored Indian stocks to buy now", "livemint.com", 3).features.reason
        == "promotional"
    )
    assert candidate("Cricket scores and match results", "livemint.com", 4).features.relevance == 0


def test_opposite_actions_are_not_grouped_on_shared_organization_and_terms():
    cut = candidate(
        "RBI cuts repo rate 25 bps after monetary policy review in India", "rbi.org.in", 1
    )
    raise_rate = candidate(
        "RBI raises repo rate 25 bps after monetary policy review in India", "livemint.com", 2
    )
    unique, _ = deduplicate([cut, raise_rate], [])
    assert len(unique) == 2
    assert len(rank_events(unique, NOW - timedelta(hours=24), NOW, NewsWeights())) == 2


def test_settings_accept_only_approved_feeds_and_domain_keys():
    settings = Settings(_env_file=None, news_source_quality={"REUTERS.COM": 2})
    assert settings.news_source_quality == {"reuters.com": 2}
    with pytest.raises(ValidationError, match="outside the approved registry"):
        Settings(_env_file=None, news_feeds=("pib_press",))
    with pytest.raises(ValidationError):
        Settings(_env_file=None, news_source_quality={"https://reuters.com/story": 2})

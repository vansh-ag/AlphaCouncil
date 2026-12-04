from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.config import Settings
from backend.impact_engine.identity import SecurityIndex
from backend.impact_engine.pipeline import ImpactEngine
from backend.impact_engine.scoring import consolidate, priority, strength
from backend.impact_engine.universe import NIFTY_PAGE, UniverseStore
from backend.market_data.base import MarketDataError
from backend.schemas.impact import (
    CompanyExposure,
    ImpactRequest,
    MappingScores,
    MappingWeights,
    PriorityWeights,
)

CSV = (Path(__file__).parents[1] / "fixtures" / "impact" / "constituents.csv").read_bytes()
pytestmark = pytest.mark.asyncio


class Master:
    def __init__(self, catalog=None):
        self.catalog = catalog
        self.calls = 0

    async def get(self):
        self.calls += 1
        if self.catalog is None:
            raise MarketDataError("upstream_timeout")
        return self.catalog


def snapshot(tmp_path, now):
    store = UniverseStore(tmp_path, 86400, expected_count=5)
    store.import_csv(CSV, NIFTY_PAGE, now, now.date(), now)
    return store


def issuer_exposure(index, symbol, typ, now, verification="verified"):
    return CompanyExposure(
        security_id=next(iter(index.nse_symbols[symbol])),
        exposure_type=typ,
        source="https://issuer.example/filings/fixture",
        effective_date=now.date(),
        verification=verification,
        limitations="Synthetic example. Costs, hedging and timing can vary.",
    )


async def test_direct_mappings_keep_conflicts_evidence_and_out_of_index_companies(
    impact_catalog,
    impact_now,
    make_impact_news,
    tmp_path,
):
    news = make_impact_news(
        "RIL wins a government order compared to Infosys",
        "Reliance Industries cancels a contract",
        "Infosys posts higher quarterly earnings",
        "HDFC Bank may win an order",
        "IndiGo cancels flights",
    )
    master = Master(impact_catalog)
    engine = ImpactEngine(
        master,
        Settings(_env_file=None),
        clock=lambda: impact_now,
        store=snapshot(tmp_path, impact_now),
    )
    result = await engine.run(ImpactRequest(news_run_id=news.run_id), news)
    assert master.calls == 1 and result.status == "complete"
    assert result.diagnostics.direct_mappings == 4
    assert result.diagnostics.universe_matched == 5
    assert result.diagnostics.universe_classified == 5
    preferred = {item.security.listings[0].trading_symbol: item for item in result.candidates}
    reliance = preferred["RELIANCE"]
    assert reliance.direction == "MIXED" and reliance.contradictory_impacts
    assert reliance.membership == "member" and len(reliance.security.listings) == 2
    assert len(reliance.impacts) == len(reliance.event_ids) == 2
    assert {row.direction for row in reliance.impacts} == {"POSITIVE", "NEGATIVE"}
    assert all(
        row.catalyst.evidence.urls and row.catalyst.evidence.article_ids for row in reliance.impacts
    )
    original_titles = {article.article_id: article.title for article in news.evidence}
    for row in reliance.impacts:
        saved = row.catalyst.evidence
        assert saved.article_title == original_titles[saved.article_ids[0]]
    assert preferred["INFY"].membership == "non_member"
    assert (
        preferred["INFY"].direction == "UNCERTAIN"
        and preferred["INFY"].classification.sector_id == "it"
    )
    assert preferred["INDIGO"].direction == "NEGATIVE"
    assert "HDFCBANK" not in preferred
    assert any(row.mention == "Infosys" and row.role == "contextual" for row in result.mentions)
    assert any(
        item.mapping_type == "DIRECT" and item.sector_id == "aviation" for item in result.sectors
    )

    ordered = [row for item in result.candidates for row in item.impacts]
    assert consolidate([*ordered, *ordered], engine.version) == list(result.candidates)
    assert consolidate(list(reversed(ordered)), engine.version) == list(result.candidates)
    lead = max(row.research_priority for row in reliance.impacts)
    assert lead < reliance.research_priority <= lead + 5


async def test_transmission_requires_membership_classification_and_verified_issuer_evidence(
    impact_catalog,
    impact_now,
    make_impact_news,
    tmp_path,
):
    index = SecurityIndex.from_catalog(impact_catalog, "NSE")
    settings = Settings(
        _env_file=None,
        impact_company_exposures=(
            issuer_exposure(index, "INDIGO", "fuel_cost", impact_now),
            issuer_exposure(index, "ONGC", "commodity_production", impact_now, "unverified"),
        ),
    )
    engine = ImpactEngine(
        Master(impact_catalog),
        settings,
        clock=lambda: impact_now,
        store=snapshot(tmp_path, impact_now),
    )
    news = make_impact_news(
        "Crude oil prices rise", "RBI cuts rates", "Federal Reserve cuts interest rates"
    )
    result = await engine.run(ImpactRequest(news_run_id=news.run_id), news)
    assert len(result.candidates) == 1
    airline = result.candidates[0]
    assert airline.security.listings[0].trading_symbol == "INDIGO"
    assert (airline.mapping_type, airline.direction, airline.membership) == (
        "INDIRECT",
        "NEGATIVE",
        "member",
    )
    assert airline.impacts[0].company_exposure.verification == "verified"
    assert len({row.sector_id for row in result.sectors}) == 7
    assert {row.direction for row in result.sectors} == {
        "POSITIVE",
        "NEGATIVE",
        "MIXED",
        "UNCERTAIN",
    }
    assert not any(row.catalyst.evidence.event_id == "event-2" for row in result.sectors)
    direct_only = await engine.run(
        ImpactRequest(news_run_id=news.run_id, universe="direct_only"), news
    )
    assert direct_only.candidates == () and len(direct_only.sectors) == len(result.sectors)


async def test_unknown_universe_and_truncation_preserve_audit_counts(
    impact_catalog,
    impact_now,
    make_impact_news,
    tmp_path,
):
    news = make_impact_news(
        "TCS and Infosys win orders",
        "RIL wins another contract",
        "RIL wins a small order",
        "Tata Group reports earnings",
    )
    settings = Settings(
        _env_file=None, impact_max_direct_stocks_per_event=1, impact_max_stocks_per_run=1
    )
    engine = ImpactEngine(
        Master(impact_catalog),
        settings,
        clock=lambda: impact_now,
        store=UniverseStore(tmp_path, 3600),
    )
    result = await engine.run(ImpactRequest(news_run_id=news.run_id), news)
    assert result.status == "partial" and result.universe_status.verification == "unavailable"
    assert len(result.candidates) == 1 and result.candidates[0].membership == "unknown"
    assert result.diagnostics.omitted_direct == 1
    assert result.diagnostics.omitted_consolidated == 1
    assert result.diagnostics.ambiguous_mentions >= 1
    assert "candidate_selection_truncated" in result.warnings


async def test_no_instrument_evidence_and_empty_news_are_explicit(
    make_impact_news,
    impact_now,
    tmp_path,
):
    master = Master()
    engine = ImpactEngine(
        master,
        Settings(_env_file=None),
        clock=lambda: impact_now,
        store=UniverseStore(tmp_path, 3600),
    )
    news = make_impact_news()
    result = await engine.run(ImpactRequest(news_run_id=news.run_id), news)
    assert master.calls == 0 and result.status == "complete" and not result.candidates
    news = make_impact_news("Crude oil prices rise", "Fictional Graphene Limited wins an order")
    result = await engine.run(ImpactRequest(news_run_id=news.run_id), news)
    assert master.calls == 1 and result.status == "unavailable"
    assert not result.candidates and len(result.sectors) == 4
    assert result.diagnostics.unresolved_mentions == 1
    assert "instrument_master_unavailable:upstream_timeout" in result.warnings


async def test_low_quality_unsupported_and_below_minimum_are_separate(
    impact_catalog,
    impact_now,
    make_impact_news,
    tmp_path,
):
    settings = Settings(_env_file=None, impact_min_mapping_strength=100)
    engine = ImpactEngine(
        Master(impact_catalog),
        settings,
        clock=lambda: impact_now,
        store=snapshot(tmp_path, impact_now),
    )
    weak = make_impact_news("RIL wins an order", tier=4)
    result = await engine.run(ImpactRequest(news_run_id=weak.run_id), weak)
    assert result.diagnostics.excluded_articles == 1 and not result.mentions
    news = make_impact_news("RIL wins an order", "Inflation eases across India")
    result = await engine.run(ImpactRequest(news_run_id=news.run_id), news)
    assert result.diagnostics.below_threshold == 1 and not result.candidates
    assert not result.sectors and len(result.catalysts) == 2


async def test_weights_are_validated_and_contributions_are_exact():
    mapped = strength(
        MappingScores(resolution=100, evidence=90, exposure=80, certainty=60), MappingWeights()
    )
    assert mapped == 86
    assert priority(70, mapped, PriorityWeights()) == (
        76.4,
        {
            "event_importance": 42,
            "mapping_strength": 34.4,
        },
    )
    with pytest.raises(ValidationError, match="sum to 1"):
        MappingWeights(evidence=0.5)
    with pytest.raises(ValidationError):
        PriorityWeights(event_importance=-1)


async def test_shortlisting_keeps_other_events_for_admitted_securities(
    impact_catalog,
    impact_now,
    make_impact_news,
    tmp_path,
):
    original = make_impact_news(
        "Tata Consultancy Services and Infosys win contracts",
        "Infosys cancels a contract",
    )
    duplicate = original.events[0].model_copy(update={"event_id": "duplicate-article-cluster"})
    news = original.model_copy(update={"events": (*original.events, duplicate)})
    settings = Settings(_env_file=None, impact_max_direct_stocks_per_event=1)
    engine = ImpactEngine(
        Master(impact_catalog),
        settings,
        clock=lambda: impact_now,
        store=UniverseStore(tmp_path, 3600),
    )
    result = await engine.run(ImpactRequest(news_run_id=news.run_id), news)
    assert result.diagnostics.duplicate_events == result.diagnostics.omitted_direct == 1
    infy = next(
        item for item in result.candidates if item.security.listings[0].trading_symbol == "INFY"
    )
    assert infy.direction == "MIXED" and infy.event_ids == ("event-0", "event-1")


async def test_sector_cap_and_no_hypothesis_for_a_debated_rate_move(
    impact_catalog,
    impact_now,
    make_impact_news,
    tmp_path,
):
    index = SecurityIndex.from_catalog(impact_catalog, "NSE")
    hdfc = next(iter(index.nse_symbols["HDFCBANK"]))
    line = f"HDFC Bank Limited,Financial Services,HDFCBANK,EQ,{hdfc}\n".encode()
    store = UniverseStore(tmp_path, 86400, expected_count=6)
    store.import_csv(CSV.rstrip() + b"\n" + line, NIFTY_PAGE, impact_now, None, impact_now)
    settings = Settings(
        _env_file=None,
        impact_max_stocks_per_sector=1,
        impact_company_exposures=(
            issuer_exposure(index, "SBIN", "rate_sensitivity", impact_now),
            issuer_exposure(index, "HDFCBANK", "rate_sensitivity", impact_now),
        ),
    )
    engine = ImpactEngine(Master(impact_catalog), settings, clock=lambda: impact_now, store=store)
    news = make_impact_news(
        "RBI MPC begins three-day review amid divided calls for 25-50 bps rate hike",
        "RBI cuts rates",
    )
    result = await engine.run(ImpactRequest(news_run_id=news.run_id), news)
    assert len(result.candidates) == result.diagnostics.omitted_indirect == 1
    assert result.candidates[0].direction == "MIXED"
    assert all(row.catalyst.evidence.event_id == "event-1" for row in result.sectors)

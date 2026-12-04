import pytest

from backend.impact_engine.catalysts import clauses, extract
from backend.impact_engine.entities import ALIASES, EntityResolver
from backend.impact_engine.identity import SecurityIndex, valid_isin


def test_canonical_identity_preserves_listings_and_reports_conflicts(impact_catalog):
    index = SecurityIndex.from_catalog(impact_catalog, "BSE")
    reliance = index.securities[next(iter(index.nse_symbols["RELIANCE"]))]
    assert reliance.isin is not None and valid_isin(reliance.isin)
    assert len(reliance.listings) == 2 and reliance.preferred_instrument_key.startswith("BSE_EQ")
    assert not reliance.security_id == next(iter(index.nse_symbols["RELIANCEPOWER"]))
    assert index.securities["NSE_EQ|fixture-non-isin"].identity_status == "missing_isin"
    assert index.securities["NSE_EQ|fixture-bad-isin"].identity_status == "invalid_isin"
    assert (
        index.securities[next(iter(index.nse_symbols["CONFLICT"]))].identity_status
        == "conflicting_metadata"
    )
    assert "SYNTHDEBT" not in index.nse_symbols


def test_exact_name_symbol_bse_isin_and_verified_aliases(impact_catalog, impact_now):
    index = SecurityIndex.from_catalog(impact_catalog, "NSE")
    resolver = EntityResolver(index, ALIASES)

    def one(text):
        hits = resolver.mentions(text, "event", "article", impact_now.date())
        assert len(hits) == 1
        return hits[0].mention

    full = one("Ｒｅｌｉａｎｃｅ Industries Limited wins a contract")
    assert full.entity and full.entity.method == "company_name"
    assert one("RIL wins an order").entity.security == full.entity.security
    assert one("BSE:510001 wins an order").entity.method == "bse_code"
    assert one(f"{full.entity.security.isin} wins an order").entity.method == "isin"
    assert one("hdfcbank reports earnings").entity.method == "symbol"
    assert one("sbi reports earnings").entity.alias.kind == "abbreviation"
    assert one("Tata Consultancy Services posts profit").entity.security.name.startswith(
        "Tata Consultancy"
    )
    assert one("IndiGo cancels flights").entity.alias.kind == "brand"
    assert one("Indigo Paints reports profits").entity.security.name.startswith("Indigo Paints")
    assert (
        one("Infosys Technologies Limited previously expanded").entity.alias.effective_until.year
        == 2011
    )


def test_ambiguity_context_and_unknown_entities(impact_catalog, impact_now):
    resolver = EntityResolver(SecurityIndex.from_catalog(impact_catalog, "NSE"), ALIASES)

    def found(text):
        return [
            item.mention for item in resolver.mentions(text, "event", "article", impact_now.date())
        ]

    assert (
        found("Reliance Group announces capex")[0].ambiguity.reason == "unqualified_business_group"
    )
    assert found("A great IDEA improves IT outcomes")[0].resolution == "ambiguous"
    assert found("NSE:IDEA reported profit")[0].entity.security.name == "Vodafone Idea Limited"
    assert (
        found("Alpha Chemicals faces a penalty")[0].ambiguity.reason
        == "conflicting_listing_metadata"
    )
    assert found("Fictional Graphene Limited wins an order")[0].resolution == "unresolved"
    hits = found("Reliance Industries Ltd subsidiary wins a contract, compared with Infosys")
    assert all(item.role == "contextual" for item in hits)
    assert not found("indigo is a colour")
    assert not found("Crude oil surges, RBI policy in focus")
    assert found("NSE:FOCUS wins an order")[0].entity.security.name == "Focus Industrial Limited"
    assert not found("India Ltd")


@pytest.mark.parametrize(
    ("headline", "kind", "move", "status"),
    [
        ("RBI cuts rates", "interest_rates", "decrease", "confirmed"),
        ("RBI hikes rates", "interest_rates", "increase", "confirmed"),
        ("RBI may cut rates", "interest_rates", "decrease", "conditional"),
        ("RBI denies reports of an imminent rate cut", "interest_rates", "unspecified", "denied"),
        ("RBI leaves rates unchanged", "interest_rates", "unchanged", "confirmed"),
        ("RBI rate cut was previously announced", "interest_rates", "decrease", "historical"),
        ("Rumors suggest an RBI rate cut", "interest_rates", "decrease", "rumor"),
        ("Crude oil prices jump", "crude_oil", "increase", "confirmed"),
        ("Oil falls in the afternoon", "crude_oil", "decrease", "confirmed"),
        ("Rupee strengthens after the opening", "inr", "increase", "confirmed"),
        ("USD/INR rises in trading", "inr", "decrease", "confirmed"),
        ("Rupee forecast points to further depreciation", "inr", "decrease", "forecast"),
        (
            "India announces higher infrastructure spending",
            "infrastructure_spending",
            "increase",
            "announced",
        ),
        ("RBI expected to cut rates", "interest_rates", "decrease", "expectation"),
        (
            "RBI MPC begins three-day review amid divided calls for 25-50 bps rate hike",
            "interest_rates",
            "increase",
            "expectation",
        ),
        ("RBI rate hike debate continues", "interest_rates", "increase", "unknown"),
    ],
)
def test_catalyst_direction_and_status(make_impact_news, headline, kind, move, status):
    news = make_impact_news(headline)
    article = news.evidence[0]
    rows = [item.catalyst for item in extract(news.events[0], article, clauses(article)[0])]
    got = next(row for row in rows if row.kind == kind)
    assert (got.movement, got.status) == (move, status)
    assert got.evidence.article_ids == (article.article_id,) and got.evidence.excerpt == headline

"""Strict eligibility, deduplication, event grouping and deterministic ranking."""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from backend.news_engine.base import stable_id
from backend.schemas.news import Article, Category, CategoryInfo, Event, NewsWeights, Scores

CATEGORIES: dict[Category, tuple[str, tuple[str, ...]]] = {
    "monetary_policy": (
        "Central bank actions and interest rates",
        (
            "monetary policy",
            "repo rate",
            "rate cut",
            "rate cuts",
            "rate hike",
            "interest rates",
            "policy rate",
            "federal reserve",
            "fed minutes",
            "rbi mpc",
            "bond yields",
        ),
    ),
    "macroeconomics": (
        "Growth, inflation, employment and economic indicators",
        (
            "gdp",
            "inflation",
            "industrial production",
            "fiscal deficit",
            "growth forecast",
            "unemployment",
            "consumer prices",
            "manufacturing pmi",
            "trade deficit",
        ),
    ),
    "corporate_earnings": (
        "Company results and earnings guidance",
        (
            "quarterly results",
            "net profit",
            "earnings",
            "revenue growth",
            "profit falls",
            "profit rises",
            "reports profit",
            "results preview",
            "profit warning",
        ),
    ),
    "corporate_developments": (
        "Transactions, orders and company announcements",
        (
            "acquisition",
            "merger",
            "wins order",
            "bags order",
            "large order",
            "order win",
            "share buyback",
            "stake sale",
            "ipo",
            "dividend",
            "capital expenditure",
            "stock split",
        ),
    ),
    "government_policy": (
        "Fiscal policy, taxation and public programmes",
        (
            "union budget",
            "tax rate",
            "gst",
            "government policy",
            "tax cut",
            "tax hike",
            "finance ministry",
            "production linked incentive",
            "government spending",
            "customs duty",
        ),
    ),
    "regulation": (
        "Financial and industry regulation or enforcement",
        (
            "sebi",
            "regulatory approval",
            "regulatory rules",
            "draft regulations",
            "circular",
            "adjudication order",
            "disclosure norms",
            "market regulator",
        ),
    ),
    "commodities": (
        "Oil, energy, metals and other input prices",
        (
            "crude oil",
            "brent",
            "opec",
            "natural gas",
            "commodity prices",
            "gold prices",
            "copper prices",
            "oil prices",
            "oil supply",
            "oil imports",
        ),
    ),
    "currency": (
        "Foreign exchange, INR and the US dollar",
        (
            "rupee",
            "inr",
            "forex",
            "foreign exchange",
            "us dollar",
            "dollar index",
            "currency markets",
            "exchange rate",
        ),
    ),
    "geopolitics": (
        "Trade barriers, sanctions and supply disruptions",
        (
            "tariff",
            "tariffs",
            "trade deal",
            "trade restrictions",
            "shipping disruption",
            "sanctions",
            "supply disruption",
            "supply chain",
            "export controls",
        ),
    ),
    "global_markets": (
        "Global equity, bond and risk-market developments",
        (
            "wall street",
            "nasdaq",
            "s p 500",
            "global markets",
            "asian stocks",
            "treasury yields",
            "us stocks",
            "nikkei",
            "global equities",
        ),
    ),
    "institutional_flows": (
        "Domestic and international institutional flows",
        (
            "fii",
            "fpi",
            "dii",
            "foreign investors",
            "foreign inflows",
            "capital flows",
            "institutional investors",
            "foreign selling",
        ),
    ),
    "sector_developments": (
        "Industry demand, supply and activity",
        (
            "banking sector",
            "it sector",
            "technology demand",
            "semiconductor demand",
            "auto stocks",
            "pharma sector",
            "auto sales",
            "steel demand",
            "power demand",
            "real estate sector",
        ),
    ),
    "other": ("Financial significance or category remains uncertain", ()),
}
DOMESTIC = (
    "india",
    "indian",
    "nse",
    "bse",
    "nifty",
    "sensex",
    "rbi",
    "sebi",
    "rupee",
    "inr",
    "dalal street",
    "reserve bank of india",
    "union budget",
    "gst",
    "india inc",
    "fii",
    "dii",
)
FINANCIAL = (
    "stock",
    "stocks",
    "shares",
    "equities",
    "markets",
    "market",
    "bonds",
    "investment",
    "listed",
    "investors",
    "capital",
    "interest rates",
    "monetary policy",
    "trading",
    "earnings",
    "inflation",
    "gdp",
    "tax",
    "credit",
    "bank",
    "banks",
    "rupee",
    "nifty",
    "sensex",
    "fii",
    "dii",
    "capital markets",
    "securities",
)
TRANSMISSION = (
    "crude oil",
    "brent",
    "oil prices",
    "oil supply",
    "federal reserve",
    "treasury yields",
    "us dollar",
    "dollar index",
    "tariffs",
    "trade restrictions",
    "export controls",
    "technology demand",
    "semiconductor demand",
    "commodity prices",
    "supply disruption",
    "foreign inflows",
    "capital flows",
    "opec",
)
PROMOTION = ("sponsored", "advertorial", "paid promotion", "affiliate links", "betting odds")
IMPACT = (
    "rate cut",
    "rate hike",
    "repo rate",
    "federal reserve",
    "union budget",
    "tax hike",
    "tariffs",
    "export controls",
    "crude oil",
    "merger",
    "profit warning",
    "net profit",
    "gdp",
    "supply disruption",
    "capital flows",
    "adjudication order",
)
ORGANIZATIONS = (
    "rbi",
    "reserve bank of india",
    "sebi",
    "federal reserve",
    "nse",
    "bse",
    "opec",
    "reliance",
    "infosys",
    "tcs",
    "hdfc bank",
    "state bank of india",
    "tata motors",
)
STOP = set(
    "a an and as at by for from has in into is of on or over the to up with after says".split()
)
CREDIBILITY = {1: 100, 2: 80, 3: 60, 4: 25}
UP_CUES = frozenset({"raises", "raise", "hikes", "hike", "rises", "rose", "surges", "gains"})
DOWN_CUES = frozenset({"cuts", "cut", "lowers", "lower", "falls", "fell", "drops", "declines"})


def normalized(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def find_terms(content: str, rules: tuple[str, ...]) -> tuple[str, ...]:
    padded = f" {content} "
    return tuple(term for term in rules if f" {normalized(term)} " in padded)


def categories() -> list[CategoryInfo]:
    return [CategoryInfo(category=name, description=rule[0]) for name, rule in CATEGORIES.items()]


@dataclass(frozen=True)
class Features:
    title: str
    words: frozenset[str]
    excerpt_words: frozenset[str]
    numbers: frozenset[str]
    orgs: frozenset[str]
    actions: frozenset[str]
    labels: tuple[Category, ...]
    impact: tuple[str, ...]
    relevance: int
    reason: str


def classify(article: Article, overrides: dict[Category, tuple[str, ...]]) -> Features:
    title, excerpt = normalized(article.title), normalized(article.excerpt or "")
    content = f"{title} {excerpt}".strip()
    order = {}
    for index, (category, (_, rules)) in enumerate(CATEGORIES.items()):
        if category == "other":
            continue
        chosen = overrides.get(category, rules)
        matches = find_terms(content, chosen)
        if matches:
            order[category] = (-(len(matches) + len(find_terms(title, chosen))), index)
    labels = tuple(sorted(order, key=order.__getitem__)) or ("other",)
    domestic, channel = find_terms(content, DOMESTIC), find_terms(content, TRANSMISSION)
    financial = labels != ("other",) or bool(find_terms(content, FINANCIAL))
    if find_terms(content, PROMOTION):
        relevance, reason = 0, "promotional"
    elif domestic and financial:
        relevance, reason = 95, f"Indian financial context ({domestic[0]})"
    elif (
        article.source_quality_tier == 1
        and article.publisher_domain
        in {
            "rbi.org.in",
            "sebi.gov.in",
            "pib.gov.in",
            "nseindia.com",
            "nseindia.in",
            "bseindia.com",
        }
        and financial
    ):
        relevance, reason = 90, "Indian official source with financial relevance"
    elif channel and financial:
        relevance, reason = 65, f"Global transmission channel ({channel[0]})"
    else:
        relevance, reason = 0, "no_indian_market_link"
    words = frozenset(title.split()) - STOP
    actions = frozenset(
        action for action, cues in (("up", UP_CUES), ("down", DOWN_CUES)) if words & cues
    )
    return Features(
        title,
        words,
        frozenset(excerpt.split()) - STOP,
        frozenset(re.findall(r"\b\d+(?:[.,]\d+)?\b", article.title)),
        frozenset(find_terms(title, ORGANIZATIONS)),
        actions,
        labels,
        find_terms(content, IMPACT),
        relevance,
        reason,
    )


def overlap(left: frozenset[str], right: frozenset[str]) -> float:
    return len(left & right) / len(left | right) if left and right else 0


@dataclass(frozen=True)
class Candidate:
    article: Article
    features: Features


def best(candidate: Candidate) -> tuple[int, int, int, int, str, str]:
    article = candidate.article
    return (
        0 if article.timestamp_provenance in {"publisher_rss", "publisher_atom"} else 1,
        0 if article.original_url else 1,
        article.source_quality_tier,
        0 if article.excerpt else 1,
        article.article_id,
        article.title,
    )


def link_match(a: Article, b: Article) -> bool:
    return bool(
        a.canonical_url
        and a.canonical_url == b.canonical_url
        or a.original_url
        and a.original_url == b.original_url
        or a.publisher_domain
        and a.publisher_domain == b.publisher_domain
        and a.publisher_article_id
        and a.publisher_article_id == b.publisher_article_id
        or {
            (e.provider, e.provider_article_id)
            for e in a.discoveries
            if e.provider_article_id and e.provider == "google_rss"
        }
        & {
            (e.provider, e.provider_article_id)
            for e in b.discoveries
            if e.provider_article_id and e.provider == "google_rss"
        }
        or {e.discovery_url for e in a.discoveries if e.discovery_url}
        & {e.discovery_url for e in b.discoveries if e.discovery_url}
    )


def duplicate(left: Candidate, right: Candidate) -> bool:
    a, b = left.article, right.article
    if link_match(a, b):
        return True
    x, y = left.features, right.features
    if (
        not a.published_at
        or not b.published_at
        or abs(a.published_at - b.published_at) > timedelta(hours=12)
    ):
        return False
    if (x.numbers and y.numbers and x.numbers != y.numbers) or (
        x.actions and y.actions and x.actions.isdisjoint(y.actions)
    ):
        return False
    same_publisher = bool(a.publisher_domain and a.publisher_domain == b.publisher_domain)
    if x.title == y.title and min(len(x.words), len(y.words)) >= (3 if same_publisher else 5):
        return True
    word_score = overlap(x.words, y.words)
    excerpt_score = overlap(x.excerpt_words, y.excerpt_words)
    return same_publisher and word_score >= 0.86 or word_score >= 0.66 and excerpt_score >= 0.90


def related(left: Candidate, right: Candidate) -> bool:
    a, b = left.article.published_at, right.article.published_at
    assert a is not None and b is not None
    if abs(a - b) > timedelta(hours=16):
        return False
    x, y = left.features, right.features
    labels = (set(x.labels) & set(y.labels)) - {"other"}
    if not labels or (x.numbers and y.numbers and not (x.numbers & y.numbers)):
        return False
    if x.orgs and y.orgs and not (x.orgs & y.orgs):
        return False
    if x.actions and y.actions and x.actions.isdisjoint(y.actions):
        return False
    common = x.words & y.words
    if len(common) < 4:
        return False
    title_score = overlap(x.words, y.words)
    excerpt_score = overlap(x.excerpt_words, y.excerpt_words)
    return title_score >= 0.62 or (
        title_score >= 0.43
        and (excerpt_score >= 0.55 or bool(x.orgs & y.orgs and len(common) >= 5))
    )


def merge(group: list[Candidate], extra: list[Article]) -> Candidate:
    first = group[0]
    article = first.article
    discoveries = {
        (item.provider, item.source_id, item.discovery_url, item.provider_article_id): item
        for candidate in [*(entry.article for entry in group), *extra]
        for item in candidate.discoveries
    }
    proof = tuple(
        sorted(
            discoveries.values(),
            key=lambda item: (
                item.provider,
                item.source_id,
                item.discovery_url or "",
                item.provider_article_id or "",
            ),
        )
    )
    # Prefer the primary representation's identity and date; enrich a missing excerpt only
    # from the same publisher so evidence keeps its attribution.
    excerpt = article.excerpt or next(
        (
            entry.article.excerpt
            for entry in group
            if entry.article.excerpt and entry.article.publisher_domain == article.publisher_domain
        ),
        None,
    )
    return Candidate(
        article.model_copy(update={"discoveries": proof, "excerpt": excerpt}), first.features
    )


def correlate(discovery: Article, candidate: Candidate) -> bool:
    article = candidate.article
    if link_match(discovery, article):
        return True
    seen = next((row.seen_at for row in discovery.discoveries if row.seen_at is not None), None)
    return bool(
        seen
        and article.published_at
        and abs(seen - article.published_at) <= timedelta(hours=24)
        and discovery.publisher_domain
        and discovery.publisher_domain == article.publisher_domain
        and normalized(discovery.title) == candidate.features.title
        and len(candidate.features.words) >= 4
    )


def deduplicate(
    accepted: list[Candidate],
    uncertain: list[Article],
) -> tuple[list[Candidate], int]:
    groups: list[list[Candidate]] = []
    for candidate in sorted(accepted, key=best):
        for group in groups:
            if all(duplicate(candidate, item) for item in group):
                group.append(candidate)
                break
        else:
            groups.append([candidate])
    attached: dict[int, list[Article]] = {}
    for discovery in uncertain:
        matches = [
            index
            for index, group in enumerate(groups)
            if any(correlate(discovery, item) for item in group)
        ]
        if len(matches) == 1:
            attached.setdefault(matches[0], []).append(discovery)
    return (
        [merge(group, attached.get(index, [])) for index, group in enumerate(groups)],
        sum(len(rows) for rows in attached.values()),
    )


def independent_sources(group: list[Candidate]) -> int:
    sources = set()
    wires = {"reuters", "pti", "associated press", "ani", "bloomberg"}
    for item in group:
        article = item.article
        if not article.publisher_domain or article.source_quality_tier == 4:
            continue
        excerpt = normalized(article.excerpt or "")
        attribution = next(
            (
                wire
                for wire in sorted(wires)
                if (
                    excerpt.startswith(f"{wire} ")
                    or f" by {wire} " in f" {excerpt} "
                    or (article.publisher or "").casefold() == wire
                )
            ),
            None,
        )
        sources.add(f"wire:{attribution}" if attribution else article.publisher_domain)
    return len(sources)


def event(
    group: list[Candidate],
    start: datetime,
    end: datetime,
    weights: NewsWeights,
) -> Event:
    ordered = sorted(group, key=best)
    representative = ordered[0]
    labels = Counter(label for item in group for label in item.features.labels if label != "other")
    precedence = list(CATEGORIES)
    ordered_labels = sorted(labels, key=lambda label: (-labels[label], precedence.index(label)))
    primary: Category = ordered_labels[0] if ordered_labels else "other"
    times = sorted(item.article.published_at for item in group if item.article.published_at)
    most_relevant = max(group, key=lambda item: item.features.relevance)
    triggers = sorted({term for item in group for term in item.features.impact})
    sources = independent_sources(group)
    top_tier = min(item.article.source_quality_tier for item in group)
    scores = Scores(
        financial_impact=min(100, (50 if primary != "other" else 30) + 12 * len(triggers)),
        india_relevance=most_relevant.features.relevance,
        source_credibility=CREDIBILITY[top_tier],
        recency=round(100 * (times[-1] - start).total_seconds() / (end - start).total_seconds(), 4),
        corroboration=min(100, 25 * max(0, sources - 1)),
    )
    score = round(
        sum(value * getattr(weights, key) for key, value in scores.model_dump().items()), 4
    )
    urls = {
        url
        for item in ordered
        for url in (
            item.article.original_url or item.article.canonical_url,
            *(discovery.discovery_url for discovery in item.article.discoveries),
            *(discovery.source_url for discovery in item.article.discoveries),
        )
        if url
    }
    ids = tuple(sorted(item.article.article_id for item in group))
    return Event(
        event_id=stable_id("event", primary, ids[0]),
        headline=representative.article.title,
        excerpt=next((item.article.excerpt for item in ordered if item.article.excerpt), None),
        primary_category=primary,
        secondary_categories=tuple(ordered_labels[1:]),
        earliest_published_at=times[0],
        latest_published_at=times[-1],
        article_ids=ids,
        source_urls=tuple(sorted(urls)),
        independent_sources=sources,
        discovery_providers=tuple(
            sorted({row.provider for item in group for row in item.article.discoveries})
        ),
        scores=scores,
        impact_score=score,
        explanation=(
            "Impact cues: "
            + (", ".join(triggers) if triggers else "none beyond the category baseline"),
            most_relevant.features.reason,
            f"Best evidence tier: {top_tier}",
            f"Recency within the publication window: {scores.recency:.2f}/100",
            f"Independent publisher or wire identities: {sources}",
        ),
    )


def rank_events(
    articles: list[Candidate],
    start: datetime,
    end: datetime,
    weights: NewsWeights,
) -> list[Event]:
    groups: list[list[Candidate]] = []
    for candidate in sorted(
        articles, key=lambda item: (item.article.published_at, item.article.article_id)
    ):
        for group in groups:
            if all(related(candidate, item) for item in group):
                group.append(candidate)
                break
        else:
            groups.append([candidate])
    events = [event(group, start, end, weights) for group in groups]
    return sorted(
        events,
        key=lambda item: (
            -item.impact_score,
            -item.latest_published_at.timestamp(),
            item.event_id,
        ),
    )

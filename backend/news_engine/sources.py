"""Approved news destinations and the bounded query plan."""

from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from backend.schemas.news import Provider, Tier

GOOGLE = "https://news.google.com/rss/search"
GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"
GOOGLE_QUERIES = (
    "Indian stock market NSE OR BSE",
    "RBI monetary policy OR rupee OR FII OR DII",
    "India earnings OR quarterly results",
    "India companies major order OR acquisition OR merger",
    "India government policy tax OR SEBI regulation",
    "Federal Reserve interest rates OR crude oil India markets",
    "India trade tariffs geopolitics OR commodities",
    "India banking OR IT OR auto OR pharma sector stocks",
)
GDELT_QUERIES = (
    '("Federal Reserve" OR "crude oil" OR "interest rates" OR "US dollar") sourcelang:english',
    '("trade tariffs" OR "supply disruptions" OR "semiconductor demand") sourcelang:english',
)
FeedId = Literal["mint_markets", "rbi_press", "sebi_rss", "pib_press"]


@dataclass(frozen=True)
class Feed:
    source_id: FeedId
    publisher: str
    url: str
    domain: str
    category: Literal["financial", "official"]
    tier: Tier
    usage: str
    enabled: bool = True
    excerpts: bool = True
    verified_on: str | None = "2026-12-02"


FEEDS: dict[FeedId, Feed] = {
    "mint_markets": Feed(
        "mint_markets",
        "Mint",
        "https://www.livemint.com/rss/markets",
        "livemint.com",
        "financial",
        2,
        "Personal newsreader use. Headlines and links only.",
        excerpts=False,
    ),
    "rbi_press": Feed(
        "rbi_press",
        "Reserve Bank of India",
        "https://rbi.org.in/pressreleases_rss.xml",
        "rbi.org.in",
        "official",
        1,
        "Public press releases for private research and attribution.",
    ),
    "sebi_rss": Feed(
        "sebi_rss",
        "Securities and Exchange Board of India",
        "https://www.sebi.gov.in/sebirss.xml",
        "sebi.gov.in",
        "official",
        1,
        "Public disclosures for private research and attribution.",
    ),
    "pib_press": Feed(
        "pib_press",
        "Press Information Bureau",
        "https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=1",
        "pib.gov.in",
        "official",
        1,
        "English feed redirected to a different locale.",
        enabled=False,
        verified_on=None,
    ),
}

TIERS: dict[str, Tier] = {
    **{feed.domain: feed.tier for feed in FEEDS.values()},
    "nseindia.com": 1,
    "nseindia.in": 1,
    "bseindia.com": 1,
    "federalreserve.gov": 1,
    "finance.gov.in": 1,
    "economictimes.indiatimes.com": 2,
    "moneycontrol.com": 2,
    "business-standard.com": 2,
    "financialexpress.com": 2,
    "thehindubusinessline.com": 2,
    "reuters.com": 2,
    "bloomberg.com": 2,
    "cnbc.com": 2,
    "ft.com": 2,
    "cnbctv18.com": 2,
    "ndtvprofit.com": 2,
    "thehindu.com": 3,
    "indianexpress.com": 3,
    "indiatimes.com": 3,
    "bbc.com": 3,
    "apnews.com": 3,
    "hindustantimes.com": 3,
    "ndtv.com": 3,
}


def domain_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def publisher_domain(host: str | None, tiers: dict[str, Tier]) -> str | None:
    if host is None:
        return None
    for domain in sorted(tiers, key=lambda item: (-len(item), item)):
        if domain_matches(host, domain):
            return domain
    return host.removeprefix("www.")


def approved_routes() -> frozenset[tuple[str, str]]:
    urls = (GOOGLE, GDELT, *(feed.url for feed in FEEDS.values() if feed.enabled))
    return frozenset((urlsplit(url).netloc, urlsplit(url).path) for url in urls)


CAPABILITIES: dict[Provider, tuple[str, ...]] = {
    "google_rss": ("unofficial_rss_search", "feed_publication_claim", "redirect_link"),
    "publisher_rss": ("rss_and_atom", "conditional_http", "publisher_publication_claim"),
    "gdelt": ("doc_artlist_json", "seen_timestamp", "cross_provider_provenance"),
}

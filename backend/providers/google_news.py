"""Unofficial Google News RSS discovery."""

from datetime import datetime
from urllib.parse import urlsplit

from backend.config import Settings
from backend.news_engine.base import Job, normalize, safe_link
from backend.news_engine.sources import GOOGLE, domain_matches
from backend.news_engine.transport import DiscoveryError
from backend.providers.rss import text, xml_feed
from backend.schemas.news import Article, Provider, Tier


class GoogleNews:
    name: Provider = "google_rss"

    def plan(self, settings: Settings, hours: int) -> list[Job]:
        queries = list(dict.fromkeys(settings.news_google_queries))[
            : settings.news_google_max_queries
        ]
        return [
            Job(
                self.name,
                f"google_{index}",
                GOOGLE,
                10,
                query,
                (("q", f"{query} when:1d"), ("hl", "en-IN"), ("gl", "IN"), ("ceid", "IN:en")),
            )
            for index, query in enumerate(queries, 1)
        ]

    def parse(
        self,
        job: Job,
        body: bytes,
        content_type: str,
        retrieved_at: datetime,
        tiers: dict[str, Tier],
    ) -> tuple[Article, ...]:
        rows, atom = xml_feed(body, content_type)
        if atom:
            raise DiscoveryError("unexpected_google_format", "invalid_response")
        articles = []
        for row in rows[: job.limit]:
            source = row.find("source")
            publisher = text(row, "source")
            source_url = safe_link(source.get("url")) if source is not None else None
            href = safe_link(text(row, "link"))
            source_host = urlsplit(source_url).hostname if source_url else None
            link_host = urlsplit(href).hostname if href else None
            redirect = bool(link_host and domain_matches(link_host, "news.google.com"))
            title = text(row, "title")
            if title and publisher and title.endswith(f" - {publisher}"):
                title = title[: -(len(publisher) + 3)]
            host = source_host if redirect else link_host
            if host and domain_matches(host, "news.google.com"):
                host = None
            description = text(row, "description")
            # Skip Google bundles and honor Mint's headline-only personal feed usage.
            if (description and description.casefold().count("<a") > 1) or (
                host and domain_matches(host, "livemint.com")
            ):
                description = None
            articles.append(
                normalize(
                    job,
                    retrieved_at,
                    tiers,
                    title=title,
                    href=href,
                    publisher=publisher,
                    publisher_host=host,
                    published=text(row, "pubDate"),
                    guid=text(row, "guid"),
                    excerpt=description,
                    timestamp_source="google_rss",
                    url_source="google_redirect" if redirect else "google_reported",
                )
            )
        return tuple(articles)

"""GDELT DOC ArticleList metadata discovery."""

import json
from datetime import UTC, datetime
from urllib.parse import urlsplit

from backend.config import Settings
from backend.news_engine.base import Job, normalize, safe_link
from backend.news_engine.sources import GDELT
from backend.news_engine.transport import DiscoveryError
from backend.schemas.news import Article, Provider, Tier


class Gdelt:
    name: Provider = "gdelt"

    def plan(self, settings: Settings, hours: int) -> list[Job]:
        queries = list(dict.fromkeys(settings.news_gdelt_queries))[
            : settings.news_gdelt_max_queries
        ]
        return [
            Job(
                self.name,
                f"gdelt_{index}",
                GDELT,
                14,
                query,
                (
                    ("query", query),
                    ("mode", "artlist"),
                    ("format", "json"),
                    ("maxrecords", "14"),
                    ("timespan", f"{hours}h"),
                    ("sort", "datedesc"),
                ),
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
        if content_type != "application/json":
            raise DiscoveryError("unexpected_content_type", "invalid_response")
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            raise DiscoveryError("malformed_json", "invalid_response") from None
        if not isinstance(data, dict) or not isinstance(data.get("articles"), list):
            raise DiscoveryError("unexpected_gdelt_schema", "invalid_response")
        articles = []
        for raw in data["articles"][: job.limit]:
            row = raw if isinstance(raw, dict) else {}
            href = safe_link(row.get("url"))
            seen_at = None
            seen = row.get("seendate")
            if isinstance(seen, str) and len(seen) == 16:
                try:
                    seen_at = datetime.strptime(seen, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
                except ValueError:
                    pass
            articles.append(
                normalize(
                    job,
                    retrieved_at,
                    tiers,
                    title=row.get("title"),
                    href=href,
                    publisher_host=urlsplit(href).hostname if href else None,
                    seen=seen_at,
                    url_source="gdelt_reported",
                )
            )
        return tuple(articles)

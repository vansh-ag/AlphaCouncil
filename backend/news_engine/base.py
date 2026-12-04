"""Provider-independent discovery contracts and normalization helpers."""

import hashlib
import ipaddress
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from backend.config import Settings
from backend.news_engine.sources import publisher_domain
from backend.schemas.news import Article, Discovery, Provider, PublicationSource, Tier, URLSource

TRACKING = {"gclid", "dclid", "fbclid", "msclkid", "mc_cid", "mc_eid", "igshid"}


@dataclass(frozen=True)
class Job:
    provider: Provider
    source_id: str
    url: str
    limit: int
    query: str | None = None
    params: tuple[tuple[str, str], ...] = ()

    @property
    def request_url(self) -> str:
        return str(httpx.URL(self.url, params=self.params)) if self.params else self.url


class NewsProvider(Protocol):
    name: Provider

    def plan(self, settings: Settings, hours: int) -> list[Job]: ...

    def parse(
        self,
        job: Job,
        body: bytes,
        content_type: str,
        retrieved_at: datetime,
        tiers: dict[str, Tier],
    ) -> tuple[Article, ...]: ...


class _PlainText(HTMLParser):
    _ignored = {"script", "style", "template", "iframe"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hidden: list[str] = []
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._ignored:
            self.hidden.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def plain_text(raw: object, limit: int) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    parser = _PlainText()
    try:
        parser.feed(raw[:8192])
        parser.close()
    except (AssertionError, ValueError):
        return None
    # This is plain text. Strip residual escaped markup delimiters and bidi/control characters.
    safe = "".join(
        char
        for char in " ".join(parser.parts)
        if (char.isprintable() or char.isspace()) and char not in "<>"
    )
    return " ".join(safe.split())[:limit].strip() or None


def safe_link(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if (
        not value
        or len(value) > 2048
        or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in '\\<>"' for c in value)
    ):
        return None
    try:
        url = urlsplit(value)
        host = url.hostname
        if (
            url.scheme not in {"https", "http"}
            or not host
            or "." not in host
            or url.username is not None
            or url.password is not None
            or url.port not in (None, 80, 443)
            or host.endswith((".local", ".localhost", ".internal"))
            or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host)
        ):
            return None
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if host.rsplit(".", 1)[-1].isdigit() or host.startswith("0x"):
                return None
        else:
            if not address.is_global or address.is_multicast:
                return None
        return value
    except ValueError:
        return None


def canonical_link(url: str | None) -> str | None:
    if url is None:
        return None
    parsed = urlsplit(url)
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.casefold().startswith("utm_") and key.casefold() not in TRACKING
    ]
    host = parsed.hostname
    if parsed.port is not None and (parsed.scheme, parsed.port) not in {
        ("http", 80),
        ("https", 443),
    }:
        host = f"{host}:{parsed.port}"
    return urlunsplit((parsed.scheme, host, parsed.path or "/", urlencode(query), ""))


def parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 80:
        return None
    raw = value.strip()
    try:
        if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", raw):
            stamp = datetime.fromisoformat(raw)
        else:
            # Some email time zones such as '-0000' intentionally mean unknown.
            if not re.search(r"(?:[+-]\d{4}|GMT|UTC|UT|Z)$", raw, re.IGNORECASE):
                return None
            stamp = parsedate_to_datetime(raw)
        return stamp.astimezone(UTC) if stamp.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def stable_id(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]


def normalize(
    job: Job,
    retrieved_at: datetime,
    tiers: dict[str, Tier],
    *,
    title: object,
    href: object,
    publisher: object = None,
    publisher_host: str | None = None,
    guid: object = None,
    excerpt: object = None,
    published: object = None,
    modified: object = None,
    seen: datetime | None = None,
    timestamp_source: PublicationSource | None = None,
    url_source: URLSource,
) -> Article:
    title_text = plain_text(title, 300) or ""
    safe = safe_link(href)
    domain = publisher_domain(publisher_host, tiers)
    article_guid = plain_text(guid, 256)
    original = safe if url_source == "publisher_feed" else None
    canonical = canonical_link(safe) if url_source != "google_redirect" else None
    published_at = parse_timestamp(published)
    provenance = timestamp_source if published_at is not None else None
    publication_status = (
        "dated"
        if published_at
        else "discovery_only"
        if job.provider == "gdelt"
        else "invalid"
        if published
        else "missing"
    )
    if domain and article_guid and url_source == "publisher_feed":
        identity = ("publisher", domain, article_guid)
    elif canonical:
        identity = ("url", canonical)
    elif safe:
        identity = ("discovery", safe)
    else:
        identity = (
            "title",
            domain or "",
            title_text.casefold(),
            published_at.isoformat() if published_at else "",
        )
    return Article(
        article_id=stable_id(*identity),
        title=title_text,
        excerpt=plain_text(excerpt, 240),
        original_url=original,
        canonical_url=canonical,
        publisher=plain_text(publisher, 100),
        publisher_domain=domain,
        publisher_article_id=article_guid if original else None,
        source_quality_tier=tiers.get(domain, 4) if domain else 4,
        published_at=published_at,
        modified_at=parse_timestamp(modified),
        timestamp_provenance=provenance,
        publication_status=publication_status,
        discoveries=(
            Discovery(
                provider=job.provider,
                source_id=job.source_id,
                source_url=job.request_url,
                discovery_url=safe,
                query=job.query,
                retrieved_at=retrieved_at,
                seen_at=seen,
                provider_article_id=article_guid,
                published_at=published_at,
                timestamp_provenance=provenance,
                url_provenance=url_source,
            ),
        ),
    )

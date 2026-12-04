"""RSS/Atom parsing and the approved direct feed adapter."""

from datetime import datetime
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree as ET

from backend.config import Settings
from backend.news_engine.base import Job, normalize, safe_link
from backend.news_engine.sources import FEEDS, domain_matches
from backend.news_engine.transport import DiscoveryError
from backend.schemas.news import Article, Provider, Tier

XML_TYPES = {"application/rss+xml", "application/atom+xml", "application/xml", "text/xml"}


def xml_feed(body: bytes, content_type: str) -> tuple[list[ET.Element], bool]:
    if content_type not in XML_TYPES:
        raise DiscoveryError("unexpected_content_type", "invalid_response")
    try:
        xml = body.decode("utf-8-sig")
        lowered = xml.casefold()
        if "<!doctype" in lowered or "<!entity" in lowered:
            raise DiscoveryError("xml_document_type_forbidden", "invalid_response")
        root = ET.fromstring(xml)
    except (ValueError, ET.ParseError, RecursionError):
        raise DiscoveryError("malformed_xml", "invalid_response") from None
    if root.tag == "rss" and (channel := root.find("channel")) is not None:
        return channel.findall("item"), False
    if root.tag == "{http://www.w3.org/2005/Atom}feed":
        return root.findall("{http://www.w3.org/2005/Atom}entry"), True
    raise DiscoveryError("not_a_feed", "invalid_response")


def text(row: ET.Element, name: str) -> str | None:
    node = row.find(f"{{*}}{name}")
    return "".join(node.itertext()) if node is not None else None


def entry_link(row: ET.Element, atom: bool) -> str | None:
    if atom:
        for link in row.findall("{*}link"):
            if link.get("rel", "alternate") == "alternate" and link.get("href"):
                return link.get("href")
        return None
    return text(row, "link")


class PublisherRSS:
    name: Provider = "publisher_rss"

    def plan(self, settings: Settings, hours: int) -> list[Job]:
        feeds = [FEEDS[key] for key in dict.fromkeys(settings.news_feeds) if FEEDS[key].enabled]
        return [
            Job(self.name, feed.source_id, feed.url, 12)
            for feed in feeds[: settings.news_publisher_max_feeds]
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
        feed = FEEDS[job.source_id]
        articles = []
        for row in rows[: job.limit]:
            link = entry_link(row, atom)
            try:
                safe = safe_link(urljoin(feed.url, link)) if link else None
            except ValueError:
                safe = None
            if safe and not domain_matches(urlsplit(safe).hostname or "", feed.domain):
                safe = None
            articles.append(
                normalize(
                    job,
                    retrieved_at,
                    tiers,
                    title=text(row, "title"),
                    href=safe,
                    publisher=feed.publisher,
                    publisher_host=feed.domain,
                    guid=text(row, "id" if atom else "guid"),
                    excerpt=text(row, "summary" if atom else "description")
                    if feed.excerpts
                    else None,
                    published=text(row, "published" if atom else "pubDate"),
                    modified=text(row, "updated"),
                    timestamp_source="publisher_atom" if atom else "publisher_rss",
                    url_source="publisher_feed",
                )
            )
        return tuple(articles)

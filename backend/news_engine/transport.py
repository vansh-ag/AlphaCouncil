"""Public HTTPS transport, DNS pinning and per-run request accounting."""

import asyncio
import ipaddress
import logging
import random
import socket
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic
from urllib.parse import urljoin, urlsplit

import httpx

from backend.market_data.cache import TTLCache
from backend.news_engine.sources import approved_routes
from backend.schemas.news import Health, Provider, SourceDiagnostic

LOG = logging.getLogger(__name__)
MAX_BODY = 1024 * 1024
MAX_REDIRECTS = 2
PROVIDER_INTERVAL = {"google_rss": 0.6, "publisher_rss": 0.8, "gdelt": 6.0}
PROVIDER_CONCURRENCY = {"google_rss": 2, "publisher_rss": 2, "gdelt": 1}
AGENT = "AlphaCouncil/0.1 (private research feed reader)"


class DiscoveryError(Exception):
    def __init__(
        self,
        code: str,
        health: Health = "temporarily_unavailable",
        *,
        retryable: bool = False,
        retry_after: float = 0,
    ) -> None:
        self.code = code
        self.health = health
        self.retryable = retryable
        self.retry_after = retry_after
        super().__init__(code)


def checked_url(value: str) -> httpx.URL:
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or (parsed.hostname, parsed.path) not in approved_routes()
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
            or parsed.fragment
            or any(char.isspace() or ord(char) < 32 for char in value)
        ):
            raise ValueError
        return httpx.URL(value)
    except (ValueError, httpx.InvalidURL):
        raise DiscoveryError("unapproved_destination", "invalid_response") from None


async def public_address(host: str) -> str:
    try:
        records = await asyncio.get_running_loop().getaddrinfo(
            host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
        )
    except OSError:
        raise DiscoveryError("dns_failure", retryable=True) from None
    addresses = {ipaddress.ip_address(record[4][0]) for record in records}
    if not addresses or any(
        not addr.is_global or addr.is_multicast or addr.is_reserved or addr.is_link_local
        for addr in addresses
    ):
        raise DiscoveryError("non_public_destination", "invalid_response")
    # Prefer IPv4 on local Windows environments and pin the checked address for HTTPS.
    return str(min(addresses, key=lambda addr: (addr.version, int(addr))))


class PublicTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.addresses = TTLCache[str, str](16, 60)
        self.pools = {
            host: httpx.AsyncHTTPTransport(
                trust_env=False, limits=httpx.Limits(max_connections=3, max_keepalive_connections=2)
            )
            for host, _ in approved_routes()
        }

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = checked_url(str(request.url))
        host = url.host
        address, _ = await self.addresses.load(host, lambda: public_address(host))
        pinned = httpx.Request(
            request.method,
            url.copy_with(host=address),
            headers={"Host": host, **{k: v for k, v in request.headers.items() if k != "host"}},
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": host},
        )
        return await self.pools[host].handle_async_request(pinned)

    async def aclose(self) -> None:
        await asyncio.gather(*(pool.aclose() for pool in self.pools.values()))


def news_client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=PublicTransport(),
        timeout=timeout,
        trust_env=False,
        follow_redirects=False,
        headers={"User-Agent": AGENT, "Accept-Encoding": "identity"},
    )


def retry_delay(value: str | None) -> float:
    try:
        if value is None or len(value) > 80:
            return 0
        if value.isascii() and value.isdigit():
            return float(value)
        return max(0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return 0


class RequestBudget:
    def __init__(self, global_limit: int, provider_limits: dict[Provider, int]) -> None:
        self.remaining = global_limit
        self.provider_remaining = provider_limits.copy()

    def dispatch(self, report: SourceDiagnostic, *, retry: bool, redirect: bool) -> None:
        if self.remaining <= 0 or self.provider_remaining[report.provider] <= 0:
            raise DiscoveryError("request_budget_exhausted")
        self.remaining -= 1
        self.provider_remaining[report.provider] -= 1
        report.requests += 1
        report.retries += int(retry)
        report.redirects += int(redirect)


@dataclass(frozen=True)
class Download:
    body: bytes
    headers: httpx.Headers
    not_modified: bool


class NewsHTTP:
    def __init__(self, client: httpx.AsyncClient, concurrency: int, timeout: float) -> None:
        self.client = client
        self.timeout = timeout
        self.global_slots = asyncio.Semaphore(concurrency)
        self.provider_slots = {
            provider: asyncio.Semaphore(size) for provider, size in PROVIDER_CONCURRENCY.items()
        }
        self.rate_locks = {provider: asyncio.Lock() for provider in PROVIDER_INTERVAL}
        self.next_start = dict.fromkeys(PROVIDER_INTERVAL, 0.0)
        self.cooldown = dict.fromkeys(PROVIDER_INTERVAL, 0.0)

    async def _attempt(
        self,
        url: httpx.URL,
        headers: dict[str, str],
        budget: RequestBudget,
        report: SourceDiagnostic,
        *,
        retry: bool,
        redirect: bool,
    ) -> tuple[int, httpx.Headers, bytes]:
        provider = report.provider
        try:
            async with self.provider_slots[provider]:
                async with self.rate_locks[provider]:
                    pause = self.cooldown[provider] - monotonic()
                    if pause > 5:
                        raise DiscoveryError("retry_after_cooldown", "rate_limited")
                    delay = max(pause, self.next_start[provider] - monotonic())
                    if delay > 0:
                        await asyncio.sleep(delay)
                    await self.global_slots.acquire()
                    self.next_start[provider] = monotonic() + PROVIDER_INTERVAL[provider]
                try:
                    budget.dispatch(report, retry=retry, redirect=redirect)
                    async with (
                        asyncio.timeout(self.timeout),
                        self.client.stream(
                            "GET", url, headers=headers, follow_redirects=False
                        ) as response,
                    ):
                        status, response_headers = response.status_code, response.headers
                        if status != 200:
                            if status == 429:
                                cooldown = max(
                                    PROVIDER_INTERVAL[provider],
                                    retry_delay(response_headers.get("Retry-After")),
                                )
                                self.cooldown[provider] = max(
                                    self.cooldown[provider], monotonic() + cooldown
                                )
                            return status, response_headers, b""
                        if (
                            response_headers.get("Content-Encoding", "identity").lower()
                            != "identity"
                        ):
                            raise DiscoveryError("unsupported_content_encoding", "invalid_response")
                        body = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=32 * 1024):
                            if len(body) + len(chunk) > MAX_BODY:
                                raise DiscoveryError("oversized_response", "invalid_response")
                            body.extend(chunk)
                        return status, response_headers, bytes(body)
                finally:
                    self.global_slots.release()
        except (TimeoutError, httpx.TimeoutException):
            raise DiscoveryError("upstream_timeout", retryable=True) from None
        except httpx.DecodingError:
            raise DiscoveryError("invalid_encoding", "invalid_response") from None
        except httpx.RequestError:
            raise DiscoveryError("network_error", retryable=True) from None

    async def fetch(
        self,
        value: str,
        headers: dict[str, str],
        budget: RequestBudget,
        report: SourceDiagnostic,
    ) -> Download:
        url = checked_url(value)
        redirects = retries = 0
        retry_next = redirect_next = False
        while True:
            try:
                status, response_headers, body = await self._attempt(
                    url, headers, budget, report, retry=retry_next, redirect=redirect_next
                )
                retry_next = redirect_next = False
                if status in {200, 304}:
                    return Download(body, response_headers, status == 304)
                if status in {301, 302, 303, 307, 308}:
                    location = response_headers.get("Location")
                    if not location:
                        raise DiscoveryError("missing_redirect_target", "invalid_response")
                    try:
                        target = urljoin(str(url), location)
                    except ValueError:
                        raise DiscoveryError("unsafe_redirect", "invalid_response") from None
                    next_url = checked_url(target)
                    if (
                        redirects >= MAX_REDIRECTS
                        or (next_url.host, next_url.path) != (url.host, url.path)
                        or sorted(next_url.params.multi_items()) != sorted(url.params.multi_items())
                    ):
                        raise DiscoveryError("unsafe_redirect", "invalid_response")
                    url = next_url
                    redirects += 1
                    redirect_next = True
                    continue
                if status == 429:
                    raise DiscoveryError(
                        "rate_limited",
                        "rate_limited",
                        retryable=True,
                        retry_after=retry_delay(response_headers.get("Retry-After")),
                    )
                if status in {500, 502, 503, 504}:
                    raise DiscoveryError(
                        "upstream_unavailable",
                        retryable=True,
                        retry_after=retry_delay(response_headers.get("Retry-After")),
                    )
                if status in {404, 410}:
                    raise DiscoveryError("source_unavailable", "unsupported")
                raise DiscoveryError(
                    "request_denied" if status in {401, 403} else "unexpected_status"
                )
            except DiscoveryError as error:
                LOG.info(
                    "news_source_request_failed",
                    extra={
                        "provider": report.provider,
                        "source_id": report.source_id,
                        "error_code": error.code,
                    },
                )
                if not error.retryable or retries >= 1 or error.retry_after > 5:
                    raise
                retries += 1
                retry_next = True
                delay = 0.25 * 2 ** (retries - 1)
                await asyncio.sleep(max(error.retry_after, random.uniform(delay / 2, delay)))

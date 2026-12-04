"""Configuration status and opt-in, read-only connectivity checks."""

import asyncio
from dataclasses import dataclass, field
from typing import Literal

import httpx
from pydantic import BaseModel, SecretStr

from backend.config import Settings

Provider = Literal["upstox", "tavily", "openai", "gemini"]


class ProviderStatus(BaseModel):
    configured: bool
    connectivity: Literal["not_tested", "connected", "connection_failed"] = "not_tested"
    detail: str


@dataclass(frozen=True)
class Probe:
    url: str
    credential: SecretStr | None
    response_field: str
    response_type: type
    params: dict[str, str] = field(default_factory=dict)
    api_key_header: str = "Authorization"


def provider_probes(settings: Settings) -> dict[Provider, Probe]:
    return {
        "upstox": Probe(
            "https://api.upstox.com/v3/market-quote/ltp",
            settings.upstox_analytics_token,
            "data",
            dict,
            {"instrument_key": "NSE_EQ|INE848E01016"},
        ),
        "tavily": Probe("https://api.tavily.com/usage", settings.tavily_api_key, "key", dict),
        "openai": Probe("https://api.openai.com/v1/models", settings.openai_api_key, "data", list),
        "gemini": Probe(
            "https://generativelanguage.googleapis.com/v1beta/models",
            settings.google_api_key,
            "models",
            list,
            {"pageSize": "1"},
            api_key_header="x-goog-api-key",
        ),
    }


def configuration_status(probe: Probe) -> ProviderStatus:
    configured = probe.credential is not None
    return ProviderStatus(
        configured=configured,
        detail="Configuration only" if configured else "Missing credentials",
    )


async def check_provider(client: httpx.AsyncClient, probe: Probe, timeout: float) -> ProviderStatus:
    if probe.credential is None:
        return configuration_status(probe)

    key = probe.credential.get_secret_value()
    auth = f"Bearer {key}" if probe.api_key_header == "Authorization" else key
    headers = {"Accept": "application/json", probe.api_key_header: auth}

    # Repeat transient failures once. A rate limit ends the check.
    for attempt in range(2):
        try:
            async with asyncio.timeout(timeout):
                response = await client.get(
                    probe.url, params=probe.params, headers=headers, follow_redirects=False
                )
        except (TimeoutError, httpx.TimeoutException):
            detail = "Request timed out"
        except httpx.RequestError:
            detail = "Network error"
        else:
            code = response.status_code
            if response.is_success:
                try:
                    payload = response.json()
                except ValueError:
                    payload = None
                if (
                    isinstance(payload, dict)
                    and "error" not in payload
                    and isinstance(payload.get(probe.response_field), probe.response_type)
                    and payload.get("status") != "error"
                ):
                    return ProviderStatus(
                        configured=True,
                        connectivity="connected",
                        detail=f"Probe accepted (HTTP {code})",
                    )
                detail = "Unexpected provider response"
                break
            if code in {401, 403}:
                detail = f"Authentication or access denied (HTTP {code})"
                break
            if code == 429:
                detail = "Rate limited (HTTP 429)"
                break
            detail = f"Unexpected provider status (HTTP {code})"
            if code < 500:
                break
        if attempt == 0:
            await asyncio.sleep(0.25)

    return ProviderStatus(configured=True, connectivity="connection_failed", detail=detail)


async def check_providers(
    settings: Settings, *, live: bool = False
) -> dict[Provider, ProviderStatus]:
    probes = provider_probes(settings)
    if not live:
        return {name: configuration_status(probe) for name, probe in probes.items()}

    timeout = settings.request_timeout_seconds
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        statuses = await asyncio.gather(
            *(check_provider(client, probe, timeout) for probe in probes.values())
        )
    return dict(zip(probes, statuses, strict=True))

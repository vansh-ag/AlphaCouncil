"""Synthetic REST contracts for both provider adapters."""

import asyncio
import json
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from backend.llm.providers import GeminiAdapter, OpenAIAdapter, ProviderError
from backend.llm.registry import MODELS, estimate_cost
from backend.research.prompts import SCHEMA
from backend.schemas.llm import LLMRequest

OPEN = "gpt-5.4-mini"
GEM = "gemini-3.5-flash-lite"
KEY = SecretStr("synthetic-access-value")


def request(model):
    return LLMRequest(model=model, system="Policy", evidence="Shared input", output_limit=1200)


async def send(adapter, model, transport):
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        return await adapter(client, KEY, 1).generate(request(model), SCHEMA)


@pytest.mark.asyncio
async def test_openai_schema_usage_and_no_double_count():
    def mock(req):
        assert (
            req.url.path == "/v1/responses"
            and req.headers["authorization"] == "Bearer synthetic-access-value"
        )
        body = json.loads(req.content)
        assert body["tools"] == [] and body["store"] is False
        assert body["text"]["format"]["strict"] and body["max_output_tokens"] == 1200
        return httpx.Response(
            200,
            headers={"x-request-id": "req_test"},
            json={
                "status": "completed",
                "model": "gpt-5.4-mini-2026-03-17",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "{}"}]}],
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 60,
                    "total_tokens": 160,
                    "input_tokens_details": {"cached_tokens": 20},
                    "output_tokens_details": {"reasoning_tokens": 25},
                },
            },
        )

    response = await send(OpenAIAdapter, OPEN, mock)
    assert response.output == "{}" and response.request_id == "req_test"
    assert response.usage.reasoning_tokens == 25 and response.usage.billable_output_tokens == 60
    assert response.estimated_cost_usd == Decimal("0.0003315")
    assert "{}" not in response.model_dump_json()


@pytest.mark.asyncio
async def test_gemini_schema_usage_and_separate_thinking_tokens():
    def mock(req):
        assert req.url.path == "/v1beta/interactions"
        assert req.headers["x-goog-api-key"] == "synthetic-access-value"
        assert req.headers["api-revision"] == "2026-05-20"
        body = json.loads(req.content)
        assert body["response_format"]["mime_type"] == "application/json"
        assert body["generation_config"] == {"thinking_level": "minimal", "max_output_tokens": 1200}
        assert body["store"] is False and not body["tools"]
        return httpx.Response(
            200,
            json={
                "id": "interaction_fixture",
                "model": GEM,
                "status": "completed",
                "steps": [
                    {"type": "thought", "content": [{"type": "text", "text": "private"}]},
                    {"type": "model_output", "content": [{"type": "text", "text": "{}"}]},
                ],
                "usage": {
                    "total_input_tokens": 100,
                    "total_output_tokens": 50,
                    "total_thought_tokens": 25,
                    "total_tokens": 175,
                    "total_cached_tokens": 20,
                },
            },
        )

    result = await send(GeminiAdapter, GEM, mock)
    assert result.output == "{}" and result.usage.billable_output_tokens == 75
    assert result.usage.total_tokens == 175 and result.usage.output_tokens == 50
    cost = estimate_cost(MODELS["gemini", GEM].pricing, result.usage, Decimal(".01"))
    assert cost.estimated_usage_usd == Decimal(".0002121") and cost.actual_billed_usd is None


@pytest.mark.parametrize(
    ("status", "data", "expected"),
    [
        (401, {}, "invalid_credentials"),
        (402, {}, "billing_unavailable"),
        (429, {"error": {"code": "insufficient_quota"}}, "quota_exhausted"),
        (429, {}, "rate_limited"),
        (404, {}, "model_unavailable"),
        (503, {}, "upstream_unavailable"),
        (400, {"error": {"details": [{"reason": "API_KEY_INVALID"}]}}, "invalid_credentials"),
    ],
)
@pytest.mark.asyncio
async def test_errors_are_sanitized(status, data, expected):
    data.setdefault("error", {})["message"] = "synthetic-access-value"
    with pytest.raises(ProviderError, match=expected) as caught:
        await send(
            GeminiAdapter,
            GEM,
            lambda _: httpx.Response(status, json=data, headers={"Retry-After": "2"}),
        )
    assert "synthetic-access-value" not in str(caught.value)
    if expected in {"rate_limited", "upstream_unavailable"}:
        assert caught.value.retry_after == 2


@pytest.mark.asyncio
async def test_missing_credentials_unsupported_model_timeout_and_malformed_envelope():
    async def slow(req):
        await asyncio.sleep(0.02)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        with pytest.raises(ProviderError, match="provider_not_configured"):
            await OpenAIAdapter(client, None, 1).probe(OPEN)
        with pytest.raises(ProviderError, match="model_not_allowed"):
            await GeminiAdapter(client, KEY, 1).probe("invented")
        with pytest.raises(ProviderError, match="upstream_timeout"):
            await GeminiAdapter(client, KEY, 0.001).generate(request(GEM), SCHEMA)
    with pytest.raises(ProviderError, match="malformed_response"):
        await send(OpenAIAdapter, OPEN, lambda _: httpx.Response(200, content=b"{broken"))


@pytest.mark.asyncio
async def test_provider_refusal_truncation_and_unknown_usage():
    payload = {
        "status": "completed",
        "model": OPEN,
        "output": [
            {"type": "message", "content": [{"type": "refusal", "refusal": "upstream text"}]}
        ],
    }
    refused = await send(OpenAIAdapter, OPEN, lambda _: httpx.Response(200, json=payload))
    assert refused.error == "safety_refusal" and refused.usage.total_tokens is None
    assert refused.estimated_cost_usd is None and refused.output is None
    truncated = await send(
        GeminiAdapter, GEM, lambda _: httpx.Response(200, json={"status": "incomplete"})
    )
    assert (
        truncated.error == "truncated_output" and "provider_usage_incomplete" in truncated.warnings
    )

"""Independent stateless REST adapters and sanitized transport."""

import asyncio
import json
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import Any, Protocol

import httpx
from pydantic import SecretStr

from backend.llm.registry import MODELS, estimate_cost
from backend.schemas.llm import LLMProvider, LLMRequest, LLMResponse, TokenUsage

MAX_RESPONSE_BYTES = 256_000
RETRYABLE = {"rate_limited", "upstream_unavailable", "upstream_timeout"}


class ProviderError(Exception):
    def __init__(self, code: str, retry_after: float | None = None):
        self.code, self.retry_after = code, retry_after
        super().__init__(code)


class Adapter(Protocol):
    name: LLMProvider
    key: SecretStr | None

    async def probe(self, model: str) -> None: ...
    async def generate(self, request: LLMRequest, schema: dict) -> LLMResponse: ...


def obj(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def objects(value: Any) -> list[dict]:
    return [obj(item) for item in value] if isinstance(value, list) else []


def tokens(value: Any) -> int | None:
    return value if type(value) is int and 0 <= value <= 100_000_000 else None


def retry_after(value: str | None) -> float | None:
    if not value:
        return None
    if value.isascii() and value.isdecimal() and len(value) <= 12:
        return float(value)
    try:
        return max(
            0.0, (parsedate_to_datetime(value).astimezone(UTC) - datetime.now(UTC)).total_seconds()
        )
    except (ValueError, OverflowError, TypeError):
        return None


def upstream_error(status: int, data: dict, delay: float | None) -> ProviderError:
    error = obj(data.get("error"))
    tags = {
        str(error.get("code")),
        str(error.get("type")),
        str(error.get("status")),
        *(str(detail.get("reason")) for detail in objects(error.get("details"))),
    }
    if tags & {"API_KEY_INVALID", "invalid_api_key", "UNAUTHENTICATED"} or status == 401:
        return ProviderError("invalid_credentials")
    if (
        tags & {"billing_not_active", "billing_hard_limit_reached", "BILLING_DISABLED"}
        or status == 402
    ):
        return ProviderError("billing_unavailable")
    if tags & {"insufficient_quota", "quota_exceeded", "QUOTA_EXCEEDED"}:
        return ProviderError("quota_exhausted")
    if status == 404 or tags & {"model_not_found", "unsupported_model"}:
        return ProviderError("model_unavailable")
    if status == 403:
        return ProviderError("provider_access_denied")
    if status == 429:
        return ProviderError("rate_limited", delay)
    if status >= 500:
        return ProviderError("upstream_unavailable", delay)
    return ProviderError("upstream_rejected")


class Transport:
    def __init__(self, client: httpx.AsyncClient, key: SecretStr | None, timeout: float):
        self.client, self.key, self.timeout = client, key, timeout

    def opaque(self, value: Any) -> str | None:
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,180}", value):
            if not self.key or self.key.get_secret_value() not in value:
                return value
        return None

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict,
        payload: dict | None = None,
    ) -> tuple[dict, str | None]:
        try:
            async with (
                asyncio.timeout(self.timeout),
                self.client.stream(
                    method,
                    url,
                    headers=headers,
                    json=payload,
                    timeout=self.timeout,
                    follow_redirects=False,
                ) as response,
            ):
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ProviderError("malformed_response")
                try:
                    data = json.loads(body)
                except (ValueError, RecursionError):
                    data = None
                if not response.is_success:
                    raise upstream_error(
                        response.status_code,
                        obj(data),
                        retry_after(response.headers.get("retry-after")),
                    )
                if not isinstance(data, dict):
                    raise ProviderError("malformed_response")
                return data, self.opaque(response.headers.get("x-request-id"))
        except (TimeoutError, httpx.TimeoutException):
            raise ProviderError("upstream_timeout") from None
        except httpx.RequestError:
            raise ProviderError("upstream_unavailable") from None

    def secret(self) -> str:
        if self.key is None:
            raise ProviderError("provider_not_configured")
        return self.key.get_secret_value()

    def result(
        self,
        name: LLMProvider,
        request: LLMRequest,
        data: dict,
        request_id: str | None,
        start: float,
        usage: TokenUsage,
        output: str,
        finish: str | None,
        error: str | None,
    ) -> LLMResponse:
        model = self.opaque(data.get("model"))
        if (
            model
            and model != request.model
            and not re.fullmatch(
                re.escape(request.model) + r"-(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{3})",
                model,
            )
        ):
            error = "unexpected_response_model"
        if output and self.secret() in output:
            error = "unsafe_response"
        pricing = MODELS[name, request.model].pricing
        cost = estimate_cost(pricing, usage, reserved=0)
        warnings = () if usage.total_tokens is not None else ("provider_usage_incomplete",)
        if model is None:
            warnings += ("actual_model_unreported",)
        return LLMResponse(
            provider=name,
            requested_model=request.model,
            actual_model=model,
            request_id=request_id or self.opaque(data.get("id")),
            finish_reason=finish,
            output=output if not error else None,
            error=error,
            usage=usage,
            latency_ms=int((monotonic() - start) * 1000),
            attempt=1,
            estimated_cost_usd=cost.estimated_usage_usd,
            warnings=warnings,
        )

    @staticmethod
    def require_model(name: LLMProvider, model: str) -> None:
        if (name, model) not in MODELS:
            raise ProviderError("model_not_allowed")


class OpenAIAdapter(Transport):
    name: LLMProvider = "openai"
    base = "https://api.openai.com/v1"

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.secret()}"}

    async def probe(self, model: str) -> None:
        self.require_model(self.name, model)
        data, _ = await self.request("GET", f"{self.base}/models/{model}", headers=self.headers())
        if data.get("id") != model:
            raise ProviderError("model_unavailable")

    async def generate(self, request: LLMRequest, schema: dict) -> LLMResponse:
        self.require_model(self.name, request.model)
        started = monotonic()
        data, request_id = await self.request(
            "POST",
            f"{self.base}/responses",
            headers=self.headers(),
            payload={
                "model": request.model,
                "instructions": request.system,
                "input": request.evidence,
                "store": False,
                "tools": [],
                "reasoning": {"effort": "none"},
                "max_output_tokens": request.output_limit,
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "research",
                        "strict": True,
                        "schema": schema,
                    }
                },
            },
        )
        reported = obj(data.get("usage"))
        billed = tokens(reported.get("output_tokens"))
        usage = TokenUsage(
            input_tokens=tokens(reported.get("input_tokens")),
            output_tokens=billed,
            cached_tokens=tokens(obj(reported.get("input_tokens_details")).get("cached_tokens")),
            reasoning_tokens=tokens(
                obj(reported.get("output_tokens_details")).get("reasoning_tokens")
            ),
            total_tokens=tokens(reported.get("total_tokens")),
            billable_output_tokens=billed,
        )
        parts = [
            part
            for item in objects(data.get("output"))
            if item.get("type") == "message"
            for part in objects(item.get("content"))
        ]
        output = "".join(
            part["text"]
            for part in parts
            if part.get("type") == "output_text" and isinstance(part.get("text"), str)
        )
        status = data.get("status")
        reason = obj(data.get("incomplete_details")).get("reason")
        if any(part.get("type") == "refusal" for part in parts) or reason == "content_filter":
            error, finish = "safety_refusal", "refusal"
        elif status == "incomplete" and reason == "max_output_tokens":
            error, finish = "truncated_output", "max_output_tokens"
        elif status != "completed" or not output:
            error, finish = "malformed_response", "failed"
        else:
            error, finish = None, "completed"
        return self.result(
            self.name, request, data, request_id, started, usage, output, finish, error
        )


class GeminiAdapter(Transport):
    name: LLMProvider = "gemini"
    base = "https://generativelanguage.googleapis.com/v1beta"

    def headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.secret()}

    async def probe(self, model: str) -> None:
        self.require_model(self.name, model)
        data, _ = await self.request("GET", f"{self.base}/models/{model}", headers=self.headers())
        if data.get("name") != f"models/{model}":
            raise ProviderError("model_unavailable")

    async def generate(self, request: LLMRequest, schema: dict) -> LLMResponse:
        self.require_model(self.name, request.model)
        started = monotonic()
        data, request_id = await self.request(
            "POST",
            f"{self.base}/interactions",
            headers={**self.headers(), "Api-Revision": "2026-05-20"},
            payload={
                "model": request.model,
                "system_instruction": request.system,
                "input": request.evidence,
                "store": False,
                "tools": [],
                "generation_config": {
                    "thinking_level": "minimal",
                    "max_output_tokens": request.output_limit,
                },
                "response_format": {
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema,
                },
            },
        )
        reported = obj(data.get("usage"))
        visible = tokens(reported.get("total_output_tokens"))
        thinking = tokens(reported.get("total_thought_tokens"))
        input_count, total = (
            tokens(reported.get("total_input_tokens")),
            tokens(reported.get("total_tokens")),
        )
        billed = visible + thinking if visible is not None and thinking is not None else None
        if (
            billed is None
            and total is not None
            and input_count is not None
            and total >= input_count
        ):
            billed = total - input_count  # Conservative residual for a text-only request.
        usage = TokenUsage(
            input_tokens=input_count,
            output_tokens=visible,
            reasoning_tokens=thinking,
            total_tokens=total,
            cached_tokens=tokens(reported.get("total_cached_tokens")),
            billable_output_tokens=billed,
        )
        parts = [
            part
            for step in objects(data.get("steps"))
            if step.get("type") == "model_output"
            for part in objects(step.get("content"))
        ]
        output = "".join(
            part["text"]
            for part in parts
            if part.get("type") == "text" and isinstance(part.get("text"), str)
        )
        status = data.get("status")
        reason = obj(data.get("error")).get("code")
        if any(part.get("type") == "refusal" for part in parts) or reason in (
            "SAFETY",
            "content_filter",
            "safety",
        ):
            error, finish = "safety_refusal", "refusal"
        elif status == "incomplete":
            error, finish = "truncated_output", "incomplete"
        elif status != "completed" or not output:
            error, finish = "malformed_response", "failed"
        else:
            error, finish = None, "completed"
        return self.result(
            self.name, request, data, request_id, started, usage, output, finish, error
        )

"""Bounded, independent initial research calls over one immutable snapshot."""

import asyncio
import json
from datetime import datetime
from decimal import Decimal
from time import monotonic
from uuid import UUID, uuid4

import httpx
from pydantic import ValidationError

from backend.analytics.service import AnalyticsEngine
from backend.config import Settings
from backend.jobs.context import job_context, run_context
from backend.llm.budget import Ledger, Reservations
from backend.llm.providers import RETRYABLE, Adapter, GeminiAdapter, OpenAIAdapter, ProviderError
from backend.llm.registry import (
    MODELS,
    estimate_cost,
    estimate_input_tokens,
    model_configuration,
    price_request,
    sum_usage,
    supported_models,
)
from backend.market_data.base import IST, MarketDataError
from backend.market_data.cache import TTLCache
from backend.research import evidence, grounding
from backend.research.prompts import (
    REPAIR,
    SCHEMA,
    SCHEMA_TEXT,
    VALIDATION_VERSION,
    VERSION,
    canonical,
    digest,
    prompt,
)
from backend.schemas.llm import (
    CostEstimate,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    ModelCapabilities,
    ProviderInfo,
)
from backend.schemas.research import (
    AgentAnalysis,
    AgentResult,
    EvidenceSnapshot,
    ResearchDiagnostics,
    ResearchRequest,
    ResearchRun,
    Role,
)

ERRORS = {
    "database_required": (503, "Live inference requires the migrated research database"),
    "refresh_rate_limited": (429, "Council refresh requests are limited to one every five seconds"),
    "incompatible_research_run": (409, "Retained openings are incompatible with this council"),
    "invalid_request": (422, "Invalid research request"),
    "access_denied": (403, "Research endpoints require local access"),
    "provider_not_configured": (503, "The selected LLM provider is missing credentials"),
    "model_not_allowed": (422, "The requested model is outside the allowlist"),
    "model_required": (422, "Select an allowed model or configure an allowed default"),
    "live_inference_disabled": (403, "Live inference is disabled in local settings"),
    "budget_exhausted": (429, "The configured research budget cannot cover both agents"),
    "pricing_unverified": (422, "Model pricing or strict output controls are unverified"),
    "research_busy": (409, "Another research run is in progress"),
    "run_not_found": (404, "Research run is unavailable or expired"),
    "snapshot_not_found": (404, "Evidence snapshot is unavailable or expired"),
    "research_timeout": (504, "Stock evidence preparation exceeded the run timeout"),
    "unsafe_evidence": (422, "Evidence contains a configured credential and was withheld"),
}
ROLES: tuple[Role, ...] = ("bull", "bear")


class ResearchError(Exception):
    def __init__(self, code: str, detail: str | None = None):
        self.code = code
        self.status, self.message = ERRORS[code]
        if detail:
            self.message = detail
        super().__init__(self.message)


def decode_object(output: str):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    # Validate the original JSON types. Avoid Pydantic coercion of numeric strings or booleans.
    return json.loads(output, object_pairs_hook=unique)


def decode_analysis(output: str) -> AgentAnalysis:
    raw = decode_object(output)
    if isinstance(raw, dict) and isinstance(raw.get("claims"), list):
        for item in raw["claims"]:
            if (
                isinstance(item, dict)
                and item.get("value") is not None
                and type(item["value"]) not in {int, float}
            ):
                raise ValueError("Numeric claim must be a number")
    return AgentAnalysis.model_validate(raw)


class ResearchEngine:
    def __init__(self, analytics: AnalyticsEngine, client: httpx.AsyncClient, settings: Settings):
        self.analytics, self.settings = analytics, settings
        self.repository = None
        self.audit = None
        self.audit_required = True
        self.adapters: dict[LLMProvider, Adapter] = {
            "gemini": GeminiAdapter(
                client, settings.google_api_key, settings.llm_request_timeout_seconds
            ),
            "openai": OpenAIAdapter(
                client, settings.openai_api_key, settings.llm_request_timeout_seconds
            ),
        }
        self.account: TTLCache[tuple[LLMProvider, str], str] = TTLCache(12, 300)
        self.runs: TTLCache[UUID, ResearchRun] = TTLCache(32, settings.llm_cache_ttl_seconds)
        self.snapshots: TTLCache[str, EvidenceSnapshot] = TTLCache(
            32, settings.llm_cache_ttl_seconds
        )
        self.cache: TTLCache[str, UUID] = TTLCache(32, settings.llm_cache_ttl_seconds)
        self.latest_id: UUID | None = None
        self.reservations = Reservations(settings.llm_daily_budget_usd)
        self.semaphore = asyncio.Semaphore(settings.llm_max_concurrent_requests)
        self.active: tuple[str, asyncio.Task[ResearchRun]] | None = None

    def has_credential(self, text: str) -> bool:
        keys = (
            self.settings.google_api_key,
            self.settings.openai_api_key,
            self.settings.upstox_analytics_token,
            self.settings.tavily_api_key,
            self.settings.langsmith_api_key,
        )
        return any(key and key.get_secret_value() in text for key in keys)

    def configured_model(self, provider: LLMProvider) -> str:
        return (
            self.settings.gemini_default_model
            if provider == "gemini"
            else self.settings.openai_default_model
        )

    def models(self, provider: LLMProvider) -> list[ModelCapabilities]:
        result = []
        for (name, model), caps in MODELS.items():
            if name != provider:
                continue
            listed = self.account.get((provider, model))
            status = (
                "unconfigured"
                if self.adapters[provider].key is None
                else "listed"
                if listed == "listed"
                else "unavailable"
                if listed
                else "not_tested"
            )
            result.append(caps.model_copy(update={"account_status": status}))
        return result

    def providers(self) -> list[ProviderInfo]:
        return [
            ProviderInfo(
                provider=name,
                configured=adapter.key is not None,
                default=name == self.settings.default_llm_provider,
                default_model=default_model,
                supported_models=supported_models(name),
                model_configuration_issue=issue,
                availability=self.models(name)[0].account_status,
                live_inference_enabled=self.settings.llm_enable_live_inference,
            )
            for name, adapter in self.adapters.items()
            for default_model, issue in (model_configuration(name, self.configured_model(name)),)
        ]

    async def check_model(self, provider: LLMProvider, model: str) -> str:
        async def fetch():
            try:
                await self.adapters[provider].probe(model)
            except ProviderError as error:
                return error.code
            return "listed"

        result, _ = await self.account.load(
            (provider, model),
            fetch,
            cache_if=lambda code: code not in RETRYABLE,
        )
        return result

    async def close(self):
        if self.active and not self.active[1].done():
            task = self.active[1]
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def get(self, run_id: UUID | None = None) -> ResearchRun:
        key = run_id or self.latest_id
        result = self.runs.get(key) if key else None
        if result is None:
            raise ResearchError("run_not_found")
        return result

    def snapshot(self, snapshot_id: str) -> EvidenceSnapshot:
        result = self.snapshots.get(snapshot_id)
        if result is None:
            raise ResearchError("snapshot_not_found")
        return result

    async def retained(self, run_id: UUID | None = None) -> ResearchRun:
        if self.repository is not None:
            result = await self.repository.get(ResearchRun, run_id)
            if result is not None:
                return result
        return self.get(run_id)

    async def retained_snapshot(self, snapshot_id: str) -> EvidenceSnapshot:
        if self.repository is not None:
            snapshot = await self.repository.snapshot(snapshot_id)
            if snapshot is not None:
                return snapshot
        return self.snapshot(snapshot_id)

    async def reserve(self, ledger, day, tokens, cost, count=1):
        self.require_inference_database()
        if self.audit is None:
            return self.reservations.reserve(ledger, day, tokens, cost, count)
        return await self.audit.reserve(
            str(run_context.get()),
            job_context.get(),
            ledger,
            day,
            tokens,
            cost,
            count,
            self.settings.llm_daily_budget_usd,
        )

    def require_inference_database(self):
        if self.audit_required and self.audit is None:
            raise ResearchError("database_required")

    async def progress(self, name, stage, **kwargs):
        if self.audit is not None and (job_id := job_context.get()):
            await self.audit.progress(job_id, name, stage, **kwargs)

    def settings_for(self, request: ResearchRequest):
        provider = request.provider or self.settings.default_llm_provider
        configured_model = self.configured_model(provider)
        model = request.model or configured_model or None
        if model and model not in supported_models(provider):
            _, issue = model_configuration(provider, model)
            raise ResearchError("model_not_allowed", issue)
        return provider, model

    async def preview(self, request: ResearchRequest, started_at: datetime | None = None):
        started_at = started_at or datetime.now(IST)
        as_of = request.as_of.astimezone(IST) if request.as_of else started_at
        if as_of > started_at or as_of.year < 1900:
            raise ResearchError("invalid_request")
        try:
            async with asyncio.timeout(self.settings.llm_run_timeout_seconds or 120):
                profile = await self.analytics.profile(
                    request.instrument_key,
                    as_of,
                    "consolidated",
                    request.as_of is not None,
                    request.news_run_id,
                    request.impact_run_id,
                )
        except TimeoutError:
            raise ResearchError("research_timeout") from None
        except MarketDataError:
            raise
        longest = max(
            (prompt(role, request.research_horizon) for role in ROLES),
            key=lambda text: len(text.encode()),
        )
        if self.settings.llm_enable_output_repair:
            longest += REPAIR
        snapshot, body = evidence.build(
            profile,
            self.settings.llm_max_input_tokens_per_agent or 4000,
            longest,
            request.research_horizon,
        )
        if self.has_credential(snapshot.model_dump_json()) or (body and self.has_credential(body)):
            raise ResearchError("unsafe_evidence")
        return snapshot, body

    def _empty(self, role: Role, request: ResearchRequest, error: str, *, abstain=False):
        return AgentResult(
            role=role,
            status="abstained" if abstain else "failed",
            error=error,
            prompt_version=VERSION,
            prompt_hash=digest(prompt(role, request.research_horizon)),
            analysis=AgentAnalysis(
                role=role,
                status="abstained",
                horizon=request.research_horizon,
                summary="Insufficient eligible evidence for bounded research.",
                conviction="insufficient_evidence",
                claims=(),
                missing_information=(),
            )
            if abstain
            else None,
        )

    async def run(self, request: ResearchRequest) -> ResearchRun:
        job_id = job_context.get()
        key = canonical([job_id, request.model_dump(mode="json")])
        if self.active and not self.active[1].done():
            if self.active[0] != key:
                raise ResearchError("research_busy")
            existing = await asyncio.shield(self.active[1])
            return self._cache_status(existing, "coalesced")
        task = asyncio.create_task(self._run(request))
        self.active = key, task

        def release(completed):
            if self.active and self.active[1] is completed:
                self.active = None
            if not completed.cancelled():
                completed.exception()  # Observe failures if a client disconnected.

        task.add_done_callback(release)
        return await task if job_id else await asyncio.shield(task)

    @staticmethod
    def _cache_status(run: ResearchRun, status: str) -> ResearchRun:
        diagnostics = run.diagnostics.model_copy(update={"cache_status": status})
        return run.model_copy(update={"diagnostics": diagnostics})

    async def _run(self, request: ResearchRequest) -> ResearchRun:
        run_id = uuid4()
        run_context.set(run_id)
        started_at = datetime.now(IST)
        deadline = monotonic() + (self.settings.llm_run_timeout_seconds or 120)
        provider, model = self.settings_for(request)
        await self.progress("EVIDENCE_PREPARATION_STARTED", "EVIDENCE")
        snapshot, body = await self.preview(request, started_at)
        await self.progress("EVIDENCE_READY", "EVIDENCE", snapshot=snapshot)
        ledger = Ledger.from_settings(self.settings, request.budget)
        low_evidence = snapshot.sufficiency.status in {"insufficient", "invalid_or_stale"}
        pricing = None
        cache_key = None
        if low_evidence:
            results = [
                self._empty(role, request, snapshot.sufficiency.status, abstain=True)
                for role in ROLES
            ]
        elif body is None:
            results = [
                self._empty(role, request, "required_evidence_exceeds_input_budget")
                for role in ROLES
            ]
        else:
            if self.adapters[provider].key is None:
                raise ResearchError("provider_not_configured")
            if model is None:
                raise ResearchError("model_required")
            if not self.settings.llm_enable_live_inference:
                raise ResearchError("live_inference_disabled")
            self.require_inference_database()
            caps = MODELS[provider, model]
            pricing = caps.pricing
            upper_input = snapshot.estimated_input_tokens
            output_limit = self.settings.llm_max_output_tokens_per_agent
            if (
                pricing is None
                or not caps.strict_budget_compatible
                or output_limit > caps.output_limit
                or upper_input + output_limit > caps.input_limit
            ):
                raise ResearchError("pricing_unverified")
            cache_key = digest(
                canonical(
                    [
                        snapshot.content_hash,
                        provider,
                        model,
                        request.research_horizon,
                        VERSION,
                        VALIDATION_VERSION,
                        [digest(prompt(role, request.research_horizon)) for role in ROLES],
                        digest(SCHEMA_TEXT),
                        pricing.version,
                        output_limit,
                        upper_input,
                        ledger.max_tokens,
                        str(ledger.max_cost),
                        ledger.max_attempts,
                        self.settings.llm_enable_output_repair,
                    ]
                )
            )
            cached_id = self.cache.get(cache_key) if not request.force_refresh else None
            cached = self.runs.get(cached_id) if cached_id else None
            if cached and self.snapshots.get(cached.snapshot_id):
                return self._cache_status(cached, "cached")
            tokens = upper_input + output_limit
            cost = price_request(pricing, upper_input, output_limit)
            if (
                2 * tokens > ledger.max_tokens
                or 2 * cost > ledger.max_cost
                or ledger.max_attempts < 2
            ):
                raise ResearchError("budget_exhausted")
            try:
                async with asyncio.timeout(max(0, deadline - monotonic())):
                    access = await self.check_model(provider, model)
            except TimeoutError:
                access = "upstream_timeout"
            if access != "listed":
                results = [self._empty(role, request, access) for role in ROLES]
            elif not await self.reserve(ledger, datetime.now(IST).date(), 2 * tokens, 2 * cost, 2):
                raise ResearchError("budget_exhausted")
            else:
                results = await self._parallel(
                    provider,
                    model,
                    request,
                    snapshot,
                    body,
                    deadline,
                    ledger,
                    tokens,
                    cost,
                )
        bull, bear = results
        agents_ok = sum(result.status != "failed" for result in results)
        status = (
            "failed"
            if not agents_ok
            else "partial"
            if agents_ok == 1
            else "abstained"
            if all(result.status == "abstained" for result in results)
            else "complete"
        )
        attempts = [item for result in results for item in result.attempts]
        usage = sum_usage([item.usage for item in attempts])
        buckets = {}
        for item in attempts:
            key = f"{item.provider}/{item.actual_model or item.requested_model}"
            buckets.setdefault(key, []).append(item.usage)
        run_cost = (
            estimate_cost(pricing, usage, ledger.cost)
            if pricing
            else CostEstimate(
                reserved_usd=ledger.cost,
                estimated_usage_usd=Decimal(0),
            )
        )
        run = ResearchRun(
            news_run_id=request.news_run_id,
            impact_run_id=request.impact_run_id,
            run_id=run_id,
            security_id=snapshot.security_id,
            provider=provider,
            model=model,
            snapshot_id=snapshot.snapshot_id,
            snapshot_hash=snapshot.content_hash,
            as_of=snapshot.as_of,
            started_at=started_at,
            completed_at=datetime.now(IST),
            status=status,
            bull=bull,
            bear=bear,
            sufficiency=snapshot.sufficiency,
            diagnostics=ResearchDiagnostics(
                total_estimated_tokens=ledger.tokens,
                usage=usage,
                usage_by_model={key: sum_usage(rows) for key, rows in buckets.items()},
                attempts=len(attempts),
                retries=sum(item.purpose == "retry" for item in attempts),
                repairs=sum(item.purpose == "repair" for item in attempts),
                cost=run_cost,
            ),
            warnings=tuple(
                filter(
                    None,
                    (
                        snapshot.truncation,
                        "natural_language_inferences_require_semantic_review",
                        "phase3_candidate_coverage_is_limited",
                    ),
                )
            ),
        )
        if self.repository is not None:
            await self.repository.save(
                run,
                snapshot,
                instrument_key=request.instrument_key,
                horizon=request.research_horizon,
                job_id=job_context.get(),
            )
        await self.progress("RESULT_PERSISTED", "RESULT", result_id=run.run_id)
        self.latest_id = run.run_id
        self.runs.put(run.run_id, run)
        self.snapshots.put(snapshot.snapshot_id, snapshot)
        if cache_key and status in {"complete", "abstained"}:
            self.cache.put(cache_key, run.run_id)
        return run

    async def _parallel(
        self,
        provider,
        model,
        request,
        snapshot,
        body,
        deadline,
        ledger,
        reserved_tokens,
        reserved_cost,
    ) -> list[AgentResult]:
        pending = {
            role: asyncio.create_task(
                self._agent(
                    role,
                    provider,
                    model,
                    request,
                    snapshot,
                    body,
                    ledger,
                    reserved_tokens,
                    reserved_cost,
                )
            )
            for role in ROLES
        }
        try:
            _, unfinished = await asyncio.wait(
                pending.values(), timeout=max(0, deadline - monotonic())
            )
            for task in unfinished:
                task.cancel()
            return list(await asyncio.gather(*pending.values()))
        finally:
            for task in pending.values():
                if not task.done():
                    task.cancel()
            await asyncio.gather(*pending.values(), return_exceptions=True)

    async def _agent(
        self,
        role,
        provider,
        model,
        request,
        snapshot,
        body,
        ledger,
        reserved_tokens,
        reserved_cost,
    ) -> AgentResult:
        system = prompt(role, request.research_horizon)
        base = self._empty(role, request, "agent_failed")
        attempts = []
        check = None
        error = "agent_failed"
        initial = LLMRequest(
            model=model,
            system=system,
            evidence=body,
            output_limit=self.settings.llm_max_output_tokens_per_agent,
        )
        purpose = "initial"
        for number in (1, 2):
            response, delay = await self._attempt(
                provider, initial, number, purpose, participant=role
            )
            if response:
                in_tokens = response.usage.input_tokens
                out_tokens = response.usage.billable_output_tokens
                if (
                    in_tokens is not None
                    and in_tokens > snapshot.estimated_input_tokens
                    or out_tokens is not None
                    and out_tokens > initial.output_limit
                ):
                    response = response.model_copy(
                        update={
                            "error": "provider_token_limit_exceeded",
                            "output": None,
                        }
                    )
                attempts.append(response)
            error = response.error if response else "run_timeout"
            if not error and response.output:
                try:
                    analysis = decode_analysis(response.output)
                except (ValidationError, ValueError, RecursionError):
                    error = "invalid_structured_output"
                else:
                    if self.has_credential(analysis.model_dump_json()):
                        error = "unsafe_response"
                        break
                    check = grounding.validate(analysis, snapshot, role, request.research_horizon)
                    if check.accepted:
                        accepted = base.model_copy(
                            update={
                                "status": "abstained"
                                if analysis.status == "abstained"
                                else "validated",
                                "analysis": analysis,
                                "grounding": check,
                                "error": None,
                                "attempts": tuple(attempts),
                                "usage": sum_usage([item.usage for item in attempts]),
                                "estimated_input_tokens": estimate_input_tokens(
                                    system, SCHEMA_TEXT, body
                                ),
                            }
                        )
                        await self.progress(
                            "OPENING_VALIDATED",
                            "OPENING_ANALYSES",
                            partial={role: accepted.model_dump(mode="json")},
                        )
                        return accepted
                    error = "unsupported_claims"
            if number == 2 or error == "run_timeout":
                break
            if error in RETRYABLE and (delay is None or delay <= 3):
                purpose = "retry"
            elif self.settings.llm_enable_output_repair and error in {
                "invalid_structured_output",
                "unsupported_claims",
            }:
                purpose = "repair"
                initial = initial.model_copy(update={"system": system + REPAIR})
            else:
                break
            if not await self.reserve(
                ledger, datetime.now(IST).date(), reserved_tokens, reserved_cost
            ):
                error = f"{error}:retry_or_repair_budget_exhausted"
                break
            if purpose == "retry":
                try:
                    await asyncio.sleep(delay if delay is not None else 0.25)
                except asyncio.CancelledError:
                    error = "run_timeout"
                    break
        return base.model_copy(
            update={
                "error": error,
                "attempts": tuple(attempts),
                "grounding": check,
                "usage": sum_usage([item.usage for item in attempts]),
                "estimated_input_tokens": estimate_input_tokens(system, SCHEMA_TEXT, body),
            }
        )

    async def _attempt(
        self,
        provider,
        request,
        number,
        purpose,
        schema=None,
        *,
        stage="OPENING_ANALYSES",
        participant="judge",
    ) -> tuple[LLMResponse | None, float | None]:
        schema = SCHEMA if schema is None else schema
        schema_text = canonical(schema)
        started = monotonic()
        delay = None
        dispatched = False
        audit_id = None
        job_id = job_context.get()
        estimated = estimate_input_tokens(request.system, schema_text, request.evidence)
        try:
            async with self.semaphore:
                if self.audit is not None:
                    audit_id = await self.audit.dispatch(
                        str(run_context.get()),
                        job_id,
                        provider,
                        request,
                        stage,
                        participant,
                        number,
                        purpose,
                    )
                    if audit_id is None:
                        return None, None
                dispatched = True
                response = await self.adapters[provider].generate(request, schema)
            if self.has_credential(response.output or ""):
                response = response.model_copy(update={"output": None, "error": "unsafe_response"})
            for field in ("actual_model", "request_id"):
                if self.has_credential(getattr(response, field) or ""):
                    response = response.model_copy(update={field: None})
            response = response.model_copy(
                update={
                    "attempt": number,
                    "purpose": purpose,
                    "estimated_input_tokens": estimated,
                }
            )
        except ProviderError as failure:
            error, delay = failure.code, failure.retry_after
        except asyncio.CancelledError:
            if not dispatched:
                return None, None
            error = "run_timeout"
            audit_id = None
        else:
            error = None
        if error is not None:
            response = LLMResponse(
                provider=provider,
                requested_model=request.model,
                error=error,
                attempt=number,
                purpose=purpose,
                latency_ms=int((monotonic() - started) * 1000),
                estimated_input_tokens=estimated,
            )
        if audit_id is not None:
            await self.audit.complete_attempt(audit_id, job_id, stage, response)
        return response, delay

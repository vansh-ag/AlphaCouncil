"""One local council flight with immutable round barriers and fail-closed validation."""

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from time import monotonic
from uuid import UUID, uuid4

from pydantic import ValidationError

from backend.council import budget, debate, prompts
from backend.jobs.context import job_context, run_context
from backend.llm.budget import Ledger
from backend.llm.providers import RETRYABLE
from backend.llm.registry import (
    MODELS,
    estimate_cost,
    estimate_input_tokens,
    price_request,
    sum_usage,
)
from backend.market_data.base import IST
from backend.market_data.cache import TTLCache
from backend.research import evidence, grounding
from backend.research.prompts import REPAIR, VALIDATION_VERSION, VERSION, canonical, digest
from backend.research.service import (
    ROLES,
    ResearchEngine,
    ResearchError,
    decode_analysis,
    decode_object,
)
from backend.schemas.council import (
    CouncilRequest,
    CouncilRun,
    Generation,
    RejectedClaim,
    Stage,
    Timing,
    Transcript,
    Verdict,
)
from backend.schemas.llm import CostEstimate, LLMProvider, LLMRequest
from backend.schemas.research import AgentAnalysis, EvidenceSnapshot, Horizon, Role


@dataclass
class Journal:
    now: Callable[[], datetime]
    run_id: UUID = field(default_factory=uuid4)
    state: Stage = "CREATED"
    timings: list[Timing] = field(default_factory=list)
    validation: list[str] = field(default_factory=list)
    generations: list[Generation] = field(default_factory=list)
    transcript: Transcript = field(default_factory=Transcript)
    judge: Verdict | None = None
    completed: int = 0

    def __post_init__(self):
        self.start = self.now()
        self.tick = monotonic()

    def record(self) -> Timing:
        return Timing(
            state=self.state,
            started_at=self.start,
            duration_ms=int((monotonic() - self.tick) * 1000),
        )

    def enter(self, state: Stage) -> None:
        self.timings.append(self.record())
        self.state, self.start, self.tick = state, self.now(), monotonic()


class CouncilEngine:
    def __init__(self, research: ResearchEngine, now: Callable[[], datetime] | None = None):
        self.research = research
        self.s = research.settings
        self.now = now or (lambda: datetime.now(IST))
        ttl = min(self.s.council_cache_ttl_seconds, self.s.llm_cache_ttl_seconds)
        self.runs: TTLCache[UUID, CouncilRun] = TTLCache(32, ttl)
        self.cache: TTLCache[str, UUID] = TTLCache(32, ttl)
        self.recent: list[UUID] = []
        self.active: tuple[tuple[str | None, CouncilRequest], asyncio.Task[CouncilRun]] | None = (
            None
        )
        self.next_refresh = 0.0
        self.semaphore = asyncio.Semaphore(self.s.council_max_concurrent_requests)

    def rounds(self, request: CouncilRequest) -> int:
        maximum = min(self.s.max_debate_rounds, self.s.council_max_debate_rounds)
        rounds = (
            min(self.s.council_default_debate_rounds, maximum)
            if request.debate_rounds is None
            else request.debate_rounds
        )
        if rounds > maximum:
            raise ResearchError("invalid_request")
        return rounds

    def get(self, run_id: UUID) -> CouncilRun:
        run = self.runs.get(run_id)
        if run is None:
            raise ResearchError("run_not_found")
        return run

    def snapshot(self, snapshot_id: str) -> EvidenceSnapshot:
        for key in reversed(self.recent):
            run = self.runs.get(key)
            if run and run.snapshot_id == snapshot_id:
                return run.evidence_snapshot
        raise ResearchError("snapshot_not_found")

    def latest(
        self,
        *,
        instrument_key: str | None = None,
        provider: LLMProvider | None = None,
        horizon: Horizon | None = None,
    ) -> CouncilRun:
        for key in reversed(self.recent):
            run = self.runs.get(key)
            if run and all(
                v is None or getattr(run, k) == v
                for k, v in (
                    ("instrument_key", instrument_key),
                    ("provider", provider),
                    ("horizon", horizon),
                )
            ):
                return run
        raise ResearchError("run_not_found")

    async def retained(self, run_id: UUID | None = None, **filters) -> CouncilRun:
        if self.research.repository is not None:
            run = await self.research.repository.get(CouncilRun, run_id, **filters)
            if run is not None:
                return run
        return self.get(run_id) if run_id else self.latest(**filters)

    async def run(self, request: CouncilRequest) -> CouncilRun:
        key = (job_context.get(), request)
        if self.active and not self.active[1].done():
            if key != self.active[0]:
                raise ResearchError("research_busy")
            result = await asyncio.shield(self.active[1])
            return result.model_copy(update={"cache_status": "coalesced"})
        task = asyncio.create_task(self._run(request))
        self.active = key, task
        try:
            return await task
        finally:
            if self.active and self.active[1] is task:
                self.active = None

    async def close(self) -> None:
        if self.active:
            task = self.active[1]
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def prepare(
        self, request: CouncilRequest, provider: LLMProvider, model: str | None, started: datetime
    ) -> tuple[EvidenceSnapshot, str | None, dict[Role, AgentAnalysis] | None]:
        research = self.research
        if request.research_run_id is None:
            snapshot, body = await research.preview(request.research_request(), started)
            return snapshot, body, None
        run = await research.retained(request.research_run_id)
        snapshot = await research.retained_snapshot(run.snapshot_id)
        listing_keys = {
            k for i in snapshot.items if i.original_id == "security" for k in i.limitations
        }
        if (
            run.status != "complete"
            or request.instrument_key not in listing_keys
            or (provider, model) != (run.provider, run.model)
            or run.security_id != snapshot.security_id
            or run.snapshot_hash != snapshot.content_hash
            or run.snapshot_id != snapshot.content_hash
            or run.as_of != snapshot.as_of
            or (request.as_of and request.as_of != run.as_of)
            or (request.news_run_id and request.news_run_id != run.news_run_id)
            or (request.impact_run_id and request.impact_run_id != run.impact_run_id)
            or any(
                a.status != "validated"
                or not a.grounding
                or not a.grounding.accepted
                or not a.analysis
                or a.analysis.horizon != request.horizon
                for a in (run.bull, run.bear)
            )
        ):
            raise ResearchError("incompatible_research_run")
        body = evidence.wire(
            snapshot.content_hash,
            snapshot.name,
            snapshot.security_id,
            snapshot.as_of,
            snapshot.sufficiency.scopes,
            snapshot.items,
        )
        return snapshot, body, {"bull": run.bull.analysis, "bear": run.bear.analysis}

    async def _run(self, request: CouncilRequest) -> CouncilRun:
        j = Journal(self.now)
        run_context.set(j.run_id)
        rounds = self.rounds(request)
        provider, model = self.research.settings_for(request.research_request())
        ledger = budget.limits(self.s)
        deadline = monotonic() + budget.run_timeout(self.s)
        j.enter("VALIDATING_EVIDENCE")
        await self.research.progress("EVIDENCE_PREPARATION_STARTED", "EVIDENCE")
        try:
            async with asyncio.timeout(max(0, deadline - monotonic())):
                snap, body, openings = await self.prepare(request, provider, model, j.start)
        except TimeoutError:
            raise ResearchError("research_timeout") from None
        caps = MODELS.get((provider, model))
        await self.research.progress("EVIDENCE_READY", "EVIDENCE", snapshot=snap)
        key = None
        reason = None
        try:
            reason = debate.eligibility(snap, request.horizon)
            debate.require(body is not None, "required_evidence_exceeds_input_budget")
            debate.require(not reason, reason)
            debate.require(
                any(
                    i.original_id == "security"
                    and request.instrument_key in i.limitations
                    and grounding.quality(i, snap)
                    for i in snap.items
                ),
                "snapshot_security_mismatch",
            )
            if not self.research.adapters[provider].key:
                raise ResearchError("provider_not_configured")
            if model is None:
                raise ResearchError("model_required")
            if not self.s.llm_enable_live_inference:
                raise ResearchError("live_inference_disabled")
            self.research.require_inference_database()
            prior = (
                Transcript(
                    openings=openings,
                    claims=tuple(
                        c for a in openings.values() for c in debate.opening_claims(a, snap)
                    ),
                )
                if openings
                else None
            )
            slots, total, cost, count = budget.plan(
                self.s, caps, request.horizon, rounds, body, snap, prior
            )
            key = digest(
                canonical(
                    [
                        request.model_dump(mode="json", exclude={"force_refresh", "as_of"}),
                        provider,
                        model,
                        rounds,
                        snap.content_hash,
                        prompts.VERSION,
                        VERSION,
                        VALIDATION_VERSION,
                        self.s.council_max_challenges_per_agent,
                        caps.pricing.version,
                        [(k, v.input_limit, v.output_limit) for k, v in slots.items()],
                        str(ledger.max_cost),
                        ledger.max_tokens,
                        ledger.max_attempts,
                        self.s.council_enable_output_repair,
                        self.s.llm_enable_output_repair,
                    ]
                )
            )
            found = self.cache.get(key) if not request.force_refresh else None
            cached = self.runs.get(found) if found else None
            if cached:
                return cached.model_copy(update={"cache_status": "cached"})
            if request.force_refresh and monotonic() < self.next_refresh:
                raise ResearchError("refresh_rate_limited")
            async with asyncio.timeout(max(0, deadline - monotonic())):
                access = await self.research.check_model(provider, model)
            debate.require(access == "listed", access)
            debate.require(
                await self.research.reserve(ledger, self.now().date(), total, cost, count),
                "workflow_budget_exhausted",
            )
            j.validation.append("evidence_and_workflow_budget_accepted")
            if request.force_refresh:
                self.next_refresh = monotonic() + 5
            for stage, roles, validation in (
                ("OPENING_ANALYSES", ROLES, "VALIDATING_OPENINGS"),
                ("CROSS_EXAMINATION", ROLES, "VALIDATING_CHALLENGES"),
                ("REBUTTAL", ROLES, "VALIDATING_REBUTTALS"),
                ("JUDGE_EVALUATION", ("judge",), "VALIDATING_DECISION"),
            ):
                if stage not in slots and stage != "OPENING_ANALYSES":
                    continue
                j.enter(stage)
                await self.research.progress("STAGE_STARTED", stage)
                context_id = digest(f"{j.run_id}/{snap.content_hash}/{stage}")
                if stage == "OPENING_ANALYSES" and openings:
                    results = openings
                    j.validation.append("retained_openings_revalidated")
                else:
                    prior = prompts.context(
                        stage, body, j.transcript, snap, request.horizon, context_id
                    )
                    results = await self._barrier(
                        j,
                        stage,
                        roles,
                        provider,
                        model,
                        request.horizon,
                        prior,
                        slots[stage],
                        ledger,
                        deadline,
                    )
                j.enter(validation)
                accepted = False
                try:
                    self._validate(j, stage, results, snap, request.horizon, context_id)
                    accepted = True
                finally:
                    await self.research.progress(
                        "STAGE_VALIDATED" if accepted else "STAGE_REJECTED",
                        validation,
                        partial={
                            "transcript": j.transcript.model_dump(mode="json"),
                            "validation": j.validation,
                            "judge": j.judge.model_dump(mode="json") if j.judge else None,
                        },
                    )
            reason = None if j.judge.signal != "INSUFFICIENT_EVIDENCE" else "judge_abstained"
            j.enter("ABSTAINED" if reason else "COMPLETED")
        except (debate.Withhold, TimeoutError) as error:
            reason = str(error) if isinstance(error, debate.Withhold) else "council_timeout"
            if j.transcript.openings:
                j.enter("PARTIAL")
            elif j.generations and all(g.response.error for g in j.generations):
                j.enter("FAILED")
            else:
                j.enter("ABSTAINED")
        except asyncio.CancelledError:
            reason = "council_cancelled"
            j.enter("CANCELLED")
            raise
        finally:
            if j.state in {"ABSTAINED", "COMPLETED", "PARTIAL", "CANCELLED", "FAILED"}:
                usage = sum_usage([g.response.usage for g in j.generations])
                stage_usage = {
                    stage: sum_usage([g.response.usage for g in j.generations if g.stage == stage])
                    for stage in dict.fromkeys(g.stage for g in j.generations)
                }
                cost_result = (
                    estimate_cost(caps.pricing, usage, ledger.cost)
                    if j.generations
                    else CostEstimate(reserved_usd=ledger.cost, estimated_usage_usd=Decimal(0))
                )
                run = CouncilRun(
                    evidence_snapshot=snap,
                    run_id=j.run_id,
                    research_run_id=request.research_run_id,
                    instrument_key=request.instrument_key,
                    security_id=snap.security_id,
                    provider=provider,
                    model=model,
                    as_of=snap.as_of,
                    snapshot_id=snap.snapshot_id,
                    snapshot_hash=snap.content_hash,
                    horizon=request.horizon,
                    requested_rounds=rounds,
                    completed_rounds=j.completed,
                    state=j.state,
                    sufficiency=snap.sufficiency,
                    transcript=j.transcript,
                    judge=j.judge,
                    final_signal=j.judge.signal if j.judge else "INSUFFICIENT_EVIDENCE",
                    validation=tuple(j.validation),
                    generations=tuple(j.generations),
                    usage=usage,
                    usage_by_stage=stage_usage,
                    estimated_cost_usd_by_stage={
                        stage: estimate_cost(caps.pricing, u, Decimal(0)).estimated_usage_usd
                        for stage, u in stage_usage.items()
                    },
                    cost=cost_result,
                    reserved_tokens=ledger.tokens,
                    timings=(*j.timings, j.record()),
                    reason=reason,
                    warnings=tuple(
                        filter(
                            None,
                            (
                                snap.truncation,
                                "natural_language_inferences_require_semantic_review",
                            ),
                        )
                    ),
                    prompt_version=prompts.VERSION,
                )
                if self.research.repository is not None:
                    await self.research.repository.save(run, snap, job_id=job_context.get())
                await self.research.progress("RESULT_PERSISTED", "RESULT", result_id=run.run_id)
                self.runs.put(run.run_id, run)
                self.recent = [*self.recent[-31:], run.run_id]
                if key and j.judge:
                    self.cache.put(key, run.run_id)
        return run

    async def _barrier(
        self, j, stage, roles, provider, model, horizon, body, slot, ledger, deadline
    ):
        calls = {}
        for role in roles:
            system = prompts.instruction(
                stage, role, horizon, self.s.council_max_challenges_per_agent
            )
            upper = (
                system + REPAIR
                if self.s.council_enable_output_repair and self.s.llm_enable_output_repair
                else system
            )
            size = estimate_input_tokens(upper, canonical(prompts.SCHEMAS[stage]), body)
            if size > slot.input_limit:
                j.validation.append(
                    f"{stage}:estimated_input={size}:reserved_input={slot.input_limit}"
                )
            debate.require(size <= slot.input_limit, "validated_context_exceeds_reserved_slot")
            calls[role] = LLMRequest(
                model=model, system=system, evidence=body, output_limit=slot.output_limit
            )
        debate.require(deadline > monotonic(), "council_timeout")
        tasks = {
            r: asyncio.create_task(self._generate(j, stage, r, provider, req, slot, ledger))
            for r, req in calls.items()
        }
        try:
            _, pending = await asyncio.wait(tasks.values(), timeout=max(0, deadline - monotonic()))
            for task in pending:
                task.cancel()
            values = await asyncio.gather(*tasks.values(), return_exceptions=True)
            return {
                role: debate.Withhold("council_timeout") if task in pending else value
                for (role, task), value in zip(tasks.items(), values, strict=True)
            }
        finally:
            for task in tasks.values():
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks.values(), return_exceptions=True)

    async def _generate(
        self,
        j: Journal,
        stage: Stage,
        role: str,
        provider: LLMProvider,
        req: LLMRequest,
        slot: budget.Slot,
        ledger: Ledger,
    ):
        schema = prompts.SCHEMAS[stage]
        purpose = "initial"
        for attempt in (1, 2):
            async with self.semaphore:
                response, delay = await self.research._attempt(
                    provider, req, attempt, purpose, schema, stage=stage, participant=role
                )
            if response is None:
                raise debate.Withhold("council_timeout")
            j.generations.append(
                Generation(
                    stage=stage, participant=role, prompt_hash=digest(req.system), response=response
                )
            )
            usage = response.usage
            if (
                (usage.input_tokens or 0) > slot.input_limit
                or max(
                    usage.billable_output_tokens or 0,
                    usage.output_tokens or 0,
                    usage.reasoning_tokens or 0,
                )
                > slot.output_limit
                or (usage.total_tokens or 0) > slot.input_limit + slot.output_limit
            ):
                raise debate.Withhold("provider_token_limit_exceeded")
            error = response.error
            if not error:
                try:
                    if stage == "OPENING_ANALYSES":
                        value = decode_analysis(response.output or "")
                    else:
                        raw = decode_object(response.output or "")
                        value = prompts.FORMATS[stage].model_validate_json(
                            canonical(raw), strict=True
                        )
                    debate.require(
                        not self.research.has_credential(value.model_dump_json()), "unsafe_response"
                    )
                    return value
                except (ValidationError, json.JSONDecodeError, RecursionError, ValueError) as exc:
                    if isinstance(exc, debate.Withhold):
                        raise
                    error = "invalid_structured_output"
            if attempt == 2:
                raise debate.Withhold(error)
            if error in RETRYABLE and (delay is None or delay <= 3):
                purpose = "retry"
            elif (
                error == "invalid_structured_output"
                and self.s.council_enable_output_repair
                and self.s.llm_enable_output_repair
            ):
                purpose = "repair"
                req = req.model_copy(update={"system": req.system + REPAIR})
            else:
                raise debate.Withhold(error)
            cost = price_request(
                MODELS[provider, req.model].pricing, slot.input_limit, slot.output_limit
            )
            if not await self.research.reserve(
                ledger, self.now().date(), slot.input_limit + slot.output_limit, cost
            ):
                raise debate.Withhold(f"{error}_followup_budget_exhausted")
            if purpose == "retry":
                await asyncio.sleep(0.25 if delay is None else delay)

    def _validate(self, j, stage, results, snapshot, horizon, context_id):
        prior = j.transcript
        issues = []
        openings = dict(prior.openings)
        claims = list(prior.claims)
        rejected = list(prior.rejected_claims)
        exams = dict(prior.examinations)
        replies = dict(prior.replies)
        for role, result in results.items():
            try:
                if isinstance(result, BaseException):
                    raise result
                if stage != "OPENING_ANALYSES":
                    debate.require(result.context_id == context_id, "wrong_run_snapshot_or_stage")
                if stage == "OPENING_ANALYSES":
                    report = grounding.validate(result, snapshot, role, horizon)
                    if not report.accepted:
                        rejected.extend(
                            RejectedClaim(
                                id=debate.identifier(role, "CLAIM", c.index + 1),
                                validation_code=c.code,
                            )
                            for c in report.checks
                            if c.classification in {"unsupported", "contradicted"}
                        )
                        codes = report.issues + tuple(
                            c.code
                            for c in report.checks
                            if c.classification in {"unsupported", "contradicted"}
                        )
                        j.validation.extend(f"{role}:{code}" for code in codes)
                        raise debate.Withhold("invalid_opening")
                    debate.require(result.status == "analysis", "opening_abstained")
                    openings[role] = result
                    claims.extend(debate.opening_claims(result, snapshot))
                elif stage == "CROSS_EXAMINATION":
                    debate.validate_examination(
                        role, result, prior, snapshot, self.s.council_max_challenges_per_agent
                    )
                    exams[role] = result
                elif stage == "REBUTTAL":
                    changes, revisions = debate.validate_reply(role, result, prior, snapshot)
                    claims = [
                        c.model_copy(update={"status": changes[c.id]}) if c.id in changes else c
                        for c in claims
                    ]
                    claims.extend(revisions)
                    replies[role] = result
                else:
                    j.judge = debate.validate_decision(result, prior, snapshot, horizon)
                j.validation.append(f"{stage}:{role}:validated")
            except debate.Withhold as error:
                issues.append(f"{stage}:{role}:{error}")
        if stage == "CROSS_EXAMINATION":
            claims = debate.challenged(claims, exams)
        j.transcript = Transcript(
            openings=openings,
            claims=claims,
            examinations=exams,
            replies=replies,
            rejected_claims=rejected,
        )
        if issues:
            j.validation.extend(issues)
            raise debate.Withhold("|".join(issues))
        if stage in {"CROSS_EXAMINATION", "REBUTTAL"}:
            j.completed += 1

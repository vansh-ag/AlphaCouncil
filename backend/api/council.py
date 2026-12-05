"""Loopback council endpoints share the independent research access guard."""

from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from backend.api.research import Service
from backend.council.budget import input_limit, limits, run_timeout
from backend.council.service import CouncilEngine
from backend.market_data.base import InstrumentKey
from backend.schemas.council import CouncilRequest, CouncilRun, Transcript
from backend.schemas.llm import Frozen, LLMProvider, ProviderInfo
from backend.schemas.research import Horizon

router = APIRouter(prefix="/api/v1/council", tags=["Council"])


def council(request: Request, _research: Service) -> CouncilEngine:
    return request.app.state.council_engine


Engine = Annotated[CouncilEngine, Depends(council)]


class CouncilConfig(Frozen):
    default_rounds: int
    supported_rounds: tuple[int, ...]
    horizons: tuple[Horizon, ...]
    providers: tuple[ProviderInfo, ...]
    max_challenges_per_agent: int
    max_total_tokens: int
    max_input_tokens_per_agent: int
    output_token_caps: dict[str, int]
    max_attempts: int
    max_cost_usd: Decimal
    max_concurrency: int
    timeout_seconds: float
    request_timeout_seconds: float
    repair_enabled: bool
    cache_ttl_seconds: int


@router.get("/config")
async def config(engine: Engine) -> CouncilConfig:
    s = engine.s
    limit = limits(s)
    maximum = min(s.max_debate_rounds, s.council_max_debate_rounds)
    return CouncilConfig(
        default_rounds=min(s.council_default_debate_rounds, maximum),
        supported_rounds=tuple(range(maximum + 1)),
        horizons=("short_term", "medium_term", "long_term"),
        providers=engine.research.providers(),
        max_challenges_per_agent=s.council_max_challenges_per_agent,
        max_total_tokens=limit.max_tokens,
        max_attempts=limit.max_attempts,
        max_cost_usd=limit.max_cost,
        max_input_tokens_per_agent=input_limit(s),
        output_token_caps={
            stage: min(value, s.llm_max_output_tokens_per_agent)
            for stage, value in (
                ("opening", s.council_max_opening_output_tokens),
                ("debate", s.council_max_debate_output_tokens),
                ("judge", s.council_max_judge_output_tokens),
            )
        },
        max_concurrency=min(s.council_max_concurrent_requests, s.llm_max_concurrent_requests),
        timeout_seconds=run_timeout(s),
        request_timeout_seconds=s.llm_request_timeout_seconds,
        repair_enabled=s.council_enable_output_repair and s.llm_enable_output_repair,
        cache_ttl_seconds=engine.runs.ttl,
    )


@router.post("/run")
async def execute(payload: CouncilRequest, engine: Engine) -> CouncilRun:
    return await engine.run(payload)


@router.get("/latest")
async def latest(
    engine: Engine,
    instrument_key: InstrumentKey | None = None,
    provider: LLMProvider | None = None,
    horizon: Horizon | None = None,
) -> CouncilRun:
    return await engine.retained(instrument_key=instrument_key, provider=provider, horizon=horizon)


@router.get("/runs/{run_id}")
async def retained(run_id: UUID, engine: Engine) -> CouncilRun:
    return await engine.retained(run_id)


@router.get("/runs/{run_id}/transcript")
async def transcript(run_id: UUID, engine: Engine) -> Transcript:
    return (await engine.retained(run_id)).transcript

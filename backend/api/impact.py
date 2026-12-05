"""Research impacts for an existing news run."""

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from backend.api.market import ErrorResponse
from backend.api.news import Engine as News
from backend.impact_engine.pipeline import ImpactEngine, ImpactError
from backend.news_engine.pipeline import NewsError
from backend.schemas.impact import (
    ImpactMappingRun,
    ImpactRequest,
    RulesCatalog,
    SectorTaxonomy,
    UniverseStatus,
)

router = APIRouter(
    prefix="/api/v1/impact",
    tags=["impact mapping"],
    responses={422: {"model": ErrorResponse, "description": "Invalid impact request"}},
)


def impact_engine(request: Request) -> ImpactEngine:
    return request.app.state.impact_engine


Engine = Annotated[ImpactEngine, Depends(impact_engine)]


@router.post("/run", responses={404: {"model": ErrorResponse}, 429: {"model": ErrorResponse}})
async def run_impact(engine: Engine, news: News, options: ImpactRequest) -> ImpactMappingRun:
    try:
        retained = await news.retained(options.news_run_id)
    except NewsError:
        raise ImpactError("source_news_run_not_found") from None
    return await engine.run(options, retained)


@router.get("/runs/{run_id}", responses={404: {"model": ErrorResponse}})
async def retained_run(engine: Engine, run_id: UUID) -> ImpactMappingRun:
    return await engine.retained(run_id)


@router.get("/latest", responses={404: {"model": ErrorResponse}})
async def latest(engine: Engine) -> ImpactMappingRun:
    return await engine.retained()


@router.get("/sectors")
async def sectors(engine: Engine) -> SectorTaxonomy:
    return engine.taxonomy()


@router.get("/universe")
async def universe(engine: Engine) -> UniverseStatus:
    _, status = await asyncio.to_thread(engine.store.read, engine.clock())
    return status


@router.get("/rules")
async def rules(engine: Engine) -> RulesCatalog:
    return engine.rule_catalog()

"""Financial news runs and read-only diagnostics."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request, Response

from backend.api.market import ErrorResponse
from backend.news_engine.analysis import categories
from backend.news_engine.pipeline import NewsEngine
from backend.schemas.news import CategoryInfo, NewsRequest, NewsRun, ProviderHealth

router = APIRouter(
    prefix="/api/v1/news",
    tags=["news intelligence"],
    responses={422: {"model": ErrorResponse, "description": "Invalid news request"}},
)


def news_engine(request: Request) -> NewsEngine:
    return request.app.state.news_engine


Engine = Annotated[NewsEngine, Depends(news_engine)]


@router.post(
    "/run", responses={503: {"model": NewsRun, "description": "All discovery sources failed"}}
)
async def run_news(
    engine: Engine,
    response: Response,
    options: NewsRequest = Body(default_factory=NewsRequest),
) -> NewsRun:
    result = await engine.run(options)
    if result.status == "failed":
        response.status_code = 503
    return result


@router.get("/runs/{run_id}", responses={404: {"model": ErrorResponse}})
async def get_run(engine: Engine, run_id: UUID) -> NewsRun:
    return await engine.retained(run_id)


@router.get("/latest", responses={404: {"model": ErrorResponse}})
async def latest_run(engine: Engine) -> NewsRun:
    return await engine.retained()


@router.get("/categories")
async def news_categories() -> list[CategoryInfo]:
    return categories()


@router.get("/providers")
async def news_providers(engine: Engine) -> list[ProviderHealth]:
    return engine.providers()

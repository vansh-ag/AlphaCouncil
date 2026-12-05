"""Local ASGI application."""

from contextlib import asynccontextmanager
from typing import Literal

import httpx
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend import __version__
from backend.analytics.service import AnalyticsEngine
from backend.api.analytics import router as analytics_router
from backend.api.council import router as council_router
from backend.api.history import router as history_router
from backend.api.impact import router as impact_router
from backend.api.jobs import router as jobs_router
from backend.api.market import market_error_payload, router
from backend.api.news import router as news_router
from backend.api.research import router as research_router
from backend.config import Settings
from backend.council.service import CouncilEngine
from backend.db.jobs import JobError, JobRepository
from backend.db.runs import RunRepository
from backend.db.session import Database, DatabaseError
from backend.impact_engine.pipeline import ImpactEngine, ImpactError
from backend.jobs.manager import JobManager
from backend.market_data.base import MarketDataError
from backend.market_data.service import MarketService
from backend.news_engine.pipeline import NewsEngine, NewsError
from backend.news_engine.transport import news_client
from backend.providers.readiness import Provider, ProviderStatus, check_providers
from backend.providers.upstox import Upstox
from backend.research.service import ResearchEngine, ResearchError


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class AppInfo(Health):
    name: str
    version: str


def create_app(settings: Settings | None = None) -> FastAPI:
    if settings is None:
        settings = Settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        async with (
            httpx.AsyncClient(
                timeout=settings.request_timeout_seconds,
                trust_env=False,
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=6),
            ) as client,
            news_client(settings.news_request_timeout_seconds) as discovery,
        ):
            application.state.market_service = MarketService(Upstox(client, settings), settings)
            application.state.news_engine = NewsEngine(discovery, settings)
            application.state.impact_engine = ImpactEngine(
                application.state.market_service.master, settings
            )
            application.state.analytics_engine = AnalyticsEngine(
                application.state.market_service,
                application.state.impact_engine,
                application.state.news_engine,
                settings,
            )
            application.state.research_engine = ResearchEngine(
                application.state.analytics_engine,
                client,
                settings,
            )
            application.state.council_engine = CouncilEngine(application.state.research_engine)
            application.state.jobs = None
            application.state.sse_connections = 0
            db = None
            try:
                if settings.database_enabled:
                    db = Database(settings)
                    await db.verify()
                    repository = RunRepository(db)
                    audit = JobRepository(db, repository)
                    research = application.state.research_engine
                    research.repository = application.state.news_engine.repository = repository
                    application.state.impact_engine.repository = repository
                    research.audit = audit
                    application.state.jobs = JobManager(
                        audit, research, application.state.council_engine, settings
                    )
                    await application.state.jobs.start()
                yield
            finally:
                try:
                    if application.state.jobs is not None:
                        await application.state.jobs.close()
                    await application.state.council_engine.close()
                    await application.state.research_engine.close()
                finally:
                    if db is not None:
                        await db.close()

    app = FastAPI(title=settings.app_name, version=__version__, lifespan=lifespan)
    app.include_router(router)
    app.include_router(news_router)
    app.include_router(impact_router)
    app.include_router(analytics_router)
    app.include_router(research_router)
    app.include_router(council_router)
    app.include_router(jobs_router)
    app.include_router(history_router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Idempotency-Key", "Last-Event-ID"],
    )

    @app.exception_handler(MarketDataError)
    async def handle_market_error(_: Request, error: MarketDataError) -> JSONResponse:
        headers = {"Retry-After": str(error.retry_after)} if error.retry_after is not None else None
        return JSONResponse(
            market_error_payload(error).model_dump(), status_code=error.status, headers=headers
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request,
        error: RequestValidationError,
    ) -> JSONResponse:
        if request.url.path.startswith(
            ("/api/v1/market/", "/api/v1/stocks/", "/api/v1/analytics/")
        ):
            return await handle_market_error(request, MarketDataError("invalid_request"))
        if request.url.path.startswith("/api/v1/news/"):
            return await handle_news_error(request, NewsError("invalid_request"))
        if request.url.path.startswith("/api/v1/impact/"):
            return await handle_impact_error(request, ImpactError("invalid_request"))
        if request.url.path.startswith(("/api/v1/llm/", "/api/v1/research/", "/api/v1/council/")):
            return await handle_research_error(request, ResearchError("invalid_request"))
        if request.url.path.startswith(("/api/v1/jobs", "/api/v1/usage/")):
            return await handle_job_error(request, JobError("invalid_request", 422))
        return await request_validation_exception_handler(request, error)

    @app.exception_handler(NewsError)
    async def handle_news_error(_: Request, error: NewsError) -> JSONResponse:
        return JSONResponse(
            {"error": {"code": error.code, "message": error.message}}, status_code=error.status
        )

    @app.exception_handler(ImpactError)
    async def handle_impact_error(_: Request, error: ImpactError) -> JSONResponse:
        return JSONResponse(
            {"error": {"code": error.code, "message": error.message}}, status_code=error.status
        )

    @app.get("/")
    async def root() -> AppInfo:
        return AppInfo(name=settings.app_name, version=__version__)

    @app.exception_handler(ResearchError)
    async def handle_research_error(_: Request, error: ResearchError) -> JSONResponse:
        return JSONResponse(
            {"error": {"code": error.code, "message": error.message}}, status_code=error.status
        )

    @app.exception_handler(JobError)
    async def handle_job_error(_: Request, error: JobError) -> JSONResponse:
        return JSONResponse(
            {"error": {"code": error.code, "message": error.code.replace("_", " ")}},
            status_code=error.status,
        )

    @app.exception_handler(DatabaseError)
    async def handle_database_error(_: Request, error: DatabaseError) -> JSONResponse:
        return JSONResponse(
            {"error": {"code": "database_unavailable", "message": str(error)}}, status_code=503
        )

    @app.get("/api/v1/health")
    async def health() -> Health:
        return Health()

    @app.get("/api/v1/providers/status")
    async def providers() -> dict[Provider, ProviderStatus]:
        return await check_providers(settings)

    return app


app = create_app()

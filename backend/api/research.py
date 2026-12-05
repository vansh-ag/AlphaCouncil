"""Local research execution and retained results."""

from ipaddress import ip_address
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request

from backend.research.service import ResearchEngine, ResearchError
from backend.schemas.llm import LLMProvider, ModelCapabilities, ProviderInfo
from backend.schemas.research import EvidenceSnapshot, ResearchRequest, ResearchRun

router = APIRouter(prefix="/api/v1", tags=["LLM research"])


def loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host or "").is_loopback
    except ValueError:
        return False


def engine(request: Request) -> ResearchEngine:
    service = request.app.state.research_engine
    sender = request.client.host if request.client else None
    origin = request.headers.get("origin")
    if not loopback(sender) or not loopback(request.url.hostname):
        raise ResearchError("access_denied")
    if origin is not None and origin not in service.settings.cors_origins:
        raise ResearchError("access_denied")
    return service


Service = Annotated[ResearchEngine, Depends(engine)]


@router.get("/llm/providers")
async def providers(service: Service) -> list[ProviderInfo]:
    return service.providers()


@router.get("/llm/models")
async def models(service: Service, provider: LLMProvider) -> list[ModelCapabilities]:
    return service.models(provider)


@router.post("/research/run")
async def run(service: Service, payload: ResearchRequest) -> ResearchRun:
    return await service.run(payload)


@router.get("/research/runs/{run_id}")
async def retained(service: Service, run_id: UUID) -> ResearchRun:
    return await service.retained(run_id)


@router.get("/research/latest")
async def latest(service: Service) -> ResearchRun:
    return await service.retained()


@router.get("/research/evidence/{snapshot_id}")
async def evidence(
    service: Service,
    request: Request,
    snapshot_id: Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")],
) -> EvidenceSnapshot:
    try:
        return await service.retained_snapshot(snapshot_id)
    except ResearchError:
        return request.app.state.council_engine.snapshot(snapshot_id)

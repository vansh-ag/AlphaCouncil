"""Local job submission, control and durable SSE replay."""

import asyncio
from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from starlette.requests import ClientDisconnect

from backend.api.research import Service
from backend.db.jobs import JobError
from backend.db.schema import TERMINAL
from backend.jobs.manager import JobManager
from backend.schemas.council import CouncilRequest, CouncilRun
from backend.schemas.jobs import Job, JobKind, JobState, ProgressEvent
from backend.schemas.research import ResearchRequest, ResearchRun

router = APIRouter(prefix="/api/v1/jobs", tags=["Research jobs"])
Key = Annotated[
    str | None,
    Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$"),
]


def manager(request: Request, _research: Service) -> JobManager:
    if request.app.state.jobs is None:
        raise JobError("database_disabled", 503)
    return request.app.state.jobs


Manager = Annotated[JobManager, Depends(manager)]


def public(row) -> Job:
    base = f"/api/v1/jobs/{row.id}"
    return Job(
        job_id=row.id,
        kind=row.kind,
        status=row.status,
        created_at=row.created_at,
        started_at=row.started_at,
        completed_at=row.completed_at,
        cancel_requested_at=row.cancel_requested_at,
        heartbeat_at=row.heartbeat_at,
        result_id=row.result_id,
        snapshot_id=row.snapshot_id,
        failure=row.failure,
        status_url=base,
        events_url=base + "/events",
        result_url=base + "/result",
    )


@router.post("/research", status_code=202)
async def submit_research(
    payload: ResearchRequest, service: Manager, response: Response, key: Key = None
) -> Job:
    job = public(await service.submit("research", payload, key))
    response.headers["Location"] = job.status_url
    return job


@router.post("/council", status_code=202)
async def submit_council(
    payload: CouncilRequest, service: Manager, response: Response, key: Key = None
) -> Job:
    job = public(await service.submit("council", payload, key))
    response.headers["Location"] = job.status_url
    return job


@router.get("")
async def list_jobs(
    service: Manager,
    status: JobState | None = None,
    kind: JobKind | None = None,
    offset: Annotated[int, Query(ge=0, le=100000)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[Job]:
    return [
        public(row)
        for row in await service.repo.list(status=status, kind=kind, offset=offset, limit=limit)
    ]


@router.get("/{job_id}")
async def get_job(job_id: UUID, service: Manager) -> Job:
    return public(await service.repo.get(job_id))


@router.post("/{job_id}/cancel", status_code=202)
async def cancel(job_id: UUID, service: Manager) -> Job:
    return public(await service.cancel(job_id))


@router.get("/{job_id}/result")
async def result(job_id: UUID, service: Manager) -> CouncilRun | ResearchRun | dict:
    row = await service.repo.get(job_id)
    if row.result_id:
        model = CouncilRun if row.kind == "council" else ResearchRun
        run = await service.repo.runs.get(model, UUID(row.result_id))
        if run is not None:
            return run
    if row.partial and row.status in TERMINAL:
        return {"status": row.status, "snapshot_id": row.snapshot_id, "partial": row.partial}
    raise JobError("result_unavailable", 409 if row.status not in TERMINAL else 404)


async def replay(service: JobManager, job_id: str, cursor: int):
    interval = service.settings.sse_heartbeat_interval_seconds
    loop = asyncio.get_running_loop()
    heartbeat = loop.time() + interval
    batch = service.settings.sse_replay_batch_size
    yield ": connected\n\n"
    while True:
        state, rows = await service.repo.replay(job_id, cursor, batch)
        for row in rows:
            cursor = row.sequence
            identifier = f"{job_id}:{cursor}"
            event = ProgressEvent(
                id=identifier,
                job_id=job_id,
                sequence=cursor,
                type=row.type,
                stage=row.stage,
                created_at=row.created_at,
                message=row.type.replace("_", " ").capitalize(),
                metadata=row.metadata,
            )
            yield f"id: {identifier}\nevent: {row.type}\ndata: {event.model_dump_json()}\n\n"
        if len(rows) == batch:
            continue
        if state in TERMINAL:
            return
        if loop.time() >= heartbeat:
            yield ": heartbeat\n\n"
            heartbeat = loop.time() + interval
        await asyncio.sleep(min(0.25, interval))


class StreamResponse(StreamingResponse):
    def __init__(self, content, release: Callable[[], None]):
        super().__init__(
            content,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self.release = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        except ClientDisconnect:
            pass
        finally:
            self.release()


@router.get("/{job_id}/events")
async def stream(
    job_id: UUID,
    request: Request,
    service: Manager,
    last_id: Annotated[str | None, Header(alias="Last-Event-ID", max_length=60)] = None,
):
    row = await service.repo.get(job_id)
    cursor = 0
    if last_id is not None:
        prefix, _, number = last_id.partition(":")
        if prefix != row.id or not number.isascii() or not number.isdecimal() or len(number) > 18:
            raise JobError("invalid_event_id", 400)
        cursor = int(number)
    state = request.app.state
    if state.sse_connections >= service.settings.sse_max_connections:
        raise JobError("stream_limit", 429)
    state.sse_connections += 1

    def release():
        state.sse_connections -= 1

    return StreamResponse(replay(service, row.id, cursor), release)

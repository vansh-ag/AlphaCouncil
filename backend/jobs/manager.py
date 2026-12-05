"""One bounded worker using the durable queue as its source of truth."""

import asyncio
import logging
from uuid import UUID, uuid4

from backend.config import Settings
from backend.council.budget import run_timeout
from backend.db.jobs import JobRepository
from backend.db.session import DatabaseError
from backend.jobs.context import job_context
from backend.market_data.base import MarketDataError
from backend.research.prompts import canonical, digest
from backend.research.service import ResearchError
from backend.schemas.council import CouncilRequest
from backend.schemas.research import ResearchRequest

LOG = logging.getLogger(__name__)


class JobManager:
    def __init__(self, repo: JobRepository, research, council, settings: Settings):
        self.repo, self.research, self.council, self.settings = repo, research, council, settings
        self.owner = str(uuid4())
        self.wake = asyncio.Event()
        self.stopping = False
        self.worker: asyncio.Task | None = None
        self.active: tuple[str, asyncio.Task] | None = None

    async def start(self):
        await self.repo.recover()
        self.worker = asyncio.create_task(self._work(), name="alphacouncil-worker")

    async def submit(self, kind, payload: ResearchRequest | CouncilRequest, key: str | None):
        research = payload if kind == "research" else payload.research_request()
        provider, model = self.research.settings_for(research)
        data = payload.model_dump(mode="json")
        data.update(provider=provider, model=model)
        if kind == "council":
            data["debate_rounds"] = self.council.rounds(payload)
        if payload.as_of:
            from backend.db.runs import utc

            data["as_of"] = utc(payload.as_of)
        row = await self.repo.submit(
            kind, data, digest(canonical([kind, data])), key, self.settings.job_max_queued_runs
        )
        self.wake.set()
        return row

    async def cancel(self, job_id: UUID):
        row = await self.repo.cancel(job_id)
        if row.status == "CANCELLATION_REQUESTED" and self.active and self.active[0] == str(job_id):
            self.active[1].cancel()
        return row

    async def close(self):
        self.stopping = True
        self.wake.set()
        if self.worker is None:
            return
        try:
            await asyncio.wait_for(
                asyncio.shield(self.worker), self.settings.job_shutdown_grace_seconds
            )
        except TimeoutError:
            if self.active:
                self.active[1].cancel()
                await self.worker
            else:
                self.worker.cancel()
                await asyncio.gather(self.worker, return_exceptions=True)

    async def _work(self):
        while not self.stopping:
            self.wake.clear()
            try:
                row = await self.repo.claim(self.owner)
                if row:
                    task = asyncio.create_task(self._execute(row))
                    self.active = row.id, task
                    try:
                        await task
                    except asyncio.CancelledError:
                        status = "INTERRUPTED" if self.stopping else "CANCELLED"
                        await self.repo.finish(
                            row.id,
                            self.owner,
                            status,
                            failure="worker_stopped" if self.stopping else "cancel_requested",
                        )
                    finally:
                        self.active = None
                    continue
            except DatabaseError:
                LOG.warning("Background database operation failed")
            try:
                await asyncio.wait_for(self.wake.wait(), 1)
            except TimeoutError:
                pass

    async def _heartbeat(self, job_id):
        while True:
            await asyncio.sleep(self.settings.job_heartbeat_interval_seconds)
            await self.repo.heartbeat(job_id, self.owner)

    async def _execute(self, row):
        token = job_context.set(row.id)
        heartbeat = asyncio.create_task(self._heartbeat(row.id))
        try:
            current = await self.repo.get(row.id)
            if current.status != "RUNNING":
                await self.repo.finish(row.id, self.owner, "CANCELLED", failure="cancel_requested")
                return
            if row.kind == "research":
                payload = ResearchRequest.model_validate(row.request)
                run = self.research.run(payload)
                timeout = self.settings.llm_run_timeout_seconds or 120
            else:
                payload = CouncilRequest.model_validate(row.request)
                run = self.council.run(payload)
                timeout = run_timeout(self.settings)
            # Existing stage deadlines remain in the engines. Include time for durable writes.
            async with asyncio.timeout(timeout + 5):
                result = await run
            status = result.status.upper() if row.kind == "research" else result.state
            if status == "COMPLETE":
                status = "COMPLETED"
            await self.repo.finish(
                row.id,
                self.owner,
                status,
                result_id=str(result.run_id),
                failure=getattr(result, "reason", None),
            )
        except (ResearchError, MarketDataError) as error:
            await self.repo.finish(row.id, self.owner, "FAILED", failure=error.code)
        except TimeoutError:
            await self.repo.finish(
                row.id, self.owner, "INTERRUPTED", failure="job_deadline_exceeded"
            )
        except Exception:
            LOG.warning("Background research job failed")
            await self.repo.finish(row.id, self.owner, "FAILED", failure="execution_error")
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            job_context.reset(token)

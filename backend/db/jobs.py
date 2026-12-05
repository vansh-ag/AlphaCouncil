"""Atomic SQLite job transitions, replay cursor and inference accounting."""

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import sqlalchemy as sa

from backend.db.runs import RunRepository, utc
from backend.db.schema import ACTIVE, TERMINAL, attempts, events, jobs, reservations
from backend.db.session import Database, DatabaseError
from backend.llm.budget import Ledger
from backend.llm.registry import MODELS
from backend.schemas.llm import LLMRequest, LLMResponse


class JobError(Exception):
    def __init__(self, code: str, status: int):
        self.code, self.status = code, status
        super().__init__(code)


class JobRepository:
    def __init__(self, db: Database, runs: RunRepository):
        self.db, self.runs = db, runs

    async def _event(self, connection, job_id, name, stage, metadata=None):
        sequence = await connection.scalar(
            sa.select(sa.func.max(events.c.sequence)).where(events.c.job_id == job_id)
        )
        await connection.execute(
            events.insert().values(
                job_id=job_id,
                sequence=(sequence or 0) + 1,
                type=name,
                stage=stage,
                created_at=utc(),
                metadata=metadata or {},
            )
        )

    async def _get(self, connection, job_id):
        return (
            (await connection.execute(sa.select(jobs).where(jobs.c.id == str(job_id))))
            .mappings()
            .first()
        )

    async def get(self, job_id: UUID | str):
        async with self.db.transaction() as connection:
            row = await self._get(connection, job_id)
            if row is None:
                raise JobError("job_not_found", 404)
            return row

    async def submit(self, kind, payload, fingerprint, key, queue_limit):
        async with self.db.transaction(write=True) as connection:
            if key is not None:
                old = (
                    (await connection.execute(sa.select(jobs).where(jobs.c.idempotency_key == key)))
                    .mappings()
                    .first()
                )
                if old is not None:
                    if old.fingerprint != fingerprint:
                        raise JobError("idempotency_conflict", 409)
                    return old
            size = await connection.scalar(
                sa.select(sa.func.count()).select_from(jobs).where(jobs.c.status == "QUEUED")
            )
            if size >= queue_limit:
                raise JobError("queue_full", 429)
            job_id = str(uuid4())
            await connection.execute(
                jobs.insert().values(
                    id=job_id,
                    kind=kind,
                    status="QUEUED",
                    created_at=utc(),
                    request=payload,
                    fingerprint=fingerprint,
                    idempotency_key=key,
                )
            )
            await self._event(connection, job_id, "JOB_QUEUED", "QUEUED")
            return await self._get(connection, job_id)

    async def claim(self, owner: str):
        async with self.db.transaction(write=True) as connection:
            job_id = await connection.scalar(
                sa.select(jobs.c.id)
                .where(jobs.c.status == "QUEUED")
                .order_by(jobs.c.created_at, jobs.c.id)
                .limit(1)
            )
            if job_id is None:
                return None
            now = utc()
            changed = await connection.execute(
                jobs.update()
                .where(jobs.c.id == job_id, jobs.c.status == "QUEUED")
                .values(status="RUNNING", started_at=now, heartbeat_at=now, owner=owner)
            )
            if changed.rowcount != 1:
                return None
            await self._event(connection, job_id, "JOB_STARTED", "RUNNING")
            return await self._get(connection, job_id)

    async def cancel(self, job_id: UUID):
        async with self.db.transaction(write=True) as connection:
            row = await self._get(connection, job_id)
            if row is None:
                raise JobError("job_not_found", 404)
            if row.status in TERMINAL:
                raise JobError("job_already_terminal", 409)
            if row.status != "CANCELLATION_REQUESTED":
                status = "CANCELLED" if row.status == "QUEUED" else "CANCELLATION_REQUESTED"
                now = utc()
                await connection.execute(
                    jobs.update()
                    .where(jobs.c.id == row.id, jobs.c.status == row.status)
                    .values(
                        status=status,
                        cancel_requested_at=now,
                        completed_at=now if status == "CANCELLED" else None,
                    )
                )
                await self._event(connection, row.id, f"JOB_{status}", status)
            return await self._get(connection, job_id)

    async def finish(self, job_id, owner, status, *, result_id=None, failure=None):
        if status not in TERMINAL:
            raise ValueError("Job completion requires a terminal state.")
        async with self.db.transaction(write=True) as connection:
            row = await self._get(connection, job_id)
            if row is None or row.owner != owner or row.status not in ACTIVE[1:]:
                return
            if row.status == "CANCELLATION_REQUESTED" and status != "INTERRUPTED":
                status, failure = "CANCELLED", "cancel_requested"
            await connection.execute(
                jobs.update()
                .where(jobs.c.id == job_id, jobs.c.status == row.status, jobs.c.owner == owner)
                .values(
                    status=status,
                    completed_at=utc(),
                    result_id=result_id or row.result_id,
                    failure=failure,
                )
            )
            await self._event(
                connection, job_id, f"JOB_{status}", status, {"reason": failure} if failure else {}
            )

    async def recover(self):
        async with self.db.transaction(write=True) as connection:
            interrupted = (
                await connection.scalars(sa.select(jobs.c.id).where(jobs.c.status.in_(ACTIVE[1:])))
            ).all()
            if interrupted:
                await connection.execute(
                    jobs.update()
                    .where(jobs.c.id.in_(interrupted))
                    .values(status="INTERRUPTED", completed_at=utc(), failure="worker_restarted")
                )
                for job_id in interrupted:
                    await self._event(
                        connection,
                        job_id,
                        "JOB_INTERRUPTED",
                        "INTERRUPTED",
                        {"reason": "worker_restarted"},
                    )

    async def heartbeat(self, job_id, owner):
        async with self.db.transaction(write=True) as connection:
            await connection.execute(
                jobs.update()
                .where(jobs.c.id == job_id, jobs.c.owner == owner, jobs.c.status.in_(ACTIVE[1:]))
                .values(heartbeat_at=utc())
            )

    async def progress(self, job_id, name, stage, *, snapshot=None, partial=None, result_id=None):
        async with self.db.transaction(write=True) as connection:
            row = await self._get(connection, job_id)
            if row is None or row.status not in ACTIVE[1:]:
                return
            values = {}
            if snapshot is not None:
                await self.runs.save_snapshot(connection, snapshot)
                values["snapshot_id"] = snapshot.snapshot_id
            if partial is not None:
                values["partial"] = {**(row.partial or {}), **partial}
            if result_id is not None:
                values["result_id"] = str(result_id)
            if values:
                await connection.execute(jobs.update().where(jobs.c.id == job_id).values(**values))
            await self._event(connection, job_id, name, stage)

    async def replay(self, job_id: str, after: int, size: int):
        async with self.db.transaction() as connection:
            # Read state before events, including a terminal transition visible to this read.
            state = await connection.scalar(sa.select(jobs.c.status).where(jobs.c.id == job_id))
            rows = (
                (
                    await connection.execute(
                        sa.select(events)
                        .where(events.c.job_id == job_id, events.c.sequence > after)
                        .order_by(events.c.sequence)
                        .limit(size)
                    )
                )
                .mappings()
                .all()
            )
            return state, rows

    async def list(self, *, status, kind, offset, limit):
        query = sa.select(jobs)
        if status:
            query = query.where(jobs.c.status == status)
        if kind:
            query = query.where(jobs.c.kind == kind)
        async with self.db.transaction() as connection:
            return (
                (
                    await connection.execute(
                        query.order_by(jobs.c.created_at.desc(), jobs.c.id.desc())
                        .offset(offset)
                        .limit(limit)
                    )
                )
                .mappings()
                .all()
            )

    async def reserve(
        self,
        run_id: str,
        job_id: str | None,
        ledger: Ledger,
        day: date,
        tokens: int,
        cost: Decimal,
        count: int,
        daily_limit: Decimal | None,
    ):
        if (
            ledger.tokens + tokens > ledger.max_tokens
            or ledger.cost + cost > ledger.max_cost
            or ledger.attempts + count > ledger.max_attempts
        ):
            return False
        # Check the in-memory run ledger again under the write lock after awaiting acquisition.
        async with self.db.transaction(write=True) as connection:
            totals = (
                await connection.execute(
                    sa.select(
                        reservations.c.tokens, reservations.c.cost, reservations.c.attempts
                    ).where(reservations.c.run_id == run_id)
                )
            ).all()
            if (
                sum(r.tokens for r in totals) + tokens > ledger.max_tokens
                or sum((Decimal(r.cost) for r in totals), Decimal(0)) + cost > ledger.max_cost
                or sum(r.attempts for r in totals) + count > ledger.max_attempts
            ):
                return False
            if daily_limit is not None:
                daily = (
                    await connection.scalars(
                        sa.select(reservations.c.cost).where(reservations.c.day == day.isoformat())
                    )
                ).all()
                if sum(map(Decimal, daily), Decimal(0)) + cost > daily_limit:
                    return False
            if job_id:
                state = await connection.scalar(sa.select(jobs.c.status).where(jobs.c.id == job_id))
                if state != "RUNNING":
                    return False
            await connection.execute(
                reservations.insert().values(
                    job_id=job_id,
                    run_id=run_id,
                    day=day.isoformat(),
                    cost=str(cost),
                    tokens=tokens,
                    attempts=count,
                    limits={
                        "tokens": ledger.max_tokens,
                        "cost_usd": str(ledger.max_cost),
                        "attempts": ledger.max_attempts,
                    },
                )
            )
            if job_id:
                await self._event(
                    connection,
                    job_id,
                    "BUDGET_RESERVED",
                    "BUDGET",
                    {"tokens": tokens, "estimated_usd": str(cost), "attempts": count},
                )
        ledger.tokens += tokens
        ledger.cost += cost
        ledger.attempts += count
        return True

    async def dispatch(
        self,
        run_id: str,
        job_id: str | None,
        provider,
        request: LLMRequest,
        stage,
        participant,
        number,
        purpose,
    ):
        async with self.db.transaction(write=True) as connection:
            if job_id:
                state = await connection.scalar(sa.select(jobs.c.status).where(jobs.c.id == job_id))
                if state != "RUNNING":
                    return None
            reserved = await connection.scalar(
                sa.select(sa.func.sum(reservations.c.attempts)).where(
                    reservations.c.run_id == run_id
                )
            )
            dispatched = await connection.scalar(
                sa.select(sa.func.count()).select_from(attempts).where(attempts.c.run_id == run_id)
            )
            if dispatched >= (reserved or 0):
                raise DatabaseError("Durable inference reservation unavailable.")
            result = await connection.execute(
                attempts.insert().values(
                    run_id=run_id,
                    job_id=job_id,
                    provider=provider,
                    model=request.model,
                    stage=stage,
                    participant=participant,
                    number=number,
                    purpose=purpose,
                    dispatched_at=utc(),
                    pricing_version=MODELS[provider, request.model].pricing.version,
                )
            )
            if job_id:
                await self._event(
                    connection,
                    job_id,
                    "GENERATION_STARTED",
                    stage,
                    {"participant": participant, "attempt": number},
                )
            return result.inserted_primary_key[0]

    async def complete_attempt(
        self, identifier: int, job_id: str | None, stage: str, response: LLMResponse
    ):
        async with self.db.transaction(write=True) as connection:
            await connection.execute(
                attempts.update()
                .where(attempts.c.id == identifier)
                .values(
                    completed_at=utc(),
                    response=response.model_dump(mode="json"),
                )
            )
            if job_id:
                await self._event(
                    connection,
                    job_id,
                    "GENERATION_FINISHED",
                    stage,
                    {
                        "attempt": response.attempt,
                        "outcome": "error" if response.error else "returned",
                    },
                )

    async def usage_rows(self, job_id, provider):
        query = sa.select(attempts.c.provider, attempts.c.job_id, attempts.c.response)
        if job_id:
            query = query.where(attempts.c.job_id == str(job_id))
        if provider:
            query = query.where(attempts.c.provider == provider)
        async with self.db.transaction() as connection:
            stream = await connection.stream(query)
            async for row in stream:
                yield row

    async def reserved_totals(self, job_id, provider):
        query = sa.select(reservations.c.tokens, reservations.c.attempts, reservations.c.cost)
        if job_id:
            query = query.where(reservations.c.job_id == str(job_id))
        if provider:
            query = query.where(
                reservations.c.run_id.in_(
                    sa.select(attempts.c.run_id).where(attempts.c.provider == provider)
                )
            )
        tokens = count = 0
        cost = Decimal(0)
        async with self.db.transaction() as connection:
            stream = await connection.stream(query)
            async for row in stream:
                tokens += row.tokens
                count += row.attempts
                cost += Decimal(row.cost)
        return tokens, count, cost

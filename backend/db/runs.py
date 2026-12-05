"""Typed storage of immutable snapshots and validated public run payloads."""

import json
from datetime import UTC, datetime
from typing import TypeVar
from uuid import UUID

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from backend.db.schema import ACTIVE, jobs, run_symbols, runs, snapshots
from backend.db.session import Database, DatabaseError
from backend.research.prompts import canonical, digest
from backend.schemas.council import CouncilRun
from backend.schemas.impact import ImpactMappingRun
from backend.schemas.news import NewsRun
from backend.schemas.research import EvidenceSnapshot, Horizon, ResearchRun

Run = TypeVar("Run", NewsRun, ImpactMappingRun, ResearchRun, CouncilRun)
KINDS = {
    NewsRun: "news",
    ImpactMappingRun: "impact",
    ResearchRun: "research",
    CouncilRun: "council",
}
PAYLOAD_VERSION = 1


def utc(value: datetime | None = None) -> str:
    return (value or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="microseconds")


def verify_snapshot(snapshot: EvidenceSnapshot):
    data = snapshot.model_dump(
        mode="json", exclude={"snapshot_id", "content_hash", "estimated_input_tokens"}
    )
    data["as_of"] = snapshot.as_of.isoformat()
    if (
        snapshot.snapshot_id != snapshot.content_hash
        or digest(canonical(data)) != snapshot.content_hash
    ):
        raise DatabaseError("Stored evidence snapshot integrity verification failed.")


class RunRepository:
    def __init__(self, db: Database):
        self.db = db

    async def save_snapshot(self, connection: AsyncConnection, snapshot: EvidenceSnapshot):
        verify_snapshot(snapshot)
        query = sa.select(snapshots.c.payload).where(snapshots.c.id == snapshot.snapshot_id)
        existing = await connection.scalar(query)
        payload = canonical(snapshot.model_dump(mode="json"))
        if existing is None:
            await connection.execute(
                snapshots.insert().values(
                    id=snapshot.snapshot_id,
                    security_id=snapshot.security_id,
                    horizon=snapshot.horizon,
                    as_of=utc(snapshot.as_of),
                    created_at=utc(),
                    version=PAYLOAD_VERSION,
                    payload=payload,
                )
            )
        else:
            verify_snapshot(EvidenceSnapshot.model_validate_json(existing))

    async def save(
        self,
        run: Run,
        snapshot: EvidenceSnapshot | None = None,
        *,
        instrument_key: str | None = None,
        horizon: Horizon | None = None,
        job_id: str | None = None,
    ):
        kind = KINDS[type(run)]
        data = run.model_dump(mode="json")
        identifier = str(run.run_id)
        related = data.get("research_run_id") or data.get("news_run_id")
        started = getattr(run, "started_at", None) or run.timings[0].started_at
        completed = getattr(run, "completed_at", None) or run.timings[-1].started_at
        async with self.db.transaction(write=True) as connection:
            if await connection.scalar(sa.select(runs.c.id).where(runs.c.id == identifier)):
                return
            if snapshot is not None:
                await self.save_snapshot(connection, snapshot)
            if related and not await connection.scalar(
                sa.select(runs.c.id).where(runs.c.id == related)
            ):
                related = None
            await connection.execute(
                runs.insert().values(
                    id=identifier,
                    kind=kind,
                    status=data.get("status", data.get("state")),
                    security_id=data.get("security_id"),
                    instrument_key=data.get("instrument_key", instrument_key),
                    symbol=snapshot.symbols[0] if snapshot and snapshot.symbols else None,
                    horizon=data.get("horizon", horizon),
                    provider=data.get("provider"),
                    model=data.get("model"),
                    signal=data.get("final_signal"),
                    created_at=utc(started),
                    completed_at=utc(completed),
                    related_id=related,
                    snapshot_id=snapshot.snapshot_id if snapshot else None,
                    version=PAYLOAD_VERSION,
                    payload=canonical(data),
                )
            )
            if snapshot and snapshot.symbols:
                await connection.execute(
                    run_symbols.insert(),
                    [{"run_id": identifier, "symbol": symbol} for symbol in snapshot.symbols],
                )
            if job_id is not None:
                await connection.execute(
                    jobs.update()
                    .where(jobs.c.id == job_id, jobs.c.status.in_(ACTIVE[1:]))
                    .values(result_id=identifier)
                )

    async def snapshot(self, identifier: str) -> EvidenceSnapshot | None:
        async with self.db.transaction() as connection:
            return await self._snapshot(connection, identifier)

    async def _snapshot(self, connection: AsyncConnection, identifier: str):
        row = (
            await connection.execute(
                sa.select(snapshots.c.version, snapshots.c.payload).where(
                    snapshots.c.id == identifier
                )
            )
        ).first()
        if row is None:
            return None
        if row.version != PAYLOAD_VERSION:
            raise DatabaseError("Unsupported stored evidence version.")
        try:
            snapshot = EvidenceSnapshot.model_validate_json(row.payload)
        except ValidationError:
            raise DatabaseError("Stored evidence payload is invalid.") from None
        verify_snapshot(snapshot)
        return snapshot

    async def get(
        self, model: type[Run], identifier: UUID | None = None, **filters: str
    ) -> Run | None:
        query = sa.select(runs.c.version, runs.c.payload, runs.c.snapshot_id).where(
            runs.c.kind == KINDS[model]
        )
        if identifier is not None:
            query = query.where(runs.c.id == str(identifier))
        for key, value in filters.items():
            if value is not None:
                query = query.where(runs.c[key] == value)
        query = query.order_by(runs.c.completed_at.desc(), runs.c.id.desc()).limit(1)
        async with self.db.transaction() as connection:
            row = (await connection.execute(query)).first()
            if row is None:
                return None
            if row.version != PAYLOAD_VERSION:
                raise DatabaseError("Unsupported stored result version.")
            try:
                if model is CouncilRun:
                    value = json.loads(row.payload)
                    if not isinstance(value, dict):
                        raise ValueError
                    value["evidence_snapshot"] = await self._snapshot(connection, row.snapshot_id)
                    return model.model_validate(value)
                return model.model_validate_json(row.payload)
            except ValueError:
                raise DatabaseError("Stored result payload is invalid.") from None

    async def history(
        self,
        kind: str,
        *,
        filters: dict,
        after: tuple[str, str] | None,
        start: datetime | None,
        end: datetime | None,
        limit: int,
    ):
        columns = (
            "id",
            "kind",
            "status",
            "security_id",
            "symbol",
            "instrument_key",
            "horizon",
            "provider",
            "model",
            "signal",
            "created_at",
            "completed_at",
            "snapshot_id",
        )
        query = sa.select(*(runs.c[k] for k in columns)).where(runs.c.kind == kind)
        for key, value in filters.items():
            if value is None:
                continue
            if key == "symbol":
                candidates = sa.select(run_symbols.c.run_id).where(
                    run_symbols.c.symbol == value.upper()
                )
                query = query.where(runs.c.id.in_(candidates))
            else:
                query = query.where(runs.c[key] == value)
        if start:
            query = query.where(runs.c.created_at >= utc(start))
        if end:
            query = query.where(runs.c.created_at <= utc(end))
        if after:
            time, identifier = after
            query = query.where(
                sa.or_(
                    runs.c.created_at < time,
                    sa.and_(runs.c.created_at == time, runs.c.id < identifier),
                )
            )
        async with self.db.transaction() as connection:
            if filters.get("symbol") and not filters.get("security_id"):
                identities = await connection.execute(
                    sa.select(runs.c.security_id)
                    .where(runs.c.id.in_(candidates))
                    .distinct()
                    .limit(2)
                )
                if len(identities.all()) > 1:
                    raise ValueError("ambiguous_symbol")
            return (
                (
                    await connection.execute(
                        query.order_by(runs.c.created_at.desc(), runs.c.id.desc()).limit(limit + 1)
                    )
                )
                .mappings()
                .all()
            )

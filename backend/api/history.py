"""Compact cursor-based retained research history and usage totals."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import AwareDatetime, BaseModel

from backend.api.jobs import Manager
from backend.db.jobs import JobError
from backend.db.runs import utc
from backend.schemas.council import Signal
from backend.schemas.llm import LLMProvider, TokenUsage
from backend.schemas.research import Horizon

router = APIRouter(prefix="/api/v1", tags=["Research history"])


class Filters(BaseModel):
    security_id: Annotated[str | None, Query(max_length=64)] = None
    symbol: Annotated[str | None, Query(min_length=1, max_length=64)] = None
    provider: LLMProvider | None = None
    model: Annotated[str | None, Query(max_length=80)] = None
    horizon: Horizon | None = None
    status: Annotated[str | None, Query(max_length=24)] = None
    signal: Signal | None = None
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    cursor: Annotated[str | None, Query(max_length=100)] = None
    limit: Annotated[int, Query(ge=1, le=100)] = 20


class RunSummary(BaseModel):
    id: UUID
    kind: str
    status: str
    security_id: str
    symbol: str | None
    instrument_key: str | None
    horizon: Horizon | None
    provider: LLMProvider
    model: str | None
    signal: Signal | None
    created_at: AwareDatetime
    completed_at: AwareDatetime
    snapshot_id: str


class HistoryPage(BaseModel):
    items: list[RunSummary]
    next_cursor: str | None


async def history(service: Manager, kind: str, filters: Filters) -> HistoryPage:
    after = None
    if filters.cursor:
        try:
            stamp, identifier = filters.cursor.split("|")
            time = datetime.fromisoformat(stamp)
            if time.utcoffset() is None:
                raise ValueError
            after = utc(time), str(UUID(identifier))
        except ValueError:
            raise JobError("invalid_cursor", 422) from None
    if filters.start and filters.end and filters.start > filters.end:
        raise JobError("invalid_date_range", 422)
    fields = filters.model_dump(exclude={"cursor", "limit", "start", "end"})
    if fields["status"]:
        fields["status"] = (
            fields["status"].lower() if kind == "research" else fields["status"].upper()
        )
    try:
        rows = await service.repo.runs.history(
            kind,
            filters=fields,
            after=after,
            start=filters.start,
            end=filters.end,
            limit=filters.limit,
        )
    except ValueError:
        raise JobError("ambiguous_symbol", 409) from None
    visible = rows[: filters.limit]
    cursor = f"{visible[-1].created_at}|{visible[-1].id}" if len(rows) > filters.limit else None
    return HistoryPage(
        items=[RunSummary.model_validate(dict(row)) for row in visible], next_cursor=cursor
    )


@router.get("/research/history")
async def research_history(service: Manager, filters: Annotated[Filters, Query()]) -> HistoryPage:
    return await history(service, "research", filters)


@router.get("/council/history")
async def council_history(service: Manager, filters: Annotated[Filters, Query()]) -> HistoryPage:
    return await history(service, "council", filters)


class UsageSummary(BaseModel):
    dispatched_attempts: int
    returned_attempts: int
    uncertain_attempts: int
    reported_token_totals: dict[str, int | None]
    missing_token_counts: dict[str, int]
    estimated_cost_usd: Decimal | None
    attempts_without_cost: int
    actual_billed_usd: None = None
    reserved_tokens: int
    reserved_attempts: int
    reserved_cost_usd: Decimal


@router.get("/usage/summary")
async def usage(
    service: Manager, job_id: UUID | None = None, provider: LLMProvider | None = None
) -> UsageSummary:
    keys = tuple(TokenUsage.model_fields)
    counters = {k: 0 for k in keys}
    missing = dict(counters)
    dispatched = returned = without_cost = 0
    cost = Decimal(0)
    if job_id:
        await service.repo.get(job_id)
    async for row in service.repo.usage_rows(job_id, provider):
        response = row.response or {}
        tokens = response.get("usage", {})
        dispatched += 1
        returned += int(row.response is not None)
        for key in keys:
            if (value := tokens.get(key)) is None:
                missing[key] += 1
            else:
                counters[key] += value
        if (value := response.get("estimated_cost_usd")) is None:
            without_cost += 1
        else:
            cost += Decimal(value)
    reserved_tokens, reserved_attempts, reserved_cost = await service.repo.reserved_totals(
        job_id, provider
    )
    return UsageSummary(
        dispatched_attempts=dispatched,
        returned_attempts=returned,
        uncertain_attempts=dispatched - returned,
        reported_token_totals={
            k: n if missing[k] < dispatched else None for k, n in counters.items()
        },
        missing_token_counts=missing,
        estimated_cost_usd=cost if without_cost < dispatched else None,
        attempts_without_cost=without_cost,
        reserved_tokens=reserved_tokens,
        reserved_attempts=reserved_attempts,
        reserved_cost_usd=reserved_cost,
    )

"""Public durable jobs and progress contracts."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from backend.schemas.llm import Frozen

JobKind = Literal["research", "council"]
JobState = Literal[
    "QUEUED",
    "RUNNING",
    "CANCELLATION_REQUESTED",
    "COMPLETED",
    "PARTIAL",
    "ABSTAINED",
    "FAILED",
    "CANCELLED",
    "INTERRUPTED",
]


class Job(Frozen):
    job_id: UUID
    kind: JobKind
    status: JobState
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    cancel_requested_at: datetime | None
    heartbeat_at: datetime | None
    result_id: UUID | None
    snapshot_id: str | None
    failure: str | None
    status_url: str
    events_url: str
    result_url: str


class ProgressEvent(Frozen):
    id: str
    job_id: UUID
    sequence: int
    type: str
    stage: str
    created_at: datetime
    message: str
    metadata: dict = Field(default_factory=dict)

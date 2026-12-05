"""Associate orchestration tasks with durable jobs without passing HTTP state."""

from contextvars import ContextVar
from uuid import UUID

job_context: ContextVar[str | None] = ContextVar("job_context", default=None)
run_context: ContextVar[UUID | None] = ContextVar("run_context", default=None)

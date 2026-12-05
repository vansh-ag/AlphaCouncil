"""Relational indexes around versioned research payloads."""

import sqlalchemy as sa

metadata = sa.MetaData()

snapshots = sa.Table(
    "evidence_snapshots",
    metadata,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("security_id", sa.String(64), nullable=False, index=True),
    sa.Column("horizon", sa.String(16), nullable=False),
    sa.Column("as_of", sa.String(32), nullable=False),
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("payload", sa.Text, nullable=False),
)
runs = sa.Table(
    "runs",
    metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("kind", sa.String(10), nullable=False),
    sa.Column("status", sa.String(24), nullable=False),
    sa.Column("security_id", sa.String(64), index=True),
    sa.Column("symbol", sa.String(64), index=True),
    sa.Column("instrument_key", sa.String(128)),
    sa.Column("horizon", sa.String(16), index=True),
    sa.Column("provider", sa.String(10)),
    sa.Column("model", sa.String(80)),
    sa.Column("signal", sa.String(24), index=True),
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.Column("completed_at", sa.String(32), nullable=False),
    sa.Column("snapshot_id", sa.ForeignKey("evidence_snapshots.id"), index=True),
    sa.Column("related_id", sa.ForeignKey("runs.id"), index=True),
    sa.Column("version", sa.Integer, nullable=False),
    sa.Column("payload", sa.Text, nullable=False),
    sa.CheckConstraint("kind IN ('news','impact','research','council')", name="run_kind"),
    sa.CheckConstraint(
        "status IN ('complete','partial','failed','unavailable','abstained',"
        "'COMPLETED','PARTIAL','ABSTAINED','FAILED','CANCELLED')",
        name="run_status",
    ),
)
sa.Index("ix_runs_kind_time", runs.c.kind, runs.c.created_at, runs.c.id)
sa.Index("ix_runs_kind_completion", runs.c.kind, runs.c.completed_at, runs.c.id)
sa.Index("ix_runs_provider_model", runs.c.provider, runs.c.model)
sa.Index("ix_runs_kind_status", runs.c.kind, runs.c.status)
run_symbols = sa.Table(
    "run_symbols",
    metadata,
    sa.Column("run_id", sa.ForeignKey("runs.id"), primary_key=True),
    sa.Column("symbol", sa.String(64), primary_key=True, index=True),
)

ACTIVE = ("QUEUED", "RUNNING", "CANCELLATION_REQUESTED")
TERMINAL = ("COMPLETED", "PARTIAL", "ABSTAINED", "FAILED", "CANCELLED", "INTERRUPTED")
jobs = sa.Table(
    "jobs",
    metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("kind", sa.String(10), nullable=False),
    sa.Column("status", sa.String(24), nullable=False),
    sa.Column("request", sa.JSON, nullable=False),
    sa.Column("fingerprint", sa.String(64), nullable=False),
    sa.Column("idempotency_key", sa.String(128), unique=True),
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.Column("started_at", sa.String(32)),
    sa.Column("completed_at", sa.String(32)),
    sa.Column("cancel_requested_at", sa.String(32)),
    sa.Column("heartbeat_at", sa.String(32)),
    sa.Column("owner", sa.String(36)),
    sa.Column("result_id", sa.ForeignKey("runs.id"), index=True),
    sa.Column("failure", sa.String(100)),
    sa.Column("partial", sa.JSON),
    sa.Column("snapshot_id", sa.ForeignKey("evidence_snapshots.id")),
    sa.CheckConstraint("kind IN ('research','council')", name="job_kind"),
    sa.CheckConstraint(f"status IN {ACTIVE + TERMINAL}", name="job_status"),
)
sa.Index("ix_jobs_status_time", jobs.c.status, jobs.c.created_at, jobs.c.id)
events = sa.Table(
    "progress_events",
    metadata,
    sa.Column("job_id", sa.ForeignKey("jobs.id"), primary_key=True),
    sa.Column("sequence", sa.Integer, primary_key=True),
    sa.Column("type", sa.String(48), nullable=False),
    sa.Column("stage", sa.String(48), nullable=False),
    sa.Column("created_at", sa.String(32), nullable=False),
    sa.Column("metadata", sa.JSON, nullable=False),
)
reservations = sa.Table(
    "budget_reservations",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("job_id", sa.ForeignKey("jobs.id"), index=True),
    sa.Column("run_id", sa.String(36), nullable=False, index=True),
    sa.Column("day", sa.String(10), index=True, nullable=False),
    sa.Column("cost", sa.String(32), nullable=False),
    sa.Column("tokens", sa.Integer, nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False),
    sa.Column("limits", sa.JSON, nullable=False),
)
attempts = sa.Table(
    "llm_attempts",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("job_id", sa.ForeignKey("jobs.id"), index=True),
    sa.Column("run_id", sa.String(36), nullable=False, index=True),
    sa.Column("provider", sa.String(10), nullable=False),
    sa.Column("model", sa.String(80), nullable=False),
    sa.Column("pricing_version", sa.String(24), nullable=False),
    sa.Column("stage", sa.String(48), nullable=False),
    sa.Column("participant", sa.String(10), nullable=False),
    sa.Column("number", sa.Integer, nullable=False),
    sa.Column("purpose", sa.String(10), nullable=False),
    sa.Column("dispatched_at", sa.String(32), nullable=False),
    sa.Column("completed_at", sa.String(32)),
    sa.Column("response", sa.JSON),
    sa.UniqueConstraint("run_id", "stage", "participant", "number", name="unique_run_attempt"),
)

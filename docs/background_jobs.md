# Background research jobs

The existing synchronous research and council routes remain available. Job requests accept the same bodies. Submit `POST /api/v1/jobs/research` or `POST /api/v1/jobs/council` and expect HTTP 202 with the durable job ID and status, events and result URLs. All job, history and usage routes reuse the existing loopback, Host and Origin checks. Public deployment requires authentication, authorization and review.

| Endpoint | Typical result |
| --- | --- |
| `GET /api/v1/jobs` | 200, ordered newest-first with optional `kind`, `status`, `offset`, `limit`. Position can shift if rows arrive between requests. |
| `GET /api/v1/jobs/{job_id}` | 200, status and timestamps. 404 for unknown IDs. |
| `POST /api/v1/jobs/{job_id}/cancel` | 202. Queued jobs become CANCELLED. Running jobs enter CANCELLATION_REQUESTED. Terminal jobs return 409. |
| `GET /api/v1/jobs/{job_id}/result` | 200 for persisted results or terminal validated checkpoints. 409 while pending without a result. 404 for missing jobs or terminal jobs without artifacts. |
| `GET /api/v1/jobs/{job_id}/events` | 200, replay and live progress until terminal. |

An optional `Idempotency-Key` consists of 1–128 letters, digits, hyphens, dots, colons or underscores. The unique key identifies the normalized request including provider/model defaults, the horizon, sources, security, rounds and refresh choice. Reuse the same key to get back the accepted job. A different request under the same key returns 409. A deliberate rerun uses a new key. Queue-full submission returns 429 and invalid payloads return 422. Credentials and account/evidence eligibility are checked by the existing engines at execution. They can produce a terminal failure or abstention without any generation.

One worker claims queued jobs in creation order. The queue defaults to 20 waiting jobs. The shared inference semaphore, per-run budgets, daily ledger and orchestration timeouts apply to both job and synchronous paths. Job status and lifecycle events commit together. Results and snapshot IDs remain durable. A disconnected progress client leaves the job running.

```mermaid
stateDiagram-v2
    [*] --> QUEUED
    QUEUED --> RUNNING
    QUEUED --> CANCELLED
    RUNNING --> CANCELLATION_REQUESTED
    CANCELLATION_REQUESTED --> CANCELLED
    RUNNING --> COMPLETED
    RUNNING --> PARTIAL
    RUNNING --> ABSTAINED
    RUNNING --> FAILED
    RUNNING --> INTERRUPTED
    CANCELLATION_REQUESTED --> INTERRUPTED
```

The worker records a heartbeat every ten seconds by default. On shutdown it stops claiming jobs and gives active work up to 15 seconds before cancelling it. A restart recovers queued jobs and marks abandoned running jobs as INTERRUPTED. Jobs with uncertain dispatch outcomes require explicit resubmission. Current calls may have reached the provider before cancellation. Estimated cost remains separate from billed cost. Run a single backend process per database. Worker leases across multiple processes and distributed exactly-once billing are beyond Phase 7.

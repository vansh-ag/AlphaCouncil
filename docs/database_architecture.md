# Database architecture

Phase 7 uses SQLAlchemy async Core and aiosqlite. The API lifespan verifies the Alembic revision before accepting requests, starts one local job worker, and disposes connections after stopping the worker and engines. Relative SQLite paths resolve from the repository root. Foreign keys and bounded busy waiting apply to every connection. WAL is enabled by default. Writes use short SQLite immediate transactions. Provider calls and SSE waits take place outside write transactions.

| Table | Role |
| --- | --- |
| `runs` | Versioned, validated news, impact, independent research and council payloads. Indexed type, timestamps, status, security, provider, model and signal support lookup. The source-run and evidence IDs are foreign keys where applicable. Council payloads contain the validated transcript, revisions, Judge and stage timing. |
| `run_symbols` | Indexed historical listing symbols. A symbol that maps to multiple canonical securities requires an identity filter. |
| `evidence_snapshots` | Content-addressed snapshot with security, horizon, analysis timestamp and schema version. Identical snapshots deduplicate by hash. The repository recomputes the content hash on retrieval. |
| `jobs` | Durable request fingerprint, unique optional idempotency key, state, owner, heartbeat, validated checkpoints, result and snapshot links. |
| `progress_events` | Ordered events keyed by job and sequence number. |
| `budget_reservations` and `llm_attempts` | Per-run reservations, IST budget date, pricing version, dispatch intent and sanitized provider-reported usage. An attempt without a stored response remains uncertain. |

Database timestamps used for ordering and comparison are UTC. Typed payloads preserve original reporting times and exchange offsets. Cost estimates are exact decimal text. Evidence retains the canonical representation used for hashing. Market and provider caches and in-flight request coalescing still live in memory. Historical run retention has no automatic deletion. Old process-local runs from previous versions are unavailable.

Persistence applies to API runs and jobs, including the existing synchronous endpoints. Standalone news probes and the direct impact sampling CLI continue to print ephemeral diagnostics. The impact CLI's retained-news mode uses the API and its durable store.

Full article bodies, raw provider completions, prompts, and hidden reasoning are outside the persistence contract. SQLite files contain private research data and should stay on the local machine under the same access restrictions as their inputs. Database growth follows run and event volume. Provision local space and keep dated backups. Archive design and a future PostgreSQL port require separate testing for locks, timestamp representation, migrations and worker ownership.

[Setup, migrations and backups](database_migrations.md) · [Job lifecycle](background_jobs.md) · [Lookup](research_history.md)

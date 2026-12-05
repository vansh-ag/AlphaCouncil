# Council debate engine

A council run analyzes one Indian equity at one analysis timestamp. The local analytics service prepares the stock profile once. Phase 5 projects permissioned observations into one immutable, hashed evidence snapshot. The council retains the original IDs, reporting periods, provenance, identity and listing keys. Horizon and participant instructions travel alongside the snapshot. A local quote-quality flag records eligibility without sending the Upstox price to an external model.

| Requested rounds | Sequence after evidence validation | Fresh generations |
| --- | --- | ---: |
| 0 | Independent Bull and Bear openings, then Judge | 3 |
| 1 (default) | Openings, parallel cross-examination, then Judge | 5 |
| 2 | Openings, parallel cross-examination, parallel rebuttal, then Judge | 7 |

Each parallel pair receives a serialization of the same prior validated state. Each role has its own system instruction. A barrier waits for both responses, validates them against that state and applies the changes before the next stage. Peer output never enters the other participant's current round. The Judge sees summaries, claims, revisions, concessions, all material challenges, rebuttals and evidence limitations. The compact transcript uses IDs to link records and omits duplicate claim bodies. The only initial collection is the stock profile. Debate stages have no retrieval or provider tools.

### Argument history

Opening IDs follow the format `BULL-CLAIM-001`. An examination challenges up to three distinct opposing claims and can acknowledge others. Unsupported, uncertain and contradictory statements have different evidentiary meanings. Every material contradiction or numerical challenge needs a citation. Each reply addresses exactly one incoming challenge and must match both the challenger and the original claim.

| Outcome | Retained state |
| --- | --- |
| Opening passes grounding | ACTIVE |
| Material challenge submitted | CHALLENGED |
| DEFEND with evidence | ACTIVE, with the challenge and defense retained |
| REVISE with a grounded replacement | Original WITHDRAWN, replacement REVISED with a `supersedes` link |
| CONCEDE | CONCEDED, excluded from affirmative Judge findings |
| ABSTAIN on a challenge | UNRESOLVED |
| Opening claim fails grounding | INVALID ID and validation code only. The council stops. |

Post-opening responses echo a context ID derived from the run ID, evidence hash and stage. IDs and findings are local to the retained run. Structural and numerical acceptance cannot settle the financial merits of a defense. The transcript and Judge findings expose the relationships for review.

### Local HTTP API

| Method | Path under `/api/v1/council` | Result |
| --- | --- | --- |
| POST | `/run` | Execute once, or reuse a compatible completed result. Returns the run and validated transcript. |
| GET | `/runs/{run_id}` | Retrieve a retained run. |
| GET | `/runs/{run_id}/transcript` | Retrieve openings, tracked claims, challenges and rebuttals. |
| GET | `/latest` | Latest retained result, optionally filtered by `instrument_key`, `provider` and `horizon`. |
| GET | `/config` | Effective limits, rounds, horizons and provider configuration status. |

Example POST body for a **synthetic instrument**:

```json
{"instrument_key":"NSE_EQ|INE002Z01015","provider":"gemini","model":"gemini-3.5-flash-lite","horizon":"medium_term","debate_rounds":2}
```

A **mocked response excerpt** from the two-round fixture illustrates the dashboard fields:

```json
{"state":"COMPLETED","requested_rounds":2,"completed_rounds":2,"final_signal":"HOLD","cache_status":"new","usage":{"input_tokens":1400,"output_tokens":560,"reasoning_tokens":84,"total_tokens":2044}}
```

The full response includes the run and snapshot identifiers, security, timestamp, provider/model, sufficiency and limitations, transcript, Judge findings, per-stage validation and timings, usage, estimated cost and abstention reason. Use the existing `GET /api/v1/research/evidence/{snapshot_id}` for source records. The example is synthetic test data.

Optional `as_of` takes an offset-aware ISO timestamp. Optional `news_run_id` and `impact_run_id` select retained sources. With `research_run_id`, the council revalidates the two retained openings and uses their exact snapshot. Security listing, provider, model, horizon, snapshot hash, validation state and any explicitly supplied source IDs or timestamp must agree. This saves two generations. Newly incurred council usage excludes the earlier independent run, whose accounting is accessible by its ID. `force_refresh` reruns the requested council stages under the same limits. Forced executions have a five-second process-local cooldown.

The API uses the existing loopback client, Host and Origin checks. Invalid requests and models return 422, missing credentials return 503, disabled inference returns 403, incompatible retained research and concurrent different council requests return 409, and expired IDs return 404. Read the final signal and state on a 200 response. Evidence or budget abstention can occur with zero generations. A partial run retains validated peer artifacts. No failed or partial run enters the result cache.

### CLI

```powershell
uv run python scripts/run_council.py --help
uv run python scripts/run_council.py --symbol TCS --provider gemini --rounds 1 --dry-run
uv run python scripts/run_council.py --symbol TCS --provider gemini --rounds 2 --dry-run
```

The default preview reads the cached catalog, selects NSE unless `--exchange BSE` is supplied, and uses point-in-time local files. It reports the security, planned stages and calls, provider readiness, evidence status, budget ceilings and blockers. It never refreshes the catalog or calls an LLM. Missing local catalog data can prevent symbol resolution. An invalid local model default appears as a blocker. No model fallback is selected. Live CLI execution requires separate approval, explicit `--live`, provider and model, credentials and enabled inference.

The Phase 7 API retains results, evidence and budget reservations in SQLite. Provider probes, result reuse and single-flight state expire in memory. Use one loopback server process. [Judge contract](council_judge.md) · [Decision eligibility](council_decision_policy.md) · [History](research_history.md)

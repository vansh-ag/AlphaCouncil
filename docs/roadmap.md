# Development roadmap

Each phase requires explicit approval. Acceptance criteria describe the minimum demonstration before advancing.

| Phase | Deliverables | Acceptance criteria |
| --- | --- | --- |
| 0. Foundation and API readiness | Locked Python environment, typed config, FastAPI endpoints, offline-first readiness CLI, tests and docs | Credential-free startup, all three routes respond, mocked probes cover success and failure, and lint and tests pass. |
| 1. Indian market data | Read-only Upstox adapter, authoritative NSE/BSE instrument lookup, quotes and historical OHLCV, calendar and staleness handling | Resolve representative NSE/BSE listings unambiguously, return provenance and timestamps, and verify missing, stale, error and closed-market cases with sanitized fixtures. |
| 2. News intelligence | Google News RSS, approved direct and official feeds, GDELT DOC, strict publication validation, grouping and ranking | Verify the cutoff with timezone-aware fixtures, preserve provenance and return up to five or ten eligible events. |
| 3. Stock and sector impact | Configurable universe and mappings from events to directly or indirectly affected entities | Evidence supports each mapped entity and uncertain associations stay explicit. |
| 4. Financial analytics | Fundamentals, sector-aware ratios, indicators, daily risk and manual stock profiles | Deterministic outputs match reference cases and explicitly handle missing data, adjustments and point-in-time controls. |
| 5. LLM providers and agents | OpenAI and Gemini adapters, Bull and Bear analyses, runtime model choice | Each provider can be configured independently, account model capabilities are verified before use, and both agents use the same evidence. |
| 6. Council workflow | Bounded asynchronous debate, rebuttals, neutral Judge and evidence-grounded signals | Bound rounds and cost, test position revisions, citations and abstention, and surface invalidation conditions. |
| 7. Backend and persistence | SQLite with migrations, durable jobs, retained evidence and run history, SSE and usage accounting | Retrieve complete saved runs after restart, replay progress, and preserve cancelled or interrupted work without replaying uncertain requests. |
| 8. Research terminal | Responsive Next.js dashboard, charts, controls, citations and history | Verify both research flows, provider selection and loading, empty, stale and error states. |
| 9. Evaluation and deployment | Point-in-time evaluations, provider comparison, security review and deployment packaging | Measure performance with reproducible cohorts, review data rights and access, and verify deployment before rollout. |

## Phase 1 handover

The catalog, quote and candle services, exchange sessions and REST endpoints are implemented against documented contracts. Account-level verification requires an Upstox Analytics token. See [progress](progress.md) for test evidence and [market data](market_data.md) for the live verification command.

## Phase 2 handover

See the [engine guide](news_engine.md), [verified sources](news_sources.md), and [progress record](progress.md).

## Phase 3 handover

The retained-news mapper provides canonical issuer identities, cautious direct relationships, sector hypotheses and bounded ranking. Indirect stock selection requires a permissioned constituent snapshot and issuer exposure evidence. See [the mapping guide](impact_mapping.md) and [verification record](progress.md).

## Phase 4 handover

Deterministic analytics and the permissioned local import workflow are complete offline. Authenticated price and fundamentals connectivity and Upstox's adjustment policy remain unverified. Event studies can build on the verified session alignment. See the [analytics guide](analytics_engine.md), [data sources](financial_data_sources.md) and [verification record](progress.md).

## Phase 5 handover

The Gemini and OpenAI adapters, immutable evidence, grounding and independently validated Bull and Bear analyses are complete offline. Authenticated access and inference remain unverified. See [providers](llm_providers.md) and [progress](progress.md).

## Phase 6 handover

The local council extends Phase 5 with validated round barriers, revision history, a neutral Judge and deterministic abstention. See the [engine guide](debate_engine.md) and [verification record](progress.md).

## Phase 7 handover

The backend adds persistent retained results, immutable evidence, background research, SSE and indexed history. Phase 8 requires approval for a loopback Next.js research terminal with security search, research submission, streamed progress, citations, history, and budget and usage views. [API lifecycle](background_jobs.md)

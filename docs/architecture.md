# Proposed architecture

## Phase 0

```mermaid
flowchart LR
    Env["Environment and local dotenv"] --> Settings["Pydantic Settings"]
    Settings --> API["FastAPI and local CORS"]
    Settings --> CLI["Readiness CLI"]
    API --> Status["Configuration-only status"]
    CLI --> Status
    CLI -->|Explicit --live| Probes["Async HTTPX read-only probes"]
    Probes --> Providers["Upstox, Tavily, OpenAI, Gemini"]
```

FastAPI serves process health and a credential-presence summary. A separate CLI can verify connectivity with explicitly enabled network requests. Live results are ephemeral. Probe results contain a configuration flag, a connectivity state and a sanitized explanation.

## Phase 1 market data

```mermaid
flowchart LR
    Routes["Market and stocks routes"] --> Service["Market data service"]
    Service --> Catalog["Instrument catalog and atomic disk snapshot"]
    Service --> Sessions["Exchange sessions and freshness"]
    Service --> Cache["Bounded quote and candle caches"]
    Catalog --> Adapter["Market data provider interface"]
    Cache --> Adapter
    Sessions --> Adapter
    Adapter --> Upstox["Upstox adapter and shared HTTPX client"]
```

Provider envelopes are validated before normalization. Search operates on an instrument catalog with exchange-specific identifiers and ISIN links. Quote freshness combines the exchange last-trade time with status and known trading windows. The application starts before provider access is needed.

## Phase 2 news

```mermaid
flowchart LR
    Trigger["News run"] --> Plan["Approved source plan and dispatch budget"]
    Plan --> Adapters["Google RSS, publisher RSS/Atom, GDELT DOC"]
    Adapters --> Cache["Bounded metadata cache"]
    Cache --> Validate["Publication window and Indian market relevance"]
    Validate --> Group["Deduplication and event grouping"]
    Group --> Rank["Classification and weighted ranking"]
    Rank --> Result["Events, evidence and diagnostics"]
```

The pipeline keeps publication claims, discovery observations and retrieval timestamps as distinct evidence fields. Discovery jobs complete independently and results remain available while retained in the current process.

## Phase 3 impact mapping

```mermaid
flowchart LR
    News["Retained news run"] --> Impact["Catalyst and entity mapping"]
    Master["Upstox instrument catalog"] --> Identity["Canonical security identities"]
    Identity --> Impact
    Snapshot["Permissioned constituent snapshot"] --> Impact
    Rules["Sector rules and issuer exposure evidence"] --> Impact
    Impact --> Ranked["Consolidated candidates, hypotheses and evidence"]
```

Stock mapping consumes the retained article text and does not launch discovery. A local snapshot controls indirect selection. Direct issuer evidence and macro sector hypotheses remain available when index membership cannot be verified.

## Phase 4 financial analytics

Manual instrument lookup feeds typed financial records and completed market bars into independent fundamentals, technical and daily risk calculations. Versioned, validated local snapshots supply permissioned filings, adjustment evidence, benchmarks and rates. The service ties metric results to their periods, source inputs and availability. Its compact stock profile includes latest metrics and optionally matching retained news and impact evidence with bounded output. The chart and risk routes serve bounded historical series separately. [Analytics architecture and contracts](analytics_engine.md)

## Phase 5 independent research

The research service projects a Phase 4 profile into an immutable, hashed evidence snapshot. Deterministic checks restrict the research scope before inference. The model allowlist and atomic local budget gate separate Bull and Bear requests over identical evidence. Each output receives schema, citation and numeric validation. The process retains bounded runs and evidence and coalesces identical work. [Agent design](agent_design.md) · [Token and cost controls](token_cost_management.md)

## Phase 6 council

The application lifespan creates one council engine alongside the independent research engine. Both share the model registry, adapters, HTTP client, global inference semaphore and daily reservation ledger. The council executes one run at a time and retains up to 32 results in memory. It validates the evidence, both independent openings, each requested round and the neutral decision in order. Each result includes timestamped states, per-stage usage, costs, validation diagnostics and access to the immutable snapshot. [Workflow and API](debate_engine.md)

## Proposed research flow

The Phase 7 workflow persists results and evidence in SQLite, offers a durable asyncio job queue and streams sanitized progress events through SSE. The terminal in the diagram belongs to Phase 8. [Database architecture](database_architecture.md)

```mermaid
flowchart TD
    UI["Next.js research terminal"] --> API["FastAPI research endpoints"]
    API --> Run["Research orchestration"]
    News["Ranked news and mapped issuer evidence"] --> Evidence["Timestamped evidence snapshot"]
    Market["Upstox and authoritative instruments"] --> Metrics["Deterministic Python analytics"]
    Metrics --> Evidence
    Run --> Evidence
    Evidence --> Bull["Bull agent"]
    Evidence --> Bear["Bear agent"]
    Bull --> Debate["Bounded debate and rebuttals"]
    Bear --> Debate
    Debate --> Judge["Neutral Council Judge"]
    Evidence --> Judge
    Judge --> Store["SQLite research history"]
    Store --> API
    LLM["Provider interface for OpenAI and Gemini"] --- Bull
    LLM --- Bear
    LLM --- Judge
```

Both agents start with the same immutable source snapshot. The analytics layer owns quantitative calculations and the Judge cites source evidence and computed results. Provider choices, models, timestamps and evidence lineage travel with the run. Persist research results and usage metadata when the persistence phase begins.

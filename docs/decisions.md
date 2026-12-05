# Architecture decisions

| Decision | Rationale |
| --- | --- |
| Use the existing uv environment and pin the local Python interpreter to 3.11.9. | Preserve the workspace and get repeatable installs from the lockfile. |
| Keep Phase 0 dependency groups limited to the API, settings, HTTP checks and tooling. | The current feature can be verified without financial, graph, database or frontend packages. |
| Allow optional credentials and report their presence independently of connectivity. | App startup and local health checks work offline. Credentials alone give no evidence that a provider will accept a request. |
| Require `--live` for readiness requests. | Local health checks never send credentials. The CLI checks fixed read-only endpoints and omits provider response contents. |
| Require exact CORS origins and reject enabled trade execution. | The service is for local research. A settings edit cannot enable order placement. |
| Keep research preferences typed and validate the initial MVP bounds. | The news window is 1–24 hours, top events are 5 or 10, debate rounds are 1–10, stocks per run are 1–100, and timeout is greater than zero and at most 120 seconds. The future research budget is a positive finite decimal. |
| Plan normalized, provenance-bearing evidence and deterministic calculations. | Financial results can be inspected independently of model reasoning. |
| Plan a provider-independent LLM interface and SQLite persistence. | Later research can support runtime model selection and local history with a clear upgrade path to PostgreSQL. |

Phase 0 health is process-only. CLI status is scoped to the probe endpoint and current invocation. The service does not persist probe results or validate generation access, price freshness, feed coverage or research budgets at this stage.

## Phase 1

| Decision | Rationale |
| --- | --- |
| Use public Upstox exchange JSON assets and one atomic normalized snapshot. | Preserve the last valid NSE/BSE catalog across a failed refresh. Add matching ISIN listings without changing exchange-specific keys. |
| Normalize full V3 quote snapshots and keep both provider response time and last-trade time. | The exchange trade time, rather than response generation time, determines whether the trade is current. |
| Use date-specific trading windows, holiday metadata and live segment status for freshness. | Preserve uncertainty when a calendar is missing and identify a known recent close across non-trading days. |
| Keep caches bounded and local with independent policies for each resource. | Reuse recent results and limit upstream traffic. Allow labeled quote fallback only on transient failure. |
| Use V3 candle intervals and retain unknown corporate-action adjustment status. | Give callers verified range limits and preserve the provider's OHLCV values. |

## Phase 2

| Decision | Rationale |
| --- | --- |
| Use approved public feeds, Google News RSS and GDELT DOC for key-free discovery. | Multiple sources can contribute under a fixed request budget. Tavily remains part of the optional readiness CLI. |
| Enforce an inclusive window relative to one captured UTC run timestamp. | Publication eligibility is consistent across fresh and cached data. Date-only and timezone-ambiguous values are excluded. |
| Keep GDELT observation time as discovery provenance. | It can link to qualifying evidence through independently dated articles. |
| Use deterministic complete-link event grouping and weighted explanations. | Shared company names alone are insufficient evidence that reports describe the same event. |
| Retain bounded in-memory cache and run results. | The private local service can reuse metadata and expose recent runs without a persistent datastore. |

## Phase 3

| Decision | Rationale |
| --- | --- |
| Reuse the Phase 1 catalog and consolidate checksum-valid ISINs. | Preserve exchange-specific access and avoid duplicate rankings for cross-listed shares. |
| Import a permissioned Nifty 500 file atomically. | Keep dated, auditable membership and a previous snapshot while adhering to source restrictions. |
| Require issuer evidence and a matched constituent for indirect stock promotion. | Sector-wide transmission does not establish company-specific exposure. |
| Preserve conflicting directions and cap the ranking contribution from additional events. | Retain contradictory evidence and limit the effect of repeated coverage. |

## Phase 4

| Decision | Rationale |
| --- | --- |
| Keep audited filing vintages in versioned, atomic local snapshots. | A provider period label cannot establish when the inputs were public. Local ingestion keeps publication evidence and supports restatement selection. |
| Require explicit verified adjustments for strict stock risk. | Unknown stock splits can swamp daily returns and tail estimates. Split normalization requires verified action coverage, and cash dividends use a separate series convention. |
| Align risk on both daily interval endpoints. | Market gaps cannot be matched to returns covering a different holding period. |
| Use the standard library and reuse the market data adapter. | Decimal normalization and Python's sample and population statistics cover the deterministic formulas with the existing locked environment. |
| Build manual profiles from catalog identity and allow explicit retained run IDs. | Research can proceed when a mapping run produces no candidates, with related evidence drawn from retained results. |

## Phase 5

| Decision | Rationale |
| --- | --- |
| Use provider-native JSON Schema over documented REST with the existing HTTPX client. | Preserve the locked environment and common error contracts. |
| Build one hashed immutable snapshot and share it across independent initial prompts. | Both roles analyze the same observations and limitations. |
| Require locally verified and explicitly shareable financial or market sources for inference. | Private local research or publication access alone does not authorize external sharing. |
| Validate structured claims and expose the limits of deterministic grounding. | Exact citations and numbers can be checked independently of semantic interpretation. |
| Reserve the uncached worst-case local estimate before dispatch. | Each concurrent attempt, retry and repair fits within the same process-local limits. |

## Phase 6

| Decision | Rationale |
| --- | --- |
| Use fixed async round barriers and one provider/model per run. | Both parties see the same prior state. Zero, one and two rounds have predictable generation counts. |
| Reserve conservative input/output slots for the entire workflow in one transaction. | The Judge and the other peer keep their capacity even if a retry is requested. Existing lower global ceilings take precedence. |
| Keep original claims and create explicit revision IDs. | The Judge can trace a changed position and the validator can reject references to superseded claims. |
| Require local quote verification and shareable evidence for a decision. | A valid business observation, missing prices or news sentiment alone cannot establish a directional signal. |
| Retain only sanitized, validated arguments in memory. | Raw completions, private data and credentials stay out of the API. SQLite and streaming require Phase 7 approval. |

## Phase 7

| Decision | Rationale |
| --- | --- |
| Use async SQLAlchemy Core and explicit Alembic migrations for SQLite. | A small relational schema indexes typed JSON without duplicating the validation model. |
| Store results and snapshot hashes separately. | Multiple runs can reference immutable evidence with its original reporting periods and sources. |
| Run one bounded asyncio worker and require durable dispatch intent. | Queue claims survive restart, and uncertain provider requests remain available for review without automatic replay. |
| Replay SSE directly from the durable event log. | A sequence cursor spans replay and live progress without an in-memory handoff. |
| Keep database upgrade and backup explicit. | The operator can verify schema state and preserve local research before changing it. |

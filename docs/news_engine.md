# Financial news intelligence

## Collection

The local engine uses one adapter each for Google News RSS, approved publisher or official RSS/Atom, and GDELT DOC. The default Google plan covers Indian exchanges, RBI and capital flows, results, company developments, government policy, SEBI, global rates, oil, trade, and major sectors across eight queries. The GDELT plan uses two article-list queries for global macro and transmission channels. Feed IDs and query lists are configurable with [environment settings](../.env.example). See [verified sources and limitations](news_sources.md).

A run interleaves job batches before applying a 100-candidate analysis cap. Each request returns a bounded number of metadata rows. The default limits are 24 outbound attempts globally, including redirects and retries, three concurrent requests, and one retry per job. Each selected provider receives its planned job count plus two attempts for Google and publisher RSS or plus one for GDELT, subject to the global limit. A 10-second per-attempt timeout and 90-second collection deadline bound slow providers. Available data survives independent failures. A valid empty feed counts as success.

## Evidence and eligibility

The article schema distinguishes the first-party original URL, reported or redirect URL, canonical URL, and discovery request URL. Publication, update, retrieval and discovery times retain separate provenance. URLs in evidence are returned as metadata and the engine fetches only approved feed and API routes. GDELT seen time can corroborate separately dated evidence through a matching URL or a nearby, strongly matching same-publisher title.

The engine captures one UTC start timestamp. It accepts explicit timezone-aware publication claims in `[started_at - lookback, started_at]` with lookback between 1 and 24 hours. It excludes dates without a clock time, missing or ambiguous offsets, future timestamps, and content outside the window. Neither update time nor retrieval time qualifies an article. The API serializes times in Asia/Kolkata. A feed claim records what the provider supplied. Independent publisher-page verification is outside this phase.

Exact or boundary-validated subdomain matches support source tiers from official (1) to unknown (4). Tier-4 candidates are excluded from ranking. Rules require financial content and a domestic anchor or a global channel such as rates, oil, the dollar, trade, or technology demand. Promotional content is excluded. Diagnostics show why candidates were excluded.

## Deduplication and events

URL identity, publisher-scoped article identifiers and Google-scoped GUIDs take precedence. URL canonicalization drops known tracking fields and retains meaningful query parameters. Fuzzy dedup uses a 12-hour maximum separation. It accepts sufficiently specific identical normalized titles, same-publisher title Jaccard similarity of at least 0.86, or title similarity of at least 0.66 with excerpt similarity of at least 0.90. Conflicting numeric cues limit fuzzy deduplication. Discoveries survive in the merged article with their original attributes.

Event grouping requires a shared financial category, at least four shared title tokens, compatible organization, action and numeric cues, and at most 16 hours between articles. It uses title similarity of 0.62 or at least 0.43 plus additional shared organization or excerpt evidence. Every article must match every member of its group. Category phrases are configurable and can assign multiple labels. IDs and ordering are reproducible for the same evidence. Changes in evidence can change cluster membership and IDs.

The event includes an extractive excerpt when available, supporting article IDs and links, and component scores. Clearly syndicated copies collapse or share a wire identity. Differently edited syndicated copies can evade these rules. Similar phrasing can group separate stories or leave related reports apart.

## Ranking

| Component | Default weight | Deterministic rule |
| --- | --- | --- |
| Potential financial impact | 30% | 50 for a classified event or 30 for other, plus 12 per distinct material-impact phrase, capped at 100. |
| Indian market relevance | 25% | 95 for identified domestic financial context, 90 for official Indian financial material, or 65 for a global transmission channel. |
| Source credibility | 20% | Best ranked evidence tier scores 100, 80 or 60 for tiers 1, 2 or 3. |
| Recency | 15% | Linear position of the latest qualifying publication in the requested window, scaled to 100. |
| Independent corroboration | 10% | 25 per independent source or wire beyond the first, capped at 100. |

Weights must be nonnegative and sum to one. Ties use descending latest publication time, then stable event ID. The result is an uncalibrated research priority score. It provides neither expected returns nor investment signals.

## Cache and security

Up to 48 source/query snapshots are cached and may shorten the 15-minute default lifetime through HTTP caching directives. RSS supports `If-None-Match` and `If-Modified-Since`. Transient-error fallback can use snapshots within two hours where caching directives allow it and flags stale provenance. Every run revalidates all publication timestamps. Up to 16 run results are retained for one hour by default. One run executes at a time per process.

Only exact approved HTTPS hosts and routes are callable. Redirects must preserve the approved host, route and logical query. DNS answers must be public and the checked address is pinned for the request while TLS verification uses the approved hostname. Responses are limited to 1 MiB. UTF-8 XML declarations for DTDs and entities are rejected. Excerpts are plain text and article URLs are never fetched. Provider errors use fixed diagnostic codes.

## API

| Method and route | Result |
| --- | --- |
| `POST /api/v1/news/run` | Accepts `top_n` (5 or 10), `lookback_hours` (1–24), an optional `providers` array, and `force_refresh`. Defaults come from local settings. Returns ranked events, evidence and diagnostics. |
| `GET /api/v1/news/runs/{run_id}` | Returns a retained run or 404 when absent or expired. |
| `GET /api/v1/news/latest` | Returns the most recent retained run or 404. |
| `GET /api/v1/news/categories` | Returns category names and descriptions. |
| `GET /api/v1/news/providers` | Returns enabled state, adapter capabilities and observed health. |

Partial runs use HTTP 200 and the `partial` state. A run with no successful sources and no usable fallback returns HTTP 503 with its diagnostics. Invalid queries return 422 and an already-running collection returns 429. GET routes perform no discovery.

Free sources do not provide completeness guarantees. Access restrictions, feed scheduling, timestamp quality and the conservative ranking heuristics can reduce results. Stated recency is for qualifying publication evidence within the run window.

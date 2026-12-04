# Independent Bull and Bear research

Both roles receive identical compact evidence JSON, the same evidence hash and the same provider and model. Bull examines defensible strengths and upside catalysts. Bear examines defensible weaknesses and downside catalysts. Each must acknowledge counterevidence, cite missing inputs in a partial analysis and give conditional invalidation criteria. The service records separate prompt version IDs and hashes. It offers one initial context per role, with at most one optional retry or repair, using the original evidence. Neither context contains the other role's response.

An analysis has a role, status, research horizon, qualitative conviction, conditional summary, missing-information IDs and up to ten structured claims across support, catalyst, fundamentals, technicals, risk, counterevidence and invalidation. Every claim includes evidence IDs and is classified as fact, interpretation or assumption. A factual numeric observation repeats the metric label, value, unit and exact period. Supporting prose is conditional and carries a semantic-review flag. Conviction is a research label without probabilistic calibration.

Catalog-only evidence yields deterministic abstention before inference. Partial finance-only research can proceed on recent, verified and permissioned filings, within the explicit scopes. Technical and quantitative-risk scope requires verified, applicable price data. Each model can also abstain. A run can complete with two modeled outcomes, return partial if one fails, fail if both fail, or abstain. Invalid output is withheld with diagnostics. Optional repair is limited to one fresh request within the original budget and contains the same snapshot without the invalid output.

## API

Phase 5 routes require a loopback client and Host. Browser requests with an Origin require the configured CORS allowlist. Run the server on loopback as a single local process.

| Method and path | Contract |
| --- | --- |
| GET `/api/v1/llm/providers` | Configured versus verified provider status and default provider. |
| GET `/api/v1/llm/models?provider=gemini` | Allowlist, documented capabilities, pricing and model metadata status. |
| POST `/api/v1/research/run` | `instrument_key`, optional `provider`, `model`, `as_of`, `research_horizon`, retained run IDs, `force_refresh` and tighter `budget`. |
| GET `/api/v1/research/latest` | Latest retained result. |
| GET `/api/v1/research/runs/{run_id}` | Retained result and per-role diagnostics. |
| GET `/api/v1/research/evidence/{snapshot_id}` | The retained immutable snapshot with source references. |

Use an offset-aware ISO 8601 timestamp for `as_of`, and `short_term`, `medium_term` or `long_term` for horizon. The optional budget can lower `max_cost_usd`, `max_total_tokens` and `max_attempts`. Missing provider credentials are reported if the request would require inference. An unavailable retained news or impact run is a scope limitation. The research pipeline does not refresh those runs.

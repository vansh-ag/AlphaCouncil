# Research history and usage

Call `GET /api/v1/research/history` for independent research or `GET /api/v1/council/history` for council history. Each lists compact summaries. Use `security_id`, `symbol`, `provider`, `model`, `horizon`, `status`, `signal`, `start`, or `end` to filter. Run type is selected by the route. Dates are inclusive offset-aware times against run creation. An ambiguous historical symbol returns 409. Choose `security_id` for unambiguous lookup.

Page size defaults to 20 and is bounded at 100. For the next page send the previous `next_cursor` with the same filters. Results order by UTC creation time and run UUID in descending order. The cursor is exclusive, allowing equal timestamps without skipping entries. A null cursor indicates exhaustion.

Fetch the detailed run from the existing `/research/runs/{run_id}` or `/council/runs/{run_id}` endpoint. Restore the snapshot through `/research/evidence/{snapshot_id}` and the transcript through `/council/runs/{run_id}/transcript`. All four result kinds remain accessible across restarts when persistence is enabled.

`GET /api/v1/usage/summary` supports optional `job_id` and `provider` filters. It reports reserved tokens, attempts and estimated ceiling, plus dispatched and returned attempts, uncertain outcomes, known token totals and per-counter missing counts. The estimated usage cost sums available estimates. Unavailable estimates are counted separately and actual billed cost is null. Provider-filtered reservations are scoped to runs with at least one matching dispatch.

# Token and cost controls

Prices below are standard text per million tokens in USD, verified 3 December 2026. The versioned registry records the standard rates and documentation links. It reserves uncached rates, even for Gemini accounts potentially eligible for free usage. There is no assumption of live free quota or billing entitlement.

| Model | Input | Output, including reasoning | Eligible cached input |
| --- | ---: | ---: | ---: |
| Gemini 3.5 Flash-Lite | $0.30 | $2.50 | $0.03 |
| GPT-5.4 mini | $0.75 | $4.50 | $0.075 |

The integration creates no explicit cache storage or tool calls. Provider-side retention, cache accounting and account charges are governed by the provider. Actual billed amounts are null because the generation contracts do not return a billing receipt. [Gemini pricing](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite) · [OpenAI pricing](https://developers.openai.com/api/docs/pricing)

Input reservations count UTF-8 bytes of the system prompt, JSON Schema and compact evidence, plus a 192-token framing allowance. This is a deliberately conservative local estimate. The service does not submit these prompts to token-count endpoints, so preflight uses no extra provider calls or credits. Providers offer separate input counts for supported requests. This service does not treat its estimate as an exact provider token count. [Gemini token counting](https://aistudio.google.com/docs/tokens) · [OpenAI token counting](https://developers.openai.com/api/docs/guides/token-counting)

Both providers' selected generation endpoints cap visible output and thinking together. OpenAI reports `output_tokens` inclusive of reasoning. Gemini Interactions reports visible output separately from `total_thought_tokens`, which is added at most once for estimated billing. If component fields are absent, the adapter can use a conservative aggregate residual for output cost when total and input counts are available. Individual missing counters remain null. A run with incomplete usage reports missing aggregate counters. [Gemini combined output cap](https://aistudio.google.com/docs/thinking#token-limits) · [OpenAI combined output cap](https://developers.openai.com/api/docs/guides/token-counting#understand-output-token-counts)

The initial two attempts reserve their maximum estimated input and output atomically before dispatch. A retry or repair requires a separate reservation. Transient timeout, 5xx or rate-limit errors can consume a single retry, with bounded delay and no provider switching. Missing pricing or unsupported output controls prevent dispatch. The optional daily ceiling is a process-local IST-day reservation ledger. Reservations for ambiguous failures are kept because billing may have occurred. Estimates and reservations are local controls; exact invoices and spending across processes remain account-level concerns.

| Variable | Default and bounds |
| --- | --- |
| `LLM_MAX_INPUT_TOKENS_PER_AGENT` | 4,000, range 1,000–16,000. |
| `LLM_MAX_OUTPUT_TOKENS_PER_AGENT` | 1,200, range 256–4,000, inclusive of thinking. |
| `LLM_MAX_TOTAL_TOKENS_PER_RUN` | 12,000, range 512–100,000. |
| `LLM_MAX_INFERENCE_ATTEMPTS_PER_RUN` | 3, range 2–4. Only one follow-up per role. |
| `LLM_MAX_CONCURRENT_REQUESTS` | 2, range 1–4, with one active stock run per process. |
| `LLM_REQUEST_TIMEOUT_SECONDS` | 45, range 1–90. |
| `LLM_RUN_TIMEOUT_SECONDS` | 120, range 2–180. |
| `LLM_MAX_COST_PER_RUN_USD` | $0.05, greater than 0 and at most $10. |
| `LLM_DAILY_BUDGET_USD` | Optional, greater than 0 and at most $100. |
| `LLM_ENABLE_OUTPUT_REPAIR` | False. |
| `LLM_CACHE_TTL_SECONDS` | 900, range 1–3,600. |

A bounded in-memory cache reuses only validated runs with identical snapshot hash, provider, model, prompt and validator versions, horizon and generation/budget settings. An explicit repeated `as_of` can reproduce the same snapshot. A new current timestamp makes a different snapshot. Identical concurrent requests coalesce. Cache hits preserve original usage metadata and make zero new inference calls. Exceeding retention or restarting the process drops cached research and the optional daily ledger.

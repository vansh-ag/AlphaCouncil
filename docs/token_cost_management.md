# Token and cost controls

Phase 7 persists reservations for both synchronous and background research before generation and applies the configured IST daily ceiling across restarts. A second short transaction records dispatch intent before contacting the provider. Completion stores only sanitized metadata, available token counters and estimated cost. A crash or cancellation may leave an intent without a response. That outcome remains uncertain and its reservation is retained. Null counters represent missing reports. The usage summary exposes observed totals and the number of missing values. [Usage API](research_history.md)

## Council workflow reservations

All fresh openings, debate responses and the Judge draw from one ledger. Preflight counts the required attempts, estimates the known schema, system and evidence bytes with the existing framing reserve, and budgets each output including reasoning. It allocates remaining input capacity across future generations for the validated transcript, subject to each model and global input limit. One atomic reservation covers the whole workflow in the shared daily ledger before generation. Both prompts in a pair must fit their slots before either dispatches. If later validated content exceeds a slot, the run stops and preserves its validated history.

Local cost uses the existing versioned uncached rates. The research adapter reports tokens, reasoning, cache usage and usage-based estimates per attempt. Council results also aggregate them by stage. Missing usage stays null and actual billed cost stays null. Reservations are conservative and remain charged to the local daily limit even if a later stage abstains. There are zero billable token-count calls.

A transient provider failure can receive one retry if the delay is at most three seconds and separate capacity remains after reserving all initial calls. Malformed structured output can receive one fresh repair only when **both** output-repair switches are enabled. A follow-up never consumes another participant's reserved capacity. Failed grounding or an ineligible signal ends the stage.

Phase 6.1 makes the shared attempt, token, input, cost and run timeout settings optional overrides. The original shared defaults inherited Phase 5 values and blocked valid council workflows. The default council can reserve 8 attempts, 40,000 tokens and USD 0.10. The input ceiling is 16,000 per generation with the initial evidence projection built under the existing 4,000-token default. Later stages receive a larger share of transcript capacity. Effective council limits are the lower of the council limits, explicit shared overrides and applicable general or model limits. The shared daily ledger still applies.

Independent research retains 3 attempts, 12,000 tokens, USD 0.05 and 120 seconds by default, with up to four attempts if explicitly configured. Both workflows share the provider's 45-second request timeout, global two-request concurrency limit and combined output/reasoning caps. The council has a 240-second overall deadline, and a shorter configured shared deadline applies. Repair is disabled by default. Existing explicit `LLM_*` values are honored, including values copied from older templates.

The default one-round workflow uses five initial calls. Two rounds require seven and can need more context budget. The mocked two-round regression explicitly uses 60,000 tokens with the remaining council defaults. A dry run reports the estimate before transcript growth. Inadequate preflight budget or later transcript overflow causes explicit abstention. All required initial calls retain their reservations before any retry.

Compatible completed results reuse the original accounting and generate zero new calls. Cache keys cover the selected snapshot, run linkage, provider, model, horizon, rounds, prompt and grounding versions, pricing version, output/input slots and budget limits. Forced refreshes and coalesced requests remain subject to local controls. [Council API](debate_engine.md)

## Phase 5 provider accounting

Prices below are standard text per million tokens in USD, verified 3 December 2026. The versioned registry records the standard rates and documentation links. It reserves uncached rates, even for Gemini accounts potentially eligible for free usage. There is no assumption of live free quota or billing entitlement.

| Model | Input | Output, including reasoning | Eligible cached input |
| --- | ---: | ---: | ---: |
| Gemini 3.5 Flash-Lite | $0.30 | $2.50 | $0.03 |
| GPT-5.4 mini | $0.75 | $4.50 | $0.075 |

The integration creates no explicit cache storage or tool calls. Provider-side retention, cache accounting and account charges are governed by the provider. Actual billed amounts are null because the generation contracts do not return a billing receipt. [Gemini pricing](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite) · [OpenAI pricing](https://developers.openai.com/api/docs/pricing)

Input reservations count UTF-8 bytes of the system prompt, JSON Schema and compact evidence, plus a 192-token framing allowance. This is a deliberately conservative local estimate. The service does not submit these prompts to token-count endpoints, so preflight uses no extra provider calls or credits. Providers offer separate input counts for supported requests. This service does not treat its estimate as an exact provider token count. [Gemini token counting](https://aistudio.google.com/docs/tokens) · [OpenAI token counting](https://developers.openai.com/api/docs/guides/token-counting)

Both providers' selected generation endpoints cap visible output and thinking together. OpenAI reports `output_tokens` inclusive of reasoning. Gemini Interactions reports visible output separately from `total_thought_tokens`, which is added at most once for estimated billing. If component fields are absent, the adapter can use a conservative aggregate residual for output cost when total and input counts are available. Individual missing counters remain null. A run with incomplete usage reports missing aggregate counters. [Gemini combined output cap](https://aistudio.google.com/docs/thinking#token-limits) · [OpenAI combined output cap](https://developers.openai.com/api/docs/guides/token-counting#understand-output-token-counts)

The initial two attempts reserve their maximum estimated input and output atomically before dispatch. A retry or repair requires a separate reservation. Transient timeout, 5xx or rate-limit errors can consume a single retry, with bounded delay and no provider switching. Missing pricing or unsupported output controls prevent dispatch. The optional daily ceiling uses the IST day. Reservations for ambiguous failures are kept because billing may have occurred. Exact invoices and spending outside this database remain account-level concerns.

| Variable | Default and bounds |
| --- | --- |
| `LLM_MAX_INPUT_TOKENS_PER_AGENT` | Optional override, range 1,000–16,000. Independent default 4,000. |
| `LLM_MAX_OUTPUT_TOKENS_PER_AGENT` | 1,200, range 256–4,000, inclusive of thinking. |
| `LLM_MAX_TOTAL_TOKENS_PER_RUN` | Optional override, range 512–100,000. Independent default 12,000. |
| `LLM_MAX_INFERENCE_ATTEMPTS_PER_RUN` | Optional override, range 2–8. Independent default 3 and maximum 4. |
| `LLM_MAX_CONCURRENT_REQUESTS` | 2, range 1–4, with one active stock run per process. |
| `LLM_REQUEST_TIMEOUT_SECONDS` | 45, range 1–90. |
| `LLM_RUN_TIMEOUT_SECONDS` | Optional override, range 2–300 seconds. Independent default 120. |
| `LLM_MAX_COST_PER_RUN_USD` | Optional override, greater than 0 and at most $10. Independent default $0.05. |
| `LLM_DAILY_BUDGET_USD` | Optional, greater than 0 and at most $100. |
| `LLM_ENABLE_OUTPUT_REPAIR` | False. |
| `LLM_CACHE_TTL_SECONDS` | 900, range 1–3,600. |

A bounded in-memory cache reuses only validated runs with identical snapshot hash, provider, model, prompt and validator versions, horizon and generation/budget settings. An explicit repeated `as_of` can reproduce the same snapshot. A new current timestamp makes a different snapshot. Identical concurrent requests coalesce. Cache hits preserve original usage metadata and make zero new inference calls. Inference cache entries expire independently of retained Phase 7 history and reservations.

# API sources

The Phase 0 probes use the following documented read-only requests. Provider account access and entitlement are verified only through an actual request. Automated tests use mocked responses.

| Provider | Probe | Authentication | Intended use and limitations |
| --- | --- | --- | --- |
| Upstox | `GET /v3/market-quote/ltp` with the NSE instrument from the official example | `UPSTOX_ANALYTICS_TOKEN` as a bearer token | Future quotes, candles, exchange information and fundamentals. The token has read-only access and account endpoints can have additional requirements. Confirm instrument coverage, freshness and data rights before reuse. [Analytics Token](https://upstox.com/developer/api-documentation/analytics-token/) · [LTP V3](https://upstox.com/developer/api-documentation/ltp-v3/) · [Usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/) |
| Tavily | `GET /usage` | `TAVILY_API_KEY` as a bearer token | Optional backward-compatible readiness probe. The news engine uses key-free sources. [Usage](https://docs.tavily.com/documentation/api-reference/endpoint/usage) |
| OpenAI | `GET /v1/models` | `OPENAI_API_KEY` as a bearer token | Future configurable LLM inference. Listing checks endpoint access. Generation access, model availability and applicable charges require separate verification. [Models API](https://developers.openai.com/api/reference/resources/models/methods/list) |
| Google Gemini | `GET /v1beta/models?pageSize=1` | `GOOGLE_API_KEY` in the `x-goog-api-key` header | Future configurable LLM inference. Listing a page confirms access to the list endpoint. Model capabilities, project restrictions and inference access need separate verification. [Models API](https://aistudio.google.com/api-reference/models/list-models) · [API keys](https://aistudio.google.com/docs/api-key) |

## Primary evidence candidates

Use official disclosures and publications to corroborate discovery results where permitted. Automated access, redistribution permissions, historical coverage and timestamp semantics are open questions. No direct feeds are configured for these sources in Phase 0. [NSE corporate filings](https://www.nseindia.com/companies-listing/corporate-filings-announcements) · [BSE corporate announcements](https://www.bseindia.com/corporates/ann.html) · [Reserve Bank of India](https://www.rbi.org.in/) · [Press Information Bureau](https://www.pib.gov.in/)

The CLI skips missing credentials, classifies HTTP 401 and 403 as authentication or access denial, and reports 429 as rate limiting without retrying. A transient transport or server failure gets one retry. It uses direct HTTPS, does not follow redirects, and keeps provider bodies and credential headers out of output. Pricing, quotas, availability of specific models and permission to redistribute data require separate verification.

## Phase 1 Upstox market data

The [market data capability matrix](market_data.md#upstox-capability-matrix) documents the supported public assets and authenticated endpoints, their published limits, and account-level verification status. The market adapter and the Phase 0 readiness CLI have independent retry policies. Upstox allows private local use and prohibits redistribution to other users. [Upstox API usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/)

## Phase 2 news

Google News RSS discovers articles through an unofficial interface. Approved financial, regulatory and government feeds provide first-party metadata. GDELT DOC supplies supplementary global discovery URLs and observed times. See the [news source registry and live results](news_sources.md).

## Phase 3 identity and classification references

Public Upstox NSE/BSE instrument master assets were verified separately from authenticated market-data APIs. NSE Indices and NSE link the official Nifty 500 constituent CSV. For Phase 3, import a locally obtained, permissioned snapshot. The engine stores index industry labels and issuer evidence with provenance. [Nifty 500 source and import](impact_mapping.md#nifty-500-universe) · [Sector taxonomy](sector_taxonomy.md)

## Phase 4 analytics inputs

Upstox documents Fundamentals and Historical Candle V3 access with an Analytics Token. Authenticated checks were NOT RUN here. The adapter preserves an unknown adjustment status for Upstox candles. Permissioned local disclosures and price data support the full calculation contracts. [Source capability and verification matrix](financial_data_sources.md)

## Phase 5 LLM integrations

Gemini Interactions and OpenAI Responses provide documented structured output and usage accounting. The local allowlist and versioned pricing registry are separate from account access verification. Phase 5 authenticated model checks and live inference were NOT RUN. [Provider contracts](llm_providers.md) · [Pricing and reservations](token_cost_management.md)

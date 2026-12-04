# Indian market data

## Upstox capability matrix

Upstox documents Analytics Token access to Market Quote, Historical Data and Market Information without IP whitelisting. Each authenticated contract below belongs to one of those categories and uses a bearer token. Verification reflects the published contract. **Live verification NOT RUN** because `UPSTOX_ANALYTICS_TOKEN` is absent. [Analytics Token](https://upstox.com/developer/api-documentation/analytics-token/)

| Capability | Endpoint or source | Authentication and Analytics Token | Limits and verification |
| --- | --- | --- | --- |
| NSE/BSE master and indices | `assets.upstox.com/market-quote/instruments/exchange/{NSE,BSE}.json.gz` | Public assets, credentials unnecessary | JSON beginning-of-day files. Catalog includes cash-segment and index records present in each exchange file. Documented, live NOT RUN. [Instruments](https://upstox.com/developer/api-documentation/instruments/) |
| Last traded price | `GET /v3/market-quote/ltp` | Bearer, Market Quote | Documented up to 500 keys. Used by the existing readiness CLI. The engine gets last price via full quotes. Live NOT RUN. [LTP V3](https://upstox.com/developer/api-documentation/ltp-v3/) |
| Full quote snapshots | `GET /v3/market-quote/quotes` | Bearer, Market Quote | Up to 500 keys upstream, 50 by default locally. Cash and index availability depends on instrument coverage. Documented, live NOT RUN. [Full Market Quotes V3](https://upstox.com/developer/api-documentation/get-full-market-quote-v3/) |
| Historical candles | `GET /v3/historical-candle/{key}/{unit}/{interval}/{to}/{from}` | Bearer, Historical Data | Minute/hour history begins in Jan 2022; day/week/month in Jan 2000, subject to instrument history. Published per-request windows are one month for 1–15 minutes, one quarter for longer minutes or hours, ten years for daily, and no separate published limit for weekly or monthly. Documented, live NOT RUN. [Historical candles V3](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/) |
| Intraday candles | `GET /v3/historical-candle/intraday/{key}/{unit}/{interval}` | Bearer, Historical Data | Current trading day. 1–300 minutes, 1–5 hours or one day. Documented, live NOT RUN. [Intraday candles V3](https://upstox.com/developer/api-documentation/v3/get-intra-day-candle-data/) |
| Exchange status | `GET /v2/market/status/{exchange}` | Bearer, Market Information | Exchange state and last transition. Used for NSE and BSE. Documented, live NOT RUN. [Exchange Status](https://upstox.com/developer/api-documentation/get-market-status/) · [Status values](https://upstox.com/developer/api-documentation/appendix/market-status/) |
| Session timings and holidays | `GET /v2/market/timings/{date}` and `GET /v2/market/holidays` | Bearer, Market Information | Timings are date-specific. The holiday catalog covers the current year and includes special windows where supplied. Documented, live NOT RUN. [Timings](https://upstox.com/developer/api-documentation/get-market-timings/) · [Holidays](https://upstox.com/developer/api-documentation/get-market-holidays/) |
| Standard request limits | Quote, candle and other standard APIs | Provider limits | Published 50/sec, 500/min and 2,000/30 min. The adapter limits parallel requests and backs off on HTTP 429. Account-level effective capacity is unverified. [Rate limits](https://upstox.com/developer/api-documentation/rate-limiting/) |
| Corporate-action adjustment | V3 candle documentation | Same candle authorization | Adjustment methodology could not be verified. `adjustment` is always `unknown`. The engine performs no adjustment. [Candle contract](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/) |

NIFTY 50, SENSEX, NIFTY BANK, INDIA VIX and NIFTY 500 are resolved by name or symbol from the official catalog. A missing listing, ambiguous listing or missing quote produces an explicit availability result. Phase 3 can join a permissioned, dated Nifty 500 constituent snapshot to the catalog. [Constituent workflow](impact_mapping.md#nifty-500-universe)

## Routes

| GET route under `/api/v1` | Parameters and result |
| --- | --- |
| `/market/status` | Optional `exchange=NSE` or `BSE`. Reports status and availability for the requested exchange or both. |
| `/market/indices` | Quotes and availability for the five tracked indices. |
| `/stocks/search` | `q`, optional `exchange`, `limit` 1–100 (default 20). Results include total, ambiguity and catalog provenance. |
| `/stocks/instrument` | `instrument_key` or exact `q`, with optional `exchange` for the latter. Conflicting listings produce HTTP 409. |
| `/stocks/quote` | `instrument_key`. Returns a full quote snapshot with retrieval and freshness metadata. |
| `/stocks/history` | `instrument_key`, `interval`, `start_date` and `end_date`. Dates are inclusive in Asia/Kolkata. |
| `/stocks/intraday` | `instrument_key`, optional `interval` (default `1m`). Returns candles available for the current market date. |

Supported intervals are `1m`–`300m`, `1h`–`5h`, `1d`, plus `1w` and `1mo` for history. URL-encode instrument keys when passing them as query values.

## Catalog, quote and candle handling

- The instrument master lazily loads a local snapshot and refreshes on use after 24 hours by default. It downloads the two permitted exchange assets, bounds payloads, skips malformed rows, rejects conflicting keys or a missing exchange, and atomically replaces the normalized snapshot only after both sources validate. A failed automatic refresh uses the previous snapshot with `master.stale=true` after expiry. `scripts/refresh_instruments.py` forces a refresh and reports failure even if a previous copy exists.
- Search is case-insensitive. It ranks exact symbols and identifiers, exact names, then symbol/name prefixes and partial matches. An exact equity match also includes linked ISIN listings when no exchange filter is supplied and the limit permits. BSE exchange codes are searchable. Instrument keys remain exchange-specific.
- Quotes preserve last traded price, exchange last-trade timestamp, provider snapshot timestamp and local retrieval timestamp separately. Missing values are null. Price change uses previous close where available, and percent change requires a nonzero previous close. Cash prices are in INR and index values are points. These are request-time snapshots with no streaming guarantee.
- Candles use provider-supplied OHLC and volume with timezone-aware starts. Requests split into conservative inclusive windows that fit provider limits. Results are sorted and identical duplicates collapse. Conflicting candles, invalid values, future timestamps and inconsistent ranges produce an error. Candle starts outside the requested date range are omitted. Open interest is inapplicable for cash instruments and indices. Empty responses produce empty arrays.

## Sessions and caches

`fresh` requires a recent last trade on the current market date during a confirmed open or closing session. `last_available_market_close` means a trade landed near the most recent verified closing window, including across confirmed non-trading days. It describes trade recency around the close. `stale` applies to known old trades or transient-error quote fallback. `unknown` covers uncertainty from a missing timestamp, unexpected state, unknown calendar or inconsistent timings. `unavailable` means the quote contains no last price. Calendar lookback is bounded to eight days and uses published special windows. CAS eligibility and exact auction settlement for each security are outside the Phase 1 freshness model.

The quote cache holds 512 entries for 10 seconds by default. Transient-failure quote fallback is limited to five minutes and explicitly sets `cached` and `stale_if_error`. History holds 32 series for five minutes by default and caches only results up to 2,000 candles. History limits default to 3,660 days, 16 chunks and 20,000 candles per request. Session status uses 15-second caching, dated timings 15 minutes and holidays one hour. Mutable state is local to a process, with a shared HTTP client and duplicate request suppression within that process. Override cache TTLs and request limits using [the environment settings](../.env.example).

## Errors and access

Individual errors use `{"error":{"code":"...","message":"..."}}`. HTTP 422 indicates invalid parameters or request size, 404 a missing instrument or quote, 409 ambiguous resolution, 503 missing configuration or provider unavailability, 502 upstream authentication or schema failure, 429 provider rate limiting, and 504 a timeout. Market status and index lists report individual availability and reason codes with HTTP 200. Retries are bounded and use jitter, with `Retry-After` honored within the configured wait budget or returned to callers when a wait exceeds it. Tokens, raw upstream bodies and exception details never enter API error messages.

The app uses local caches for private research. Upstox prohibits sharing or redistributing market data to other users, including through free platforms. [Upstox API usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/)

Run `uv run python scripts/refresh_instruments.py --verify-live` after configuring the local token to verify the official files and a small sample of NSE equity, BSE equity, index, historical and exchange status requests. Fixture data appears only in tests.

## Known limitations

The provider scope is active NSE/BSE cash-segment listings and supported Indian index snapshots. Streaming quotes, derivatives, expired contracts, corporate-action adjustments, constituent membership and per-security auction tracking are outside this integration. Instrument assets are beginning-of-day snapshots. Upstream access, valid key coverage and provider data quality require real account verification.

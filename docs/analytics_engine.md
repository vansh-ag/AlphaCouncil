# Phase 4 analytics engine

The read-only analytics routes resolve a manually chosen exchange instrument through the existing instrument master. The Phase 3 security index groups checksum-valid ISINs and resolves sources for sectors where coverage exists. Phase 3 candidates and index membership are unnecessary for manual research. Unverified classification leaves industrial-only metrics unavailable. A profile attaches retained news and impact evidence only for explicitly supplied run IDs, with matching issuer evidence and selection limited to runs completed by the analysis time.

`backend/analytics/fundamentals.py` selects filing vintages per period, scope and statement section. It handles changes in aggregate units, consecutive fiscal quarters, comparable EPS bases and cumulative cash flows. Annual flows or a more recent valid four-quarter TTM anchor drive flow-based metrics. For historical profiles, explicitly selected `as_of` disables a current quote and candles fetched on demand. A local price snapshot must have been both known and retrieved by that time. Issuer disclosures independently qualify by release time, so a later download of a known original filing can still be used. A current public catalog may resolve identity for historical requests, and the profile marks its use.

`prices.py` validates and normalizes bars, keeps exchange dates in IST, and drops incomplete observations. A daily candle requires the regular 15:30 IST close. Weekly bars wait for the end of their calendar week, and monthly bars wait for the next calendar month. Intraday bars use the requested interval and regular exchange close. Capture time also limits completion. Daily risk uses explicitly covered session calendars where available. Otherwise, weekdays are taken as expected sessions and declared holidays may therefore create conservative gaps. Price histories are never padded. Technical indicators use observed bars and report gaps. Leading and trailing gaps in the requested daily window are included in quality diagnostics.

Raw series can be split/bonus normalized using validated coverage and known events. Prices before the effective date divide by the cumulative new-to-old factor and volume is multiplied by that factor. Automatic adjustment applies only to verified raw series. Weekly and monthly bars that span a known split require a provider-adjusted history, since a single aggregate bar cannot be corrected safely. Cash dividends are not reinvested by this transformation. Strict daily risk accepts a verified adjusted stock history or freshly normalized raw bars backed by verified action coverage. Verified price-index closes can be compared with split-adjusted share closes. Dividend-adjusted stock bars also need documented split treatment or a verified split-free window. Strict comparisons abstain for incompatible conventions. Explicit non-strict risk can use unknown or raw histories with flags, unless a known or uncertain split cannot be corrected.

`technical.py` uses trailing windows and returns latest metrics with optional bounded points. `risk.py` pairs stock and benchmark daily returns by both interval endpoints. If a trading day is missing, the holding interval is excluded. This avoids comparing a two-day move to a single-day return. Reported overlapping intervals include matched and dropped counts, coverage as a percentage of eligible stock observations, identity, observed dates and source. Path metrics abstain across an internal gap. Stock-only metrics can still be available when the benchmark is missing.

Historical indicator points use the request's price basis, including any backward split normalization known at that analysis timestamp. Use separately dated snapshots to reconstruct the values a researcher could have seen at earlier times.

Every metric has a stable ID, unit, formula ID, methodology version, status, as-of timestamp, period, inputs and source references when available. Availability statuses distinguish missing inputs, inapplicable calculations, insufficient history, invalid denominators and unverified data. Profile quality summarizes price issues, statement sections and recency, classification, indicator warm-up, benchmark coverage and unavailable modules. It contains no investment rating. The compact profile carries latest values and excludes price, indicator, return and drawdown arrays. See the [complete definitions and examples](financial_formulas.md).

## Routes

All paths use the `/api/v1` prefix. Resolve an instrument key via `/stocks/instrument` or `/stocks/search`.

| GET path | Query parameters |
| --- | --- |
| `/stocks/fundamentals` | `instrument_key`, optional ISO 8601 `as_of` with offset, `scope` default `consolidated` |
| `/stocks/technicals` | `instrument_key`, `interval`, `start_date`, `end_date`, optional `roc_periods` (1–252, default 12), `limit` (0–500, default 100) |
| `/stocks/risk` | `instrument_key`, `start_date`, `end_date`, optional `benchmark` index name or instrument key, annual decimal `risk_free_rate` (greater than −1 and at most 1), `strict`, `annualize`, `limit` (0–1000, default 500) |
| `/stocks/profile` | `instrument_key`, optional ISO 8601 `as_of` with offset, `scope`, `news_run_id`, `impact_run_id` |
| `/analytics/metrics` | Returns the versioned formula registry and sector applicability |
| `/analytics/providers` | Returns static source capabilities and current configuration status without a live probe |

Explicit date ranges are inclusive and subject to the Phase 1 `MARKET_HISTORY_MAX_DAYS` and candle/chunk limits. Upstream price loads reuse Phase 1 cache TTLs. A valid request can return HTTP 200 with partial results and machine-readable quality issues, including `provider_not_configured`, `missing_fundamental_data`, `insufficient_price_history`, `benchmark_unavailable` and `unknown_adjustment_status`. Invalid request parameters return HTTP 422. Instruments absent from the master return HTTP 404.

```powershell
uv run python scripts/run_analytics.py 'NSE_EQ|INE467B01029' --summary
$key = [uri]::EscapeDataString('NSE_EQ|INE467B01029')
Invoke-RestMethod "http://127.0.0.1:8765/api/v1/stocks/profile?instrument_key=$key"
```

## Settings

| Variable | Default and bounds |
| --- | --- |
| `ANALYTICS_DATA_DIR` | `data/raw/analytics`, permissioned snapshots |
| `ANALYTICS_DEFAULT_BENCHMARK` | `NIFTY50`, 1–96 characters, with authoritative catalog resolution |
| `ANALYTICS_TRADING_DAYS_PER_YEAR` | 252, range 100–366 |
| `ANALYTICS_RISK_LOOKBACK_DAYS` | 365 calendar days for the profile, range 90–3660, within the Phase 1 limit |
| `ANALYTICS_MIN_RISK_OBSERVATIONS`, `ANALYTICS_MIN_BETA_OBSERVATIONS` | 60 each, range 2–1000 |
| `ANALYTICS_MIN_VAR_OBSERVATIONS` | 250, range 250–2000, with a floor of 500 for 99% and five empirical tail observations |
| `ANALYTICS_REQUIRE_KNOWN_ADJUSTMENT_FOR_STRICT_RISK` | True, the default request mode |

The engine has no default annual risk-free rate. See [source capability and the import contract](financial_data_sources.md).

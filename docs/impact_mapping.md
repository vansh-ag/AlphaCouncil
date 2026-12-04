# Stock and sector impact mapping

Phase 3 turns retained, validated news evidence into research hypotheses about listed Indian issuers. It uses the public Phase 1 Upstox master and Phase 2 article evidence. It requires neither live quotes nor API credentials. Mapping an existing run never starts news collection. Rankings represent research priority and have no empirical calibration to returns.

## Identity and evidence

The resolver indexes active NSE/BSE issuer equity from the Phase 1 catalog. It validates an Indian ISIN using the format and modulus-10 check digit. Ordinary Indian company shares use the company and equity codes illustrated by NSDL. The mapper checks exchange series and omits assets such as debt, mutual funds and indices from the issuer universe. The Phase 1 instrument search retains its existing catalog scope. [NSDL core services handbook](https://nsdl.co.in/downloadables/Core%20Services.pdf#page=52)

Common legal suffixes, Unicode width and case differences, and known exchange-name truncations are normalized. Matching prefers the longest exact word-boundary name and supports exchange-qualified symbols, BSE codes and ISINs. Bare generic symbols require explicit ticker context. Lowercase non-generic symbols need adjacent company or market wording. Equal validated ISINs consolidate listings. Materially conflicting names are flagged and withheld from automatic resolution. Missing or invalid ISINs use separate exchange-key identities with explicit uncertainty. The preferred listing defaults to NSE.

The local alias registry cites issuer evidence for RIL, TCS, SBI, the IndiGo brand and the historical Infosys Technologies name. Infosys reported its rename effective 16 June 2011. Historical references carry their date and provenance. Group names without a legal entity remain ambiguous. Affiliate, subsidiary and comparison mentions can be retained as contextual evidence. A brand alias is resolved only under its configured contextual conditions. [Reliance report](https://www.ril.com/ar2025-26/index.html) · [TCS and SBI announcement](https://www.tcs.com/who-we-are/newsroom/press-release/sbi-deepens-partnership-with-tcs-drive-innovation-enhance-customer-experience) · [IndiGo investor relations](https://www.goindigo.in/information/investor-relations.html) · [Infosys annual report](https://www.infosys.com/investors/reports-filings/annual-report/annual/Documents/AR-2012/PDFs/Annual_Report_12.pdf#page=21)

Only articles marked eligible by Phase 2 with qualifying publication claims and source tiers 1–3 can support mappings. The mapper rechecks the original news window and discards duplicate event IDs and repeated article sets. Each catalyst and mapping preserves source event and article IDs, clause text, URLs, publication date and source tier.

## Nifty 500 universe

The index owner identifies the official **Index Constituent** download. NSE also publishes a linked CSV on its index page. The advertised universe consists of 500 companies. The file content and effective date were not verified in this environment. NSE Indices restricts automated data collection and offers licensed data access. The application imports an official CSV obtained by the operator under permission and does not fetch the index-owner site. [Nifty 500 downloads](https://www.niftyindices.com/indices/equity/broad-based-indices/NIFTY-500) · [NSE CSV landing page](https://www.nseindia.in/static/products-services/indices-nifty500-index) · [NSE Indices terms](https://niftyindices.com/terms-of-use) · [Data subscriptions](https://www.niftyindices.com/offerings/data-subscription)

```powershell
uv run python scripts/refresh_universe.py
uv run python scripts/refresh_universe.py --csv PATH --source niftyindices --retrieved-at DOWNLOAD_TIMESTAMP
# Add --effective-date YYYY-MM-DD only when the official source gives it.
```

The import requires the stated download timestamp with timezone, an official source selection, 500 unique rows with valid ISINs and NSE symbols, and the expected column names. The normalized cache records the input SHA-256, source, retrieval timestamp and optional effective date. It keeps the preceding valid content snapshot and replaces the latest atomically. Malformed inputs preserve current data. Temporary special-action constituent counts outside the 500-row contract require a supported feed or contract update.

The mapper uses a snapshot applicable to the source run start, and the live overlap is checked against both the current NSE symbol and ISIN. Corporate actions and symbol changes appear as mismatches until verified. Dated snapshot status is tracked separately from matching coverage and from subjective company exposure. An expired or missing snapshot gives `unknown` membership and prevents indirect stock promotion. A directly named nonmember remains eligible. Manual stock research stays on the Phase 1 routes. The application's status verifies the imported structure, dates, and available instrument joins. Authenticity and permitted use of the input file depend on its provenance.

## Catalysts and relationships

Clause-local rules identify movement, economic scope, and whether the article reports an actual outcome, announcement, expectation, forecast, rumor, condition, historical reference, denial or unknown status. For example, a reported RBI cut, a steady-rate decision, and calls for a hike produce different outcomes. The `confirmed` label means that the accepted article reports the outcome as having occurred. It does not independently certify the event.

Direct mappings require that the clause identifies the issuer as the subject or an explicit affected party. An earnings increase alone produces `UNCERTAIN`. A clearly reported order win can support a positive business hypothesis and a contract cancellation a negative one. M&A can have mixed effects. Unchanged, denied, historical and speculative catalysts remain evidence without promoting a stock.

Indirect rules map documented catalysts to sectors and a required issuer exposure. For example, rising crude can support upstream realizations, increase aviation costs and have mixed effects on refiners. An Indian rate decrease can help real-estate demand and have mixed effects on bank margins. INR, infrastructure spending and US technology demand have separate bounded rules. Sector hypotheses remain available without an eligible company. An indirect stock requires an in-scope verified constituent, sector classification and a dated, locally configured verified issuer exposure. The stock mapper has no default company-specific exposures.

## Ranking

The strength score is a weighted sum of resolution, evidence, exposure and certainty, with default weights 30%, 30%, 25%, and 15%. Components are on a 0–100 scale. Exact names or ISINs score higher than sourced aliases. Evidence-tier scores are 100, 90 and 75. Direct exposure strength is 95, or 85 for earnings where expectations are unavailable. Verified indirect sector and issuer exposure use resolution and exposure scores of 78 and 82. Reported outcomes and announcements receive certainty scores of 100 and 72.

Each mapping's priority is `0.60 × event importance + 0.40 × mapping strength`. The per-event shortlist defaults to five direct and five indirect stocks, capped at three per sector for indirect choices. Diagnostics count threshold and shortlist omissions. An admitted security retains qualifying evidence from other events even if it was outside one event's shortlist. The consolidated score uses the highest distinct-event priority plus `min(5, max(0, second_best - 50) × 0.10)`, capped at 100. The default run returns up to ten candidates. Ties prefer a direct relationship, then strength and stable security ID. Opposing signs remain visible and produce `MIXED`.

Mapping strength, news importance, hypothesized direction, market price reaction and future investment recommendations are separate concepts.

## Configuration and API

See [the environment template](../.env.example). Limits accept 1–50 stocks per run, 1–20 of each type per event and 1–10 indirect stocks per sector. Minimum strength accepts 0–100. Universe TTL is 60 seconds to 30 days and run TTL is 1 second to 24 hours. The service retains 16 in-memory runs. Weight groups reject negative values and totals other than one.

Optional local JSON arrays configure aliases, issuer classifications, company exposures, extra sectors or replacement rules. Alias rows require `alias`, `target_name`, `kind` when applicable, and `source`, and can include `effective_from`, `effective_until` and `context_terms`. Exposure rows require `security_id`, `exposure_type`, `source`, `effective_date`, `verification`, and `limitations`. `value` is optional. Rule rows include `rule_id`, `version`, `catalyst`, `movement`, `sector_id`, `direction`, `exposure`, `rationale`, and `limitation`. Source links are provenance fields and are never fetched by the mapper.

| Method and path under `/api/v1/impact` | Behavior |
| --- | --- |
| `POST /run` | Requires a retained `news_run_id`. Accepts an optional `max_stocks` and universe `nifty500` or `direct_only`. Returns partial, unavailable or complete with diagnostics. |
| `GET /runs/{run_id}` | Reads a retained impact run. |
| `GET /latest` | Reads the latest retained impact run. |
| `GET /sectors` | Returns the internal sector hierarchy, industry label crosswalk and available issuer classification metadata. |
| `GET /universe` | Reads local constituent provenance and status. |
| `GET /rules` | Returns the rules, engineering weights, preferred exchange and version. |

Read routes start no external requests. Unrecognized or expired runs return 404, invalid options return 422, and concurrent mapping attempts return 429. Empty successful news runs return an empty successful mapping. Missing instruments return unavailable with any applicable sector hypotheses and sanitized warnings.

```powershell
uv run python scripts/run_impact.py --news-run-id NEWS_RUN_UUID
uv run python scripts/run_impact.py --collect-live --top-n 10 --diagnostics-only
```

The second command explicitly opts into a single bounded news run. The mapping heuristic supports private research. Clause rules can miss indirect language, revised business structures and ambiguous references, and no empirical market-effect validation was performed.

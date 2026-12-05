# AlphaCouncil handover

## Phase 7 backend persistence

Implemented on the clean `v0.6.0` baseline at `ce8fc689bbfc0c9f2f5604cbfcadf583894e9dc0`. The baseline suite passed 214 tests. Added SQLAlchemy with its asyncio extra, aiosqlite and Alembic to the locked Python 3.11.9 environment.

Both final suites passed 222 tests, including all 214 existing tests, with 94% backend statement coverage (452 of 7,183 statements unexecuted). The mocked Uvicorn checks on port 8765 exercised 38 legacy and ten new routes, including a real SSE stream with heartbeats, connection limits, reconnection and terminal closure. A one-round mocked job used five provider calls. After restart the original verdict, transcript, exact evidence hash and event replay were available with zero additional calls. Restart, cancellation, idempotency conflicts, queue backpressure and persisted daily budget limits were exercised against disposable SQLite files.

The initial migration upgraded twice, verified revision `0001_phase7`, matched metadata, downgraded and re-upgraded. Backup restored queued data into a separate disposable file. Foreign keys, lock handling, connection disposal and evidence integrity were verified. The targeted scan found no credential patterns in changed files. Git ignores SQLite sidecars and private settings.

| Area | Changes |
| --- | --- |
| SQLite | New `alembic.ini`, `migrations/`, `backend/db/{schema,session,runs,jobs}.py` and `scripts/check_database.py`. |
| Jobs and SSE | New `backend/jobs/{context,manager}.py`, `backend/schemas/jobs.py`, `backend/api/jobs.py` and `backend/api/history.py`. |
| Engine integration | Updated application lifespan, settings, retained news and impact services, research and council orchestration, snapshot schemas and creation, retained API handlers, and offline CLI entry points. |
| Tests and guidance | Added `tests/integration/test_phase7.py`, adjusted legacy route assertions for the ten new paths, and updated the project setup, roadmap, architecture, accounting and decisions. |

The database starts with explicit migration `0001_phase7`. The local worker recovers queued jobs and marks jobs interrupted by restart. Completed results and evidence can be read after restart with zero inference calls. Progress uses persisted sequence IDs for replay and closes after terminal events. Budget reservations, including the Judge's allocation, commit before provider dispatch intent. Uncertain attempts retain their reservations.

The backend remains single-process and loopback-only for protected research operations. Offline readiness reported no configured provider credentials and an unsupported private Gemini default. Live connectivity and inference were **NOT RUN**. Paid calls were zero. The private dotenv and local research database were untouched.

[SQLite and data model](database_architecture.md) · [Migrations and backups](database_migrations.md) · [Job API](background_jobs.md) · [SSE](progress_streaming.md) · [History and usage](research_history.md)

### Phase 7 verification commands

```powershell
$env:UV_CACHE_DIR = '.uv-cache'
uv sync --locked
uv run python --version
uv run ruff check .
uv run ruff format --check .
$env:COUNCIL_SMOKE_PORT = '8765'
$env:PHASE7_SMOKE_PORT = '8765'
uv run pytest -q
Remove-Item Env:COUNCIL_SMOKE_PORT,Env:PHASE7_SMOKE_PORT
uv run pytest --cov=backend --cov-report=term-missing
uv run python scripts/check_apis.py
uv run python scripts/run_council.py --help
uv run python scripts/run_council.py --symbol TCS --provider gemini --rounds 1 --dry-run
git diff --check
git status
```

Migration commands used a disposable SQLite file. See the [migration verification procedure](database_migrations.md).

## Phase 6.1 stabilization

On 5 December 2026, both final suites passed 214 tests with 94% backend statement coverage. Mocked council runs completed with 3, 5 and 7 generations. Zero and one round used the corrected defaults. Two rounds used a 60,000-token council limit and otherwise default budget settings. The mocked Uvicorn smoke test returned HTTP 200 on all 38 routes on port 8765 and confirmed the server shut down. Locked sync, Python 3.11.9, Ruff lint and format, offline readiness, CLI help and Git whitespace checks passed. See the Phase 6 commands below. The targeted credential scan found no matches in the milestone files.

Phase 5 defaults were applied as shared ceilings and blocked the council's five initial generations. Its token, cost and context limits also constrained the later transcript. Phase 6.1 gives independent research its original defaults and uses explicit shared settings as overrides for both workflows. The council's defaults are eight attempts, 40,000 tokens, USD 0.10 and a 240-second run timeout. Generation keeps the 45-second request timeout and shared concurrency limit of two. All first attempts, including the Judge, reserve capacity before dispatch. The default repair setting is disabled. [Budget hierarchy](token_cost_management.md)

Offline readiness and the council API now show supported model IDs and the exact configuration variable. The preserved local dotenv selects an unsupported Gemini model. Set `GEMINI_DEFAULT_MODEL=gemini-3.5-flash-lite` to select the registry entry. App configuration does not verify account access. The TCS dry run used a cached catalog downloaded on 2 December 2026 at 17:49 IST, beyond its 24-hour freshness limit. With the supported model selected explicitly, preflight estimated USD 0.02344 in reserved capacity for the one-round preview. The evidence and credential blockers still apply. Gemini, OpenAI, Upstox and Tavily credentials were absent. Connectivity and inference were **NOT RUN**, and paid calls were zero.

## Phase 6 council

Offline acceptance passed on 5 December 2026. Both final Pytest runs passed **210 tests** (183 baseline and 27 new). Backend statement coverage was **94%** with 372 of 6,296 statements unexecuted. The mocked Uvicorn smoke test exercised all **38 routes** over loopback on port 8765, received HTTP 200 from each, and verified the listener closed. Locked sync, Python 3.11.9, Ruff lint and format checks, offline readiness, CLI help and Git whitespace checks passed. Paid calls were zero.

The approved change builds on milestone `5fce8c7e35cbb8b2a08b029487875cad2125278f`. The clean offline baseline passed all 183 tests. New synthetic cases exercise both agents and the Judge with a fixed analysis clock, the actual Gemini REST adapter and a mocked HTTP transport. Phase 5 adapter tests continue to exercise both providers.

Fresh zero-, one- and two-round runs made exactly 3, 5 and 7 mocked generation calls. In the two-round fixture, Bull revised its challenged claim, Bear conceded, and the Judge returned the synthetic HOLD example documented in the [Judge guide](council_judge.md). The fixture reported 2,044 tokens including 84 thinking tokens. No billed amount was returned. Separate cases exercised BUY, SELL, explicit abstention, failed peers, invalid references, timeout, cancellation, shared budgets and cached results.

The TCS dry-runs resolved `NSE_EQ|INE467B01029` from the local catalog and reported invalid or stale evidence. Gemini was unconfigured, its existing default model was outside the registry, and the existing global attempt ceiling could not fund either planned workflow. Upstox, Tavily, OpenAI and Gemini credentials were absent. Live connectivity and live inference were **NOT RUN**. No dependencies were added and the private dotenv was preserved.

### Changed files

| Area | Files |
| --- | --- |
| New implementation | `backend/council/{service,budget,debate,prompts}.py`, `backend/schemas/council.py`, `backend/api/council.py`, `scripts/run_council.py` |
| Existing integration points | `backend/{main,config}.py`, `backend/api/research.py`, `backend/schemas/research.py`, `backend/research/{evidence,grounding,prompts,service}.py`, `backend/market_data/instruments.py` |
| Tests | New `tests/unit/test_council_policy.py` and `tests/integration/test_council_api.py`. Existing analytics and research route-count tests still assert their original subsets. |
| Configuration and guides | `.env.example`, `README.md`, new `docs/{debate_engine,council_judge,council_decision_policy}.md`, updated architecture, grounding, cost, decisions, roadmap and progress documents. |

### Verification commands

```powershell
$env:UV_CACHE_DIR = '.uv-cache'
uv sync --locked
uv run python --version
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run pytest --cov=backend --cov-report=term-missing
uv run python scripts/check_apis.py
uv run python scripts/run_council.py --help
uv run python scripts/run_council.py --symbol TCS --provider gemini --rounds 1 --dry-run
uv run python scripts/run_council.py --symbol TCS --provider gemini --rounds 2 --dry-run
$env:COUNCIL_SMOKE_PORT = '8765'
uv run pytest -q tests/integration/test_council_api.py::test_mocked_uvicorn_routes
Remove-Item Env:COUNCIL_SMOKE_PORT
git check-ignore -- .env .venv/pyvenv.cfg
git ls-files -- .env.example uv.lock
git diff --check
git status
```

## Phase 0–5 milestone verification

- On 4 December 2026, two analytics integration tests failed because their API used a fixed 3 December timestamp while the analytics, market-data and retained impact paths still read the system clock. The analytics service consequently treated the fixture as historical and excluded its undated sector classification.
- `tests/integration/test_analytics_api.py` now shares one simulated clock across those paths. The five analytics cases passed, including checks on 3 and 4 December 2026 and 1 January 2027 for current classification, historical restrictions and exclusion of future retained evidence. Tests still distinguish complete and partial profiles. Production code was untouched.
- Both full offline test runs passed 183 tests with 93% backend statement coverage. Locked sync, Python 3.11.9 verification, Ruff lint and formatting, offline readiness and Git whitespace checks passed.

## Phase 5 offline implementation complete

- Implemented explicit Gemini and OpenAI selection, six local research routes, independent Bull and Bear prompts, immutable evidence, post-generation grounding, bounded budget reservations and in-memory retention. The continuing Phase 0–4 limitations below apply to the evidence available for research.
- The 153-test baseline passed. Both final runs passed 181 tests, including 28 new tests, with 93% backend statement coverage. Locked sync, Python 3.11.9 verification, Ruff lint and formatting, and `git diff --check` passed.
- Model documents and standard prices were reviewed on 3 December 2026. Gemini and OpenAI account model queries and live inference were **NOT RUN** because both keys were absent. Mocked tests exercised both wire formats. Unsupported claims are withheld, and semantic review remains required for conditional prose. No dependencies were added.
- A local TCS preview used the public catalog and a temporary import from the audited FY2026 filing. It retained five of seven eligible items, including EPS, net margin and operating cash flow, with a conservative estimate of 3,943 input tokens. The snapshot was partial and restricted to fundamentals. The evidence was not sent to a provider.
- See the [provider guide](llm_providers.md), [agent design](agent_design.md), [grounding contract](evidence_grounding.md) and [token and cost controls](token_cost_management.md).

### Phase 5 verification commands

```powershell
uv sync --locked
uv run python --version
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run pytest --cov=backend --cov-report=term-missing
uv run python scripts/check_apis.py
uv run python scripts/check_llm_models.py
uv run python scripts/check_llm_models.py --help
uv run python scripts/run_research.py --help
git diff --check
git status
```

All 33 routes returned HTTP 200 in the mocked Uvicorn socket smoke check on port 8765. The research POST abstained on the incomplete stock fixture without using inference, and the server released the port.

## Phase 4 offline implementation complete

- Added deterministic fundamental, technical and daily risk calculations, a compact manual stock profile, six read-only routes and a validated local JSON import. Profiles resolve catalog identities with or without ranked Phase 3 candidates. All computations use the existing Python dependencies. The analytics directory and private dotenv remain ignored.
- The 135-test baseline passed. The final suite and coverage run each passed 153 tests, including 18 analytics tests, with 93% backend statement coverage. Locked sync, Python 3.11.9, Ruff lint and format checks, and `git diff --check` passed. No changes were staged.
- Upstox documents Analytics Token access to Fundamentals and historical candles. Authenticated checks are **NOT RUN** because the token is absent. The adjustment basis of Upstox candles remains unknown. Offline tests verify split handling, data gaps, return alignment and strict risk eligibility. See the [source capability matrix and local import workflow](financial_data_sources.md).
- The 3 December 2026 manual TCS demonstration verified both exchange listings and calculated FY2026 EPS, annual revenue growth and FCF from issuer filings. The profile remained partial with no authenticated quote, stock history or benchmark series. The demo and the separate synthetic CLI import used temporary stores.
- See the [analytics guide](analytics_engine.md) and [formulas](financial_formulas.md) for API usage, data quality, point-in-time rules and numerical conventions.

### Local verification commands

```powershell
uv sync --locked
uv run python --version
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run pytest --cov=backend --cov-report=term-missing
uv run python scripts/check_apis.py
git diff --check
git status
```

The Uvicorn smoke harness used an in-process server with mocked upstream traffic and an ephemeral local store. All 27 routes returned HTTP 200 on port 8765, and the server stopped and released the port afterward.

## Phase 3 offline implementation complete

- The impact mapper uses retained Phase 2 evidence and the Phase 1 public instrument catalog. It adds exact and alias-based entity matching, ISIN consolidation, versioned sector rules, configurable company exposures, and evidence-preserving ranking. The six impact routes, CLIs and configuration are documented in [the impact guide](impact_mapping.md). Phase 3 adds no dependencies.
- The existing 103-test baseline passed. Both final test runs passed 135 tests, with 95% backend statement coverage. Locked sync, Ruff and `git diff --check` passed. The mocked Uvicorn smoke check returned HTTP 200 for all 21 routes on port 8765. The server was stopped.
- Public NSE/BSE assets refreshed on 2 December 2026 at 17:49 IST and returned 23,120 catalog listings. The issuer filter yielded 5,542 security groups. Of those, 4,794 passed ISIN and name consistency checks, 1,757 had both venues, and 748 were withheld from automatic resolution for conflicting labels. The seven built-in issuer classifications matched live catalog identities. NSE/BSE identity was checked on Reliance Industries, TCS, SBI, HDFC Bank, Infosys, ICICI Bank, InterGlobe Aviation and ONGC.
- The official Nifty 500 download is documented. No permitted constituent snapshot was available locally, so live membership, the actual file row count, and index-wide sector coverage remain unverified. The engine reports unknown membership and withholds indirect stock nominations. The default cache directory is ignored by Git.
- One bounded live run returned 10 news events from 114 candidates using 14 news HTTP attempts. The initial mapper saw 13 mentions, with 10 resolved contextual matches, two ambiguous and one unresolved. It produced zero direct or indirect stock nominations, zero consolidated stocks and zero ranked candidates. The initial output contained eight sector hypotheses across seven sectors. Paid API and LLM calls were both zero.
- Live verification surfaced ambiguous ordinary-word matches and a rate-status error. The engine now ignores the lowercase word “focus” in ordinary usage and treats calls for a hike during an RBI review as an expectation. Targeted regression tests replay the observed wording. The initial sector and mention totals above are recorded for audit, and the full ephemeral news run was not recollected.
- A retained example from the live evidence is the crude-oil increase reported in the market coverage. It supports a conditional upstream producer revenue hypothesis under `oil_up_producers`, with realized prices depending on contracts, output, taxes and hedging. No stock return was inferred. The source discovery was a Google News RSS item.

## Phase 2 offline implementation complete

- The key-free engine collects Google News RSS, approved publisher and official RSS/Atom, and GDELT metadata. It applies an inclusive rolling publication window, retains source provenance, and ranks up to five or ten events using deterministic scores. Tavily remains an optional readiness integration. Phase 2 adds no dependencies and preserves the existing `.env`.
- The 65-test baseline passed. Final verification passed 103 tests with 94% backend statement coverage. Locked sync, Ruff, and `git diff --check` passed. A mocked Uvicorn smoke test returned HTTP 200 for all 15 Phase 0–2 routes on port 8765. The temporary server was stopped.
- The live 24-hour run on 2 December 2026 was partial. It used 16 HTTP attempts with three retries and returned five of 12 events. Of 114 candidates, 92 had parseable publication claims. Fourteen articles qualified and one duplicate was removed. Paid API and LLM calls were both zero.
- Google News, Mint, RBI and SEBI responded. RBI clock times lacked offsets and SEBI timestamps lacked clock times in the tested feeds. GDELT returned metadata in a direct preflight and yielded no usable response in the main run and one targeted adapter probe. PIB remains disabled because the English feed redirected to a different locale. See [source evidence and stage counts](news_sources.md).
- See the [news engine guide](news_engine.md) for request budgets, cache expiry, ranking rules and API contracts.

## Phase 1 offline implementation complete

- Phase 0 baseline passed 31 tests on Python 3.11.9. Phase 1 adds the Upstox adapter, a local atomic NSE/BSE catalog, ISIN-linked search, quotes, historical and intraday candles, exchange status and index availability. The Windows environment adds tzdata for Asia/Kolkata.
- Current work is on `main` with no staged changes. The existing `.env` and `AGENTS.md` were preserved. Provider credentials and the default instrument cache are ignored by Git.
- Locked sync, Ruff, and `git diff --check` passed. Both test runs passed 65 tests. The coverage run measured 93% backend statement coverage. Uvicorn on port 8765 returned HTTP 200 for all three foundation and seven market data routes against synthetic provider responses, and HTTP 422 for an invalid quote key. The temporary server was stopped.
- Live Upstox verification is **NOT RUN** because `UPSTOX_ANALYTICS_TOKEN` is missing. After configuring it locally, run `uv run python scripts/refresh_instruments.py --verify-live`. The command checks the official master, small NSE/BSE equity and index quote samples, daily candles and exchange status.
- Corporate-action adjustment behavior is unknown. Index availability depends on the official instrument catalog and account access. See [market data contracts, settings and limitations](market_data.md).

## Next approval gate

Phase 8 requires approval. Proposed work covers the local research terminal, stock search, news intelligence, council submission, SSE progress, evidence and history views, provider settings and usage. See the [roadmap](roadmap.md).

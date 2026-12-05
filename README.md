# AlphaCouncil

AlphaCouncil is a local research and decision-support application for NSE and BSE equities. The FastAPI backend provides market data and key-free financial news research.

## Planned capabilities

- Market Intelligence ranks unique events from a rolling 24-hour window and maps retained news evidence to listed issuers and sector hypotheses. Indirect stock discovery uses a permissioned Nifty 500 snapshot when available.
- Stock Research will offer company and symbol search, timestamped quotes, historical candlesticks, fundamentals, technical indicators, quantitative risk metrics and stock-specific news.
- Independent Bull and Bear agents receive the same evidence and can challenge, revise or concede claims. A neutral Judge produces a cited research signal subject to deterministic eligibility. The local service retains recent runs in memory.
- Users will choose OpenAI or Google Gemini by provider and model at runtime. Later modes will support per-agent selection and same-evidence model comparison.

The backend uses Python 3.11.9, uv, FastAPI, Uvicorn, Pydantic Settings, python-dotenv and HTTPX. Quality checks use Ruff, Pytest, pytest-asyncio, pytest-cov and respx. Upstox Analytics backs market data. News uses Google News RSS, approved publisher and official feeds, and GDELT DOC. See the [phase roadmap](docs/roadmap.md).

## Local setup

Run from the repository root in PowerShell with uv and Python 3.11.9 available. uv reuses the existing `.venv`.

```powershell
uv sync --locked
uv run python --version
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

Configure optional backend-only credentials in the ignored local `.env`. Environment variables take precedence over that file. Use a JSON array for `CORS_ORIGINS`. The default permits `http://localhost:3000` and `http://127.0.0.1:3000`. Set it to `[]` to disable cross-origin access. Leave model IDs blank until validated for the account. Initialize the database before starting the API.

```powershell
uv run alembic upgrade head
uv run python scripts/check_database.py
```

## API readiness

```powershell
uv run python scripts/check_apis.py
uv run python scripts/check_apis.py --live
```

The first command reports configuration only. The optional second command checks configured providers with read-only GET requests. It uses Upstox LTP, Tavily usage and OpenAI and Gemini model listing. Missing keys are skipped. The CLI reports authentication or access denial, rate limits, timeouts, network errors and unexpected results using sanitized messages. A successful check confirms the selected endpoint responded as expected. Access to other endpoints, selected models and inference remains account-specific. See [API sources and restrictions](docs/api_sources.md).

## Run the app

```powershell
uv run uvicorn backend.main:app --reload --port 8765
```

From another PowerShell shell, run the following. Press Ctrl+C in the server shell when finished.

```powershell
Invoke-RestMethod http://127.0.0.1:8765/
Invoke-RestMethod http://127.0.0.1:8765/api/v1/health
Invoke-RestMethod http://127.0.0.1:8765/api/v1/providers/status | ConvertTo-Json -Depth 4
```

- `/` returns the application name, version and status.
- `/api/v1/health` reports local service health.
- `/api/v1/providers/status` reports a `configured` boolean and `connectivity: not_tested` for each provider. Live CLI results are scoped to the CLI invocation.

## Market data

Instrument searches can fetch the official public master files on first use. The normalized cache is written under `data/raw/instruments` by default. Set `UPSTOX_ANALYTICS_TOKEN` in the local `.env` to request quotes, candles or exchange status. Public catalog refresh and a small authenticated smoke check are separate commands.

```powershell
uv run python scripts/refresh_instruments.py
uv run python scripts/refresh_instruments.py --verify-live
```

With the server running, resolve a listing by symbol, then pass the returned key to quote and history routes. Example against the official master with local credentials:

```powershell
$base = 'http://127.0.0.1:8765/api/v1'
$listing = Invoke-RestMethod "$base/stocks/instrument?q=RELIANCE&exchange=NSE"
$key = [uri]::EscapeDataString($listing.instrument.instrument_key)
Invoke-RestMethod "$base/stocks/quote?instrument_key=$key"
```

See the [market data guide](docs/market_data.md) for the full route list, error format, cache settings and verification status.

## News intelligence

News runs need no API keys. They return up to five or ten events with source evidence, ranking scores and diagnostics. Google News RSS is unofficial and source availability varies.

```powershell
uv run python scripts/check_news_sources.py --help
uv run python scripts/check_news_sources.py --live
uv run python scripts/run_news.py --live --top-n 5
```

With the server running, initiate a run in PowerShell and retrieve it by ID:

```powershell
$news = 'http://127.0.0.1:8765/api/v1/news'
$run = Invoke-RestMethod "$news/run" -Method Post -ContentType 'application/json' -Body '{"top_n":5}'
Invoke-RestMethod "$news/runs/$($run.run_id)"
```

The CLI is offline by default. In the API, only `POST /news/run` initiates discovery. See the [news engine guide](docs/news_engine.md) and [source verification results](docs/news_sources.md).

## Stock and sector impact

Send a retained news run ID to `POST /api/v1/impact/run` to get issuer candidates, sector hypotheses and evidence. The mapping uses the instrument master without live quotes. If the constituent snapshot is unavailable, direct candidates can still appear with unknown membership.

```powershell
uv run python scripts/refresh_universe.py
uv run python scripts/run_impact.py --news-run-id NEWS_RUN_UUID
```

See [the impact mapping guide](docs/impact_mapping.md) for the Nifty 500 import workflow, ranking and all six routes.

## Financial analytics

Use the read-only stock profile for deterministic fundamentals, indicators, daily risk and retained evidence. The profile works independently of automatic stock candidates. Import permissioned filings and verified price data locally to enable calculations that need those inputs.

```powershell
uv run python scripts/import_fundamentals.py path/to/company.json
uv run python scripts/run_analytics.py 'NSE_EQ|INE467B01029' --summary
```

See the [analytics API and settings](docs/analytics_engine.md), [financial data sources and imports](docs/financial_data_sources.md) and [formulas](docs/financial_formulas.md).

## Independent LLM research

Phase 5 prepares timestamped evidence for independent Bull and Bear analyses. Preview evidence locally with the research CLI. Gemini and OpenAI inference each require explicit opt-in, a configured key and an allowlisted model with verified account visibility.

```powershell
uv run python scripts/check_llm_models.py
uv run python scripts/run_research.py 'NSE_EQ|INE467B01029'
```

See [providers and setup](docs/llm_providers.md), [research routes](docs/agent_design.md), [evidence grounding](docs/evidence_grounding.md), and [token and cost controls](docs/token_cost_management.md).

## Council research

Phase 6 adds a local council with independent openings, up to two debate rounds and a neutral Judge. Five council routes expose the bounded workflow, retained transcript and effective limits. The default one-round workflow has capacity for five initial generations. The council uses up to eight attempts, 40,000 estimated tokens and USD 0.10 by default. Explicit shared budget settings can reduce this capacity. [Budget hierarchy](docs/token_cost_management.md)

```powershell
uv run python scripts/run_council.py --symbol TCS --provider gemini --rounds 1 --dry-run
```

The preview uses local evidence and reports blockers without calling a provider. See the [council API and CLI](docs/debate_engine.md), [Judge contract](docs/council_judge.md) and [decision policy](docs/council_decision_policy.md).

## Phase 7 persistence

The local API stores research evidence, runs, transcripts and usage in SQLite. Submit background research through `/api/v1/jobs/research` or `/api/v1/jobs/council`. Status URLs include a durable SSE progress stream and result URL. Keep a single loopback backend process per database. [Migrations and backup](docs/database_migrations.md) · [Jobs](docs/background_jobs.md) · [SSE](docs/progress_streaming.md) · [History and usage](docs/research_history.md)

## Run checks

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run pytest --cov=backend --cov-report=term-missing
git diff --check
```

Automated tests use mocked provider traffic. AlphaCouncil is for research and contains no trade execution features. In later phases, stale or incomplete data and model errors may affect research output. Assess evidence, data rights and applicable requirements independently before making financial decisions or sharing outputs.

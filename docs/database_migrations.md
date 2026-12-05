# SQLite setup, migrations and backup

Run commands from the repository root with the existing uv environment.

```powershell
uv sync --locked
uv run alembic upgrade head
uv run alembic current
uv run python scripts/check_database.py
uv run uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Alembic and the API both use `DATABASE_URL`. The default is `sqlite+aiosqlite:///./data/alphacouncil.db`. An explicit path already configured in the private dotenv remains effective. Startup reports a missing or incompatible revision with the migration command. Running the same upgrade again is safe. The API performs zero schema upgrades at startup. `DATABASE_ENABLED=false` is available for transient diagnostic execution. History, job, usage and inference requests that require the database return 503 in that mode.

`DATABASE_BUSY_TIMEOUT_MS` defaults to 5,000 milliseconds. `DATABASE_ENABLE_WAL=false` skips enabling WAL at startup. SQLite can retain a journal mode previously set on the same file.

Production research data requires a backup before migration. Use the standard SQLite online backup API through the check script. This produces a consistent destination even if WAL contains committed changes. Supply a new file. The script rejects an existing destination.

```powershell
New-Item -ItemType Directory -Force data/backups
uv run python scripts/check_database.py --backup data/backups/alphacouncil-verified.db
```

To verify restoration, point `DATABASE_URL` at the copied backup under a new disposable path and run `uv run python scripts/check_database.py`. Stop the API before switching the configured database file. Preserve the previous file and its sidecars for recovery. SQLite online backups are self-contained. Copying just the primary file while a database is open can miss WAL changes.

Run downgrade tests only against an explicitly disposable database. Downgrade to `base` removes Phase 7 tables and their contents.

```powershell
$env:DATABASE_URL = 'sqlite+aiosqlite:///./data/phase7-disposable.db'
uv run alembic upgrade head
uv run alembic upgrade head
uv run alembic current
uv run alembic check
uv run python scripts/check_database.py
uv run alembic downgrade base
uv run alembic upgrade head
Remove-Item Env:DATABASE_URL
```

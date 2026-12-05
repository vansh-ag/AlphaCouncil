"""SQLite lifecycle and short async transactions."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import event, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from backend.config import PROJECT_ROOT, Settings

REVISION = "0001_phase7"


class DatabaseError(RuntimeError):
    """Public database failure without an underlying DSN or SQL payload."""


def database_url(settings: Settings) -> URL:
    try:
        url = make_url(settings.database_url.get_secret_value())
    except ArgumentError:
        raise DatabaseError("Configure DATABASE_URL with a local sqlite+aiosqlite file.") from None
    if (
        url.drivername != "sqlite+aiosqlite"
        or not url.database
        or url.database == ":memory:"
        or url.query
        or url.host
        or url.username
        or url.password
    ):
        raise DatabaseError("Configure DATABASE_URL with a local sqlite+aiosqlite file.")
    path = PROJECT_ROOT / url.database
    path.parent.mkdir(parents=True, exist_ok=True)
    return url.set(database=str(Path(path).resolve()))


class Database:
    def __init__(self, settings: Settings):
        url = database_url(settings)
        self.path = Path(url.database)
        self.engine = create_async_engine(url, hide_parameters=True)

        @event.listens_for(self.engine.sync_engine, "connect")
        def setup(connection, _):
            cursor = connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute(f"PRAGMA busy_timeout={settings.database_busy_timeout_ms}")
            finally:
                cursor.close()

        self.wal = settings.database_enable_wal

    @asynccontextmanager
    async def transaction(self, *, write: bool = False) -> AsyncIterator[AsyncConnection]:
        try:
            async with self.engine.begin() as connection:
                if write:
                    await connection.exec_driver_sql("BEGIN IMMEDIATE")
                yield connection
        except SQLAlchemyError:
            raise DatabaseError(
                "Database operation failed. Check the schema and database lock."
            ) from None

    async def verify(self):
        if not self.path.is_file():
            raise DatabaseError("Database schema unavailable. Run uv run alembic upgrade head.")
        try:
            async with self.engine.connect() as connection:
                versions = (
                    (await connection.execute(text("SELECT version_num FROM alembic_version")))
                    .scalars()
                    .all()
                )
                if versions == [REVISION] and self.wal:
                    await connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        except SQLAlchemyError:
            versions = []
        if versions != [REVISION]:
            raise DatabaseError("Database schema unavailable. Run uv run alembic upgrade head.")

    async def close(self):
        await self.engine.dispose()

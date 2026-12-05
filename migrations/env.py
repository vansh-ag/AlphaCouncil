"""Run versioned migrations against the configured local file."""

import asyncio

from alembic import context

from backend.config import Settings
from backend.db.schema import metadata
from backend.db.session import Database


def migrate(connection):
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()


async def main():
    settings = Settings()
    config_url = context.config.attributes.get("database_url")
    if config_url:
        settings = settings.model_copy(update={"database_url": config_url})
    db = Database(settings)
    try:
        async with db.engine.begin() as connection:
            await connection.run_sync(migrate)
    finally:
        await db.close()


if context.is_offline_mode():
    raise RuntimeError("Use online migrations for the local SQLite file.")
asyncio.run(main())

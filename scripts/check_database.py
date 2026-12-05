"""Verify the local schema or make a consistent SQLite backup to a new file."""

import argparse
import asyncio
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings
from backend.db.session import Database, DatabaseError, database_url


def backup(settings: Settings, destination: Path):
    source = Path(database_url(settings).database)
    # Exclusive creation prevents replacing any existing database or backup.
    with destination.open("xb"):
        pass
    try:
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original,
            closing(sqlite3.connect(destination)) as target,
        ):
            original.backup(target)
            if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise DatabaseError("Backup failed the SQLite consistency check.")
    except Exception:
        destination.unlink(missing_ok=True)
        raise


async def verify(settings):
    db = Database(settings)
    try:
        await db.verify()
    finally:
        await db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    try:
        settings = Settings()
        asyncio.run(verify(settings))
        if args.backup:
            backup(settings, args.backup.resolve())
            print("Consistent SQLite backup created.")
        else:
            print("Database schema verified.")
    except (OSError, ValueError, sqlite3.Error, DatabaseError):
        print(
            "Database check failed. Review the configured file and run uv run alembic current.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

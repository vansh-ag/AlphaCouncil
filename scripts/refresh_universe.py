"""Validate and import a locally obtained official Nifty 500 CSV."""

import argparse
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from pydantic_settings import SettingsError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import PROJECT_ROOT, Settings  # noqa: E402
from backend.impact_engine.universe import NIFTY_PAGE, NSE_PAGE, UniverseStore, read_bounded  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, help="Permissioned official local CSV file.")
    parser.add_argument("--source", choices=("niftyindices", "nse"), default="niftyindices")
    parser.add_argument(
        "--retrieved-at", type=datetime.fromisoformat, help="Source download time and offset."
    )
    parser.add_argument(
        "--effective-date", type=date.fromisoformat, help="Official effective date if supplied."
    )
    args = parser.parse_args()
    if args.csv is not None and (
        args.retrieved_at is None or args.retrieved_at.utcoffset() is None
    ):
        parser.error("--csv requires --retrieved-at with a timezone offset")
    if args.csv is None and (args.retrieved_at is not None or args.effective_date is not None):
        parser.error("Snapshot dates require --csv")
    try:
        settings = Settings()
        store = UniverseStore(
            PROJECT_ROOT / settings.impact_universe_cache_dir,
            settings.impact_universe_cache_ttl_seconds,
        )
        now = datetime.now(UTC)
        if args.csv:
            payload = read_bounded(args.csv)
            store.import_csv(
                payload,
                NIFTY_PAGE if args.source == "niftyindices" else NSE_PAGE,
                args.retrieved_at,
                args.effective_date,
                now,
            )
        _, status = store.read(now)
        print(status.model_dump_json(indent=2))
        return 0
    except (ValueError, OSError, SettingsError):
        print(
            "Universe import failed. Check the source file, dates and local settings.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

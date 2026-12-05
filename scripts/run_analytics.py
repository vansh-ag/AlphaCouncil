"""Run the stock research profile locally using the same service as the API."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from pydantic import TypeAdapter, ValidationError
from pydantic_settings import SettingsError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.api.analytics import analysis_time, parse_as_of  # noqa: E402
from backend.config import Settings  # noqa: E402
from backend.main import create_app  # noqa: E402
from backend.market_data.base import InstrumentKey, MarketDataError  # noqa: E402
from backend.schemas.analytics import Profile  # noqa: E402


async def research(args: argparse.Namespace) -> Profile:
    key = TypeAdapter(InstrumentKey).validate_python(args.instrument_key)
    explicit = parse_as_of(args.as_of) if args.as_of else None
    if explicit is not None and explicit.tzinfo is None:
        raise ValueError("Timestamp needs an offset")
    as_of = analysis_time(explicit)
    app = create_app(Settings(database_enabled=False))
    async with app.router.lifespan_context(app):
        return await app.state.analytics_engine.profile(
            key, as_of, args.scope, explicit is not None
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instrument_key")
    parser.add_argument("--as-of")
    parser.add_argument("--scope", choices=("consolidated", "standalone"), default="consolidated")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    try:
        result = asyncio.run(research(args))
    except MarketDataError as error:
        print(f"{error.code}: {error.message}", file=sys.stderr)
        return 2
    except (ValidationError, ValueError, SettingsError):
        print("Invalid instrument, as-of timestamp or local settings.", file=sys.stderr)
        return 2
    if args.summary:
        print(
            json.dumps(
                result.model_dump(
                    mode="json",
                    include={
                        "security_id",
                        "name",
                        "listings",
                        "sector",
                        "quality",
                        "status",
                        "as_of",
                        "master",
                        "sector_provenance",
                    },
                ),
                ensure_ascii=True,
                indent=2,
            )
        )
    else:
        print(result.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

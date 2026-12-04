"""Run bounded key-free financial news discovery."""

import argparse
import asyncio
import sys
from pathlib import Path

from pydantic import ValidationError
from pydantic_settings import SettingsError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings  # noqa: E402
from backend.news_engine.pipeline import NewsEngine, NewsError  # noqa: E402
from backend.news_engine.transport import news_client  # noqa: E402
from backend.schemas.news import NewsRequest  # noqa: E402


async def execute(request: NewsRequest, *, probe: bool, diagnostics_only: bool) -> int:
    settings = Settings()
    async with news_client(settings.news_request_timeout_seconds) as client:
        result = await NewsEngine(client, settings).run(request, probe=probe)
    exclude = {"events", "evidence"} if diagnostics_only else None
    print(result.model_dump_json(indent=2, exclude=exclude))
    return int(result.status == "failed")


def main(*, probe: bool = False) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Probe one query per discovery provider and the approved publisher feeds."
            if probe
            else __doc__
        )
    )
    parser.add_argument("--live", action="store_true", help="Enable bounded public HTTPS requests.")
    parser.add_argument("--top-n", type=int, choices=(5, 10))
    parser.add_argument("--lookback-hours", type=int)
    parser.add_argument(
        "--diagnostics-only", action="store_true", help="Print counts and diagnostics."
    )
    options = parser.parse_args()
    if not options.live:
        print("Live news requests NOT RUN. Use --live to opt in.")
        return 0
    try:
        request = NewsRequest(top_n=options.top_n, lookback_hours=options.lookback_hours)
        return asyncio.run(
            execute(request, probe=probe, diagnostics_only=probe or options.diagnostics_only)
        )
    except (ValidationError, SettingsError, NewsError):
        print("Invalid news options or local settings.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

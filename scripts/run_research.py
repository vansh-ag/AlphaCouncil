"""Preview evidence locally or explicitly authorize one bounded Bull and Bear run."""

import argparse
import asyncio
import sys
from pathlib import Path

from pydantic import ValidationError
from pydantic_settings import SettingsError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings  # noqa: E402
from backend.main import create_app  # noqa: E402
from backend.market_data.base import MarketDataError  # noqa: E402
from backend.research.service import ResearchError  # noqa: E402
from backend.schemas.research import ResearchRequest, RunBudget  # noqa: E402


async def research(args):
    settings = Settings()
    if args.live and not args.provider:
        raise ResearchError("invalid_request")
    request = ResearchRequest(
        instrument_key=args.instrument_key,
        provider=args.provider,
        model=args.model,
        as_of=args.as_of,
        research_horizon=args.horizon,
        news_run_id=args.news_run_id,
        impact_run_id=args.impact_run_id,
        budget=RunBudget(max_attempts=2, max_cost_usd=args.max_cost_usd),
    )
    app = create_app(
        settings if args.live else settings.model_copy(update={"database_enabled": False})
    )
    async with app.router.lifespan_context(app):
        engine = app.state.research_engine
        if args.live:
            result = await engine.run(request)
            print(result.model_dump_json(indent=2))
            return int(result.status == "failed")
        snapshot, _ = await engine.preview(request)
        print("Evidence preview. Live LLM inference NOT RUN.")
        print(snapshot.model_dump_json(indent=2))
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instrument_key")
    parser.add_argument("--provider", choices=("gemini", "openai"))
    parser.add_argument("--model")
    parser.add_argument("--as-of")
    parser.add_argument(
        "--horizon", choices=("short_term", "medium_term", "long_term"), default="medium_term"
    )
    parser.add_argument("--news-run-id")
    parser.add_argument("--impact-run-id")
    parser.add_argument("--max-cost-usd")
    parser.add_argument(
        "--live", action="store_true", help="Authorize at most two potentially billed calls."
    )
    try:
        return asyncio.run(research(parser.parse_args()))
    except (MarketDataError, ResearchError) as error:
        print(f"{error.code}: {error.message}", file=sys.stderr)
        return 2
    except (ValidationError, SettingsError, ValueError):
        print("Invalid research arguments or local settings.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

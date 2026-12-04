"""Map a retained local news run or explicitly collect a bounded live sample."""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from uuid import UUID

import httpx
from pydantic_settings import SettingsError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings  # noqa: E402
from backend.impact_engine.pipeline import ImpactEngine, ImpactError  # noqa: E402
from backend.market_data.instruments import InstrumentMaster  # noqa: E402
from backend.news_engine.pipeline import NewsEngine, NewsError  # noqa: E402
from backend.news_engine.transport import news_client  # noqa: E402
from backend.providers.upstox import Upstox  # noqa: E402
from backend.schemas.impact import ImpactRequest  # noqa: E402
from backend.schemas.news import NewsRequest  # noqa: E402


async def execute(args: argparse.Namespace) -> int:
    settings = Settings()
    if (
        args.max_stocks is not None
        and not 1 <= args.max_stocks <= settings.impact_max_stocks_per_run
    ):
        raise ValueError("Invalid stock limit")
    async with httpx.AsyncClient(
        timeout=settings.request_timeout_seconds, trust_env=False
    ) as client:
        if args.news_run_id:
            options = ImpactRequest(
                news_run_id=args.news_run_id, max_stocks=args.max_stocks, universe=args.universe
            )
            response = await client.post(
                f"http://127.0.0.1:{args.port}/api/v1/impact/run",
                json=options.model_dump(mode="json"),
                timeout=150,
            )
            response.raise_for_status()
            print(response.text)
            return 0
        async with news_client(settings.news_request_timeout_seconds) as discovery:
            news = await NewsEngine(discovery, settings).run(NewsRequest(top_n=args.top_n))
        master = InstrumentMaster(
            Upstox(client, settings),
            settings.instrument_cache_dir,
            settings.instrument_refresh_seconds,
        )
        engine = ImpactEngine(master, settings)
        result = await engine.run(
            ImpactRequest(
                news_run_id=news.run_id, max_stocks=args.max_stocks, universe=args.universe
            ),
            news,
        )
        output = {
            "news": {
                "run_id": str(news.run_id),
                "status": news.status,
                "diagnostics": news.diagnostics.model_dump(),
            },
            "impact": result.model_dump(mode="json"),
        }
        if args.diagnostics_only:
            for key in ("mentions", "topic_mentions", "catalysts", "sectors", "candidates"):
                output["impact"].pop(key)
            output["examples"] = [
                {
                    "company": item.security.name,
                    "membership": item.membership,
                    "direction": item.direction,
                    "event_id": item.impacts[0].catalyst.evidence.event_id,
                    "catalyst": item.impacts[0].catalyst.kind,
                    "evidence": item.impacts[0].catalyst.evidence.excerpt,
                    "urls": item.impacts[0].catalyst.evidence.urls,
                }
                for item in result.candidates[:3]
            ]
            output["sector_examples"] = [
                {
                    "sector": item.sector_id,
                    "direction": item.direction,
                    "rule": item.rule_id,
                    "evidence": item.catalyst.evidence.excerpt,
                    "urls": item.catalyst.evidence.urls,
                }
                for item in result.sectors[:3]
            ]
            output["unresolved_examples"] = [
                {
                    "mention": item.mention,
                    "status": item.resolution,
                    "reason": item.ambiguity.reason if item.ambiguity else item.uncertainty,
                }
                for item in [row for row in result.mentions if row.resolution != "resolved"][:6]
            ]
        print(json.dumps(output, indent=2, ensure_ascii=True))
        return int(result.status == "unavailable")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--news-run-id", type=UUID, help="Retained run ID in the local FastAPI process."
    )
    mode.add_argument(
        "--collect-live", action="store_true", help="Opt in to one bounded news collection."
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--top-n", type=int, choices=(5, 10), default=10)
    parser.add_argument("--max-stocks", type=int)
    parser.add_argument("--universe", choices=("nifty500", "direct_only"))
    parser.add_argument("--diagnostics-only", action="store_true")
    args = parser.parse_args()
    if not args.news_run_id and not args.collect_live:
        print("Impact run NOT RUN. Pass --news-run-id or explicitly opt in with --collect-live.")
        return 0
    if not 1 <= args.port <= 65535:
        parser.error("Invalid loopback port")
    try:
        return asyncio.run(execute(args))
    except (ValueError, SettingsError, httpx.HTTPError, NewsError, ImpactError):
        print(
            "Impact run failed. Check the options, local server and source status.", file=sys.stderr
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

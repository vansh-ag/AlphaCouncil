"""Refresh the local instrument master or verify a small live Upstox sample."""

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
from pydantic import ValidationError
from pydantic_settings import SettingsError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings  # noqa: E402
from backend.market_data.base import IST, CandleInterval, Exchange, MarketDataError  # noqa: E402
from backend.market_data.service import MarketService  # noqa: E402
from backend.providers.upstox import Upstox  # noqa: E402


async def run(settings: Settings, *, verify_live: bool) -> int:
    if verify_live and settings.upstox_analytics_token is None:
        print("Live verification NOT RUN (Upstox Analytics token missing).")
        return 1
    async with httpx.AsyncClient(
        timeout=settings.request_timeout_seconds, trust_env=False
    ) as client:
        provider = Upstox(client, settings)
        market = MarketService(provider, settings)
        try:
            catalog = await market.master.get(force=True)
        except MarketDataError as error:
            print(f"Instrument master FAILED ({error.code}).")
            return 1
        print(f"Official instrument master refreshed ({len(catalog.by_key)} listings).")
        if not verify_live:
            return 0

        async def verify(label: str, call: Callable[[], Awaitable[object]]) -> bool:
            try:
                await call()
            except MarketDataError as error:
                print(f"{label} FAILED ({error.code}).")
                return False
            print(f"{label} verified.")
            return True

        day: date = datetime.now(IST).date()

        async def equity_quote(exchange: Exchange) -> None:
            listing = catalog.resolve("RELIANCE", "NSE")
            if exchange == "BSE":
                if listing.isin is None:
                    raise MarketDataError("instrument_not_found")
                listing = catalog.resolve(listing.isin, "BSE")
            quotes = await provider.get_quotes([listing])
            if (
                listing.instrument_key not in quotes
                or quotes[listing.instrument_key].last_price is None
            ):
                raise MarketDataError("instrument_not_available")

        async def index_quote() -> None:
            listing = catalog.resolve("NIFTY 50", "NSE")
            quotes = await provider.get_quotes([listing])
            if (
                listing.instrument_key not in quotes
                or quotes[listing.instrument_key].last_price is None
            ):
                raise MarketDataError("instrument_not_available")

        async def history() -> None:
            instrument = catalog.resolve("RELIANCE", "NSE")
            candles = await provider.get_candles(
                instrument,
                CandleInterval.parse("1d"),
                (day - timedelta(days=7), day - timedelta(days=1)),
            )
            if not candles:
                raise MarketDataError("instrument_not_available")

        results = [
            await verify("NSE equity quote and authentication", lambda: equity_quote("NSE")),
            await verify("BSE equity quote", lambda: equity_quote("BSE")),
            await verify("NSE index quote", index_quote),
            await verify("NSE daily candles", history),
            await verify("NSE market status", lambda: provider.get_market_status("NSE")),
        ]
        return int(not all(results))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify-live", action="store_true", help="Also verify authenticated endpoints."
    )
    args = parser.parse_args()
    try:
        settings = Settings()
    except (SettingsError, ValidationError):
        print("Invalid settings. Review .env.example.", file=sys.stderr)
        return 2
    return asyncio.run(run(settings, verify_live=args.verify_live))


if __name__ == "__main__":
    raise SystemExit(main())

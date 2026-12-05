"""Preview a council using the local catalog and point-in-time files, or opt into inference."""

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError
from pydantic_settings import SettingsError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings
from backend.council import budget, debate
from backend.llm.registry import MODELS
from backend.main import create_app
from backend.market_data.base import IST, MarketDataError
from backend.research.service import ResearchError
from backend.schemas.council import CouncilRequest


async def council(args):
    settings = Settings()
    app = create_app(
        settings if args.live else settings.model_copy(update={"database_enabled": False})
    )
    async with app.router.lifespan_context(app):
        service = app.state.council_engine
        market = app.state.market_service
        market.master.cache_only = not args.live
        if args.symbol:
            listing = await market.instrument(None, args.symbol, args.exchange)
            key = listing.instrument.instrument_key
        else:
            key = args.instrument_key
        request = CouncilRequest(
            instrument_key=key,
            provider=args.provider,
            model=args.model,
            horizon=args.horizon,
            debate_rounds=args.rounds,
            as_of=args.as_of or (None if args.live else datetime.now(IST)),
        )
        if args.live:
            if not args.provider or not args.model:
                raise ResearchError("invalid_request")
            result = await service.run(request)
            print(result.model_dump_json(indent=2))
            return int(result.state != "COMPLETED")
        selection_issue = None
        selection_detail = None
        try:
            provider, model = service.research.settings_for(request.research_request())
        except ResearchError as error:
            if error.code != "model_not_allowed":
                raise
            provider, model = args.provider or service.s.default_llm_provider, None
            selection_issue = error.code
            selection_detail = error.message
        snapshot, body = await service.research.preview(request.research_request())
        rounds = service.rounds(request)
        stages = budget.workflow(rounds)
        caps = budget.limits(service.s)
        minimum_tokens = (
            budget.token_total(
                stages, budget.base_slots(service.s, args.horizon, stages, body, snapshot)
            )
            if body is not None
            else None
        )
        reasons = [debate.eligibility(snapshot, args.horizon)]
        info = next(row for row in service.research.providers() if row.provider == provider)
        configured = info.configured
        if not configured:
            reasons.append("provider_not_configured")
        estimate = ceiling = None
        if model is None:
            reasons.append(selection_issue or "model_required")
        if sum(n for _, n in stages) > caps.max_attempts:
            reasons.append("workflow_exceeds_attempt_budget")
        if body is None:
            reasons.append("required_context_exceeds_input_budget")
        elif model:
            try:
                _, estimate, ceiling, _ = budget.plan(
                    service.s, MODELS[provider, model], args.horizon, rounds, body, snapshot
                )
            except debate.Withhold as error:
                reasons.append(str(error))
        print(
            json.dumps(
                {
                    "mode": "offline dry run",
                    "security": snapshot.name,
                    "security_id": snapshot.security_id,
                    "instrument_key": key,
                    "as_of": snapshot.as_of.isoformat(),
                    "sufficiency": snapshot.sufficiency.status,
                    "provider": provider,
                    "configured": configured,
                    "model": model,
                    "supported_models": info.supported_models,
                    "model_configuration_issue": selection_detail
                    or (info.model_configuration_issue if model is None else None),
                    "connectivity": "NOT RUN",
                    "inference": "NOT RUN",
                    "planned_stages": [stage for stage, _ in stages],
                    "expected_calls": sum(n for _, n in stages),
                    "token_ceiling": caps.max_tokens,
                    "estimated_tokens_before_transcript_growth": minimum_tokens,
                    "estimated_reserved_tokens": estimate,
                    "cost_ceiling_usd": str(caps.max_cost),
                    "estimated_reservation_usd": str(ceiling) if ceiling is not None else None,
                    "potential_abstention_reasons": list(dict.fromkeys(filter(None, reasons))),
                },
                indent=2,
            )
        )
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--instrument-key")
    group.add_argument("--symbol")
    parser.add_argument("--exchange", choices=("NSE", "BSE"), default="NSE")
    parser.add_argument("--provider", choices=("gemini", "openai"))
    parser.add_argument("--model")
    parser.add_argument("--rounds", choices=range(3), type=int)
    parser.add_argument(
        "--horizon", choices=("short_term", "medium_term", "long_term"), default="medium_term"
    )
    parser.add_argument("--as-of")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run", action="store_true", help="Local evidence and budget preview (default)."
    )
    mode.add_argument(
        "--live", action="store_true", help="Authorize one bounded, potentially billed council run."
    )
    try:
        return asyncio.run(council(parser.parse_args()))
    except (ResearchError, MarketDataError) as error:
        print(f"{error.code}: {error.message}", file=sys.stderr)
    except (ValueError, ValidationError, SettingsError):
        print("Invalid council arguments or local configuration.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

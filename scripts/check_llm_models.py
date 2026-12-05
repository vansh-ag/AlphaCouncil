"""Show the model allowlist; --live checks account model metadata only."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from pydantic import ValidationError
from pydantic_settings import SettingsError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings  # noqa: E402
from backend.main import create_app  # noqa: E402


async def check(args):
    app = create_app(Settings(database_enabled=False))
    async with app.router.lifespan_context(app):
        engine = app.state.research_engine
        providers = [
            row for row in engine.providers() if not args.provider or row.provider == args.provider
        ]
        results = []
        for provider in providers:
            for model in engine.models(provider.provider):
                if args.live:
                    check_status = await engine.check_model(provider.provider, model.model)
                else:
                    check_status = "NOT RUN"
                results.append(
                    {
                        "model": model.model_dump(mode="json"),
                        "configuration": "configured" if provider.configured else "unconfigured",
                        "default_provider": provider.default,
                        "default_model": provider.default_model,
                        "model_configuration_issue": provider.model_configuration_issue,
                        "model_lookup": check_status,
                        "live_inference": "NOT RUN",
                    }
                )
        print(json.dumps(results, indent=2))
        return int(
            args.live
            and any(
                result["model_lookup"] not in {"listed", "provider_not_configured"}
                for result in results
            )
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("gemini", "openai"))
    parser.add_argument(
        "--live", action="store_true", help="Check the allowlisted model with a read-only GET."
    )
    try:
        return asyncio.run(check(parser.parse_args()))
    except (ValidationError, SettingsError):
        print("Invalid local settings.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

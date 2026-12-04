"""Report API configuration or explicitly check live connectivity."""

import argparse
import asyncio
import sys
from pathlib import Path

from pydantic import ValidationError
from pydantic_settings import SettingsError

# Support running the file directly from an uninstalled development checkout.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings  # noqa: E402
from backend.providers.readiness import check_providers  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Make read-only provider requests.")
    args = parser.parse_args()

    try:
        settings = Settings()
    except (SettingsError, ValidationError):
        print("Invalid settings. Review local configuration against .env.example.", file=sys.stderr)
        return 2

    statuses = asyncio.run(check_providers(settings, live=args.live))
    print("Live connectivity check" if args.live else "Configuration only (live checks NOT RUN)")
    for name, status in statuses.items():
        configuration = "Configured" if status.configured else "Not configured"
        connectivity = status.connectivity.replace("_", " ").capitalize()
        print(f"{name}: {configuration} | {connectivity} | {status.detail}")

    return int(any(status.connectivity == "connection_failed" for status in statuses.values()))


if __name__ == "__main__":
    raise SystemExit(main())

"""Import a permissioned, versioned local analytics snapshot."""

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError
from pydantic_settings import SettingsError

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.analytics.store import LocalStore, read_document  # noqa: E402
from backend.config import Settings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path)
    parser.add_argument(
        "--benchmark", action="store_true", help="Import a daily index PriceHistory"
    )
    args = parser.parse_args()
    try:
        store = LocalStore(Settings().analytics_data_dir)
        document = read_document(args.document)
        if args.benchmark:
            history = store.put_benchmark(document)
            print(
                f"Imported {len(history.bars)} benchmark observations for {history.instrument_key}"
            )
        else:
            bundle = store.put(document)
            print(f"Imported {bundle.security_id} with {len(bundle.statements)} filing versions")
    except ValidationError as error:
        for issue in error.errors(include_input=False, include_context=False, include_url=False)[
            :20
        ]:
            location = ".".join(map(str, issue["loc"]))
            print(f"{location or 'document'}: {issue['msg']}", file=sys.stderr)
        return 2
    except (OSError, ValueError, SettingsError) as error:
        print(
            f"Import failed ({type(error).__name__}). Check the input path, ISIN and size.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

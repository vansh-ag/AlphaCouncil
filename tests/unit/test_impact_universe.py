from datetime import timedelta
from pathlib import Path

import pytest

from backend.impact_engine.identity import SecurityIndex
from backend.impact_engine.universe import NIFTY_PAGE, UniverseStore, parse_csv

CSV = (Path(__file__).parents[1] / "fixtures" / "impact" / "constituents.csv").read_bytes()


def test_constituent_parser_matches_symbol_and_isin(impact_catalog, impact_now):
    accepted = parse_csv(CSV, NIFTY_PAGE, impact_now, impact_now.date(), expected_count=5)
    index = SecurityIndex.from_catalog(impact_catalog, "NSE")
    assert len(accepted.match(index)) == 5 and len(accepted.sha256) == 64
    renamed = parse_csv(
        CSV.replace(b"RELIANCE,EQ", b"RENAME,EQ"), NIFTY_PAGE, impact_now, None, expected_count=5
    )
    assert len(renamed.match(index)) == 4


def test_missing_invalid_stale_and_failed_refresh_preserve_current(tmp_path, impact_now):
    store = UniverseStore(tmp_path, 3600, expected_count=5)
    assert store.read(impact_now)[1].verification == "unavailable"
    current = store.import_csv(CSV, NIFTY_PAGE, impact_now, impact_now.date(), impact_now)
    existing = store.path.read_bytes()
    for invalid in (CSV.splitlines()[0], CSV.replace(b"Symbol", b"Wrong"), CSV + b"extra,data\n"):
        with pytest.raises(ValueError):
            store.import_csv(invalid, NIFTY_PAGE, impact_now, None, impact_now)
    assert store.path.read_bytes() == existing
    assert store.read(impact_now)[0] == current
    snapshot, status = store.read(impact_now + timedelta(hours=2))
    assert snapshot is None and status.verification == "stale" and status.membership_count == 5


def test_previous_snapshot_preserved_and_selected_by_effective_date(tmp_path, impact_now):
    store = UniverseStore(tmp_path, 86400 * 3, expected_count=5)
    yesterday = impact_now - timedelta(days=1)
    old = store.import_csv(CSV, NIFTY_PAGE, yesterday, yesterday.date(), impact_now)
    new = store.import_csv(
        CSV.replace(b"Services", b"Aviation", 1),
        NIFTY_PAGE,
        impact_now,
        impact_now.date(),
        impact_now,
    )
    assert store.previous.exists() and store.read(impact_now, yesterday)[0] == old
    assert store.read(impact_now)[0] == new
    with pytest.raises(ValueError, match="Older downloads"):
        store.import_csv(CSV, NIFTY_PAGE, yesterday, None, impact_now)

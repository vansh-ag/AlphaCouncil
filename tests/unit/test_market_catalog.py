from datetime import datetime

import pytest

from backend.market_data.base import IST, MarketDataError, MasterSource
from backend.market_data.instruments import Catalog, InstrumentMaster, parse_instruments


def test_catalog_validates_rows_and_ranks_symbols_and_linked_isins(instrument_rows):
    nse, bse = instrument_rows["NSE"], instrument_rows["BSE"]
    malformed = {**nse[0], "instrument_key": "NSE_EQ|INZ999999999"}
    parsed = parse_instruments("NSE", [*nse, nse[0], malformed])
    assert len(parsed) == len(nse)
    assert parsed[nse[0]["instrument_key"]].tick_size == 5
    catalog = Catalog(
        MasterSource(sources=(), downloaded_at=datetime.now(IST)),
        {
            **parsed,
            **parse_instruments("BSE", bse),
        },
    )
    assert [item.exchange for _, item in catalog.rank("reliance", None)] == ["NSE", "BSE"]
    assert len(catalog.rank("inz000000001", None)) == 2
    assert catalog.resolve("702", "BSE").trading_symbol == "RELIANCE-B"
    assert catalog.resolve("state bank of india", "NSE").trading_symbol == "SBIN"
    assert catalog.rank("infos", None)[0][1].trading_symbol == "INFY"
    assert catalog.rank("hdfc", None)[0][1].trading_symbol == "HDFCBANK"
    assert catalog.rank("tata motors", None)[0][1].trading_symbol == "SYNTHETICTATAMOTORS"
    with pytest.raises(MarketDataError, match="Multiple listings"):
        catalog.resolve("TCS", None)
    with pytest.raises(MarketDataError, match="Instrument not found"):
        catalog.resolve("reli", "NSE")


def test_conflicting_duplicates_and_missing_exchange_equities_are_rejected(instrument_rows):
    rows = instrument_rows["NSE"]
    with pytest.raises(MarketDataError, match="invalid response"):
        parse_instruments("NSE", [*rows, {**rows[0], "name": "Conflicting Name"}])
    with pytest.raises(MarketDataError, match="invalid response"):
        parse_instruments("NSE", [{"garbage": True}])


@pytest.mark.asyncio
async def test_atomic_refresh_preserves_last_valid_cache(tmp_path, instrument_rows):
    class Provider:
        fail = False
        calls = 0

        async def download_master(self, exchange):
            self.calls += 1
            if self.fail and exchange == "BSE":
                raise MarketDataError("upstream_timeout")
            return f"https://test.invalid/{exchange}", instrument_rows[exchange]

    provider = Provider()
    master = InstrumentMaster(provider, tmp_path, 60)
    initial = await master.get()
    backup = master.path.read_bytes()
    assert len(initial.by_key) == 10
    assert await master.get() is initial
    assert (await InstrumentMaster(provider, tmp_path, 60).get()).by_key == initial.by_key
    assert provider.calls == 2

    provider.fail = True
    with pytest.raises(MarketDataError, match="timed out"):
        await master.get(force=True)
    assert master.path.read_bytes() == backup
    assert list(tmp_path.iterdir()) == [master.path]

    old = InstrumentMaster(provider, tmp_path, 0)
    fallback = await old.get()
    assert fallback.master.stale and fallback.by_key == initial.by_key
    attempts = provider.calls
    assert (await old.get()).master.stale
    assert provider.calls == attempts

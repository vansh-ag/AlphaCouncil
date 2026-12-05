"""Persistent instrument catalog built from provider-listed instruments."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import monotonic

from pydantic import BaseModel, ValidationError

from backend.config import PROJECT_ROOT
from backend.market_data.base import (
    IST,
    Exchange,
    Instrument,
    MarketDataError,
    MarketDataProvider,
    MasterSource,
)
from backend.utils.files import atomic_write

EXCHANGES: tuple[Exchange, ...] = ("NSE", "BSE")
LOG = logging.getLogger(__name__)
DISK_LIMIT = 32 * 1024 * 1024


class _StoredMaster(BaseModel):
    master: MasterSource
    instruments: tuple[Instrument, ...]


@dataclass(frozen=True)
class Catalog:
    master: MasterSource
    by_key: dict[str, Instrument]

    def rank(self, query: str, exchange: Exchange | None) -> list[tuple[int, Instrument]]:
        query = query.strip().casefold()
        if not query:
            raise MarketDataError("invalid_request")
        ranked = {}
        linked_isins = set()
        for item in self.by_key.values():
            if exchange is not None and item.exchange != exchange:
                continue
            symbol, name = item.trading_symbol.casefold(), item.name.casefold()
            isin = item.isin.casefold() if item.isin else None
            token = item.exchange_token if item.segment == "BSE_EQ" else None
            if query in {symbol, isin, token}:
                rank = 0
            elif query == name:
                rank = 1
            elif symbol.startswith(query):
                rank = 3
            elif name.startswith(query):
                rank = 4
            elif query in symbol or query in name:
                rank = 5
            else:
                continue
            ranked[item.instrument_key] = (rank, item)
            if rank <= 1 and item.isin:
                linked_isins.add(item.isin)
        if exchange is None and linked_isins:
            for item in self.by_key.values():
                if item.isin in linked_isins:
                    original = ranked.get(item.instrument_key)
                    if original is None or original[0] > 2:
                        ranked[item.instrument_key] = (2, item)
        return sorted(
            ranked.values(),
            key=lambda match: (
                match[0],
                match[1].trading_symbol.casefold(),
                EXCHANGES.index(match[1].exchange),
                match[1].instrument_key,
            ),
        )

    def resolve(
        self,
        query: str,
        exchange: Exchange | None,
        *,
        ranked: list[tuple[int, Instrument]] | None = None,
    ) -> Instrument:
        if ranked is None:
            ranked = self.rank(query, exchange)
        if not ranked or ranked[0][0] > 1:
            raise MarketDataError("instrument_not_found")
        best_rank, best = ranked[0]
        if any(
            rank == best_rank or (best.isin is not None and item.isin == best.isin)
            for rank, item in ranked[1:]
        ):
            raise MarketDataError("ambiguous_instrument")
        return best


def _validate_instrument(item: Instrument) -> None:
    segment, _, identifier = item.instrument_key.partition("|")
    if (
        item.segment != segment
        or not segment.startswith(f"{item.exchange}_")
        or (segment.endswith("_INDEX") and item.instrument_type != "INDEX")
        or (segment.endswith("_EQ") and item.isin is not None and identifier != item.isin)
        or not item.trading_symbol.strip()
        or not item.name.strip()
    ):
        raise ValueError("Inconsistent instrument")


def parse_instruments(exchange: Exchange, rows: list[object]) -> dict[str, Instrument]:
    instruments: dict[str, Instrument] = {}
    malformed = 0
    for row in rows:
        if not isinstance(row, dict) or "segment" not in row:
            malformed += 1
            continue
        if row["segment"] not in (f"{exchange}_EQ", f"{exchange}_INDEX"):
            continue
        try:
            fields = dict(row)
            if type(fields.get("exchange_token")) is int:
                fields["exchange_token"] = str(fields["exchange_token"])
            if fields.get("isin") == "":
                fields["isin"] = None
            item = Instrument.model_validate(fields)
            _validate_instrument(item)
        except (ValidationError, ValueError):
            malformed += 1
            continue
        existing = instruments.setdefault(item.instrument_key, item)
        if existing != item:
            raise MarketDataError("invalid_upstream_response")
    if malformed:
        LOG.warning("instrument_rows_skipped", extra={"exchange": exchange, "count": malformed})
    if malformed > len(instruments) or not any(
        item.segment == f"{exchange}_EQ" for item in instruments.values()
    ):
        raise MarketDataError("invalid_upstream_response")
    return instruments


def _read_cache(path: Path) -> Catalog | None:
    try:
        with path.open("rb") as file:
            raw = file.read(DISK_LIMIT + 1)
        if len(raw) > DISK_LIMIT:
            raise ValueError("Instrument cache is too large")
        saved = _StoredMaster.model_validate_json(raw)
        by_key = {item.instrument_key: item for item in saved.instruments}
        if len(by_key) != len(saved.instruments) or saved.master.downloaded_at > datetime.now(IST):
            raise ValueError("Invalid instrument cache")
        if {item.exchange for item in saved.instruments if item.segment.endswith("_EQ")} != set(
            EXCHANGES
        ):
            raise ValueError("Missing exchange in instrument cache")
        for item in saved.instruments:
            _validate_instrument(item)
        return Catalog(saved.master, by_key)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        LOG.warning("instrument_cache_read_failed")
        return None


def _write_cache(path: Path, catalog: Catalog) -> None:
    record = _StoredMaster(master=catalog.master, instruments=tuple(catalog.by_key.values()))
    raw = record.model_dump_json().encode("utf-8")
    if len(raw) > DISK_LIMIT:
        raise OSError("Instrument cache is too large")
    atomic_write(path, raw)


class InstrumentMaster:
    def __init__(self, provider: MarketDataProvider, directory: Path, refresh_seconds: int) -> None:
        self.provider = provider
        self.path = PROJECT_ROOT / directory / "master.json"
        self.refresh_seconds = refresh_seconds
        self._catalog: Catalog | None = None
        self._loaded = False
        self.cache_only = False
        self._lock = asyncio.Lock()
        self._retry_at = 0.0
        self._failure: MarketDataError | None = None

    async def get(self, *, force: bool = False) -> Catalog:
        async with self._lock:
            if not self._loaded:
                self._catalog = await asyncio.to_thread(_read_cache, self.path)
                self._loaded = True
            current = self._catalog
            now = datetime.now(IST)
            if self.cache_only:
                if current is None:
                    raise MarketDataError("instrument_not_found")
                stale = (now - current.master.downloaded_at).total_seconds() >= self.refresh_seconds
                return Catalog(
                    current.master.model_copy(update={"stale": current.master.stale or stale}),
                    current.by_key,
                )
            if not force and current is not None:
                if (now - current.master.downloaded_at).total_seconds() < self.refresh_seconds:
                    return current
            if not force and monotonic() < self._retry_at:
                if current is None:
                    error = self._failure or MarketDataError("upstream_unavailable")
                    raise MarketDataError(error.code, retry_after=error.retry_after)
                return Catalog(current.master.model_copy(update={"stale": True}), current.by_key)

            try:
                sources, instruments = [], {}
                for exchange in EXCHANGES:
                    source, rows = await self.provider.download_master(exchange)
                    instruments.update(await asyncio.to_thread(parse_instruments, exchange, rows))
                    sources.append(source)
                    del rows
                refreshed = Catalog(
                    MasterSource(sources=tuple(sources), downloaded_at=datetime.now(IST)),
                    instruments,
                )
                await asyncio.to_thread(_write_cache, self.path, refreshed)
            except (MarketDataError, OSError) as exc:
                error = (
                    exc
                    if isinstance(exc, MarketDataError)
                    else MarketDataError("upstream_unavailable")
                )
                self._retry_at = monotonic() + max(60, error.retry_after or 0)
                self._failure = MarketDataError(error.code, retry_after=error.retry_after)
                LOG.warning("instrument_refresh_failed", extra={"error_code": error.code})
                if force or current is None:
                    raise error from None
                return Catalog(current.master.model_copy(update={"stale": True}), current.by_key)

            self._catalog = refreshed
            self._retry_at = 0
            self._failure = None
            return refreshed

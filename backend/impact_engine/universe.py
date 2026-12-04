"""Import and retain permissioned official Nifty 500 snapshots locally."""

import csv
import hashlib
import io
from datetime import date, datetime
from pathlib import Path
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from backend.impact_engine.identity import SecurityIndex, valid_isin
from backend.market_data.base import IST
from backend.schemas.impact import UniverseStatus
from backend.utils.files import atomic_write

NIFTY_PAGE = "https://www.niftyindices.com/indices/equity/broad-based-indices/NIFTY-500"
NSE_PAGE = "https://www.nseindia.in/static/products-services/indices-nifty500-index"
SOURCES = frozenset({NIFTY_PAGE, NSE_PAGE})
MAX_BYTES = 256 * 1024


class Constituent(BaseModel, frozen=True):
    symbol: str = Field(pattern=r"^[A-Z0-9][A-Z0-9&._-]{0,31}$")
    isin: str
    name: str = Field(min_length=1, max_length=180)
    industry: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_isin(self) -> "Constituent":
        if not valid_isin(self.isin):
            raise ValueError("Invalid constituent ISIN")
        return self


class Snapshot(BaseModel, frozen=True):
    source_url: str
    retrieved_at: AwareDatetime
    effective_date: date | None = None
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    members: tuple[Constituent, ...]

    @model_validator(mode="after")
    def validate_members(self) -> "Snapshot":
        if self.source_url not in SOURCES:
            raise ValueError("Unrecognized official source")
        if self.effective_date and self.effective_date > self.retrieved_at.astimezone(IST).date():
            raise ValueError("Effective date after source retrieval")
        if not self.members or any(
            len({getattr(item, field) for item in self.members}) != len(self.members)
            for field in ("isin", "symbol")
        ):
            raise ValueError("Empty or duplicate constituents")
        return self

    def match(self, index: SecurityIndex) -> dict[str, Constituent]:
        return {
            member.isin: member
            for member in self.members
            if index.nse_symbols.get(member.symbol) == {member.isin}
            and index.securities[member.isin].identity_status == "valid_isin"
        }


def read_bounded(path: Path) -> bytes:
    with path.open("rb") as handle:
        body = handle.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("Constituent file exceeds the size limit")
    return body


def parse_csv(
    raw: bytes,
    source_url: str,
    retrieved_at: datetime,
    effective_date: date | None,
    *,
    expected_count: int = 500,
) -> Snapshot:
    if len(raw) > MAX_BYTES:
        raise ValueError("Constituent file exceeds the size limit")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
        headers = {header.strip().casefold(): header for header in reader.fieldnames or ()}
        required = {"symbol", "company name"}
        isin_column = headers.get("isin code") or headers.get("isin")
        if (
            not required <= headers.keys()
            or not isin_column
            or len(headers) != len(reader.fieldnames or [])
        ):
            raise ValueError("Invalid constituent CSV headers")
        members = []
        for row in reader:
            if None in row or len(members) >= expected_count:
                raise ValueError("Unexpected constituent columns or count")
            industry = (row.get(headers.get("industry", "")) or "").strip()
            members.append(
                Constituent(
                    symbol=(row.get(headers["symbol"]) or "").strip().upper(),
                    isin=(row.get(isin_column) or "").strip().upper(),
                    name=(row.get(headers["company name"]) or "").strip(),
                    industry=industry or None,
                )
            )
    except (UnicodeError, csv.Error):
        raise ValueError("Invalid constituent CSV encoding or syntax") from None
    if len(members) != expected_count:
        raise ValueError("Unexpected constituent count")
    return Snapshot(
        source_url=source_url,
        retrieved_at=retrieved_at,
        effective_date=effective_date,
        sha256=hashlib.sha256(raw).hexdigest(),
        members=tuple(sorted(members, key=lambda item: item.symbol)),
    )


class UniverseStore:
    def __init__(self, directory: Path, ttl: int, *, expected_count: int = 500) -> None:
        self.path = directory / "nifty500.json"
        self.previous = directory / "nifty500.previous.json"
        self.ttl = ttl
        self.expected_count = expected_count

    def _load(self, path: Path) -> Snapshot | None:
        try:
            snapshot = Snapshot.model_validate_json(read_bounded(path))
            return snapshot if len(snapshot.members) == self.expected_count else None
        except (ValueError, OSError):
            return None

    def import_csv(
        self,
        raw: bytes,
        source_url: str,
        retrieved_at: datetime,
        effective_date: date | None,
        now: datetime,
    ) -> Snapshot:
        snapshot = parse_csv(
            raw, source_url, retrieved_at, effective_date, expected_count=self.expected_count
        )
        if snapshot.retrieved_at > now:
            raise ValueError("Source retrieval timestamp is in the future")
        current = self._load(self.path)
        if current and snapshot.retrieved_at < current.retrieved_at:
            raise ValueError("Older downloads cannot replace the latest snapshot")
        if current and current.sha256 != snapshot.sha256:
            atomic_write(self.previous, current.model_dump_json().encode("utf-8"))
        atomic_write(self.path, snapshot.model_dump_json().encode("utf-8"))
        return snapshot

    def read(
        self, now: datetime, as_of: datetime | None = None
    ) -> tuple[Snapshot | None, UniverseStatus]:
        reference = as_of or now
        for path in (self.path, self.previous):
            snapshot = self._load(path)
            if snapshot is None or snapshot.retrieved_at > now:
                continue
            effective = snapshot.effective_date or snapshot.retrieved_at.astimezone(IST).date()
            if effective > reference.astimezone(IST).date() or (
                snapshot.effective_date is None and snapshot.retrieved_at > reference
            ):
                continue
            stale = (now - snapshot.retrieved_at).total_seconds() >= self.ttl
            return (None if stale else snapshot), UniverseStatus(
                verification="stale" if stale else "verified",
                source_url=snapshot.source_url,
                retrieved_at=snapshot.retrieved_at,
                effective_date=snapshot.effective_date,
                sha256=snapshot.sha256,
                membership_count=len(snapshot.members),
                warning="constituent_snapshot_stale" if stale else None,
            )
        return None, UniverseStatus(
            verification="unavailable",
            source_url=NIFTY_PAGE,
            warning="no_valid_permissioned_constituent_snapshot",
        )

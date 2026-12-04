"""Security-level identity over the existing exchange instrument master."""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

from backend.market_data.base import Exchange, Instrument
from backend.market_data.instruments import Catalog
from backend.schemas.impact import Security

WORD = re.compile(r"[^\W_]+")
LEGAL_SUFFIXES = {"limited", "ltd", "lt", "incorporated", "inc", "private", "pvt", "plc"}
ISSUER_ABBREVIATIONS = {
    "serv": "services",
    "svcs": "services",
    "corp": "corporation",
    "corporatio": "corporation",
}
EQUITY_TYPES = {
    "NSE": {"EQ", "BE", "BZ", "SM", "ST", "SZ"},
    "BSE": {"A", "B", "T", "X", "XT", "M", "MT", "MS", "Z", "ZP", "P", "TS", "EQ"},
}


def tokens(value: str) -> tuple[str, ...]:
    return tuple(WORD.findall(unicodedata.normalize("NFKC", value).casefold()))


def company_name(value: str, *, expand: bool = True) -> tuple[str, ...]:
    parts = list(tokens(value))
    while len(parts) > 1 and parts[-1] in LEGAL_SUFFIXES:
        parts.pop()
    return tuple(ISSUER_ABBREVIATIONS.get(part, part) if expand else part for part in parts)


def valid_isin(value: str | None) -> bool:
    if not value or re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", value) is None:
        return False
    digits = "".join(str(int(char, 36)) for char in value)
    return (
        sum(
            sum(map(int, str(int(char) * (1 + index % 2))))
            for index, char in enumerate(reversed(digits))
        )
        % 10
        == 0
    )


@dataclass(frozen=True)
class SecurityIndex:
    securities: dict[str, Security]
    names: dict[tuple[str, ...], frozenset[str]]
    nse_symbols: dict[str, frozenset[str]]

    @classmethod
    def from_catalog(cls, catalog: Catalog, preferred: Exchange) -> "SecurityIndex":
        groups: dict[str, list[Instrument]] = defaultdict(list)
        for item in catalog.by_key.values():
            if item.segment.endswith("_EQ") and item.instrument_type in EQUITY_TYPES[item.exchange]:
                valid = valid_isin(item.isin)
                if valid and not (
                    item.isin and item.isin.startswith("INE") and item.isin[7:9] == "01"
                ):
                    continue
                key = item.isin if valid else item.instrument_key
                assert key is not None
                groups[key].append(item)

        securities = {}
        names: dict[tuple[str, ...], set[str]] = defaultdict(set)
        nse_symbols: dict[str, set[str]] = defaultdict(set)
        for key, values in groups.items():
            listings = tuple(
                sorted(values, key=lambda row: (row.exchange != preferred, row.instrument_key))
            )
            preferred_row = listings[0]
            isin = key if valid_isin(key) else None
            labels = {company_name(row.name) for row in listings}
            # Truncation and legal suffix spelling are common across exchange feeds.
            # Materially different names remain visible and block automatic resolution.
            compatible = all(
                a == b or len(a) >= 2 and len(b) >= 2 and (a == b[: len(a)] or b == a[: len(b)])
                for a in labels
                for b in labels
            )
            status = (
                "conflicting_metadata"
                if not compatible
                else "valid_isin"
                if isin
                else "invalid_isin"
                if preferred_row.isin
                else "missing_isin"
            )
            display = max(
                listings, key=lambda row: len(" ".join(company_name(row.name, expand=False)))
            )
            securities[key] = Security(
                security_id=key,
                name=display.name if compatible else preferred_row.name,
                isin=isin,
                listings=listings,
                preferred_instrument_key=preferred_row.instrument_key,
                identity_status=status,
            )
            for row in listings:
                names[company_name(row.name)].add(key)
                if row.exchange == "NSE":
                    nse_symbols[row.trading_symbol.strip().upper()].add(key)
        return cls(
            securities,
            {name: frozenset(keys) for name, keys in names.items()},
            {symbol: frozenset(keys) for symbol, keys in nse_symbols.items()},
        )

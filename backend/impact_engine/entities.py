"""Deterministic, provenance-aware entity mentions in article evidence."""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Literal

from backend.impact_engine.identity import WORD, SecurityIndex, company_name, tokens
from backend.impact_engine.taxonomy import INDIGO, INFOSYS, TCS_SBI
from backend.market_data.base import Exchange
from backend.schemas.impact import Alias, AmbiguousEntity, CompanyMention, ResolvedEntity

ALIASES = (
    Alias(
        alias="RIL",
        target_name="Reliance Industries",
        source="https://www.ril.com/ar2025-26/index.html",
    ),
    Alias(alias="TCS", target_name="Tata Consultancy Services", source=TCS_SBI),
    Alias(alias="SBI", target_name="State Bank of India", source=TCS_SBI),
    Alias(
        alias="IndiGo",
        target_name="InterGlobe Aviation",
        kind="brand",
        source=INDIGO,
        context_terms=(
            "airline",
            "aviation",
            "flight",
            "flights",
            "airport",
            "aircraft",
            "passenger",
            "passengers",
            "fleet",
        ),
    ),
    Alias(
        alias="Infosys Technologies",
        target_name="Infosys",
        kind="historical",
        source=INFOSYS,
        effective_until=date(2011, 6, 15),
    ),
)
GROUPS = {
    ("tata",): "tata",
    ("tata", "group"): "tata",
    ("adani",): "adani",
    ("adani", "group"): "adani",
    ("reliance",): "reliance",
    ("reliance", "group"): "reliance",
    ("jio",): "jio",
}
GENERIC = {
    "it",
    "idea",
    "yes",
    "one",
    "all",
    "and",
    "go",
    "on",
    "in",
    "of",
    "is",
    "india",
    "focus",
}
SUBSIDIARIES = {"subsidiary", "unit", "arm", "videsh"}
COMPARISON = re.compile(r"\b(?:versus|vs|compared (?:with|to)|competitor|rival|peer)\b", re.I)
LEGAL_NAME = re.compile(r"\b(?:[A-Z][\w&'-]+\s+){1,6}(?:Ltd\.?|Limited|PLC)\b")
Method = Literal[
    "company_name", "symbol", "bse_code", "isin", "abbreviation", "brand", "historical"
]


@dataclass(frozen=True)
class Reference:
    key: str
    method: Method
    quality: int
    alias: Alias | None = None
    exchange: Exchange | None = None


@dataclass(frozen=True)
class TaggedMention:
    mention: CompanyMention
    start: int
    end: int


class EntityResolver:
    def __init__(self, index: SecurityIndex, aliases: tuple[Alias, ...]) -> None:
        self.index = index
        self.refs: dict[tuple[str, ...], list[Reference]] = defaultdict(list)
        self.groups: dict[str, set[str]] = defaultdict(set)
        for name, keys in index.names.items():
            if name:
                self.refs[name].extend(Reference(key, "company_name", 100) for key in sorted(keys))
                if name[0] in GROUPS.values():
                    self.groups[name[0]].update(keys)
        for key, info in index.securities.items():
            if info.isin:
                self.refs[(info.isin.casefold(),)].append(Reference(key, "isin", 100))
            for listing in info.listings:
                raw_name = company_name(listing.name, expand=False)
                if raw_name and raw_name != company_name(listing.name):
                    self.refs[raw_name].append(Reference(key, "company_name", 100))
                symbol = tokens(listing.trading_symbol)
                if symbol:
                    self.refs[symbol].append(
                        Reference(key, "symbol", 92, exchange=listing.exchange)
                    )
                code = listing.exchange_token
                if listing.exchange == "BSE" and code and code.isdecimal():
                    self.refs[(code,)].append(Reference(key, "bse_code", 97, exchange="BSE"))
        for alias in aliases:
            for key in sorted(index.names.get(company_name(alias.target_name), ())):
                self.refs[company_name(alias.alias)].append(
                    Reference(
                        key,
                        alias.kind,
                        {"abbreviation": 85, "brand": 84, "historical": 80}[alias.kind],
                        alias,
                    )
                )
        self.lengths = {}
        for name in (*self.refs, *GROUPS):
            if name:
                self.lengths[name[0]] = max(self.lengths.get(name[0], 0), len(name))

    def _available(
        self,
        phrase: tuple[str, ...],
        surface: str,
        before: str,
        text: str,
        on: date,
    ) -> tuple[list[Reference], str | None]:
        refs = self.refs.get(phrase, ())
        if not refs:
            return [], None
        explicit = re.search(r"\b(?:nse|bse|ticker|symbol|scrip)\s*[:#-]\s*$", before, re.I)
        explicit_bse = re.search(r"\bbse\s*(?:scrip\s+code)?\s*[:#-]?\s*$", before, re.I)
        exchange = re.search(r"\b(nse|bse)\s*[:#-]\s*$", before, re.I)
        venue = exchange.group(1).upper() if exchange else None
        possible = []
        context = f" {' '.join(tokens(text))} "
        after = text[len(before) + len(surface) :]
        ticker_context = re.match(
            r"\s+(?:shares?\b|stock\b|report\w*\b|post\w*\b|announc\w*\b|wins?\b|"
            r"secures?\b|acquires?\b|cancell?\w*\b|(?:quarterly )?earnings\b)",
            after,
            re.I,
        )
        for ref in refs:
            alias = ref.alias
            if venue and (
                (ref.exchange is not None and ref.exchange != venue)
                or not any(row.exchange == venue for row in self.index.securities[ref.key].listings)
            ):
                continue
            if ref.method == "bse_code" and not explicit_bse:
                continue
            if len(phrase) == 1 and phrase[0] in GENERIC and not explicit:
                continue
            if ref.method == "symbol" and len(phrase) == 1 and len(phrase[0]) <= 2 and not explicit:
                continue
            if (
                ref.method == "symbol"
                and len(phrase) == 1
                and not explicit
                and not surface.isupper()
                and (len(phrase[0]) <= 3 or phrase[0] == "indigo" or not ticker_context)
            ):
                # Mixed-case brands can use the sourced alias path.
                continue
            if alias and (
                (alias.effective_from and on < alias.effective_from)
                or (
                    alias.kind != "historical"
                    and alias.effective_until
                    and on > alias.effective_until
                )
                or (
                    alias.context_terms
                    and not any(
                        f" {' '.join(tokens(term))} " in context for term in alias.context_terms
                    )
                )
            ):
                continue
            possible.append(ref)
        if (
            not possible
            and refs
            and (explicit or len(phrase) == 1 and phrase[0] in GENERIC and surface.isupper())
        ):
            return [], "short_or_ordinary_symbol_requires_entity_context"
        return possible, None

    def mentions(self, text: str, event_id: str, article_id: str, on: date) -> list[TaggedMention]:
        text = unicodedata.normalize("NFKC", text)
        words = list(WORD.finditer(text))
        normalized = tuple(word.group().casefold() for word in words)
        matches = []
        occupied = []
        offset = 0
        while offset < len(words):
            start = words[offset].start()
            for length in range(
                min(self.lengths.get(normalized[offset], 1), len(words) - offset), 0, -1
            ):
                phrase = normalized[offset : offset + length]
                end = words[offset + length - 1].end()
                surface = text[start:end]
                group = GROUPS.get(phrase)
                refs, unresolved = self._available(phrase, surface, text[:start], text, on)
                explicit = bool(
                    re.search(r"\b(?:nse|bse|symbol|ticker)\s*[:#-]\s*$", text[:start], re.I)
                )
                if explicit:
                    group = None
                if not group and not refs and not unresolved and not (explicit and length == 1):
                    continue
                following = tuple(
                    word
                    for word in normalized[offset + length : offset + length + 3]
                    if word not in {"ltd", "limited", "s", "its", "owned"}
                )
                contextual = bool(following and following[0] in SUBSIDIARIES) or bool(
                    COMPARISON.search(text[:start])
                    or re.search(r"\b(?:among|including|such as|alongside)\s*$", text[:start], re.I)
                )
                role = "contextual" if contextual else "unknown"
                base = dict(
                    mention=surface,
                    article_id=article_id,
                    event_id=event_id,
                    evidence=text,
                    role=role,
                )
                # Name and explicit references outrank a ticker alias for the same surface.
                best = max((ref.quality for ref in refs), default=0)
                candidates = {ref.key for ref in refs if ref.quality == best}
                if group:
                    candidates = self.groups.get(group, set()) | candidates
                conflicting = any(
                    self.index.securities[key].identity_status == "conflicting_metadata"
                    for key in candidates
                )
                if group or len(candidates) > 1 or conflicting or unresolved and not explicit:
                    mention = CompanyMention(
                        **base,
                        resolution="ambiguous",
                        ambiguity=AmbiguousEntity(
                            alternatives=tuple(sorted(candidates)[:8]),
                            alternative_count=len(candidates),
                            reason=(
                                "unqualified_business_group"
                                if group
                                else "conflicting_listing_metadata"
                                if conflicting
                                else unresolved or "multiple_securities_match"
                            ),
                        ),
                    )
                elif len(candidates) == 1:
                    ref = next(ref for ref in refs if ref.key in candidates and ref.quality == best)
                    mention = CompanyMention(
                        **base,
                        resolution="resolved",
                        entity=ResolvedEntity(
                            security=self.index.securities[ref.key],
                            method=ref.method,
                            quality=ref.quality,
                            alias=ref.alias,
                        ),
                        uncertainty=(
                            "historical_name_reference"
                            if ref.method == "historical"
                            else "mentions_affiliate_or_comparison"
                            if contextual
                            else None
                        ),
                    )
                else:
                    mention = CompanyMention(
                        **base, resolution="unresolved", uncertainty=unresolved or "unknown_ticker"
                    )
                matches.append(TaggedMention(mention, start, end))
                occupied.append((start, end))
                offset += length
                break
            else:
                offset += 1
        for match in LEGAL_NAME.finditer(text):
            label = company_name(match.group())
            if len(label) == 1 and label[0] in GENERIC:
                continue
            if any(left < match.end() and match.start() < right for left, right in occupied):
                continue
            matches.append(
                TaggedMention(
                    CompanyMention(
                        mention=match.group(),
                        event_id=event_id,
                        article_id=article_id,
                        evidence=text,
                        role="unknown",
                        resolution="unresolved",
                        uncertainty="name_not_in_instrument_master",
                    ),
                    match.start(),
                    match.end(),
                )
            )
        return sorted(matches, key=lambda item: (item.start, item.end))

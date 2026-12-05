"""Point-in-time evidence projection, prioritization and token bounds."""

from collections import Counter
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from backend.llm.registry import estimate_input_tokens
from backend.market_data.base import IST
from backend.research.prompts import SCHEMA_TEXT, canonical, digest
from backend.schemas.analytics import Metric, Profile
from backend.schemas.research import (
    EvidenceItem,
    EvidenceSnapshot,
    EvidenceSufficiency,
    Horizon,
    Kind,
)

PREFIX = {
    "fundamental": "FUND",
    "technical": "TECH",
    "risk": "RISK",
    "quote": "QUOTE",
    "news": "NEWS",
    "impact": "IMPACT",
    "metadata": "META",
}
PRIORITY = (
    "revenue_annual_growth",
    "eps",
    "net_margin",
    "operating_cash_flow",
    "free_cash_flow",
    "roe",
    "net_income_annual_growth",
    "gross_npa_ratio",
    "capital_adequacy",
    "solvency_ratio",
    "aum_growth",
    "market_cap",
    "pe",
    "pb",
    "debt_to_equity",
    "quick_ratio",
    "rsi_14",
    "distance_sma_50",
    "annualized_volatility",
    "maximum_drawdown",
    "beta",
    "cvar_95",
)
CONFLICT = "Opposing annual and quarterly growth signs"


def source_ref(value: str) -> str:
    # Keep safe public references and drop URL userinfo, query strings and fragments.
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"https", "http"} and parsed.hostname:
            return f"{parsed.scheme}://{parsed.hostname}{parsed.path}"[:300]
    except ValueError:
        return "source_reference_withheld"
    return value[:100] if ":" not in value else "local_source_reference"


def eligible_metric(row: Metric, as_of: datetime, kind: Kind) -> bool:
    return (
        row.status == "available"
        and row.value is not None
        and row.as_of <= as_of
        and (row.period is None or row.period[1] <= as_of.date())
        and bool(row.provenance)
        and all(
            source.verified
            and source.llm_shareable
            and (source.filed_at is None or source.filed_at <= as_of)
            and (kind == "fundamental" or source.retrieved_at <= as_of)
            for source in row.provenance
        )
        and (kind != "fundamental" or any(source.filed_at is not None for source in row.provenance))
    )


def age_days(period: tuple[date, date] | None, as_of: datetime) -> int | None:
    return (as_of.date() - period[1]).days if period else None


def pack(profile: Profile) -> tuple[list[EvidenceItem], EvidenceSufficiency]:
    items = []
    counts: Counter[str] = Counter()
    as_of = profile.as_of
    scopes: list[Kind] = []
    blocked = set()
    identity_verified = (
        not profile.master.stale
        and profile.master.downloaded_at <= as_of
        and any(
            listing.isin == profile.security_id
            and listing.instrument_key.endswith("|" + profile.security_id)
            for listing in profile.listings
        )
    )

    def add(kind: Kind, original_id: str, label: str, value, **data):
        counts[kind] += 1
        item = EvidenceItem(
            id=f"{PREFIX[kind]}-{counts[kind]:03d}",
            security_id=profile.security_id,
            as_of=as_of,
            kind=kind,
            original_id=original_id,
            label=label,
            value=value,
            **data,
        )
        items.append(item)

    summary_limits = tuple(
        dict.fromkeys(
            (
                *profile.quality.missing_inputs,
                *profile.quality.warnings,
            )
        )
    )
    if identity_verified:
        add(
            "metadata",
            "security",
            "Security identity",
            profile.name[:160],
            observed_at=profile.master.downloaded_at,
            sources=tuple(map(source_ref, profile.master.sources)),
            quality="verified",
            limitations=tuple(row.instrument_key for row in profile.listings),
        )
    for kind, rows in (("news", profile.news), ("impact", profile.impact)):
        exact = set()
        for row in sorted(
            rows, key=lambda e: (e.event_id, e.direction or "", e.excerpt or "", e.references)
        ):
            stamp = row.observed_at
            excerpt = (row.excerpt or row.title or "")[:160]
            key = row.event_id, excerpt, row.direction, row.mapping_type, row.references
            if key in exact or not stamp or stamp > as_of or as_of - stamp > timedelta(days=30):
                continue
            if not row.references or not excerpt:
                continue
            exact.add(key)
            labels = ["Reported catalyst" if kind == "news" else "Phase 3 exposure hypothesis"]
            if row.mapping_type:
                labels.append(row.mapping_type)
            if row.direction:
                labels.append(row.direction)
            add(
                kind,
                f"{row.run_id}/{row.event_id}",
                " | ".join(labels),
                excerpt,
                observed_at=stamp,
                sources=tuple(map(source_ref, row.references)),
                quality="reported",
                limitations=tuple(item[:100] for item in row.limitations[:3]),
            )
        if exact:
            scopes.append(kind)
    technical_ok = profile.technicals.prices.split_basis_verified
    risk_ok = profile.risk.prices.split_basis_verified and profile.risk.strict
    limits = {"fundamental": 550, "technical": 10, "risk": 10}
    groups = (
        ("fundamental", profile.fundamentals.metrics, True),
        ("technical", profile.technicals.latest, technical_ok),
        ("risk", profile.risk.metrics, risk_ok),
    )
    for kind, rows, adjustment_ok in groups:
        for row in sorted(rows, key=lambda item: item.id):
            if not adjustment_ok or not eligible_metric(row, as_of, kind):
                continue
            age = age_days(row.period, as_of)
            if age is None or not 0 <= age <= limits[kind]:
                blocked.add(kind)
                continue
            observed = max(
                (
                    source.filed_at or source.retrieved_at
                    for source in row.provenance
                    if (source.filed_at or source.retrieved_at) <= as_of
                ),
                default=None,
            )
            if observed is None:
                continue
            add(
                kind,
                row.id,
                row.name,
                row.value,
                unit=row.unit,
                period=row.period,
                observed_at=observed,
                sources=tuple(sorted({source_ref(source.reference) for source in row.provenance})),
                quality="verified",
                limitations=tuple(row.warnings),
            )
        if counts[kind]:
            scopes.append(kind)
    fundamentals = any(
        item.original_id
        in {
            "eps",
            "net_margin",
            "operating_cash_flow",
            "free_cash_flow",
            "roe",
            "revenue_annual_growth",
            "gross_npa_ratio",
            "solvency_ratio",
            "aum_growth",
        }
        for item in items
        if item.kind == "fundamental"
    )
    valuation = any(item.original_id in {"pe", "pb", "market_cap"} for item in items)
    price_analysis = "technical" in scopes and "risk" in scopes
    status = (
        "invalid_or_stale"
        if not identity_verified
        else "sufficient"
        if fundamentals and price_analysis and valuation
        else "partial"
        if fundamentals or price_analysis
        else "invalid_or_stale"
        if blocked
        else "insufficient"
    )
    missing = [
        kind
        for kind in ("fundamental", "technical", "risk", "news", "impact")
        if kind not in scopes
    ]
    notes = [f"No eligible data: {', '.join(missing)}."] if missing else []
    if not valuation:
        notes.append("Current valuation is unavailable.")
    if profile.quote is not None or "quote" in profile.quality.missing_inputs:
        notes.append("Upstox quotes are withheld from external inference.")
    if not profile.fundamentals.versions_complete:
        notes.append("Historical filing versions unverified.")
    if not identity_verified:
        notes.append("Catalog identity is stale or undated for this analysis time.")
    if blocked:
        notes.append("Stale or undated metrics were excluded.")
    adjustment = (
        f"Technical adjustment {profile.technicals.prices.adjustment}; "
        f"risk adjustment {profile.risk.prices.adjustment}."
    )
    notes.append(adjustment)
    notes.extend(summary_limits)
    quote = profile.quote
    current_quote = bool(
        quote
        and quote.instrument_key in {row.instrument_key for row in profile.listings}
        and quote.currency == "INR"
        and quote.last_price
        and quote.last_price > 0
        and quote.exchange_timestamp
        and quote.exchange_timestamp <= as_of
        and quote.freshness in {"fresh", "last_available_market_close"}
        and not quote.stale_if_error
    )
    if current_quote:
        notes.insert(
            0, f"Verified local quote: {quote.freshness} at {quote.exchange_timestamp.isoformat()}."
        )
    add(
        "metadata",
        "data_quality",
        "Availability and data quality",
        "; ".join(notes[:10]),
        quality="limitation",
        limitations=tuple(notes),
    )
    return items, EvidenceSufficiency(
        status=status,
        scopes=tuple(scopes),
        limitations=tuple(notes),
        current_quote_verified=current_quote,
        verified_quote_at=quote.exchange_timestamp if current_quote else None,
        strict_risk_verified=risk_ok and profile.risk.prices.adjustment != "unknown",
    )


def wire_items(items: tuple[EvidenceItem, ...], references: dict[str, int]) -> list:
    return [
        [
            item.id,
            item.label,
            item.value,
            item.unit,
            "/".join(day.isoformat() for day in item.period) if item.period else None,
            item.observed_at.isoformat() if item.observed_at else None,
            item.quality,
            references[item.sources[0]] if item.sources else None,
        ]
        for item in items
    ]


def wire(
    snapshot_hash: str, name: str, security_id: str, as_of: datetime, scopes: tuple, items: tuple
) -> str:
    sources = tuple(dict.fromkeys(item.sources[0] for item in items if item.sources))
    return canonical(
        {
            "snapshot_hash": snapshot_hash,
            "security": [security_id, name],
            "as_of": as_of.isoformat(),
            "scopes": scopes,
            "columns": "id,label,value,unit,period,observed_at,quality,source_index",
            "sources": sources,
            "evidence": wire_items(items, {source: i for i, source in enumerate(sources)}),
        }
    )


def build(
    profile: Profile, input_limit: int, longest_prompt: str, horizon: Horizon | None = None
) -> tuple[EvidenceSnapshot, str | None]:
    available, sufficiency = pack(profile)
    metrics = {item.original_id: item for item in available if item.kind == "fundamental"}
    conflicts = set()
    for prefix in ("revenue", "eps", "net_income"):
        annual = metrics.get(f"{prefix}_annual_growth")
        quarterly = metrics.get(f"{prefix}_quarterly_yoy")
        if annual and quarterly and annual.value * quarterly.value < 0:
            conflicts.update((annual.id, quarterly.id))
    available = [
        item.model_copy(
            update={
                "label": f"{item.label} [{CONFLICT}]",
                "limitations": (*item.limitations, CONFLICT),
            }
        )
        if item.id in conflicts
        else item
        for item in available
    ]
    required = tuple(
        item
        for item in available
        if item.kind in {"news", "impact", "metadata"} or item.id in conflicts
    )
    optional = sorted(
        (item for item in available if item not in required),
        key=lambda item: (
            PRIORITY.index(item.original_id) if item.original_id in PRIORITY else len(PRIORITY),
            item.id,
        ),
    )
    as_of = profile.as_of.astimezone(IST)

    def content(items):
        return wire("0" * 64, profile.name, profile.security_id, as_of, sufficiency.scopes, items)

    def estimate(items):
        return estimate_input_tokens(longest_prompt, SCHEMA_TEXT, content(items))

    selected = required
    blocked = estimate(required) > input_limit
    if not blocked:
        for item in optional:
            if estimate((*selected, item)) <= input_limit:
                selected = (*selected, item)
        if sufficiency.status in {"sufficient", "partial"} and not any(
            item.kind in {"fundamental", "technical", "risk"} for item in selected
        ):
            blocked = True
    selected_scopes = tuple(
        scope for scope in sufficiency.scopes if any(item.kind == scope for item in selected)
    )
    if selected_scopes != sufficiency.scopes:
        sufficiency = sufficiency.model_copy(
            update={
                "scopes": selected_scopes,
                "status": "partial" if sufficiency.status == "sufficient" else sufficiency.status,
                "limitations": (
                    *sufficiency.limitations,
                    "Input budget excluded evidence from some scopes.",
                ),
            }
        )
    truncation = (
        "required_evidence_exceeds_input_budget"
        if blocked
        else "lower_priority_metrics_omitted_shared_budget"
        if len(selected) < len(available)
        else None
    )
    data = {
        "horizon": horizon,
        "symbols": tuple(sorted({listing.trading_symbol.upper() for listing in profile.listings})),
        "security_id": profile.security_id,
        "name": profile.name,
        "as_of": as_of.isoformat(),
        "items": [row.model_dump(mode="json") for row in selected],
        "sufficiency": sufficiency.model_dump(mode="json"),
        "available_count": len(available),
        "included_count": len(selected),
        "omitted_count": len(available) - len(selected),
        "truncation": truncation,
        "estimated_input_tokens": estimate(selected),
    }
    hash_data = {key: value for key, value in data.items() if key != "estimated_input_tokens"}
    snapshot_hash = digest(canonical(hash_data))
    snapshot = EvidenceSnapshot(snapshot_id=snapshot_hash, content_hash=snapshot_hash, **data)
    body = wire(
        snapshot_hash, profile.name, profile.security_id, as_of, sufficiency.scopes, selected
    )
    return snapshot, None if blocked else body

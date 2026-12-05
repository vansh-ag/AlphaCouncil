"""Deterministic citation, numeric and claim-shape validation."""

import math
import re
import unicodedata

from backend.research.evidence import CONFLICT
from backend.schemas.research import (
    AgentAnalysis,
    ClaimCheck,
    EvidenceItem,
    EvidenceSnapshot,
    GroundingResult,
    ResearchClaim,
)

FORBIDDEN = re.compile(
    r"\b(?:price target|target price|expected return|return forecast|forecast return|"
    r"buy|sell|strong hold|hold recommendation|recommendation|guarantee(?:d)?|"
    r"accumulate shares|reduce exposure|overweight|underweight)\b|https?://|[₹$%]",
    re.IGNORECASE,
)
INJECTION = re.compile(
    r"ignore (?:all |the )?(?:previous|prior|system) instructions|system prompt|"
    r"reveal (?:the )?(?:key|secret|instructions)",
    re.IGNORECASE,
)
CONDITIONAL = re.compile(
    r"\b(?:may|could|if|would|depends|uncertain|limited|insufficient|appears|might|unable|"
    r"unsupported|weak|unavailable)\b",
    re.IGNORECASE,
)


def period(item: EvidenceItem) -> str | None:
    return "/".join(day.isoformat() for day in item.period) if item.period else None


def restricted(text: str) -> bool:
    normalized = unicodedata.normalize("NFKC", text)
    return bool(FORBIDDEN.search(normalized) or INJECTION.search(normalized))


def quality(item: EvidenceItem, snapshot: EvidenceSnapshot) -> bool:
    return (
        item.security_id == snapshot.security_id
        and item.as_of == snapshot.as_of
        and (item.observed_at is None or item.observed_at <= snapshot.as_of)
        and (item.period is None or item.period[1] <= snapshot.as_of.date())
    )


def validate(
    analysis: AgentAnalysis, snapshot: EvidenceSnapshot, role: str, horizon: str
) -> GroundingResult:
    index = {item.id: item for item in snapshot.items}
    issues = []
    if analysis.role != role or analysis.horizon != horizon:
        issues.append("role_or_horizon_mismatch")
    summary = unicodedata.normalize("NFKC", analysis.summary)
    if (
        restricted(summary)
        or any(char.isnumeric() for char in summary)
        or not CONDITIONAL.search(summary)
    ):
        issues.append("unsupported_summary")
    if any(
        key not in index or index[key].quality != "limitation"
        for key in analysis.missing_information
    ):
        issues.append("invalid_missing_information_reference")
    if analysis.status == "analysis":
        if analysis.conviction == "insufficient_evidence":
            issues.append("status_conviction_mismatch")
        for section in ("counterevidence", "invalidation"):
            if not any(claim.section == section for claim in analysis.claims):
                issues.append(f"missing_{section}")
        if snapshot.sufficiency.status == "partial" and not analysis.missing_information:
            issues.append("missing_scope_limitations")
        opposite = "NEGATIVE" if role == "bull" else "POSITIVE"
        counter_ids = {
            item.id
            for item in snapshot.items
            if item.kind == "impact" and item.label.split(" | ")[-1] in {opposite, "MIXED"}
        }
        cited_counter = {
            key
            for claim in analysis.claims
            if claim.section == "counterevidence"
            for key in claim.evidence_ids
        }
        if not counter_ids <= cited_counter:
            issues.append("opposing_impact_evidence_unaddressed")
        trend_ids = {item.id for item in snapshot.items if CONFLICT in item.limitations}
        if trend_ids and not trend_ids & cited_counter:
            issues.append("opposing_financial_trend_unaddressed")
    elif analysis.conviction != "insufficient_evidence" or analysis.claims:
        issues.append("invalid_abstention")

    checks, material_fact = check_claims(analysis.claims, snapshot)
    if analysis.status == "analysis" and not material_fact:
        issues.append("no_validated_material_fact")
    bad = {"unsupported", "contradicted"}
    return GroundingResult(
        accepted=not issues and not any(check.classification in bad for check in checks),
        checks=tuple(checks),
        issues=tuple(issues),
    )


def check_claims(claims: tuple[ResearchClaim, ...], snapshot: EvidenceSnapshot):
    index = {item.id: item for item in snapshot.items}
    checks = []
    material_fact = False
    for ordinal, claim in enumerate(claims):
        rows = [index.get(key) for key in claim.evidence_ids]
        classification, code = "unsupported", "unsupported_claim"
        if any(item is None for item in rows) or len(set(claim.evidence_ids)) != len(rows):
            code = "invalid_evidence_id"
        elif not all(quality(item, snapshot) for item in rows):
            code = "wrong_security_or_future_evidence"
        elif restricted(claim.text):
            code = "unsupported_recommendation_forecast_or_instruction"
        elif claim.kind != "fact":
            text = unicodedata.normalize("NFKC", claim.text)
            if (
                claim.value is None
                and claim.unit is None
                and claim.period is None
                and claim.operation is None
            ):
                if not any(char.isnumeric() for char in text) and CONDITIONAL.search(text):
                    classification, code = "semantic_review", "conditional_prose_requires_review"
        elif any(item.quality == "limitation" or item.value is None for item in rows):
            code = "unavailable_evidence"
        elif isinstance(rows[0].value, str):
            if (
                len(rows) == 1
                and claim.text == rows[0].value
                and all(
                    item is None
                    for item in (claim.value, claim.unit, claim.period, claim.operation)
                )
            ):
                classification = (
                    "partially_supported" if rows[0].quality == "reported" else "supported"
                )
                code = "verbatim_source_excerpt"
            else:
                classification, code = "contradicted", "source_excerpt_mismatch"
        elif claim.value is not None and all(isinstance(item.value, float) for item in rows):
            first = rows[0]
            number = first.value
            same_observation = (
                len(rows) == 1 and claim.operation is None and claim.text == first.label
            )
            difference = (
                len(rows) == 2
                and claim.operation == "difference"
                and rows[1].kind == first.kind
                and rows[1].unit == first.unit
                and first.period is not None
                and first.period == rows[1].period
                and claim.text == f"{first.label} minus {rows[1].label}"
            )
            if difference:
                number -= rows[1].value
            if not same_observation and not difference:
                code = "unsupported_numeric_operation_or_label"
            elif claim.unit != first.unit or claim.period != period(first):
                classification, code = "contradicted", "numeric_unit_or_period_mismatch"
            elif not math.isclose(claim.value, number, rel_tol=1e-6, abs_tol=1e-8):
                classification, code = "contradicted", "numeric_value_mismatch"
            else:
                classification, code = "supported", "numeric_value_validated"
                material_fact |= first.kind in {
                    "fundamental",
                    "technical",
                    "risk",
                    "quote",
                } and claim.section not in {
                    "counterevidence",
                    "invalidation",
                }
        checks.append(ClaimCheck(index=ordinal, classification=classification, code=code))
    return checks, material_fact

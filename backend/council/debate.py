"""Validate run-local references and preserve original claims through each round barrier."""

import unicodedata

from backend.research.evidence import CONFLICT
from backend.research.grounding import CONDITIONAL, check_claims, quality, restricted
from backend.schemas.council import (
    Decision,
    Examination,
    Finding,
    Reply,
    TrackedClaim,
    Transcript,
    Verdict,
)
from backend.schemas.research import AgentAnalysis, EvidenceSnapshot, Horizon, Role


class Withhold(ValueError):
    """Safe public reason for withholding a council decision."""


def identifier(role: str, kind: str, number: int) -> str:
    return f"{role.upper()}-{kind}-{number:03d}"


def require(condition: object, reason: str | None) -> None:
    if not condition:
        raise Withhold(reason)


def prose(*values: str) -> None:
    for value in values:
        text = unicodedata.normalize("NFKC", value)
        require(
            not restricted(text)
            and not any(c.isnumeric() for c in text)
            and CONDITIONAL.search(text),
            "unsupported_or_unsafe_prose",
        )


def citations(ids: tuple[str, ...], snapshot: EvidenceSnapshot, *, missing: bool = False) -> None:
    index = {item.id: item for item in snapshot.items}
    require(len(ids) == len(set(ids)), "duplicate_citation")
    for key in ids:
        row = index.get(key)
        require(row and quality(row, snapshot), "invalid_evidence_reference")
        if missing:
            require(row.quality == "limitation", "invalid_missing_data_reference")


def opening_claims(opening: AgentAnalysis, snapshot: EvidenceSnapshot) -> tuple[TrackedClaim, ...]:
    checks, _ = check_claims(opening.claims, snapshot)
    return tuple(
        TrackedClaim(
            id=identifier(opening.role, "CLAIM", i + 1),
            role=opening.role,
            status="ACTIVE",
            claim=claim,
            grounding=checks[i].classification,
        )
        for i, claim in enumerate(opening.claims)
    )


def validate_examination(
    role: Role, result: Examination, prior: Transcript, snapshot: EvidenceSnapshot, limit: int
) -> None:
    opponents = {c.id for c in prior.claims if c.role != role and c.status == "ACTIVE"}
    require(len(result.challenges) <= limit, "challenge_limit_exceeded")
    acknowledged = set(result.acknowledged_claim_ids)
    require(
        acknowledged <= opponents and len(acknowledged) == len(result.acknowledged_claim_ids),
        "invalid_acknowledgement",
    )
    targets = set(acknowledged)
    for i, c in enumerate(result.challenges, 1):
        require(c.id == identifier(role, "CHALLENGE", i), "invalid_challenge_id")
        require(c.target_claim_id in opponents - targets, "invalid_challenge_target")
        targets.add(c.target_claim_id)
        citations(c.evidence_ids, snapshot)
        if c.category not in {"missing_evidence", "unsupported_claim", "unjustified_assumption"}:
            require(c.evidence_ids, "challenge_requires_evidence")
        if c.category == "contradictory_evidence":
            require(
                any(i.id in c.evidence_ids and i.quality != "limitation" for i in snapshot.items),
                "contradiction_requires_observation",
            )
        prose(c.explanation, c.requested_clarification)
    require(targets, "empty_examination")


def challenged(claims, examinations):
    targets = {c.target_claim_id for exam in examinations.values() for c in exam.challenges}
    return tuple(
        c.model_copy(update={"status": "CHALLENGED"}) if c.id in targets else c for c in claims
    )


def validate_reply(role: Role, result: Reply, prior: Transcript, snapshot: EvidenceSnapshot):
    directed = {
        c.id: c
        for other, exam in prior.examinations.items()
        if other != role
        for c in exam.challenges
    }
    claims = {c.id: c for c in prior.claims}
    changes = {}
    revisions = []
    for i, r in enumerate(result.rebuttals, 1):
        require(r.id == identifier(role, "REBUTTAL", i), "invalid_rebuttal_id")
        c = directed.pop(r.target_challenge_id, None)
        require(c and c.target_claim_id == r.target_claim_id, "invalid_rebuttal_target")
        original = claims[c.target_claim_id]
        require(
            original.role == role and original.status == "CHALLENGED", "inactive_rebuttal_target"
        )
        citations(r.evidence_ids, snapshot)
        prose(r.explanation, r.remaining_uncertainty, r.thesis_impact)
        if r.disposition in {"DEFEND", "REVISE"}:
            require(r.evidence_ids, "rebuttal_requires_evidence")
        require((r.revised_claim is not None) == (r.disposition == "REVISE"), "invalid_revision")
        if r.revised_claim:
            revision = r.revised_claim
            checks, _ = check_claims((revision,), snapshot)
            require(
                checks[0].classification not in {"unsupported", "contradicted"}
                and set(revision.evidence_ids) <= set(r.evidence_ids)
                and revision.section == original.claim.section,
                "ungrounded_revision",
            )
            revisions.append(
                TrackedClaim(
                    id=identifier(role, "REVISION", i),
                    role=role,
                    claim=revision,
                    status="REVISED",
                    supersedes=original.id,
                    grounding=checks[0].classification,
                )
            )
        changes[original.id] = {
            "DEFEND": "ACTIVE",
            "REVISE": "WITHDRAWN",
            "CONCEDE": "CONCEDED",
            "ABSTAIN": "UNRESOLVED",
        }[r.disposition]
    require(not directed, "unanswered_challenge")
    return changes, revisions


def eligibility(snapshot: EvidenceSnapshot, horizon: Horizon) -> str | None:
    s = snapshot.sufficiency
    rows = [
        i
        for i in snapshot.items
        if quality(i, snapshot) and i.quality == "verified" and i.value is not None
    ]
    if s.status in {"invalid_or_stale", "insufficient"}:
        return s.status
    if (
        not s.current_quote_verified
        or not s.verified_quote_at
        or s.verified_quote_at > snapshot.as_of
    ):
        return "verified_current_quote_required"
    if not s.strict_risk_verified or not any(i.kind == "risk" for i in rows):
        return "verified_adjusted_risk_required"
    max_age = {"short_term": 180, "medium_term": 365, "long_term": 550}[horizon]
    fundamentals = [
        i
        for i in rows
        if i.kind == "fundamental"
        and i.period
        and (snapshot.as_of.date() - i.period[1]).days <= max_age
    ]
    if not any(i.original_id not in {"pe", "pb", "market_cap"} for i in fundamentals):
        return "verified_fundamentals_required"
    if horizon != "long_term" and not any(i.kind == "technical" for i in rows):
        return "recent_verified_technicals_required"
    if horizon != "short_term" and not any(
        i.original_id in {"pe", "pb", "market_cap"} for i in fundamentals
    ):
        return "verified_valuation_required"
    return None


def validate_decision(
    d: Decision, transcript: Transcript, snapshot: EvidenceSnapshot, horizon: Horizon
) -> Verdict:
    require(
        d.horizon == horizon and d.evidence_sufficiency == snapshot.sufficiency.status,
        "decision_scope_mismatch",
    )
    claims = {c.id: c for c in transcript.claims if c.status in {"ACTIVE", "REVISED"}}
    prose(
        d.executive_summary,
        d.rationale,
        *d.principal_risks,
        *d.assumptions,
        *d.invalidation_conditions,
    )
    citations(d.supporting_evidence_ids, snapshot)
    citations(d.contradictory_evidence_ids, snapshot)
    citations(d.missing_data, snapshot, missing=True)
    ids = set(
        d.strongest_bullish_claim_ids
        + d.strongest_bearish_claim_ids
        + d.financial_observation_claim_ids
    )
    require(ids <= claims.keys(), "decision_uses_inactive_or_unknown_claim")
    for role, keys in (
        ("bull", d.strongest_bullish_claim_ids),
        ("bear", d.strongest_bearish_claim_ids),
    ):
        require(all(claims[k].role == role for k in keys), "wrong_decision_claim_owner")
    unresolved = {
        c.id
        for e in transcript.examinations.values()
        for c in e.challenges
        if any(
            t.id == c.target_claim_id and t.status in {"CHALLENGED", "UNRESOLVED"}
            for t in transcript.claims
        )
    }
    require(set(d.unresolved_challenge_ids) == unresolved, "unresolved_disagreements_mismatch")
    directional = d.signal != "INSUFFICIENT_EVIDENCE"
    require(
        directional == (d.conviction != "insufficient_evidence"), "decision_conviction_mismatch"
    )
    rows = {i.id: i for i in snapshot.items}
    for k in d.financial_observation_claim_ids:
        claim = claims[k]
        require(
            claim.grounding == "supported"
            and claim.claim.kind == "fact"
            and all(
                rows[e].kind in {"fundamental", "technical", "risk", "quote"}
                for e in claim.claim.evidence_ids
            ),
            "unsupported_financial_observation",
        )
    if directional:
        reason = eligibility(snapshot, horizon)
        require(not reason, reason)
        require(
            d.strongest_bullish_claim_ids
            and d.strongest_bearish_claim_ids
            and d.financial_observation_claim_ids
            and d.supporting_evidence_ids
            and d.contradictory_evidence_ids
            and d.principal_risks
            and d.invalidation_conditions,
            "decision_lacks_material_support_or_counterevidence",
        )
        observed = {
            e for k in d.financial_observation_claim_ids for e in claims[k].claim.evidence_ids
        }
        require(observed.intersection(d.supporting_evidence_ids), "news_only_or_unlinked_decision")
        bull = {e for k in d.strongest_bullish_claim_ids for e in claims[k].claim.evidence_ids}
        bear = {e for k in d.strongest_bearish_claim_ids for e in claims[k].claim.evidence_ids}
        support, opposition = (bear, bull) if d.signal == "SELL" else (bull, bear)
        if d.signal == "HOLD":
            support = opposition = bull | bear
        require(
            support.intersection(d.supporting_evidence_ids)
            and opposition.intersection(d.contradictory_evidence_ids),
            "unlinked_directional_evidence",
        )
        require(
            any(rows[e].quality != "limitation" for e in d.contradictory_evidence_ids),
            "missing_material_counterevidence",
        )
        opposing = {"BUY": {"NEGATIVE", "MIXED"}, "SELL": {"POSITIVE", "MIXED"}, "HOLD": {"MIXED"}}[
            d.signal
        ]
        required = {
            i.id
            for i in rows.values()
            if i.kind == "impact" and i.label.split(" | ")[-1] in opposing
        }
        trends = {i.id for i in rows.values() if CONFLICT in i.limitations}
        contrary = set(d.contradictory_evidence_ids)
        require(
            required <= contrary and (not trends or trends & contrary),
            "material_contradiction_unaddressed",
        )
        require(
            not any(
                c.id in unresolved and c.materiality == "high"
                for exam in transcript.examinations.values()
                for c in exam.challenges
            ),
            "unresolved_material_disagreement",
        )
    findings = tuple(
        Finding(id=f"JUDGE-FINDING-{i:03d}", claim_id=k, evidence_ids=claims[k].claim.evidence_ids)
        for i, k in enumerate(sorted(ids), 1)
    )
    return Verdict(**d.model_dump(), findings=findings)

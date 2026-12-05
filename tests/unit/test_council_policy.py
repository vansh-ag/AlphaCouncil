"""Deterministic horizon, challenge and final decision gates over a synthetic snapshot."""

from datetime import timedelta
from pathlib import Path

import pytest

from backend.council.debate import Withhold, eligibility, validate_decision, validate_reply
from backend.research.evidence import build
from backend.schemas.analytics import Profile
from backend.schemas.council import Decision, Examination, Reply, TrackedClaim, Transcript
from backend.schemas.research import ResearchClaim

FIXTURE = Path(__file__).parents[1] / "fixtures" / "llm" / "profile.json"


def fixture_snapshot():
    snapshot, _ = build(Profile.model_validate_json(FIXTURE.read_bytes()), 8000, "opening")
    base = next(i for i in snapshot.items if i.kind == "fundamental")
    metrics = tuple(
        base.model_copy(update={"id": identifier, "original_id": key, "kind": kind})
        for identifier, key, kind in (
            ("RISK-001", "annualized_volatility", "risk"),
            ("TECH-001", "rsi_14", "technical"),
            ("FUND-002", "pe", "fundamental"),
        )
    )
    suff = snapshot.sufficiency.model_copy(
        update={
            "strict_risk_verified": True,
            "current_quote_verified": True,
            "verified_quote_at": snapshot.as_of,
        }
    )
    return snapshot.model_copy(update={"items": (*snapshot.items, *metrics), "sufficiency": suff})


def test_horizon_gates_and_stale_reporting_periods():
    snap = fixture_snapshot()
    assert all(eligibility(snap, h) is None for h in ("short_term", "medium_term", "long_term"))
    for kind, short_ok, long_ok in [
        ("technical", False, True),
        ("fundamental", False, False),
        ("risk", False, False),
    ]:
        reduced = snap.model_copy(update={"items": tuple(i for i in snap.items if i.kind != kind)})
        assert (eligibility(reduced, "short_term") is None) == short_ok
        assert (eligibility(reduced, "long_term") is None) == long_ok
    day = snap.as_of.date() - timedelta(days=400)
    stale = snap.model_copy(
        update={
            "items": tuple(
                i.model_copy(update={"period": (day, day)}) if i.kind == "fundamental" else i
                for i in snap.items
            )
        }
    )
    assert eligibility(stale, "medium_term") == "verified_fundamentals_required"
    assert eligibility(stale, "long_term") is None


def test_defend_abstain_and_contradiction_require_correct_claim_and_evidence():
    snap = fixture_snapshot()
    c = ResearchClaim(
        section="support",
        kind="interpretation",
        text="The thesis may weaken.",
        evidence_ids=("FUND-001",),
        value=None,
        unit=None,
        period=None,
        operation=None,
    )
    target = TrackedClaim(
        id="BULL-CLAIM-001", role="bull", claim=c, status="CHALLENGED", grounding="semantic_review"
    )
    challenge = dict(
        id="BEAR-CHALLENGE-001",
        target_claim_id=target.id,
        category="contradictory_evidence",
        explanation="Volatility could matter.",
        requested_clarification="Could risk affect the thesis?",
        evidence_ids=["RISK-001"],
        materiality="high",
    )
    exam = Examination(context_id="0" * 64, challenges=[challenge], acknowledged_claim_ids=[])
    prior = Transcript(claims=(target,), examinations={"bear": exam})
    answer = dict(
        id="BULL-REBUTTAL-001",
        target_challenge_id=challenge["id"],
        target_claim_id=target.id,
        explanation="Earnings could persist.",
        evidence_ids=["FUND-001"],
        revised_claim=None,
        remaining_uncertainty="Exposure may vary.",
        thesis_impact="Risk could weaken the case.",
    )
    for disposition, expected in [("DEFEND", "ACTIVE"), ("ABSTAIN", "UNRESOLVED")]:
        reply = Reply(context_id="1" * 64, rebuttals=[{**answer, "disposition": disposition}])
        changes, revisions = validate_reply("bull", reply, prior, snap)
        assert changes == {target.id: expected} and not revisions and target.status == "CHALLENGED"


@pytest.mark.parametrize(
    ("flag", "reason"),
    [
        ("current_quote_verified", "verified_current_quote_required"),
        ("strict_risk_verified", "verified_adjusted_risk_required"),
    ],
)
def test_judge_cannot_substitute_hold_or_override_rating(flag, reason):
    snap = fixture_snapshot()
    snap = snap.model_copy(
        update={"sufficiency": snap.sufficiency.model_copy(update={flag: False})}
    )
    d = Decision(
        context_id="1" * 64,
        signal="HOLD",
        horizon="medium_term",
        executive_summary="Risk could persist.",
        rationale="The thesis may weaken.",
        strongest_bullish_claim_ids=[],
        strongest_bearish_claim_ids=[],
        supporting_evidence_ids=[],
        contradictory_evidence_ids=[],
        unresolved_challenge_ids=[],
        financial_observation_claim_ids=[],
        principal_risks=[],
        missing_data=[],
        assumptions=[],
        invalidation_conditions=[],
        conviction="low",
        evidence_sufficiency=snap.sufficiency.status,
    )
    with pytest.raises(Withhold, match=reason):
        validate_decision(d, Transcript(), snap, "medium_term")

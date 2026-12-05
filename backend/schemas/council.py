"""Bounded council inputs, structured provider outputs and retained audit records."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator

from backend.market_data.base import InstrumentKey
from backend.schemas.llm import CostEstimate, Frozen, LLMProvider, LLMResponse, TokenUsage
from backend.schemas.research import (
    AgentAnalysis,
    EvidenceID,
    EvidenceSnapshot,
    EvidenceSufficiency,
    Horizon,
    ResearchClaim,
    ResearchRequest,
    Role,
    Text,
)

Signal = Literal["BUY", "SELL", "HOLD", "INSUFFICIENT_EVIDENCE"]
Status = Literal[
    "ACTIVE", "CHALLENGED", "REVISED", "CONCEDED", "WITHDRAWN", "INVALID", "UNRESOLVED"
]
Stage = Literal[
    "CREATED",
    "VALIDATING_EVIDENCE",
    "OPENING_ANALYSES",
    "VALIDATING_OPENINGS",
    "CROSS_EXAMINATION",
    "VALIDATING_CHALLENGES",
    "REBUTTAL",
    "VALIDATING_REBUTTALS",
    "JUDGE_EVALUATION",
    "VALIDATING_DECISION",
    "COMPLETED",
    "PARTIAL",
    "ABSTAINED",
    "FAILED",
    "CANCELLED",
]
Refs = Annotated[tuple[EvidenceID, ...], Field(max_length=12)]
Identifier = Annotated[str, Field(min_length=1, max_length=32)]
IDs = Annotated[tuple[Identifier, ...], Field(max_length=16)]
Notes = Annotated[tuple[Text, ...], Field(max_length=5)]
Rounds = Annotated[int, Field(strict=True, ge=0, le=2)]


class CouncilRequest(Frozen):
    instrument_key: InstrumentKey
    provider: LLMProvider | None = None
    model: Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[a-z0-9.-]+$")] | None = (
        None
    )
    horizon: Horizon = "medium_term"
    debate_rounds: Rounds | None = None
    as_of: AwareDatetime | None = None
    news_run_id: UUID | None = None
    impact_run_id: UUID | None = None
    research_run_id: UUID | None = None
    force_refresh: Annotated[bool, Field(strict=True)] = False

    @field_validator("as_of", mode="before")
    @classmethod
    def explicit_timestamp(cls, value):
        return ResearchRequest.explicit_timestamp(value)

    def research_request(self) -> ResearchRequest:
        return ResearchRequest(
            **self.model_dump(exclude={"horizon", "debate_rounds", "research_run_id"}),
            research_horizon=self.horizon,
        )


class Challenge(Frozen):
    id: Identifier
    target_claim_id: Identifier
    category: Literal[
        "unsupported_claim",
        "incorrect_numerical_interpretation",
        "missing_evidence",
        "contradictory_evidence",
        "incorrect_financial_reasoning",
        "weak_causal_relationship",
        "unjustified_assumption",
        "stale_information",
        "incorrect_reporting_period",
        "inappropriate_valuation_interpretation",
        "underestimated_risk",
        "overstated_catalyst",
        "horizon_mismatch",
    ]
    explanation: Text
    evidence_ids: Refs
    materiality: Literal["moderate", "high"]
    requested_clarification: Text


class BoundResponse(Frozen):
    context_id: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class Examination(BoundResponse):
    challenges: Annotated[tuple[Challenge, ...], Field(max_length=3)]
    acknowledged_claim_ids: IDs


class Rebuttal(Frozen):
    id: Identifier
    target_challenge_id: Identifier
    target_claim_id: Identifier
    disposition: Literal["DEFEND", "REVISE", "CONCEDE", "ABSTAIN"]
    explanation: Text
    evidence_ids: Refs
    revised_claim: ResearchClaim | None
    remaining_uncertainty: Text
    thesis_impact: Text


class Reply(BoundResponse):
    rebuttals: Annotated[tuple[Rebuttal, ...], Field(max_length=3)]


class TrackedClaim(Frozen):
    id: Identifier
    role: Role
    claim: ResearchClaim
    status: Status
    supersedes: Identifier | None = None
    grounding: str


class RejectedClaim(Frozen):
    id: Identifier
    status: Literal["INVALID"] = "INVALID"
    validation_code: str


class Transcript(Frozen):
    rejected_claims: tuple[RejectedClaim, ...] = ()
    openings: dict[Role, AgentAnalysis] = Field(default_factory=dict)
    claims: tuple[TrackedClaim, ...] = ()
    examinations: dict[Role, Examination] = Field(default_factory=dict)
    replies: dict[Role, Reply] = Field(default_factory=dict)


class Decision(BoundResponse):
    signal: Signal
    horizon: Horizon
    executive_summary: Text
    rationale: Text
    strongest_bullish_claim_ids: IDs
    strongest_bearish_claim_ids: IDs
    supporting_evidence_ids: Refs
    contradictory_evidence_ids: Refs
    unresolved_challenge_ids: IDs
    financial_observation_claim_ids: IDs
    principal_risks: Notes
    missing_data: Refs
    assumptions: Notes
    invalidation_conditions: Notes
    conviction: Literal["low", "moderate", "high", "insufficient_evidence"]
    evidence_sufficiency: Literal["sufficient", "partial", "insufficient", "invalid_or_stale"]


class Finding(Frozen):
    id: str
    claim_id: Identifier
    evidence_ids: Refs


class Verdict(Decision):
    findings: tuple[Finding, ...]
    disclaimer: str = "Research only. This signal is not an order or a calibrated prediction."


class Timing(Frozen):
    state: Stage
    started_at: datetime
    duration_ms: int


class Generation(Frozen):
    stage: Stage
    participant: Literal["bull", "bear", "judge"]
    prompt_hash: str
    response: LLMResponse


class CouncilRun(Frozen):
    evidence_snapshot: EvidenceSnapshot = Field(exclude=True, repr=False)
    run_id: UUID
    research_run_id: UUID | None
    instrument_key: InstrumentKey
    security_id: str
    provider: LLMProvider
    model: str | None
    as_of: AwareDatetime
    snapshot_id: str
    snapshot_hash: str
    horizon: Horizon
    requested_rounds: Rounds
    completed_rounds: Rounds
    state: Stage
    sufficiency: EvidenceSufficiency
    transcript: Transcript
    judge: Verdict | None
    final_signal: Signal
    validation: tuple[str, ...]
    generations: tuple[Generation, ...]
    usage: TokenUsage
    usage_by_stage: dict[Stage, TokenUsage]
    estimated_cost_usd_by_stage: dict[Stage, Decimal | None]
    cost: CostEstimate
    reserved_tokens: int
    timings: tuple[Timing, ...]
    warnings: tuple[str, ...]
    reason: str | None
    cache_status: Literal["new", "cached", "coalesced"] = "new"
    prompt_version: str

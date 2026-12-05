"""Reserve the complete workflow before dispatch, including the last Judge slot."""

from dataclasses import dataclass
from decimal import Decimal

from backend.config import Settings
from backend.council.debate import Withhold
from backend.council.prompts import SCHEMAS, context, instruction
from backend.llm.budget import Ledger
from backend.llm.registry import estimate_input_tokens, price_request
from backend.research.prompts import REPAIR, canonical
from backend.schemas.council import Transcript
from backend.schemas.llm import ModelCapabilities
from backend.schemas.research import EvidenceSnapshot, Horizon


@dataclass(frozen=True)
class Slot:
    input_limit: int
    output_limit: int


def input_limit(s: Settings) -> int:
    return s.llm_max_input_tokens_per_agent or 16000


def run_timeout(s: Settings) -> float:
    return min(s.council_run_timeout_seconds, s.llm_run_timeout_seconds or 300)


def limits(s: Settings) -> Ledger:
    return Ledger(
        min(s.council_max_total_tokens_per_run, s.llm_max_total_tokens_per_run or 100000),
        min(
            s.max_cost_per_run_usd,
            s.council_max_cost_per_run_usd,
            s.llm_max_cost_per_run_usd or Decimal(10),
        ),
        min(s.council_max_inference_attempts_per_run, s.llm_max_inference_attempts_per_run or 8),
    )


def workflow(rounds: int, reused: bool = False) -> list[tuple[str, int]]:
    steps = [] if reused else [("OPENING_ANALYSES", 2)]
    if rounds >= 1:
        steps.append(("CROSS_EXAMINATION", 2))
    if rounds == 2:
        steps.append(("REBUTTAL", 2))
    return [*steps, ("JUDGE_EVALUATION", 1)]


def base_slots(
    s: Settings,
    horizon: Horizon,
    steps: list[tuple[str, int]],
    body: str,
    snapshot: EvidenceSnapshot,
    prior: Transcript | None = None,
) -> dict[str, Slot]:
    outputs = {
        "OPENING_ANALYSES": s.council_max_opening_output_tokens,
        "CROSS_EXAMINATION": s.council_max_debate_output_tokens,
        "REBUTTAL": s.council_max_debate_output_tokens,
        "JUDGE_EVALUATION": s.council_max_judge_output_tokens,
    }
    base = {}
    for stage, n in steps:
        role = "judge" if n == 1 else "bull"
        system = instruction(stage, role, horizon, s.council_max_challenges_per_agent)
        if n == 2:
            system = max(
                (system, instruction(stage, "bear", horizon, s.council_max_challenges_per_agent)),
                key=len,
            )
        if s.council_enable_output_repair and s.llm_enable_output_repair:
            system += REPAIR
        minimum = context(stage, body, prior or Transcript(), snapshot, horizon, "0" * 64)
        size = estimate_input_tokens(system, canonical(SCHEMAS[stage]), minimum)
        out = min(outputs[stage], s.llm_max_output_tokens_per_agent)
        base[stage] = Slot(size, out)
    return base


def token_total(steps: list[tuple[str, int]], slots: dict[str, Slot]) -> int:
    return sum(n * (slots[k].input_limit + slots[k].output_limit) for k, n in steps)


def plan(
    s: Settings,
    caps: ModelCapabilities,
    horizon: Horizon,
    rounds: int,
    body: str,
    snapshot: EvidenceSnapshot,
    prior: Transcript | None = None,
) -> tuple[dict[str, Slot], int, Decimal, int]:
    ledger = limits(s)
    if not caps.structured_output or not caps.strict_budget_compatible or caps.pricing is None:
        raise Withhold("unsupported_structured_output_or_pricing")
    steps = workflow(rounds, prior is not None)
    attempts = sum(n for _, n in steps)
    if attempts > ledger.max_attempts:
        raise Withhold("workflow_exceeds_attempt_budget")
    base = base_slots(s, horizon, steps, body, snapshot, prior)
    if any(
        v.input_limit > min(input_limit(s), caps.input_limit - v.output_limit)
        or v.output_limit > caps.output_limit
        for v in base.values()
    ):
        raise Withhold("required_context_exceeds_input_budget")
    # Later stages carry more validated records. Give them a larger share of headroom.
    weights = {}
    prior_outputs = 2 if prior is not None else 0
    for stage, count in steps:
        weights[stage] = prior_outputs
        prior_outputs += count
    growth_slots = sum(n * weights[k] for k, n in steps)
    tokens = token_total(steps, base)
    cost = sum(
        n * price_request(caps.pricing, base[k].input_limit, base[k].output_limit) for k, n in steps
    )
    if tokens > ledger.max_tokens or cost > ledger.max_cost:
        raise Withhold("workflow_exceeds_token_or_cost_budget")
    extra = min(
        (ledger.max_tokens - tokens) // growth_slots,
        int((ledger.max_cost - cost) * Decimal(1_000_000) / caps.pricing.input_per_million)
        // growth_slots,
    )
    slots = {
        k: Slot(
            min(
                input_limit(s),
                caps.input_limit - v.output_limit,
                v.input_limit + extra * weights[k],
            ),
            v.output_limit,
        )
        for k, v in base.items()
    }
    tokens = token_total(steps, slots)
    cost = sum(
        n * price_request(caps.pricing, slots[k].input_limit, slots[k].output_limit)
        for k, n in steps
    )
    return slots, tokens, cost, attempts

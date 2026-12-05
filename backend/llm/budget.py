"""Process-local reservations made before any inference dispatch."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from backend.config import Settings
from backend.schemas.research import RunBudget


@dataclass
class Ledger:
    max_tokens: int
    max_cost: Decimal
    max_attempts: int
    tokens: int = 0
    cost: Decimal = Decimal(0)
    attempts: int = 0

    @classmethod
    def from_settings(cls, settings: Settings, requested: RunBudget | None):
        requested = requested or RunBudget()
        return cls(
            min(
                settings.llm_max_total_tokens_per_run or 12000,
                requested.max_total_tokens or 100_000,
            ),
            min(
                settings.llm_max_cost_per_run_usd or Decimal("0.05"),
                requested.max_cost_usd or Decimal(10),
            ),
            min(settings.llm_max_inference_attempts_per_run or 3, requested.max_attempts or 4),
        )


class Reservations:
    def __init__(self, daily_limit: Decimal | None):
        self.daily_limit = daily_limit
        self.day: date | None = None
        self.daily_reserved = Decimal(0)

    def reserve(
        self, run: Ledger, day: date, tokens: int, cost: Decimal, attempts: int = 1
    ) -> bool:
        # All requests run on one event loop. No suspension between checks and updates.
        if self.day != day:
            self.day, self.daily_reserved = day, Decimal(0)
        if (
            run.tokens + tokens > run.max_tokens
            or run.cost + cost > run.max_cost
            or run.attempts + attempts > run.max_attempts
            or self.daily_limit is not None
            and self.daily_reserved + cost > self.daily_limit
        ):
            return False
        run.tokens += tokens
        run.cost += cost
        run.attempts += attempts
        self.daily_reserved += cost
        return True

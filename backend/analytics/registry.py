"""Public formula registry and consistent metric serialization."""

import math
from datetime import date, datetime
from decimal import Decimal

from backend.schemas.analytics import Metric, MetricDefinition, Provenance, SectorType, Status

ALL: tuple[SectorType, ...] = ("industrial", "bank", "nbfc", "insurance", "unknown")
INDUSTRIAL: tuple[SectorType, ...] = ("industrial",)
RATIO = "decimal_ratio"
REGISTRY: dict[str, MetricDefinition] = {}


def define(
    key: str, name: str, unit: str, formula: str, sectors: tuple[SectorType, ...] = ALL
) -> str:
    REGISTRY[key] = MetricDefinition(
        id=key,
        name=name,
        unit=unit,
        formula_id=f"alphacouncil.{key}.v1",
        formula=formula,
        applicability=sectors,
    )
    return key


def metric(
    key: str,
    as_of: datetime,
    value: Decimal | float | None = None,
    *,
    period: tuple[date, date] | None = None,
    inputs: tuple[str, ...] = (),
    sources: tuple[Provenance, ...] = (),
    status: Status = "missing_input",
    warnings: tuple[str, ...] = (),
) -> Metric:
    definition = REGISTRY[key]
    numeric = float(value) if value is not None else None
    if numeric is not None and not math.isfinite(numeric):
        numeric, status = None, "invalid_denominator"
    return Metric(
        id=key,
        name=definition.name,
        unit=definition.unit,
        formula_id=definition.formula_id,
        status="available" if numeric is not None else status,
        value=numeric,
        period=period,
        as_of=as_of,
        inputs=inputs,
        provenance=tuple(dict.fromkeys(sources)),
        warnings=warnings,
    )

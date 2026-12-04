"""Evidence-weighted mapping scores and bounded security-level ranking."""

from collections import defaultdict
from collections.abc import Iterable

from backend.schemas.impact import (
    ConsolidatedStockCandidate,
    MappingScores,
    MappingWeights,
    PriorityWeights,
    SecurityImpact,
)


def strength(scores: MappingScores, weights: MappingWeights) -> float:
    return round(
        sum(value * getattr(weights, key) for key, value in scores.model_dump().items()), 4
    )


def priority(
    event: float, mapping: float, weights: PriorityWeights
) -> tuple[float, dict[str, float]]:
    parts = {
        "event_importance": round(event * weights.event_importance, 4),
        "mapping_strength": round(mapping * weights.mapping_strength, 4),
    }
    return round(sum(parts.values()), 4), parts


def mapping_order(item: SecurityImpact) -> tuple[float, float, str, str]:
    return (
        -item.research_priority,
        -item.mapping_strength,
        item.security.security_id,
        item.catalyst.catalyst_id,
    )


def shortlist(
    records: Iterable[SecurityImpact],
    per_event: int,
    per_sector: int | None = None,
) -> tuple[list[SecurityImpact], int]:
    ordered = sorted(records, key=mapping_order)
    chosen: set[str] = set()
    sector_pairs: set[tuple[str, str]] = set()
    sector_counts: dict[str, int] = defaultdict(int)
    retained = []
    for row in ordered:
        key = row.security.security_id
        sector = row.rule.sector_id if row.rule else ""
        if key not in chosen and len(chosen) >= per_event:
            continue
        if per_sector is not None and (key, sector) not in sector_pairs:
            if sector_counts[sector] >= per_sector:
                continue
            sector_pairs.add((key, sector))
            sector_counts[sector] += 1
        chosen.add(key)
        retained.append(row)
    return retained, len({row.security.security_id for row in ordered} - chosen)


def consolidate(rows: Iterable[SecurityImpact], version: str) -> list[ConsolidatedStockCandidate]:
    groups: dict[str, dict[tuple[str, str], SecurityImpact]] = defaultdict(dict)
    for item in rows:
        key = (item.catalyst.catalyst_id, item.rule.rule_id if item.rule else item.mapping_type)
        groups[item.security.security_id].setdefault(key, item)
    candidates = []
    for group in groups.values():
        ordered = sorted(group.values(), key=mapping_order)
        lead = ordered[0]
        direction_set = {row.direction for row in ordered}
        conflict = {"POSITIVE", "NEGATIVE"} <= direction_set
        if conflict or "MIXED" in direction_set:
            overall = "MIXED"
        elif "POSITIVE" in direction_set:
            overall = "POSITIVE"
        elif "NEGATIVE" in direction_set:
            overall = "NEGATIVE"
        else:
            overall = "UNCERTAIN"
        event_scores = {}
        for row in ordered:
            event_scores.setdefault(row.catalyst.evidence.event_id, row.research_priority)
        priorities = sorted(event_scores.values(), reverse=True)
        boost = min(5, max(0, priorities[1] - 50) * 0.1) if len(priorities) > 1 else 0
        candidates.append(
            ConsolidatedStockCandidate(
                security=lead.security,
                membership=lead.membership,
                classification=lead.classification,
                mapping_type="DIRECT"
                if any(item.mapping_type == "DIRECT" for item in ordered)
                else "INDIRECT",
                direction=overall,
                contradictory_impacts=conflict,
                mapping_strength=lead.mapping_strength,
                research_priority=round(min(100, priorities[0] + boost), 4),
                event_ids=tuple(sorted(event_scores)),
                impacts=tuple(ordered),
                rule_version=version,
                uncertainty=tuple(sorted({note for item in ordered for note in item.uncertainty})),
            )
        )
    return sorted(
        candidates,
        key=lambda item: (
            -item.research_priority,
            item.mapping_type != "DIRECT",
            -item.mapping_strength,
            item.security.security_id,
        ),
    )

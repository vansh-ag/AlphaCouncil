"""Map retained news evidence onto resolved securities and sector hypotheses."""

import asyncio
import math
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from backend.config import PROJECT_ROOT, Settings
from backend.impact_engine.catalysts import (
    ACTUAL,
    clauses,
    direct_direction,
    direct_subject,
    extract,
    topic_mentions,
)
from backend.impact_engine.entities import ALIASES, EntityResolver
from backend.impact_engine.identity import SecurityIndex, company_name
from backend.impact_engine.scoring import consolidate, priority, shortlist, strength
from backend.impact_engine.taxonomy import (
    INDUSTRIES,
    ISSUERS,
    RULES,
    SECTORS,
    classify_security,
    ruleset_version,
)
from backend.impact_engine.universe import Constituent, Snapshot, UniverseStore
from backend.market_data.base import IST, MarketDataError
from backend.market_data.cache import TTLCache
from backend.market_data.instruments import Catalog, InstrumentMaster
from backend.schemas.impact import (
    CompanyExposure,
    CompanyMention,
    FinancialCatalyst,
    ImpactMappingRun,
    ImpactRequest,
    MappingDiagnostics,
    MappingScores,
    Membership,
    RulesCatalog,
    SectorClassification,
    SectorExposure,
    SectorTaxonomy,
    Security,
    SecurityImpact,
    TransmissionRule,
    UniverseStatus,
)
from backend.schemas.news import Event, NewsRun

SELECTION = (
    "Per-event limits prioritize mapping strength and evidence specificity at a fixed event "
    "importance. Per-sector limits apply to indirect candidates. Consolidation orders by "
    "best event priority plus a bounded second-event contribution."
)
ERRORS = {
    "invalid_request": (422, "Invalid impact mapping request"),
    "impact_run_not_found": (404, "Impact run has expired or was not found"),
    "source_news_run_not_found": (404, "Source news run has expired or was not found"),
    "impact_run_in_progress": (429, "An impact mapping run is already in progress"),
}


class ImpactError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        self.status, self.message = ERRORS[code]
        super().__init__(self.message)


class ImpactEngine:
    def __init__(
        self,
        master: InstrumentMaster,
        settings: Settings,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        store: UniverseStore | None = None,
    ) -> None:
        self.master = master
        self.settings = settings
        self.repository = None
        self.clock = clock
        self.store = store or UniverseStore(
            PROJECT_ROOT / settings.impact_universe_cache_dir,
            settings.impact_universe_cache_ttl_seconds,
        )
        self.runs = TTLCache[UUID, ImpactMappingRun](16, settings.impact_run_cache_ttl_seconds)
        self.latest_id: UUID | None = None
        self._active = asyncio.Lock()
        self.sectors = (*SECTORS, *settings.impact_extra_sectors)
        self._sector_ids = {item.sector_id for item in self.sectors}
        self._parents = {item.sector_id: item.parent for item in self.sectors}
        base_ids = {item.sector_id for item in SECTORS}
        self.industry_map = {
            **INDUSTRIES,
            **{
                label.strip().casefold(): value
                for label, value in settings.impact_industry_mapping.items()
            },
        }
        self.issuers = {
            company_name(item.company_name): item
            for item in (*ISSUERS, *settings.impact_issuer_classifications)
        }
        self.rules = RULES if settings.impact_rules is None else settings.impact_rules
        if (
            len(self._sector_ids) != len(self.sectors)
            or any(
                item.parent is not None and item.parent not in base_ids
                for item in settings.impact_extra_sectors
            )
            or set(self.industry_map.values()) - self._sector_ids
            or any(
                item.classification.sector_id not in self._sector_ids
                for item in self.issuers.values()
            )
            or any(rule.sector_id not in self._sector_ids for rule in self.rules)
            or len({rule.rule_id for rule in self.rules}) != len(self.rules)
        ):
            raise ValueError("Invalid impact taxonomy or transmission rules")
        self.version = ruleset_version(self.rules)
        self._catalog_index: tuple[Catalog, SecurityIndex, EntityResolver] | None = None

    def get(self, run_id: UUID | None = None) -> ImpactMappingRun:
        key = run_id if run_id is not None else self.latest_id
        result = self.runs.get(key) if key is not None else None
        if result is None:
            raise ImpactError("impact_run_not_found")
        return result

    async def retained(self, run_id: UUID | None = None) -> ImpactMappingRun:
        if self.repository is not None:
            result = await self.repository.get(ImpactMappingRun, run_id)
            if result is not None:
                return result
        return self.get(run_id)

    def taxonomy(self) -> SectorTaxonomy:
        return SectorTaxonomy(
            sectors=self.sectors,
            industry_mapping=self.industry_map,
            issuer_classifications=tuple(self.issuers.values()),
        )

    def rule_catalog(self) -> RulesCatalog:
        return RulesCatalog(
            version=self.version,
            rules=self.rules,
            mapping_weights=self.settings.impact_mapping_weights,
            priority_weights=self.settings.impact_priority_weights,
            preferred_exchange=self.settings.impact_preferred_exchange,
        )

    def _index(self, catalog: Catalog) -> tuple[SecurityIndex, EntityResolver]:
        existing = self._catalog_index
        if existing is not None and existing[0].by_key is catalog.by_key:
            return existing[1], existing[2]
        index = SecurityIndex.from_catalog(catalog, self.settings.impact_preferred_exchange)
        override_keys = {company_name(alias.alias) for alias in self.settings.impact_aliases}
        aliases = tuple(
            alias for alias in ALIASES if company_name(alias.alias) not in override_keys
        )
        resolver = EntityResolver(index, (*aliases, *self.settings.impact_aliases))
        self._catalog_index = catalog, index, resolver
        return index, resolver

    def _sector(
        self,
        security: Security,
        matched: dict[str, Constituent],
        snapshot: Snapshot | None,
        on: date,
    ) -> SectorClassification | None:
        classification = classify_security(
            security,
            matched.get(security.security_id),
            snapshot.source_url if snapshot else "",
            snapshot.effective_date if snapshot else None,
            self.industry_map,
            {name: row.classification for name, row in self.issuers.items()},
            on,
        )
        if classification is None:
            return None
        return classification.model_copy(
            update={"parent_sector_id": self._parents[classification.sector_id]}
        )

    def rules_for(self, catalyst: FinancialCatalyst) -> tuple[TransmissionRule, ...]:
        if catalyst.status not in ACTUAL or catalyst.movement == "unchanged":
            return ()
        if (
            catalyst.kind in {"interest_rates", "infrastructure_spending"}
            and catalyst.scope != "india"
        ):
            return ()
        return tuple(
            rule
            for rule in self.rules
            if rule.catalyst == catalyst.kind and rule.movement == catalyst.movement
        )

    async def run(self, request: ImpactRequest, news: NewsRun) -> ImpactMappingRun:
        if request.news_run_id != news.run_id:
            raise ImpactError("source_news_run_not_found")
        if request.max_stocks and request.max_stocks > self.settings.impact_max_stocks_per_run:
            raise ImpactError("invalid_request")
        if self._active.locked():
            raise ImpactError("impact_run_in_progress")
        async with self._active:
            now = self.clock()
            snapshot, universe_status = await asyncio.to_thread(
                self.store.read, now, news.started_at
            )
            catalog = None
            warnings = []
            if news.events:
                try:
                    catalog = await self.master.get()
                except MarketDataError as error:
                    warnings.append(f"instrument_master_unavailable:{error.code}")
            if catalog and catalog.master.stale:
                warnings.append("instrument_master_stale")
            if universe_status.warning and news.events:
                warnings.append(universe_status.warning)
            if news.status != "complete":
                warnings.append(f"source_news_run_{news.status}")
            result = await asyncio.to_thread(
                self._map, request, news, now, snapshot, universe_status, catalog, warnings
            )
            if self.repository is not None:
                await self.repository.save(result)
            self.latest_id = result.run_id
            self.runs.put(result.run_id, result)
            return result

    def _map(
        self,
        request: ImpactRequest,
        news: NewsRun,
        now: datetime,
        snapshot: Snapshot | None,
        universe_status: UniverseStatus,
        catalog: Catalog | None,
        warnings: list[str],
    ) -> ImpactMappingRun:
        universe = request.universe or self.settings.impact_default_universe
        max_stocks = request.max_stocks or self.settings.impact_max_stocks_per_run
        index, resolver = (
            self._index(catalog)
            if catalog
            else (None, EntityResolver(SecurityIndex({}, {}, {}), ()))
        )
        matched = snapshot.match(index) if snapshot and index and not catalog.master.stale else {}
        listed = {row.isin for row in snapshot.members} if snapshot else set()
        report_day = news.started_at.astimezone(IST).date()
        classifications = {
            key: self._sector(index.securities[key], matched, snapshot, report_day)
            for key in matched
        }
        if (
            snapshot
            and catalog
            and not catalog.master.stale
            and len(matched) < len(snapshot.members)
        ):
            warnings.append("constituent_identity_mismatches")
        evidence = {item.article_id: item for item in news.evidence}
        exposures = sorted(
            (
                item
                for item in self.settings.impact_company_exposures
                if item.verification == "verified" and item.effective_date <= report_day
            ),
            key=lambda item: (-item.effective_date.toordinal(), item.security_id, str(item.source)),
        )
        available_exposure: dict[tuple[str, str], CompanyExposure] = {}
        for item in exposures:
            available_exposure.setdefault((item.security_id, item.exposure_type), item)

        mentions, topics, all_catalysts, hypotheses, impacts, qualified = [], [], [], [], [], []
        counts: Counter[str] = Counter()
        affected_sectors = set()
        unique_events: dict[str, Event] = {}
        event_articles = set()
        for event in news.events:
            signature = frozenset(event.article_ids)
            if event.event_id in unique_events or (signature and signature in event_articles):
                continue
            unique_events[event.event_id] = event
            event_articles.add(signature)
        for event in unique_events.values():
            direct, indirect, event_sectors = [], [], {}
            for article_id in dict.fromkeys(event.article_ids):
                article = evidence.get(article_id)
                if (
                    article is None
                    or article.validation_status != "eligible"
                    or article.published_at is None
                    or article.source_quality_tier > 3
                    or not news.window_start <= article.published_at <= news.started_at
                ):
                    counts["excluded_articles"] += 1
                    continue
                counts["eligible_articles"] += 1
                on = article.published_at.astimezone(IST).date()
                for clause in clauses(article):
                    findings = extract(event, article, clause)
                    all_catalysts.extend(item.catalyst for item in findings)
                    topics.extend(topic_mentions(event, article, clause))
                    hits = resolver.mentions(clause, event.event_id, article_id, on)
                    for hit in hits:
                        resolved = hit.mention.entity
                        relevant = (
                            [
                                item.catalyst
                                for item in findings
                                if direct_subject(hit, clause, item, hits)
                            ]
                            if resolved
                            else []
                        )
                        chosen_mention = hit.mention
                        if relevant:
                            chosen_mention = chosen_mention.model_copy(update={"role": "subject"})
                        elif chosen_mention.resolution == "resolved":
                            chosen_mention = chosen_mention.model_copy(
                                update={"role": "contextual"}
                            )
                        mentions.append(chosen_mention)
                        for catalyst in relevant:
                            if catalyst.status not in ACTUAL or resolved is None:
                                continue
                            security = resolved.security
                            key = security.security_id
                            if key not in classifications:
                                classifications[key] = self._sector(
                                    security, matched, snapshot, report_day
                                )
                            classification = classifications[key]
                            membership = (
                                "member"
                                if key in matched
                                else "non_member"
                                if (
                                    snapshot
                                    and catalog
                                    and not catalog.master.stale
                                    and security.identity_status == "valid_isin"
                                    and key not in listed
                                )
                                else "unknown"
                            )
                            direct.append(
                                self._record(
                                    security,
                                    membership,
                                    classification,
                                    event,
                                    catalyst,
                                    mention=chosen_mention,
                                )
                            )
                    for finding in findings:
                        catalyst = finding.catalyst
                        for rule in self.rules_for(catalyst):
                            affected_sectors.add(rule.sector_id)
                            event_sectors.setdefault(
                                (rule.rule_id, catalyst.status),
                                SectorExposure(
                                    sector_id=rule.sector_id,
                                    rule_id=rule.rule_id,
                                    rule_version=rule.version,
                                    catalyst=catalyst,
                                    direction=rule.direction,
                                    rationale=rule.rationale,
                                    uncertainty=rule.limitation,
                                ),
                            )
                            if universe != "nifty500" or index is None:
                                continue
                            for (key, exposure_type), exposure in available_exposure.items():
                                classification = classifications.get(key)
                                if (
                                    key in matched
                                    and classification
                                    and rule.sector_id
                                    in {
                                        classification.sector_id,
                                        self._parents[classification.sector_id],
                                    }
                                    and exposure_type == rule.exposure
                                    and exposure.effective_date <= on
                                ):
                                    indirect.append(
                                        self._record(
                                            index.securities[key],
                                            "member",
                                            classification,
                                            event,
                                            catalyst,
                                            rule=rule,
                                            exposure=exposure,
                                        )
                                    )
            counts["hypotheses"] += len(event_sectors)
            for candidates in (direct, indirect):
                clear = [
                    row
                    for row in candidates
                    if row.mapping_strength >= self.settings.impact_min_mapping_strength
                ]
                qualified.extend(clear)
                counts["below_threshold"] += len(candidates) - len(clear)
                is_direct = candidates is direct
                selected, omitted = shortlist(
                    clear,
                    self.settings.impact_max_direct_stocks_per_event
                    if is_direct
                    else self.settings.impact_max_indirect_stocks_per_event,
                    None if is_direct else self.settings.impact_max_stocks_per_sector,
                )
                counts["omit_direct" if is_direct else "omit_indirect"] += omitted
                counts["direct" if is_direct else "indirect"] += len(
                    {item.security.security_id for item in selected}
                )
                impacts.extend(selected)
                affected_sectors.update(
                    item.classification.sector_id for item in selected if item.classification
                )
                if is_direct:
                    for item in selected:
                        if item.classification:
                            sector = item.classification.sector_id
                            event_sectors.setdefault(
                                (sector, item.catalyst.kind, item.direction),
                                SectorExposure(
                                    sector_id=sector,
                                    mapping_type="DIRECT",
                                    catalyst=item.catalyst,
                                    direction=item.direction,
                                    rationale=item.rationale,
                                    uncertainty=(
                                        "Issuer-specific evidence. Sector-wide effects are unknown."
                                    ),
                                ),
                            )
            hypotheses.extend(event_sectors.values())

        admitted = {item.security.security_id for item in impacts}
        candidates = consolidate(
            (item for item in qualified if item.security.security_id in admitted), self.version
        )
        ranked = tuple(candidates[:max_stocks])
        if counts["omit_direct"] or counts["omit_indirect"] or len(ranked) < len(candidates):
            warnings.append("candidate_selection_truncated")
        status = (
            "unavailable"
            if news.status == "failed" or (news.events and catalog is None)
            else ("partial" if warnings else "complete")
        )
        diagnostics = MappingDiagnostics(
            input_events=len(news.events),
            duplicate_events=len(news.events) - len(unique_events),
            eligible_articles=counts["eligible_articles"],
            excluded_articles=counts["excluded_articles"],
            company_mentions=len(mentions),
            resolved_mentions=sum(item.resolution == "resolved" for item in mentions),
            ambiguous_mentions=sum(item.resolution == "ambiguous" for item in mentions),
            unresolved_mentions=sum(item.resolution == "unresolved" for item in mentions),
            contextual_mentions=sum(item.role == "contextual" for item in mentions),
            catalysts=len(all_catalysts),
            direct_mappings=counts["direct"],
            indirect_mappings=counts["indirect"],
            sector_hypotheses=counts["hypotheses"],
            affected_sectors=len(affected_sectors),
            unique_securities=len(candidates),
            ranked_candidates=len(ranked),
            universe_matched=len(matched)
            if snapshot and catalog and not catalog.master.stale
            else None,
            universe_classified=sum(classifications[key] is not None for key in matched)
            if snapshot and catalog and not catalog.master.stale
            else None,
            candidates_with_known_membership=sum(item.membership != "unknown" for item in ranked),
            candidates_classified=sum(item.classification is not None for item in ranked),
            below_threshold=counts["below_threshold"],
            omitted_direct=counts["omit_direct"],
            omitted_indirect=counts["omit_indirect"],
            omitted_consolidated=len(candidates) - len(ranked),
            selection_rationale=SELECTION,
        )
        return ImpactMappingRun(
            run_id=uuid4(),
            news_run_id=news.run_id,
            status=status,
            started_at=now,
            completed_at=max(now, self.clock()),
            universe=universe,
            universe_status=universe_status,
            instruments=catalog.master if catalog else None,
            rule_version=self.version,
            sectors=tuple(hypotheses),
            candidates=ranked,
            mentions=tuple(mentions),
            topic_mentions=tuple(topics),
            catalysts=tuple(all_catalysts),
            diagnostics=diagnostics,
            warnings=tuple(warnings),
        )

    def _record(
        self,
        security: Security,
        membership: Membership,
        classification: SectorClassification | None,
        event: Event,
        catalyst: FinancialCatalyst,
        *,
        mention: CompanyMention | None = None,
        rule: TransmissionRule | None = None,
        exposure: CompanyExposure | None = None,
    ) -> SecurityImpact:
        caution = [
            "Potential business exposure is a research hypothesis.",
        ]
        if catalyst.status == "announced":
            caution.append("Execution or realized benefits may differ from the announcement.")
        if security.identity_status != "valid_isin":
            caution.append("Listings could not be consolidated by a validated ISIN.")
        if mention is not None and mention.entity is not None:
            quality = mention.entity.quality
            exposure_score = 95 if catalyst.kind != "earnings" else 85
            resolution_basis = mention.entity.method.replace("_", " ")
            exposure_basis = "issuer relationship in the cited clause"
            direction = direct_direction(catalyst)
            rationale = (
                f"{mention.mention} is linked to the stated {catalyst.kind.replace('_', ' ')}."
            )
            if catalyst.kind == "earnings":
                caution.append(
                    "Reported earnings alone do not establish performance versus expectations."
                )
        else:
            assert rule is not None and exposure is not None
            quality, exposure_score = 78, 82
            resolution_basis = "matched constituent and sourced sector label"
            exposure_basis = "dated issuer exposure for the transmission rule"
            direction, rationale = rule.direction, rule.rationale
            caution.extend((rule.limitation, exposure.limitations))
        score = MappingScores(
            resolution=quality,
            evidence={1: 100, 2: 90, 3: 75}[catalyst.evidence.source_tier],
            exposure=exposure_score,
            certainty=100 if catalyst.status == "confirmed" else 72,
        )
        mapped = strength(score, self.settings.impact_mapping_weights)
        importance = (
            min(100, max(0, event.impact_score)) if math.isfinite(event.impact_score) else 0
        )
        rank, contributions = priority(importance, mapped, self.settings.impact_priority_weights)
        return SecurityImpact(
            security=security,
            membership=membership,
            classification=classification,
            mapping_type="DIRECT" if mention else "INDIRECT",
            direction=direction,
            catalyst=catalyst,
            mention=mention,
            rule=rule,
            company_exposure=exposure,
            scores=score,
            mapping_strength=mapped,
            event_impact_score=importance,
            research_priority=rank,
            rationale=rationale,
            uncertainty=tuple(caution),
            ranking_contributions=contributions,
            score_explanations=(
                f"Resolution: {resolution_basis}.",
                f"Evidence: cited clause from source tier {catalyst.evidence.source_tier}.",
                f"Exposure: {exposure_basis}.",
                f"Certainty: {catalyst.status} in the supporting article.",
            ),
        )

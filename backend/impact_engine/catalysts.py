"""Clause-local catalyst, status, scope and subject inference."""

import re
import unicodedata
from dataclasses import dataclass

from backend.impact_engine.entities import TaggedMention
from backend.impact_engine.identity import tokens
from backend.news_engine.base import stable_id
from backend.schemas.impact import (
    CatalystKind,
    Direction,
    EventStatus,
    FinancialCatalyst,
    ImpactEvidence,
    Movement,
    TopicMention,
)
from backend.schemas.news import Article, Event

PATTERNS: dict[CatalystKind, str] = {
    "interest_rates": (
        r"repo rates?|policy rates?|interest rates?|"
        r"rate (?:cut|hike|decision)|rbi\b.{0,30}\brates?"
    ),
    "inflation": r"\binflation\b|\bcpi\b|consumer prices",
    "inr": r"\brupee\b|\binr\b|usd\s*/\s*inr",
    "crude_oil": (
        r"\bcrude(?: oil)?\b|\bbrent\b|\bwti\b|\boil prices?\b|"
        r"\boil (?=rises|falls|jumps|drops|climbs|gains|eases|surges)"
    ),
    "commodities": r"\b(?:copper|steel|gold|coal|aluminium|aluminum|commodity) prices?",
    "profit_warning": (
        r"profit warnings?|revenue warnings?|cuts? (?:its )?(?:revenue|profit|earnings) guidance"
    ),
    "earnings": (
        r"\bearnings\b|quarterly results|\b(?:net )?profit\b|reports? (?:a )?(?:loss|revenue)"
    ),
    "order_win": (
        r"\b(?:wins?|won|secures?|bags?|lands?|receives?)\b.{0,45}\b(?:orders?|contracts?|tenders?)\b"
        r"|order wins?|awards?\b.{0,65}\b(?:orders?|contracts?|tenders?)\b"
    ),
    "contract_cancellation": (
        r"cancell?\w* (?:its |a |the )?(?:orders?|contracts?|tenders?)"
        r"|contract termination|terminates? (?:its |a |the )?contract"
    ),
    "merger_acquisition": (
        r"\b(?:merger|acquisition|acquires?|acquired|takeover)\b|buy(?:s|ing)? (?:a )?stake"
    ),
    "regulation": r"\b(?:fines?|penalty|penalties|sanctions?|circular|regulat\w+|adjudication)\b",
    "infrastructure_spending": (
        r"\b(?:infrastructure|highways?|railways?|construction)\b.{0,35}"
        r"\b(?:spending|outlay|investment|capex|budget)\b"
        r"|(?:spending|outlay|investment|capex|budget).{0,30}\b(?:infrastructure|highways?|railways?)\b"
    ),
    "government_spending": r"government spending|public spending|government capex|fiscal stimulus",
    "taxation_subsidies": r"\b(?:gst|tax|taxation|subsidy|subsidies|customs duty)\b",
    "trade_restrictions": (
        r"\b(?:tariffs?|export controls?)\b|(?:import|export) (?:ban|restrictions?)"
    ),
    "supply_disruption": (
        r"supply (?:chain )?(?:disruption|shortage)|disrupts? (?:shipping|supplies)"
    ),
    "us_technology_demand": (
        r"(?:\bus\b|u\.s\.|united states).{0,45}(?:technology|tech|it services)"
        r".{0,35}(?:demand|spending|budgets?)"
    ),
    "global_demand": r"(?:global|worldwide) demand|demand slowdown|weakening demand",
    "institutional_flows": (
        r"\b(?:fii|dii|fpi|foreign investors)\b.{0,40}"
        r"\b(?:flows?|buy|sell|investment|buying|selling|inflows?|outflows?)\b"
    ),
    "governance": (
        r"chief executive|\bceo\b|board resignations?|auditor (?:resigns?|resignation)"
        r"|fraud investigation|management change"
    ),
    "credit_rating": (
        r"credit ratings?|rating (?:upgrade|downgrade)|downgrades? (?:the |its )?rating"
    ),
    "product_approval": (
        r"\bapproval\b.{0,30}\b(?:drug|product|medicine)\b|\b(?:drug|product|fda)\b.{0,24}\bapprov\w+"
    ),
    "operational_disruption": (
        r"cancell?\w* (?:\d+ )?flights"
        r"|\b(?:outage|plant closure|production halt|shutdown|operational disruption)\b"
    ),
}
PATTERNS = {key: re.compile(value, re.I) for key, value in PATTERNS.items()}
MACRO = {
    "interest_rates",
    "inflation",
    "inr",
    "crude_oil",
    "commodities",
    "infrastructure_spending",
    "government_spending",
    "taxation_subsidies",
    "trade_restrictions",
    "supply_disruption",
    "us_technology_demand",
    "global_demand",
    "institutional_flows",
}
ACTUAL = {"confirmed", "announced"}
DIVIDE = re.compile(r";\s*|(?<=[.!?])\s+(?=[A-Z])|\s+\b(?:while|as|whereas|but)\b\s+", re.I)
ORGS = re.compile(
    r"\b(?:RBI|Reserve Bank of India|SEBI|Federal Reserve|OPEC|NSE|BSE|Finance Ministry)\b", re.I
)
SECTOR_TEXT = {
    "banking": r"banks?|banking",
    "nbfc": r"nbfcs?",
    "it": r"it services|technology sector",
    "healthcare": r"healthcare|pharma(?:ceuticals)?",
    "automobiles": r"automobiles?|automakers?",
    "aviation": r"aviation|airlines?",
    "upstream_energy": r"upstream (?:oil|energy)",
    "oil_gas": r"oil and gas",
    "refining": r"refiners?|refining",
    "metals_mining": r"mining|metal producers",
    "cement": r"cement",
    "infrastructure": r"infrastructure|construction",
    "capital_goods": r"capital goods",
    "power": r"power utilities",
    "renewables": r"renewable energy",
    "fmcg": r"fmcg",
    "consumer_discretionary": r"consumer durables|consumer discretionary",
    "real_estate": r"real estate|realty",
    "telecom": r"telecom",
    "chemicals": r"chemicals?",
    "paints": r"paints?",
    "textiles": r"textiles?",
    "logistics": r"logistics",
    "agriculture": r"agriculture|agri(?:culture)? businesses",
}
EVENT_STATUS: tuple[tuple[EventStatus, str], ...] = (
    ("denied", r"\b(?:denies|denied|refutes?|rules? out|will not|did not|has not|no plans? to)\b"),
    ("historical", r"\b(?:last year|years? ago|previously|in (?:19\d{2}|20(?:0\d|1\d|2[0-4])))\b"),
    ("rumor", r"\b(?:rumou?rs?|unconfirmed|reportedly|sources say|unverified|speculation)\b"),
    ("conditional", r"\b(?:if|may|might|could|subject to|provided that|would)\b"),
    ("forecast", r"\b(?:forecast\w*|projects?|predict\w*|outlook|preview)\b"),
    (
        "expectation",
        r"\b(?:expected|expects?|anticipated|anticipates?|likely|bets on|calls? for|"
        r"called for|urges?|weighs?|considers?)\b",
    ),
    ("announced", r"\b(?:announc\w*|propos\w*|plans?|intends?|unveil\w*|approved)\b"),
)
UP = (
    r"\b(?:hikes?|raises?|ris(?:e|es|ing)|rose|surges?|soars?|jumps?|increas\w*|strengthen\w*|"
    r"appreciat\w*|climbs?|boosts?|rall(?:y|ies)|higher|gains?)\b"
)
DOWN = (
    r"\b(?:cuts?|fell|falls?|drops?|hits? lows?|decreas\w*|depreciat\w*|declin\w*|weakens?|weak|"
    r"slows?|slowdown|lower|reduces?|eases?|dips?|cools?)\b"
)
UNCHANGED = r"\b(?:unchanged|steady|status quo|flat|holds? (?:its )?(?:repo rate|rates?))\b"
RESULT = (
    r"\b(?:report(?:s|ed)?|post(?:s|ed)?|rises?|rose|falls?|fell|"
    r"surges?|declin\w*|beats?|miss(?:es|ed)?|grew|climbs?)\b"
)
REGULATORY_ACTION = (
    r"\b(?:fines?|fined|impos\w+|orders?|ordered|issues?|issued|amends?|tightens?|penali[sz]\w+)\b"
)
RATE_ACTION = (
    r"\b(?:cuts|hikes|raises|reduces|lowers|increases|raised|reduced|lowered|increased|"
    r"delivers?|implemented?|keeps?|kept|leaves?|left|holds?|held|unchanged|steady)\b"
    r"|\b(?:rbi|fed|bank|committee)\s+(?:cut|hiked)\b"
)


@dataclass(frozen=True)
class ClauseCatalyst:
    catalyst: FinancialCatalyst
    start: int
    end: int


def clauses(article: Article) -> tuple[str, ...]:
    unique = {}
    for text in (article.title, article.excerpt or ""):
        for fragment in DIVIDE.split(unicodedata.normalize("NFKC", text)):
            value = fragment.strip(" ,")
            if value:
                unique.setdefault(tokens(value), value)
    return tuple(unique.values())


def evidence(event: Event, article: Article, clause: str) -> ImpactEvidence:
    assert article.published_at is not None
    urls = dict.fromkeys(
        url
        for url in (
            article.original_url,
            article.canonical_url,
            *(source.discovery_url for source in article.discoveries),
        )
        if url
    )
    return ImpactEvidence(
        event_id=event.event_id,
        article_ids=(article.article_id,),
        excerpt=clause,
        article_title=article.title,
        article_excerpt=article.excerpt,
        urls=tuple(urls),
        published_at=article.published_at,
        source_tier=article.source_quality_tier,
    )


def state(clause: str, kind: CatalystKind, movement: Movement) -> EventStatus:
    for status, pattern in EVENT_STATUS:
        if re.search(pattern, clause, re.I):
            return status
    if re.search(r"\bwill\b", clause, re.I):
        return "expectation"
    if kind == "interest_rates" and not re.search(RATE_ACTION, clause, re.I):
        return "unknown"
    if kind == "earnings":
        return "confirmed" if re.search(RESULT, clause, re.I) else "unknown"
    if kind == "regulation" and not re.search(REGULATORY_ACTION, clause, re.I):
        return "unknown"
    if kind not in MACRO or movement != "unspecified":
        return "confirmed"
    return "unknown"


def movement_for(clause: str, anchor: re.Match[str], kind: CatalystKind) -> Movement:
    if kind not in MACRO:
        return "unspecified"
    if re.search(UNCHANGED, clause, re.I):
        return "unchanged"
    candidates = []
    for movement, expression in (("increase", UP), ("decrease", DOWN)):
        for match in re.finditer(expression, clause, re.I):
            distance = max(anchor.start() - match.end(), match.start() - anchor.end(), 0)
            if distance <= 42:
                candidates.append((distance, movement))
    if not candidates:
        return "unspecified"
    distance = min(item[0] for item in candidates)
    moves = {move for gap, move in candidates if gap == distance}
    if len(moves) != 1:
        return "unspecified"
    move = moves.pop()
    if kind == "inr" and re.search(r"\bUSD\s*/\s*INR\b", clause, re.I):
        return "decrease" if move == "increase" else "increase"
    return "increase" if move == "increase" else "decrease"


def extract(event: Event, article: Article, clause: str) -> tuple[ClauseCatalyst, ...]:
    result = []
    for kind, pattern in PATTERNS.items():
        found = pattern.search(clause)
        if found is None:
            continue
        if kind == "earnings" and PATTERNS["profit_warning"].search(clause):
            continue
        move = movement_for(clause, found, kind)
        event_status = state(clause, kind, move)
        if event_status == "denied":
            move = "unspecified"
        scope = (
            "issuer"
            if kind not in MACRO
            else "india"
            if kind == "inr"
            or re.search(
                r"\b(?:India|Indian|RBI|repo rate|Reserve Bank of India|Union Budget)\b",
                clause,
                re.I,
            )
            else "global"
            if kind in {"crude_oil", "us_technology_demand", "global_demand"}
            or re.search(r"\b(?:Fed|Federal Reserve|global|OPEC)\b", clause, re.I)
            else "unknown"
        )
        result.append(
            ClauseCatalyst(
                FinancialCatalyst(
                    catalyst_id=stable_id(event.event_id, article.article_id, clause, kind),
                    kind=kind,
                    movement=move,
                    status=event_status,
                    scope=scope,
                    cue=found.group(),
                    evidence=evidence(event, article, clause),
                ),
                found.start(),
                found.end(),
            )
        )
    return tuple(result)


def topic_mentions(event: Event, article: Article, clause: str) -> tuple[TopicMention, ...]:
    topics = [
        TopicMention(
            event_id=event.event_id,
            article_id=article.article_id,
            evidence=clause,
            kind="organization",
            value=match.group(),
        )
        for match in ORGS.finditer(clause)
    ]
    topics.extend(
        TopicMention(
            event_id=event.event_id,
            article_id=article.article_id,
            evidence=clause,
            kind="sector",
            value=sector,
        )
        for sector, pattern in SECTOR_TEXT.items()
        if re.search(rf"\b(?:{pattern})\b", clause, re.I)
    )
    return tuple(topics)


def direct_subject(
    target: TaggedMention,
    clause: str,
    found: ClauseCatalyst,
    mentions: list[TaggedMention],
) -> bool:
    if target.mention.role == "contextual" or found.catalyst.kind in MACRO:
        return False
    prefix = clause[: target.start]
    if re.search(
        r"\b(?:about|versus|compared (?:to|with)|rival|competitor|peer|including)\s*$", prefix, re.I
    ):
        return False
    if target.end <= found.start:
        between = clause[target.end : found.start]
        prior = [
            mention
            for mention in mentions
            if mention.end <= target.start and mention.mention.entity
        ]
        if prior and not re.fullmatch(
            r"\s*(?:,|and|&)\s*", clause[prior[-1].end : target.start], re.I
        ):
            return False
        return len(tokens(between)) <= 9 and not re.search(
            r"\b(?:shares?|stock) (?:rise|fall|gain|drop|jump)|\bafter\b", between, re.I
        )
    if target.start >= found.start:
        before = prefix[-100:]
        return bool(
            re.search(
                r"(?:\bfines? |\bpenalty on |\borders? against |\bacquires? |\bbuys? stake in |"
                r"\bmerger with |\bcontract with |\bawards? .{0,72}\bto |\bdisruption at )$",
                before,
                re.I,
            )
        )
    return False


def direct_direction(catalyst: FinancialCatalyst) -> Direction:
    if catalyst.status not in ACTUAL:
        return "UNCERTAIN"
    if catalyst.kind in {"order_win", "product_approval"}:
        return "POSITIVE"
    if catalyst.kind in {"contract_cancellation", "profit_warning", "operational_disruption"}:
        return "NEGATIVE"
    if catalyst.kind == "regulation" and re.search(
        r"\b(?:fine|fines|penalty|penalties)\b", catalyst.cue, re.I
    ):
        return "NEGATIVE"
    if catalyst.kind == "merger_acquisition":
        return "MIXED"
    return "UNCERTAIN"

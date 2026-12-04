"""Sector taxonomy, classification evidence and economic transmission rules."""

import hashlib
from datetime import date

from backend.impact_engine.identity import company_name
from backend.impact_engine.universe import Constituent
from backend.schemas.impact import (
    CatalystKind,
    Direction,
    ExposureKind,
    IssuerClassification,
    Movement,
    Sector,
    SectorClassification,
    Security,
    TransmissionRule,
)

SECTORS = tuple(
    Sector(sector_id=key, name=name, parent=parent)
    for key, name, parent in (
        ("financial_services", "Financial services", None),
        ("banking", "Banking", "financial_services"),
        ("nbfc", "Non-bank financial companies", "financial_services"),
        ("insurance", "Insurance", "financial_services"),
        ("it", "Information technology", None),
        ("healthcare", "Pharmaceuticals and healthcare", None),
        ("pharmaceuticals", "Pharmaceuticals", "healthcare"),
        ("automobiles", "Automobiles and auto components", None),
        ("auto_components", "Auto components", "automobiles"),
        ("oil_gas", "Oil and gas", None),
        ("upstream_energy", "Upstream energy", "oil_gas"),
        ("refining", "Refining and fuel marketing", "oil_gas"),
        ("aviation", "Aviation", None),
        ("metals_mining", "Metals and mining", None),
        ("cement", "Cement", None),
        ("infrastructure", "Infrastructure and construction", None),
        ("capital_goods", "Capital goods", None),
        ("power", "Power and utilities", None),
        ("renewables", "Renewable energy", "power"),
        ("fmcg", "Fast-moving consumer goods", None),
        ("consumer_discretionary", "Consumer discretionary", None),
        ("real_estate", "Real estate", None),
        ("telecom", "Telecommunications", None),
        ("chemicals", "Chemicals", None),
        ("paints", "Paints", "chemicals"),
        ("textiles", "Textiles", None),
        ("logistics", "Logistics", None),
        ("agriculture", "Agriculture-related businesses", None),
    )
)

INDUSTRIES = {
    "financial services": "financial_services",
    "banks": "banking",
    "insurance": "insurance",
    "life insurance": "insurance",
    "general insurance": "insurance",
    "non banking financial company (nbfc)": "nbfc",
    "information technology": "it",
    "it - software": "it",
    "healthcare": "healthcare",
    "pharmaceuticals & biotechnology": "pharmaceuticals",
    "automobile and auto components": "automobiles",
    "auto components": "auto_components",
    "oil gas & consumable fuels": "oil_gas",
    "oil": "oil_gas",
    "oil exploration & production": "upstream_energy",
    "petroleum products": "refining",
    "air transport service": "aviation",
    "metals & mining": "metals_mining",
    "cement & cement products": "cement",
    "construction": "infrastructure",
    "capital goods": "capital_goods",
    "power": "power",
    "renewable energy": "renewables",
    "fast moving consumer goods": "fmcg",
    "consumer durables": "consumer_discretionary",
    "consumer services": "consumer_discretionary",
    "realty": "real_estate",
    "telecommunication": "telecom",
    "chemicals": "chemicals",
    "paints": "paints",
    "textiles": "textiles",
    "transport services": "logistics",
    "agricultural food & other products": "agriculture",
}

TCS_SBI = (
    "https://www.tcs.com/who-we-are/newsroom/press-release/"
    "sbi-deepens-partnership-with-tcs-drive-innovation-enhance-customer-experience"
)
INDIGO = "https://www.goindigo.in/information/investor-relations.html"
INFOSYS = "https://www.infosys.com/investors/shareholder-services/faqs.html"
ONGC = "https://ongcindia.com/en/web/eng/about-ongc/ongc-at-a-glance/corporate-profile"
HDFC = (
    "https://v.hdfcbank.com/content/dam/hdfc-aem-microsites/Annual_Report_FY22/pdfs/"
    "HDFC%20IAR%20FY22.pdf"
)


ISSUERS = tuple(
    IssuerClassification(
        company_name=name,
        classification=SectorClassification(
            sector_id=sector,
            provider_label=label,
            source=url,
            method="issuer_disclosure",
        ),
    )
    for name, sector, label, url in (
        ("State Bank of India", "banking", "Banking", TCS_SBI),
        ("HDFC Bank", "banking", "Private sector bank", HDFC),
        (
            "ICICI Bank",
            "banking",
            "Licensed bank",
            "https://instantforex.icicibank.com/instantforex/Forms/terms.htm",
        ),
        ("Tata Consultancy Services", "it", "IT services", TCS_SBI),
        ("Infosys", "it", "Digital services and consulting", INFOSYS),
        ("InterGlobe Aviation", "aviation", "Airline", INDIGO),
        ("Oil and Natural Gas Corporation", "upstream_energy", "Exploration and production", ONGC),
    )
)


def classify_security(
    security: Security,
    member: Constituent | None,
    source: str,
    effective_date: date | None,
    industry_map: dict[str, str],
    issuers: dict[tuple[str, ...], SectorClassification],
    as_of: date,
) -> SectorClassification | None:
    issuer = issuers.get(company_name(security.name))
    if issuer and (issuer.effective_date is None or issuer.effective_date <= as_of):
        return issuer
    if member and member.industry:
        mapped = industry_map.get(member.industry.casefold())
        if mapped:
            return SectorClassification(
                sector_id=mapped,
                provider_label=member.industry,
                source=source,
                effective_date=effective_date,
                method="index_industry_label",
            )
    return None


def rule(
    rule_id: str,
    catalyst: CatalystKind,
    movement: Movement,
    sector: str,
    direction: Direction,
    exposure: ExposureKind,
    rationale: str,
    limitation: str,
) -> TransmissionRule:
    return TransmissionRule(
        rule_id=rule_id,
        catalyst=catalyst,
        movement=movement,
        sector_id=sector,
        direction=direction,
        exposure=exposure,
        rationale=rationale,
        limitation=limitation,
    )


RULES = (
    rule(
        "oil_up_producers",
        "crude_oil",
        "increase",
        "upstream_energy",
        "POSITIVE",
        "commodity_production",
        "Higher realized oil prices can support producer revenue.",
        "Realized prices depend on contracts, output, taxes and hedging.",
    ),
    rule(
        "oil_up_airlines",
        "crude_oil",
        "increase",
        "aviation",
        "NEGATIVE",
        "fuel_cost",
        "Higher crude prices can raise jet fuel costs.",
        "Jet fuel spreads, changes in fares, currency and hedging affect the outcome.",
    ),
    rule(
        "oil_up_refiners",
        "crude_oil",
        "increase",
        "refining",
        "MIXED",
        "refining_margins",
        "Inventory gains and higher crude input costs can offset.",
        "Refining spreads, retail prices and pricing policies matter.",
    ),
    rule(
        "oil_up_chemicals",
        "crude_oil",
        "increase",
        "chemicals",
        "NEGATIVE",
        "commodity_input",
        "Oil-linked feedstock costs may rise.",
        "The reaction depends on feedstock mix and the ability to pass through costs.",
    ),
    rule(
        "oil_down_producers",
        "crude_oil",
        "decrease",
        "upstream_energy",
        "NEGATIVE",
        "commodity_production",
        "Lower realized oil prices can reduce producer revenue.",
        "Realized selling prices and upstream production can change independently.",
    ),
    rule(
        "oil_down_airlines",
        "crude_oil",
        "decrease",
        "aviation",
        "POSITIVE",
        "fuel_cost",
        "Lower crude prices can reduce jet fuel costs.",
        "Local jet fuel prices, hedging and currency can delay or offset changes.",
    ),
    rule(
        "rate_down_realty",
        "interest_rates",
        "decrease",
        "real_estate",
        "POSITIVE",
        "rate_sensitivity",
        "Cheaper credit can support property demand and financing.",
        "Mortgage repricing, project leverage and credit availability vary.",
    ),
    rule(
        "rate_down_banks",
        "interest_rates",
        "decrease",
        "banking",
        "MIXED",
        "rate_sensitivity",
        "Loan growth and funding costs can improve while margins compress.",
        "Asset and deposit repricing can differ by institution.",
    ),
    rule(
        "rate_down_nbfc",
        "interest_rates",
        "decrease",
        "nbfc",
        "UNCERTAIN",
        "rate_sensitivity",
        "Funding costs and credit demand may respond to lower rates.",
        "Funding mix, rate resets and credit risk determine the net effect.",
    ),
    rule(
        "rate_up_realty",
        "interest_rates",
        "increase",
        "real_estate",
        "NEGATIVE",
        "rate_sensitivity",
        "Higher borrowing costs can weigh on housing demand.",
        "Affordability and the speed of loan repricing differ.",
    ),
    rule(
        "rate_up_banks",
        "interest_rates",
        "increase",
        "banking",
        "MIXED",
        "rate_sensitivity",
        "Higher asset yields and higher costs may offset.",
        "Deposit repricing, borrower stress, and loan duration differ.",
    ),
    rule(
        "inr_down_it",
        "inr",
        "decrease",
        "it",
        "POSITIVE",
        "export_orientation",
        "A weaker rupee can lift translated foreign-currency revenue.",
        "Hedging, delivery costs and foreign-currency liabilities can offset gains.",
    ),
    rule(
        "inr_down_airlines",
        "inr",
        "decrease",
        "aviation",
        "NEGATIVE",
        "import_dependency",
        "Foreign-currency input or lease costs may rise in rupee terms.",
        "Currency revenues, hedges and leases can change the net exposure.",
    ),
    rule(
        "inr_up_it",
        "inr",
        "increase",
        "it",
        "NEGATIVE",
        "export_orientation",
        "A stronger rupee can reduce translated foreign-currency revenue.",
        "Net exposure depends on delivery costs, pricing and hedging.",
    ),
    rule(
        "infrastructure_construction",
        "infrastructure_spending",
        "increase",
        "infrastructure",
        "POSITIVE",
        "government_orders",
        "More infrastructure spending can increase tenders.",
        "No contract allocation, award timing or margin improvement is implied.",
    ),
    rule(
        "infrastructure_cement",
        "infrastructure_spending",
        "increase",
        "cement",
        "POSITIVE",
        "government_orders",
        "Construction spending can support demand for cement.",
        "Regional capacity and pricing affect the outcome.",
    ),
    rule(
        "infrastructure_capital_goods",
        "infrastructure_spending",
        "increase",
        "capital_goods",
        "POSITIVE",
        "government_orders",
        "Project investment can create equipment demand.",
        "Tender results, payment terms and project execution remain uncertain.",
    ),
    rule(
        "us_technology_slowdown",
        "us_technology_demand",
        "decrease",
        "it",
        "NEGATIVE",
        "geographic_revenue",
        "Weaker US technology demand can reduce outsourcing budgets.",
        "Client mix, exposures and contract timing vary by issuer.",
    ),
)


def ruleset_version(rules: tuple[TransmissionRule, ...]) -> str:
    packed = "\n".join(
        row.model_dump_json() for row in sorted(rules, key=lambda item: item.rule_id)
    )
    return f"phase3-{hashlib.sha256(packed.encode()).hexdigest()[:12]}"

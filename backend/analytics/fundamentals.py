"""Point-in-time statement selection and deterministic financial ratios."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from backend.analytics.registry import ALL, INDUSTRIAL, RATIO, REGISTRY, define, metric
from backend.schemas.analytics import (
    FinancialBundle,
    FundamentalResult,
    Period,
    Provenance,
    Scope,
    SectorType,
    Statement,
    Status,
)

DAY = timedelta(days=1)
DatedRange = tuple[date, date]


@dataclass(frozen=True)
class InputValue:
    value: Decimal | None
    refs: tuple[str, ...] = ()
    sources: tuple[Provenance, ...] = ()
    period: DatedRange | None = None
    status: Status = "missing_input"

    def combine(self, other, operator, *, positive=False):
        bounds = [item for item in (self.period, other.period) if item]
        period = (
            (min(item[0] for item in bounds), max(item[1] for item in bounds)) if bounds else None
        )
        status = self.status if self.value is None else other.status
        value = None
        if self.value is not None and other.value is not None:
            if positive and other.value <= 0:
                status = "invalid_denominator"
            else:
                value = operator(self.value, other.value)
        return InputValue(
            value, self.refs + other.refs, self.sources + other.sources, period, status
        )

    def __add__(self, other):
        return self.combine(other, lambda a, b: a + b)

    def __sub__(self, other):
        return self.combine(other, lambda a, b: a - b)

    def __mul__(self, other):
        return self.combine(other, lambda a, b: a * b)

    def __truediv__(self, other):
        return self.combine(other, lambda a, b: a / b, positive=True)


ONE = InputValue(Decimal(1))
TWO = InputValue(Decimal(2))
HUNDRED = InputValue(Decimal(100))
MISSING = InputValue(None)
HISTORY = InputValue(None, status="insufficient_history")
UNVERIFIED = InputValue(None, status="unverified_source")


def period_dates(period: Period) -> DatedRange:
    return period.start, period.end


def field(row: Statement, section: str, key: str) -> InputValue:
    return InputValue(
        row.normalized(section, key),
        (f"{row.scope}:{row.period.end}:{section}.{key}",),
        (row.source,),
        period_dates(row.period),
    )


def consecutive(before: Statement, after: Statement) -> bool:
    quarter = before.period.quarter
    next_year = quarter in (None, 4)
    return (
        before.period.end + DAY == after.period.start
        and after.period.fiscal_year == before.period.fiscal_year + int(next_year)
        and after.period.quarter == ((quarter % 4) + 1 if quarter else None)
    )


class Statements:
    def __init__(self, bundle: FinancialBundle | None, scope: Scope, as_of: datetime):
        candidates = (
            []
            if bundle is None
            else [
                row
                for row in bundle.statements
                if row.scope == scope and row.period.end <= as_of.date()
            ]
        )
        self.unverified = any(
            not row.source.verified or row.source.filed_at is None for row in candidates
        )
        # Statement components may be filed at different times. Select each independently.
        self.sections: dict[str, list[Statement]] = {}
        selected = set()
        for section in ("income", "balance", "cash_flow"):
            versions = {}
            for row in candidates:
                if getattr(row, section) is None or not row.source.known(as_of):
                    continue
                key = period_dates(row.period)
                existing = versions.get(key)
                if existing is None or row.source.filed_at > existing.source.filed_at:
                    versions[key] = row
            self.sections[section] = sorted(versions.values(), key=lambda row: row.period.end)
            selected.update(versions.values())
        self.selected = selected
        self.excluded = len(candidates) - len(selected)
        self.missing = UNVERIFIED if self.unverified else MISSING

    def sequence(self, section: str, quarter: bool) -> list[Statement]:
        return [
            row
            for row in self.sections[section]
            if bool(row.period.quarter) == quarter and row.period.comparable_duration
        ]

    def flow_anchor(self) -> tuple[Statement, ...]:
        # Anchor all flows to the same period, using cash flow when income is absent.
        section = "income" if self.sections["income"] else "cash_flow"
        quarters = self.sequence(section, True)[-4:]
        annuals = self.sequence(section, False)
        if (
            len(quarters) == 4
            and all(consecutive(a, b) for a, b in zip(quarters, quarters[1:]))
            and (not annuals or quarters[-1].period.end > annuals[-1].period.end)
        ):
            return tuple(quarters)
        return tuple(annuals[-1:])

    def cash(self, row: Statement, key: str) -> InputValue:
        value = field(row, "cash_flow", key)
        q = row.period.quarter
        if row.cash_flow.basis == "period" or q in (None, 1):
            return value
        previous = next(
            (
                prior
                for prior in reversed(self.sequence("cash_flow", True))
                if consecutive(prior, row)
                and prior.cash_flow.basis == "ytd"
                and prior.period.fiscal_year == row.period.fiscal_year
            ),
            None,
        )
        if previous is None:
            return HISTORY
        if previous.cash_flow.comparability_basis != row.cash_flow.comparability_basis:
            return UNVERIFIED
        result = value - field(previous, "cash_flow", key)
        if key == "capex" and result.value is not None and result.value < 0:
            return InputValue(
                None, result.refs, result.sources, result.period, "invalid_denominator"
            )
        return InputValue(
            result.value, result.refs, result.sources, period_dates(row.period), result.status
        )

    def flow(self, section: str, key: str, anchor: tuple[Statement, ...]) -> InputValue:
        if not anchor:
            return HISTORY if self.sections[section] else self.missing
        rows = [
            next((row for row in self.sections[section] if row.period == reference.period), None)
            for reference in anchor
        ]
        if any(row is None for row in rows):
            return self.missing
        if key == "eps" and len(rows) > 1:
            bases = {row.income.eps_basis for row in rows}
            if len(bases) != 1 or None in bases:
                return UNVERIFIED
        values = [
            self.cash(row, key) if section == "cash_flow" else field(row, section, key)
            for row in rows
        ]
        return sum(values[1:], values[0])

    def snapshot(self, key: str, end: date | None = None) -> InputValue:
        rows = self.sections["balance"]
        row = next((row for row in reversed(rows) if end is None or row.period.end == end), None)
        if not row:
            return HISTORY if rows else self.missing
        value = field(row, "balance", key)
        return InputValue(value.value, value.refs, value.sources, (row.period.end, row.period.end))

    def growth(self, key: str, years: int, quarter: bool) -> InputValue:
        rows = self.sequence("income", quarter)
        if not rows:
            return self.missing
        current = rows[-1]
        prior = next(
            (
                row
                for row in reversed(rows[:-1])
                if row.period.fiscal_year == current.period.fiscal_year - years
                and row.period.quarter == current.period.quarter
                and (current.period.end - row.period.end).days
                in range(365 * years - 8, 366 * years + 9)
                and abs(
                    (current.period.end - current.period.start).days
                    - (row.period.end - row.period.start).days
                )
                <= 8
            ),
            None,
        )
        if prior is None:
            return HISTORY
        if key == "eps" and (
            not current.income.eps_basis or current.income.eps_basis != prior.income.eps_basis
        ):
            return UNVERIFIED
        recent, past = field(current, "income", key), field(prior, "income", key)
        if years == 1:
            return recent / past - ONE
        return (
            recent.combine(
                past,
                lambda a, b: (a / b) ** (Decimal(1) / years) - 1,
                positive=True,
            )
            if recent.value is None or recent.value > 0
            else InputValue(
                None,
                recent.refs + past.refs,
                recent.sources + past.sources,
                (prior.period.start, current.period.end),
                "invalid_denominator",
            )
        )


FINANCIAL = {
    "market_cap": ("Market capitalization", "INR", "raw price × shares outstanding"),
    "enterprise_value": (
        "Enterprise value",
        "INR",
        "market cap + debt + preferred equity + minority interest − cash",
    ),
    "pe": ("Price to earnings", "multiple", "raw price / annual or TTM EPS"),
    "pb": ("Price to book", "multiple", "market cap / book equity"),
    "ps": ("Price to sales", "multiple", "market cap / annual or TTM revenue"),
    "peg": ("Price/earnings to growth", "multiple", "P/E / (annual EPS growth × 100)"),
    "ev_ebitda": (
        "Enterprise value to EBITDA",
        "multiple",
        "enterprise value / annual or TTM EBITDA",
    ),
    "dividend_yield": (
        "Trailing dividend yield",
        RATIO,
        "last 365 days' comparable cash dividends per share / raw price",
    ),
    "earnings_yield": ("Earnings yield", RATIO, "annual or TTM EPS / raw price"),
    "fcf_yield": ("Free cash flow yield", RATIO, "annual or TTM free cash flow / market cap"),
    "eps": (
        "Earnings per share",
        "INR/share",
        "annual EPS or sum of four comparable quarterly EPS disclosures",
    ),
    "roe": (
        "Return on equity",
        RATIO,
        "annual or TTM net income / average opening and closing equity",
    ),
    "roa": (
        "Return on assets",
        RATIO,
        "annual or TTM net income / average opening and closing assets",
    ),
    "roce": (
        "Return on capital employed",
        RATIO,
        "annual or TTM operating profit / average capital employed (assets − current liabilities)",
    ),
    "gross_margin": ("Gross margin", RATIO, "annual or TTM gross profit / revenue"),
    "operating_margin": ("Operating margin", RATIO, "annual or TTM operating profit / revenue"),
    "ebitda_margin": ("EBITDA margin", RATIO, "annual or TTM EBITDA / revenue"),
    "net_margin": ("Net margin", RATIO, "annual or TTM net income / revenue"),
    "debt": ("Total debt", "INR", "latest reported interest-bearing debt"),
    "net_debt": ("Net debt", "INR", "debt − cash"),
    "debt_to_equity": ("Debt to equity", "multiple", "debt / book equity"),
    "current_ratio": ("Current ratio", "multiple", "current assets / current liabilities"),
    "quick_ratio": (
        "Quick ratio",
        "multiple",
        "(current assets − inventory − prepayments) / current liabilities",
    ),
    "interest_coverage": (
        "Interest coverage",
        "multiple",
        "annual or TTM operating profit / interest expense",
    ),
    "operating_cash_flow": (
        "Operating cash flow",
        "INR",
        "reported annual CFO or sum of four discrete quarterly CFO values",
    ),
    "free_cash_flow": ("Free cash flow", "INR", "operating cash flow − capital expenditure"),
    "cash_conversion": ("Cash conversion", "multiple", "operating cash flow / net income"),
    "asset_turnover": ("Asset turnover", "multiple", "annual or TTM revenue / average assets"),
    "inventory_turnover": (
        "Inventory turnover",
        "multiple",
        "annual or TTM COGS / average inventory",
    ),
    "receivables_turnover": (
        "Receivables turnover",
        "multiple",
        "annual or TTM revenue / average receivables (sales proxy)",
    ),
}
INDUSTRIAL_ONLY = {
    "enterprise_value",
    "ps",
    "ev_ebitda",
    "fcf_yield",
    "roce",
    "gross_margin",
    "operating_margin",
    "ebitda_margin",
    "debt",
    "net_debt",
    "debt_to_equity",
    "current_ratio",
    "quick_ratio",
    "interest_coverage",
    "free_cash_flow",
    "cash_conversion",
    "asset_turnover",
    "inventory_turnover",
    "receivables_turnover",
}
FUND_KEYS = [
    define(key, *definition, INDUSTRIAL if key in INDUSTRIAL_ONLY else ALL)
    for key, definition in FINANCIAL.items()
]
GROWTH = {"revenue": "Revenue", "net_income": "Net income", "eps": "EPS"}
GROWTH_PERIODS = (
    ("quarterly_yoy", 1, True),
    ("annual_growth", 1, False),
    ("cagr_3y", 3, False),
    ("cagr_5y", 5, False),
)
for key, label in GROWTH.items():
    for suffix, years, quarter in GROWTH_PERIODS:
        formula = f"(current / comparable value {years} fiscal year(s) ago)^(1/{years}) − 1"
        FUND_KEYS.append(
            define(f"{key}_{suffix}", f"{label} {suffix.replace('_', ' ')}", RATIO, formula)
        )

SECTOR_FIELDS = {
    "net_interest_margin": ("Net interest margin", ("bank", "nbfc")),
    "gross_npa_ratio": ("Gross NPA ratio", ("bank", "nbfc")),
    "net_npa_ratio": ("Net NPA ratio", ("bank", "nbfc")),
    "casa_ratio": ("CASA ratio", ("bank",)),
    "capital_adequacy": ("Capital adequacy ratio", ("bank", "nbfc")),
    "credit_growth": ("Credit growth", ("bank",)),
    "deposit_growth": ("Deposit growth", ("bank",)),
    "aum_growth": ("AUM growth", ("nbfc",)),
    "funding_cost": ("Funding cost", ("nbfc",)),
    "solvency_ratio": ("Solvency ratio", ("insurance",)),
    "premium_growth": ("Premium growth", ("insurance",)),
    "vnb_margin": ("Value of new business margin", ("insurance",)),
}
for key, (label, sectors) in SECTOR_FIELDS.items():
    FUND_KEYS.append(
        define(
            key, label, RATIO, "Issuer-reported ratio or growth; retain filing methodology", sectors
        )
    )


def latest_dated(rows, as_of: datetime):
    return max(
        (item for item in rows if item.effective_date <= as_of.date() and item.source.known(as_of)),
        key=lambda item: (item.effective_date, item.source.filed_at),
        default=None,
    )


def dividends(bundle: FinancialBundle, as_of: datetime) -> InputValue:
    end = as_of.date()
    start = end - timedelta(days=364)
    coverage = bundle.dividend_coverage
    actions = bundle.action_coverage
    if not coverage:
        return MISSING
    if not coverage.source.known(as_of) or not actions or not actions.source.known(as_of):
        return UNVERIFIED
    if not (
        coverage.start <= start <= end <= coverage.end
        and actions.start <= start <= end <= actions.end
    ):
        return HISTORY
    if any(
        start <= row.effective_date <= end and row.kind in {"split", "bonus"}
        for row in bundle.actions
    ):
        return UNVERIFIED
    rows = {}
    for dividend in bundle.dividends:
        if not start <= dividend.effective_date <= end:
            continue
        if not dividend.source.known(as_of):
            return UNVERIFIED
        key = dividend.effective_date, dividend.source.reference
        current = rows.get(key)
        if current is None or dividend.source.filed_at > current.source.filed_at:
            rows[key] = dividend
    return InputValue(
        sum((row.inr_per_share for row in rows.values()), Decimal(0)),
        (
            "dividend_coverage",
            "action_coverage",
            *(f"dividend:{row.effective_date}" for row in rows.values()),
        ),
        (coverage.source, actions.source, *(row.source for row in rows.values())),
        (start, end),
    )


def calculate(
    instrument_key: str,
    bundle: FinancialBundle | None,
    scope: Scope,
    sector: SectorType,
    as_of: datetime,
    price: InputValue,
) -> FundamentalResult:
    statements = Statements(bundle, scope, as_of)
    anchor = statements.flow_anchor()
    income = {
        key: statements.flow("income", key, anchor)
        for key in (
            "revenue",
            "gross_profit",
            "operating_profit",
            "ebitda",
            "net_income",
            "interest",
            "cogs",
            "eps",
        )
    }
    cfo = statements.flow("cash_flow", "operating_cash_flow", anchor)
    fcf = cfo - statements.flow("cash_flow", "capex", anchor)
    book = {
        key: statements.snapshot(key)
        for key in (
            "equity",
            "debt",
            "cash",
            "preferred_equity",
            "minority_interest",
            "current_assets",
            "current_liabilities",
            "inventory",
            "prepayments",
        )
    }
    averages = {}
    for key in ("assets", "equity", "current_liabilities", "inventory", "receivables"):
        if not anchor:
            averages[key] = HISTORY if statements.selected else statements.missing
            continue
        begin = statements.snapshot(key, anchor[0].period.start - DAY)
        end = statements.snapshot(key, anchor[-1].period.end)
        averages[key] = (begin + end) / TWO
        if key == "equity" and any(v.value is not None and v.value <= 0 for v in (begin, end)):
            averages[key] = InputValue(None, status="invalid_denominator")
    # Share counts must already apply to the date of the price used in valuation.
    share_rows = bundle.shares if bundle else ()
    price_day = price.period[1] if price.period else as_of.date()
    shares = latest_dated(
        (row for row in share_rows if row.effective_date <= price_day),
        as_of,
    )
    share_value = (
        InputValue(
            shares.outstanding,
            ("shares.outstanding",),
            (shares.source,),
            (shares.effective_date, shares.effective_date),
        )
        if shares
        else UNVERIFIED
        if bundle and bundle.shares
        else MISSING
    )
    if (
        shares
        and bundle
        and any(
            shares.effective_date < action.effective_date <= as_of.date()
            and action.kind in {"split", "bonus"}
            for action in bundle.actions
        )
    ):
        share_value = InputValue(
            None, share_value.refs, share_value.sources, share_value.period, "unverified_source"
        )
    mc = price * share_value
    ev = mc + book["debt"] + book["preferred_equity"] + book["minority_interest"] - book["cash"]
    valuation_eps = income["eps"]
    if (
        bundle
        and anchor
        and any(
            anchor[-1].period.end < action.effective_date <= price_day
            and action.kind in {"split", "bonus"}
            for action in bundle.actions
        )
    ):
        valuation_eps = InputValue(
            None,
            valuation_eps.refs,
            valuation_eps.sources,
            valuation_eps.period,
            "unverified_source",
        )
    pe = price / valuation_eps
    debt, equity = book["debt"], book["equity"]
    revenue, profit = income["revenue"], income["net_income"]
    values = {
        "market_cap": mc,
        "enterprise_value": ev,
        "pe": pe,
        "pb": mc / equity,
        "ps": mc / revenue,
        "peg": pe / (statements.growth("eps", 1, False) * HUNDRED),
        "ev_ebitda": ev / income["ebitda"],
        "dividend_yield": (dividends(bundle, as_of) if bundle else MISSING) / price,
        "earnings_yield": valuation_eps / price,
        "fcf_yield": fcf / mc,
        "eps": income["eps"],
        "roe": profit / averages["equity"],
        "roa": profit / averages["assets"],
        "roce": income["operating_profit"] / (averages["assets"] - averages["current_liabilities"]),
        "gross_margin": income["gross_profit"] / revenue,
        "operating_margin": income["operating_profit"] / revenue,
        "ebitda_margin": income["ebitda"] / revenue,
        "net_margin": profit / revenue,
        "debt": debt,
        "net_debt": debt - book["cash"],
        "debt_to_equity": debt / equity,
        "current_ratio": book["current_assets"] / book["current_liabilities"],
        "quick_ratio": (book["current_assets"] - book["inventory"] - book["prepayments"])
        / book["current_liabilities"],
        "interest_coverage": income["operating_profit"] / income["interest"],
        "operating_cash_flow": cfo,
        "free_cash_flow": fcf,
        "cash_conversion": cfo / profit,
        "asset_turnover": revenue / averages["assets"],
        "inventory_turnover": income["cogs"] / averages["inventory"],
        "receivables_turnover": revenue / averages["receivables"],
    }
    values.update(
        {
            f"{key}_{suffix}": statements.growth(key, years, quarter)
            for key in GROWTH
            for suffix, years, quarter in GROWTH_PERIODS
        }
    )
    sector_rows = (
        [
            row
            for row in bundle.sector_disclosures
            if row.sector == sector and row.scope == scope and row.period.end <= as_of.date()
        ]
        if bundle
        else []
    )
    disclosure = max(
        (row for row in sector_rows if row.source.known(as_of)),
        key=lambda row: (row.period.end, row.source.filed_at),
        default=None,
    )
    for key in SECTOR_FIELDS:
        values[key] = (
            InputValue(
                getattr(disclosure, key),
                (f"sector.{key}",),
                (disclosure.source,),
                period_dates(disclosure.period),
            )
            if disclosure
            else UNVERIFIED
            if sector_rows
            else MISSING
        )
    metrics = []
    for key in FUND_KEYS:
        value = values[key]
        if sector not in REGISTRY[key].applicability:
            value = InputValue(
                None, status="unverified_source" if sector == "unknown" else "not_applicable"
            )
        metrics.append(
            metric(
                key,
                as_of,
                value.value,
                period=value.period,
                inputs=tuple(dict.fromkeys(value.refs)),
                sources=value.sources,
                status=value.status,
                warnings=("sector_classification_unavailable",)
                if sector == "unknown" and sector not in REGISTRY[key].applicability
                else (),
            )
        )
    complete = bool(bundle and bundle.statement_versions_complete)
    warnings = []
    if not complete:
        warnings.append("historical_statement_versions_unverified")
    if statements.unverified:
        warnings.append("unverified_statements_excluded")
    if any(not row.period.comparable_duration for row in statements.selected):
        warnings.append("irregular_reporting_period_excluded_from_flow_ratios")
    if bundle is None:
        warnings.append("missing_fundamental_data")
    return FundamentalResult(
        instrument_key=instrument_key,
        as_of=as_of,
        scope=scope,
        status=(
            "missing_fundamental_data"
            if not statements.selected
            else "partial"
            if any(row.status not in {"available", "not_applicable"} for row in metrics)
            else "available"
        ),
        metrics=metrics,
        filed_statements=len(statements.selected),
        excluded_statements=statements.excluded,
        latest_filing=max((row.source.filed_at for row in statements.selected), default=None),
        latest_period_end=max((row.period.end for row in statements.selected), default=None),
        versions_complete=complete,
        statement_sections=tuple(key for key, rows in statements.sections.items() if rows),
        shareholding=latest_dated(bundle.shareholdings, as_of) if bundle else None,
        corporate_actions=tuple(row for row in bundle.actions if row.source.known(as_of))[-30:]
        if bundle
        else (),
        warnings=tuple(warnings),
    )

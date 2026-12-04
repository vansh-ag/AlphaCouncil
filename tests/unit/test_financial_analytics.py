"""Synthetic numerical examples with independent expected values."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.analytics.fundamentals import InputValue, calculate
from backend.analytics.store import LocalStore
from backend.market_data.base import IST
from backend.schemas.analytics import (
    FinancialBundle,
    Income,
    Period,
    Provenance,
    SectorDisclosure,
    Statement,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "financials" / "sample.json"
KEY = "NSE_EQ|INE002Z01015"
NOW = datetime(2026, 12, 3, 18, tzinfo=IST)
PRICE = InputValue(Decimal(180), ("test price",))


def indexed(result):
    return {row.id: row for row in result.metrics}


def bundle():
    return FinancialBundle.model_validate_json(FIXTURE.read_bytes())


def test_independent_fundamental_ratios():
    result = indexed(calculate(KEY, bundle(), "consolidated", "industrial", NOW, PRICE))
    expected = {
        "market_cap": 1.8e9,
        "enterprise_value": 2.05e9,
        "pe": 10,
        "pb": 3.6,
        "ps": 1.5,
        "peg": 0.125,
        "ev_ebitda": 2.05e9 / 3e8,
        "fcf_yield": 1 / 12,
        "earnings_yield": 0.1,
        "roe": 0.4,
        "roa": 0.2,
        "roce": 0.24 / 0.7,
        "gross_margin": 0.5,
        "operating_margin": 0.2,
        "ebitda_margin": 0.25,
        "net_margin": 0.15,
        "debt": 3e8,
        "net_debt": 2.2e8,
        "debt_to_equity": 0.6,
        "current_ratio": 2,
        "quick_ratio": 1.3,
        "interest_coverage": 6,
        "operating_cash_flow": 2.2e8,
        "free_cash_flow": 1.5e8,
        "cash_conversion": 22 / 18,
        "asset_turnover": 4 / 3,
        "inventory_turnover": 6,
        "receivables_turnover": 10,
        "revenue_annual_growth": 0.2,
        "net_income_annual_growth": 0.8,
        "eps_annual_growth": 0.8,
        "eps": 18,
    }
    for key, value in expected.items():
        assert result[key].status == "available", key
        assert result[key].value == pytest.approx(value, rel=1e-10), key
        assert result[key].formula_id and result[key].as_of == NOW and result[key].provenance
    assert result["dividend_yield"].status == "missing_input"
    assert result["revenue_cagr_3y"].status == "insufficient_history"
    assert result["net_npa_ratio"].status == "not_applicable"


def test_filing_delays_restatements_scope_and_unverified_selection():
    data = bundle()
    base = data.statements[-1]
    correction = base.model_copy(
        update={
            "source": base.source.model_copy(update={"filed_at": NOW, "retrieved_at": NOW}),
            "restated": True,
            "income": Income(eps=9, eps_basis="fixture:constant"),
        }
    )
    unverified = base.model_copy(
        update={"source": base.source.model_copy(update={"filed_at": None})}
    )
    standalone = base.model_copy(update={"scope": "standalone", "income": Income(eps=99)})
    data = data.model_copy(
        update={"statements": (*data.statements, correction, unverified, standalone)}
    )
    before_release = calculate(
        KEY, data, "consolidated", "industrial", datetime(2026, 4, 8, tzinfo=IST), PRICE
    )
    assert indexed(before_release)["eps"].value == 10
    just_before = calculate(
        KEY, data, "consolidated", "industrial", NOW - timedelta(seconds=1), PRICE
    )
    assert indexed(just_before)["eps"].value == 18
    after = calculate(KEY, data, "consolidated", "industrial", NOW, PRICE)
    assert indexed(after)["eps"].value == 9
    assert not after.versions_complete and "unverified_statements_excluded" in after.warnings
    assert indexed(calculate(KEY, data, "standalone", "industrial", NOW, PRICE))["eps"].value == 99
    assert (
        indexed(calculate(KEY, data, "standalone", "industrial", NOW, PRICE))[
            "eps_annual_growth"
        ].value
        is None
    )


def test_nonpositive_denominators_unknown_and_banking_applicability():
    data = bundle()
    base = data.statements[-1]
    row = base.model_copy(
        update={
            "income": base.income.model_copy(update={"eps": Decimal(-2), "interest": Decimal(0)}),
            "balance": base.balance.model_copy(
                update={"equity": Decimal(-5), "current_liabilities": Decimal(0)}
            ),
        }
    )
    disclosure = SectorDisclosure(
        period=base.period,
        scope=base.scope,
        source=base.source,
        sector="bank",
        net_interest_margin=".032",
        gross_npa_ratio=".015",
        capital_adequacy=".18",
    )
    data = data.model_copy(
        update={"statements": (data.statements[0], row), "sector_disclosures": (disclosure,)}
    )
    industrial = indexed(calculate(KEY, data, "consolidated", "industrial", NOW, PRICE))
    for key in ("pe", "pb", "peg", "roe", "current_ratio", "interest_coverage"):
        assert industrial[key].status == "invalid_denominator", key
    bank = indexed(calculate(KEY, data, "consolidated", "bank", NOW, PRICE))
    assert bank["net_interest_margin"].value == 0.032
    assert bank["gross_npa_ratio"].value == 0.015
    assert bank["enterprise_value"].status == "not_applicable"
    assert bank["current_ratio"].status == "not_applicable"
    assert bank["net_npa_ratio"].status == "missing_input"
    unknown = indexed(calculate(KEY, data, "consolidated", "unknown", NOW, PRICE))
    assert unknown["debt"].status == "unverified_source"
    assert unknown["eps"].value == -2


def test_ttm_ytd_and_comparable_quarter_boundaries():
    base = bundle()
    quarters = []
    dates = [
        (2025, 10, 12, 3, 2026),
        (2026, 1, 3, 4, 2026),
        (2026, 4, 6, 1, 2027),
        (2026, 7, 9, 2, 2027),
    ]
    for i, (year, start, end, quarter, fiscal_year) in enumerate(dates):
        last_day = date(year, end, 31 if end in {3, 12} else 30)
        source = Provenance(
            provider="Synthetic test",
            reference=f"fixture:q{i}",
            verified=True,
            filed_at=datetime.combine(last_day + timedelta(days=15), datetime.min.time(), IST),
            retrieved_at=NOW,
        )
        quarters.append(
            Statement(
                period=Period(
                    start=date(year, start, 1),
                    end=last_day,
                    fiscal_year=fiscal_year,
                    quarter=quarter,
                ),
                source=source,
                scope="consolidated",
                units="millions",
                income=Income(eps=i + 1, eps_basis="same", net_income=5, revenue=20),
                cash_flow={
                    "operating_cash_flow": [2, 4, 5, 9][i],
                    "capex": [1, 1, 2, 5][i],
                    "basis": "period" if i < 2 else "ytd",
                },
            )
        )
    data = base.model_copy(update={"statements": (*base.statements, *quarters)})
    result = indexed(calculate(KEY, data, "consolidated", "industrial", NOW, PRICE))
    assert result["eps"].value == 10
    assert result["operating_cash_flow"].value == 15e6
    assert result["free_cash_flow"].value == 8e6
    assert result["net_margin"].value == 0.25
    assert result["roe"].status == "insufficient_history"
    assert result["eps"].period == (date(2025, 10, 1), date(2026, 9, 30))
    data = base.model_copy(update={"statements": (*base.statements, *quarters[1:])})
    assert (
        indexed(calculate(KEY, data, "consolidated", "industrial", NOW, PRICE))["eps"].value == 18
    )


def test_three_and_five_year_cagr_and_missing_ev_component():
    data = bundle()
    latest = data.statements[-1]
    rows = []
    for year, revenue in ((2021, 3_932.16), (2023, 6_144)):
        old = latest.model_dump(mode="json")
        old["period"] = {"start": f"{year - 1}-04-01", "end": f"{year}-03-31", "fiscal_year": year}
        old["income"]["revenue"] = str(revenue)
        rows.append(Statement.model_validate(old))
    latest = latest.model_copy(
        update={"balance": latest.balance.model_copy(update={"preferred_equity": None})}
    )
    data = data.model_copy(update={"statements": (*rows, data.statements[0], latest)})
    result = indexed(calculate(KEY, data, "consolidated", "industrial", NOW, PRICE))
    assert result["revenue_cagr_3y"].value == pytest.approx(0.25)
    assert result["revenue_cagr_5y"].value == pytest.approx(0.25)
    assert result["enterprise_value"].status == "missing_input"


def test_local_import_rejects_duplicate_versions_and_preserves_previous_snapshot(tmp_path):
    store = LocalStore(tmp_path)
    raw = FIXTURE.read_bytes()
    imported = store.put(raw)
    invalid = imported.model_dump_json().replace('"schema_version":"1"', '"schema_version":"2"')
    with pytest.raises(ValidationError):
        store.put(invalid.encode())
    duplicate = imported.model_dump(mode="json")
    duplicate["statements"] += duplicate["statements"][:1]
    with pytest.raises(ValidationError, match="Duplicate"):
        FinancialBundle.model_validate(duplicate)
    with pytest.raises(ValueError, match="checksum"):
        store.load("INE000000000")
    assert store.load(imported.security_id) == imported


def test_fiscal_transition_is_a_snapshot_and_does_not_masquerade_as_annual_flow():
    data = bundle()
    transition = data.statements[-1].model_dump(mode="json")
    transition["period"] = {"start": "2025-10-01", "end": "2026-03-31", "fiscal_year": 2026}
    document = data.model_copy(
        update={"statements": (data.statements[0], Statement.model_validate(transition))}
    )
    result = calculate(KEY, document, "consolidated", "industrial", NOW, PRICE)
    assert indexed(result)["eps"].value == 10
    assert indexed(result)["debt"].value == 3e8
    assert "irregular_reporting_period_excluded_from_flow_ratios" in result.warnings

"""Independent checks of technical and risk conventions."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from math import exp, log, sqrt

import pytest
from pydantic import ValidationError

from backend.analytics import risk, technical
from backend.analytics.prices import prepare
from backend.market_data.base import IST
from backend.schemas.analytics import FinancialBundle, PriceBar, PriceHistory, Provenance

KEY = "NSE_EQ|INE002Z01015"
INDEX = "NSE_INDEX|Nifty 50"
MONDAY = date(2026, 6, 1)
NOW = datetime(2026, 12, 3, 18, tzinfo=IST)
SOURCE = Provenance(
    provider="Synthetic test",
    reference="fixture:price",
    retrieved_at=NOW,
    filed_at=NOW,
    verified=True,
)


def history(values, *, dates=None, key=KEY, interval="1d", adjustment="split_adjusted", volume=100):
    if dates is None:
        dates = [MONDAY + timedelta(days=i) for i in range(len(values))]
    return PriceHistory(
        instrument_key=key,
        interval=interval,
        adjustment=adjustment,
        source=SOURCE,
        bars=tuple(
            PriceBar(
                timestamp=datetime.combine(day, time(9, 15), IST),
                open=str(value),
                high=str(value),
                low=str(value),
                close=str(value),
                volume=volume,
            )
            for day, value in zip(dates, values)
        ),
    )


def prepared(values, **kwargs):
    series = history(values, **kwargs)
    return prepare(series, MONDAY, series.bars[-1].timestamp.date(), NOW)


def by_id(result):
    return {row.id: row for row in result}


def test_technical_known_walk_warmup_and_wilder_values():
    prices = prepared(range(1, 41))
    calculated = technical.calculate(prices, NOW, roc=2, limit=25)
    m = by_id(calculated.latest)
    assert len(calculated.series) == 25
    assert m["sma_20"].value == 30.5
    assert m["ema_9"].value == 36
    assert m["ema_12"].value == 34.5
    assert m["macd"].value == 7
    assert m["macd_signal"].value == 7
    assert m["macd_histogram"].value == 0
    assert m["rsi_14"].value == 100
    assert m["atr_14"].value == pytest.approx(1 - (1 / 14) * (13 / 14) ** 26)
    assert m["bollinger_upper"].value == pytest.approx(30.5 + 2 * sqrt(399 / 12))
    assert m["roc"].value == pytest.approx(2 / 38)
    assert m["relative_volume_20"].value == 1
    assert m["distance_sma_20"].value == pytest.approx(40 / 30.5 - 1)
    assert m["resistance_20"].value == 40
    assert m["sma_200"].status == "insufficient_history"
    assert m["vwap"].status == "not_applicable"
    assert calculated.series[0].values["sma_20"] is None


def test_constant_and_missing_volume_and_wilder_after_reversal():
    flat = by_id(technical.calculate(prepared([10] * 23, volume=0), NOW).latest)
    assert flat["rsi_14"].value == 50
    assert flat["atr_14"].value == 0
    assert flat["bollinger_lower"].value == 10
    assert flat["relative_volume_20"].status == "invalid_denominator"
    missing = by_id(technical.calculate(prepared([10] * 23, volume=None), NOW).latest)
    assert missing["average_volume_20"].status == "missing_input"
    prices = prepared([*range(1, 16), 13])
    changed = by_id(technical.calculate(prices, NOW).latest)
    assert changed["rsi_14"].value == pytest.approx(100 * 13 / 15)


def test_intraday_vwap_ist_resets_and_excludes_unfinished_candle():
    daily = history([10, 20, 30, 40], interval="5m")
    bars = [
        row.model_copy(
            update={
                "timestamp": datetime(2026, 6, day, 9, minute, tzinfo=IST),
                "volume": Decimal(volume),
            }
        )
        for row, (day, minute, volume) in zip(
            daily.bars, [(1, 15, 10), (1, 20, 30), (2, 15, 20), (2, 20, 10)]
        )
    ]
    as_of = datetime(2026, 6, 2, 9, 21, tzinfo=IST)
    prices = prepare(
        daily.model_copy(update={"bars": tuple(bars)}), MONDAY, date(2026, 6, 2), as_of
    )
    result = technical.calculate(prices, as_of)
    assert prices.quality.excluded_incomplete == 1
    assert [row.values["vwap"] for row in result.series] == [10, 17.5, 30]


def test_known_return_risk_drawdown_beta_and_excess_returns():
    stock = prepared([100, 110, 99, 118.8])
    benchmark = prepared([100, 105, 99.75, 109.725], key=INDEX)
    result = risk.calculate(
        stock, benchmark, INDEX, NOW, min_risk=3, min_beta=3, annual_rate=0.05, annualize=True
    )
    metrics = by_id(result.metrics)
    assert [row.simple for row in result.returns] == pytest.approx([0.1, -0.1, 0.2])
    assert [row.logarithmic for row in result.returns] == pytest.approx(
        [log(1.1), log(0.9), log(1.2)]
    )
    assert metrics["cumulative_return"].value == pytest.approx(0.188)
    assert metrics["benchmark_relative_return"].value == pytest.approx(1.188 / 1.09725 - 1)
    assert metrics["beta"].value == pytest.approx(2)
    assert metrics["benchmark_correlation"].value == pytest.approx(1)
    assert result.alignment.coverage_percentage == 100
    sigma = sqrt(7 / 300)
    rate = exp(log(1.05) / 252) - 1
    assert metrics["historical_volatility"].value == pytest.approx(sigma)
    assert metrics["annualized_volatility"].value == pytest.approx(sigma * sqrt(252))
    assert metrics["sharpe"].value == pytest.approx((1 / 15 - rate) / sigma * sqrt(252))
    assert metrics["sortino"].value == pytest.approx(
        (1 / 15 - rate) / ((0.1 + rate) / sqrt(3)) * sqrt(252)
    )
    assert metrics["maximum_drawdown"].value == pytest.approx(0.1)
    assert (result.peak, result.trough) == (date(2026, 6, 2), date(2026, 6, 3))
    assert metrics["annualized_arithmetic_return"].value == pytest.approx(16.8)
    assert metrics["var_95"].status == "insufficient_history"


def test_benchmark_alignment_rejects_mismatched_intervals_and_constant_benchmark():
    stock = prepared([100, 110, 99, 118.8, 107])
    sessions = [MONDAY + timedelta(days=i) for i in (0, 2, 3, 4)]
    benchmark = prepared([100, 100, 100, 100], dates=sessions, key=INDEX)
    result = risk.calculate(stock, benchmark, INDEX, NOW, min_risk=2, min_beta=2)
    metrics = by_id(result.metrics)
    assert [result.alignment.matched_observations, result.alignment.dropped_stock] == [2, 2]
    assert metrics["beta"].status == "invalid_denominator"
    assert metrics["sharpe"].status == "missing_input"
    assert (
        risk.calculate(benchmark, None, INDEX, NOW, min_risk=2).metrics[2].status
        == "insufficient_history"
    )
    no_benchmark = risk.calculate(stock, None, INDEX, NOW, min_risk=2)
    assert by_id(no_benchmark.metrics)["historical_volatility"].status == "available"


def test_historical_tails_type7_ties_and_sample_size():
    returns = [(-300 + i) / 1000 for i in range(500)]
    assert risk.tails(returns, 95, 250) == pytest.approx((0.27505, 0.288))
    assert risk.tails(returns, 99, 250) == pytest.approx((0.29501, 0.298))
    assert risk.tails(returns[:499], 99, 250) is None
    assert risk.tails([-0.2] * 6 + [-0.1] * 30 + [0.01] * 464, 95, 250) == pytest.approx(
        (0.1, 0.116666666667)
    )


def test_verified_splits_and_unknown_adjustment_abstention():
    original = history([100, 50, 51], adjustment="raw")
    actions = {
        "schema_version": "1",
        "security_id": "INE002Z01015",
        "actions": [
            {
                "kind": "split",
                "effective_date": "2026-06-02",
                "source": SOURCE,
                "new_to_old_shares": "2",
            }
        ],
        "action_coverage": {"start": "2026-06-01", "end": "2026-06-03", "source": SOURCE},
    }
    data = FinancialBundle.model_validate(actions)
    adjusted = prepare(original, MONDAY, date(2026, 6, 3), NOW, data)
    assert adjusted.quality.adjustment == "split_adjusted"
    assert [row.close for row in adjusted.bars] == [50, 50, 51]
    assert adjusted.bars[0].volume == 200
    assert risk.return_intervals(adjusted)[0].simple == 0
    assert (
        prepare(
            original.model_copy(update={"adjustment": "split_adjusted"}),
            MONDAY,
            date(2026, 6, 3),
            NOW,
            data,
        )
        .bars[0]
        .close
        == 100
    )
    unknown = prepare(
        original.model_copy(update={"adjustment": "unknown"}), MONDAY, date(2026, 6, 3), NOW, data
    )
    assert not risk.calculate(unknown, None, INDEX, NOW, strict=False).returns
    raw = prepare(original, MONDAY, date(2026, 6, 3), NOW)
    assert not risk.calculate(raw, None, INDEX, NOW).returns
    assert len(risk.calculate(raw, None, INDEX, NOW, strict=False).returns) == 2
    dividend_only = original.model_copy(update={"adjustment": "dividend_adjusted"})
    dividend_prices = prepare(dividend_only, MONDAY, date(2026, 6, 3), NOW, data)
    assert dividend_prices.known_unadjusted_split
    assert not risk.calculate(dividend_prices, None, INDEX, NOW, strict=False).returns
    verified = dividend_only.model_copy(update={"includes_split_adjustment": True})
    assert prepare(verified, MONDAY, date(2026, 6, 3), NOW, data).quality.split_basis_verified
    with pytest.raises(ValidationError):
        history([0, 1])


def test_verified_calendar_allows_known_holiday_and_prices_respect_snapshot():
    series = history([10, 11], dates=[MONDAY, MONDAY + timedelta(days=2)])
    with_sessions = PriceHistory.model_validate(
        {
            **series.model_dump(),
            "calendar": {"start": MONDAY, "end": MONDAY + timedelta(days=2), "source": SOURCE},
            "sessions": [MONDAY, MONDAY + timedelta(days=2)],
        }
    )
    prices = prepare(with_sessions, MONDAY, MONDAY + timedelta(days=2), NOW)
    assert prices.quality.expected_sessions == 2 and prices.quality.gaps == 0
    assert len(risk.return_intervals(prices)) == 1
    before_snapshot = prepare(
        with_sessions, MONDAY, MONDAY + timedelta(days=2), NOW - timedelta(days=1), historical=True
    )
    assert not before_snapshot.bars

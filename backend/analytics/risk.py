"""Daily return paths and one-session empirical risk estimates."""

import math
from datetime import date, datetime
from statistics import correlation, covariance, fmean, stdev, variance

from backend.analytics.prices import Prices, trading_date
from backend.analytics.registry import RATIO, define, metric
from backend.schemas.analytics import (
    Alignment,
    DrawdownPoint,
    Provenance,
    ReturnPoint,
    RiskResult,
    Status,
)

FORMULAS = {
    "daily_simple_return": ("Latest daily simple return", RATIO, "C(t)/C(t−1) − 1"),
    "daily_log_return": ("Latest daily log return", RATIO, "ln(C(t)/C(t−1))"),
    "period_return": ("Period return", RATIO, "Last close / first close − 1 on a continuous path"),
    "cumulative_return": (
        "Cumulative return",
        RATIO,
        "Product(1 + daily simple returns) − 1 on a continuous path",
    ),
    "annualized_arithmetic_return": (
        "Annualized arithmetic return",
        RATIO,
        "Mean daily simple return × sessions per year",
    ),
    "annualized_geometric_return": (
        "Annualized geometric return",
        RATIO,
        "exp(mean daily log return × sessions per year) − 1",
    ),
    "benchmark_relative_return": (
        "Benchmark relative return",
        RATIO,
        "Stock cumulative gross return / benchmark cumulative gross return − 1 "
        "over matched continuous intervals",
    ),
    "historical_volatility": (
        "Daily historical volatility",
        RATIO,
        "Sample standard deviation of daily simple returns",
    ),
    "annualized_volatility": (
        "Annualized volatility",
        RATIO,
        "Daily sample standard deviation × sqrt(sessions per year)",
    ),
    "beta": (
        "Benchmark beta",
        "multiple",
        "Sample covariance(stock, benchmark) / sample benchmark variance",
    ),
    "benchmark_correlation": (
        "Benchmark correlation",
        "coefficient",
        "Pearson correlation of matched daily simple returns",
    ),
    "sharpe": (
        "Annualized Sharpe ratio",
        "multiple",
        "Mean daily excess return / sample deviation × sqrt(sessions per year)",
    ),
    "sortino": (
        "Annualized Sortino ratio",
        "multiple",
        "Mean daily excess return / RMS of min(excess, 0) on all observations "
        "× sqrt(sessions per year)",
    ),
    "maximum_drawdown": (
        "Maximum drawdown",
        RATIO,
        "Largest positive loss from a running peak across the continuous observed path",
    ),
}
for confidence in (95, 99):
    FORMULAS[f"var_{confidence}"] = (
        f"Historical one-session VaR {confidence}%",
        RATIO,
        "Positive loss max(0, −Q(1−confidence)); linear empirical type-7 quantile",
    )
    FORMULAS[f"cvar_{confidence}"] = (
        f"Historical one-session expected shortfall {confidence}%",
        RATIO,
        "Positive loss max(0, −mean(returns at or below the interpolated VaR return "
        "threshold)), including ties",
    )
for key, args in FORMULAS.items():
    define(key, *args)


def eligible(prices: Prices, strict: bool) -> bool:
    verified_price_index = (
        "_INDEX|" in prices.quality.instrument_key
        and prices.quality.adjustment == "raw"
        and prices.quality.source is not None
        and prices.quality.source.verified
    )
    return (
        prices.quality.interval == "1d"
        and not prices.known_unadjusted_split
        and (not strict or verified_price_index or prices.quality.split_basis_verified)
    )


def return_intervals(prices: Prices) -> list[ReturnPoint]:
    result = []
    for previous, current in zip(prices.bars, prices.bars[1:]):
        start, end = trading_date(previous), trading_date(current)
        if start >= end or end in prices.breaks or previous.close <= 0 or current.close <= 0:
            continue
        ratio = float(current.close / previous.close)
        result.append(
            ReturnPoint(start=start, end=end, simple=ratio - 1, logarithmic=math.log(ratio))
        )
    return result


def tails(values: list[float], confidence: int, minimum: int) -> tuple[float, float] | None:
    if len(values) < max(minimum, 500 if confidence == 99 else 250):
        return None
    ordered = sorted(values)
    position = (len(values) - 1) * (100 - confidence) / 100
    index = int(position)
    threshold = ordered[index] + (position - index) * (ordered[index + 1] - ordered[index])
    tail = [value for value in ordered if value <= threshold]
    if len(tail) < 5:
        return None
    return max(0.0, -threshold), max(0.0, -fmean(tail))


def calculate(
    prices: Prices,
    benchmark: Prices | None,
    benchmark_key: str,
    as_of: datetime,
    *,
    strict: bool = True,
    annualize: bool = False,
    annual_rate: float | None = None,
    rate_source: Provenance | None = None,
    trading_days: int = 252,
    min_risk: int = 60,
    min_beta: int = 60,
    min_var: int = 250,
    limit: int = 500,
) -> RiskResult:
    warnings = list(prices.quality.issues)
    can_use = eligible(prices, strict)
    returns = return_intervals(prices) if can_use else []
    comparison = return_intervals(benchmark) if benchmark and eligible(benchmark, strict) else []
    if not can_use and prices.bars:
        warnings.append("strict_adjustment_evidence_required" if strict else "unadjusted_split")
    conventions_match = (
        benchmark is None
        or benchmark.quality.adjustment == prices.quality.adjustment
        or (benchmark.quality.adjustment == "raw" and prices.quality.adjustment == "split_adjusted")
    )
    if not conventions_match:
        warnings.append("benchmark_adjustment_conventions_differ")
        if strict:
            comparison = []
    stock_by_interval = {(row.start, row.end): row for row in returns}
    bench_by_interval = {(row.start, row.end): row for row in comparison}
    matched = sorted(stock_by_interval.keys() & bench_by_interval.keys())
    if not comparison:
        warnings.append("benchmark_unavailable")
    elif len(matched) < min_beta:
        warnings.append("insufficient_benchmark_overlap")
    period = (returns[0].start, returns[-1].end) if returns else prices.quality.period
    alignment = Alignment(
        benchmark=benchmark_key,
        benchmark_prices=benchmark.quality if benchmark else None,
        stock_observations=len(returns),
        benchmark_observations=len(comparison),
        matched_observations=len(matched),
        dropped_stock=len(returns) - len(matched),
        dropped_benchmark=len(comparison) - len(matched),
        coverage_percentage=100 * len(matched) / len(returns) if returns else 0.0,
        period=(matched[0][0], matched[-1][1]) if matched else None,
    )
    values = [row.simple for row in returns]
    logs = [row.logarithmic for row in returns]
    enough = len(values) >= min_risk
    continuous = bool(returns) and len(returns) == len(prices.bars) - 1
    if returns and not continuous:
        warnings.append("path_metrics_abstain_across_missing_sessions")
    if values and not enough:
        warnings.append("short_return_history")
    root = math.sqrt(trading_days)
    calculated: dict[str, float] = {}
    unavailable: dict[str, Status] = {}
    if values:
        calculated.update(daily_simple_return=values[-1], daily_log_return=logs[-1])
    if continuous:
        cumulative = math.expm1(math.fsum(logs))
        calculated.update(period_return=cumulative, cumulative_return=cumulative)
    if enough:
        sigma = stdev(values)
        calculated.update(historical_volatility=sigma, annualized_volatility=sigma * root)
        if annualize:
            calculated["annualized_arithmetic_return"] = fmean(values) * trading_days
        if continuous:
            exponent = fmean(logs) * trading_days
            if exponent < 709:
                calculated["annualized_geometric_return"] = math.expm1(exponent)
            else:
                unavailable["annualized_geometric_return"] = "invalid_denominator"
        if annual_rate is not None:
            daily_rate = math.expm1(math.log1p(annual_rate) / trading_days)
            excess = [value - daily_rate for value in values]
            downside = math.sqrt(fmean(min(value, 0) ** 2 for value in excess))
            for key, denominator in (("sharpe", sigma), ("sortino", downside)):
                if denominator:
                    calculated[key] = fmean(excess) * root / denominator
                else:
                    unavailable[key] = "invalid_denominator"
    if annual_rate is None:
        unavailable.update(sharpe="missing_input", sortino="missing_input")
        warnings.append("risk_free_rate_unavailable")
    if not annualize:
        unavailable["annualized_arithmetic_return"] = "not_applicable"
    if len(matched) >= min_beta:
        left = [stock_by_interval[item].simple for item in matched]
        right = [bench_by_interval[item].simple for item in matched]
        bench_variance = variance(right)
        if bench_variance:
            calculated["beta"] = covariance(left, right) / bench_variance
        else:
            unavailable["beta"] = "invalid_denominator"
        if bench_variance and variance(left):
            calculated["benchmark_correlation"] = correlation(left, right)
        else:
            unavailable["benchmark_correlation"] = "invalid_denominator"
    if not comparison:
        for key in ("benchmark_relative_return", "beta", "benchmark_correlation"):
            unavailable[key] = "missing_input"
    if matched and all(a[1] == b[0] for a, b in zip(matched, matched[1:])):
        difference = math.fsum(
            stock_by_interval[item].logarithmic - bench_by_interval[item].logarithmic
            for item in matched
        )
        if difference < 709:
            calculated["benchmark_relative_return"] = math.expm1(difference)
    points = []
    peak_date: date | None = None
    trough: date | None = None
    peak_timestamp: datetime | None = None
    trough_timestamp: datetime | None = None
    if continuous:
        peak = prices.bars[0].close
        running_peak = peak_date = trough = trading_date(prices.bars[0])
        running_timestamp = peak_timestamp = trough_timestamp = prices.bars[0].timestamp
        worst = 0.0
        for bar in prices.bars:
            day = trading_date(bar)
            if bar.close > peak:
                peak, running_peak = bar.close, day
                running_timestamp = bar.timestamp
            loss = float(1 - bar.close / peak)
            if loss > worst:
                worst, peak_date, trough = loss, running_peak, day
                peak_timestamp, trough_timestamp = running_timestamp, bar.timestamp
            points.append(DrawdownPoint(date=day, timestamp=bar.timestamp, drawdown=loss))
        calculated["maximum_drawdown"] = worst
    for confidence in (95, 99):
        result = tails(values, confidence, min_var)
        if result:
            calculated[f"var_{confidence}"], calculated[f"cvar_{confidence}"] = result
    metrics = []
    comparison_keys = {"beta", "benchmark_correlation", "benchmark_relative_return"}
    for key in FORMULAS:
        refs = (prices.quality.instrument_key, "daily_close")
        sources = prices.sources
        metric_period = period
        notes: tuple[str, ...] = ()
        if key in comparison_keys:
            refs += (benchmark_key,)
            sources += benchmark.sources if benchmark else ()
            metric_period = alignment.period
        if key in {"daily_simple_return", "daily_log_return"} and returns:
            metric_period = returns[-1].start, returns[-1].end
        if key in {"sharpe", "sortino"} and rate_source:
            refs += ("annual_risk_free_rate",)
            sources += (rate_source,)
        if key.startswith(("var_", "cvar_")):
            notes = ("one_session_historical_tail_estimate_sensitive_to_sample",)
        status = unavailable.get(key, "insufficient_history")
        if not can_use and prices.bars and status != "not_applicable":
            status = "unverified_source"
        metrics.append(
            metric(
                key,
                as_of,
                calculated.get(key),
                period=metric_period,
                inputs=refs,
                sources=sources,
                status=status,
                warnings=notes,
            )
        )
    return RiskResult(
        as_of=as_of,
        prices=prices.quality,
        metrics=metrics,
        alignment=alignment,
        returns=returns[-limit:] if limit else [],
        drawdowns=points[-limit:] if limit else [],
        peak=peak_date,
        trough=trough,
        peak_timestamp=peak_timestamp,
        trough_timestamp=trough_timestamp,
        annual_risk_free_rate=annual_rate,
        risk_free_source=rate_source,
        strict=strict,
        warnings=tuple(dict.fromkeys(warnings)),
    )

"""Completed bars, daily session validation and verifiable split handling."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from backend.market_data.base import IST
from backend.schemas.analytics import (
    FinancialBundle,
    PriceBar,
    PriceHistory,
    PriceQuality,
    Provenance,
)

DAY = timedelta(days=1)


def trading_date(bar: PriceBar) -> date:
    return bar.timestamp.astimezone(IST).date()


@dataclass(frozen=True)
class Prices:
    bars: tuple[PriceBar, ...]
    quality: PriceQuality
    breaks: frozenset[date] = frozenset()
    sources: tuple[Provenance, ...] = ()
    known_unadjusted_split: bool = False


def completed(bar: PriceBar, interval: str, as_of: datetime) -> bool:
    local = bar.timestamp.astimezone(IST)
    day = local.date()
    if interval == "1d":
        return datetime.combine(day, time(15, 30), IST) <= as_of
    if interval == "1w":
        return datetime.combine(day + DAY * (6 - day.weekday()), time.max, IST) <= as_of
    if interval == "1mo":
        following = (day.replace(day=28) + 4 * DAY).replace(day=1)
        return datetime.combine(following, time.min, IST) <= as_of
    length = int(interval[:-1])
    duration = timedelta(minutes=length * (60 if interval.endswith("h") else 1))
    return min(local + duration, datetime.combine(day, time(15, 30), IST)) <= as_of


def weekday_sessions(start: date, end: date) -> set[date]:
    return {
        start + i * DAY for i in range((end - start).days + 1) if (start + i * DAY).weekday() < 5
    }


def prepare(
    history: PriceHistory,
    start: date,
    end: date,
    as_of: datetime,
    bundle: FinancialBundle | None = None,
    *,
    invalid: int = 0,
    historical: bool = False,
) -> Prices:
    issues = []
    source = history.source
    if historical and (not source.known(as_of) or source.retrieved_at > as_of):
        issues.append("price_snapshot_not_available_as_of")
    if not source.verified:
        issues.append("unverified_price_source")
    candidates = [
        bar for bar in history.bars if start <= trading_date(bar) <= end and bar.timestamp <= as_of
    ]
    if "price_snapshot_not_available_as_of" in issues:
        candidates = []
    completion_time = min(as_of, source.retrieved_at)
    bars = tuple(bar for bar in candidates if completed(bar, history.interval, completion_time))
    incomplete = len(candidates) - len(bars)
    periods = [trading_date(bar) for bar in bars]
    if history.interval == "1d" and len(set(periods)) != len(periods):
        from collections import Counter

        counts = Counter(periods)
        bars = tuple(bar for bar in bars if counts[trading_date(bar)] == 1)
        periods = [trading_date(bar) for bar in bars]
        invalid += sum(n for n in counts.values() if n > 1)
    observed = set(periods)
    expected = None
    missing = set()
    if history.interval == "1d" and periods:
        calendar = history.calendar
        # A calendar is usable only for the part of the requested range it actually covers.
        completed_end = min(end, as_of.astimezone(IST).date())
        if completed_end == as_of.astimezone(IST).date() and as_of.astimezone(IST).time() < time(
            15, 30
        ):
            completed_end -= DAY
        if (
            calendar
            and calendar.source.known(as_of)
            and calendar.start <= start
            and calendar.end >= completed_end
        ):
            sessions = {day for day in history.sessions if start <= day <= completed_end}
            expected = len(sessions)
            unsupported = observed - sessions
            if unsupported:
                issues.append("bars_outside_verified_sessions")
                invalid += len(unsupported)
                bars = tuple(bar for bar in bars if trading_date(bar) in sessions)
                observed &= sessions
                periods = sorted(observed)
        else:
            sessions = weekday_sessions(start, completed_end)
            issues.append("exchange_calendar_unverified_weekdays_used")
        missing = sessions - observed
    breaks = set()
    if history.interval == "1d":
        ordered_missing = sorted(missing)
        from bisect import bisect_right

        for a, b in zip(periods, periods[1:]):
            i = bisect_right(ordered_missing, a)
            if i < len(ordered_missing) and ordered_missing[i] < b:
                breaks.add(b)
    elif history.interval.endswith(("m", "h")):
        step = timedelta(
            minutes=int(history.interval[:-1]) * (60 if history.interval.endswith("h") else 1)
        )
        intraday_gaps = sum(
            trading_date(a) == trading_date(b) and b.timestamp - a.timestamp != step
            for a, b in zip(bars, bars[1:])
        )
        if intraday_gaps:
            issues.append("intraday_gaps_use_observed_bars")
    else:
        intraday_gaps = 0
    adjustment = history.adjustment if source.verified else "unknown"
    split_verified = adjustment in {"split_adjusted", "total_return"} or (
        adjustment == "dividend_adjusted" and history.includes_split_adjustment is True
    )
    sources = [source]
    if expected is not None:
        sources.append(history.calendar.source)
    unsafe = False
    if bundle and periods and not split_verified:
        first, last = periods[0], periods[-1]
        aggregated = history.interval in {"1w", "1mo"}
        if aggregated:
            last = min(end, completion_time.date())
        revisions = {}
        uncertain_keys = set()
        for row in bundle.actions:
            if row.kind not in {"split", "bonus"} or not first < row.effective_date <= last:
                continue
            key = row.effective_date, row.kind
            if not row.source.known(as_of):
                uncertain_keys.add(key)
                continue
            existing = revisions.get(key)
            if existing is None or row.source.filed_at > existing.source.filed_at:
                revisions[key] = row
        unsafe = bool(uncertain_keys - revisions.keys())
        coverage = bundle.action_coverage
        verified_coverage = (
            coverage
            and coverage.source.known(as_of)
            and coverage.start <= first
            and last <= coverage.end
        )
        if adjustment == "raw" and verified_coverage and not unsafe and not aggregated:
            adjusted = []
            for bar in bars:
                factor = Decimal(1)
                for row in revisions.values():
                    if trading_date(bar) < row.effective_date:
                        factor *= row.new_to_old_shares
                if factor != 1:
                    bar = bar.model_copy(
                        update={
                            "open": bar.open / factor,
                            "high": bar.high / factor,
                            "low": bar.low / factor,
                            "close": bar.close / factor,
                            "volume": bar.volume * factor if bar.volume is not None else None,
                        }
                    )
                adjusted.append(bar)
            bars = tuple(adjusted)
            sources += [coverage.source, *(row.source for row in revisions.values())]
            adjustment = "split_adjusted"
            split_verified = True
            issues.append("local_split_bonus_adjustment_verified")
        elif (
            adjustment == "dividend_adjusted" and verified_coverage and not unsafe and not revisions
        ):
            sources.append(coverage.source)
            split_verified = True
        else:
            unsafe |= bool(revisions)
    if unsafe:
        issues.append("known_or_unverified_split_not_adjusted")
    if adjustment == "unknown":
        issues.append("unknown_adjustment_status")
    if adjustment == "dividend_adjusted" and not split_verified:
        issues.append("dividend_adjusted_split_basis_unverified")
    if adjustment in {"raw", "split_adjusted", "unknown"}:
        issues.append("price_returns_exclude_cash_dividend_reinvestment")
    if incomplete:
        issues.append("incomplete_bars_excluded")
    if invalid:
        issues.append("invalid_bars_excluded")
    gaps = len(missing) if history.interval == "1d" else intraday_gaps
    if gaps:
        issues.append("price_history_gaps")
    if not periods:
        issues.append("insufficient_price_history")
    quality = PriceQuality(
        instrument_key=history.instrument_key,
        interval=history.interval,
        adjustment=adjustment,
        provider_adjustment=history.adjustment,
        split_basis_verified=split_verified,
        source=source,
        observations=len(bars),
        period=(periods[0], periods[-1]) if periods else None,
        excluded_incomplete=incomplete,
        excluded_invalid=invalid,
        gaps=gaps,
        expected_sessions=expected,
        issues=tuple(issues),
    )
    return Prices(bars, quality, frozenset(breaks), tuple(sources), unsafe)

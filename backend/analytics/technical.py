"""Trailing technical indicators using completed OHLCV observations."""

import math
from collections import deque
from datetime import datetime, timedelta
from statistics import fmean, pstdev

from backend.analytics.prices import Prices, trading_date
from backend.analytics.registry import RATIO, define, metric
from backend.schemas.analytics import TechnicalPoint, TechnicalResult

SMA = (20, 50, 100, 200)
EMA = (9, 12, 21, 26, 50, 200)
KEYS = [
    define(f"sma_{n}", f"{n}-bar simple moving average", "INR", f"Mean of last {n} closes")
    for n in SMA
] + [
    define(
        f"ema_{n}",
        f"{n}-bar exponential moving average",
        "INR",
        f"EMA seeded with {n}-bar SMA; alpha = 2/({n}+1)",
    )
    for n in EMA
]
INDICATORS = {
    "rsi_14": (
        "Wilder RSI",
        "index_0_100",
        "100 − 100/(1 + Wilder average gain / average loss); 14 price changes",
    ),
    "macd": ("MACD", "INR", "EMA(12) − EMA(26)"),
    "macd_signal": ("MACD signal", "INR", "9-value EMA of MACD seeded with its SMA"),
    "macd_histogram": ("MACD histogram", "INR", "MACD − signal"),
    "roc": ("Rate of change", RATIO, "Current close / close N bars ago − 1, default N=12"),
    "bollinger_mid": ("Bollinger center", "INR", "SMA(20)"),
    "bollinger_upper": (
        "Upper Bollinger band",
        "INR",
        "SMA(20) + 2 × population standard deviation",
    ),
    "bollinger_lower": (
        "Lower Bollinger band",
        "INR",
        "SMA(20) − 2 × population standard deviation",
    ),
    "atr_14": (
        "Wilder ATR",
        "INR",
        "14-period Wilder average of maximum of H−L, |H−prior C| and |L−prior C|",
    ),
    "average_volume_20": (
        "Average volume",
        "shares",
        "Mean volume over the current and previous 19 bars",
    ),
    "relative_volume_20": (
        "Relative volume",
        "multiple",
        "Current volume / average volume of the 20 preceding bars",
    ),
    "vwap": (
        "Session VWAP (OHLCV estimate)",
        "INR",
        "Per IST session sum of volume × (H+L+C)/3 divided by cumulative volume",
    ),
    "high_52w": (
        "52-week high",
        "INR",
        "Highest observed daily high over trailing 364 calendar days",
    ),
    "low_52w": ("52-week low", "INR", "Lowest observed daily low over trailing 364 calendar days"),
    "support_20": ("Rolling support heuristic", "INR", "Minimum low over last 20 bars"),
    "resistance_20": ("Rolling resistance heuristic", "INR", "Maximum high over last 20 bars"),
}
for key, args in INDICATORS.items():
    KEYS.append(define(key, *args))
for n in SMA:
    KEYS.append(
        define(f"distance_sma_{n}", f"Distance from SMA({n})", RATIO, f"Close / SMA({n}) − 1")
    )


class Smoothing:
    def __init__(self, length: int, alpha: float):
        self.length, self.alpha = length, alpha
        self.seed: list[float] = []
        self.value: float | None = None

    def update(self, price: float) -> float | None:
        if self.value is None:
            self.seed.append(price)
            if len(self.seed) == self.length:
                self.value = fmean(self.seed)
        else:
            self.value += self.alpha * (price - self.value)
        return self.value


def calculate(
    prices: Prices, as_of: datetime, *, roc: int = 12, limit: int = 100
) -> TechnicalResult:
    closes = []
    volumes = []
    highs = []
    lows = []
    points: deque[TechnicalPoint] = deque(maxlen=limit)
    ema = {n: Smoothing(n, 2 / (n + 1)) for n in EMA}
    gain, loss, atr = [Smoothing(14, 1 / 14) for _ in range(3)]
    signal = Smoothing(9, 2 / 10)
    values: dict[str, float | None] = {}
    intraday = prices.quality.interval.endswith(("m", "h"))
    daily = prices.quality.interval == "1d"
    first_day = trading_date(prices.bars[0]) if prices.bars else None
    session = None
    session_volume = session_value = 0.0
    volume_valid = True
    cutoff_index = 0
    days = []
    for bar in prices.bars if not prices.known_unadjusted_split else ():
        day = trading_date(bar)
        price, high, low = map(float, (bar.close, bar.high, bar.low))
        volume = float(bar.volume) if bar.volume is not None else None
        previous = closes[-1] if closes else None
        closes.append(price)
        volumes.append(volume)
        highs.append(high)
        lows.append(low)
        days.append(day)
        count = len(closes)
        values = {f"sma_{n}": fmean(closes[-n:]) if count >= n else None for n in SMA}
        values.update({f"ema_{n}": smoother.update(price) for n, smoother in ema.items()})
        for n in SMA:
            average = values[f"sma_{n}"]
            values[f"distance_sma_{n}"] = price / average - 1 if average else None
        if previous is not None:
            change = price - previous
            plus, minus = gain.update(max(0, change)), loss.update(max(0, -change))
            if plus is not None and minus is not None:
                values["rsi_14"] = 100 * plus / (plus + minus) if plus + minus else 50.0
        fast, slow = values["ema_12"], values["ema_26"]
        if fast is not None and slow is not None:
            macd = fast - slow
            average = signal.update(macd)
            values.update(
                macd=macd,
                macd_signal=average,
                macd_histogram=macd - average if average is not None else None,
            )
        values["atr_14"] = atr.update(
            high - low
            if previous is None
            else max(high - low, abs(high - previous), abs(low - previous))
        )
        values["roc"] = price / closes[-roc - 1] - 1 if count > roc else None
        if count >= 20:
            mean, deviation = values["sma_20"], pstdev(closes[-20:])
            values.update(
                bollinger_mid=mean,
                bollinger_upper=mean + 2 * deviation,
                bollinger_lower=mean - 2 * deviation,
                support_20=min(lows[-20:]),
                resistance_20=max(highs[-20:]),
            )
            if None not in volumes[-20:]:
                values["average_volume_20"] = fmean(volumes[-20:])
        if count > 20 and volume is not None and None not in volumes[-21:-1]:
            baseline = fmean(volumes[-21:-1])
            if baseline > 0:
                values["relative_volume_20"] = volume / baseline
        if intraday:
            if session != day:
                session, session_value, session_volume, volume_valid = day, 0.0, 0.0, True
            if volume is None:
                volume_valid = False
            else:
                session_volume += volume
                session_value += volume * (high + low + price) / 3
            if volume_valid and session_volume:
                values["vwap"] = session_value / session_volume
        if daily and (day - first_day).days >= 364:
            cutoff = day - timedelta(days=364)
            while days[cutoff_index] < cutoff:
                cutoff_index += 1
            values.update(high_52w=max(highs[cutoff_index:]), low_52w=min(lows[cutoff_index:]))
        points.append(
            TechnicalPoint(timestamp=bar.timestamp, values={key: values.get(key) for key in KEYS})
        )
    results = []
    for key in KEYS:
        status = "insufficient_history"
        if key == "vwap" and not intraday or key in {"high_52w", "low_52w"} and not daily:
            status = "not_applicable"
        elif (
            prices.known_unadjusted_split
            or "price_snapshot_not_available_as_of" in prices.quality.issues
        ):
            status = "unverified_source"
        elif key == "relative_volume_20" and len(volumes) > 20:
            base = volumes[-21:-1]
            status = (
                "invalid_denominator"
                if None not in base and not math.fsum(base)
                else "missing_input"
            )
        elif key == "average_volume_20" and len(volumes) >= 20 or key == "vwap" and volumes:
            status = "missing_input"
        results.append(
            metric(
                key,
                as_of,
                values.get(key),
                period=prices.quality.period,
                inputs=(
                    prices.quality.instrument_key,
                    prices.quality.interval,
                    *(("periods=" + str(roc),) if key == "roc" else ()),
                ),
                sources=prices.sources,
                status=status,
                warnings=prices.quality.issues,
            )
        )
    return TechnicalResult(as_of=as_of, prices=prices.quality, latest=results, series=list(points))

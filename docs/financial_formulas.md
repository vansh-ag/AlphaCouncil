# Deterministic financial formulas

The live metric registry at `GET /api/v1/analytics/metrics` exposes formula IDs, units, applicability and methodology versions. Ratios expressed as percentages use **decimal fractions** unless stated otherwise. For example, a margin of 0.18 means 18%. RSI uses a 0–100 index and benchmark coverage uses a 0–100 percentage. Monetary amounts use base INR and EPS uses INR per share. Multiples are unitless.

## Fundamentals

Use only verified filings with a publication timestamp at or before the analysis time. Keep standalone and consolidated calculations independent. An original and restatement can share fiscal dates. The latest eligible version wins per statement section. Income, cash-flow and balance records may be filed at different times. Per-share quantities bypass aggregate unit conversion. Normalize aggregate INR, thousands, lakhs, crores and millions by factors of 1, 1,000, 100,000, 10,000,000 and 1,000,000.

Use a single annual or four-consecutive-quarter TTM period for flow ratios. The selected quarters must have adjacent dates and comparable fiscal sequencing. Flow comparisons use years of 350–380 days and quarters of 70–110 days. Fiscal transition filings outside those bands remain eligible as balance-sheet snapshots and are flagged for flow calculations. Income fields and discrete cash flows sum over TTM. For cumulative quarterly cash flow, subtract the preceding verified cumulative value from the same fiscal year and presentation basis. Q1 already represents a single quarter. Missing or incompatible prior values make the affected cash flow unavailable. Use point-in-time balance sheets for snapshots and exact opening and closing dates for period averages.

| Metric | Formula and inputs | Applicability and edge cases |
| --- | --- | --- |
| Market capitalization | Raw INR price × disclosed shares outstanding. | All sectors. Share count must apply by the price date. Known later share splits can make the inputs incomparable. |
| Enterprise value | Market cap + interest-bearing debt + preferred equity + minority interests − cash. | Industrial companies. Disclose preferred equity and minority interests explicitly, including reported zeroes. |
| EPS, P/E and earnings yield | Annual EPS or sum of four quarterly EPS values on the same share basis. P/E = raw price / EPS. Earnings yield = EPS / price. | All sectors. P/E requires positive EPS. Earnings yield can be negative. A known intervening split makes price/EPS comparison ineligible. |
| P/B | Market cap / current reported book equity. | All sectors. Equity must be positive. |
| P/S, EV/EBITDA | Market cap / revenue and enterprise value / EBITDA. | Industrial. Both denominators must be positive. |
| PEG | P/E / (annual EPS growth × 100). | All sectors. Positive comparable annual EPS growth and positive P/E required. |
| Dividend yield | Sum of cash dividends per share over 365 calendar days / raw price. | All sectors. Requires verified dividend and action coverage across the window. An intervening split or bonus makes the series incomparable. |
| FCF yield | Free cash flow / market cap. | Industrial. Negative FCF yields can be reported. |
| ROE and ROA | Net income / average beginning and ending reported equity or assets. | All sectors. Equity must be positive at both dates. The average denominator must be positive. |
| ROCE | Operating profit / average capital employed. Capital employed is assets − current liabilities. | Industrial. Positive average capital employed required. |
| Gross, operating, EBITDA and net margins | Gross profit, operating profit, EBITDA or net income divided by comparable revenue. | All sectors for net margin. Industrial for the others. Positive revenue required. |
| Debt, net debt and debt-to-equity | Reported interest-bearing debt, debt − cash and debt / equity. | Industrial. Debt-to-equity requires positive equity. Negative net debt can be reported. |
| Current and quick ratios | Current assets / current liabilities and (current assets − inventory − prepayments) / current liabilities. | Industrial. Positive current liabilities required. |
| Interest coverage | Operating profit / interest expense. | Industrial. Positive interest expense required. |
| Cash flow | CFO = cash from operating activities. FCF = CFO − positive capital expenditure amount. Cash conversion = CFO / net income. | CFO may apply across sectors. FCF and cash conversion are industrial. Positive net income required for conversion. |
| Revenue, net income and EPS annual and quarterly YoY | Current comparable value / prior year comparable value − 1. | All sectors. Positive baseline, comparable period length and fiscal sequence. EPS basis must match. |
| Revenue, net income and EPS three- and five-year CAGR | (Current annual value / corresponding annual value three or five fiscal years earlier) raised to 1/years, minus 1. | All sectors. Positive endpoints. Comparable periods required. |
| Asset, inventory and receivable turnover | Revenue / average assets, COGS / average inventory, revenue / average receivables. | Industrial. Positive average denominators. Revenue proxies for credit sales in receivable turnover. |

Use attributable owner earnings and matching book equity if they are available. Interpretation depends on the accounting basis and reported definitions. EV and balance-sheet inputs reflect snapshots. Price/TTM ratios reflect reported periods and a current or eligible raw close.

For banks, import disclosed net interest margin, gross/net NPA ratios, CASA ratio, capital adequacy, credit growth and deposit growth. For NBFCs use disclosed net interest margin, NPA ratios, capital adequacy, AUM growth and funding cost. For insurance use disclosed solvency, premium growth and value of new business margin. These metrics retain the issuer's conventions. Typical references include net interest income divided by average earning assets, NPA divided by the stated advances base, CASA divided by deposits, regulatory capital divided by risk-weighted assets, and available solvency margin divided by required solvency margin. Do not reconstruct an issuer's regulatory ratio from generic financial statements.

The synthetic unit fixture independently checks price ₹180 and EPS ₹18 for P/E 10, market cap ₹180 crore and book equity ₹50 crore for P/B 3.6, and cash flows ₹22 crore less capex ₹7 crore for FCF ₹15 crore. ROE equals ₹18 crore over ₹45 crore average equity, or 0.40.

## Technical indicators

All rolling windows are trailing. The inputs are positive completed prices and nonnegative volume when known. Missing bars are never filled. Indicators use observed bars and disclose gaps or price adjustment uncertainty.

| Metric | Formula and convention |
| --- | --- |
| SMA(20, 50, 100, 200) | Mean of the last N closes, including the current bar. |
| EMA(9, 12, 21, 26, 50, 200) | Seed with the first N closes' SMA. Each step = previous + (close − previous) × 2/(N+1). |
| Wilder RSI(14) | Use mean gains and losses from first 14 close changes. Each subsequent average updates with factor 1/14. RSI = 100 × avg gain / (avg gain + avg loss). Flat price returns 50. No losses with positive gains returns 100. |
| MACD(12, 26, 9) | EMA(12) − EMA(26); signal is EMA(9) of available MACD values initialized with their first nine-value SMA; histogram is MACD − signal. |
| ROC(N) | Close / close N observations ago − 1. Requires N+1 prices. |
| Bollinger bands | SMA(20) ± two population standard deviations of the 20 closes (divisor N). |
| Wilder ATR(14) | True range is max(high − low, abs(high − previous close), abs(low − previous close)). Use high − low for the first bar. Seed with the mean of 14 ranges and smooth thereafter with factor 1/14. |
| Average and relative volume | Mean of current and previous 19 volumes; relative volume = current volume divided by mean of the preceding 20 bars. Missing observations abstain, and zero mean invalidates the ratio. |
| Session VWAP | Cumulative sum of volume × (high + low + close)/3 divided by cumulative volume, reset by IST trading date. Applicable to regular intraday bars. This OHLCV approximation can differ from trade-level VWAP. |
| 52-week high and low | Maximum high and minimum low from daily observations in the trailing 364-day interval. Requires an input history spanning at least 364 calendar days. |
| Support and resistance | Trailing 20-bar minimum low and maximum high. These are descriptive heuristics. |
| Distance from SMA | Latest close / corresponding SMA − 1. |

## Returns and risk

The return interval is one verified daily trading step. A weekday fallback preserves ordinary weekends and conservatively breaks at missing weekday candles. Price returns reflect close changes and a split-normalized price series still excludes dividend reinvestment. A verified total return series includes the source's distribution reinvestment methodology. Treat dividend-adjusted inputs according to their documented method.

| Metric | Formula and convention |
| --- | --- |
| Simple and log returns | Close(t) / close(t−1) − 1 and ln(close(t) / close(t−1)). |
| Period and cumulative return | Final / initial close − 1 and product of (1 + simple return) − 1. Both require a continuous observed holding path. |
| Annualized arithmetic and geometric return | Mean simple return × annual sessions (opt-in). Geometric = exp(annual sessions × mean log return) − 1. Minimum return coverage applies, plus continuity for geometric. |
| Daily and annualized volatility | Sample standard deviation of daily simple returns (divisor N−1) and that value × sqrt(annual sessions). |
| Beta, correlation | Sample covariance(stock, benchmark) / sample variance(benchmark), and Pearson correlation on identical pairs of endpoints. Reject zero variance in the relevant series. |
| Benchmark-relative return | Stock cumulative gross return / benchmark cumulative gross return − 1 over matched continuous intervals. Alignment coverage and adjustment basis are disclosed. |
| Sharpe and Sortino | Mean daily excess return divided by daily sample standard deviation or downside deviation, times sqrt(annual sessions). Convert annual effective rate r into daily rate (1+r)^(1/annual sessions) − 1. Downside deviation is the root mean square of min(excess, 0) across all observations. Missing risk-free rate or zero dispersion makes the corresponding metric unavailable. |
| Maximum drawdown and path | Each observation's loss = 1 − current close / running peak. Report the largest loss plus peak and trough dates and timestamps. Abstain across internal missing trading intervals. |
| Historical VaR 95% and 99% | One-session empirical return quantile q at 5% or 1%. Type-7 interpolation between sorted returns at position (N−1) × tail probability. VaR = max(0, −q). |
| Historical CVaR / expected shortfall | Max(0, negative mean of all observed returns at or below q). Includes ties. Minimum 250 or 500 observations for 95% and 99%, plus five tail observations. |

The usual annualization factor is 252. An optional official rate uses a verified dated proxy available by the start of the first return period and remains fixed for that calculation. Annualization and historical tails are estimates. Thin samples, changing market conditions and gaps reduce comparability.

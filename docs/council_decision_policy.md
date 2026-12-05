# Council decision eligibility

The council checks the snapshot before dispatch and independently rechecks it when validating any BUY, SELL or HOLD. An ineligible output is withheld. The run returns INSUFFICIENT_EVIDENCE and a reason. A phase 5 partial profile can support independent observations even when the council must abstain.

All three signals require a verified identity, a current INR quote for a listing of that issuer, a verified operating fundamental, and a retained strict risk metric from verified split-basis history with known adjustment. Quote freshness must be fresh or the verified last market close. A stale error fallback or future exchange timestamp fails. Only permissioned, verified, available, point-in-time metrics can enter the evidence. Technical and risk metrics inherit the ten-day maximum period age from the snapshot builder.

| Horizon | Maximum operating fundamental period age | Additional retained evidence |
| --- | ---: | --- |
| Short term | 180 days | Recent technical metric |
| Medium term | 365 days | Recent technical metric and valuation metric |
| Long term | 550 days | Valuation metric |

These are conservative engineering eligibility thresholds. They have no empirical calibration as trading rules. The permitted valuation IDs are P/E, P/B and market capitalization. Availability of a local Upstox quote does not grant permission to share the price or derived valuation. When the permissioned snapshot lacks a required valuation, the council abstains.

- **BUY** requires a positive supported thesis, an active bullish argument linked to supporting evidence, an active bearish case linked to counterevidence, a grounded financial observation, risks and invalidation conditions.
- **SELL** requires a supported negative case with affirmative evidence and acknowledgment of the positive case under the same checks.
- **HOLD** requires decision-eligible evidence and a defensible balance of directional arguments.
- **INSUFFICIENT_EVIDENCE** covers insufficient quality, material unresolved disagreement, incompatible or missing evidence, incomplete execution and a Judge's reasoned abstention. A high-materiality unanswered or abstained challenge prevents all three other signals.

The validator excludes withdrawn, conceded, rejected and unresolved claims from affirmative findings. Budget failures, timeouts, contradictory values, unknown IDs and malformed outputs leave a reason in the result or a typed API error before run creation. No signal schedules or executes an order.

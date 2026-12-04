# Indian equity sector taxonomy

The taxonomy distinguishes economic sectors from news categories. The `GET /api/v1/impact/sectors` route supplies the active hierarchy, industry-label crosswalk and issuer evidence.

| Parent or independent sector | More specific nodes |
| --- | --- |
| Financial services | Banking and NBFC |
| Healthcare | Pharmaceuticals |
| Automobiles and auto components | Auto components |
| Oil and gas | Upstream energy, refining and fuel marketing |
| Power and utilities | Renewable energy |
| Chemicals | Paints |
| IT, aviation, metals and mining, cement, infrastructure and construction, capital goods, FMCG, consumer discretionary, real estate, telecom, textiles, logistics, agriculture | Independent in the current taxonomy |

NSE Indices describes a four-level classification from macro-economic sector to basic industry. When a permissioned constituent file is available, exact configured labels map into this project's hierarchy, preserving the provider label, source and date alongside the internal ID. A broad financial-services label does not establish banking or NBFC exposure. An issuer classification can provide a finer label with a cited public disclosure. Unknown labels and issuers are kept unclassified. [NSE Indices industry classification](https://www.niftyindices.com/resources/industry-classification)

The initial issuer dictionary covers State Bank of India, HDFC Bank, ICICI Bank, TCS, Infosys, InterGlobe Aviation and ONGC. Classifications reference issuer material and do not establish company-specific revenue mix, financing sensitivity or hedging. A locally configured classification may add a sourced issuer record or an industry crosswalk, with extensions attached to established taxonomy nodes.

The default economic rule coverage is intentionally narrower than the taxonomy. It covers selected crude oil, Indian interest rate, INR, infrastructure investment and US technology-demand scenarios. A broad sector classification on its own supports sector hypotheses. Candidate-level indirect mapping also needs a currently matched index constituent and verified issuer exposure. See [mapping methods and scoring](impact_mapping.md).

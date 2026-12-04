# Financial news sources

Verified on **2 December 2026** with bounded public HTTPS requests. All enabled sources are key-free. Retain attribution and links for the private local research application. Provider access and timestamp coverage can change.

| Source ID | Endpoint and format | Publication and usage | Live evidence |
| --- | --- | --- | --- |
| `google_rss` | `https://news.google.com/rss/search`, RSS XML, English India edition | The feed asserts `pubDate`. Google News search RSS is unofficial and can change without notice. The feed commonly supplies redirect URLs. Linking and attribution do not grant rights to republish publisher material. | Probe passed. All eight end-to-end searches succeeded, two after retries. All 80 selected candidates carried parseable publication claims. |
| `mint_markets` | `https://www.livemint.com/rss/markets`, RSS XML | First-party feed claims. Uses headlines and links for personal noncommercial reading. [Mint RSS and terms](https://www.livemint.com/static/rss) | Probe and live run passed. 12 of 12 selected claims parsed. |
| `rbi_press` | `https://rbi.org.in/pressreleases_rss.xml`, RSS XML | Public press-release feed. In the tested response, publication clock times had no timezone. The engine excludes these claims. [RBI RSS directory](https://www.rbi.org.in/Scripts/rss.aspx) | Probe and live run passed. 0 of 10 selected claims met timestamp requirements. |
| `sebi_rss` | `https://www.sebi.gov.in/sebirss.xml`, RSS XML | Official releases, circulars and orders. The timestamp inspection found a date and offset without a publication time. [SEBI RSS](https://www.sebi.gov.in/rss.html) | Probe and live run passed. 0 of 12 selected claims met timestamp requirements. |
| `gdelt` | `https://api.gdeltproject.org/api/v2/doc/doc`, ArtList JSON | Boolean terms and quoted phrases are supported. The documented minimum time span is 15 minutes and ArtList permits up to 250 results. Local queries request 14. GDELT seen times describe discovery and can corroborate qualified evidence. Linked content remains subject to publisher rights. [GDELT DOC API](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/) | The one-query direct preflight returned five records. Both jobs failed in the end-to-end run. The first timed out after a retry. The second reached the shared GDELT budget after its first failed attempt. A later one-attempt adapter probe also yielded no usable response. |

Google, Mint, RBI and SEBI had no source-specific published request quota confirmed for these feeds. Local guards space Google attempts by 0.6 seconds, direct feeds by 0.8 seconds, and GDELT by six seconds. These are local request policies. A 429 response can pause subsequent attempts through `Retry-After`.

## Disabled sources

- **PIB** lists `https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=1`. It redirected to the `www` host, then changed the language and region parameters. An appropriate English feed response was unverified, so PIB stays disabled. [PIB RSS directory](https://www.pib.gov.in/ViewRss.aspx?lang=1&reg=1)
- **Economic Times** publishes feeds with personal-use limits and explicit aggregation restrictions. Its direct feed is disabled. [Economic Times RSS terms](https://economictimes.indiatimes.com/markets/stocks/rss.cms)
- **Business Standard**, **Financial Express**, **Moneycontrol**, and **BusinessLine** are outside the approved direct-feed registry. Review the individual usage terms and verify a suitable endpoint before enabling another direct source. [Business Standard RSS](https://www.business-standard.com/rss-feeds/listing) · [Financial Express syndication](https://www.financialexpress.com/syndication/)

## End-to-end result

The 24-hour top-five run was partial. It attempted **16 HTTP requests** (3 retries, 0 redirects, 0 cache hits). It collected **114 candidates** with **92 parseable publication claims** and **34 first-party URLs**. The processing cap discarded 14 candidates. Among the remaining 100, 18 had uncertain timestamps, 51 failed the source-quality threshold, 17 lacked an Indian market link, and none were invalid rows or outside the window. Fourteen articles qualified. One duplicate was removed, leaving 13 articles and 12 events. Five events were returned. No GDELT corroboration was retained in that run. Paid news API calls and LLM inference calls were both zero.

Separate source checks used ten public request attempts: five initial non-PIB endpoints, two PIB endpoints, two follow-up requests to inspect RBI and SEBI date formats, and one targeted GDELT adapter probe.
